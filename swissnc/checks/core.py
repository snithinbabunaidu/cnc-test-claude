"""Deterministic checks over a parsed/interpreted/simulated program.

Each check returns a CheckResult with PASS / FAIL / WARN / UNKNOWN / UNSUPPORTED.
UNKNOWN and UNSUPPORTED block release just like FAIL: a check that could not be
performed is not a pass. Every check states its assumptions.
"""
from __future__ import annotations

import math

from ..nc.interpreter import InterpretResult, Motion
from ..nc.parser import Program
from ..schemas import CheckResult, Finding, RequirementsManifest, Status
from ..sim.turning2d import SimResult, compare_profile


def _f(m: Motion, msg: str, sev: str = "error", **data) -> Finding:
    d = dict(data)
    if m.expanded_from:
        d["expanded_from"] = m.expanded_from
    return Finding(block=m.label, message=msg, severity=sev, data=d)


# ----------------------------------------------------------------------------- syntax / dialect
def check_syntax(prog: Program) -> CheckResult:
    findings = [Finding(block=b.label, message=i) for b, i in prog.issues]
    has_pct = any(b.is_percent for b in prog.blocks)
    if prog.program_number is None:
        findings.append(Finding(block=None, message="no O program number", severity="warning"))
    st = Status.FAIL if any(f.severity == "error" for f in findings) else Status.PASS
    return CheckResult(id="syntax", title="Tokenization and program structure", status=st,
                       summary=f"{len(prog.blocks)} lines, {len(findings)} issue(s)" + ("" if has_pct else "; no % delimiters"),
                       findings=findings)


def check_dialect(res: InterpretResult, machine: dict) -> CheckResult:
    """Every G/M code must be modeled (interpreter) and permitted (machine profile)."""
    findings = []
    for m in res.unsupported:
        findings.append(_f(m, m.note or "unsupported"))
    uncertain = [m for m in res.motions if m.kind == "uncertain"]
    for m in uncertain:
        findings.append(_f(m, m.note or "behaviour not confirmed"))
    for m in res.motions:
        if m.kind == "note" and m.note and m.note.startswith("WARNING"):
            findings.append(_f(m, m.note, "warning"))
        if m.kind == "tool_change" and m.note and "verify" in m.note:
            findings.append(_f(m, m.note, "warning"))
    allowed_g = machine.get("g_codes_allowed")
    if allowed_g is not None:
        allowed = {float(g) for g in allowed_g}
        for m in res.motions:
            for g in m.block.g_codes():
                if g not in allowed:
                    findings.append(_f(m, f"G{g:g} not in machine profile allowed list", "warning"))
    if res.unsupported:
        st = Status.UNSUPPORTED
    elif uncertain:
        st = Status.UNKNOWN
    else:
        st = Status.PASS
    return CheckResult(id="dialect", title="Controller dialect coverage", status=st,
                       summary=("all codes modeled" if st == Status.PASS else f"{len(findings)} code(s) not fully understood"),
                       findings=findings,
                       assumptions=[f"G-code system: {machine.get('g_code_system', 'A (assumed)')}"])


def check_units_and_modes(res: InterpretResult, manifest: RequirementsManifest | None, machine: dict) -> CheckResult:
    findings = []
    first_move = next((m for m in res.motions if m.is_move()), None)
    units_at_first = None
    for m in res.motions:
        if m.is_move():
            units_at_first = m.state.units if m.state else None
            break
    if units_at_first in (None, "unknown"):
        findings.append(Finding(block=first_move.label if first_move else None,
                                message="no G20/G21 before first motion; units depend on control parameter", severity="error"))
    elif manifest and manifest.unit == "in" and units_at_first != "inch":
        findings.append(Finding(block=None, message=f"program units {units_at_first} but drawing units {manifest.unit}"))
    elif manifest and manifest.unit == "mm" and units_at_first != "mm":
        findings.append(Finding(block=None, message=f"program units {units_at_first} but drawing units {manifest.unit}"))
    if not any(18.0 in m.block.g_codes() for m in res.motions):
        findings.append(Finding(block=None, message="G18 (ZX plane) not stated; arcs would rely on the default", severity="warning"))
    st = Status.FAIL if any(f.severity == "error" for f in findings) else Status.PASS
    return CheckResult(id="units_modes", title="Units, plane and modal start state", status=st,
                       summary="consistent" if st == Status.PASS else "inconsistent or unstated",
                       findings=findings, assumptions=["diameter programming (X = diameter) per machine profile"])


# ----------------------------------------------------------------------------- motion / collision
def check_rapid_collisions(sim: SimResult) -> CheckResult:
    findings = []
    for mv in sim.collisions:
        m = mv.motion
        z, r = mv.first_contact if mv.first_contact else mv.start
        findings.append(_f(
            m, (f"{m.kind} move contacts stock with the {mv.collision_part}: penetration {mv.collision_depth:.4f} in, "
                f"first contact at Z{z:.4f} X{2 * r:.4f} (dia); move from X{mv.start[1] * 2:.4f} Z{mv.start[0]:.4f} "
                f"to X{mv.end[1] * 2:.4f} Z{mv.end[0]:.4f}"),
            depth=mv.collision_depth, first_contact_z=z, first_contact_x_dia=2 * r))
    collided = len(findings)
    possible = [mv for mv in sim.moves if mv.possible_contact]
    for mv in possible:
        findings.append(_f(mv.motion, (
            f"G28 returns X and Z together and the {mv.possible_contact} could hit the stock unless the control "
            "moves them in a straight line, which is not confirmed (FANUC parameters 1401#1 and 1015#4). "
            "Return one axis per block, or confirm the path on the machine")))
    st = Status.FAIL if collided else Status.UNKNOWN if possible else Status.PASS
    summary = (f"{collided} colliding move(s)" if collided else
               f"{len(possible)} move(s) could hit stock, depending on the path the control takes" if possible else
               "no rapid or holder contact with modeled stock")
    return CheckResult(id="collision", title="Rapid moves and tool body versus stock", status=st,
                       summary=summary,
                       findings=findings,
                       assumptions=["straight-line interpolation of rapids (non-linear rapid also checked when profile sets rapid_mode)",
                                    "where a G28 return moves X and Z to the reference, every path with each axis running on its own is checked too",
                                    f"contact tolerance {sim.tolerance} in",
                                    "tool envelopes from the setup record; stock as an ideal cylinder at its largest allowed diameter"])


def check_unknown_positions(res: InterpretResult) -> CheckResult:
    findings = []
    for m in res.motions:
        if m.is_move() and m.start is None:
            findings.append(_f(m, "move from an unknown position (after G28 or at program start): path not verifiable", "error"))
        if m.kind == "ref_return":
            if m.unchecked:
                findings.append(_f(m, f"G28 path cannot be checked: {m.unchecked}", "error"))
            else:
                findings.append(_f(m, "reference return path depends on current position and machine reference; verify clearance on the machine", "warning"))
    st = Status.UNKNOWN if any(f.severity == "error" for f in findings) else Status.PASS
    return CheckResult(id="positions", title="Position knowledge along the program", status=st,
                       summary="all move start points known" if st == Status.PASS else "some paths cannot be checked",
                       findings=findings, assumptions=list(res.notes))


def check_spindle_feed(res: InterpretResult, machine: dict) -> CheckResult:
    findings = []
    max_rpm = machine.get("spindle_max_rpm")
    for m in res.motions:
        if m.kind in ("feed", "arc"):
            if m.spindle == "stop":
                findings.append(_f(m, "cutting feed with spindle stopped"))
            if m.feed is None or m.feed <= 0:
                findings.append(_f(m, "cutting move with no feed rate"))
            if m.s_value is None:
                findings.append(_f(m, "cutting move with no spindle speed programmed"))
            if m.css and m.s_clamp_rpm is None:
                findings.append(_f(m, "G96 constant surface speed without a G50 rpm clamp", "warning"))
            if m.feed_mode == "G98" and m.feed and m.feed < 1.0:
                findings.append(_f(m, f"feed {m.feed} in G98 (per minute) looks like a per-rev value", "warning"))
            if m.feed_mode == "G99" and m.feed and m.feed > 0.05:
                findings.append(_f(m, f"feed {m.feed} per rev is unusually high", "warning"))
        if m.kind == "spindle" and m.s_clamp_rpm and max_rpm and m.s_clamp_rpm > max_rpm:
            findings.append(_f(m, f"G50 clamp {m.s_clamp_rpm} exceeds machine max {max_rpm} rpm"))
    st = Status.FAIL if any(f.severity == "error" for f in findings) else Status.PASS
    return CheckResult(id="spindle_feed", title="Spindle and feed state during cutting", status=st,
                       summary="consistent" if st == Status.PASS else "problems found", findings=findings)


def check_rpm_at_diameter(res: InterpretResult, machine: dict, material: dict | None) -> CheckResult:
    """With G96, rpm = 12*SFM/(pi*D). Report where the clamp engages and effective SFM at small diameters."""
    findings = []
    max_rpm = machine.get("spindle_max_rpm")
    for m in res.motions:
        if m.kind in ("feed", "arc") and m.css and m.s_value:
            d = min(abs(m.start[0]), abs(m.end[0])) if m.start else abs(m.end[0])
            if d < 1e-6:
                continue
            rpm = 12.0 * m.s_value / (math.pi * d)
            clamp = m.s_clamp_rpm or max_rpm
            if clamp and rpm > clamp:
                eff = math.pi * d * clamp / 12.0
                findings.append(_f(m, f"at X{d:.4f} the requested {m.s_value:.0f} SFM needs {rpm:.0f} rpm; clamped to {clamp:.0f} rpm -> {eff:.0f} SFM effective", "info"))
    st = Status.PASS
    if material and material.get("sfm_range"):
        lo, hi = material["sfm_range"]
        for m in res.motions:
            if m.kind in ("feed", "arc") and m.css and m.s_value and not (lo <= m.s_value <= hi):
                findings.append(_f(m, f"{m.s_value} SFM outside the qualified range {lo}-{hi} for {material.get('name')}", "warning"))
                st = Status.WARN
    else:
        st = Status.UNKNOWN
        findings.append(Finding(block=None, message="no qualified SFM/feed envelope for this material condition in the setup record", severity="warning"))
    return CheckResult(id="cutting_params", title="Cutting parameters versus qualified envelope", status=st,
                       summary="within envelope" if st == Status.PASS else ("no envelope on file" if st == Status.UNKNOWN else "outside envelope"),
                       findings=findings, blocks_release=False)


# ----------------------------------------------------------------------------- Swiss specific
def check_guide_bushing_support(res: InterpretResult, sim: SimResult, machine: dict, stock_radius: float) -> CheckResult:
    """Swiss rule: while cutting at Z, the bar inside the guide bushing (Z greater than the
    cut point plus the tool-to-bushing gap) must still be full stock diameter."""
    if not machine.get("guide_bushing", True):
        return CheckResult(id="bushing_support", title="Guide bushing support", status=Status.PASS,
                           summary="machine profile has no guide bushing", blocks_release=False)
    gap = float(machine.get("tool_to_bushing_gap", 0.1))
    findings = []
    from shapely.geometry import box
    stock = sim.initial_stock
    # replay stock history cheaply: we only need, per feed move, whether material behind it was touched earlier
    history = []
    cur = stock
    for mv in sim.moves:
        if mv.stock_after is not None:
            cur = mv.stock_after
        history.append(cur)
    seen = set()
    for k, mv in enumerate(sim.moves):
        if mv.kind not in ("feed", "arc") or mv.removed_area <= 1e-10:
            continue
        before = history[k - 1] if k > 0 else stock
        z_cut = max(mv.start[0], mv.end[0])
        probe = box(z_cut + gap, 0.0, z_cut + gap + 0.25, stock_radius + 0.01)
        inside = before.intersection(probe)
        full = probe.area * (stock_radius / (stock_radius + 0.01))
        if inside.area < full - 1e-6:
            key = (mv.motion.label, mv.motion.expanded_from)
            if key in seen:
                continue
            seen.add(key)
            findings.append(_f(mv.motion, (f"cutting at Z{z_cut:.3f} while the bar inside the guide bushing (Z > {z_cut + gap:.3f}) "
                                          f"has already been machined below stock diameter: unsupported cut, chatter and size error risk"), "error"))
    policy = str(machine.get("bushing_support_policy", "warn")).lower()
    if findings:
        st = Status.FAIL if policy == "strict" else Status.WARN
        for f in findings:
            f.severity = "error" if policy == "strict" else "warning"
    else:
        st = Status.PASS
    return CheckResult(id="bushing_support", title="Guide bushing support during cutting", status=st,
                       summary=("bar in bushing always full diameter while cutting" if st == Status.PASS else
                                f"{len(findings)} cut(s) with pre-machined bar in the bushing (policy: {policy})"),
                       findings=findings, blocks_release=(policy == "strict"),
                       assumptions=[f"tool-to-bushing gap {gap} in from the setup record", "bushing sized to nominal stock diameter",
                                    f"policy '{policy}': strict fails release, warn reports only (bushing_support_policy in the machine profile)"])


# ----------------------------------------------------------------------------- geometry vs requirements
def check_profile(sim: SimResult, manifest: RequirementsManifest | None, default_tol: float = 0.001,
                  nose_radius: float = 0.008, unfulfilled: set[str] | None = None) -> CheckResult:
    """unfulfilled: feature ids the plan declared it will not make; their z ranges are reported,
    not judged, and the target profile is rebuilt without them (material held at the neighbour)."""
    unfulfilled = set(unfulfilled or ())
    if manifest is None or not manifest.turned_profile():
        return CheckResult(id="profile", title="Finished profile versus requirements", status=Status.UNKNOWN,
                           summary="no requirements manifest with a turned profile", findings=[])
    if unfulfilled:
        kept = RequirementsManifest(features=[f for f in manifest.features if f.id not in unfulfilled])
        target = kept.turned_profile()
        skipped_ranges = [(f.z_start.value, f.z_end.value, f.id) for f in manifest.features
                          if f.id in unfulfilled and f.z_start and f.z_end]
    else:
        target = manifest.turned_profile()
        skipped_ranges = []
    if not target:
        return CheckResult(id="profile", title="Finished profile versus requirements", status=Status.UNKNOWN,
                           summary="no turned profile left after removing unfulfilled features", findings=[])
    devs = compare_profile(sim, target, step=0.002)
    devs = [d for d in devs if not any(min(z0, z1) - 1e-9 <= d.z <= max(z0, z1) + 1e-9 for z0, z1, _ in skipped_ranges)]
    findings = []
    for z0, z1, fid in skipped_ranges:
        findings.append(Finding(block=None, severity="info", message=f"feature {fid} (Z{z0:.3f}..Z{z1:.3f}) declared unfulfilled by the plan: not judged here"))
    # per-feature tolerance lookup
    tol_at = []
    for f in manifest.features:
        if f.diameter and f.z_start and f.z_end:
            t = max(f.diameter.plus, f.diameter.minus) / 2.0 or default_tol
            tol_at.append((f.z_start.value, f.z_end.value, t, f.id))
    def wall_tolerance(za: float) -> float:
        found = default_tol
        for f in manifest.features:
            for dz in (f.z_start, f.z_end):
                if dz is not None and abs(dz.value - za) < 1e-9 and (dz.plus or dz.minus):
                    found = max(dz.plus, dz.minus)
        return found

    # Walls of the target profile, with the side of the wall that has the smaller diameter (-1: before
    # it along Z, +1: after it). A turning nose of radius rn leaves a fillet in that inside corner.
    walls = [(target[k][0], -1 if target[k + 1][1] > target[k][1] else 1) for k in range(len(target) - 1)
             if abs(target[k][0] - target[k + 1][0]) < 1e-9 and abs(target[k][1] - target[k + 1][1]) > 1e-9]
    walls = [(zs, side) for zs, side in walls
             if not any(min(z0, z1) - 1e-9 <= zs <= max(z0, z1) + 1e-9 for z0, z1, _ in skipped_ranges)]

    def fillet_allowance(z: float) -> float:
        """Radial excess the nose radius unavoidably leaves at z, allowing the wall to sit anywhere
        within its position tolerance. Anything above this is uncut material."""
        most = 0.0
        for zs, side in walls:
            distance = (z - zs) * side  # into the smaller-diameter side
            if distance < 0:
                continue
            distance = max(0.0, distance - wall_tolerance(zs))
            if distance < nose_radius:
                most = max(most, nose_radius - math.sqrt(nose_radius ** 2 - (nose_radius - distance) ** 2))
        return most

    corner_notes = 0
    worst = 0.0
    reported = set()
    for d in devs:
        tol, fid = default_tol, None
        for z0, z1, t, i in tol_at:
            if min(z0, z1) - 1e-9 <= d.z <= max(z0, z1) + 1e-9:
                tol, fid = t, i
                break
        if any(abs(d.z - zs) <= 0.0015 for zs, _ in walls):
            continue  # the wall itself: judged by the shoulder-location test below, not by diameter
        allowance = fillet_allowance(d.z) if d.dev > 0 else 0.0
        if allowance > 0 and d.dev <= allowance + tol:
            corner_notes += 1
            continue
        worst = max(worst, abs(d.dev))
        if abs(d.dev) > tol and fid not in reported:
            reported.add(fid)
            kind = "excess material (undercut)" if d.dev > 0 else "gouge (undersize)"
            findings.append(Finding(block=None, message=(f"feature {fid or '?'} at Z{d.z:.3f}: {kind} {abs(d.dev) * 2:.4f} in on diameter "
                                                         f"(target dia {d.r_target * 2:.4f}, simulated {d.r_actual * 2:.4f}, tol +/-{tol * 2:.4f})"),
                                    data={"z": d.z, "dev_dia": d.dev * 2, "feature": fid}))
    # shoulder locations: where does the simulated surface cross the mid-radius of each step?
    for k in range(len(target) - 1):
        (za, ra), (zb, rb) = target[k], target[k + 1]
        if abs(za - zb) > 1e-9 or abs(ra - rb) < 1e-9:
            continue
        lo, hi = min(ra, rb), max(ra, rb)
        # probe above the inside-corner fillet where the wall is actually flat; tiny steps are all blend
        rn_zone = nose_radius
        blend_only = (hi - lo) < rn_zone + 0.001
        mid = (lo + hi) / 2.0 if blend_only else min(hi - 0.0005, lo + rn_zone + 0.0005)
        found = None
        n = 40
        for j in range(n + 1):
            z = za - 0.010 + 0.020 * j / n
            r = sim.radius_at(z)
            r_next = sim.radius_at(z + 0.020 / n)
            if (r - mid) * (r_next - mid) <= 0 and lo - 0.002 <= r <= hi + 0.002:
                found = z + 0.020 / n * abs(r - mid) / max(abs(r_next - r), 1e-9)
                break
        ztol = wall_tolerance(za)
        if found is None:
            findings.append(Finding(block=None, message=f"shoulder at Z{za:.3f} (dia {2 * lo:.4f} to {2 * hi:.4f}) not found in the simulated surface within +/-0.010",
                                    data={"z": za}))
        elif blend_only:
            findings.append(Finding(block=None, severity="warning",
                                    message=(f"step at Z{za:.3f} is only {2 * (hi - lo):.4f} in on diameter: with this nose radius it is a blend, "
                                             f"simulated mid-point at Z{found:.4f} ({found - za:+.4f} in)"), data={"z": za, "dev_z": found - za}))
        elif abs(found - za) > ztol:
            findings.append(Finding(block=None, message=f"shoulder at Z{za:.3f} is at Z{found:.4f} in the simulation ({found - za:+.4f} in, tol +/-{ztol:.4f})",
                                    data={"z": za, "dev_z": found - za}))
    st = Status.FAIL if any(f.severity == "error" for f in findings) else (Status.WARN if findings else Status.PASS)
    if corner_notes:
        findings.append(Finding(block=None, severity="info",
                                message=(f"inside corners keep the fillet of the {nose_radius:.3f} in nose radius; "
                                         "if the drawing requires sharper inside corners a different tool is needed")))
    return CheckResult(id="profile", title="Finished profile versus requirements", status=st,
                       summary=f"max radial deviation {worst:.4f} in" + (f"; {len(findings) - (1 if corner_notes else 0)} feature(s) out of tolerance" if st == Status.FAIL else ""),
                       findings=findings,
                       assumptions=["ideal tool geometry from setup; no deflection, wear or offset error",
                                    "nose radius modeled in the swept insert (G40 imaginary tip convention)",
                                    f"only the fillet of the {nose_radius:.3f} in nose radius is allowed as excess at inside corners"])


_TURNED = {"od_cylinder", "neck", "flange", "taper", "chamfer"}


def _feature_realized(sim: SimResult, f, tol_default: float = 0.001) -> bool:
    """A turned feature counts as realized when the simulated profile matches it within tolerance."""
    if f.kind.value not in _TURNED or not (f.diameter and f.z_start and f.z_end):
        return False
    r0 = f.diameter.value / 2.0
    r1 = (f.diameter_end.value / 2.0) if f.diameter_end else r0
    tol = max(f.diameter.plus, f.diameter.minus) / 2.0 or tol_default
    target = [(f.z_start.value, r0), (f.z_end.value, r1)]
    devs = compare_profile(sim, target, step=0.002)
    if not devs:
        return False
    # Use the same explicitly reported nose-corner exclusion as check_profile.
    # A feature too short to have measurable interior does not count as covered.
    inner = [d for d in devs if f.z_start.value + .010 < d.z < f.z_end.value - .010]
    return bool(inner) and all(abs(d.dev) <= tol + 1e-9 for d in inner)


def check_feature_coverage(manifest: RequirementsManifest | None, covered_ids: set[str] | None, sim: SimResult | None = None,
                           unfulfilled: dict[str, str] | None = None) -> CheckResult:
    if manifest is None:
        return CheckResult(id="coverage", title="Feature coverage", status=Status.UNKNOWN, summary="no manifest")
    unfulfilled = dict(unfulfilled or {})
    covered = set(covered_ids or set())
    if sim is not None:
        for f in manifest.features:
            if f.id not in covered and _feature_realized(sim, f):
                covered.add(f.id)
    # a face at Z0 counts as realized when the stock front is at Z0 within tolerance
    if sim is not None:
        for f in manifest.features:
            if f.kind.value == "face" and f.z_start and f.id not in covered:
                z0 = f.z_start.value
                if sim.radius_at(z0 - 0.002) < 1e-6 and sim.radius_at(z0 + 0.002) > 0:
                    covered.add(f.id)
    missing = [f for f in manifest.features if f.id not in covered]
    findings = []
    for f in missing:
        if f.id in unfulfilled:
            findings.append(Finding(block=None, message=f"feature {f.id} ({f.kind.value}: {f.description}) NOT MADE by this program: {unfulfilled[f.id]}",
                                    data={"declared": True}))
        else:
            findings.append(Finding(block=None, message=f"feature {f.id} ({f.kind.value}: {f.description}) has no operation in this program"))
    st = Status.FAIL if findings else Status.PASS
    declared = sum(1 for f in missing if f.id in unfulfilled)
    summary = f"{len(manifest.features) - len(missing)}/{len(manifest.features)} features covered"
    if declared:
        summary += f"; {declared} declared unfulfilled (second operation or other tool)"
    return CheckResult(id="coverage", title="Feature coverage", status=st, summary=summary, findings=findings)


def check_requirements_quality(manifest: RequirementsManifest | None) -> CheckResult:
    if manifest is None:
        return CheckResult(id="requirements", title="Requirements completeness", status=Status.UNKNOWN, summary="no manifest")
    findings = []
    for f in manifest.features:
        if f.kind == 'face' and f.z_start is None and f.z_end is None:
            findings.append(Finding(block=None, message=f"{f.id}: face axial position is missing; provide z_start or z_end from the drawing", severity="error"))
        for name in ("z_start", "z_end", "diameter", "diameter_end", "length", "depth", "radius"):
            d = getattr(f, name, None)
            if d is not None and d.source == "assumed":
                findings.append(Finding(block=None, message=f"{f.id}.{name} = {d.value} is ASSUMED ({d.note or 'no note'})", severity="error"))
            if d is not None and d.confidence < 0.7:
                findings.append(Finding(block=None, message=f"{f.id}.{name} = {d.value} low confidence {d.confidence:.2f}", severity="error"))
        for q in f.open_questions:
            findings.append(Finding(block=None, message=f"{f.id}: open question: {q}", severity="error"))
    for q in manifest.questions:
        if q.blocking:
            findings.append(Finding(block=None, message=f"unanswered blocking question {q.id}: {q.text}", severity="error"))
    if not manifest.material_condition or manifest.material_condition.lower() == "unknown":
        findings.append(Finding(block=None, message="material condition (annealed/hardened) unknown", severity="warning"))
    st = Status.FAIL if any(f.severity == "error" for f in findings) else (Status.WARN if findings else Status.PASS)
    return CheckResult(id="requirements", title="Requirements completeness", status=st,
                       summary=f"{len(manifest.features)} features, {len(findings)} caveat(s)", findings=findings,
                       blocks_release=(st == Status.FAIL))
