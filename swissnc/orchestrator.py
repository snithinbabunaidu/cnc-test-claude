"""Local drawing -> structured plan -> NC -> independent review -> simulation."""
from __future__ import annotations
import copy
import hashlib
import json
import traceback
from dataclasses import asdict
from pathlib import Path

from .agents.agents import critique_program, extract_requirements, plan_operations, review_extraction
from .checks.confirmation import open_items
from .checks.drawing_text import check_drawing_text, pdf_text
from .checks.dxf_dimensions import check_dxf, fill_from_dxf, shown_values
from .checks.geometry import check_geometry
from .confirm import apply_review, as_machine_read, confirm_request
from .drawing_pages import prepare
from .dxf import read_dxf
from .llm.local import LocalLLM
from .pipeline import JobInputs
from .planner_default import default_plan
from .post.fanuc18itb import post_process
from .requirements import inches
from .schemas import CheckResult, Finding, JobResult, JobStage, PipelineEvent, RequirementsManifest, Status
from .settings import read_settings
from .setup_sheet import setup_sheet_html
from .verify import finalize, load_machine, report_markdown, verify_program

DRAWING_EXT = {'.pdf', '.png', '.jpg', '.jpeg'}
NC_EXT = {'.nc', '.txt'}


def drawing_checks(manifest, drawings, notes, log, dxf=()):
    """Compare the requirements, still in the drawing's units, with the text printed in any PDF drawing
    and with the dimensions of any DXF drawing (`dxf`: the files as read)."""
    texts = []
    for path in (p for p in drawings if p.suffix.lower() == '.pdf'):
        try:
            texts.append(pdf_text(path))
        except Exception as e:
            log(f'Could not read the text of {path.name}: {e}')
            continue
        if not texts[-1]:
            log(f'{path.name} has no text to compare the numbers with (a scan, or text drawn as lines).')
    text = '\n'.join(t for t in texts if t)
    checks = [check_drawing_text(manifest, text, notes)] if text else []
    return checks + (check_dxf(manifest, dxf, notes) if dxf else [])


def confirm_step(manifest, drawings, hashes, notes, artifacts, confirm, log, dxf=()):
    """Ask a person to check the open values. Returns the requirements and the record (None if skipped)."""
    warnings = [f.message for c in drawing_checks(manifest, drawings, notes, lambda _: None, dxf) for f in c.findings]
    if dxf:
        warnings.insert(0, f"DXF files are not drawn here: open {', '.join(d.name for d in dxf)} in your CAD "
                           "program to check the values against it.")
    try:
        warnings += [f.message for f in check_geometry(inches(manifest)).findings]
    except ValueError as e:
        warnings.append(str(e))
    request = confirm_request(manifest, prepare(drawings, artifacts, log), warnings,
                              shown_values(dxf, manifest.unit) if dxf else None)
    response = confirm(request)
    if not response or response.get('skip'):
        return manifest, None
    return apply_review(manifest, response, hashes)


def review_check(cid, title, review, error=None):
    if review is None:
        return CheckResult(id=cid, title=title, status=Status.UNKNOWN, summary=error or 'Required AI review did not complete')
    findings = [Finding(block=f.block, message=f.message, severity=f.severity) for f in review.findings]
    positive = getattr(review, 'consistent', getattr(review, 'ready_for_human_simulation_review', False))
    failed = not positive or any(f.severity == 'error' for f in findings)
    return CheckResult(id=cid, title=title, status=Status.FAIL if failed else Status.PASS,
                       findings=findings, summary=getattr(review, 'summary', getattr(review, 'one_line_verdict', '')))


def run_job(inputs: JobInputs, emit, ask, confirm=None) -> JobResult:
    result = JobResult()
    stage = JobStage.ingest

    def event(s, message, **data):
        nonlocal stage
        stage = s
        emit(PipelineEvent(type='stage', stage=s, message=message, data=data))

    def log(message):
        emit(PipelineEvent(type='log', stage=stage, message=message))

    def save(name, value):
        artifacts = Path(inputs.job_dir) / 'artifacts'
        artifacts.mkdir(parents=True, exist_ok=True)
        text = value if isinstance(value, str) else value.model_dump_json(indent=2)
        (artifacts / name).write_text(text, encoding='utf-8')

    def save_setup_sheet():
        try:
            save('setup_sheet.html', setup_sheet_html(result, mode=inputs.mode, setup_id=inputs.setup_id,
                                                      job_id=Path(inputs.job_dir).name, files=inputs.files))
        except Exception as e:  # the app builds the sheet again on request; the verdict does not depend on it
            log(f'The setup sheet could not be written: {e}')

    try:
        options = inputs.options or read_settings().model_dump()
        use_ai = options.get('provider') == 'ollama'
        result.ai_required = use_ai
        llm = LocalLLM(options.get('model', 'qwen3-vl:8b-instruct'), log) if use_ai else None
        reviewer = LocalLLM(options.get('reviewer_model') or options.get('model', 'qwen3-vl:8b-instruct'), log) if use_ai else None
        model_planner = use_ai and options.get('planner') == 'model'
        machine = copy.deepcopy(load_machine(inputs.machine_id))
        if inputs.setup_id not in machine.get('setups', {}):
            raise ValueError('Unknown machine setup')
        setup = machine['setups'][inputs.setup_id]
        drawings = [p for p in inputs.files if p.suffix.lower() in DRAWING_EXT]
        dxf_files = [p for p in inputs.files if p.suffix.lower() == '.dxf']  # read as numbers, never as pictures
        ncs = [p for p in inputs.files if p.suffix.lower() in NC_EXT]
        manifests = [p for p in inputs.files if p.suffix.lower() == '.json']
        if len(ncs) > 1 or len(manifests) > 1:
            raise ValueError('Use one NC file and one requirements manifest per job. HEAD2 is not supported in this build.')
        event(JobStage.ingest, f'{len(drawings)} drawing(s); {inputs.mode}; ' + ('local AI enabled' if use_ai else 'manual requirements mode'))
        dxf = [read_dxf(p) for p in dxf_files]
        for d in dxf:
            log(d.summary())
        if dxf:
            save('dxf_reading.json', json.dumps([asdict(d) for d in dxf], indent=2))
        manifest = None
        if manifests:
            manifest = RequirementsManifest.model_validate_json(manifests[0].read_text(encoding='utf-8'))
        elif drawings:
            if llm is None:
                raise ValueError('Enable Local AI in setup and download a vision model to read this drawing, or supply manual requirements.')
            event(JobStage.requirements, 'Reading the drawing locally')
            # whatever a model says about its own values, no person has seen them yet
            manifest = as_machine_read(extract_requirements(llm, drawings, inputs.notes, machine, setup))
            for _ in range(2):
                questions = [q for q in manifest.questions if q.blocking]
                if not questions:
                    break
                event(JobStage.clarify, 'Essential information is missing from the drawing')
                answers = ask(questions)
                if not answers:
                    break
                manifest = as_machine_read(extract_requirements(
                    llm, drawings, inputs.notes, machine, setup, prior=manifest, answers=answers))
        elif dxf:
            for d in dxf:
                log(f"{d.name} states: " + ('; '.join(v.text for v in d.dimensions[:40]) or 'no dimensions'))
            raise ValueError('A DXF alone is not enough: SwissNC reads its dimensions but cannot tell which feature '
                             'each belongs to. Type the requirements in the form (they will be compared with the '
                             'DXF), or add a PDF or picture of the drawing for Local AI.')
        evidence = []  # checks on the requirements themselves, added to every verification report
        if manifest:
            save('manifest_original.json', manifest)
            hashes = sorted(hashlib.sha256(p.read_bytes()).hexdigest() for p in drawings + dxf_files)
            if manifest.review and hashes and sorted(manifest.review.drawings) != hashes:
                log('These requirements were confirmed against a different drawing, so the confirmations are not used.')
                manifest = as_machine_read(manifest)
            manifest, filled = fill_from_dxf(manifest, dxf)
            for line in filled:
                log(f'Added from the DXF, to be confirmed: {line}')
            if confirm and any(open_items(manifest)):
                event(JobStage.confirm, 'Check the values against the drawing')
                manifest, record = confirm_step(manifest, drawings, hashes, inputs.notes,
                                                Path(inputs.job_dir) / 'artifacts', confirm, log, dxf)
                if record is None:
                    log('Nothing was confirmed; the verdict will ask for it.')
                else:
                    result.confirmation = record
                    save('confirmation.json', json.dumps(record, indent=2))
                    save('manifest_confirmed.json', manifest)
                    log(f"{record['reviewer'] or 'Nobody'} confirmed {len(record['confirmed'])} value(s); "
                        f"{len(record['open'])} item(s) still open")
            evidence += drawing_checks(manifest, drawings, inputs.notes, log, dxf)
            manifest = inches(manifest)
            if not manifest.features or len(manifest.features) > 100:
                raise ValueError('Requirements must contain between 1 and 100 features.')
            result.manifest = manifest
            save('manifest.json', manifest)
            if manifest.stock_diameter:
                setup['stock_diameter'] = manifest.stock_diameter.value
            if setup['stock_diameter'] <= 0 or setup['stock_diameter'] > machine.get('max_bar_diameter', 1.26):
                raise ValueError('Stock diameter is outside this machine profile.')
            if manifest.overall_length and not 0 < manifest.overall_length.value < setup.get('modeled_bar_length', 8):
                raise ValueError('Part length must be positive and shorter than the modeled stock length for this setup.')
        elif inputs.mode == 'generate':
            raise ValueError('Generation requires a drawing or a requirements manifest.')
        result.machine_snapshot = machine
        save('machine.json', json.dumps(machine, indent=2))
        if drawings and manifest and reviewer:
            event(JobStage.requirements, 'Independently checking extracted dimensions against the original drawing')
            try:
                review = review_extraction(reviewer, manifest, drawings, inputs.notes)
                result.extraction_review = review.model_dump(mode='json')
                save('drawing_review.json', review)
                evidence.append(review_check('drawing_review', 'Independent drawing review', review))
            except Exception as e:
                log(f'Drawing review failed: {e}')
                evidence.append(review_check('drawing_review', 'Independent drawing review', None, str(e)))
        previous, report, critique = None, None, None
        iterations = min(3, max(1, inputs.max_iterations)) if model_planner and inputs.mode == 'generate' else 1
        for iteration in range(1, iterations + 1):
            result.iterations = iteration
            unfulfilled = {}
            if inputs.mode == 'audit':
                if not ncs:
                    raise ValueError('Audit requires an NC file.')
                nc = ncs[0].read_text(encoding='utf-8', errors='replace')
            else:
                event(JobStage.plan, f'Planning operations (attempt {iteration})')
                plan = (plan_operations(llm, manifest, machine, setup, previous, report, critique) if model_planner
                        else default_plan(manifest, machine, setup, inputs.notes))
                result.plan = previous = plan
                save(f'plan_v{iteration}.json', plan)
                event(JobStage.post, 'Calculating toolpaths and emitting FANUC code')
                nc, _ = post_process(plan, machine, setup, program_number=3300 + iteration)
                unfulfilled = {fid: next((s.split('unfulfilled: ', 1)[-1] for s in plan.assumptions if s.startswith(fid + ' unfulfilled: ')),
                                        'Not achievable with this setup') for fid in plan.unfulfilled_feature_ids}
            if len(nc.splitlines()) > 20000:
                raise ValueError('This evaluation build supports up to 20,000 NC lines per job.')
            result.nc_text = nc
            save(f'program_v{iteration}.nc', nc)
            event(JobStage.verify, 'Interpreting final NC, simulating material removal, and checking geometry')
            report = verify_program(nc, manifest, inputs.machine_id, inputs.setup_id,
                                    assume_start_at_reference=inputs.mode == 'generate', unfulfilled=unfulfilled,
                                    include_playback=True, machine_override=machine)
            report.checks.extend(evidence)
            if reviewer and manifest:
                event(JobStage.critique, 'Independent AI review of the original drawing and final NC')
                try:
                    critique = critique_program(reviewer, manifest, setup, nc, report, drawings)
                    result.critique = critique.model_dump(mode='json')
                    save(f'nc_review_v{iteration}.json', critique)
                    report.checks.append(review_check('ai_review', 'Independent NC review', critique))
                except Exception as e:
                    critique = None
                    report.checks.append(review_check('ai_review', 'Independent NC review', None, str(e)))
                    log(f'NC review failed: {e}')
            finalize(report)
            result.verification = report
            save(f'verification_v{iteration}.md', report_markdown(report))
            for check in report.checks:
                log(f'{check.status.value}: {check.title}: {check.summary}')
            if report.verdict != 'NO_GO' or not model_planner:  # a question cannot be fixed by replanning
                break
        if inputs.mode == 'generate' and ncs:
            event(JobStage.verify, 'Auditing the reference NC separately against the same requirements')
            reference = ncs[0].read_text(encoding='utf-8', errors='replace')
            if len(reference.splitlines()) > 20000:
                raise ValueError('Reference NC exceeds 20,000 lines.')
            result.reference_verification = verify_program(reference, manifest, inputs.machine_id, inputs.setup_id, machine_override=machine)
            result.reference_verification.checks.extend(evidence)
            finalize(result.reference_verification)
            save('reference_verification.md', report_markdown(result.reference_verification))
        result.release = report.release
        reasons = report.verdict_reasons
        if report.verdict == 'GO':
            result.summary = 'Go for a supervised first part, after human review'
        elif report.verdict == 'QUESTION':
            result.summary = f'Question: {len(reasons)} item(s) to answer before this program can be approved'
        else:
            result.summary = 'No-go: ' + reasons[0].rstrip('.')
            if len(reasons) > 1:
                result.summary += f' (and {len(reasons) - 1} more)'
        result.summary += '. HEAD1 turning evaluation; not a production machine release.'
        event(JobStage.gate, result.summary)
        save_setup_sheet()
        save('result.json', result)
        emit(PipelineEvent(type='done', stage=JobStage.done, message=result.summary))
        return result
    except Exception as e:
        result.error = f'{type(e).__name__}: {e}'
        result.summary = f'Job stopped during {stage.value}: {e}'
        result.release = Status.NOT_RUN
        save('error.txt', traceback.format_exc())
        if result.nc_text:
            save_setup_sheet()
        emit(PipelineEvent(type='error', stage=stage, message=result.summary))
        return result
