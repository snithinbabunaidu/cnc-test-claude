"""Deterministic postprocessor: OperationPlan -> FANUC 18i-TB (system A) program text.

No model is involved here. Given the same plan, setup and machine profile, the
output is byte-identical. All geometry (nose-radius compensation of the tip
path, approach/retract positions, Swiss single-pass ordering) is computed here
so the verifier can check the *emitted* program, not a description of it.

Nose radius handling: the program runs in G40 with imaginary-tip coordinates.
The tip path for a turned profile is computed as the dilation of the material
profile by the nose radius (center path) shifted back to the imaginary tip.
This is what G41/G42 would do on the control, done explicitly and visibly.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass

from ..schemas import OpKind, Operation, OperationPlan, ProfilePoint


@dataclass
class PostContext:
    machine: dict
    setup: dict
    program_number: int = 3300
    stock_diameter: float = 0.375
    stock_front_z: float = -0.030


def _fmt(v: float) -> str:
    s = f"{v:.4f}"
    if s == "-0.0000":
        s = "0.0000"
    return s


def _simplify(pts: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    """Douglas-Peucker on a (z, r) polyline."""
    if len(pts) < 3:
        return pts

    def dist(p, a, b):
        (x, y), (x1, y1), (x2, y2) = p, a, b
        dx, dy = x2 - x1, y2 - y1
        if dx == dy == 0:
            return math.hypot(x - x1, y - y1)
        t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        return math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))

    dmax, idx = 0.0, 0
    for i in range(1, len(pts) - 1):
        d = dist(pts[i], pts[0], pts[-1])
        if d > dmax:
            dmax, idx = d, i
    if dmax > tol:
        left = _simplify(pts[:idx + 1], tol)
        right = _simplify(pts[idx:], tol)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def profile_r(profile: list[tuple[float, float]], z: float) -> float | None:
    best = None
    for k in range(len(profile) - 1):
        (z0, r0), (z1, r1) = profile[k], profile[k + 1]
        lo, hi = min(z0, z1), max(z0, z1)
        if lo - 1e-12 <= z <= hi + 1e-12:
            v = max(r0, r1) if abs(z1 - z0) < 1e-12 else r0 + (r1 - r0) * (z - z0) / (z1 - z0)
            best = v if best is None else max(best, v)
    return best


def compensate_tip_path(profile: list[tuple[float, float]], rn: float, step: float = 0.0004,
                        chord_tol: float = 0.00003) -> list[tuple[float, float]]:
    """Imaginary-tip path that makes a nose of radius rn cut exactly `profile` (a (z, r)
    polyline, z non-decreasing, material below it). Center path = dilation of the
    profile by rn as a function of z; tip = center + (rn, -rn)."""
    if rn <= 0:
        return list(profile)
    z0 = profile[0][0]
    z1 = profile[-1][0]
    # dense sample of the profile
    n = max(2, int((z1 - z0) / step))
    zs = [z0 + (z1 - z0) * k / n for k in range(n + 1)]
    # include exact vertices
    for z, _ in profile:
        zs.append(z)
    zs = sorted(set(zs))
    rs = [profile_r(profile, z) for z in zs]
    # center path: for each center z, max over profile samples within rn
    out = []
    j0 = 0
    m = len(zs)
    zc_list = [z for z in zs]
    for zc in zc_list:
        best = -1.0
        while j0 < m and zs[j0] < zc - rn:
            j0 += 1
        j = j0
        while j < m and zs[j] <= zc + rn:
            dz = zs[j] - zc
            rr = rs[j] + math.sqrt(max(rn * rn - dz * dz, 0.0))
            if rr > best:
                best = rr
            j += 1
        if best < 0:
            best = profile_r(profile, zc) + rn
        out.append((zc + rn, best - rn))  # tip
    # vertical walls: the dilation of a jump gives a quarter circle; sampling handles it.
    return _simplify(out, chord_tol)


def extend_profile(prof: list[tuple[float, float]], lead_in: float, lead_out: float) -> list[tuple[float, float]]:
    """Extend the first/last non-vertical segment tangentially into the air so the nose
    radius enters and leaves along the surface direction (no corner sliver)."""
    prof = list(prof)
    if len(prof) >= 2 and lead_in > 0:
        (z0, r0), (z1, r1) = prof[0], prof[1]
        if z1 - z0 > 1e-9:
            slope = (r1 - r0) / (z1 - z0)
            prof.insert(0, (z0 - lead_in, r0 - slope * lead_in))
    if len(prof) >= 2 and lead_out > 0:
        (z0, r0), (z1, r1) = prof[-2], prof[-1]
        if z1 - z0 > 1e-9:
            slope = (r1 - r0) / (z1 - z0)
            prof.append((z1 + lead_out, r1 + slope * lead_out))
    return prof


def rough_levels(stock_r: float, prof: list[tuple[float, float]], doc: float, allow_x: float) -> list[float]:
    r_min = min(r for _, r in prof) + allow_x / 2.0
    levels = []
    lv = stock_r - doc
    while lv > r_min + 1e-9:
        levels.append(lv)
        lv -= doc
    return levels


class Fanuc18iTBPost:
    def __init__(self, ctx: PostContext):
        self.ctx = ctx
        self.lines: list[str] = []
        self.n = 0
        self.cur_x: float | None = None
        self.cur_z: float | None = None

    # ----------------------------------------------------------------- emit helpers
    @staticmethod
    def _safe_comment(text: str) -> str:
        # FANUC comments cannot nest parentheses; keep them plain ASCII upper case
        t = text.replace("(", "[").replace(")", "]").replace(";", ",")
        return "".join(ch if 32 <= ord(ch) < 127 else " " for ch in t).upper()

    def emit(self, code: str, comment: str | None = None):
        self.n += 10
        line = f"N{self.n:04d} {code};"
        if comment:
            line += f" ({self._safe_comment(comment)})"
        self.lines.append(line)

    def comment(self, text: str):
        self.lines.append(f"({self._safe_comment(text)})")

    def rapid(self, x: float | None = None, z: float | None = None, comment: str | None = None):
        words = []
        if x is not None:
            words.append(f"X{_fmt(x)}")
            self.cur_x = x
        if z is not None:
            words.append(f"Z{_fmt(z)}")
            self.cur_z = z
        self.emit("G00 " + " ".join(words), comment)

    def feed(self, x: float | None = None, z: float | None = None, f: float | None = None, comment: str | None = None):
        words = []
        if x is not None:
            words.append(f"X{_fmt(x)}")
            self.cur_x = x
        if z is not None:
            words.append(f"Z{_fmt(z)}")
            self.cur_z = z
        if f is not None:
            words.append(f"F{f:.4f}")
        self.emit("G01 " + " ".join(words), comment)

    # ----------------------------------------------------------------- program
    def build(self, plan: OperationPlan) -> tuple[str, dict[str, list[str]]]:
        """Returns (nc_text, feature_coverage: op_id -> feature_ids)."""
        c = self.ctx
        tools = {str(t.get("id", t["number"])): t for t in c.setup.get("tools", [])}
        coverage: dict[str, list[str]] = {}
        self.lines = ["%", f"O{c.program_number:04d};"]
        self.comment(f"generated by swissnc for {c.machine.get('display_name', c.machine.get('id'))}")
        self.comment(f"plan hash {hashlib.sha256(plan.model_dump_json().encode()).hexdigest()[:16]}")
        self.comment(f"stock dia {_fmt(c.stock_diameter)} bar, front protrusion {_fmt(-c.stock_front_z)} before facing")
        self.comment("x = diameter, z0 = finished front face, +z toward guide bushing")
        self.comment("g40 with imaginary tip: nose radius compensated in the coordinates")
        for a in plan.assumptions:
            self.comment("assumption: " + a)
        self.emit("G20 G18 G40 G80 G99", "inch / zx plane / no comp / no cycles / feed per rev")
        home = c.setup.get("reference_position_work_coords") or {"x_dia": c.stock_diameter + 0.4, "z": c.stock_front_z - 0.2}
        self.emit(f"G00 X{_fmt(home['x_dia'])} Z{_fmt(home['z'])}", "safe start position (setup record)")
        self.cur_x, self.cur_z = home["x_dia"], home["z"]
        current_tool = None
        spindle_on = False
        clear_x = c.stock_diameter + 0.030
        for op in plan.operations:
            t = tools.get(str(op.tool_id)) or tools.get(op.tool_id.lstrip("T").lstrip("0") or "1")
            if t is None:
                self.comment(f"operation {op.id} skipped: tool {op.tool_id} not in setup")
                continue
            tnum = int(t["number"])
            if current_tool != tnum:
                self.rapid(x=home["x_dia"], z=home["z"], comment="return to safe position for tool call")
                if c.machine.get("tool_code_format") == "star_gang":
                    self.emit(f"T{tnum}00", f"gang station {tnum}: {t.get('name', '')}")
                    self.emit(f"G00 X{_fmt(home['x_dia'])} Z{_fmt(home['z'])} T{tnum:02d}", f"apply wear offset {tnum:02d}")
                else:
                    self.emit(f"T{tnum:02d}{tnum:02d}", t.get("name", f"tool {tnum}"))
                current_tool = tnum
            # spindle
            if op.sfm:
                clamp = op.max_rpm or c.machine.get("spindle_max_rpm", 5000)
                self.emit(f"G50 S{int(clamp)}", "rpm clamp")
                self.emit(f"G96 S{op.sfm:.0f} M03", f"{op.sfm:.0f} sfm css, spindle cw")
            elif op.rpm:
                self.emit(f"G97 S{int(op.rpm)} M03", "fixed rpm, spindle cw")
            elif not spindle_on:
                self.emit("G97 S3000 M03", "default rpm (plan gave none)")
            spindle_on = True
            if op.coolant:
                self.emit(f"M{int(c.machine.get('coolant_on_m', 8)):02d}", "coolant on")
            rn = float(t.get("nose_radius", 0.0))
            feed = op.feed_ipr or 0.002
            self.comment(f"op {op.id}: {op.kind.value} {op.description}")
            if op.kind == OpKind.face:
                z = op.z if op.z is not None else 0.0
                self.rapid(x=clear_x, z=c.stock_front_z - op.approach_clearance_z, comment="approach in front of bar")
                self.rapid(z=z, comment="to face plane (in the air outside the bar)")
                self.feed(x=-0.010, f=feed, comment="face to past center")
                self.rapid(z=z - op.approach_clearance_z, comment="retract in -z (air side of the new face)")
                self.rapid(x=clear_x, comment="retract x")
            elif op.kind in (OpKind.turn_profile, OpKind.chamfer):
                prof = [(p.z, p.x_dia / 2.0) for p in op.profile]
                if len(prof) < 2:
                    self.comment(f"op {op.id}: profile has fewer than two points, skipped")
                    continue
                prof.sort(key=lambda p: p[0])
                lead = float(c.setup.get("lead_in", 0.020))
                ext = extend_profile(prof, lead_in=lead, lead_out=0.0)
                tip = compensate_tip_path(ext, rn)
                # approach: in the air in front of Z0 at the lead-in tip diameter
                z_air = tip[0][0] - op.approach_clearance_z
                self.rapid(x=clear_x, z=z_air, comment="approach clearance in front of face")
                self.rapid(x=2 * tip[0][1], comment="to lead-in diameter (in the air)")
                self.feed(z=tip[0][0], f=feed, comment="feed to lead-in start")
                for z, r in tip[1:]:
                    self.feed(x=2 * r, z=z, f=None)
                # lift off at 45 deg back toward -Z (already machined side), then clear in X
                self.feed(x=2 * tip[-1][1] + 0.020, z=tip[-1][0] - 0.010, f=feed, comment="lift off surface 45 deg")
                self.rapid(x=clear_x + 0.050, comment="retract x clear of stock")
            elif op.kind == OpKind.rough_turn:
                prof = [(p.z, p.x_dia / 2.0) for p in op.profile]
                if len(prof) < 2 or not op.doc_radial:
                    self.comment(f"op {op.id}: rough_turn needs a profile and doc_radial, skipped")
                    continue
                prof.sort(key=lambda p: p[0])
                allow_x = op.finish_allowance_x
                allow_z = op.finish_allowance_z
                z_air = min(prof[0][0], 0.0) - op.approach_clearance_z
                z_end = prof[-1][0] + float(c.setup.get("rough_overrun", 0.015))  # rough past the profile end
                stock_r = c.stock_diameter / 2.0
                levels = rough_levels(stock_r, prof, float(op.doc_radial), allow_x)
                self.comment(f"rough {len(levels)} passes of {op.doc_radial:.4f} radial, allowance x{allow_x:.4f} z{allow_z:.4f}")
                self.rapid(x=clear_x, z=z_air, comment="approach clearance in front of face")
                n_samp = max(50, int((z_end - z_air) / 0.002))
                # A pass stops short of a step and leaves that material for later. Stop only that far below
                # the level that the finish pass still stays within the setup's depth limit. Roughing further
                # than needed would thin the bar that goes back into the guide bushing.
                spare = (float(c.setup.get("max_radial_doc", 0.040)) - float(op.doc_radial) - allow_x / 2.0
                         - float(c.setup.get("stock_tolerance", 0.0)) / 2.0 - 0.0002)
                step_margin = min(rn, max(spare, 0.0))
                for k, lv in enumerate(levels, start=1):
                    # cut along +Z while the allowance profile (plus nose) stays below this level
                    z_stop = z_end
                    for j in range(n_samp + 1):
                        zq = z_air + (z_end - z_air) * j / n_samp
                        rq = profile_r(prof, zq - allow_z) if zq - allow_z >= prof[0][0] else None
                        if rq is not None and rq + allow_x / 2.0 + step_margin >= lv - 1e-9:
                            z_stop = zq - rn
                            break
                    if z_stop <= z_air + 1e-6:
                        continue
                    self.rapid(x=2 * lv, comment=f"rough pass {k}/{len(levels)} to x{2 * lv:.4f}")
                    self.feed(z=z_stop, f=feed)
                    self.feed(x=2 * (lv + 0.010), z=z_stop - 0.010, comment="45 deg retract")
                    self.rapid(x=clear_x, comment="clear x")
                    self.rapid(z=z_air, comment="bar retracts to start (re-enters bushing)")
                self.rapid(x=clear_x + 0.050, comment="retract x clear of stock")
            elif op.kind == OpKind.cutoff:
                self.comment(f"op {op.id}: cutoff requires a cutoff tool and sub-spindle sequence not in this setup; NOT EMITTED")
                continue
            else:
                self.comment(f"op {op.id}: {op.kind.value} is not supported by this postprocessor; NOT EMITTED")
                continue
            coverage[op.id] = list(op.feature_ids)
        self.emit(f"M{int(c.machine.get('coolant_off_m', 9)):02d}", "coolant off")
        self.emit("M05", "spindle stop")
        self.rapid(x=home["x_dia"], z=home["z"], comment="safe position")
        self.emit("M30", "program end")
        self.lines.append("%")
        return "\n".join(self.lines) + "\n", coverage


def post_process(plan: OperationPlan, machine: dict, setup: dict, program_number: int = 3300) -> tuple[str, dict[str, list[str]]]:
    if len(plan.operations) > 100:
        raise ValueError('Plan exceeds 100 operations')
    max_z = float(setup.get('modeled_bar_length', 8))
    for op in plan.operations:
        if len(op.profile) > 2000:
            raise ValueError(f'{op.id}: profile exceeds 2000 points')
        if any(p.z < 0 or p.z > max_z or p.x_dia < 0 or p.x_dia > machine.get('max_bar_diameter', 1.26) for p in op.profile):
            raise ValueError(f'{op.id}: profile is outside the modeled stock envelope')
        if op.doc_radial is not None and not .001 <= op.doc_radial <= float(setup.get('max_radial_doc', .04)):
            raise ValueError(f'{op.id}: roughing depth must be within the configured .001 inch to maximum depth range')
        if op.feed_ipr is not None and not 0 < op.feed_ipr <= .02:
            raise ValueError(f'{op.id}: feed is outside the supported turning range')
        if op.max_rpm is not None and not 0 < op.max_rpm <= machine.get('spindle_max_rpm', 7000):
            raise ValueError(f'{op.id}: spindle clamp exceeds the machine profile')
        if op.rpm is not None and not 0 < op.rpm <= machine.get('spindle_max_rpm', 7000):
            raise ValueError(f'{op.id}: spindle RPM exceeds the machine profile')
        if op.sfm is not None and not 0 < op.sfm <= 2000:
            raise ValueError(f'{op.id}: surface speed is outside the supported range')
    ctx = PostContext(machine=machine, setup=setup, program_number=program_number,
                      stock_diameter=float(setup.get("stock_diameter", 0.375)),
                      stock_front_z=-abs(float(plan.stock_protrusion_front or 0.03)))
    return Fanuc18iTBPost(ctx).build(plan)
