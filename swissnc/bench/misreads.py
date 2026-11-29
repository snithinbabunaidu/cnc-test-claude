"""How many reading mistakes do the model-free checks catch?

Takes the correct requirements for generated PDF drawings, plants one typical mistake at a time, and
asks the drawing-text and geometry checks whether anything objects. Correct requirements must pass:
every objection to them is a false alarm that would send a person to look for nothing.
"""
from __future__ import annotations

import random
from pathlib import Path

from ..checks.drawing_text import check_drawing_text, pdf_text
from ..checks.geometry import check_geometry
from ..partmodel import PROFILE_KINDS
from ..schemas import Feature, FeatureKind, RequirementsManifest, Status
from .generate import MATERIALS, make_pdf_case


def _profile(m: RequirementsManifest) -> list[Feature]:
    return sorted((f for f in m.features if f.kind in PROFILE_KINDS), key=lambda f: f.z_start.value)


def _wrong_digit(value: float, rng: random.Random) -> float:
    """The value with one of its significant digits read as another digit."""
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    places = [i for i, c in enumerate(text) if c.isdigit() and text[:i + 1].strip("0.")]
    while True:
        i = rng.choice(places)
        changed = float(text[:i] + rng.choice([d for d in "0123456789" if d != text[i]]) + text[i + 1:])
        if changed > 0:
            return changed


def _move_position(m: RequirementsManifest, old: float, new: float):
    for f in m.features:
        for dim in (f.z_start, f.z_end):
            if dim is not None and abs(dim.value - old) < 1e-9 and old != 0:
                dim.value = new
    if m.overall_length and abs(m.overall_length.value - old) < 1e-9:
        m.overall_length.value = new


def diameter_digit(m, rng):
    cylinders = [f for f in _profile(m) if f.kind == FeatureKind.od_cylinder]
    f = rng.choice(cylinders)
    f.diameter.value = _wrong_digit(f.diameter.value, rng)
    return True


def position_digit(m, rng):
    f = rng.choice(_profile(m))
    old = f.z_end.value
    _move_position(m, old, _wrong_digit(old, rng))
    return True


def tolerance(m, rng):
    f = rng.choice([f for f in _profile(m) if f.kind == FeatureKind.od_cylinder])
    d = f.diameter
    if d.plus == d.minus:
        factor = rng.choice([10, 0.1, 2])
        d.plus, d.minus = round(d.plus * factor, 5), round(d.minus * factor, 5)
    else:
        d.plus, d.minus = d.minus, d.plus
    return True


def diameters_swapped(m, rng):
    cylinders = [f for f in _profile(m) if f.kind == FeatureKind.od_cylinder]
    pairs = [(a, b) for i, a in enumerate(cylinders) for b in cylinders[i + 1:]
             if abs(a.diameter.value - b.diameter.value) > 1e-6]
    if not pairs:
        return False
    a, b = rng.choice(pairs)
    a.diameter, b.diameter = b.diameter, a.diameter
    return True


def stretch_dropped(m, rng):
    """A cylinder is missed and its neighbour stretched over the space, so the profile has no gap."""
    spans = _profile(m)
    choices = [i for i in range(1, len(spans)) if spans[i].kind == FeatureKind.od_cylinder
               and spans[i - 1].kind == FeatureKind.od_cylinder]
    if not choices:
        return False
    i = rng.choice(choices)
    spans[i - 1].z_end = spans[i].z_end.model_copy()
    m.features.remove(spans[i])
    return True


def stretch_missing(m, rng):
    """A stretch other than the first is simply left out."""
    spans = _profile(m)
    if len(spans) < 2:
        return False
    m.features.remove(rng.choice(spans[1:]))
    return True


def chain_read_from_datum(m, rng, part):
    """A chained length is taken as a distance from the datum."""
    positions = sorted({f.z_end.value for f in _profile(m)})
    lengths = [d.nominal for d in part.dimensions if d.kind == "length" and not d.reference]
    chained = [(b, v) for a, b in zip(positions, positions[1:]) for v in lengths if abs((b - a) - v) < 1e-9]
    if not chained:
        return False
    old, value = rng.choice(chained)
    _move_position(m, old, value)
    return True


def material(m, rng):
    m.material = rng.choice([name for name, _ in MATERIALS if name != m.material])
    return True


MISTAKES = {
    "a digit of a diameter misread": diameter_digit,
    "a digit of a position misread": position_digit,
    "a diameter tolerance misread": tolerance,
    "two diameters swapped": diameters_swapped,
    "a stretch merged into its neighbour": stretch_dropped,
    "a stretch left out": stretch_missing,
    "a chained length read from the datum": chain_read_from_datum,
    "the wrong material": material,
}


def _objections(manifest: RequirementsManifest, text: str) -> set[str]:
    results = (check_drawing_text(manifest, text), check_geometry(manifest))
    return {c.id for c in results if c.status in (Status.FAIL, Status.UNKNOWN)}


def measure(count: int, seed: int, workdir: Path) -> dict:
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    path = workdir / "case.pdf"
    false_alarms = []
    results = {name: {"planted": 0, "caught": 0, "by_text": 0, "by_geometry": 0} for name in MISTAKES}
    for number in range(seed, seed + count):
        document, part, _ = make_pdf_case(number)
        path.write_bytes(document)
        text = pdf_text(path)
        correct = part.to_manifest()
        if _objections(correct, text):
            false_alarms.append(number)
        for name, plant in MISTAKES.items():
            rng = random.Random(f"{number} {name}")
            wrong = correct.model_copy(deep=True)
            applied = plant(wrong, rng, part) if plant is chain_read_from_datum else plant(wrong, rng)
            if not applied or wrong == correct:
                continue
            objections = _objections(wrong, text)
            tally = results[name]
            tally["planted"] += 1
            tally["caught"] += bool(objections)
            tally["by_text"] += "drawing_text" in objections
            tally["by_geometry"] += "drawing_geometry" in objections
    return {"drawings": count, "first_seed": seed, "false_alarms": false_alarms, "mistakes": results}


def format_measurement(report: dict) -> str:
    lines = [f"{report['drawings']} PDF drawings (seeds from {report['first_seed']})",
             f"False alarms on correct requirements: {len(report['false_alarms'])} of {report['drawings']}", "",
             f"{'Planted mistake':38s} {'caught':>14s}   text  geometry"]
    for name, t in report["mistakes"].items():
        share = t["caught"] / t["planted"] if t["planted"] else 0.0
        lines.append(f"{name:38s} {t['caught']:5d}/{t['planted']:<5d} {share:4.0%} {t['by_text']:5d} {t['by_geometry']:9d}")
    return "\n".join(lines)
