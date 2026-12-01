"""Subtitle models, Korean font discovery, ASS/SRT/LRC conversion, and lyrics cleanup."""

from __future__ import annotations

import platform
import re
import subprocess
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path


@dataclass
class LyricCue:
    id: int
    start: float  # seconds
    end: float  # seconds
    text: str

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "start": round(max(0.0, float(self.start)), 3),
            "end": round(max(float(self.start) + 0.05, float(self.end)), 3),
            "text": self.text,
        }


@dataclass
class SubtitleStyle:
    font_name: str = ""
    font_size: int = 54  # Normalized to 1080p height
    bold: bool = True
    text_color: str = "#FFFFFF"
    outline_color: str = "#0A0C10"
    outline_width: float = 3.0
    shadow_depth: float = 1.5
    margin_v: int = 64  # Bottom margin normalized to 1080p height
    margin_h: int = 48  # Left/right safe margin normalized to 1080p height
    box_enabled: bool = False
    box_opacity: float = 0.58  # 0.0 (transparent) .. 1.0 (opaque)
    fade_ms: int = 120  # Smooth fade in/out in ms (0 disables)
    max_chars_per_line: int = 32  # Soft wrap threshold for long lines

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "SubtitleStyle":
        if not data:
            return cls(font_name=get_default_korean_font())
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        style = cls(**valid)
        if not style.font_name:
            style.font_name = get_default_korean_font()
        return style


_PREFERRED_FONTS = [
    "Pretendard",
    "Noto Sans CJK KR",
    "Noto Sans KR",
    "NanumGothic",
    "NanumSquare",
    "Malgun Gothic",
    "Apple SD Gothic Neo",
    "IBM Plex Sans KR",
    "Spoqa Han Sans Neo",
    "Noto Serif CJK KR",
    "DejaVu Sans",
    "Arial",
]


@lru_cache(maxsize=1)
def list_available_fonts() -> list[str]:
    """Return installed font families prioritized for Korean subtitle rendering."""
    discovered: set[str] = set()
    system = platform.system()

    # Try fontconfig (Linux / macOS with fontconfig)
    try:
        proc = subprocess.run(
            ["fc-list", ":lang=ko", "family"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                for fam in line.split(","):
                    fam = fam.strip()
                    if fam:
                        discovered.add(fam)
    except Exception:
        pass

    # Fallback common OS fonts
    if system == "Windows":
        discovered.update(
            ["Malgun Gothic", "NanumGothic", "Gulim", "Batang", "Segoe UI", "Arial"]
        )
    elif system == "Darwin":
        discovered.update(
            ["Apple SD Gothic Neo", "AppleGothic", "NanumGothic", "Helvetica Neue"]
        )
    else:
        if not discovered:
            discovered.update(["Noto Sans CJK KR", "DejaVu Sans", "Liberation Sans"])

    # Sort with preferred Korean fonts first
    ordered: list[str] = []
    lower_map = {f.lower(): f for f in discovered}
    for pref in _PREFERRED_FONTS:
        if pref.lower() in lower_map:
            ordered.append(lower_map.pop(pref.lower()))
    ordered.extend(sorted(lower_map.values(), key=str.lower))
    return ordered or ["Sans"]


def get_default_korean_font() -> str:
    fonts = list_available_fonts()
    return fonts[0] if fonts else "Sans"


_SECTION_TAG_RE = re.compile(
    r"^\s*[\[\(【<]\s*(verse|chorus|pre-chorus|post-chorus|bridge|intro|outro|hook|rap|interlude|solo|inst|instrumental|refrain|break|part|벌스|후렴|코러스|브릿지|인트로|아웃트로|간주|전주|후주)[^\]\)】>]*[\]\)】>]\s*$",
    re.IGNORECASE,
)
_LRC_TIMESTAMP_RE = re.compile(r"\[(\d{1,2}):(\d{2})(?:[.:](\d{1,3}))?\]")


def clean_lyrics_text(raw_text: str, strip_section_tags: bool = True) -> list[str]:
    """Normalize user-supplied plain lyrics into clean lyric lines."""
    lines: list[str] = []
    for raw_line in raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = _LRC_TIMESTAMP_RE.sub("", raw_line).strip()
        if not line:
            continue
        if strip_section_tags and _SECTION_TAG_RE.match(line):
            continue
        lines.append(line)
    return lines


def parse_lrc(lrc_text: str, default_last_duration: float = 4.0) -> list[LyricCue]:
    """Parse standard [mm:ss.xx] LRC lyrics into LyricCue objects."""
    timed_entries: list[tuple[float, str]] = []
    for raw_line in lrc_text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        matches = list(_LRC_TIMESTAMP_RE.finditer(raw_line))
        if not matches:
            continue
        text = _LRC_TIMESTAMP_RE.sub("", raw_line).strip()
        if not text:
            continue
        for m in matches:
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac_str = m.group(3) or "0"
            frac = int(frac_str) / (10 ** len(frac_str))
            ts = mins * 60.0 + secs + frac
            timed_entries.append((ts, text))

    timed_entries.sort(key=lambda item: item[0])
    cues: list[LyricCue] = []
    for idx, (start, text) in enumerate(timed_entries):
        if idx + 1 < len(timed_entries):
            next_start = timed_entries[idx + 1][0]
            end = max(start + 0.35, min(next_start - 0.05, start + 8.0))
        else:
            end = start + default_last_duration
        cues.append(LyricCue(id=idx + 1, start=round(start, 3), end=round(end, 3), text=text))
    return cues


def normalize_cues(
    cues: list[LyricCue],
    min_duration: float = 0.4,
    max_duration: float = 12.0,
    min_gap: float = 0.03,
    offset_sec: float = 0.0,
) -> list[LyricCue]:
    """Sort cues, apply global offset, prevent overlaps, and clamp durations."""
    cleaned: list[LyricCue] = []
    for cue in cues:
        text = cue.text.strip()
        if not text:
            continue
        start = max(0.0, float(cue.start) + offset_sec)
        end = max(start + min_duration, float(cue.end) + offset_sec)
        if end - start > max_duration:
            end = start + max_duration
        cleaned.append(LyricCue(id=0, start=start, end=end, text=text))

    cleaned.sort(key=lambda c: (c.start, c.end))

    for i in range(len(cleaned)):
        if i + 1 < len(cleaned):
            next_start = cleaned[i + 1].start
            if cleaned[i].end > next_start - min_gap:
                cleaned[i].end = max(cleaned[i].start + 0.15, next_start - min_gap)
        cleaned[i].id = i + 1
        cleaned[i].start = round(cleaned[i].start, 3)
        cleaned[i].end = round(cleaned[i].end, 3)

    return cleaned


def hex_to_ass_color(hex_color: str, alpha: float = 0.0) -> str:
    """Convert #RRGGBB and alpha (0.0=opaque, 1.0=transparent) to ASS &HAABBGGRR."""
    clean = hex_color.strip().lstrip("#")
    if len(clean) == 3:
        clean = "".join(c * 2 for c in clean)
    if len(clean) != 6:
        clean = "FFFFFF"
    r = int(clean[0:2], 16)
    g = int(clean[2:4], 16)
    b = int(clean[4:6], 16)
    a = int(round(max(0.0, min(1.0, alpha)) * 255))
    return f"&H{a:02X}{b:02X}{g:02X}{r:02X}"


def format_ass_time(seconds: float) -> str:
    """Format seconds to ASS timestamp H:MM:SS.cc (centiseconds)."""
    total_cs = max(0, int(round(seconds * 100)))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def format_srt_time(seconds: float) -> str:
    """Format seconds to SRT timestamp HH:MM:SS,mmm."""
    total_ms = max(0, int(round(seconds * 1000)))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def format_lrc_time(seconds: float) -> str:
    total_cs = max(0, int(round(seconds * 100)))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    m = total_s // 60
    return f"[{m:02d}:{s:02d}.{cs:02d}]"


def _escape_ass_text(text: str) -> str:
    # Escape braces so accidental override tags don't break rendering
    escaped = text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")
    lines = [line.strip() for line in escaped.splitlines() if line.strip()]
    return r"\N".join(lines)


def _soft_wrap_line(text: str, max_chars: int) -> str:
    """If a single-line lyric exceeds max_chars, split gracefully into 2 balanced lines."""
    if "\n" in text or max_chars <= 0 or len(text) <= max_chars:
        return text
    words = text.split(" ")
    if len(words) < 2:
        return text
    mid = len(text) / 2.0
    best_idx = 1
    best_dist = float("inf")
    running = 0
    for i in range(len(words) - 1):
        running += len(words[i]) + (1 if i > 0 else 0)
        dist = abs(running - mid)
        if dist < best_dist:
            best_dist = dist
            best_idx = i + 1
    line1 = " ".join(words[:best_idx]).strip()
    line2 = " ".join(words[best_idx:]).strip()
    return f"{line1}\n{line2}" if line1 and line2 else text


def generate_ass(
    cues: list[LyricCue],
    style: SubtitleStyle,
    video_width: int = 1920,
    video_height: int = 1080,
) -> str:
    """Generate a broadcast-quality bottom-aligned ASS subtitle script."""
    scale = video_height / 1080.0
    # Adjust font scale gently for portrait videos so lyrics don't overflow horizontally
    if video_width < video_height:
        scale = min(scale, (video_width / 1080.0) * 1.15)

    font_name = style.font_name or get_default_korean_font()
    font_size = max(18, int(round(style.font_size * scale)))
    margin_v = max(16, int(round(style.margin_v * (video_height / 1080.0))))
    margin_h = max(20, int(round(style.margin_h * (video_width / 1920.0))))
    bold_flag = -1 if style.bold else 0

    primary_col = hex_to_ass_color(style.text_color, alpha=0.0)
    secondary_col = primary_col

    if style.box_enabled:
        # In libass BorderStyle=3, OutlineColour defines the opaque/translucent box fill
        border_style = 3
        outline_col = hex_to_ass_color("#000000", alpha=1.0 - max(0.0, min(1.0, style.box_opacity)))
        back_col = hex_to_ass_color("#000000", alpha=1.0)
        outline_px = round(max(6.0, style.outline_width * 3.0) * scale, 1)
        shadow_px = 0.0
    else:
        border_style = 1
        outline_col = hex_to_ass_color(style.outline_color, alpha=0.0)
        back_col = hex_to_ass_color("#000000", alpha=0.35)
        outline_px = round(max(0.0, style.outline_width) * scale, 2)
        shadow_px = round(max(0.0, style.shadow_depth) * scale, 2)

    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {video_width}",
        f"PlayResY: {video_height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        (
            f"Style: BottomLyric,{font_name},{font_size},{primary_col},{secondary_col},"
            f"{outline_col},{back_col},{bold_flag},0,0,0,100,100,0.4,0,{border_style},"
            f"{outline_px},{shadow_px},2,{margin_h},{margin_h},{margin_v},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    fade_tag = f"{{\\fad({int(style.fade_ms)},{int(style.fade_ms)})}}" if style.fade_ms > 0 else ""

    events: list[str] = []
    for cue in normalize_cues(cues):
        wrapped = _soft_wrap_line(cue.text, style.max_chars_per_line)
        ass_text = _escape_ass_text(wrapped)
        start_str = format_ass_time(cue.start)
        end_str = format_ass_time(cue.end)
        events.append(f"Dialogue: 0,{start_str},{end_str},BottomLyric,,0,0,0,,{fade_tag}{ass_text}")

    return "\n".join(header + events) + "\n"


def generate_srt(cues: list[LyricCue], max_chars_per_line: int = 32) -> str:
    blocks: list[str] = []
    for idx, cue in enumerate(normalize_cues(cues), start=1):
        wrapped = _soft_wrap_line(cue.text, max_chars_per_line)
        blocks.append(f"{idx}\n{format_srt_time(cue.start)} --> {format_srt_time(cue.end)}\n{wrapped}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def generate_lrc(cues: list[LyricCue]) -> str:
    lines: list[str] = []
    for cue in normalize_cues(cues):
        flat = " ".join(line.strip() for line in cue.text.splitlines() if line.strip())
        lines.append(f"{format_lrc_time(cue.start)}{flat}")
    return "\n".join(lines) + ("\n" if lines else "")


def write_subtitle_file(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path
