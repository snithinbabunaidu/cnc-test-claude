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
from .nc.interpreter import Interpreter
from .nc.parser import parse_program
from .schemas import CheckResult, Finding, RequirementsManifest, Status, VerificationReport
from .paths import ROOT
from .sim.playback import playback_data
from .sim.backplot import backplot_svg
from .sim.turning2d import Stock, ToolEnvelope, TurningSimulator

MACHINES_DIR = ROOT / "machines"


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
    machine_for_interp = dict(machine)
    for k in ("reference_position_work_coords", "initial_position_work_coords", "tool_to_bushing_gap", "g71_type2_supported"):
        if k in setup:
            machine_for_interp[k] = setup[k]
    if assume_start_at_reference and "reference_position_work_coords" in setup:
        machine_for_interp["initial_position_work_coords"] = setup["reference_position_work_coords"]
    machine = machine_for_interp
    interp = Interpreter(machine)
    res = interp.run(prog)
    tools = build_tools(machine, setup_id)
    sim = TurningSimulator(stock, tools, tolerance=float(machine.get("contact_tolerance", 0.0002)), keep_history=True).run(res.motions)

    material = None
    if manifest and manifest.material:
        for key, m in (machine.get("materials") or {}).items():
            if key.lower() in (manifest.material + " " + manifest.material_condition).lower():
                material = dict(m, name=key)
                break

    checks: list[CheckResult] = [
        C.check_syntax(prog),
        C.check_dialect(res, machine),
        C.check_units_and_modes(res, manifest, machine),
        C.check_unknown_positions(res),
        C.check_spindle_feed(res, machine),
        C.check_rapid_collisions(sim),
        C.check_guide_bushing_support(res, sim, machine, stock.radius),
        C.check_profile(sim, manifest, unfulfilled=set(unfulfilled or ())),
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
    checks.append(CheckResult(id="machine_calibration", title="Machine calibration", status=Status.WARN if not machine.get('verified') else Status.PASS,
                              summary="Unconfirmed machine template: engineering evaluation only" if not machine.get('verified') else "Machine profile marked confirmed",
                              blocks_release=False))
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
    rep.release, rep.release_reasons = decide_release(checks)
    return rep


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
    lines = [f"# Verification report", "", f"Release: **{rep.release.value}**", ""]
    for r in rep.release_reasons:
        lines.append(f"- {r}")
    lines.append("")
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
