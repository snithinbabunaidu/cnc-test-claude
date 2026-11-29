"""Cutting limits: what the shop allows this tool to do in this material, judged move by move."""
from __future__ import annotations

import math

import numpy as np
import shapely

from ..schemas import CheckResult, Finding, Status
from ..sim.turning2d import MoveResult, SimResult

_DEPTH_TOLERANCE = 1e-4  # in; sampling and polygon rounding


def held_depth(move: MoveResult, hold: float, step: float = 0.001) -> tuple[str, float]:
    """The deepest cut a move keeps up over at least `hold` inches.

    For a move mostly along Z this is the radial depth; for a facing or plunging move it is the
    axial width. Shorter engagements, such as arriving at a shoulder, are not counted."""
    (z0, r0), (z1, r1) = move.start, move.end
    along_z = abs(z1 - z0) >= abs(r1 - r0)
    kind = "radial" if along_z else "axial"
    if move.cut is None or move.cut.is_empty:
        return kind, 0.0
    minz, minr, maxz, maxr = move.cut.bounds
    low, high = (minz, maxz) if along_z else (minr, maxr)
    positions = np.arange(low + step / 2, high, step)
    window = max(1, round(hold / step))
    if len(positions) < window:
        return kind, 0.0
    count = len(positions)
    ends = np.empty((count, 2, 2))
    if along_z:  # probe lines across the cut, in the radial direction
        ends[:, 0] = np.column_stack([positions, np.full(count, minr - 1.0)])
        ends[:, 1] = np.column_stack([positions, np.full(count, maxr + 1.0)])
    else:  # probe lines in the axial direction
        ends[:, 0] = np.column_stack([np.full(count, minz - 1.0), positions])
        ends[:, 1] = np.column_stack([np.full(count, maxz + 1.0), positions])
    thickness = shapely.length(shapely.intersection(shapely.linestrings(ends), move.cut))
    held = np.lib.stride_tricks.sliding_window_view(thickness, window).min(axis=1)
    return kind, float(held.max())


def check_cutting_limits(sim: SimResult, machine: dict, setup: dict, material: dict | None,
                         stock_diameter: float) -> CheckResult:
    title = "Feed, speed and depth within the shop's limits"
    if not material or not material.get("sfm_range") or not material.get("feed_ipr_range"):
        question = "Which material and condition is this, and what cutting limits does the shop use for it?"
        return CheckResult(id="cutting_limits", title=title, status=Status.UNKNOWN,
                           summary="no cutting limits for this material and condition",
                           findings=[Finding(message=question)])
    feed_low, feed_high = material["feed_ipr_range"]
    speed_low, speed_high = material["sfm_range"]
    max_rpm = machine.get("spindle_max_rpm")
    hold = float(setup.get("doc_hold_length", 0.020))
    depth_limits = {"radial": setup.get("max_radial_doc"), "axial": setup.get("max_axial_doc")}
    problems: dict[str, list[str]] = {}
    unknowns: dict[str, list[str]] = {}

    for move in sim.moves:
        m = move.motion
        if m.kind not in ("feed", "arc") or move.removed_area <= 1e-9:
            continue

        def problem(text: str, label: str = m.label):
            problems.setdefault(text, []).append(label)

        if m.feed_mode != "G99":
            problem("feed per minute (G98); turning limits are per revolution (G99)")
        elif m.feed is not None and not feed_low - 1e-9 <= m.feed <= feed_high + 1e-9:
            problem(f"feed {m.feed:g} in/rev is outside {feed_low:g} to {feed_high:g}")

        if m.s_value is not None:
            if m.css:
                if not speed_low <= m.s_value <= speed_high:
                    problem(f"surface speed {m.s_value:g} ft/min is outside {speed_low:g} to {speed_high:g}")
                if m.s_clamp_rpm is None:
                    problem("constant surface speed (G96) with no G50 speed clamp")
            else:
                if max_rpm and m.s_value > max_rpm:
                    problem(f"{m.s_value:g} rpm exceeds the machine maximum of {max_rpm:g}")
                diameter = min(stock_diameter, max(abs(m.start[0]), abs(m.end[0])))
                surface_speed = math.pi * diameter * m.s_value / 12.0
                if not speed_low <= surface_speed <= speed_high:
                    problem(f"fixed {m.s_value:g} rpm gives {surface_speed:.0f} ft/min at diameter {diameter:.4f}; "
                            f"limits {speed_low:g} to {speed_high:g}")

        kind, depth = held_depth(move, hold)
        limit = depth_limits[kind]
        if limit is None:
            unknowns.setdefault(f"the setup gives no {kind} depth-of-cut limit", []).append(m.label)
        elif depth > float(limit) + _DEPTH_TOLERANCE:
            problem(f"{kind} cut {depth:.4f} in deep over at least {hold:g} in; the limit is {float(limit):g}")

    findings = [Finding(block=labels[0], message=f"{text} ({len(labels)} cutting move(s))")
                for text, labels in list(problems.items()) + list(unknowns.items())]
    status = Status.FAIL if problems else Status.UNKNOWN if unknowns else Status.PASS
    return CheckResult(
        id="cutting_limits", title=title, status=status,
        summary="within limits" if status == Status.PASS else f"{len(findings)} limit problem(s)",
        findings=findings,
        assumptions=[f"limits for {material.get('name', 'this material')} (confirmed: {bool(material.get('verified'))}); "
                     "depth limits from the setup record; stock at its largest allowed diameter"])
