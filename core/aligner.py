"""Dual-engine Whisper sync module:
- Auto mode: faster-whisper (CTranslate2) wrapped by stable-ts (high speed + VAD + silence suppression)
- Align mode: stable-ts forced alignment (original_split=True) + optional refine()
"""

from __future__ import annotations

import gc
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

from core.hardware import detect_hardware
from core.subtitle import LyricCue, clean_lyrics_text, normalize_cues

ProgressCallback = Callable[[float, str], None]

_MODEL_LOCK = threading.Lock()
_CACHED_MODEL: dict = {"key": None, "model": None}


def _load_16k_mono_float32(audio_wav: Path) -> np.ndarray:
    """Load 16kHz mono WAV as float32 1D ndarray (avoids PyAV version issues in faster-whisper)."""
    audio, sr = sf.read(str(audio_wav), dtype="float32", always_2d=False)
    if audio.ndim > 1:
        audio = audio.mean(axis=1).astype(np.float32)
    if sr != 16000:
        raise RuntimeError(f"Whisper 입력 오디오는 16000Hz여야 합니다 (현재: {sr}Hz).")
    return np.ascontiguousarray(audio, dtype=np.float32)


@dataclass
class SyncResult:
    cues: list[LyricCue]
    detected_language: str
    mode: str
    model_size: str


def _unload_cached_model() -> None:
    if _CACHED_MODEL["model"] is not None:
        _CACHED_MODEL["model"] = None
        _CACHED_MODEL["key"] = None
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass


def _get_faster_whisper_model(model_size: str):
    import stable_whisper

    hw = detect_hardware()
    key = ("faster", model_size, hw.whisper_device, hw.compute_type)
    with _MODEL_LOCK:
        if _CACHED_MODEL["key"] == key and _CACHED_MODEL["model"] is not None:
            return _CACHED_MODEL["model"]
        _unload_cached_model()
        model = stable_whisper.load_faster_whisper(
            model_size,
            device=hw.whisper_device,
            compute_type=hw.compute_type,
            cpu_threads=max(1, hw.cpu_count),
        )
        _CACHED_MODEL["key"] = key
        _CACHED_MODEL["model"] = model
        return model


def _get_align_whisper_model(model_size: str):
    import stable_whisper

    hw = detect_hardware()
    # OpenAI Whisper DTW alignment is most stable on CUDA or CPU (MPS lacks some ops)
    align_device = "cuda" if hw.device == "cuda" else "cpu"
    key = ("openai", model_size, align_device)
    with _MODEL_LOCK:
        if _CACHED_MODEL["key"] == key and _CACHED_MODEL["model"] is not None:
            return _CACHED_MODEL["model"]
        _unload_cached_model()
        model = stable_whisper.load_model(model_size, device=align_device)
        _CACHED_MODEL["key"] = key
        _CACHED_MODEL["model"] = model
        return model


def guess_language_from_text(text: str) -> str:
    """Heuristically detect primary language of lyric text for forced alignment."""
    hangul = len(re.findall(r"[\uAC00-\uD7A3\u1100-\u11FF\u3130-\u318F]", text))
    kana = len(re.findall(r"[\u3040-\u309F\u30A0-\u30FF]", text))
    cjk = len(re.findall(r"[\u4E00-\u9FFF]", text))
    latin = len(re.findall(r"[A-Za-z]", text))

    if hangul >= 4 or (hangul > 0 and hangul >= kana and hangul >= cjk):
        return "ko"
    if kana >= 3:
        return "ja"
    if cjk >= 4:
        return "zh"
    if latin >= 4:
        return "en"
    return "ko"


def _segments_to_cues(result) -> list[LyricCue]:
    cues: list[LyricCue] = []
    if result is None or not getattr(result, "segments", None):
        return cues
    for idx, seg in enumerate(result.segments, start=1):
        text = (getattr(seg, "text", "") or "").strip()
        if not text:
            continue
        start = float(getattr(seg, "start", 0.0) or 0.0)
        end = float(getattr(seg, "end", start + 0.5) or (start + 0.5))
        cues.append(LyricCue(id=idx, start=start, end=end, text=text))
    return normalize_cues(cues)


def transcribe_auto(
    audio_wav: Path,
    model_size: str = "small",
    language: str = "auto",
    progress_cb: ProgressCallback | None = None,
) -> SyncResult:
    """Automatic lyric transcription and timestamping using faster-whisper + stable-ts."""
    if progress_cb:
        progress_cb(0.05, f"Whisper ({model_size}) 모델 로딩 중...")

    model = _get_faster_whisper_model(model_size)
    lang_arg = None if (not language or language == "auto") else language

    if progress_cb:
        progress_cb(0.15, "오디오에서 가사와 싱크 자동 추출 중...")

    def _on_progress(seek: float, total: float) -> None:
        if progress_cb and total > 0:
            frac = 0.15 + 0.80 * min(1.0, max(0.0, seek / total))
            progress_cb(frac, f"자동 가사 인식 중 ({int(min(100, (seek / total) * 100))}%)")

    waveform = _load_16k_mono_float32(audio_wav)

    result = model.transcribe(
        waveform,
        language=lang_arg,
        word_timestamps=True,
        regroup=True,
        suppress_silence=True,
        suppress_word_ts=True,
        vad_filter=True,
        beam_size=5,
        condition_on_previous_text=False,
        verbose=False,
        progress_callback=_on_progress,
    )

    detected_lang = getattr(result, "language", None) or lang_arg or "unknown"
    cues = _segments_to_cues(result)

    if progress_cb:
        progress_cb(1.0, f"자동 인식 완료 ({len(cues)}줄)")

    return SyncResult(
        cues=cues,
        detected_language=str(detected_lang),
        mode="auto",
        model_size=model_size,
    )


def align_lyrics(
    audio_wav: Path,
    lyrics_text: str,
    model_size: str = "small",
    language: str = "auto",
    strip_section_tags: bool = True,
    refine_alignment: bool = False,
    progress_cb: ProgressCallback | None = None,
) -> SyncResult:
    """Force-align user-provided lyric lines directly onto the vocal audio track."""
    lines = clean_lyrics_text(lyrics_text, strip_section_tags=strip_section_tags)
    if not lines:
        raise ValueError("정렬할 가사 텍스트가 비어 있습니다. 가사를 한 줄 이상 입력해주세요.")

    clean_text = "\n".join(lines)
    lang_code = guess_language_from_text(clean_text) if (not language or language == "auto") else language

    if progress_cb:
        progress_cb(0.05, f"강제 정렬 모델 Whisper ({model_size}) 로딩 중...")

    model = _get_align_whisper_model(model_size)
    waveform = _load_16k_mono_float32(audio_wav)

    if progress_cb:
        progress_cb(0.18, f"가사 {len(lines)}줄을 보컬 오디오에 정밀 정렬 중...")

    def _on_progress(seek: float, total: float) -> None:
        if progress_cb and total > 0:
            end_cap = 0.72 if refine_alignment else 0.94
            frac = 0.18 + (end_cap - 0.18) * min(1.0, max(0.0, seek / total))
            progress_cb(frac, f"가사 싱크 정렬 중 ({int(min(100, (seek / total) * 100))}%)")

    result = model.align(
        waveform,
        clean_text,
        language=lang_code,
        original_split=True,
        suppress_silence=True,
        suppress_word_ts=True,
        nonspeech_skip=4.0,
        word_dur_factor=2.5,
        max_word_dur=4.0,
        verbose=False,
        progress_callback=_on_progress,
    )

    if result is None:
        raise RuntimeError("가사 정렬에 실패했습니다. 언어 설정이나 보컬 분리 옵션을 확인해주세요.")

    if refine_alignment:
        if progress_cb:
            progress_cb(0.75, "음절/줄 타이밍 정밀 보정(Refine) 중...")
        try:
            model.refine(
                waveform,
                result,
                precision=0.05,
                inplace=True,
                verbose=False,
            )
        except Exception:
            # Keep initial alignment if refine encounters edge-case audio
            pass

    cues = _segments_to_cues(result)
    if progress_cb:
        progress_cb(1.0, f"가사 정렬 완료 ({len(cues)}줄)")

    return SyncResult(
        cues=cues,
        detected_language=lang_code,
        mode="align",
        model_size=model_size,
    )
