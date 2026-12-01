#!/usr/bin/env python3
"""LyricSync Studio — High-Speed Local CLI for single or batch MP4 lyric syncing."""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from core.hardware import detect_hardware
from core.pipeline import PipelineOptions, run_sync_pipeline
from core.renderer import probe_video, render_subtitled_video
from core.subtitle import (
    SubtitleStyle,
    generate_ass,
    generate_lrc,
    generate_srt,
    get_default_korean_font,
    normalize_cues,
    parse_lrc,
)


def process_one(
    video_path: Path,
    output_path: Path,
    lyrics_path: Path | None,
    args: argparse.Namespace,
) -> None:
    print(f"\n▶ 입력 영상: {video_path.name}")
    vi = probe_video(video_path)
    print(f"  해상도: {vi.width}x{vi.height} | 길이: {vi.duration:.1f}s | 오디오: {vi.audio_codec}")

    cues = []
    if lyrics_path and lyrics_path.suffix.lower() == ".lrc" and args.use_lrc_timestamps:
        raw_lrc = lyrics_path.read_text(encoding="utf-8")
        cues = normalize_cues(parse_lrc(raw_lrc), offset_sec=args.offset)
        print(f"  LRC 타임스탬프 직접 적용: {len(cues)}줄")
    else:
        mode = "align" if lyrics_path else "auto"
        lyrics_text = lyrics_path.read_text(encoding="utf-8") if lyrics_path else ""
        opts = PipelineOptions(
            mode=mode,
            lyrics_text=lyrics_text,
            strip_section_tags=not args.keep_tags,
            language=args.language,
            model_size=args.model,
            vocal_separation=not args.no_vocal_sep,
            refine_alignment=args.refine,
        )

        last_msg = ""

        def on_sync(p: float, stage: str, msg: str) -> None:
            nonlocal last_msg
            line = f"  [{int(p * 100):3d}%] {stage}: {msg}"
            if line != last_msg:
                print(line, flush=True)
                last_msg = line

        with tempfile.TemporaryDirectory(prefix="lyricsync_cli_") as tmp_dir:
            res = run_sync_pipeline(video_path, Path(tmp_dir), opts, progress_cb=on_sync)
            cues = normalize_cues(res.cues, offset_sec=args.offset)

    if not cues:
        print("  ⚠ 추출된 가사 자막이 없습니다. 건너뜁니다.", file=sys.stderr)
        return

    style = SubtitleStyle(
        font_name=args.font or get_default_korean_font(),
        font_size=args.font_size,
        margin_v=args.margin_v,
        outline_width=args.outline,
        text_color=args.color,
        box_enabled=args.box,
        fade_ms=0 if args.no_fade else 120,
    )

    # Optionally save sidecar subtitles
    if args.save_srt:
        srt_path = output_path.with_suffix(".srt")
        srt_path.write_text(generate_srt(cues, style.max_chars_per_line), encoding="utf-8")
        print(f"  SRT 저장: {srt_path}")
    if args.save_ass:
        ass_path = output_path.with_suffix(".ass")
        ass_path.write_text(generate_ass(cues, style, vi.width, vi.height), encoding="utf-8")
        print(f"  ASS 저장: {ass_path}")
    if args.save_lrc:
        lrc_path = output_path.with_suffix(".lrc")
        lrc_path.write_text(generate_lrc(cues), encoding="utf-8")
        print(f"  LRC 저장: {lrc_path}")

    if args.subtitles_only:
        return

    def on_render(p: float, msg: str) -> None:
        print(f"  [{int(p * 100):3d}%] {msg}", end="\r", flush=True)

    out_file, encoder = render_subtitled_video(
        video_path=video_path,
        cues=cues,
        style=style,
        output_path=output_path,
        use_hw_encoder=not args.cpu_encode,
        quality=args.quality,
        progress_cb=on_render,
    )
    print(f"\n  ✓ 렌더링 완료 ({encoder}): {out_file}")


def main() -> None:
    hw = detect_hardware()
    parser = argparse.ArgumentParser(
        description="LyricSync CLI — MP4 음악 영상에 자동/강제정렬 하단 가사 자막 합성",
    )
    parser.add_argument("input", type=Path, help="입력 MP4 파일 또는 배치 처리할 폴더 경로")
    parser.add_argument("-l", "--lyrics", type=Path, default=None, help="가사 텍스트 파일 (.txt 또는 .lrc). 미지정 시 완전 자동 인식")
    parser.add_argument("-o", "--output", type=Path, default=None, help="출력 MP4 경로 (또는 배치 출력 폴더)")
    parser.add_argument("--model", default=hw.recommended_model, help=f"Whisper 모델 크기 (기본: {hw.recommended_model})")
    parser.add_argument("--language", default="auto", help="노래 언어 코드 (auto, ko, en, ja, zh)")
    parser.add_argument("--no-vocal-sep", action="store_true", help="보컬 분리(Hybrid Demucs) 비활성화 (처리 속도 우선)")
    parser.add_argument("--refine", action="store_true", help="정렬 모드에서 음절 타이밍 정밀 보정 활성화")
    parser.add_argument("--keep-tags", action="store_true", help="[Verse], [Chorus] 등의 섹션 태그 유지")
    parser.add_argument("--use-lrc-timestamps", action="store_true", help=".lrc 파일의 기존 타임스탬프를 AI 정렬 없이 바로 사용")
    parser.add_argument("--offset", type=float, default=0.0, help="전체 자막 싱크 오프셋(초, 예: -0.15 또는 0.2)")

    # Subtitle styling
    parser.add_argument("--font", default="", help="자막 폰트명 (미지정 시 시스템 한글 폰트 자동 선택)")
    parser.add_argument("--font-size", type=int, default=54, help="글자 크기 (1080p 기준, 기본: 54)")
    parser.add_argument("--margin-v", type=int, default=64, help="하단 여백 (1080p 기준, 기본: 64)")
    parser.add_argument("--outline", type=float, default=3.0, help="외곽선 두께 (기본: 3.0)")
    parser.add_argument("--color", default="#FFFFFF", help="자막 글자색 HEX (기본: #FFFFFF)")
    parser.add_argument("--box", action="store_true", help="반투명 검정 배경 박스 사용")
    parser.add_argument("--no-fade", action="store_true", help="페이드 인/아웃 끄기")

    # Encoding & outputs
    parser.add_argument("--quality", choices=["high", "balanced", "fast"], default="high", help="MP4 화질 프리셋")
    parser.add_argument("--cpu-encode", action="store_true", help="하드웨어 인코더 대신 libx264 강제 사용")
    parser.add_argument("--save-srt", action="store_true", help=".srt 자막 파일 함께 저장")
    parser.add_argument("--save-ass", action="store_true", help=".ass 자막 파일 함께 저장")
    parser.add_argument("--save-lrc", action="store_true", help=".lrc 가사 파일 함께 저장")
    parser.add_argument("--subtitles-only", action="store_true", help="영상 렌더링 없이 자막 파일만 생성")

    args = parser.parse_args()
    print(f"LyricSync CLI | 장치: {hw.device_name} ({hw.compute_type}) | 모델: {args.model}")

    target: Path = args.input
    if not target.exists():
        print(f"오류: 입력 경로가 존재하지 않습니다: {target}", file=sys.stderr)
        sys.exit(1)

    if target.is_file():
        out_path = args.output or target.with_name(f"{target.stem}_lyrics.mp4")
        process_one(target, out_path, args.lyrics, args)
    elif target.is_dir():
        videos = sorted(
            p for p in target.iterdir()
            if p.is_file() and p.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}
        )
        if not videos:
            print("폴더 안에 처리할 영상 파일이 없습니다.", file=sys.stderr)
            sys.exit(1)
        out_dir = args.output or (target / "output_lyrics")
        out_dir.mkdir(parents=True, exist_ok=True)
        for v in videos:
            # Automatically match same-stem .txt or .lrc lyrics file in batch mode!
            matched_lyrics = None
            for ext in (".txt", ".lrc"):
                cand = v.with_suffix(ext)
                if cand.exists():
                    matched_lyrics = cand
                    break
            process_one(v, out_dir / f"{v.stem}_lyrics.mp4", matched_lyrics, args)
    else:
        print("오류: 올바른 파일 또는 폴더 경로를 지정해주세요.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
