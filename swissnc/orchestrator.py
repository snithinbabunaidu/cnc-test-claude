"""Job orchestration: the loop that turns uploads into a verified program (or an honest FAIL).

generate mode
  ingest -> requirements (model, vision) -> clarify (questions to the user) -> [plan (model) ->
  post (deterministic) -> verify (deterministic) -> critique (model)] x N -> gate -> report

audit mode
  ingest -> requirements (model, from drawing if given) -> verify the uploaded NC -> critique -> gate

The model never emits NC and never decides release. Every iteration is recorded with hashes.
"""
from __future__ import annotations

import json
import traceback
from pathlib import Path

from .agents.agents import Critique, critique_program, extract_requirements, plan_operations
from .llm.client import LLM
from .pipeline import AskFn, EmitFn, JobInputs
from .planner_default import default_plan
from .post.fanuc18itb import post_process
from .schemas import (JobResult, JobStage, OperationPlan, PipelineEvent, Question, RequirementsManifest, Status,
                      VerificationReport)
from .verify import decide_release, load_machine, report_markdown, verify_program

DRAWING_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif"}
NC_EXT = {".nc", ".txt", ".eia", ".mpf", ".ncf", ".prg"}


def _stage(emit: EmitFn, stage: JobStage, msg: str, **data):
    emit(PipelineEvent(type="stage", stage=stage, message=msg, data=data))


def _log(emit: EmitFn, stage: JobStage, msg: str, **data):
    emit(PipelineEvent(type="log", stage=stage, message=msg, data=data))


def _usage(llm: LLM | None) -> dict:
    if llm is None:
        return {"usage": None}
    return {"usage": {k: v for k, v in llm.usage.__dict__.items() if k != "log"} | {"log": llm.usage.log[-10:]}}


def _save(job_dir: Path, name: str, text: str):
    (job_dir / "artifacts").mkdir(parents=True, exist_ok=True)
    (job_dir / "artifacts" / name).write_text(text, encoding="utf-8")


def run_job(inputs: JobInputs, emit: EmitFn, ask: AskFn) -> JobResult:
    result = JobResult()
    job_dir = Path(inputs.job_dir)
    machine = load_machine(inputs.machine_id)
    setup = (machine.get("setups") or {}).get(inputs.setup_id) or {}
    drawings = [f for f in inputs.files if f.suffix.lower() in DRAWING_EXT]
    ncs = [f for f in inputs.files if f.suffix.lower() in NC_EXT]
    manifests = [f for f in inputs.files if f.suffix.lower() == ".json"]
    have_key = LLM.configured()
    use_model_planner = have_key and inputs.options.get("planner", "model") != "deterministic"
    llm = LLM(model=inputs.model, log=lambda s: _log(emit, JobStage.requirements, s)) if have_key else None
    stage = JobStage.ingest
    _stage(emit, stage, (f"{len(drawings)} drawing(s), {len(ncs)} NC file(s), {len(manifests)} manifest(s), "
                         f"machine {inputs.machine_id}, mode {inputs.mode}, model {'on' if have_key else 'OFF (no key)'}"))

    try:
        # ------------------------------------------------------------ requirements
        manifest: RequirementsManifest | None = None
        if manifests:
            stage = JobStage.requirements
            manifest = RequirementsManifest.model_validate_json(manifests[0].read_text(encoding="utf-8"))
            _stage(emit, stage, f"requirements taken from {manifests[0].name}: {len(manifest.features)} features (no model needed)")
            _save(job_dir, "manifest_v1.json", manifest.model_dump_json(indent=2))
            emit(PipelineEvent(type="artifact", stage=stage, message="manifest", data={"manifest": manifest.model_dump(mode="json")}))
            result.manifest = manifest
        elif (drawings or inputs.notes.strip()) and not have_key:
            _stage(emit, JobStage.requirements, "no model key: the drawing cannot be read automatically. Enter the requirements in the form "
                                                "(or upload a manifest.json) and run again.")
            if inputs.mode == "generate":
                result.summary = "no requirements: without a model key, use the manual requirements form"
                result.release = Status.NOT_RUN
                emit(PipelineEvent(type="done", stage=JobStage.done, message=result.summary))
                return result
        elif drawings or inputs.notes.strip():
            stage = JobStage.requirements
            _stage(emit, stage, "reading the drawing with the model (structured extraction)")
            manifest = extract_requirements(llm, inputs.files, inputs.notes, machine, setup)
            _save(job_dir, "manifest_v1.json", manifest.model_dump_json(indent=2))
            _log(emit, stage, f"{len(manifest.features)} features, {len(manifest.questions)} question(s)")
            emit(PipelineEvent(type="artifact", stage=stage, message="manifest", data={"manifest": manifest.model_dump(mode="json")}))

            # -------------------------------------------------------- clarify
            stage = JobStage.clarify
            rounds = 0
            while manifest.questions and rounds < 2:
                rounds += 1
                qs: list[Question] = manifest.questions
                _stage(emit, stage, f"{len(qs)} question(s) for you", questions=[q.model_dump(mode="json") for q in qs])
                emit(PipelineEvent(type="question", stage=stage, message="answers needed",
                                   data={"questions": [q.model_dump(mode="json") for q in qs]}))
                answers = ask(qs) or {}
                if not answers:
                    _log(emit, stage, "no answers; proceeding with the manifest as extracted (unanswered questions stay open)")
                    break
                _log(emit, stage, f"{len(answers)} answer(s) received; revising the manifest")
                manifest = extract_requirements(llm, inputs.files, inputs.notes, machine, setup, prior=manifest, answers=answers)
                _save(job_dir, f"manifest_v{rounds + 1}.json", manifest.model_dump_json(indent=2))
                emit(PipelineEvent(type="artifact", stage=stage, message="manifest", data={"manifest": manifest.model_dump(mode="json")}))
            result.manifest = manifest
        else:
            _log(emit, stage, "no drawing or notes supplied: requirements UNKNOWN; geometry checks will be UNKNOWN")

        # ------------------------------------------------------------ audit mode
        if inputs.mode == "audit":
            if not ncs:
                raise RuntimeError("audit mode needs an uploaded NC file")
            nc_text = ncs[0].read_text(errors="replace")
            stage = JobStage.verify
            _stage(emit, stage, f"verifying {ncs[0].name} against the manifest and machine model")
            rep = verify_program(nc_text, manifest, inputs.machine_id, inputs.setup_id, title=ncs[0].name)
            _save(job_dir, "verification.md", report_markdown(rep))
            result.nc_text = nc_text
            result.verification = rep
            for c in rep.checks:
                _log(emit, stage, f"{c.status.value:11s} {c.title}: {c.summary}")
            if manifest is not None and llm is not None:
                stage = JobStage.critique
                _stage(emit, stage, "independent critique by the model")
                try:
                    result.critique = critique_program(llm, manifest, setup, nc_text, rep).model_dump(mode="json")
                except Exception as e:  # critique is advisory; never blocks
                    _log(emit, stage, f"critique failed: {e}")
            result.release = rep.release
            result.summary = f"audit: release {rep.release.value}; " + "; ".join(rep.release_reasons[:4])
            _stage(emit, JobStage.gate, result.summary)
            emit(PipelineEvent(type="done", stage=JobStage.done, message=result.summary, data=_usage(llm)))
            return result

        # ------------------------------------------------------------ generate loop
        if manifest is None:
            raise RuntimeError("generate mode needs a drawing (or notes describing the part)")
        plan: OperationPlan | None = None
        rep: VerificationReport | None = None
        crit: Critique | None = None
        nc_text = ""
        max_it = max(1, inputs.max_iterations) if use_model_planner else 1
        for it in range(1, max_it + 1):
            result.iterations = it
            stage = JobStage.plan
            if use_model_planner:
                _stage(emit, stage, f"iteration {it}: planning operations with the model" + (" (revising after findings)" if plan else ""))
                plan = plan_operations(llm, manifest, machine, setup, previous=plan, report=rep, critique=crit)
            else:
                _stage(emit, stage, "planning operations deterministically (no model)")
                plan = default_plan(manifest, machine, setup, inputs.notes)
            for a in plan.assumptions:
                _log(emit, stage, "assumption: " + a)
            _save(job_dir, f"plan_v{it}.json", plan.model_dump_json(indent=2))
            _log(emit, stage, f"{len(plan.operations)} operation(s); unfulfilled: {plan.unfulfilled_feature_ids or 'none'}")
            emit(PipelineEvent(type="artifact", stage=stage, message="plan", data={"plan": plan.model_dump(mode="json")}))

            stage = JobStage.post
            _stage(emit, stage, "postprocessing (deterministic)")
            nc_text, coverage = post_process(plan, machine, setup, program_number=3300 + it)
            _save(job_dir, f"program_v{it}.nc", nc_text)
            covered = {fid for ids in coverage.values() for fid in ids}
            _log(emit, stage, f"{nc_text.count(chr(10))} lines; operations emitted: {list(coverage.keys())}")

            stage = JobStage.verify
            _stage(emit, stage, "simulating and checking the emitted program (deterministic)")
            unf = {fid: next((a for a in plan.assumptions if a.startswith(fid + " unfulfilled: ")), "declared by the plan")
                   for fid in plan.unfulfilled_feature_ids}
            unf = {k: v.split("unfulfilled: ", 1)[-1] for k, v in unf.items()}
            rep = verify_program(nc_text, manifest, inputs.machine_id, inputs.setup_id, covered_feature_ids=covered,
                                 title=f"iteration {it}", assume_start_at_reference=True, unfulfilled=unf)
            _save(job_dir, f"verification_v{it}.md", report_markdown(rep))
            for c in rep.checks:
                _log(emit, stage, f"{c.status.value:11s} {c.title}: {c.summary}")
            emit(PipelineEvent(type="artifact", stage=stage, message="verification", data={"release": rep.release.value}))

            if llm is not None:
                stage = JobStage.critique
                _stage(emit, stage, "independent critique by the model (advisory)")
                try:
                    crit = critique_program(llm, manifest, setup, nc_text, rep)
                    _log(emit, stage, f"critic: {crit.one_line_verdict} ({len(crit.findings)} finding(s))")
                except Exception as e:
                    crit = None
                    _log(emit, stage, f"critique failed: {e}")

            # stop when the deterministic gate passes, or when the only blockers are unfulfilled features
            blockers = [c for c in rep.checks if c.blocks_release and c.status not in (Status.PASS, Status.WARN)]
            only_coverage = all(c.id in ("coverage", "requirements", "cutting_params") for c in blockers)
            if rep.release == Status.PASS or (only_coverage and plan.unfulfilled_feature_ids):
                break
            if it < inputs.max_iterations:
                _log(emit, stage, f"release {rep.release.value}: feeding {sum(len(c.findings) for c in blockers)} finding(s) back to the planner")

        result.plan = plan
        result.nc_text = nc_text
        result.verification = rep
        result.critique = crit.model_dump(mode="json") if crit else None
        stage = JobStage.gate
        result.release, reasons = decide_release(rep.checks) if rep else (Status.NOT_RUN, [])
        unf = f"; unfulfilled features: {', '.join(plan.unfulfilled_feature_ids)}" if plan and plan.unfulfilled_feature_ids else ""
        result.summary = f"release {result.release.value} after {result.iterations} iteration(s){unf}. " + "; ".join(reasons[:4])
        _stage(emit, stage, result.summary)
        emit(PipelineEvent(type="done", stage=JobStage.done, message=result.summary, data=_usage(llm)))
        return result
    except Exception as e:
        tb = traceback.format_exc()
        _save(job_dir, "error.txt", tb)
        emit(PipelineEvent(type="error", stage=stage, message=f"{type(e).__name__}: {e}", data={"traceback": tb[-4000:]}))
        result.summary = f"failed in {stage.value}: {e}"
        result.release = Status.NOT_RUN
        return result
