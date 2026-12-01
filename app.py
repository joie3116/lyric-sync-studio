"""LyricSync Studio — FastAPI Local Mastering Server."""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core.hardware import detect_hardware
from core.pipeline import PipelineOptions, run_sync_pipeline
from core.renderer import VideoInfo, probe_video, render_subtitled_video
from core.subtitle import (
    LyricCue,
    SubtitleStyle,
    generate_ass,
    generate_lrc,
    generate_srt,
    get_default_korean_font,
    list_available_fonts,
    normalize_cues,
    parse_lrc,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
JOBS_ROOT = BASE_DIR / "workspace_jobs"
JOBS_ROOT.mkdir(parents=True, exist_ok=True)

ALLOWED_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
_HEX_ID_RE = re.compile(r"^[a-f0-9]{8,32}$")

app = FastAPI(title="LyricSync Studio", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---- Models ----

class CuePayload(BaseModel):
    id: int = 0
    start: float
    end: float
    text: str


class UpdateCuesRequest(BaseModel):
    cues: list[CuePayload]
    style: dict[str, Any] | None = None


class ImportLrcRequest(BaseModel):
    lrc_text: str


class SyncRequest(BaseModel):
    mode: str = Field(default="auto", pattern="^(auto|align)$")
    lyrics_text: str = ""
    strip_section_tags: bool = True
    language: str = "auto"
    model_size: str = "small"
    vocal_separation: bool = True
    refine_alignment: bool = False


class RenderRequest(BaseModel):
    cues: list[CuePayload]
    style: dict[str, Any] | None = None
    use_hw_encoder: bool = True
    quality: str = Field(default="high", pattern="^(high|balanced|fast)$")


# ---- In-memory job tracker ----

@dataclass
class JobState:
    job_id: str
    kind: str  # "sync" | "render"
    status: str = "queued"  # "queued" | "running" | "completed" | "failed"
    progress: float = 0.0
    stage: str = ""
    message: str = "대기 중..."
    result: dict[str, Any] | None = None
    error: str | None = None
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "kind": self.kind,
            "status": self.status,
            "progress": round(self.progress, 4),
            "stage": self.stage,
            "message": self.message,
            "result": self.result,
            "error": self.error,
        }


_JOBS: dict[str, JobState] = {}
_JOBS_LOCK = threading.Lock()


def _create_job(kind: str) -> JobState:
    job_id = uuid.uuid4().hex[:16]
    job = JobState(job_id=job_id, kind=kind)
    with _JOBS_LOCK:
        _JOBS[job_id] = job
    return job


def _update_job(job_id: str, **kwargs: Any) -> None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        for k, v in kwargs.items():
            setattr(job, k, v)
        job.updated_at = time.time()


def _get_job(job_id: str) -> JobState:
    if not _HEX_ID_RE.match(job_id):
        raise HTTPException(status_code=400, detail="잘못된 작업 ID입니다.")
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="작업을 찾을 수 없습니다.")
    return job


# ---- Project Persistence Helpers ----

def _project_dir(project_id: str) -> Path:
    if not _HEX_ID_RE.match(project_id):
        raise HTTPException(status_code=400, detail="잘못된 프로젝트 ID입니다.")
    pdir = (JOBS_ROOT / project_id).resolve()
    if not pdir.is_dir() or pdir.parent != JOBS_ROOT.resolve():
        raise HTTPException(status_code=404, detail="프로젝트를 찾을 수 없습니다.")
    return pdir


def _load_project_meta(project_id: str) -> tuple[Path, dict[str, Any]]:
    pdir = _project_dir(project_id)
    meta_path = pdir / "project.json"
    if not meta_path.exists():
        raise HTTPException(status_code=404, detail="프로젝트 메타데이터가 없습니다.")
    return pdir, json.loads(meta_path.read_text(encoding="utf-8"))


def _save_project_meta(pdir: Path, meta: dict[str, Any]) -> None:
    (pdir / "project.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _content_disposition_attachment(filename: str) -> str:
    ascii_fallback = re.sub(r"[^\x20-\x7E]", "_", filename).replace('"', "")
    encoded = urllib.parse.quote(filename, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


# ---- Routes ----

@app.get("/")
async def index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/system")
async def get_system_info() -> dict[str, Any]:
    hw = detect_hardware()
    return {
        "hardware": hw.to_dict(),
        "fonts": list_available_fonts(),
        "default_font": get_default_korean_font(),
    }


@app.post("/api/projects/upload")
async def upload_project_video(file: UploadFile = File(...)) -> dict[str, Any]:
    orig_name = Path(file.filename or "music_video.mp4").name
    ext = Path(orig_name).suffix.lower() or ".mp4"
    if ext not in ALLOWED_VIDEO_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"지원하지 않는 파일 형식입니다 ({ext}). MP4, MOV, MKV, WEBM 파일을 업로드해주세요.",
        )

    project_id = uuid.uuid4().hex[:16]
    pdir = JOBS_ROOT / project_id
    pdir.mkdir(parents=True, exist_ok=True)
    video_path = pdir / f"input{ext}"

    try:
        with video_path.open("wb") as out_f:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                out_f.write(chunk)
    finally:
        await file.close()

    try:
        video_info: VideoInfo = probe_video(video_path)
    except Exception as exc:
        video_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"영상 분석 실패: {exc}") from exc

    meta = {
        "project_id": project_id,
        "filename": orig_name,
        "input_file": video_path.name,
        "video_info": video_info.to_dict(),
        "cues": [],
        "style": SubtitleStyle(font_name=get_default_korean_font()).to_dict(),
        "output_file": None,
        "created_at": time.time(),
    }
    _save_project_meta(pdir, meta)

    return {
        "project_id": project_id,
        "filename": orig_name,
        "video_info": meta["video_info"],
        "video_url": f"/api/projects/{project_id}/video",
    }


@app.get("/api/projects/{project_id}/video")
async def stream_input_video(project_id: str) -> FileResponse:
    pdir, meta = _load_project_meta(project_id)
    vpath = pdir / meta["input_file"]
    if not vpath.exists():
        raise HTTPException(status_code=404, detail="원본 영상을 찾을 수 없습니다.")
    return FileResponse(str(vpath))


@app.put("/api/projects/{project_id}/cues")
async def update_project_cues(project_id: str, req: UpdateCuesRequest) -> dict[str, Any]:
    pdir, meta = _load_project_meta(project_id)
    cues = normalize_cues([LyricCue(id=c.id, start=c.start, end=c.end, text=c.text) for c in req.cues])
    meta["cues"] = [c.to_dict() for c in cues]
    if req.style is not None:
        meta["style"] = SubtitleStyle.from_dict(req.style).to_dict()
    _save_project_meta(pdir, meta)
    return {"cues": meta["cues"], "style": meta["style"]}


@app.post("/api/projects/{project_id}/import-lrc")
async def import_lrc_cues(project_id: str, req: ImportLrcRequest) -> dict[str, Any]:
    pdir, meta = _load_project_meta(project_id)
    cues = normalize_cues(parse_lrc(req.lrc_text))
    if not cues:
        raise HTTPException(status_code=400, detail="유효한 LRC 타임스탬프([mm:ss.xx])를 찾지 못했습니다.")
    meta["cues"] = [c.to_dict() for c in cues]
    _save_project_meta(pdir, meta)
    return {"cues": meta["cues"]}


@app.get("/api/projects/{project_id}/subtitles/{fmt}")
async def export_subtitles(project_id: str, fmt: str) -> Response:
    fmt = fmt.lower()
    if fmt not in {"srt", "ass", "lrc"}:
        raise HTTPException(status_code=400, detail="지원하는 자막 형식은 srt, ass, lrc 입니다.")

    _, meta = _load_project_meta(project_id)
    cues = [LyricCue(**c) for c in meta.get("cues", [])]
    if not cues:
        raise HTTPException(status_code=400, detail="내보낼 자막이 없습니다.")

    style = SubtitleStyle.from_dict(meta.get("style"))
    vi = meta.get("video_info", {})
    stem = Path(meta.get("filename", "lyrics")).stem

    if fmt == "srt":
        body = generate_srt(cues, max_chars_per_line=style.max_chars_per_line)
        media_type = "application/x-subrip; charset=utf-8"
    elif fmt == "ass":
        body = generate_ass(
            cues,
            style,
            video_width=int(vi.get("width", 1920)),
            video_height=int(vi.get("height", 1080)),
        )
        media_type = "text/plain; charset=utf-8"
    else:
        body = generate_lrc(cues)
        media_type = "text/plain; charset=utf-8"

    return Response(
        content=body.encode("utf-8"),
        media_type=media_type,
        headers={"Content-Disposition": _content_disposition_attachment(f"{stem}.{fmt}")},
    )


@app.post("/api/projects/{project_id}/sync")
async def start_sync(project_id: str, req: SyncRequest) -> dict[str, str]:
    pdir, meta = _load_project_meta(project_id)
    vpath = pdir / meta["input_file"]
    if not vpath.exists():
        raise HTTPException(status_code=404, detail="원본 영상을 찾을 수 없습니다.")
    if not meta.get("video_info", {}).get("has_audio", True):
        raise HTTPException(status_code=400, detail="이 영상 파일에는 오디오 트랙이 없습니다.")
    if req.mode == "align" and not req.lyrics_text.strip():
        raise HTTPException(status_code=400, detail="가사 정밀 정렬 모드에서는 가사 텍스트를 입력해야 합니다.")

    job = _create_job("sync")

    def _worker() -> None:
        _update_job(job.job_id, status="running", progress=0.02, stage="초기화", message="파이프라인 준비 중...")
        try:
            opts = PipelineOptions(
                mode=req.mode,
                lyrics_text=req.lyrics_text,
                strip_section_tags=req.strip_section_tags,
                language=req.language,
                model_size=req.model_size,
                vocal_separation=req.vocal_separation,
                refine_alignment=req.refine_alignment,
            )
            out = run_sync_pipeline(
                video_path=vpath,
                work_dir=pdir / "work",
                options=opts,
                progress_cb=lambda p, stg, msg: _update_job(
                    job.job_id, progress=p, stage=stg, message=msg
                ),
            )
            cues_dicts = [c.to_dict() for c in out.cues]
            _, fresh_meta = _load_project_meta(project_id)
            fresh_meta["cues"] = cues_dicts
            _save_project_meta(pdir, fresh_meta)

            _update_job(
                job.job_id,
                status="completed",
                progress=1.0,
                stage="완료",
                message=f"총 {len(cues_dicts)}줄 싱크 완료",
                result={
                    "cues": cues_dicts,
                    "detected_language": out.detected_language,
                    "vocal_separated": out.vocal_separated,
                    "elapsed_sec": out.elapsed_sec,
                },
            )
        except Exception as exc:
            _update_job(
                job.job_id,
                status="failed",
                stage="오류",
                message="싱크 분석 실패",
                error=str(exc),
            )

    threading.Thread(target=_worker, daemon=True).start()
    return {"job_id": job.job_id}


@app.post("/api/projects/{project_id}/render")
async def start_render(project_id: str, req: RenderRequest) -> dict[str, str]:
    pdir, meta = _load_project_meta(project_id)
    vpath = pdir / meta["input_file"]
    if not vpath.exists():
        raise HTTPException(status_code=404, detail="원본 영상을 찾을 수 없습니다.")

    cues = normalize_cues([LyricCue(id=c.id, start=c.start, end=c.end, text=c.text) for c in req.cues])
    if not cues:
        raise HTTPException(status_code=400, detail="렌더링할 자막이 비어 있습니다.")

    style = SubtitleStyle.from_dict(req.style or meta.get("style"))
    meta["cues"] = [c.to_dict() for c in cues]
    meta["style"] = style.to_dict()
    _save_project_meta(pdir, meta)

    stem = Path(meta.get("filename", "music_video")).stem
    out_filename = f"{stem}_lyrics.mp4"
    output_path = pdir / "output_lyrics.mp4"
    job = _create_job("render")

    def _worker() -> None:
        t0 = time.perf_counter()
        _update_job(job.job_id, status="running", progress=0.02, stage="인코딩", message="하단 자막 생성 중...")
        try:
            rendered_path, encoder_used = render_subtitled_video(
                video_path=vpath,
                cues=cues,
                style=style,
                output_path=output_path,
                use_hw_encoder=req.use_hw_encoder,
                quality=req.quality,
                progress_cb=lambda p, msg: _update_job(
                    job.job_id, progress=p, stage="인코딩", message=msg
                ),
            )
            elapsed = round(time.perf_counter() - t0, 1)
            _, fresh_meta = _load_project_meta(project_id)
            fresh_meta["output_file"] = rendered_path.name
            fresh_meta["output_download_name"] = out_filename
            _save_project_meta(pdir, fresh_meta)

            _update_job(
                job.job_id,
                status="completed",
                progress=1.0,
                stage="완료",
                message="MP4 렌더링 완료",
                result={
                    "download_url": f"/api/projects/{project_id}/output",
                    "output_filename": out_filename,
                    "encoder": encoder_used,
                    "file_size": rendered_path.stat().st_size,
                    "elapsed_sec": elapsed,
                },
            )
        except Exception as exc:
            _update_job(
                job.job_id,
                status="failed",
                stage="오류",
                message="렌더링 실패",
                error=str(exc),
            )

    threading.Thread(target=_worker, daemon=True).start()
    return {"job_id": job.job_id}


@app.get("/api/projects/{project_id}/output")
async def download_rendered_video(project_id: str) -> FileResponse:
    pdir, meta = _load_project_meta(project_id)
    out_file = meta.get("output_file")
    if not out_file:
        raise HTTPException(status_code=404, detail="아직 렌더링된 영상이 없습니다.")
    opath = pdir / out_file
    if not opath.exists():
        raise HTTPException(status_code=404, detail="출력 MP4 파일을 찾을 수 없습니다.")
    dl_name = meta.get("output_download_name") or "lyrics_output.mp4"
    return FileResponse(
        path=str(opath),
        media_type="video/mp4",
        headers={"Content-Disposition": _content_disposition_attachment(dl_name)},
    )


@app.get("/api/jobs/{job_id}")
async def get_job_status(job_id: str) -> dict[str, Any]:
    return _get_job(job_id).to_dict()


@app.get("/api/jobs/{job_id}/events")
async def stream_job_events(job_id: str) -> StreamingResponse:
    # Ensure job exists before opening stream
    _get_job(job_id)

    async def event_generator():
        last_sent = ""
        while True:
            job = _get_job(job_id)
            payload = json.dumps(job.to_dict(), ensure_ascii=False)
            if payload != last_sent:
                yield f"data: {payload}\n\n"
                last_sent = payload
            if job.status in ("completed", "failed"):
                break
            await asyncio.sleep(0.25)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


if __name__ == "__main__":
    import argparse
    import webbrowser
    import uvicorn

    parser = argparse.ArgumentParser(description="LyricSync Studio 로컬 웹 서버")
    parser.add_argument("--host", default=os.environ.get("LYRICSYNC_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("LYRICSYNC_PORT", "8765")))
    parser.add_argument("--open", action="store_true", help="서버 시작 후 브라우저 자동 열기")
    args = parser.parse_args()

    if args.open:
        url = f"http://{args.host}:{args.port}"
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
