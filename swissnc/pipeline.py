"""Pipeline contract used by the web API.

    run_job(inputs, emit, ask, confirm) -> JobResult

* `inputs`  : JobInputs (uploaded files, free-text notes, machine id, options)
* `emit`    : callable(PipelineEvent) used to stream progress to the UI
* `ask`     : callable(list[Question]) -> dict[question_id, answer]; blocks until the
              user answers (the API layer implements the waiting). May return {} when
              the caller chooses to proceed with defaults.
* `confirm` : optional callable(request dict) -> response dict or None; blocks until a person has
              checked the open values against the drawing (see swissnc/confirm.py). Without it, or
              when it returns None, unconfirmed values stay open and the verdict asks about them.

The implementation lives in swissnc/orchestrator.py; this module only defines the
input record and re-exports run_job so the API never imports LLM code directly.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .schemas import JobResult, PipelineEvent, Question


@dataclass
class JobInputs:
    job_dir: Path
    files: list[Path]  # drawings (pdf/png/jpg), optional STEP, optional reference .nc
    notes: str = ""
    machine_id: str = "star_sv32jii_fanuc18itb"
    setup_id: str = "default"
    mode: str = "generate"  # "generate" (drawing -> NC) | "audit" (verify an uploaded NC)
    max_iterations: int = 3
    model: str | None = None
    options: dict = field(default_factory=dict)


EmitFn = Callable[[PipelineEvent], None]
AskFn = Callable[[list[Question]], dict[str, str]]
ConfirmFn = Callable[[dict], "dict | None"]


def run_job(inputs: JobInputs, emit: EmitFn, ask: AskFn, confirm: ConfirmFn | None = None) -> JobResult:
    from .orchestrator import run_job as _run

    return _run(inputs, emit, ask, confirm)
