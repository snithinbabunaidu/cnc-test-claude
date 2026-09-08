"""FastAPI application: job submission, status, SSE event stream, answers, artifacts.

Run with ``python run_server.py`` (uvicorn, http://127.0.0.1:8765). The API lives
under ``/api``; ``frontend/`` is served statically at ``/``.
"""
from __future__ import annotations

import asyncio
import json
import os
import queue
import re
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .jobs import DEFAULT_MACHINE_ID, JobStore

ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = ROOT / "frontend"
MACHINES_DIR = ROOT / "machines"
DATA_DIR = ROOT / "data" / "jobs"
EXAMPLES_DIR = ROOT / "examples"

# .json is accepted so the UI can attach a RequirementsManifest (manifest.json) typed
# in the manual requirements form, or an existing manifest dropped by the user.
ALLOWED_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".step", ".stp", ".nc", ".txt", ".json"}
EXAMPLE_EXT = {".json", ".nc"}
MAX_FILE_BYTES = 50 * 1024 * 1024
UPLOAD_CHUNK = 1024 * 1024
MODES = ("generate", "audit")


class AnswersBody(BaseModel):
    answers: dict[str, str] = Field(default_factory=dict)
    proceed_with_defaults: bool = False


def _safe_filename(name: str) -> str:
    base = Path(name or "upload").name
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._") or "upload"
    return base[:120]


def _machine_ids() -> list[str]:
    if not MACHINES_DIR.is_dir():
        return []
    return sorted(p.stem for p in MACHINES_DIR.glob("*.yaml"))


def _sse(payload: dict, event_id: Optional[int] = None) -> str:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}data: {json.dumps(payload)}\n\n"


def create_app(store: Optional[JobStore] = None) -> FastAPI:
    store = store or JobStore(DATA_DIR)
    app = FastAPI(title="swissnc", version="0.1.0")
    app.state.store = store
    api = APIRouter(prefix="/api")

    def _job(job_id: str):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(404, "job not found")
        return job

    # -- config ---------------------------------------------------------------
    @api.get("/config")
    def get_config():
        return {
            "model": os.environ.get("SWISSNC_MODEL", "claude-fable-5-1"),
            "api_key_configured": bool(os.environ.get("ANTHROPIC_API_KEY")),
            "machine_ids": _machine_ids(),
            "default_machine_id": DEFAULT_MACHINE_ID,
            "fake_pipeline": os.environ.get("SWISSNC_FAKE_PIPELINE") == "1",
            "allowed_extensions": sorted(ALLOWED_EXT),
            "max_file_bytes": MAX_FILE_BYTES,
        }

    # -- examples (read-only) ---------------------------------------------------
    @api.get("/examples")
    def list_examples():
        if not EXAMPLES_DIR.is_dir():
            return []
        return sorted(p.name for p in EXAMPLES_DIR.iterdir() if p.is_file() and p.suffix.lower() in EXAMPLE_EXT)

    @api.get("/examples/{name}")
    def get_example(name: str):
        # Only plain basenames, only *.json / *.nc, only from examples/.
        if name != Path(name).name or name.startswith(".") or Path(name).suffix.lower() not in EXAMPLE_EXT:
            raise HTTPException(404, "example not found")
        path = (EXAMPLES_DIR / name).resolve()
        try:
            path.relative_to(EXAMPLES_DIR.resolve())
        except ValueError:
            raise HTTPException(404, "example not found")
        if not path.is_file():
            raise HTTPException(404, "example not found")
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".json":
            try:
                return JSONResponse(json.loads(text))
            except json.JSONDecodeError as e:
                raise HTTPException(500, f"example is not valid JSON: {e}")
        return PlainTextResponse(text)

    # -- jobs -----------------------------------------------------------------
    @api.get("/jobs")
    def list_jobs():
        return store.list()

    @api.post("/jobs", status_code=201)
    async def create_job(
        files: list[UploadFile] = File(...),
        notes: str = Form(""),
        machine_id: str = Form(DEFAULT_MACHINE_ID),
        mode: str = Form("generate"),
    ):
        if mode not in MODES:
            raise HTTPException(400, f"mode must be one of {MODES}")
        if not files:
            raise HTTPException(400, "at least one file is required")
        for f in files:
            ext = Path(f.filename or "").suffix.lower()
            if ext not in ALLOWED_EXT:
                raise HTTPException(400, f"unsupported file type '{ext or '(none)'}' for {f.filename!r}; allowed: {sorted(ALLOWED_EXT)}")

        job = store.create(notes=notes.strip(), machine_id=(machine_id or DEFAULT_MACHINE_ID).strip(), mode=mode)
        saved: list[Path] = []
        try:
            for f in files:
                name = _safe_filename(f.filename or "upload")
                dest = job.dir / "inputs" / name
                n = 1
                while dest.exists():
                    dest = dest.with_name(f"{dest.stem}_{n}{dest.suffix}")
                    n += 1
                size = 0
                with dest.open("wb") as out:
                    while True:
                        chunk = await f.read(UPLOAD_CHUNK)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_FILE_BYTES:
                            raise HTTPException(413, f"{f.filename!r} exceeds the {MAX_FILE_BYTES // (1024 * 1024)} MB limit")
                        out.write(chunk)
                saved.append(dest)
        except Exception:
            store.discard(job)
            raise
        job.files = saved
        store.start(job)
        return {"job_id": job.id}

    @api.get("/jobs/{job_id}")
    def get_job(job_id: str):
        return _job(job_id).public_dict()

    @api.get("/jobs/{job_id}/events")
    async def job_events(job_id: str, request: Request):
        job = _job(job_id)
        last_id = request.headers.get("last-event-id")
        after = int(last_id) if last_id and last_id.isdigit() else -1

        async def gen():
            history, q, finished = store.subscribe(job, after=after)
            try:
                for idx, ev in history:
                    yield _sse(ev, idx)
                if finished:
                    yield _sse({"type": "done"})
                    return
                while True:
                    if await request.is_disconnected():
                        return
                    try:
                        item = await asyncio.to_thread(q.get, True, 15.0)
                    except queue.Empty:
                        yield ": ping\n\n"
                        continue
                    if item is None:
                        yield _sse({"type": "done"})
                        return
                    idx, ev = item
                    yield _sse(ev, idx)
            finally:
                store.unsubscribe(job, q)

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @api.post("/jobs/{job_id}/answers")
    def post_answers(job_id: str, body: AnswersBody):
        job = _job(job_id)
        try:
            store.post_answers(job, body.answers, body.proceed_with_defaults)
        except ValueError as e:
            raise HTTPException(409, str(e))
        return {"ok": True}

    @api.get("/jobs/{job_id}/nc")
    def get_nc(job_id: str):
        job = _job(job_id)
        nc = (job.result or {}).get("nc_text")
        if not nc:
            raise HTTPException(404, "no NC program for this job")
        return PlainTextResponse(nc, headers={"Content-Disposition": f'inline; filename="{job.id}.nc"'})

    @api.get("/jobs/{job_id}/report")
    def get_report(job_id: str):
        job = _job(job_id)
        report = (job.result or {}).get("verification")
        if report is None:
            raise HTTPException(404, "no verification report for this job")
        return JSONResponse(report)

    app.include_router(api)

    FRONTEND_DIR.mkdir(parents=True, exist_ok=True)
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
    return app


app = create_app()
