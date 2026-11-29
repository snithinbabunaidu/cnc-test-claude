"""Verifier: parse -> interpret -> simulate -> checks -> release decision.

This module is deliberately free of any LLM code. It is the independent evidence
layer: it reads the *final NC text* and the *requirements manifest* and never the
planner's narrative.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import yaml

from . import __version__
from .checks import core as C
from .checks.confirmation import check_confirmed
from .checks.geometry import check_geometry
from .checks.limits import check_cutting_limits
from .checks.state import check_allowed_codes, check_machine_state, check_number_format
from .nc.interpreter import Interpreter
from .nc.parser import parse_program
from .schemas import CheckResult, Finding, RequirementsManifest, Status, VerificationReport
from .paths import ROOT
from .sim.playback import playback_data
from .sim.backplot import backplot_svg
from .sim.turning2d import Stock, ToolEnvelope, TurningSimulator

MACHINES_DIR = ROOT / "machines"
VERDICT_LABELS = {"GO": "GO for a supervised first part", "NO_GO": "NO-GO", "QUESTION": "QUESTION"}
NOT_COVERED = (
    "No 3D machine collision model and no second-path (sub-spindle) simulation.",
    "The simulation has not been certified against the real machine.",
)
# what a verdict can say about the drawing's dimensions; see dimension_note
UNCONFIRMED = "Drawing dimensions are not independently confirmed."
_COMPARED_WITH = (("drawing_text", "the PDF's text"), ("dxf_dimensions", "the DXF's dimensions"))
_NUMBERS_ONLY = "Drawing numbers were compared with {} only; a number taken from the wrong place can still pass."
TEXT_ONLY = _NUMBERS_ONLY.format("the PDF's text")


def load_machine(machine_id: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", machine_id):
        raise ValueError("Invalid machine profile ID")
    p = MACHINES_DIR / f"{machine_id}.yaml"
    if not p.exists():
        raise FileNotFoundError(f"machine profile {machine_id} not found in {MACHINES_DIR}")
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def build_tools(machine: dict, setup_id: str = "default") -> dict[int, ToolEnvelope]:
    setup = (machine.get("setups") or {}).get(setup_id) or {}
    tools: dict[int, ToolEnvelope] = {}
    for t in setup.get("tools") or []:
        if t.get("type") == "od_turning":
            tools[int(t["number"])] = ToolEnvelope.od_turning(
                nose_radius=float(t.get("nose_radius", 0.0)), lead_angle_deg=float(t.get("lead_angle_deg", 93)),
                included_angle_deg=float(t.get("included_angle_deg", 35)), edge_length=float(t.get("edge_length", 0.35)),
                holder=t.get("holder"), name=t.get("name", f"T{t['number']}"))
        else:
            tools[int(t["number"])] = ToolEnvelope.point_tool(t.get("name", f"T{t['number']}"))
    return tools


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def machine_for_run(machine: dict, setup: dict, assume_start_at_reference: bool) -> dict:
    """The machine as a program is read for one setup: the setup's values override the profile's, and with
    assume_start_at_reference the axes start at the setup's reference position."""
    view = dict(machine)
    for k in ("reference_position_work_coords", "initial_position_work_coords", "tool_to_bushing_gap", "g71_type2_supported"):
        if k in setup:
            view[k] = setup[k]
    if assume_start_at_reference and "reference_position_work_coords" in setup:
        view["initial_position_work_coords"] = setup["reference_position_work_coords"]
    return view


def largest_bar(manifest: RequirementsManifest | None, setup: dict, nominal: float) -> float:
    """The largest bar diameter a check allows for: the nominal one plus the stock tolerance."""
    plus = manifest.stock_diameter.plus if (manifest and manifest.stock_diameter) else 0.0
    return nominal + (plus or float(setup.get("stock_tolerance", 0.0)))


def verify_program(nc_text: str, manifest: RequirementsManifest | None, machine_id: str = "star_sv32jii_fanuc18itb",
                   setup_id: str = "default", stock_diameter: float | None = None, stock_front_z: float | None = None,
                   covered_feature_ids: set[str] | None = None, title: str = "",
                   assume_start_at_reference: bool = False, unfulfilled: dict[str, str] | None = None,
                   include_playback: bool = False, machine_override: dict | None = None) -> VerificationReport:
    """assume_start_at_reference: for programs we generate, the wrapper leaves the axes at the
    setup's reference position, so the first move is verifiable. For foreign programs the
    start position stays UNKNOWN unless the caller asserts it."""
    machine = machine_override or load_machine(machine_id)
    # YAML M-code keys are integers; JSON persistence converts them to strings.
    machine_hash = sha256_text(json.dumps(json.loads(json.dumps(machine)), sort_keys=True))
    setup = (machine.get("setups") or {}).get(setup_id) or {}
    if stock_diameter is None:
        stock_diameter = (manifest.stock_diameter.value if (manifest and manifest.stock_diameter) else float(setup.get("stock_diameter", 0.375)))
    if stock_front_z is None:
        stock_front_z = float(setup.get("stock_front_z", -0.03))
    stock = Stock(diameter=stock_diameter, z_front=stock_front_z, z_back=float(setup.get("modeled_bar_length", 8.0)))

    prog = parse_program(nc_text)
    machine = machine_for_run(machine, setup, assume_start_at_reference)
    interp = Interpreter(machine)
    res = interp.run(prog)
    tools = build_tools(machine, setup_id)
    tolerance = float(machine.get("contact_tolerance", 0.0002))
    sim = TurningSimulator(stock, tools, tolerance=tolerance, keep_history=True).run(res.motions)
    # Clearance and depth of cut are judged on the largest bar the stock tolerance allows; the finished
    # profile and the playback use the nominal bar.
    largest = largest_bar(manifest, setup, stock_diameter)
    worst = TurningSimulator(Stock(diameter=largest, z_front=stock_front_z, z_back=stock.z_back), tools,
                             tolerance=tolerance, keep_history=True).run(res.motions)

    material = None
    if manifest and manifest.material:
        for key, m in (machine.get("materials") or {}).items():
            if key.lower() in (manifest.material + " " + manifest.material_condition).lower():
                material = dict(m, name=key)
                break

    checks: list[CheckResult] = [
        C.check_syntax(prog),
        check_number_format(prog, machine),
        C.check_dialect(res, machine),
        check_allowed_codes(prog, machine),
        C.check_units_and_modes(res, manifest, machine),
        C.check_unknown_positions(res),
        C.check_spindle_feed(res, machine),
        check_machine_state(res, machine, setup),
        check_cutting_limits(worst, machine, setup, material, largest),
        C.check_rapid_collisions(worst),
        C.check_guide_bushing_support(res, sim, machine, stock.radius),
        C.check_profile(sim, manifest, unfulfilled=set(unfulfilled or ()),
                        nose_radius=max((t.nose_radius for t in tools.values()), default=0.008) or 0.008),
        C.check_feature_coverage(manifest, covered_feature_ids, sim, unfulfilled=unfulfilled),
        C.check_requirements_quality(manifest),
        C.check_rpm_at_diameter(res, machine, material),
    ]
    gaps = []
    known_tools = {int(t['number']) for t in setup.get('tools', []) if t.get('type') == 'od_turning'}
    for m in res.motions:
        if m.is_move() and m.start != m.end and m.tool not in known_tools:
            gaps.append(Finding(block=m.label, message=f"Tool {m.tool} has no qualified turning envelope in this setup."))
        if m.is_move() and m.comp in ('G41', 'G42'):
            gaps.append(Finding(block=m.label, message="Imported G41/G42 compensation is not geometrically modeled."))
        if m.is_move() and m.state and m.state.units == 'mm':
            gaps.append(Finding(block=m.label, message="Metric NC simulation is not qualified in this inch-only build."))
    checks.append(CheckResult(id="model_scope", title="Simulation coverage", status=Status.UNSUPPORTED if gaps else Status.PASS,
                              summary=f"{len(gaps)} unsupported simulation condition(s)" if gaps else "HEAD1 inch turning with configured tool envelopes",
                              findings=gaps, assumptions=["Linear rapid interpolation; 2D tool/holder contact model; no HEAD2 or workholding body collision checks."]))
    if manifest:
        checks.append(check_geometry(manifest))
        checks.append(check_confirmed(manifest))
    checks.append(check_machine_confirmed(machine, material))
    target = None
    if manifest:
        if unfulfilled:
            target = RequirementsManifest(features=[f for f in manifest.features if f.id not in unfulfilled]).turned_profile()
        else:
            target = manifest.turned_profile()
    rep = VerificationReport(
        nc_sha256=sha256_text(nc_text),
        manifest_sha256=sha256_text(manifest.model_dump_json()) if manifest else "",
        machine_id=machine_id, checks=checks, software_version=__version__,
        backplot_svg=backplot_svg(sim, target, title=title or f"{machine_id} backplot"),
        machine_sha256=machine_hash, setup_id=setup_id,
        simulation=playback_data(sim, tools, target) if include_playback else None,
    )
    prof = rep.by_id("profile")
    if prof and prof.status != Status.UNKNOWN:
        try:
            rep.profile_deviation_max_in = float(prof.summary.split("max radial deviation")[1].split("in")[0])
        except Exception:
            pass
    finalize(rep)
    return rep


def check_machine_confirmed(machine: dict, material: dict | None) -> CheckResult:
    """Facts nobody has confirmed on the real machine become questions: they can never give a go."""
    questions = []
    if not machine.get("verified"):
        questions.append("Is the machine profile right for this machine? Confirm it from the control's parameter "
                         "backup and the Star manuals; it is marked unverified.")
    if material and not material.get("verified"):
        questions.append(f"Are the cutting limits for {material.get('name', 'this material')} the shop's own? "
                         "They are marked unverified.")
    return CheckResult(
        id="machine_calibration", title="Machine and cutting limits confirmed",
        status=Status.UNKNOWN if questions else Status.PASS,
        summary=f"{len(questions)} unconfirmed" if questions else "marked confirmed",
        findings=[Finding(message=q) for q in questions])


def finalize(rep: VerificationReport) -> None:
    """Set the release status, the verdict and its limits from the checks. Call again after adding checks."""
    rep.release, rep.release_reasons = decide_release(rep.checks)
    rep.verdict, rep.verdict_reasons = decide_verdict(rep.checks)
    rep.not_covered = [dimension_note(rep.checks), *NOT_COVERED]


def dimension_note(checks: list[CheckResult]) -> str:
    """What the verdict still takes on trust about the drawing's dimensions."""
    confirmed = any(c.id == "dimensions_confirmed" and c.status == Status.PASS for c in checks)
    compared = " and ".join(name for check_id, name in _COMPARED_WITH if any(c.id == check_id for c in checks))
    if confirmed:
        return ("Dimensions rest on one person" + (f" and {compared}" if compared else "")
                + "; nothing else has read the drawing independently.")
    return _NUMBERS_ONLY.format(compared) if compared else UNCONFIRMED


def decide_verdict(checks: list[CheckResult]) -> tuple[str, list[str]]:
    """Any failed check: no-go. Otherwise anything unknown or not modeled: a question. Else go."""
    blocking = [c for c in checks if c.blocks_release]
    failed = [c for c in blocking if c.status == Status.FAIL]
    if failed:
        reasons = []
        for c in failed:
            first = next((f for f in c.findings if f.severity == "error"), None)
            detail = f"{first.block + ': ' if first and first.block else ''}{first.message}" if first else c.summary
            reasons.append(f"{c.title}: {detail}")
        return "NO_GO", reasons
    open_checks = [c for c in blocking if c.status in (Status.UNKNOWN, Status.UNSUPPORTED, Status.NOT_RUN)]
    if open_checks:
        reasons = []
        for c in open_checks:
            asked = [f"{f.block + ': ' if f.block else ''}{f.message}" for f in c.findings if f.severity == "error"]
            reasons.extend(asked or [f"{c.title}: {c.summary}"])
        return "QUESTION", reasons
    return "GO", []


def decide_release(checks: list[CheckResult]) -> tuple[Status, list[str]]:
    """Release rule: every release-blocking check must be PASS or WARN. FAIL, UNKNOWN,
    UNSUPPORTED and NOT_RUN all block. No agent can waive this."""
    reasons = []
    worst = Status.PASS
    order = {Status.PASS: 0, Status.WARN: 1, Status.UNKNOWN: 2, Status.UNSUPPORTED: 3, Status.NOT_RUN: 3, Status.FAIL: 4}
    for c in checks:
        if not c.blocks_release:
            continue
        if c.status in (Status.FAIL, Status.UNKNOWN, Status.UNSUPPORTED, Status.NOT_RUN):
            reasons.append(f"{c.id}: {c.status.value} - {c.summary}")
        if order[c.status] > order[worst]:
            worst = c.status
    if worst in (Status.PASS, Status.WARN):
        return Status.PASS, ["all release-blocking checks passed within the modeled envelope"]
    return worst, reasons


def report_markdown(rep: VerificationReport) -> str:
    lines = ["# Verification report", "", f"Verdict: **{VERDICT_LABELS[rep.verdict]}**", ""]
    for r in rep.verdict_reasons:
        lines.append(f"- {r}")
    if rep.not_covered:
        lines += ["", "Not covered by this verdict:"] + [f"- {item}" for item in rep.not_covered]
    lines += ["", f"Release status: {rep.release.value}", ""]
    lines.append("| Check | Status | Summary |")
    lines.append("| --- | --- | --- |")
    for c in rep.checks:
        lines.append(f"| {c.title} | {c.status.value} | {c.summary} |")
    lines.append("")
    for c in rep.checks:
        if c.findings:
            lines.append(f"## {c.title} ({c.status.value})")
            for f in c.findings:
                lines.append(f"- [{f.severity}] {f.block or '-'}: {f.message}")
            if c.assumptions:
                lines.append("  - assumptions: " + "; ".join(c.assumptions))
            lines.append("")
    lines.append(f"NC sha256 {rep.nc_sha256}  manifest sha256 {rep.manifest_sha256 or '-'}  swissnc {rep.software_version}")
    return "\n".join(lines)


if __name__ == "__main__":  # quick CLI: python -m swissnc.verify file.nc [manifest.json]
    import sys

    nc = Path(sys.argv[1]).read_text(encoding="utf-8")
    man = RequirementsManifest.model_validate_json(Path(sys.argv[2]).read_text()) if len(sys.argv) > 2 else None
    rep = verify_program(nc, man)
    print(report_markdown(rep))
    out = Path(sys.argv[1]).with_suffix(".backplot.svg")
    out.write_text(rep.backplot_svg or "", encoding="utf-8")
    print("backplot ->", out)
