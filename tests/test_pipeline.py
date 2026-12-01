"""Comprehensive unit and end-to-end integration tests for LyricSync Studio."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from app import app
from core.audio import extract_audio_wav, separate_vocals_hdemucs
from core.hardware import detect_hardware
from core.pipeline import PipelineOptions, run_sync_pipeline
from core.renderer import probe_video, render_subtitled_video
from core.subtitle import (
    LyricCue,
    SubtitleStyle,
    clean_lyrics_text,
    generate_ass,
    generate_lrc,
    generate_srt,
    get_default_korean_font,
    hex_to_ass_color,
    normalize_cues,
    parse_lrc,
)


def _create_test_music_mp4(out_mp4: Path, tmp_dir: Path) -> Path:
    """Create a 7-second 1280x720 MP4 containing spoken 2-line lyrics mixed over a musical chord pad."""
    sr = 44100
    line1_wav = tmp_dir / "line1.wav"
    line2_wav = tmp_dir / "line2.wav"

    subprocess.run(
        ["espeak-ng", "-s", "135", "-w", str(line1_wav), "Music plays tonight"],
        check=True,
    )
    subprocess.run(
        ["espeak-ng", "-s", "135", "-w", str(line2_wav), "Shining bright beneath the stars"],
        check=True,
    )

    def _load_resampled(wav_path: Path) -> np.ndarray:
        out_44k = wav_path.with_name(wav_path.stem + "_44k.wav")
        extract_audio_wav(wav_path, out_44k, sample_rate=sr, channels=1)
        data, _ = sf.read(str(out_44k), dtype="float32")
        return data

    v1 = _load_resampled(line1_wav)
    v2 = _load_resampled(line2_wav)

    duration_sec = 7.0
    total_samples = int(duration_sec * sr)
    t = np.linspace(0.0, duration_sec, total_samples, endpoint=False, dtype=np.float32)

    # Gentle warm C-major synth pad backing track (-18 dB relative to voice)
    pad = 0.08 * (
        np.sin(2 * np.pi * 261.63 * t)
        + 0.7 * np.sin(2 * np.pi * 329.63 * t)
        + 0.6 * np.sin(2 * np.pi * 392.00 * t)
    )
    left = pad.copy()
    right = pad.copy()

    s1 = int(0.8 * sr)
    e1 = min(total_samples, s1 + len(v1))
    left[s1:e1] += 0.85 * v1[: e1 - s1]
    right[s1:e1] += 0.85 * v1[: e1 - s1]

    s2 = int(3.6 * sr)
    e2 = min(total_samples, s2 + len(v2))
    left[s2:e2] += 0.85 * v2[: e2 - s2]
    right[s2:e2] += 0.85 * v2[: e2 - s2]

    mix = np.clip(np.stack([left, right], axis=1), -0.98, 0.98)
    mix_wav = tmp_dir / "mix.wav"
    sf.write(str(mix_wav), mix, sr, subtype="PCM_16")

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x162133:s=1280x720:d={duration_sec}:r=24",
            "-i",
            str(mix_wav),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            str(out_mp4),
        ],
        check=True,
    )
    return out_mp4


@pytest.fixture(scope="module")
def sample_mp4(tmp_path_factory: pytest.TempPathFactory) -> Path:
    tmp_dir = tmp_path_factory.mktemp("media")
    return _create_test_music_mp4(tmp_dir / "test_song.mp4", tmp_dir)


def test_subtitle_utilities():
    raw = """
    [Verse 1]
    어둠이 내려앉은 밤거리 위로

    [Chorus]
    네가 남긴 멜로디가 흐르고
    """
    lines = clean_lyrics_text(raw, strip_section_tags=True)
    assert lines == ["어둠이 내려앉은 밤거리 위로", "네가 남긴 멜로디가 흐르고"]

    lrc = "[00:01.20]첫 번째 줄\n[00:04.50]두 번째 줄\n"
    parsed = parse_lrc(lrc)
    assert len(parsed) == 2
    assert parsed[0].start == pytest.approx(1.2, abs=0.01)
    assert parsed[1].start == pytest.approx(4.5, abs=0.01)

    # Overlap clamping and global offset
    cues = normalize_cues(
        [
            LyricCue(1, 1.0, 5.0, "첫 줄"),
            LyricCue(2, 3.0, 6.0, "둘째 줄"),
        ],
        offset_sec=0.5,
    )
    assert cues[0].start == pytest.approx(1.5)
    assert cues[0].end < cues[1].start

    assert hex_to_ass_color("#FFFFFF", alpha=0.0) == "&H00FFFFFF"
    assert hex_to_ass_color("#FF8800", alpha=0.5) == "&H800088FF"

    style = SubtitleStyle(font_name=get_default_korean_font(), box_enabled=False)
    ass = generate_ass(cues, style, 1920, 1080)
    assert "PlayResX: 1920" in ass
    assert "Style: BottomLyric," in ass
    assert "첫 줄" in ass

    style_box = SubtitleStyle(font_name=get_default_korean_font(), box_enabled=True, box_opacity=0.6)
    ass_box = generate_ass(cues, style_box, 1920, 1080)
    assert ",3," in ass_box  # BorderStyle=3

    srt = generate_srt(cues)
    assert "00:00:01,500 -->" in srt
    assert "[00:01.50]첫 줄" in generate_lrc(cues)


def test_hardware_detection():
    hw = detect_hardware()
    assert hw.ffmpeg_available is True
    assert hw.ffprobe_available is True
    assert hw.demucs_available is True
    assert hw.cpu_count >= 1


def test_vocal_separation_hdemucs(sample_mp4: Path, tmp_path: Path):
    vocals_wav = tmp_path / "vocals_16k.wav"
    progress_events: list[float] = []
    out = separate_vocals_hdemucs(
        sample_mp4,
        vocals_wav,
        device="cpu",
        progress_cb=lambda f, _m: progress_events.append(f),
    )
    assert out.exists()
    data, sr = sf.read(str(out))
    assert sr == 16000
    assert data.ndim == 1
    assert len(data) > 16000 * 5
    assert np.max(np.abs(data)) > 0.01
    assert progress_events[-1] == 1.0


def test_sync_auto_and_align_pipelines(sample_mp4: Path, tmp_path: Path):
    work_dir = tmp_path / "work"

    # 1) Auto mode (faster-whisper + stable-ts, fast without demucs first)
    auto_out = run_sync_pipeline(
        video_path=sample_mp4,
        work_dir=work_dir,
        options=PipelineOptions(
            mode="auto",
            language="en",
            model_size="tiny",
            vocal_separation=False,
        ),
    )
    assert len(auto_out.cues) >= 1
    joined_auto = " ".join(c.text.lower() for c in auto_out.cues)
    assert any(word in joined_auto for word in ("music", "tonight", "shining", "stars"))

    # 2) Forced alignment mode (stable-ts align with exact 2-line split)
    lyrics = "[Verse 1]\nMusic plays tonight\nShining bright beneath the stars"
    align_out = run_sync_pipeline(
        video_path=sample_mp4,
        work_dir=work_dir,
        options=PipelineOptions(
            mode="align",
            lyrics_text=lyrics,
            language="en",
            model_size="tiny",
            vocal_separation=False,
            refine_alignment=False,
        ),
    )
    assert len(align_out.cues) == 2
    assert align_out.cues[0].text == "Music plays tonight"
    assert align_out.cues[1].text == "Shining bright beneath the stars"
    assert align_out.cues[0].start < align_out.cues[1].start
    assert align_out.cues[1].start >= 2.2  # Second line starts near 3.6s


def test_render_bottom_subtitles_korean(sample_mp4: Path, tmp_path: Path):
    cues = [
        LyricCue(1, 0.5, 3.2, "어둠이 내려앉은 밤거리 위로"),
        LyricCue(2, 3.5, 6.5, "Shining bright beneath the stars"),
    ]
    style = SubtitleStyle(
        font_name=get_default_korean_font(),
        font_size=56,
        margin_v=64,
        outline_width=3.0,
        box_enabled=False,
    )
    out_mp4 = tmp_path / "subbed_outline.mp4"
    rendered, encoder = render_subtitled_video(
        video_path=sample_mp4,
        cues=cues,
        style=style,
        output_path=out_mp4,
        use_hw_encoder=False,
        quality="fast",
    )
    assert rendered.exists()
    assert encoder == "libx264"

    info = probe_video(rendered)
    assert info.width == 1280
    assert info.height == 720
    assert info.has_audio is True
    assert info.audio_codec == "aac"
    assert abs(info.duration - 7.0) < 0.4


def test_fastapi_end_to_end(sample_mp4: Path):
    client = TestClient(app)

    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "LyricSync Studio" in r_home.text

    r_sys = client.get("/api/system")
    assert r_sys.status_code == 200
    sys_data = r_sys.json()
    assert sys_data["hardware"]["ffmpeg_available"] is True
    assert len(sys_data["fonts"]) >= 1

    # Upload MP4
    with sample_mp4.open("rb") as f:
        r_up = client.post("/api/projects/upload", files={"file": ("demo_music.mp4", f, "video/mp4")})
    assert r_up.status_code == 200
    pid = r_up.json()["project_id"]

    # Import LRC
    r_lrc = client.post(
        f"/api/projects/{pid}/import-lrc",
        json={"lrc_text": "[00:00.80]어둠이 내려앉은 밤거리 위로\n[00:03.60]네가 남긴 멜로디가 흐르고"},
    )
    assert r_lrc.status_code == 200
    cues = r_lrc.json()["cues"]
    assert len(cues) == 2

    # Export SRT / ASS / LRC
    for fmt in ("srt", "ass", "lrc"):
        r_exp = client.get(f"/api/projects/{pid}/subtitles/{fmt}")
        assert r_exp.status_code == 200
        assert "어둠이 내려앉은 밤거리 위로" in r_exp.text

    # Trigger Render Job & poll until done
    r_ren = client.post(
        f"/api/projects/{pid}/render",
        json={
            "cues": cues,
            "style": {"font_size": 56, "box_enabled": True, "box_opacity": 0.65},
            "use_hw_encoder": False,
            "quality": "fast",
        },
    )
    assert r_ren.status_code == 200
    job_id = r_ren.json()["job_id"]

    deadline = time.time() + 30
    status_data = {}
    while time.time() < deadline:
        status_data = client.get(f"/api/jobs/{job_id}").json()
        if status_data["status"] in ("completed", "failed"):
            break
        time.sleep(0.25)

    assert status_data["status"] == "completed", f"Render failed: {status_data}"

    # Download output MP4
    r_out = client.get(f"/api/projects/{pid}/output")
    assert r_out.status_code == 200
    assert len(r_out.content) > 10_000
