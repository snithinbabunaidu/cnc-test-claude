"""Generated turned-part drawings with known answers.

Each case is one drawing image and its truth: the PartModel the drawing states, including where every
dimension is written. Cases vary in units, dimensioning scheme (from the datum, chained or mixed),
tolerance style, which end carries the datum, proportions that are not to scale, fonts and scan
artefacts. A case is reproducible from its seed on the same machine and fonts.
"""
from __future__ import annotations

import json
import math
import os
import random
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ..partmodel import DrawingDimension, PartModel, Segment
from ..schemas import Dim, Feature, FeatureKind
from .pdf import write_pdf

PAGE_W, PAGE_H = 2200, 1600
AXIS_Y = 545
VIEW_LEFT, VIEW_WIDTH = 360, 1480
ROW = 54  # vertical spacing of dimension rows
TITLE_TOP = 1190
INK = (20, 30, 42)

MATERIALS = [("440C", "annealed"), ("440C", "hardened"), ("303", "annealed"), ("416", "annealed"),
             ("17-4 PH", "H900"), ("6061", "T6"), ("C360 BRASS", "half hard")]
FONT_FILES = ["arial.ttf", "calibri.ttf", "consola.ttf", "times.ttf", "verdana.ttf", "tahoma.ttf",
              "DejaVuSans.ttf", "DejaVuSerif.ttf"]


class LayoutError(Exception):
    """The sampled drawing could not be laid out without overlapping text."""


def _font_paths() -> list[str]:
    folders = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts", Path("/usr/share/fonts/truetype/dejavu")]
    return [str(folder / name) for folder in folders for name in FONT_FILES if (folder / name).exists()]


def _font(path: str | None, size: int):
    return ImageFont.truetype(path, size) if path else ImageFont.load_default(size)


def _number(value: float, places: int, units: str) -> str:
    text = f"{value:.{places}f}"
    return text[1:] if units == "in" and text.startswith("0.") else text


@dataclass
class Tolerance:
    style: str  # symmetric | bilateral | limits | general
    plus: float
    minus: float


# --------------------------------------------------------------------------- the part
def _sample_tolerance(rng: random.Random, units: str, places: int, general: dict, diameter: bool) -> Tolerance:
    styles = ["symmetric", "bilateral", "general"] + (["limits"] if diameter else [])
    weights = [4, 2, 3] + ([1.5] if diameter else [])
    style = rng.choices(styles, weights)[0]
    if style == "general":
        return Tolerance(style, general[places], general[places])
    step = rng.choice([0.0005, 0.001, 0.002] if units == "in" else [0.01, 0.02, 0.05])
    if style == "bilateral":
        return Tolerance(style, step, 0.0) if rng.random() < 0.4 else Tolerance(style, 0.0, step)
    return Tolerance(style, step, step)


def _tolerance_places(units: str, tolerance: Tolerance) -> int:
    largest = max(tolerance.plus, tolerance.minus)
    if units == "in":
        return 4 if abs(largest * 1000 - round(largest * 1000)) > 1e-6 else 3
    return 2


def _dimension_text(prefix: str, value: float, places: int, units: str, tolerance: Tolerance) -> str:
    nominal = _number(value, places, units)
    if tolerance.style == "general":
        return prefix + nominal
    tp = _tolerance_places(units, tolerance)
    if tolerance.style == "symmetric":
        return f"{prefix}{nominal} ±{_number(tolerance.plus, tp, units)}"
    if tolerance.style == "bilateral":
        return f"{prefix}{nominal} +{_number(tolerance.plus, tp, units)}/-{_number(tolerance.minus, tp, units)}"
    limit_places = max(places, tp)
    upper = _number(value + tolerance.plus, limit_places, units)
    lower = _number(value - tolerance.minus, limit_places, units)
    return f"{prefix}{upper} / {lower}"


def _sample_part(rng: random.Random) -> dict:
    units = "mm" if rng.random() < 0.3 else "in"
    if units == "in":
        stock = rng.choice([0.25, 0.3125, 0.375, 0.5])
        diameter_places, length_places, low, high = [3, 4], 3, 0.09, 1.2
        general = {3: rng.choice([0.002, 0.005]), 4: rng.choice([0.0005, 0.001])}
    else:
        stock = rng.choice([6.0, 8.0, 10.0, 12.0])
        diameter_places, length_places, low, high = [1, 2], rng.choice([1, 2]), 2.0, 30.0
        general = {1: rng.choice([0.1, 0.2]), 2: rng.choice([0.02, 0.05])}

    sections = []
    count = rng.randint(2, 5)
    taper_after = rng.randrange(count - 1) if rng.random() < 0.25 else None
    previous = None
    for i in range(count):
        places = rng.choice(diameter_places)
        while True:
            diameter = round(rng.uniform(0.35, 0.92) * stock, places)
            if previous is None or abs(diameter - previous) > 0.06 * stock:
                break
        previous = diameter
        sections.append({"kind": "cylinder", "length": round(rng.uniform(low, high), length_places),
                         "diameter": diameter, "places": places})
        if taper_after == i:
            sections.append({"kind": "taper", "length": round(rng.uniform(low, high / 3 + low), length_places)})

    chamfer = None
    if rng.random() < 0.4:
        size = round(rng.uniform(0.04, 0.09) * stock, length_places)
        if size > 0 and size < sections[0]["length"] / 2 and 2 * size < sections[0]["diameter"] * 0.6:
            chamfer = size

    stock_places = (4 if abs(stock * 1000 - round(stock * 1000)) > 1e-6 else 3) if units == "in" else 1
    return {"units": units, "stock": stock, "stock_places": stock_places,
            "stock_tol": rng.choice([0.0005, 0.001] if units == "in" else [0.01, 0.02]),
            "sections": sections, "chamfer": chamfer, "length_places": length_places, "general": general,
            "scheme": rng.choice(["baseline", "chain", "mixed"]), "datum": rng.choice(["left", "left", "right"]),
            "material": rng.choice(MATERIALS), "number": f"SN-{rng.randint(10000, 99999)}",
            "revision": rng.choice("ABCDEF")}


def _truth_and_texts(rng: random.Random, spec: dict):
    """The PartModel the drawing will state, the dimensions to write and where they attach."""
    units, general, lp = spec["units"], spec["general"], spec["length_places"]
    sections = spec["sections"]
    stations = [0.0]
    for section in sections:
        stations.append(round(stations[-1] + section["length"], lp))

    dims: list[dict] = []

    def add(kind, text, nominal, tolerance, reference=False, **where) -> str:
        ident = f"D{len(dims) + 1}"
        dims.append({"id": ident, "kind": kind, "text": text, "nominal": nominal, "plus": tolerance.plus,
                     "minus": tolerance.minus, "reference": reference, **where})
        return ident

    chamfer_id = None
    if spec["chamfer"]:
        size = spec["chamfer"]
        tolerance = Tolerance("general", general[lp], general[lp])
        chamfer_id = add("chamfer", f"{_number(size, lp, units)} X 45°", size, tolerance, section=0)

    diameter_ids, diameter_values = {}, {}
    for i, section in enumerate(sections):
        if section["kind"] != "cylinder":
            continue
        places = section["places"]
        tolerance = _sample_tolerance(rng, units, places, general, diameter=True)
        text = _dimension_text("Ø", section["diameter"], places, units, tolerance)
        diameter_ids[i] = add("diameter", text, section["diameter"], tolerance, section=i)
        diameter_values[i] = Dim(value=section["diameter"], plus=tolerance.plus, minus=tolerance.minus, unit=units)

    last = len(sections)
    station_ids: dict[int, list[str]] = {}
    overall = None
    for k in range(1, last + 1):
        base = {"baseline": 0, "chain": k - 1}.get(spec["scheme"])
        if base is None:
            base = rng.choice([0, k - 1])
        value = round(stations[k] - stations[base], lp)
        tolerance = _sample_tolerance(rng, units, lp, general, diameter=False)
        ident = add("length", _dimension_text("", value, lp, units, tolerance), value, tolerance,
                    start=base, end=k)
        station_ids[k] = [ident] + (station_ids.get(base, []) if base else [])
        if k == last and base == 0:
            overall = Dim(value=value, plus=tolerance.plus, minus=tolerance.minus, unit=units)
    if overall is None and rng.random() < 0.6:  # overall length shown for information only
        value = stations[last]
        add("length", f"({_number(value, lp, units)})", value, Tolerance("general", 0.0, 0.0), reference=True,
            start=0, end=last)

    segments = []

    def z(k, offset=0.0):
        return Dim(value=round(stations[k] + offset, 4), unit=units)

    for i, section in enumerate(sections):
        ident = f"S{len(segments) + 1}"
        links = station_ids.get(i, []) + station_ids.get(i + 1, [])
        if i == 0 and spec["chamfer"]:
            size, full = spec["chamfer"], diameter_values[0]
            segments.append(Segment(id=ident, kind=FeatureKind.chamfer, z_start=z(0), z_end=z(0, size),
                                    d_start=Dim(value=round(full.value - 2 * size, 4), unit=units),
                                    d_end=Dim(value=full.value, unit=units),
                                    dimensions=[chamfer_id, diameter_ids[0]]))
            ident = f"S{len(segments) + 1}"
        start = z(0, spec["chamfer"]) if i == 0 and spec["chamfer"] else z(i)
        if section["kind"] == "cylinder":
            diameter = diameter_values[i]
            segments.append(Segment(id=ident, kind=FeatureKind.od_cylinder, z_start=start, z_end=z(i + 1),
                                    d_start=diameter, d_end=diameter,
                                    dimensions=[diameter_ids[i]] + links))
        else:
            segments.append(Segment(id=ident, kind=FeatureKind.taper, z_start=start, z_end=z(i + 1),
                                    d_start=Dim(value=diameter_values[i - 1].value, unit=units),
                                    d_end=Dim(value=diameter_values[i + 1].value, unit=units),
                                    dimensions=[diameter_ids[i - 1], diameter_ids[i + 1]] + links))

    stock_tolerance = Tolerance("symmetric", spec["stock_tol"], spec["stock_tol"])
    stock_text = _dimension_text("Ø", spec["stock"], spec["stock_places"], units, stock_tolerance)
    add("stock", f"STOCK: {stock_text} BAR", spec["stock"], stock_tolerance)

    material, condition = spec["material"]
    general_lines = []
    for places in sorted(general):
        value = general[places]
        shown = next(p for p in range(1, 6) if abs(value * 10 ** p - round(value * 10 ** p)) < 1e-9)
        label = "." + "X" * places if units == "in" else "X." + "X" * places
        general_lines.append(f"{label} ±{_number(value, max(shown, 3) if units == 'in' else shown, units)}")
    general_text = ", ".join(general_lines)
    part = PartModel(part_name=rng.choice(["PIN", "STEPPED PIN", "SHAFT", "SPINDLE PIN", "GUIDE PIN"]),
                     drawing_number=spec["number"], revision=spec["revision"], units=units,
                     material=material, material_condition=condition,
                     stock_diameter=Dim(value=spec["stock"], plus=spec["stock_tol"], minus=spec["stock_tol"],
                                        unit=units),
                     overall_length=overall, general_tolerance=general_text, segments=segments,
                     other_features=[Feature(id="FACE", kind=FeatureKind.face, z_start=Dim(value=0, unit=units),
                                             z_end=Dim(value=0, unit=units))])
    return part, dims, stations


# --------------------------------------------------------------------------- drawing
def _overlaps(a, b, pad=0.0) -> bool:
    return not (a[2] + pad <= b[0] or b[2] + pad <= a[0] or a[3] + pad <= b[1] or b[3] + pad <= a[1])


def _segment_hits_box(p, q, box, pad=0.0) -> bool:
    """Does the straight line p-q pass through box? (Liang-Barsky clipping.)"""
    x0, y0, x1, y1 = box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad
    dx, dy = q[0] - p[0], q[1] - p[1]
    t0, t1 = 0.0, 1.0
    for d, lo, hi, start in ((dx, x0, x1, p[0]), (dy, y0, y1, p[1])):
        if abs(d) < 1e-9:
            if start < lo or start > hi:
                return False
            continue
        near, far = (lo - start) / d, (hi - start) / d
        if near > far:
            near, far = far, near
        t0, t1 = max(t0, near), min(t1, far)
        if t0 > t1:
            return False
    return True


class _Sheet:
    """Draws on an image and records every operation, so the same sheet can be written as a vector PDF."""

    def __init__(self, font_path: str | None, size: int, line: int):
        self.image = Image.new("RGB", (PAGE_W, PAGE_H), "white")
        self.draw = ImageDraw.Draw(self.image)
        self.font = _font(font_path, size)
        self.font_path, self.size, self.line_width = font_path, size, line
        self.boxes: list[tuple] = []
        self.leaders: list[tuple] = []
        self.operations: list[tuple] = []

    def measure(self, text: str, font=None) -> tuple[float, float]:
        box = self.draw.textbbox((0, 0), text, font=font or self.font, anchor="lt")
        return box[2] - box[0], box[3] - box[1]

    def write(self, x, y, text, font=None):
        font = font or self.font
        self.draw.text((x, y), text, font=font, fill=INK, anchor="lt")
        baseline = y - self.draw.textbbox((0, 0), text, font=font, anchor="ls")[1]
        self.operations.append(("text", x, baseline, text, font.size))

    def text(self, x, y, text, font=None) -> tuple:
        font = font or self.font
        self.write(x, y, text, font)
        box = self.draw.textbbox((x, y), text, font=font, anchor="lt")
        self.boxes.append(box)
        return box

    def line(self, points, width=None):
        width = width or self.line_width
        self.draw.line(points, fill=INK, width=width)
        self.operations.append(("line", list(points), width))

    def rect(self, box, fill=None, outline=None):
        self.draw.rectangle(box, fill=fill, outline=INK if outline else None, width=outline or 1)
        self.operations.append(("rect", tuple(box), fill, outline))

    def arrow(self, tip, toward):
        angle = math.atan2(toward[1] - tip[1], toward[0] - tip[0])
        wings = [(tip[0] + 17 * math.cos(angle + s), tip[1] + 17 * math.sin(angle + s)) for s in (-0.28, 0.28)]
        self.draw.polygon([tip, *wings], fill=INK)
        self.operations.append(("polygon", [tip, *wings]))

    def free(self, box, pad=7) -> bool:
        inside = box[0] >= 70 and box[1] >= 70 and box[2] <= PAGE_W - 70 and box[3] <= PAGE_H - 70
        return (inside and not any(_overlaps(box, other, pad) for other in self.boxes)
                and not any(_segment_hits_box(p, q, box, 3) for p, q in self.leaders))

    def callout(self, text, anchor, lowest_y) -> tuple:
        """Text above the view with a leader to `anchor`, clear of other text and leaders."""
        w, h = self.measure(text)
        for row in range(9):
            y = lowest_y - h - row * ROW
            for shift in (0, -80, 80, -170, 170, -260, 260):
                x = anchor[0] + shift - w / 2
                box = (x, y, x + w, y + h)
                end = (anchor[0] + shift, y + h + 5)
                if self.free(box) and not any(_segment_hits_box(anchor, end, other, 4) for other in self.boxes):
                    self.line([anchor, end], 2)
                    self.arrow(anchor, end)
                    self.leaders.append((anchor, end))
                    return self.text(x, y, text)
        raise LayoutError(f"no room for callout {text}")


def _draw(rng: random.Random, spec: dict, part: PartModel, dims: list[dict], stations: list[float],
          vector: bool = False):
    fonts = _font_paths()
    font = rng.choice(fonts) if fonts else None
    if vector:  # the PDF is set in Helvetica, which Arial matches width for width
        font = next((f for f in fonts if f.lower().endswith("arial.ttf")), font)
    sheet = _Sheet(font, rng.randint(27, 34), rng.choice([3, 4, 5]))
    sections = spec["sections"]
    diameters = [s["diameter"] for s in sections if s["kind"] == "cylinder"]
    half = lambda d: 36 + 148 * d / max(diameters)  # pixel half height; proportions are deliberately loose

    # axial layout: compressed lengths, so pixel distances do not give the dimensions away
    weights = [s["length"] ** rng.uniform(0.35, 0.75) for s in sections]
    widths = [max(130.0, VIEW_WIDTH * w / sum(weights)) for w in weights]
    scale = min(1.0, VIEW_WIDTH / sum(widths))
    widths = [w * scale for w in widths]
    offsets = [0.0]
    for w in widths:
        offsets.append(offsets[-1] + w)
    direction = 1 if spec["datum"] == "left" else -1
    start_x = VIEW_LEFT if direction == 1 else VIEW_LEFT + offsets[-1]
    X = lambda k, extra=0.0: start_x + direction * (offsets[k] + extra)

    ends = []  # (pixel half height at start, at end) per section
    for i, section in enumerate(sections):
        if section["kind"] == "cylinder":
            ends.append((half(section["diameter"]),) * 2)
        else:
            ends.append((half(sections[i - 1]["diameter"]), half(sections[i + 1]["diameter"])))
    chamfer_px = min(44.0, max(22.0, widths[0] * 0.2)) if spec["chamfer"] else 0.0
    face_half = ends[0][0] - chamfer_px * 0.8 if spec["chamfer"] else ends[0][0]

    for sign in (-1, 1):  # outline, top and bottom
        points = [(X(0), AXIS_Y), (X(0), AXIS_Y + sign * face_half)]
        if spec["chamfer"]:
            points.append((X(0, chamfer_px), AXIS_Y + sign * ends[0][0]))
        for i, (h0, h1) in enumerate(ends):
            if not (i == 0 and spec["chamfer"]):
                points.append((X(i), AXIS_Y + sign * h0))
            points.append((X(i + 1), AXIS_Y + sign * h1))
        points.append((X(len(sections)), AXIS_Y))
        sheet.line(points)
    for k in range(1, len(sections)):
        h = max(ends[k - 1][1], ends[k][0])
        sheet.line([(X(k), AXIS_Y - h), (X(k), AXIS_Y + h)])
    if spec["chamfer"]:
        sheet.line([(X(0, chamfer_px), AXIS_Y - ends[0][0]), (X(0, chamfer_px), AXIS_Y + ends[0][0])], 2)

    long_limit = 0.8 if spec["units"] == "in" else 20.0
    for i, section in enumerate(sections):  # break symbol on some long cylinders
        if section["kind"] == "cylinder" and section["length"] > long_limit and rng.random() < 0.5:
            h, middle = ends[i][0] + 6, X(i, widths[i] * 0.5)
            sheet.rect((middle - 14, AXIS_Y - h, middle + 14, AXIS_Y + h), fill="white")
            for edge in (-14, 14):
                zig = [(middle + edge + (8 if j % 2 else -8), AXIS_Y - h + j * 2 * h / 8) for j in range(9)]
                sheet.line(zig, 2)

    x = min(X(0), X(len(sections))) - 45  # centre line
    while x < max(X(0), X(len(sections))) + 45:
        sheet.line([(x, AXIS_Y), (x + 28, AXIS_Y)], 1)
        sheet.line([(x + 36, AXIS_Y), (x + 40, AXIS_Y)], 1)
        x += 48

    # datum A on the front face
    label_x = X(0) - direction * 120
    box = (label_x - 22, AXIS_Y - 46, label_x + 22, AXIS_Y - 2)
    sheet.rect(box, outline=2)
    sheet.line([(label_x + direction * 22, AXIS_Y - 24), (X(0), AXIS_Y - 24)], 2)
    w, h = sheet.measure("A")
    sheet.write(label_x - w / 2, AXIS_Y - 24 - h / 2, "A")
    sheet.boxes.append(box)

    # callouts above the view
    placed: dict[str, tuple] = {}
    lowest = AXIS_Y - max(max(e) for e in ends) - 40
    for dim in dims:
        if dim["kind"] == "chamfer":
            anchor = (X(0, chamfer_px / 2), AXIS_Y - (face_half + ends[0][0]) / 2)
            placed[dim["id"]] = sheet.callout(dim["text"], anchor, lowest)
    for dim in dims:
        if dim["kind"] == "diameter":
            i = dim["section"]
            anchor = (X(i, widths[i] * rng.uniform(0.35, 0.65)), AXIS_Y - ends[i][0])
            placed[dim["id"]] = sheet.callout(dim["text"], anchor, lowest)

    # length dimensions below the view, shortest nearest the part
    lengths = sorted((d for d in dims if d["kind"] == "length"),
                     key=lambda d: (d["reference"], offsets[d["end"]] - offsets[d["start"]], d["end"]))
    first_row = AXIS_Y + max(max(e) for e in ends) + 78
    rows = {d["id"]: first_row + n * ROW for n, d in enumerate(lengths)}
    if rows and max(rows.values()) > TITLE_TOP - 20:
        raise LayoutError("too many dimension rows")
    deepest: dict[int, float] = {}
    for d in lengths:
        for k in (d["start"], d["end"]):
            deepest[k] = max(deepest.get(k, 0), rows[d["id"]])
    extension = []
    for k, bottom in deepest.items():
        below = max(([face_half] if k == 0 else [ends[k - 1][1]]) + ([ends[k][0]] if k < len(sections) else []))
        p, q = (X(k), AXIS_Y + below + 10), (X(k), bottom + 14)
        sheet.line([p, q], 2)
        extension.append((p, q))
    for d in lengths:
        y = rows[d["id"]]
        left, right = sorted((X(d["start"]), X(d["end"])))
        sheet.line([(left, y), (right, y)], 2)
        sheet.arrow((left, y), (right, y))
        sheet.arrow((right, y), (left, y))
        w, h = sheet.measure(d["text"])
        crossing = sorted({left, right, *[p[0] for p, q in extension if left < p[0] < right and q[1] > y - h - 8]})
        candidates = [(a + b) / 2 - w / 2 for a, b in sorted(zip(crossing, crossing[1:]),
                                                               key=lambda g: abs((g[0] + g[1]) - (left + right)))]
        candidates = [(left + right) / 2 - w / 2] + candidates + [right + 24, left - w - 24]
        for x in candidates:
            box = (x, y - h - 9, x + w, y - 9)
            if sheet.free(box, 6) and not any(_segment_hits_box(p, q, box, 4) for p, q in extension):
                if x > right or x + w < left:
                    sheet.line([(right, y) if x > right else (x, y), (x + w, y) if x > right else (left, y)], 2)
                placed[d["id"]] = sheet.text(x, y - h - 9, d["text"])
                break
        else:
            raise LayoutError(f"no room for length {d['text']}")

    # notes and title block
    small = _font(sheet.font_path, sheet.size - 4)
    notes = ["NOTES:", "1. DATUM A IS THE FRONT FACE (Z0).", f"2. {next(d['text'] for d in dims if d['kind'] == 'stock')}"]
    notes += rng.sample(["REMOVE ALL BURRS.", "BREAK SHARP EDGES .005 MAX." if spec["units"] == "in"
                         else "BREAK SHARP EDGES 0.1 MAX.", "SURFACE FINISH 32 Ra MAX.", "CLEAN AND PASSIVATE.",
                         "NO SCRATCHES ON GROUND DIAMETERS."], rng.randint(1, 3))
    y = TITLE_TOP + 30
    for n, line in enumerate(notes):
        box = sheet.text(90, y, line if n < 3 else f"{n}. {line}", small)
        if n == 2:
            placed[next(d["id"] for d in dims if d["kind"] == "stock")] = box
        y += 46
    units = "INCHES" if spec["units"] == "in" else "MILLIMETERS"
    general = part.general_tolerance.split(", ")
    block = [f"TITLE: {part.part_name}", f"DWG NO: {part.drawing_number}    REV: {part.revision}",
             f"MATERIAL: {part.material}    CONDITION: {part.material_condition.upper()}",
             f"UNITS: {units}    SCALE: {rng.choice(['NONE', '4:1', '2:1', '8:1'])}",
             "TOLERANCES UNLESS NOTED:", *general, "DO NOT SCALE DRAWING"]
    top, left_edge, row = TITLE_TOP + 5, 1330, 42
    sheet.rect((left_edge, top, PAGE_W - 60, top + row * len(block) + 12), outline=2)
    for n, line in enumerate(block):
        sheet.text(left_edge + 18, top + 12 + row * n, line, small)
        sheet.line([(left_edge, top + 6 + row * (n + 1)), (PAGE_W - 60, top + 6 + row * (n + 1))], 1)
    sheet.rect((40, 40, PAGE_W - 40, PAGE_H - 40), outline=3)
    return sheet, placed


def _scan(rng: random.Random, image: Image.Image, boxes: dict):
    """Greyscale, slight rotation, blur, noise and a lower resolution, with the boxes moved to match."""
    angle, blur, factor = rng.uniform(-1.2, 1.2), rng.uniform(0.3, 0.8), rng.uniform(0.7, 0.9)
    grey = image.convert("L").rotate(angle, resample=Image.BICUBIC, fillcolor=255)
    grey = grey.filter(ImageFilter.GaussianBlur(blur))
    grey = grey.resize((round(PAGE_W * factor), round(PAGE_H * factor)), Image.LANCZOS)
    noise = np.random.default_rng(rng.randrange(2 ** 32)).normal(0, rng.uniform(3, 9), (grey.height, grey.width))
    grey = Image.fromarray(np.clip(np.asarray(grey, dtype=np.float32) + noise, 0, 255).astype(np.uint8))
    radians = math.radians(angle)
    cx, cy = PAGE_W / 2, PAGE_H / 2

    def moved(x, y):  # PIL rotates anticlockwise on screen for a positive angle
        dx, dy = x - cx, y - cy
        return (cx + dx * math.cos(radians) + dy * math.sin(radians),
                cy - dx * math.sin(radians) + dy * math.cos(radians))

    result = {}
    for ident, (x0, y0, x1, y1) in boxes.items():
        corners = [moved(x, y) for x in (x0, x1) for y in (y0, y1)]
        xs, ys = [c[0] * factor for c in corners], [c[1] * factor for c in corners]
        result[ident] = (min(xs), min(ys), max(xs), max(ys))
    return grey, result, rng.randint(55, 85)


def _compose(seed: int, vector: bool = False):
    """A sampled part laid out on a sheet without overlapping text."""
    for attempt in range(40):
        rng = random.Random(seed * 1009 + attempt)
        spec = _sample_part(rng)
        part, dims, stations = _truth_and_texts(rng, spec)
        try:
            sheet, boxes = _draw(rng, spec, part, dims, stations, vector)
        except LayoutError:
            continue
        facts = {"seed": seed, "units": spec["units"], "scheme": spec["scheme"], "datum": spec["datum"],
                 "segments": len(part.segments), "attempt": attempt}
        return rng, spec, part, dims, sheet, boxes, facts
    raise LayoutError(f"seed {seed}: no layout found in 40 attempts")


def _attach_dimensions(part: PartModel, dims: list[dict], boxes: dict, width: int, height: int, units: str):
    part.dimensions = [DrawingDimension(
        id=d["id"], kind=d["kind"], text=d["text"], nominal=d["nominal"], plus=d["plus"], minus=d["minus"],
        unit=units, reference=d["reference"],
        box=tuple(round(v, 5) for v in (boxes[d["id"]][0] / width, boxes[d["id"]][1] / height,
                                         boxes[d["id"]][2] / width, boxes[d["id"]][3] / height)))
        for d in dims]


def make_case(seed: int, scan: bool | None = None) -> tuple[Image.Image, PartModel, dict, int | None]:
    """One drawing: image, truth, facts about the case, and the JPEG quality if it is a scan."""
    rng, spec, part, dims, sheet, boxes, facts = _compose(seed)
    image = sheet.image
    is_scan = rng.random() < 0.5 if scan is None else scan
    quality = None
    if is_scan:
        image, boxes, quality = _scan(rng, image, boxes)
    _attach_dimensions(part, dims, boxes, image.width, image.height, spec["units"])
    return image, part, {**facts, "scan": is_scan}, quality


def make_pdf_case(seed: int) -> tuple[bytes, PartModel, dict]:
    """One drawing as a CAD-style vector PDF, with a text layer."""
    _, spec, part, dims, sheet, boxes, facts = _compose(seed, vector=True)
    _attach_dimensions(part, dims, boxes, PAGE_W, PAGE_H, spec["units"])
    return write_pdf(sheet.operations, PAGE_W, PAGE_H, INK), part, {**facts, "scan": False, "vector": True}


def generate(out: Path, count: int, seed: int = 1, scan: bool | None = None, progress=None,
             vector: bool = False) -> list[dict]:
    """Write images/, truth/ and index.json under `out`. Case i uses seed + i."""
    out = Path(out)
    (out / "images").mkdir(parents=True, exist_ok=True)
    (out / "truth").mkdir(parents=True, exist_ok=True)
    index = []
    for i in range(count):
        ident = f"case_{seed + i:06d}"
        if vector:
            document, part, facts = make_pdf_case(seed + i)
            name = f"{ident}.pdf"
            (out / "images" / name).write_bytes(document)
        else:
            image, part, facts, quality = make_case(seed + i, scan)
            name = f"{ident}.jpg" if quality else f"{ident}.png"
            if quality:
                image.save(out / "images" / name, quality=quality)
            else:
                image.save(out / "images" / name, compress_level=1)
        (out / "truth" / f"{ident}.json").write_text(part.model_dump_json(indent=1), encoding="utf-8")
        index.append({"id": ident, "image": f"images/{name}", **facts})
        if progress and (i + 1) % 250 == 0:
            progress(f"{i + 1}/{count} cases")
    (out / "index.json").write_text(json.dumps(index, indent=1), encoding="utf-8")
    return index
