"""Hardware and environment capability detection for local execution."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass
from functools import lru_cache


@dataclass(frozen=True)
class HardwareInfo:
    os_name: str
    arch: str
    cpu_count: int
    device: str  # "cuda" | "mps" | "cpu"
    whisper_device: str  # faster-whisper device: "cuda" | "cpu"
    compute_type: str  # faster-whisper compute_type: "float16" | "int8"
    device_name: str
    vram_gb: float | None
    recommended_model: str
    ffmpeg_available: bool
    ffprobe_available: bool
    ffmpeg_hw_encoders: list[str]
    demucs_available: bool

    def to_dict(self) -> dict:
        return asdict(self)


def _check_ffmpeg_encoders(ffmpeg_path: str | None, device: str, os_name: str) -> list[str]:
    if not ffmpeg_path:
        return []
    candidates: list[str] = []
    if device == "cuda":
        candidates.append("h264_nvenc")
    if os_name == "Darwin":
        candidates.append("h264_videotoolbox")
    if os_name == "Windows":
        candidates.extend(["h264_qsv", "h264_amf"])
    if not candidates:
        return []
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        out = proc.stdout or ""
    except Exception:
        return []

    return [enc for enc in candidates if enc in out]


def _check_demucs_available() -> bool:
    try:
        import torchaudio  # noqa: F401
        from torchaudio.pipelines import HDEMUCS_HIGH_MUSDB_PLUS  # noqa: F401
        return True
    except Exception:
        return False


@lru_cache(maxsize=1)
def detect_hardware() -> HardwareInfo:
    os_name = platform.system()
    arch = platform.machine()
    cpu_count = os.cpu_count() or 2

    device = "cpu"
    whisper_device = "cpu"
    compute_type = "int8"
    device_name = f"CPU ({cpu_count} cores)"
    vram_gb: float | None = None
    recommended_model = "small"

    try:
        import torch

        if torch.cuda.is_available():
            device = "cuda"
            whisper_device = "cuda"
            compute_type = "float16"
            props = torch.cuda.get_device_properties(0)
            device_name = props.name
            vram_gb = round(props.total_memory / (1024**3), 1)
            if vram_gb >= 8.0:
                recommended_model = "large-v3-turbo"
            elif vram_gb >= 5.0:
                recommended_model = "medium"
            else:
                recommended_model = "small"
        elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            device = "mps"
            # faster-whisper (CTranslate2) runs on CPU on macOS; PyTorch models can use MPS/CPU
            whisper_device = "cpu"
            compute_type = "int8"
            device_name = "Apple Silicon (MPS)"
            recommended_model = "medium"
    except Exception:
        pass

    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    hw_encoders = _check_ffmpeg_encoders(ffmpeg_path, device=device, os_name=os_name)
    demucs_available = _check_demucs_available()

    return HardwareInfo(
        os_name=os_name,
        arch=arch,
        cpu_count=cpu_count,
        device=device,
        whisper_device=whisper_device,
        compute_type=compute_type,
        device_name=device_name,
        vram_gb=vram_gb,
        recommended_model=recommended_model,
        ffmpeg_available=bool(ffmpeg_path),
        ffprobe_available=bool(ffprobe_path),
        ffmpeg_hw_encoders=hw_encoders,
        demucs_available=demucs_available,
    )
