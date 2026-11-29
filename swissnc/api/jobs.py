"""Job store for the web API.

* In-memory dict of jobs, mirrored to ``data/jobs/<id>/job.json``.
* One worker thread per job runs ``swissnc.pipeline.run_job``.
* ``emit`` appends the event to the job history and fans it out to every SSE
  subscriber queue; ``ask`` and ``confirm`` park the worker on a ``threading.Event``
  until the UI posts answers or the checked values.
* If ``swissnc.orchestrator`` cannot be imported a stub run is used; with
  ``SWISSNC_FAKE_PIPELINE=1`` a fake end-to-end run (with one question) is used.
"""
from __future__ import annotations

import importlib
import json
import os
import queue
import shutil
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from ..pipeline import JobInputs
from ..schemas import (
    CheckResult,
    Dim,
    Feature,
    FeatureKind,
    Finding,
    JobResult,
    JobStage,
    OpKind,
    Operation,
    OperationPlan,
    PipelineEvent,
    ProfilePoint,
    Question,
    RequirementsManifest,
    Status,
    VerificationReport,
)

DEFAULT_MACHINE_ID = "star_sv32jii_fanuc18itb"
STATUSES = ("queued", "running", "waiting_for_answers", "waiting_for_confirmation", "done", "failed")
ACTIVE_STATUSES = ("queued", "running", "waiting_for_answers", "waiting_for_confirmation")

# Sentinel pushed to subscriber queues when a job finishes.
_DONE = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Job:
    id: str
    created: str
    dir: Path
    files: list[Path] = field(default_factory=list)
    notes: str = ""
    machine_id: str = DEFAULT_MACHINE_ID
    mode: str = "generate"
    status: str = "queued"
    stage: str = JobStage.queued.value
    questions: list[dict] = field(default_factory=list)
    confirm_request: Optional[dict] = None  # values waiting to be checked against the drawing
    result: Optional[dict] = None
    error: Optional[str] = None
    summary: str = ""
    finished_at: Optional[str] = None
    events: list[dict] = field(default_factory=list)
    options: dict = field(default_factory=dict)
    setup_id: str = 'default'

    # runtime only (not persisted)
    subscribers: list[queue.Queue] = field(default_factory=list)
    answer_event: threading.Event = field(default_factory=threading.Event)
    answers: dict[str, str] = field(default_factory=dict)
    proceed_with_defaults: bool = False
    confirm_event: threading.Event = field(default_factory=threading.Event)
    confirm_response: Optional[dict] = None

    @property
    def finished(self) -> bool:
        return self.status in ("done", "failed")

    # -- serialisation -------------------------------------------------------
    def summary_dict(self) -> dict:
        return {
            "id": self.id,
            "created": self.created,
            "status": self.status,
            "stage": self.stage,
            "mode": self.mode,
            "machine_id": self.machine_id,
            "summary": self.summary,
            "release": (self.result or {}).get("release"),
        }

    def public_dict(self) -> dict:
        d = self.summary_dict()
        d.update(
            {
                "notes": self.notes,
                "files": [p.name for p in self.files],
                "questions": self.questions,
                "confirm_request": self.confirm_request,
                "result": self.result,
                "error": self.error,
                "finished_at": self.finished_at,
                "event_count": len(self.events),
                "options": self.options,
                "setup_id": self.setup_id,
            }
        )
        return d

    def persist_dict(self) -> dict:
        d = self.public_dict()
        d["files"] = [str(p) for p in self.files]
        d["events"] = self.events
        return d


class JobStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()
        self._load_existing()

    # -- persistence ---------------------------------------------------------
    def _load_existing(self) -> None:
        for jf in sorted(self.root.glob("*/job.json")):
            try:
                d = json.loads(jf.read_text(encoding="utf-8"))
                job = Job(
                    id=d["id"],
                    created=d.get("created", ""),
                    dir=jf.parent,
                    files=[Path(p) for p in d.get("files", [])],
                    notes=d.get("notes", ""),
                    machine_id=d.get("machine_id", DEFAULT_MACHINE_ID),
                    mode=d.get("mode", "generate"),
                    status=d.get("status", "failed"),
                    stage=d.get("stage", JobStage.failed.value),
                    result=d.get("result"),
                    error=d.get("error"),
                    summary=d.get("summary", ""),
                    finished_at=d.get("finished_at"),
                    events=d.get("events", []),
                    options=d.get('options', {}),
                    setup_id=d.get('setup_id', 'default'),
                )
                if job.status in ACTIVE_STATUSES:
                    # The worker thread died with the previous process.
                    job.status = "failed"
                    job.stage = JobStage.failed.value
                    job.error = "server restarted while the job was running"
                    job.finished_at = job.finished_at or _now_iso()
                    self._persist(job)
                self._jobs[job.id] = job
            except Exception as e:  # corrupt job.json: skip, never crash startup
                print(f"[jobs] skipping {jf}: {e}")

    def _persist(self, job: Job) -> None:
        tmp = job.dir / "job.json.tmp"
        tmp.write_text(json.dumps(job.persist_dict(), indent=1), encoding="utf-8")
        os.replace(tmp, job.dir / "job.json")

    # -- CRUD ---------------------------------------------------------------
    def create(self, notes: str, machine_id: str, mode: str, options=None, setup_id='default') -> Job:
        job_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        job_dir = self.root / job_id
        (job_dir / "inputs").mkdir(parents=True, exist_ok=False)
        job = Job(id=job_id, created=_now_iso(), dir=job_dir, notes=notes, machine_id=machine_id, mode=mode,
                  options=options or {}, setup_id=setup_id)
        with self._lock:
            self._jobs[job_id] = job
            self._persist(job)
        return job

    def discard(self, job: Job) -> None:
        """Remove a job that failed before it started (e.g. upload rejected)."""
        with self._lock:
            self._jobs.pop(job.id, None)
        shutil.rmtree(job.dir, ignore_errors=True)

    def get(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self) -> list[dict]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda j: j.created, reverse=True)
            return [j.summary_dict() for j in jobs]

    # -- events -------------------------------------------------------------
    def emit(self, job: Job, event: PipelineEvent | dict) -> None:
        ev = event.model_dump(mode="json") if isinstance(event, PipelineEvent) else dict(event)
        ev.setdefault("ts", _now_iso())
        with self._lock:
            job.events.append(ev)
            idx = len(job.events) - 1
            if ev.get("type") == "stage" and ev.get("stage"):
                job.stage = ev["stage"]
                self._persist(job)
            for q in list(job.subscribers):
                q.put((idx, ev))

    def subscribe(self, job: Job, after: int = -1) -> tuple[list[tuple[int, dict]], Optional[queue.Queue], bool]:
        """Return (history since `after`, queue or None, finished). Atomic w.r.t. emit()."""
        with self._lock:
            history = [(i, ev) for i, ev in enumerate(job.events) if i > after]
            if job.finished:
                return history, None, True
            q: queue.Queue = queue.Queue()
            job.subscribers.append(q)
            return history, q, False

    def unsubscribe(self, job: Job, q: Optional[queue.Queue]) -> None:
        if q is None:
            return
        with self._lock:
            if q in job.subscribers:
                job.subscribers.remove(q)

    # -- questions ----------------------------------------------------------
    def ask(self, job: Job, questions: list[Question]) -> dict[str, str]:
        """Called from the worker thread. Blocks until answers are posted."""
        qdicts = [q.model_dump(mode="json") for q in questions]
        with self._lock:
            job.questions = qdicts
            job.answers = {}
            job.proceed_with_defaults = False
            job.answer_event.clear()
            job.status = "waiting_for_answers"
            self._persist(job)
        self.emit(
            job,
            PipelineEvent(
                type="question",
                stage=JobStage.clarify,
                message=f"{len(qdicts)} question(s) need your input",
                data={"questions": qdicts},
            ),
        )
        job.answer_event.wait()
        with self._lock:
            answers = dict(job.answers)
            proceed = job.proceed_with_defaults
            if proceed:
                for q in questions:
                    if q.id not in answers and q.default_if_unanswered is not None:
                        answers[q.id] = q.default_if_unanswered
            job.questions = []
            job.status = "running"
            self._persist(job)
        self.emit(
            job,
            PipelineEvent(
                type="log",
                stage=JobStage.clarify,
                message="answers received" + (" (proceeding with defaults)" if proceed else ""),
                data={"answers": answers},
            ),
        )
        return answers

    def post_answers(self, job: Job, answers: dict[str, str], proceed_with_defaults: bool) -> None:
        with self._lock:
            if job.status != "waiting_for_answers":
                raise ValueError("job is not waiting for answers")
            job.answers = {str(k): str(v) for k, v in answers.items()}
            job.proceed_with_defaults = bool(proceed_with_defaults)
            job.answer_event.set()

    # -- confirm ------------------------------------------------------------
    def confirm(self, job: Job, request: dict) -> dict | None:
        """Called from the worker thread. Blocks until a person's check is posted."""
        with self._lock:
            job.confirm_request = request
            job.confirm_response = None
            job.confirm_event.clear()
            job.status = "waiting_for_confirmation"
            self._persist(job)
        open_count = sum(item["open"] for item in request["items"])
        self.emit(job, PipelineEvent(type="confirm", stage=JobStage.confirm,
                                     message=f"{open_count} value(s) to check against the drawing"))
        job.confirm_event.wait()
        with self._lock:
            response = job.confirm_response
            job.confirm_request = None
            job.status = "running"
            self._persist(job)
        return response

    def post_confirmation(self, job: Job, response: dict) -> None:
        with self._lock:
            if job.status != "waiting_for_confirmation" or job.confirm_event.is_set():
                raise ValueError("job is not waiting for values to be confirmed")
            if not response.get("skip"):
                known = {item["key"] for item in job.confirm_request["items"]}
                unknown = sorted(set(response.get("values") or {}) - known)
                if unknown:
                    raise ValueError(f"unknown value(s): {', '.join(unknown)}")
                anything = response.get("values") or response.get("material_confirmed") or response.get("complete")
                if anything and not str(response.get("reviewer") or "").strip():
                    raise ValueError("Enter your name to confirm values.")
            job.confirm_response = response
            job.confirm_event.set()

    # -- lifecycle ----------------------------------------------------------
    def start(self, job: Job) -> None:
        t = threading.Thread(target=self._run, args=(job,), name=f"job-{job.id}", daemon=True)
        t.start()

    def _finish(self, job: Job, result: Optional[JobResult] = None, error: Optional[str] = None) -> None:
        with self._lock:
            if result is not None:
                job.result = result.model_dump(mode="json")
                job.summary = result.summary
                job.status = 'failed' if result.error else 'done'
                job.error = result.error
                job.stage = JobStage.failed.value if result.error else JobStage.done.value
            else:
                job.error = error or "unknown error"
                job.status = "failed"
                job.stage = JobStage.failed.value
                job.summary = job.summary or f"failed: {job.error}"
            job.questions = []
            job.confirm_request = None
            job.finished_at = _now_iso()
            self._persist(job)
            for q in list(job.subscribers):
                q.put(_DONE)
            job.subscribers.clear()

    def _run(self, job: Job) -> None:
        with self._lock:
            job.status = "running"
            self._persist(job)

        emit: Callable[[PipelineEvent], None] = lambda ev: self.emit(job, ev)
        ask: Callable[[list[Question]], dict[str, str]] = lambda qs: self.ask(job, qs)
        confirm: Callable[[dict], Optional[dict]] = lambda request: self.confirm(job, request)
        inputs = JobInputs(
            job_dir=job.dir,
            files=list(job.files),
            notes=job.notes,
            machine_id=job.machine_id,
            mode=job.mode,
            model=os.environ.get("SWISSNC_MODEL") or None,
            options=job.options,
            setup_id=job.setup_id,
        )
        try:
            if os.environ.get("SWISSNC_FAKE_PIPELINE") == "1":
                result = fake_pipeline(inputs, emit, ask)
            else:
                try:
                    importlib.import_module("swissnc.orchestrator")
                except ImportError as e:
                    emit(PipelineEvent(type="log", stage=JobStage.ingest, message=f"orchestrator not available ({e}); running stub"))
                    result = stub_pipeline(inputs, emit, ask)
                else:
                    from ..pipeline import run_job

                    result = run_job(inputs, emit, ask, confirm)
            self._finish(job, result=result)
        except Exception as e:  # noqa: BLE001 - the worker must never die silently
            tb = traceback.format_exc()
            try:
                self.emit(job, PipelineEvent(type="error", message=f"{type(e).__name__}: {e}", data={"traceback": tb}))
            finally:
                self._finish(job, error=f"{type(e).__name__}: {e}")


# --------------------------------------------------------------------------- fallbacks
def stub_pipeline(inputs: JobInputs, emit, ask) -> JobResult:
    """Used when swissnc.orchestrator cannot be imported."""
    emit(PipelineEvent(type="stage", stage=JobStage.ingest, message="Ingesting inputs"))
    for p in inputs.files:
        emit(PipelineEvent(type="log", stage=JobStage.ingest, message=f"received {p.name}"))
    emit(PipelineEvent(type="stage", stage=JobStage.done, message="Orchestrator not available; nothing to run"))
    return JobResult(release=Status.NOT_RUN, summary="orchestrator not available")


SAMPLE_NC = """%
O1234 (SAMPLE PART - FAKE PIPELINE)
(STAR SV-32JII / FANUC 18i-TB)
G50 S6000
T0101 (OD TURN)
G97 S4500 M03
G00 X0.520 Z0.030 M08
G01 Z0.0 F0.002
X-0.020 F0.001
G00 Z0.030
X0.480
G01 Z-0.750 F0.0025
X0.520
G00 Z0.030
T0303 (CUTOFF)
G00 X0.520 Z-0.800
G01 X-0.020 F0.0015
G00 X0.520 M09
M30
%
"""

SAMPLE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 140" width="100%" style="max-width:640px">'
    '<line x1="20" y1="70" x2="380" y2="70" stroke="#888" stroke-dasharray="6 4"/>'
    '<polyline points="60,40 60,20 300,20 300,70" fill="none" stroke="#2f80ed" stroke-width="2"/>'
    '<polyline points="60,100 60,120 300,120 300,70" fill="none" stroke="#2f80ed" stroke-width="2"/>'
    '<polyline points="40,10 60,40" fill="none" stroke="#e0a000" stroke-width="1.5" stroke-dasharray="3 3"/>'
    '<text x="24" y="132" font-size="10" fill="#888">Z0</text>'
    '<text x="290" y="132" font-size="10" fill="#888">Z-0.750</text>'
    '<text x="150" y="14" font-size="10" fill="#888">placeholder backplot (fake pipeline)</text>'
    "</svg>"
)


def fake_pipeline(inputs: JobInputs, emit, ask) -> JobResult:
    """End-to-end fake run used to exercise the API and UI (SWISSNC_FAKE_PIPELINE=1)."""
    delay = float(os.environ.get("SWISSNC_FAKE_DELAY", "0.3"))

    def step(ev: PipelineEvent):
        emit(ev)
        time.sleep(delay)

    step(PipelineEvent(type="stage", stage=JobStage.ingest, message="Ingesting inputs"))
    for p in inputs.files:
        size = p.stat().st_size if p.exists() else 0
        step(PipelineEvent(type="log", stage=JobStage.ingest, message=f"loaded {p.name} ({size} bytes)"))
    if inputs.notes:
        step(PipelineEvent(type="log", stage=JobStage.ingest, message=f"notes: {inputs.notes[:120]}"))

    step(PipelineEvent(type="stage", stage=JobStage.requirements, message="Extracting requirements from drawing"))
    step(PipelineEvent(type="llm", stage=JobStage.requirements, message="[claude] drawing shows a 0.480 dia pin, 0.750 long, 0.020 x 45deg chamfer; tolerance block +/-0.005", data={"model": inputs.model or "fake"}))
    step(PipelineEvent(type="log", stage=JobStage.requirements, message="2 features extracted, 1 open question"))

    step(PipelineEvent(type="stage", stage=JobStage.clarify, message="Clarifying open questions"))
    answers = ask(
        [
            Question(
                id="q_material",
                text="What is the bar material and condition?",
                why="Material drives SFM/feed selection and the coolant strategy; the drawing title block is unreadable.",
                feature_ids=["f1"],
                default_if_unanswered="303 stainless, annealed",
            )
        ]
    )
    material = answers.get("q_material") or "unknown"
    step(PipelineEvent(type="log", stage=JobStage.clarify, message=f"material set to: {material}"))

    step(PipelineEvent(type="stage", stage=JobStage.plan, message="Planning operations"))
    step(PipelineEvent(type="llm", stage=JobStage.plan, message="[claude] single-pass turn to 0.480, chamfer, cutoff at Z-0.800"))
    step(PipelineEvent(type="stage", stage=JobStage.post, message="Posting FANUC 18i-TB program"))
    step(PipelineEvent(type="artifact", stage=JobStage.post, message="nc program generated", data={"lines": SAMPLE_NC.count("\n")}))
    step(PipelineEvent(type="stage", stage=JobStage.verify, message="Running deterministic checks"))
    step(PipelineEvent(type="log", stage=JobStage.verify, message="syntax check PASS"))
    step(PipelineEvent(type="log", stage=JobStage.verify, message="profile deviation FAIL (0.012 in at chamfer)"))
    step(PipelineEvent(type="stage", stage=JobStage.gate, message="Release gate"))

    manifest = RequirementsManifest(
        part_name="sample pin",
        drawing_ref="FAKE-001",
        material=material,
        stock_diameter=Dim(value=0.500, source="assumed", confidence=0.6),
        overall_length=Dim(value=0.750, plus=0.005, minus=0.005),
        features=[
            Feature(id="f1", kind=FeatureKind.od_cylinder, description="main OD", z_start=Dim(value=0.0), z_end=Dim(value=-0.750), diameter=Dim(value=0.480, plus=0.002, minus=0.002)),
            Feature(id="f2", kind=FeatureKind.chamfer, description="front chamfer", z_start=Dim(value=0.0), z_end=Dim(value=-0.020), diameter=Dim(value=0.440), diameter_end=Dim(value=0.480), angle_deg=Dim(value=45, source="assumed", confidence=0.7)),
        ],
    )
    plan = OperationPlan(
        machine_id=inputs.machine_id,
        operations=[
            Operation(id="op1", kind=OpKind.face, tool_id="T0101", description="face front", z=0.0, rpm=4500, feed_ipr=0.001),
            Operation(
                id="op2",
                kind=OpKind.turn_profile,
                tool_id="T0101",
                feature_ids=["f1", "f2"],
                description="turn profile",
                rpm=4500,
                feed_ipr=0.0025,
                profile=[
                    ProfilePoint(z=0.0, x_dia=0.440, feature_id="f2"),
                    ProfilePoint(z=-0.020, x_dia=0.480, feature_id="f2"),
                    ProfilePoint(z=-0.750, x_dia=0.480, feature_id="f1"),
                ],
            ),
            Operation(id="op3", kind=OpKind.cutoff, tool_id="T0303", description="cut off", z=-0.800, rpm=3000, feed_ipr=0.0015),
        ],
        assumptions=["stock diameter 0.500 assumed"],
    )
    report = VerificationReport(
        machine_id=inputs.machine_id,
        checks=[
            CheckResult(id="syntax", title="FANUC syntax and modal state", status=Status.PASS, summary="All blocks parsed; modal state consistent."),
            CheckResult(
                id="profile",
                title="Profile deviation vs. requirements",
                status=Status.FAIL,
                summary="Chamfer start diameter deviates 0.012 in from the manifest.",
                findings=[
                    Finding(block="N-", message="Chamfer start X0.440 vs required X0.452", severity="error", data={"deviation_in": 0.012}),
                    Finding(block="N-", message="Consider verifying tool nose radius compensation", severity="info"),
                ],
            ),
        ],
        release=Status.FAIL,
        release_reasons=["profile: Chamfer start diameter deviates 0.012 in from the manifest."],
        verdict="NO_GO",
        verdict_reasons=["Finished profile: chamfer start diameter deviates 0.012 in from the manifest."],
        backplot_svg=SAMPLE_SVG,
        profile_deviation_max_in=0.012,
        software_version="fake",
    )
    step(PipelineEvent(type="log", stage=JobStage.gate, message="release FAIL: 1 blocking check failed"))
    return JobResult(
        manifest=manifest,
        plan=plan,
        nc_text=SAMPLE_NC,
        verification=report,
        iterations=1,
        release=Status.FAIL,
        summary="Fake pipeline run: NC generated, 1 of 2 checks failed (profile deviation).",
    )
