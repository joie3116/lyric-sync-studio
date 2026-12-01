"""Video probing and FFmpeg subtitle burn-in renderer with real-time progress."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from core.hardware import detect_hardware
from core.subtitle import LyricCue, SubtitleStyle, generate_ass

ProgressCallback = Callable[[float, str], None]

_MP4_COMPATIBLE_AUDIO = {"aac", "mp3", "alac", "ac3", "eac3"}


@dataclass
class VideoInfo:
    width: int
    height: int
    duration: float
    fps: float
    video_codec: str
    audio_codec: str | None
    has_audio: bool
    file_size: int

    def to_dict(self) -> dict:
        return asdict(self)


def _parse_fps(rate_str: str | None) -> float:
    if not rate_str or rate_str == "0/0":
        return 30.0
    try:
        if "/" in rate_str:
            num, den = rate_str.split("/", 1)
            d = float(den)
            return round(float(num) / d, 3) if d else 30.0
        return round(float(rate_str), 3)
    except Exception:
        return 30.0


def probe_video(video_path: Path) -> VideoInfo:
    """Inspect video resolution, duration, orientation, and streams via ffprobe."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(proc.stdout)

    streams = data.get("streams", [])
    fmt = data.get("format", {})

    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if not v_stream:
        raise ValueError("영상 스트림을 찾을 수 없습니다. 올바른 MP4/비디오 파일인지 확인해주세요.")

    width = int(v_stream.get("width", 1920))
    height = int(v_stream.get("height", 1080))

    # Account for display rotation metadata (common in mobile videos)
    rotation = 0
    tags = v_stream.get("tags") or {}
    if "rotate" in tags:
        try:
            rotation = int(tags["rotate"])
        except Exception:
            rotation = 0
    for side in v_stream.get("side_data_list") or []:
        if "rotation" in side:
            try:
                rotation = int(side["rotation"])
            except Exception:
                pass
    if abs(rotation) % 180 == 90:
        width, height = height, width

    duration = float(fmt.get("duration") or v_stream.get("duration") or 0.0)
    fps = _parse_fps(v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate"))
    file_size = int(fmt.get("size") or (video_path.stat().st_size if video_path.exists() else 0))

    return VideoInfo(
        width=width,
        height=height,
        duration=round(duration, 3),
        fps=fps,
        video_codec=str(v_stream.get("codec_name") or "unknown"),
        audio_codec=str(a_stream.get("codec_name")) if a_stream else None,
        has_audio=a_stream is not None,
        file_size=file_size,
    )


def _select_video_encoder_args(use_hw_encoder: bool, quality: str = "high") -> tuple[str, list[str]]:
    """Choose best video encoder arguments."""
    crf_map = {"high": "18", "balanced": "20", "fast": "23"}
    crf = crf_map.get(quality, "18")

    if use_hw_encoder:
        hw = detect_hardware()
        if "h264_nvenc" in hw.ffmpeg_hw_encoders:
            return "h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", crf, "-pix_fmt", "yuv420p"]
        if "h264_videotoolbox" in hw.ffmpeg_hw_encoders:
            return "h264_videotoolbox", ["-c:v", "h264_videotoolbox", "-q:v", "72", "-pix_fmt", "yuv420p"]
        if "h264_qsv" in hw.ffmpeg_hw_encoders:
            return "h264_qsv", ["-c:v", "h264_qsv", "-global_quality", crf, "-pix_fmt", "yuv420p"]

    preset = "veryfast" if quality == "fast" else "fast"
    return "libx264", ["-c:v", "libx264", "-preset", preset, "-crf", crf, "-pix_fmt", "yuv420p"]


def _run_ffmpeg_encode(
    video_path: Path,
    ass_dir: Path,
    ass_filename: str,
    output_path: Path,
    video_info: VideoInfo,
    vcodec_args: list[str],
    progress_cb: ProgressCallback | None = None,
) -> tuple[bool, str]:
    """Execute FFmpeg burn-in from inside ass_dir to eliminate cross-platform filter escaping issues."""
    audio_args: list[str]
    if not video_info.has_audio:
        audio_args = ["-an"]
    elif video_info.audio_codec and video_info.audio_codec.lower() in _MP4_COMPATIBLE_AUDIO:
        # Lossless audio stream copy — preserves 100% original music quality
        audio_args = ["-c:a", "copy"]
    else:
        audio_args = ["-c:a", "aac", "-b:a", "256k"]

    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path.resolve()),
        "-vf",
        f"subtitles={ass_filename}",
        *vcodec_args,
        *audio_args,
        "-movflags",
        "+faststart",
        "-progress",
        "pipe:1",
        "-nostats",
        str(output_path.resolve()),
    ]

    proc = subprocess.Popen(
        cmd,
        cwd=str(ass_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )

    total_us = max(1.0, video_info.duration * 1_000_000.0)
    last_pct = -1.0

    if proc.stdout:
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("out_time_us="):
                raw_val = line.split("=", 1)[1].strip()
                if raw_val.isdigit():
                    pct = min(0.99, int(raw_val) / total_us)
                    if pct - last_pct >= 0.01:
                        last_pct = pct
                        if progress_cb:
                            progress_cb(pct, f"영상 자막 인코딩 중 ({int(pct * 100)}%)")
            elif line == "progress=end":
                if progress_cb:
                    progress_cb(1.0, "영상 렌더링 완료")

    stderr_text = proc.stderr.read() if proc.stderr else ""
    ret = proc.wait()
    return ret == 0, stderr_text.strip()


def render_subtitled_video(
    video_path: Path,
    cues: list[LyricCue],
    style: SubtitleStyle,
    output_path: Path,
    use_hw_encoder: bool = True,
    quality: str = "high",
    progress_cb: ProgressCallback | None = None,
) -> tuple[Path, str]:
    """Burn styled bottom ASS subtitles into the video and return (output_path, encoder_used)."""
    video_path = Path(video_path).resolve()
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    video_info = probe_video(video_path)
    ass_content = generate_ass(
        cues=cues,
        style=style,
        video_width=video_info.width,
        video_height=video_info.height,
    )

    with tempfile.TemporaryDirectory(prefix="lyricsync_ass_") as tmp_dir:
        ass_dir = Path(tmp_dir)
        ass_filename = "lyrics.ass"
        (ass_dir / ass_filename).write_text(ass_content, encoding="utf-8")

        encoder_name, vcodec_args = _select_video_encoder_args(use_hw_encoder=use_hw_encoder, quality=quality)
        if progress_cb:
            progress_cb(0.02, f"영상 인코딩 시작 ({encoder_name})")

        ok, err = _run_ffmpeg_encode(
            video_path=video_path,
            ass_dir=ass_dir,
            ass_filename=ass_filename,
            output_path=output_path,
            video_info=video_info,
            vcodec_args=vcodec_args,
            progress_cb=progress_cb,
        )

        # Automatic fallback to software libx264 if hardware encoder fails
        if not ok and encoder_name != "libx264":
            if progress_cb:
                progress_cb(0.05, "하드웨어 인코더 실패 → libx264로 전환하여 인코딩 중")
            encoder_name, fallback_args = _select_video_encoder_args(use_hw_encoder=False, quality=quality)
            ok, err = _run_ffmpeg_encode(
                video_path=video_path,
                ass_dir=ass_dir,
                ass_filename=ass_filename,
                output_path=output_path,
                video_info=video_info,
                vcodec_args=fallback_args,
                progress_cb=progress_cb,
            )

        if not ok:
            raise RuntimeError(f"FFmpeg 자막 합성 실패: {err or '알 수 없는 오류'}")

    return output_path, encoder_name
