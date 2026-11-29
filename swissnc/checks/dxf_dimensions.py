"""Compare the requirements with a DXF's dimensions, and take from it what cannot be mistaken.

The comparison is the one made with a PDF's text (drawing_text.py), fed with the DXF's dimensions and
callouts; radius and angle dimensions are compared as well. Nothing here says which feature a number
belongs to, so only two things are filled in: a missing tolerance on a diameter, radius or angle when
everything the DXF says about that number agrees, and a missing stock diameter the drawing states.
Both stay open until a person confirms them. What cannot be read or is unclear becomes a question;
once a person has typed or confirmed every value it is a warning, except for a file that cannot be read.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from ..dxf import DxfDrawing
from ..dxf.drawing import UNIT_NAMES
from ..dxf.text import same_signs
from ..schemas import CheckResult, Dim, FeatureKind, Finding, RequirementsManifest, Source, Status
from .confirmation import PERSON_SOURCES, dimensions
from .drawing_text import DrawingText, Printed, check_drawing_text, parse_drawing_text

_SAME = 1e-6
_RADIUS = re.compile(r"(?<![A-Z0-9])S?R\s*(\d*\.\d+|\d+\.\d*)")
_CHAMFER_ANGLE = re.compile(r"X\s*45")
_GENERAL_NOTE = re.compile(r"TOLERANCE|\.X", re.IGNORECASE)  # lines a general tolerance can be stated in
# a line that states the bar itself: "STOCK: Ø.375", "BAR STOCK Ø.375", "Ø.375 BAR"; not "leave .010 stock on Ø.2"
_BAR = re.compile(r"\W*(?:(?:RAW|BAR)[\s_]+)?STOCK(?:[\s_]+(?:SIZE|BAR|DIA(?:METER)?))?\s*[:=]?\s*Ø"
                  r"|\W*Ø\s*[\d.]+[^A-Z]*\bBAR\b", re.IGNORECASE)
_FILLED = {"stock_diameter": "stock", "diameter": "diameter", "diameter_end": "diameter", "radius": "radius",
           "angle_deg": "angle"}
_ONLY = ("only the DXF's dimensions and text are read, not the part's geometry; it cannot tell which feature a "
         "number belongs to")


@dataclass
class Stated:
    """Every number the drawings state, by what it measures."""
    text: DrawingText  # diameters, lengths, chamfers and stock, as the PDF check takes them
    radii: list[Printed] = field(default_factory=list)
    angles: list[Printed] = field(default_factory=list)  # angle dimensions and the angles of chamfer dimensions
    chamfer_text: list[Printed] = field(default_factory=list)  # 45 degrees, from chamfers written as plain text
    doubted: list[tuple[str, Printed]] = field(default_factory=list)  # (kind, number) a person must look at
    drawn: list[Printed] = field(default_factory=list)  # those stated by a dimension, not just by text
    bar: list[Printed] = field(default_factory=list)  # stock sizes stated as the bar's own


def stated(drawings: list[DxfDrawing], unit: str) -> Stated:
    callouts = parse_drawing_text("\n".join(line for d in drawings for line in d.callouts), unit)
    everything = same_signs("\n".join(line for d in drawings for line in d.text))
    found = Stated(DrawingText(callouts.diameters, callouts.lengths, callouts.chamfers, callouts.stock, everything))
    lists = {"diameter": found.text.diameters, "length": found.text.lengths, "chamfer": found.text.chamfers,
             "radius": found.radii, "angle": found.angles}
    for drawing in drawings:
        # a general tolerance note holds for its own drawing
        notes = "\n".join(line for line in drawing.callouts if _GENERAL_NOTE.search(line))
        bar_lines = "\n".join(line for line in drawing.callouts if _BAR.match(line))
        found.bar += parse_drawing_text(bar_lines, unit).stock
        for d in drawing.dimensions:
            low, high = d.low, d.high
            if low is None and d.kind in ("diameter", "length", "chamfer") and not (d.reference or d.basic):
                general = parse_drawing_text(f"{notes}\nØ{d.nominal:.{d.places}f}", unit).diameters[-1]
                low, high = general.low, general.high
            entry = Printed(d.nominal, low, high, d.reference, d.text)
            lists[d.kind].append(entry)
            found.drawn.append(entry)
            if d.angle is not None:
                found.angles.append(Printed(d.angle, None, None, d.reference, d.text))
            if d.doubt:
                found.doubted.append((d.kind, entry))
        for line in drawing.callouts:
            upper = line.upper()
            if not re.search(r"\b(?:NOTES?|MAX|MIN)\b", upper):
                found.radii += [Printed(float(m[1]), None, None, False, line) for m in _RADIUS.finditer(upper)]
                found.chamfer_text += [Printed(45.0, None, None, False, line) for _ in _CHAMFER_ANGLE.finditer(upper)]
    return found


# --------------------------------------------------------------------------- the checks
def check_dxf(manifest: RequirementsManifest, drawings: list[DxfDrawing], notes: str = "") -> list[CheckResult]:
    """`manifest` in the drawing's own units. Whether the files could be read, and whether the numbers match."""
    by_program = any(dim.source not in PERSON_SOURCES for _, _, dim in dimensions(manifest))
    asked = "error" if by_program else "warning"
    findings, usable = [], []
    for drawing in drawings:
        if drawing.error:
            findings.append(Finding(message=f"{drawing.name} could not be read: {drawing.error}. Replace it, or "
                                            "run the job without it."))
            continue
        findings += [Finding(message=f"{drawing.name}: {p}", severity=asked) for p in drawing.problems]
        findings += [Finding(message=f"{drawing.name}: {n}", severity="info") for n in drawing.notes]
        if drawing.unit and drawing.unit != manifest.unit:
            findings.append(Finding(severity=asked, message=(
                f"{drawing.name}: its dimensions are in {UNIT_NAMES[drawing.unit]} but the requirements are in "
                f"{UNIT_NAMES[manifest.unit]}, so its numbers were not compared")))
        elif drawing.dimensions or drawing.callouts:
            usable.append(drawing)
    results = [_result("dxf_read", "DXF files read", findings, "every dimension the drawing shows was read")]
    if usable:
        results.append(_compare(manifest, usable, notes, by_program))
    return results


def _result(check_id: str, title: str, findings: list[Finding], passed: str, assumptions=()) -> CheckResult:
    errors = sum(f.severity == "error" for f in findings)
    warnings = sum(f.severity == "warning" for f in findings)
    status = Status.UNKNOWN if errors else Status.WARN if warnings else Status.PASS
    summary = passed if status == Status.PASS else f"{errors + warnings} thing(s) to check against the drawing"
    return CheckResult(id=check_id, title=title, status=status, summary=summary, findings=findings,
                       assumptions=list(assumptions))


def _compare(manifest, drawings, notes: str, by_program: bool) -> CheckResult:
    found = stated(drawings, manifest.unit)
    used = [d.value for f in manifest.features for d in (f.diameter, f.diameter_end) if d is not None]
    found.text.diameters[:] = [p for p in found.text.diameters  # a reference diameter need not be used
                               if not p.reference or any(_close(p.nominal, value) for value in used)]
    scope = manifest
    if not found.text.stock:  # only what the DXF states can be held against it
        scope = scope.model_copy(update={"stock_diameter": None})
    if not re.search(r"\bMAT(?:ERIAL|'?L)?\b", found.text.everything.upper()):
        scope = scope.model_copy(update={"material": ""})
    findings = [Finding(message=f"DXF: {f.message}", severity=f.severity)
                for f in check_drawing_text(scope, "", notes, drawing=found.text).findings]

    def flag(message: str, dim: Dim | None = None):
        blocks = dim.source not in PERSON_SOURCES if dim is not None else by_program
        finding = Finding(message=f"DXF: {message}", severity="error" if blocks else "warning")
        if finding not in findings:
            findings.append(finding)

    for what, name, entries, also in (("radius", "radius", found.radii, []),
                                      ("angle", "angle_deg", found.angles, found.chamfer_text)):
        required = [(f"{f.id} {what}", getattr(f, name)) for f in manifest.features if getattr(f, name) is not None]
        for label, dim in required:
            same = [p for p in entries + also if _close(p.nominal, dim.value)]
            if not same:
                flag(f"{label} {dim.value:g} is not dimensioned on the drawing", dim)
            elif not any(p.low is None or (_close(p.low, dim.value - dim.minus)
                                           and _close(p.high, dim.value + dim.plus)) for p in same):
                flag(f"{label} {dim.value:g} is dimensioned, but not with tolerance +{dim.plus:g}/-{dim.minus:g}", dim)
        known = [dim.value for _, dim in required] + (_implied_angles(manifest) if what == "angle" else [])
        slack = 0.5 if what == "angle" else _SAME  # angles follow from rounded positions
        for p in entries:
            if not p.reference and not any(abs(p.nominal - value) <= slack for value in known):
                flag(f"the drawing shows {p.text.strip()} but no feature has that {what}")
    return _result("dxf_dimensions", "Numbers match the DXF's dimensions", findings,
                   "every number is stated in the DXF and every DXF dimension is used", [_ONLY])


def _implied_angles(manifest) -> list[float]:
    """Angles the tapers and chamfers of the requirements make: to the axis, to the face, or included."""
    angles = []
    for f in manifest.features:
        if f.kind in (FeatureKind.taper, FeatureKind.chamfer) and f.diameter and f.diameter_end \
                and f.z_start and f.z_end:
            rise = abs(f.diameter_end.value - f.diameter.value) / 2
            run = abs(f.z_end.value - f.z_start.value)
            if rise and run:
                half = math.degrees(math.atan2(rise, run))
                angles += [half, 90 - half, 2 * half, 180 - 2 * half]
    return angles


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= _SAME


# --------------------------------------------------------------------------- filling in
def _states(p: Printed, value: float) -> bool:
    """Whether a number in the drawing is `value`, as its nominal or as one of its limits."""
    return _close(p.nominal, value) or (p.low is not None and (_close(p.low, value) or _close(p.high, value)))


def fill_from_dxf(manifest: RequirementsManifest, drawings: list[DxfDrawing]) -> tuple[RequirementsManifest, list[str]]:
    """The requirements with what the DXF states beyond doubt added, and a line on each addition.

    Only files that state the requirements' unit are used. A tolerance is added only where a dimension
    states it, every other statement of the number agrees, and nothing doubtful or unread shows the
    number. A value a person typed or confirmed is never touched, and a value that is added to becomes
    a CAD value: open until a person confirms it.
    """
    usable = [d for d in drawings if not d.error and d.unit == manifest.unit]
    if not usable:
        return manifest, []
    found = stated(usable, manifest.unit)
    entries = {"stock": found.text.stock, "diameter": found.text.diameters, "radius": found.radii,
               "angle": found.angles + found.chamfer_text}
    unread = [float(number.replace(",", ".")) for d in usable for text in d.unread
              for number in re.findall(r"\d*[.,]?\d+", text)]
    result, filled = manifest.model_copy(deep=True), []
    for key, label, dim in dimensions(result):
        what = _FILLED.get(key.rsplit(".", 1)[-1])
        if not what or dim.source in PERSON_SOURCES or dim.plus or dim.minus \
                or (what != "angle" and dim.unit != manifest.unit):
            continue
        says = [p for p in entries[what] if not p.reference and _states(p, dim.value)]
        limits = {(None, None) if p.low is None else (round(p.low, 6), round(p.high, 6)) for p in says}
        trusted = found.bar if what == "stock" else found.drawn  # a note in plain text can veto, not supply
        if len(limits) != 1 or not any(p in trusted for p in says) \
                or any(kind == what and _states(p, dim.value) for kind, p in found.doubted) \
                or any(_close(number, dim.value) for number in unread):
            continue
        low, high = limits.pop()
        if low is None or low > dim.value + _SAME or high < dim.value - _SAME or high - low <= _SAME:
            continue
        dim.plus, dim.minus = round(max(high - dim.value, 0.0), 6), round(max(dim.value - low, 0.0), 6)
        _mark(dim, f"tolerance taken from the DXF: {says[0].text.strip()}")
        filled.append(f"{label} {dim.value:g}: tolerance +{dim.plus:g}/-{dim.minus:g}, from {says[0].text.strip()!r}")

    values = {(round(p.nominal, 6), None if p.low is None else (round(p.low, 6), round(p.high, 6)))
              for p in found.text.stock}
    if result.stock_diameter is None and found.bar and len(values) == 1:
        p = found.bar[0]
        low, high = (p.nominal, p.nominal) if p.low is None else (p.low, p.high)
        if low <= p.nominal + _SAME and high >= p.nominal - _SAME:
            result.stock_diameter = Dim(value=round(p.nominal, 6), plus=round(max(high - p.nominal, 0.0), 6),
                                        minus=round(max(p.nominal - low, 0.0), 6), unit=manifest.unit)
            _mark(result.stock_diameter, f"taken from the DXF: {p.text.strip()}")
            filled.append(f"stock diameter {p.nominal:g}, from {p.text.strip()!r}")
    return result, filled


def _mark(dim: Dim, note: str) -> None:
    dim.source = Source.cad
    dim.note = f"{dim.note}; {note}" if dim.note else note


def shown_values(drawings: list[DxfDrawing], unit: str) -> list[dict]:
    """What the DXF states, for the confirm screen to point at: {kind, values, text}."""
    found = stated([d for d in drawings if not d.error and d.unit in (None, unit)], unit)
    groups = (("stock", found.text.stock), ("diameter", found.text.diameters),
              ("length", found.text.lengths + found.text.chamfers), ("radius", found.radii),
              ("angle", found.angles + found.chamfer_text))
    return [{"kind": kind, "text": p.text.strip(),
             "values": [value for value in (p.nominal, p.low, p.high) if value is not None]}
            for kind, entries in groups for p in entries]
