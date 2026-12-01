"""End-to-end sync pipeline orchestrating audio extraction, vocal isolation, and Whisper sync."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from core.aligner import align_lyrics, transcribe_auto
from core.audio import extract_audio_wav, separate_vocals_hdemucs
from core.hardware import detect_hardware
from core.subtitle import LyricCue

StageProgressCallback = Callable[[float, str, str], None]


@dataclass
class PipelineOptions:
    mode: str = "auto"  # "auto" | "align"
    lyrics_text: str = ""
    strip_section_tags: bool = True
    language: str = "auto"
    model_size: str = "small"
    vocal_separation: bool = True
    refine_alignment: bool = False


@dataclass
class PipelineOutput:
    cues: list[LyricCue]
    detected_language: str
    vocal_separated: bool
    elapsed_sec: float
    audio_path: Path


def run_sync_pipeline(
    video_path: Path,
    work_dir: Path,
    options: PipelineOptions,
    progress_cb: StageProgressCallback | None = None,
) -> PipelineOutput:
    """Extract audio (with optional Hybrid Demucs vocal separation) and produce synced cues."""
    t0 = time.perf_counter()
    work_dir.mkdir(parents=True, exist_ok=True)
    hw = detect_hardware()

    def report(progress: float, stage: str, message: str) -> None:
        if progress_cb:
            progress_cb(max(0.0, min(1.0, progress)), stage, message)

    use_vocal_sep = bool(options.vocal_separation and hw.demucs_available)
    vocal_separated = False

    vocals_wav = work_dir / "vocals_16k.wav"
    raw_wav = work_dir / "audio_16k.wav"

    if use_vocal_sep:
        # Reuse cached separated vocal stem if user re-runs alignment with edited lyrics!
        if vocals_wav.exists() and vocals_wav.stat().st_size > 1024:
            report(0.45, "보컬 분리", "캐시된 보컬 트랙 재사용 중 (고속 재정렬)")
            target_audio = vocals_wav
            vocal_separated = True
        else:
            report(0.03, "보컬 분리", "Hybrid Demucs로 보컬 트랙 분리 준비 중...")
            try:
                target_audio = separate_vocals_hdemucs(
                    input_media=video_path,
                    output_vocals_16k_wav=vocals_wav,
                    device=hw.device,
                    progress_cb=lambda f, msg: report(0.03 + 0.42 * f, "보컬 분리", msg),
                )
                vocal_separated = True
            except Exception as exc:
                report(0.40, "오디오 추출", f"보컬 분리 건너뜀({exc}) → 원본 오디오 추출 중...")
                target_audio = extract_audio_wav(video_path, raw_wav, sample_rate=16000, channels=1)
                vocal_separated = False
    else:
        report(0.05, "오디오 추출", "MP4에서 16kHz 오디오 트랙 추출 중...")
        if not (raw_wav.exists() and raw_wav.stat().st_size > 1024):
            extract_audio_wav(video_path, raw_wav, sample_rate=16000, channels=1)
        target_audio = raw_wav
        report(0.18, "오디오 추출", "오디오 추출 완료")

    sync_start_pct = 0.46 if use_vocal_sep else 0.20

    def map_sync_progress(frac: float, msg: str) -> None:
        stage = "가사 강제 정렬" if options.mode == "align" else "자동 가사 인식"
        report(sync_start_pct + (0.98 - sync_start_pct) * frac, stage, msg)

    if options.mode == "align":
        sync_res = align_lyrics(
            audio_wav=target_audio,
            lyrics_text=options.lyrics_text,
            model_size=options.model_size,
            language=options.language,
            strip_section_tags=options.strip_section_tags,
            refine_alignment=options.refine_alignment,
            progress_cb=map_sync_progress,
        )
    else:
        sync_res = transcribe_auto(
            audio_wav=target_audio,
            model_size=options.model_size,
            language=options.language,
            progress_cb=map_sync_progress,
        )

    elapsed = round(time.perf_counter() - t0, 1)
    report(1.0, "완료", f"총 {len(sync_res.cues)}줄 가사 싱크 완료 ({elapsed}초)")

    return PipelineOutput(
        cues=sync_res.cues,
        detected_language=sync_res.detected_language,
        vocal_separated=vocal_separated,
        elapsed_sec=elapsed,
        audio_path=target_audio,
    )
