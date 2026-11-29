"""Do the requirements describe one possible part?

A drawing reader that takes a number from the wrong place, drops a stretch or mixes up chained
dimensions usually leaves a profile that overlaps, has a hole in it or cannot fit the bar. A real
contradiction is a failure; missing information is a question.
"""
from __future__ import annotations

from ..partmodel import PROFILE_KINDS
from ..schemas import CheckResult, Finding, RequirementsManifest, Status

_SAME = 1e-6  # positions are written decimals: anything farther apart is a different position


def check_geometry(manifest: RequirementsManifest) -> CheckResult:
    problems: list[str] = []
    questions: list[str] = []
    stock = manifest.stock_diameter
    largest = stock.value + stock.plus if stock else None
    spans = []
    for f in manifest.features:
        for name in ("diameter", "diameter_end", "z_start", "z_end"):
            dim = getattr(f, name)
            if dim is not None and (dim.plus < 0 or dim.minus < 0):
                problems.append(f"{f.id}: the {name} tolerance is negative")
        if f.kind not in PROFILE_KINDS:
            continue
        if not (f.diameter and f.z_start and f.z_end):
            questions.append(f"{f.id}: what are its diameter, start and end? One of them is missing")
            continue
        start, end = f.z_start.value, f.z_end.value
        diameters = [d.value for d in (f.diameter, f.diameter_end) if d is not None]
        if end <= start + _SAME:
            problems.append(f"{f.id} ends at Z{end:g}, which is not after its start Z{start:g}")
            continue
        if start < -_SAME:
            problems.append(f"{f.id} starts in front of the front face, at Z{start:g}")
        if min(diameters) <= 0:
            problems.append(f"{f.id} has a diameter of zero or less")
        if largest is not None and max(diameters) > largest + _SAME:
            problems.append(f"{f.id} diameter {max(diameters):g} is larger than the {stock.value:g} bar")
        spans.append((start, end, f))

    spans.sort(key=lambda s: (s[0], s[1]))
    covered = 0.0  # the profile is known from the front face up to here
    previous = None
    for start, end, f in spans:
        if start < covered - _SAME and previous is not None:
            problems.append(f"{previous.id} and {f.id} both describe Z{start:g} to Z{min(end, covered):g}")
        elif start > covered + _SAME:
            questions.append(f"what is the diameter between Z{covered:g} and Z{start:g}? No feature covers it")
        if end > covered:
            covered, previous = end, f
    length = manifest.overall_length
    if spans and length is not None:
        if covered > length.value + length.plus + _SAME:
            problems.append(f"{previous.id} reaches Z{covered:g}, past the overall length {length.value:g}")
        elif covered < length.value - length.minus - _SAME:
            questions.append(f"what is the diameter between Z{covered:g} and the overall length "
                             f"Z{length.value:g}? No feature covers it")

    findings = [Finding(message=m) for m in problems + questions]
    status = Status.FAIL if problems else Status.UNKNOWN if questions else Status.PASS
    summary = ("the profile is complete and consistent" if status == Status.PASS
               else f"{len(problems)} contradiction(s), {len(questions)} gap(s)")
    return CheckResult(id="drawing_geometry", title="Requirements describe one possible part", status=status,
                       summary=summary, findings=findings)
