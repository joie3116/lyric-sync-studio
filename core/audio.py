"""Audio extraction via FFmpeg and high-accuracy vocal separation via Hybrid Demucs."""

from __future__ import annotations

import gc
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

ProgressCallback = Callable[[float, str], None]


def extract_audio_wav(
    input_path: Path,
    output_wav: Path,
    sample_rate: int = 16000,
    channels: int = 1,
) -> Path:
    """Extract PCM 16-bit WAV audio track from video/audio file using FFmpeg."""
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_path),
        "-vn",
        "-ac",
        str(channels),
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s16le",
        str(output_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not output_wav.exists():
        raise RuntimeError(f"오디오 추출 실패: {proc.stderr.strip() or '오디오 트랙이 없는 파일입니다.'}")
    return output_wav


def _linear_fade(length: int, fade_in: bool = True) -> np.ndarray:
    if length <= 0:
        return np.ones((0,), dtype=np.float32)
    ramp = np.linspace(0.0, 1.0, length, dtype=np.float32)
    return ramp if fade_in else (1.0 - ramp)


def separate_vocals_hdemucs(
    input_media: Path,
    output_vocals_16k_wav: Path,
    device: str = "cpu",
    segment_sec: float = 10.0,
    overlap_sec: float = 1.0,
    progress_cb: ProgressCallback | None = None,
) -> Path:
    """Isolate vocals from music using torchaudio's built-in Hybrid Demucs (HDEMUCS_HIGH_MUSDB_PLUS).

    Uses FFmpeg + soundfile for audio I/O (immune to torchaudio/torchcodec backend breakage)
    and chunked overlap-add processing so peak memory stays low even on 4-8 GB GPUs.
    """
    import torch
    from torchaudio.pipelines import HDEMUCS_HIGH_MUSDB_PLUS

    if progress_cb:
        progress_cb(0.02, "보컬 분리 모델(Hybrid Demucs) 로딩 중...")

    bundle = HDEMUCS_HIGH_MUSDB_PLUS
    sample_rate = bundle.sample_rate  # 44100 Hz

    # MPS has occasional unsupported STFT/complex ops in HDemucs; fall back safely if needed
    target_device = device if device in ("cuda", "cpu") else "cpu"

    with tempfile.TemporaryDirectory(prefix="lyricsync_demucs_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        stereo_wav = tmp_path / "stereo_44k.wav"
        extract_audio_wav(input_media, stereo_wav, sample_rate=sample_rate, channels=2)

        audio_np, sr = sf.read(str(stereo_wav), dtype="float32", always_2d=True)
        if sr != sample_rate:
            raise RuntimeError(f"예상 샘플레이트({sample_rate}Hz)와 다릅니다: {sr}Hz")

        # Shape: [channels=2, total_samples]
        waveform = audio_np.T.copy()
        total_samples = waveform.shape[1]
        if total_samples == 0:
            raise RuntimeError("오디오 길이가 0초입니다.")

        # Standard HDemucs channel-mean normalization
        ref = waveform.mean(axis=0)
        ref_mean = float(ref.mean())
        ref_std = float(ref.std())
        if ref_std < 1e-7:
            # Silent track: skip heavy separation
            return extract_audio_wav(input_media, output_vocals_16k_wav, sample_rate=16000, channels=1)

        norm_wave = (waveform - ref_mean) / (ref_std + 1e-8)

        model = bundle.get_model().to(target_device)
        model.eval()
        sources = list(model.sources)
        vocals_idx = sources.index("vocals") if "vocals" in sources else len(sources) - 1

        chunk_len = int(segment_sec * sample_rate)
        overlap_len = int(overlap_sec * sample_rate)
        stride = max(1, chunk_len - overlap_len)

        vocals_out = np.zeros((2, total_samples), dtype=np.float32)
        weight_sum = np.zeros((total_samples,), dtype=np.float32)

        starts = list(range(0, total_samples, stride))
        total_chunks = max(1, len(starts))

        try:
            with torch.inference_mode():
                for idx, start in enumerate(starts):
                    end = min(start + chunk_len, total_samples)
                    chunk = norm_wave[:, start:end]
                    actual_len = chunk.shape[1]

                    # Pad short trailing chunks cleanly
                    pad_len = max(0, sample_rate - actual_len)
                    if pad_len > 0:
                        chunk_in = np.pad(chunk, ((0, 0), (0, pad_len)), mode="constant")
                    else:
                        chunk_in = chunk

                    tensor_in = torch.from_numpy(chunk_in).unsqueeze(0).to(target_device)
                    pred = model(tensor_in)  # [1, num_sources, 2, samples]
                    v_chunk = pred[0, vocals_idx, :, :actual_len].detach().cpu().numpy()

                    # Overlap-add triangular/trapezoidal crossfade window
                    window = np.ones((actual_len,), dtype=np.float32)
                    if start > 0 and overlap_len > 0:
                        fi = min(overlap_len, actual_len)
                        window[:fi] *= _linear_fade(fi, fade_in=True)
                    if end < total_samples and overlap_len > 0:
                        fo = min(overlap_len, actual_len)
                        window[-fo:] *= _linear_fade(fo, fade_in=False)

                    vocals_out[:, start:end] += v_chunk * window[None, :]
                    weight_sum[start:end] += window

                    if progress_cb:
                        frac = 0.08 + 0.86 * ((idx + 1) / total_chunks)
                        progress_cb(frac, f"보컬 트랙 분리 중 ({idx + 1}/{total_chunks})")
        finally:
            # Release VRAM immediately so Whisper gets full GPU memory
            del model
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

        weight_sum = np.maximum(weight_sum, 1e-6)
        vocals_out = (vocals_out / weight_sum[None, :]) * (ref_std + 1e-8) + ref_mean
        vocals_out = np.clip(vocals_out, -1.0, 1.0)

        vocals_44k_path = tmp_path / "vocals_44k.wav"
        sf.write(str(vocals_44k_path), vocals_out.T, sample_rate, subtype="PCM_16")

        if progress_cb:
            progress_cb(0.96, "분리된 보컬 16kHz 변환 중...")

        extract_audio_wav(vocals_44k_path, output_vocals_16k_wav, sample_rate=16000, channels=1)

    if progress_cb:
        progress_cb(1.0, "보컬 분리 완료")
    return output_vocals_16k_wav
