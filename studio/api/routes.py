"""HTTP + WebSocket routes. Thin: validate, call the pipeline or a job, return JSON."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel

from studio.api.studio import Studio
from studio.jobs import JobBusy
from studio.models import Style, VideoMode
from studio.pipeline.blender import BlenderError
from studio.pipeline.media import Media, MediaError, export
from studio.pipeline.service import PipelineError
from studio.projects import MEDIA_IMAGE, Project, ProjectError

router = APIRouter()
UPLOAD_CHUNK = 1 << 20


def studio_of(request: Request) -> Studio:
    return request.app.state.studio  # type: ignore[no-any-return]


def project_of(studio: Studio, name: str) -> Project:
    try:
        return studio.store.get(name)
    except ProjectError as exc:
        raise HTTPException(404, str(exc)) from exc


def user_error(exc: Exception) -> HTTPException:
    return HTTPException(409 if isinstance(exc, JobBusy) else 400, str(exc))


USER_ERRORS = (PipelineError, ProjectError, JobBusy, BlenderError, MediaError, ValueError)


def _url(project: Project, path: Path) -> str:
    rel = path.relative_to(project.root).as_posix()
    return f"/files/{project.name}/{rel}?v={int(path.stat().st_mtime)}"


def _media_item(p: Project, f: Path) -> dict[str, Any]:
    rel = f.relative_to(p.root).as_posix()
    st = f.stat()
    return {
        "path": rel,
        "url": _url(p, f),
        "name": f.name,
        "folder": str(Path(rel).parent),
        "kind": "image" if f.suffix.lower() in MEDIA_IMAGE else "video",
        "size": st.st_size,
        "mtime": st.st_mtime,
    }


def _live(p: Project) -> dict[str, Any] | None:
    """Progress of work started from the terminal (the CLI writes .live.json)."""
    try:
        live = json.loads(p.live_json.read_text())
    except (OSError, ValueError):
        return None
    frame = Path(live["frame"]) if live.get("frame") else None
    live["frame"] = (
        _url(p, frame) if frame and frame.is_relative_to(p.root) and frame.exists() else None
    )
    return live


def project_state(studio: Studio, p: Project) -> dict[str, Any]:
    shots = p.shots()
    timing = p.timing()
    job = studio.jobs.current(p.name)
    stills = {int(f.stem[5:]): _url(p, f) for f in p.previews_dir.glob("shot_*.png")}
    return {
        "status": p.status(),
        "slides": [s.model_dump() for s in p.slides()],
        "style": studio.pipeline.style(p).model_dump(),
        "shots": shots.model_dump()["shots"] if shots else [],
        "stills": stills,
        "timing": timing.model_dump() if timing else None,
        "job": job.public() if job else None,
        "outputs": {
            k: _url(p, f)
            for k, f in (("preview", p.preview_mp4), ("final", p.final_mp4))
            if f.exists()
        },
        "inputs": {k: _url(p, f) for k in ("audio", "video") if (f := p.find_input(k))},
        "live": _live(p),
        "media": [_media_item(p, f) for f in p.media()],
    }


# ------------------------------------------------------------------------------ projects


class NewProject(BaseModel):
    name: str


@router.get("/api/health")
def health(request: Request) -> dict[str, object]:
    return studio_of(request).health()


@router.get("/api/projects")
def list_projects(request: Request) -> list[str]:
    return studio_of(request).store.list()


@router.post("/api/projects")
def create_project(body: NewProject, request: Request) -> dict[str, Any]:
    studio = studio_of(request)
    try:
        p = studio.store.create(body.name)
    except ProjectError as exc:
        raise HTTPException(400, str(exc)) from exc
    return project_state(studio, p)


@router.get("/api/projects/{name}")
def get_project(name: str, request: Request) -> dict[str, Any]:
    studio = studio_of(request)
    return project_state(studio, project_of(studio, name))


@router.get("/api/projects/{name}/cover")
def project_cover(name: str, request: Request) -> FileResponse:
    """A still for the project picker. A video's first frame is cached in .cover.jpg."""
    studio = studio_of(request)
    p = project_of(studio, name)
    src = p.cover()
    if src is None:
        raise HTTPException(404, "No picture yet")
    if src.suffix.lower() not in MEDIA_IMAGE:
        cached = p.root / ".cover.jpg"
        if not cached.exists() or cached.stat().st_mtime < src.stat().st_mtime:
            media = Media(studio.settings.ffmpeg_bin, studio.settings.ffprobe_bin)
            try:
                media.thumbnail(src, cached, width=640)
            except MediaError as exc:
                raise HTTPException(404, "No picture yet") from exc
        src = cached
    return FileResponse(src, headers={"Cache-Control": "no-cache"})


@router.post("/api/projects/{name}/upload/{kind}")
async def upload(name: str, kind: str, file: UploadFile, request: Request) -> dict[str, Any]:
    studio = studio_of(request)
    p = project_of(studio, name)
    chunks = iter(lambda: file.file.read(UPLOAD_CHUNK), b"")
    try:
        await asyncio.to_thread(p.save_upload, kind, file.filename or "", chunks)
        if kind == "deck":  # extraction takes a second; do it right away
            await asyncio.to_thread(studio.pipeline.extract, p)
    except USER_ERRORS as exc:
        raise user_error(exc) from exc
    studio.bus.publish(name, {"type": "status_changed"})
    return project_state(studio, p)


# ------------------------------------------------------------------------------ pipeline actions

Action = Literal["extract", "plan", "timing", "stills", "preview", "final", "cancel"]


@router.post("/api/projects/{name}/actions/{action}")
async def run_action(
    name: str, action: Action, request: Request, confirm: bool = False
) -> dict[str, Any]:
    studio = studio_of(request)
    p = project_of(studio, name)
    pipe, jobs = studio.pipeline, studio.jobs
    try:
        if action == "extract":
            await asyncio.to_thread(pipe.extract, p)
        elif action == "plan":
            await asyncio.to_thread(pipe.draft_plan, p)
        elif action == "timing":
            jobs.start(name, "timing", lambda r: pipe.compute_timing(p, r))
        elif action == "stills":
            jobs.start(name, "stills", lambda r: pipe.stills(p, None, r))
        elif action == "preview":
            jobs.start(name, "preview", lambda r: pipe.render(p, "preview", r))
        elif action == "final":
            minutes = await pipe.estimate_final_minutes(p)
            limit = studio.settings.long_render_minutes
            if minutes is not None and minutes > limit and not confirm:
                raise HTTPException(
                    409,
                    {
                        "estimate_minutes": round(minutes),
                        "message": f"About {minutes:.0f} minutes. Start?",
                    },
                )
            jobs.start(name, "final", lambda r: pipe.render(p, "final", r))
        elif action == "cancel":
            jobs.cancel(name)
    except USER_ERRORS as exc:
        raise user_error(exc) from exc
    studio.bus.publish(name, {"type": "status_changed"})
    return project_state(studio, p)


@router.post("/api/projects/{name}/approve/{what}")
def approve(name: str, what: Literal["shot_list", "preview"], request: Request) -> dict[str, Any]:
    studio = studio_of(request)
    p = project_of(studio, name)
    try:
        studio.pipeline.approve(p, what)
    except USER_ERRORS as exc:
        raise user_error(exc) from exc
    studio.bus.publish(name, {"type": "status_changed"})
    return project_state(studio, p)


class Cuts(BaseModel):
    cuts: list[float]


@router.put("/api/projects/{name}/timing")
def set_timing(name: str, body: Cuts, request: Request) -> dict[str, Any]:
    studio = studio_of(request)
    p = project_of(studio, name)
    try:
        studio.pipeline.set_cuts(p, body.cuts)
    except USER_ERRORS as exc:
        raise user_error(exc) from exc
    return project_state(studio, p)


@router.put("/api/projects/{name}/style")
def set_style(name: str, body: Style, request: Request) -> dict[str, Any]:
    studio = studio_of(request)
    p = project_of(studio, name)
    studio.pipeline.save_style(p, body)
    return project_state(studio, p)


class Meta(BaseModel):
    video_mode: VideoMode


@router.put("/api/projects/{name}/meta")
def set_meta(name: str, body: Meta, request: Request) -> dict[str, Any]:
    studio = studio_of(request)
    p = project_of(studio, name)
    meta = p.meta()
    meta.video_mode = body.video_mode
    p.save_meta(meta)
    return project_state(studio, p)


class ExportRequest(BaseModel):
    path: str
    format: str
    at: float = 0.0


@router.post("/api/projects/{name}/export")
async def export_media(name: str, body: ExportRequest, request: Request) -> dict[str, str]:
    """Convert a render to the chosen format (cached) and return where to download it."""
    studio = studio_of(request)
    p = project_of(studio, name)
    try:
        src = p.resolve(body.path)
        if not src.is_file():
            raise HTTPException(404, "Not found")
        settings = studio.settings
        media = Media(settings.ffmpeg_bin, settings.ffprobe_bin)
        out = await asyncio.to_thread(export, media, src, body.format, p.root / "exports", body.at)
    except USER_ERRORS as exc:
        raise user_error(exc) from exc
    return {"url": _url(p, out), "filename": out.name}


@router.get("/api/projects/{name}/chat")
def chat_history(name: str, request: Request) -> dict[str, Any]:
    studio = studio_of(request)
    project_of(studio, name)
    session = studio.session(name)
    return {"messages": session.transcript(), "busy": session.busy}


@router.get("/files/{name}/{path:path}")
def project_file(name: str, path: str, request: Request) -> FileResponse:
    p = project_of(studio_of(request), name)
    try:
        target = p.resolve(path)
    except ProjectError as exc:
        raise HTTPException(403, str(exc)) from exc
    if not target.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(target, headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------------------------ websocket


@router.websocket("/api/projects/{name}/ws")
async def project_socket(ws: WebSocket, name: str) -> None:
    studio: Studio = ws.app.state.studio
    try:
        studio.store.get(name)
    except ProjectError:
        await ws.close(code=4404)
        return
    await ws.accept()
    queue = studio.bus.subscribe(name)
    session = studio.session(name)
    chat_tasks: set[asyncio.Task[None]] = set()

    async def forward() -> None:
        while True:
            await ws.send_json(await queue.get())

    sender = asyncio.create_task(forward())
    try:
        while True:
            msg = await ws.receive_json()
            if msg.get("type") == "chat" and str(msg.get("text", "")).strip():
                task = asyncio.create_task(
                    session.send(str(msg["text"]).strip(), deep=bool(msg.get("deep")))
                )
                chat_tasks.add(task)
                task.add_done_callback(chat_tasks.discard)
            elif msg.get("type") == "stop":
                session.cancel()
    except WebSocketDisconnect:
        pass
    finally:
        sender.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sender
        studio.bus.unsubscribe(name, queue)


# ------------------------------------------------------------------------------ terminal

LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def terminal_allowed(ws: WebSocket) -> bool:
    """The terminal is a shell, so only the local machine may open it.

    Browsers let any web page open a WebSocket to localhost, so the Origin must be this app;
    and the client must be local unless STUDIO_TERMINAL=1 (set in Docker, where the port is
    published on 127.0.0.1 only).
    """
    origin = urlparse(ws.headers.get("origin") or "")
    if (
        origin.netloc
        and origin.netloc != ws.headers.get("host")
        and origin.hostname not in LOOPBACK
    ):
        return False
    client = ws.client.host if ws.client else ""
    return client in LOOPBACK or os.environ.get("STUDIO_TERMINAL") == "1"


@router.websocket("/api/projects/{name}/terminal")
async def terminal_socket(ws: WebSocket, name: str) -> None:
    studio: Studio = ws.app.state.studio
    try:
        studio.store.get(name)
    except ProjectError:
        await ws.close(code=4404)
        return
    if not terminal_allowed(ws) or studio.terminals is None:
        await ws.close(code=4403)
        return
    await ws.accept()
    term = studio.terminals.get(name)
    out: asyncio.Queue[bytes] = asyncio.Queue()
    out.put_nowait(bytes(term.buffer))
    term.listeners.add(out.put_nowait)

    async def forward() -> None:
        while True:
            await ws.send_bytes(await out.get())

    sender = asyncio.create_task(forward())
    try:
        while True:
            msg = await ws.receive_json()
            kind = msg.get("type")
            if kind == "input":
                term.write(str(msg.get("data", "")).encode())
            elif kind == "resize":
                term.resize(int(msg.get("cols", 0)), int(msg.get("rows", 0)))
            elif kind == "restart":
                term.listeners.discard(out.put_nowait)
                term = studio.terminals.restart(name)
                term.listeners.add(out.put_nowait)
    except WebSocketDisconnect:
        pass
    finally:
        term.listeners.discard(out.put_nowait)
        sender.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sender
