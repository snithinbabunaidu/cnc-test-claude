"""FastAPI application: job submission, status, SSE event stream, answers, confirmations, artifacts.

Run with ``python run_server.py`` (uvicorn, http://127.0.0.1:8765). The API lives
under ``/api``; ``frontend/`` is served statically at ``/``.
"""
from __future__ import annotations

import asyncio
import json
import os
import queue
import re
import io
import zipfile
from urllib.parse import urlsplit
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse, FileResponse, Response, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .jobs import ACTIVE_STATUSES, DEFAULT_MACHINE_ID, JobStore
from .review import approve, approval_valid
from .local_setup import start_pull, progress
from ..paths import ROOT, DATA
from ..settings import Settings, read_settings, save_settings
from ..llm.local import model_status
from ..setup_sheet import setup_sheet_html
from ..verify import load_machine

FRONTEND_DIR = ROOT / "frontend"
MACHINES_DIR = ROOT / "machines"
DATA_DIR = DATA / "jobs"
EXAMPLES_DIR = ROOT / "examples"

# .json is accepted so the UI can attach a RequirementsManifest (manifest.json) typed
# in the manual requirements form, or an existing manifest dropped by the user.
ALLOWED_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".dxf", ".nc", ".txt", ".json"}
EXAMPLE_EXT = {".json", ".nc"}
MAX_FILE_BYTES = 50 * 1024 * 1024
UPLOAD_CHUNK = 1024 * 1024
MODES = ("generate", "audit")


class AnswersBody(BaseModel):
    answers: dict[str, str] = Field(default_factory=dict)
    proceed_with_defaults: bool = False


class ConfirmedValue(BaseModel):
    value: float = Field(allow_inf_nan=False)
    plus: float = Field(ge=0, allow_inf_nan=False)
    minus: float = Field(ge=0, allow_inf_nan=False)


class ConfirmBody(BaseModel):
    reviewer: str = Field("", max_length=120)
    values: dict[str, ConfirmedValue] = Field(default_factory=dict)  # only the values the person confirmed
    material: Optional[str] = Field(None, max_length=120)
    material_condition: Optional[str] = Field(None, max_length=120)
    material_confirmed: bool = False
    complete: bool = False
    skip: bool = False


class ApprovalBody(BaseModel):
    reviewer: str = Field(min_length=1, max_length=120)
    nc_sha256: str
    acknowledgements: list[str]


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
    app = FastAPI(title="SwissNC Evaluation", version="0.2.0")
    app.state.store = store
    api = APIRouter(prefix="/api")

    @app.middleware('http')
    async def local_only(request: Request, call_next):
        host = request.url.hostname
        if host not in ('127.0.0.1', 'localhost', 'testserver'):
            return JSONResponse({'detail': 'Local access only'}, status_code=403)
        origin = request.headers.get('origin')
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and origin:
            parsed = urlsplit(origin)
            if parsed.netloc != request.headers.get('host'):
                return JSONResponse({'detail': 'Cross-origin changes are not allowed'}, status_code=403)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    def _job(job_id: str):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(404, "job not found")
        return job

    # -- config ---------------------------------------------------------------
    @api.get("/config")
    def get_config():
        settings = read_settings()
        return {
            "model": settings.model,
            "api_key_configured": settings.provider == 'ollama',
            "settings": settings.model_dump(),
            "version": '0.2.0',
            "data_dir": str(DATA),
            "machine_ids": _machine_ids(),
            "default_machine_id": DEFAULT_MACHINE_ID,
            "fake_pipeline": os.environ.get("SWISSNC_FAKE_PIPELINE") == "1",
            "allowed_extensions": sorted(ALLOWED_EXT),
            "max_file_bytes": MAX_FILE_BYTES,
        }

    @api.get('/local-model')
    def local_model():
        return model_status()

    @api.get('/help')
    def quickstart():
        return PlainTextResponse((ROOT / 'docs' / 'WINDOWS_QUICKSTART.md').read_text(encoding='utf-8'))

    @api.put('/settings')
    def update_settings(settings: Settings):
        save_settings(settings)
        return settings.model_dump()

    @api.post('/local-model/download')
    def download_model(settings: Settings):
        try:
            start_pull(settings.model)
        except ValueError as e:
            raise HTTPException(409, str(e))
        return {'ok': True}

    @api.get('/local-model/download')
    def download_status():
        return progress()

    @api.get('/machines/{machine_id}')
    def machine_profile(machine_id: str):
        if machine_id not in _machine_ids():
            raise HTTPException(404, 'Machine profile not found')
        return load_machine(machine_id)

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
        setup_id: str = Form('default'),
    ):
        if mode not in MODES:
            raise HTTPException(400, f"mode must be one of {MODES}")
        if not files:
            raise HTTPException(400, "at least one file is required")
        if len(files) > 12:
            raise HTTPException(400, 'At most 12 files per job')
        if machine_id not in _machine_ids():
            raise HTTPException(400, 'Select an available machine profile')
        if setup_id not in load_machine(machine_id).get('setups', {}):
            raise HTTPException(400, 'Select an available machine setup')
        if any(j['status'] in ACTIVE_STATUSES for j in store.list()):
            raise HTTPException(409, 'Finish the current job before starting another.')
        settings = read_settings()
        if settings.provider == 'ollama':
            status = await asyncio.to_thread(model_status)
            if not status['connected']:
                raise HTTPException(400, status['error'])
            installed = set(status['models'])
            for selected in (settings.model, settings.reviewer_model):
                if selected and selected not in installed and selected + ':latest' not in installed:
                    raise HTTPException(400, f'Model {selected} is not installed. Download it from Local AI setup first.')
        for f in files:
            ext = Path(f.filename or "").suffix.lower()
            if ext not in ALLOWED_EXT:
                raise HTTPException(400, f"unsupported file type '{ext or '(none)'}' for {f.filename!r}; allowed: {sorted(ALLOWED_EXT)}")

        job = store.create(notes=notes.strip(), machine_id=machine_id, mode=mode,
                           options=settings.model_dump(), setup_id=setup_id)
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

    @api.post("/jobs/{job_id}/confirm")
    def post_confirmation(job_id: str, body: ConfirmBody):
        job = _job(job_id)
        try:
            store.post_confirmation(job, body.model_dump())
        except ValueError as e:
            raise HTTPException(409, str(e))
        return {"ok": True}

    @api.get("/jobs/{job_id}/pages/{name}")
    def get_page(job_id: str, name: str):
        job = _job(job_id)
        path = job.dir / "artifacts" / name
        if not re.fullmatch(r"drawing-page-\d{1,2}\.png", name) or not path.is_file():
            raise HTTPException(404, "drawing page not found")
        return FileResponse(path, media_type="image/png")

    @api.get("/jobs/{job_id}/nc")
    def get_nc(job_id: str):
        job = _job(job_id)
        nc = (job.result or {}).get("nc_text")
        if not nc:
            raise HTTPException(404, "no NC program for this job")
        if not approval_valid(job.result or {}):
            raise HTTPException(409, 'Complete human simulation review before exporting NC. Diagnostic ZIP is available separately.')
        return PlainTextResponse(nc, headers={"Content-Disposition": f'inline; filename="{job.id}.nc"'})

    @api.get("/jobs/{job_id}/report")
    def get_report(job_id: str):
        job = _job(job_id)
        report = (job.result or {}).get("verification")
        if report is None:
            raise HTTPException(404, "no verification report for this job")
        return JSONResponse(report)

    @api.get('/jobs/{job_id}/setup-sheet')
    def get_setup_sheet(job_id: str, download: bool = False):
        """Open to read before approval: it holds no program, and says on top whether the job may be run."""
        job = _job(job_id)
        if not job.finished:
            raise HTTPException(409, 'Wait for the job to finish')
        if not (job.result or {}).get('nc_text'):
            raise HTTPException(404, 'This job has no NC program, so there is no setup sheet')
        page = setup_sheet_html(job.result, mode=job.mode, setup_id=job.setup_id, job_id=job.id, files=job.files,
                                approval_current=approval_valid(job.result))
        disposition = 'attachment' if download else 'inline'
        return HTMLResponse(page, headers={
            'Content-Disposition': f'{disposition}; filename="SwissNC-{job.id}-setup-sheet.html"',
            'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'"})

    @api.get('/jobs/{job_id}/inputs/{name}')
    def get_input(job_id: str, name: str):
        job = _job(job_id)
        path = next((p for p in job.files if p.name == name), None)
        if path is None or not path.is_file():
            raise HTTPException(404, 'Input not found')
        media = {'.pdf': 'application/pdf', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                 '.dxf': 'image/vnd.dxf'}  # downloads, so it opens in the CAD program
        return FileResponse(path, media_type=media.get(path.suffix.lower(), 'text/plain'))

    @api.post('/jobs/{job_id}/approve')
    def approve_job(job_id: str, body: ApprovalBody):
        job = _job(job_id)
        if job.status != 'done' or not job.result:
            raise HTTPException(409, 'Job has not completed')
        with store._lock:
            try:
                job.result['approval'] = approve(job.result, body.reviewer, body.nc_sha256, body.acknowledgements)
            except ValueError as e:
                raise HTTPException(409, str(e))
            store._persist(job)
        return job.result['approval']

    @api.get('/jobs/{job_id}/bundle')
    def bundle(job_id: str):
        job = _job(job_id)
        if not job.finished:
            raise HTTPException(409, 'Wait for the job to finish')
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('READ_ME.txt', 'SwissNC engineering evaluation bundle. Programs are diagnostic drafts unless a matching review record is present.\n'
                             'HEAD1 turning only. No production release, no full-machine collision model, no HEAD2.\n'
                             'Includes original drawings and material notes. Share only with intended reviewers.\n')
            archive.writestr('job.json', json.dumps(job.public_dict(), indent=2))
            for folder in ('inputs', 'artifacts'):
                for path in sorted((job.dir / folder).glob('*')):
                    if path.is_file():
                        archive.write(path, f'{folder}/{path.name}')
            if job.result:
                archive.writestr('latest_result.json', json.dumps(job.result, indent=2))
        return Response(buf.getvalue(), media_type='application/zip',
                        headers={'Content-Disposition': f'attachment; filename="SwissNC-{job.id}-review.zip"'})

    app.include_router(api)

    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
    return app


app = create_app()
