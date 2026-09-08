"""Deterministic planner: RequirementsManifest -> OperationPlan without any model.

Used when no API key is configured, or on request. It handles the axisymmetric
turned profile with the setup's right-hand OD tool: face, optional multi-pass
roughing, single finish pass. Everything it cannot make is declared unfulfilled
with a reason, and the turning profile is adjusted so the program does not
pretend to make it (the material is left at the larger diameter for a second
operation instead of being tapered by a tool that cannot form the wall).
"""
from __future__ import annotations

from .schemas import Feature, FeatureKind, OpKind, Operation, OperationPlan, ProfilePoint, RequirementsManifest

TURNED = {FeatureKind.od_cylinder, FeatureKind.neck, FeatureKind.flange, FeatureKind.taper, FeatureKind.chamfer}


def _turned_segments(manifest: RequirementsManifest) -> list[tuple[float, float, float, float, Feature]]:
    segs = []
    for f in manifest.features:
        if f.kind in TURNED and f.diameter and f.z_start and f.z_end:
            r0 = f.diameter.value / 2.0
            r1 = (f.diameter_end.value / 2.0) if f.diameter_end else r0
            if f.z_end.value > f.z_start.value:
                segs.append((f.z_start.value, f.z_end.value, r0, r1, f))
    segs.sort(key=lambda s: s[0])
    return segs


def default_plan(manifest: RequirementsManifest, machine: dict, setup: dict, notes: str = "") -> OperationPlan:
    stock_d = manifest.stock_diameter.value if manifest.stock_diameter else float(setup.get("stock_diameter", 0.375))
    tools = setup.get("tools") or []
    od_tool = next((t for t in tools if t.get("type") == "od_turning"), None)
    plan = OperationPlan(machine_id=machine.get("id", ""), setup_id="default",
                         stock_protrusion_front=abs(float(setup.get("stock_front_z", -0.03))))
    if od_tool is None:
        plan.assumptions.append("setup has no OD turning tool; nothing can be planned")
        plan.unfulfilled_feature_ids = [f.id for f in manifest.features]
        return plan
    tool_id = str(od_tool.get("id", od_tool.get("number")))

    # cutting data: qualified envelope for the material if the profile has one, else conservative
    mat = None
    key = (manifest.material + " " + manifest.material_condition).lower()
    for name, m in (machine.get("materials") or {}).items():
        if name.lower() in key:
            mat = m
            plan.assumptions.append(f"cutting data from machine profile envelope '{name}' (verified: {m.get('verified', False)})")
            break
    if mat:
        lo, hi = mat["sfm_range"]
        sfm_rough, sfm_finish = lo + 0.25 * (hi - lo), lo + 0.5 * (hi - lo)
        flo, fhi = mat["feed_ipr_range"]
        feed_rough, feed_finish = min(fhi, flo + 0.5 * (fhi - flo)), flo + 0.25 * (fhi - flo)
    else:
        sfm_rough, sfm_finish, feed_rough, feed_finish = 150.0, 180.0, 0.0025, 0.0015
        plan.assumptions.append("no qualified cutting data for this material/condition: conservative defaults 150/180 SFM, 0.0025/0.0015 ipr")
    max_rpm = min(float(machine.get("spindle_max_rpm", 6000)) * 0.9, 6000.0)
    max_doc = float(setup.get("max_radial_doc", 0.040))
    doc = float(setup.get("rough_radial_doc", 0.030))

    segs = _turned_segments(manifest)
    unfulfilled: dict[str, str] = {}
    # non-turned features are out of scope for this tool
    for f in manifest.features:
        if f.kind == FeatureKind.face:
            continue
        if f.kind not in TURNED:
            unfulfilled[f.id] = f"{f.kind.value} needs a tool/operation not in this setup"
        elif f.kind in TURNED and not (f.diameter and f.z_start and f.z_end):
            unfulfilled[f.id] = "incomplete dimensions (needs diameter, z_start, z_end)"

    # build the profile; at a +Z-facing wall (radius drops along +Z) hold the larger radius
    pts: list[ProfilePoint] = []
    held_r: float | None = None
    for z0, z1, r0, r1, f in segs:
        if f.id in unfulfilled:
            continue
        prev_r = pts[-1].x_dia / 2.0 if pts else None
        if prev_r is not None and r0 < prev_r - 1e-9 and abs(pts[-1].z - z0) < 1e-9:
            # wall facing +Z: cannot be formed by a right-hand OD tool
            unfulfilled[f.id] = (f"starts at a +Z-facing shoulder at Z{z0:.3f} (dia {2 * prev_r:.4f} to {2 * r0:.4f}); "
                                 "needs a grooving or back-turning tool; material left at the larger diameter")
            held_r = prev_r
            pts.append(ProfilePoint(z=z1, x_dia=2 * held_r, feature_id=f.id))
            continue
        if held_r is not None and r0 < held_r - 1e-9:
            # still below the held radius: cannot come back down without the wall
            unfulfilled[f.id] = f"lies below the held diameter {2 * held_r:.4f} behind a +Z-facing shoulder; second operation"
            pts.append(ProfilePoint(z=z1, x_dia=2 * held_r, feature_id=f.id))
            continue
        held_r = None
        if not pts or abs(pts[-1].z - z0) > 1e-9 or abs(pts[-1].x_dia / 2.0 - r0) > 1e-9:
            pts.append(ProfilePoint(z=z0, x_dia=2 * r0, feature_id=f.id))
        pts.append(ProfilePoint(z=z1, x_dia=2 * r1, feature_id=f.id))
    if len(pts) < 2:
        plan.assumptions.append("no complete turned features; only facing planned")

    face = next((f for f in manifest.features if f.kind == FeatureKind.face), None)
    ops: list[Operation] = [Operation(id="op_face", kind=OpKind.face, tool_id=tool_id,
                                      feature_ids=[face.id] if face else [], z=0.0, sfm=sfm_finish, max_rpm=max_rpm,
                                      feed_ipr=feed_finish, description="face the bar end at Z0")]
    if len(pts) >= 2:
        covered = sorted({p.feature_id for p in pts if p.feature_id and p.feature_id not in unfulfilled})
        r_min = min(p.x_dia for p in pts) / 2.0
        removal = stock_d / 2.0 - r_min
        if removal > max_doc:
            ops.append(Operation(id="op_rough", kind=OpKind.rough_turn, tool_id=tool_id, feature_ids=[], profile=pts,
                                 doc_radial=doc, finish_allowance_x=0.006, finish_allowance_z=0.002, sfm=sfm_rough,
                                 max_rpm=max_rpm, feed_ipr=feed_rough,
                                 description=f"rough in passes of {doc:.3f} radial (stock removal {removal:.3f} radial exceeds {max_doc:.3f})",
                                 justification="the bar re-enters the guide bushing between passes; see bushing_support policy"))
            plan.assumptions.append(f"multi-pass roughing at {doc:.3f} in radial per pass; the bar re-enters the bushing between passes")
        ops.append(Operation(id="op_finish", kind=OpKind.turn_profile, tool_id=tool_id, feature_ids=covered, profile=pts,
                             sfm=sfm_finish, max_rpm=max_rpm, feed_ipr=feed_finish,
                             description="single finish pass along the profile toward +Z"))
    plan.operations = ops
    plan.unfulfilled_feature_ids = sorted(unfulfilled)
    for fid, why in unfulfilled.items():
        plan.assumptions.append(f"{fid} unfulfilled: {why}")
    plan.rationale = ("Deterministic plan (no model): face, " + ("rough + " if any(o.kind == OpKind.rough_turn for o in ops) else "")
                      + "finish along the turned profile with the setup's OD tool. Features that need other tools are declared, not faked.")
    return plan
