"""Are the numbers in the requirements printed on the drawing, and are the printed ones used?

For a PDF with a text layer (a CAD export, not a scan), every diameter, tolerance and position in the
requirements is looked up in that text, and every printed diameter and length must be used. This
catches invented and misread numbers and dropped dimensions without any model. It cannot catch two
printed numbers taken for one another, or a reader and a person making the same mistake.

Values a program read that cannot be found become questions. Values a person typed or confirmed are
only warned about.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..partmodel import PROFILE_KINDS
from ..schemas import CheckResult, Dim, FeatureKind, Finding, RequirementsManifest, Status
from .confirmation import PERSON_SOURCES

_N = r"(?:\d+\.\d+|\.\d+|\d+)"
_TOLERANCE = rf"(?:\s*±\s*(?P<sym>{_N})|\s*\+\s*(?P<plus>{_N})\s*/?\s*-\s*(?P<minus>{_N}))?"
_DIAMETER = re.compile(rf"Ø\s*(?P<value>{_N})(?:\s*/\s*(?P<other>{_N}))?{_TOLERANCE}")
_CHAMFER = re.compile(rf"(?P<size>{_N})\s*X\s*45\s*°?")
_LENGTH = re.compile(rf"(?<![\w.±+\-])(?<![±+\-] )(?P<open>\(\s*)?(?P<value>{_N})(?P<close>\s*\))?{_TOLERANCE}"
                     r"(?![\w.])(?!\s*(?:±\s*[\d.]+\s*)?°)")  # a number followed by ° is an angle
_GENERAL = re.compile(rf"(?:\.(?P<x>X+)|X\.(?P<mx>X+))\s*=?\s*±\s*(?P<tol>{_N})")
_BLANKET = re.compile(rf"TOLERANCES?\b[^±\n]{{0,30}}±\s*(?P<tol>{_N})")
# title block and note lines hold numbers that are not part dimensions
_NOT_DIMENSIONS = re.compile(r"\b(TITLE|DWG|REV|MATERIAL|CONDITION|UNITS|SCALE|DATE|NOTES?|FINISH|MAX|MIN|RA|"
                             r"BURRS?|TOLERANCES?)\b|^\s*\d+\.\s+[A-Z]")
_SAME = 1e-6
_MOST_SUMS = 200_000
SCAN_SHARE = 0.5  # a page this much covered by pictures is a scan: any text on it was recognized, not written by CAD


@dataclass(frozen=True)
class Printed:
    nominal: float
    low: float | None  # acceptance limits; None when no tolerance is stated for it anywhere
    high: float | None
    reference: bool = False
    text: str = ""


@dataclass
class DrawingText:
    diameters: list[Printed]
    lengths: list[Printed]
    chamfers: list[Printed]
    stock: list[Printed]
    everything: str


def pdf_text(path: Path) -> str:
    """The text layer of the drawing's pages, or "" if there is none to rely on.

    There is none when the text is drawn as lines, and a scanned page is skipped even if it has a text layer:
    that text is character recognition, which can misread a number the same way a model does.
    """
    import pypdfium2 as pdfium
    document = pdfium.PdfDocument(Path(path).read_bytes())
    try:
        pages = []
        for index in range(len(document)):
            page = document[index]
            if picture_share(page) < SCAN_SHARE:
                textpage = page.get_textpage()
                pages.append(textpage.get_text_bounded())
                textpage.close()
            page.close()
    finally:
        document.close()
    text = "\n".join(pages)
    return text if len(re.findall(r"\d", text)) >= 4 else ""


def picture_share(page) -> float:
    """How much of a page raster pictures cover (a scan stored as strips adds up to the whole page)."""
    from pypdfium2.raw import FPDF_PAGEOBJ_IMAGE
    left, bottom, right, top = page.get_bbox()
    area = (right - left) * (top - bottom)
    covered = 0.0
    for picture in page.get_objects(filter=[FPDF_PAGEOBJ_IMAGE]):
        x0, y0, x1, y1 = picture.get_bounds()
        covered += max(0.0, min(x1, right) - max(x0, left)) * max(0.0, min(y1, top) - max(y0, bottom))
    return covered / area if area > 0 else 0.0


def _normalize(text: str) -> str:
    text = text.replace("⌀", "Ø").replace("ø", "Ø").replace("−", "-").replace("×", "X").replace("+/-", "±")
    return re.sub(r"\bDIA(?:METER)?\b\.?\s*", "Ø", text, flags=re.IGNORECASE)


def parse_drawing_text(text: str, unit: str) -> DrawingText:
    text = _normalize(text)
    general: dict[int, float] = {}
    for m in _GENERAL.finditer(text.upper()):
        general[len(m["x"] or m["mx"])] = float(m["tol"])
    blanket = _BLANKET.search(text.upper())

    def entry(match, value_text: str, reference=False) -> Printed:
        value = float(value_text)
        groups = match.groupdict()
        if groups.get("other"):
            a, b = value, float(groups["other"])
            return Printed((a + b) / 2, min(a, b), max(a, b), reference, match.group(0))
        if groups.get("sym"):
            plus = minus = float(groups["sym"])
        elif groups.get("plus"):
            plus, minus = float(groups["plus"]), float(groups["minus"])
        else:
            places = len(value_text.split(".")[1]) if "." in value_text else 0
            plus = minus = general.get(places, float(blanket["tol"]) if blanket else None)
        if plus is None or reference:
            return Printed(value, None, None, reference, match.group(0))
        return Printed(value, value - minus, value + plus, reference, match.group(0))

    found = DrawingText([], [], [], [], text)
    for line in text.splitlines():
        upper = line.upper()
        if "STOCK" in upper or re.search(r"\bBAR\b", upper):
            found.stock.extend(entry(m, m["value"]) for m in _DIAMETER.finditer(line))
            continue
        if _NOT_DIMENSIONS.search(upper) or _GENERAL.search(upper):
            continue
        found.diameters.extend(entry(m, m["value"]) for m in _DIAMETER.finditer(line))
        rest = _DIAMETER.sub(" ", line)
        found.chamfers.extend(entry(m, m["size"]) for m in _CHAMFER.finditer(rest.upper()))
        rest = _CHAMFER.sub(" ", rest.upper())
        for m in _LENGTH.finditer(rest):
            if unit == "in" and "." not in m["value"]:
                continue  # inch drawings write decimals; bare integers are counts or callout numbers
            found.lengths.append(entry(m, m["value"], reference=bool(m["open"] and m["close"])))
    return found


def _material_written(material: str, text: str, notes: str) -> bool:
    """Is the material named as words of its own, on the drawing's material line if it has one?"""
    lines = text.upper().splitlines()
    labelled = [line for line in lines if re.search(r"\bMAT(ERIAL|'?L)?\b", line)]
    where = "\n".join(labelled or lines) + "\n" + notes.upper()
    letters = [re.escape(c) for c in material.upper() if c.isalnum()]
    if not letters:
        return False
    return re.search(r"(?<![A-Z0-9.])" + r"[\s\-]*".join(letters) + r"(?![A-Z0-9])", where) is not None


def _sums(terms: list[float]) -> set[float] | None:
    """Every position reachable by adding printed lengths, each used once (None if there are too many)."""
    reachable = {0.0}
    for term in terms:
        reachable |= {round(r + term, 6) for r in reachable}
        if len(reachable) > _MOST_SUMS:
            return None
    return reachable


def check_drawing_text(manifest: RequirementsManifest, text: str, notes: str = "",
                       drawing: DrawingText | None = None) -> CheckResult:
    """`manifest` in the drawing's own units; `notes` are what the user typed alongside the drawing.
    `drawing` gives the stated numbers directly, instead of reading them from `text` (a DXF's dimensions)."""
    title = "Numbers match the drawing's printed text"
    drawing = drawing or parse_drawing_text(text, manifest.unit)
    typed = parse_drawing_text(notes, manifest.unit)
    close = lambda a, b: abs(a - b) <= _SAME
    dims = [d for f in manifest.features for d in (f.z_start, f.z_end, f.diameter, f.diameter_end) if d is not None]
    machine_read = any(d.source not in PERSON_SOURCES for d in dims)
    problems: list[tuple[str, bool]] = []  # message, blocks

    def flag(message: str, dim: Dim | None = None):
        blocks = dim.source not in PERSON_SOURCES if dim is not None else machine_read
        if (message, blocks) not in problems:
            problems.append((message, blocks))

    words = drawing.everything.upper()
    if manifest.unit == "mm" and re.search(r"\bINCH(ES)?\b", words):
        flag("the requirements are metric but the drawing says inches")
    if manifest.unit == "in" and re.search(r"\b(MILLIMET(ER|RE)S?|METRIC)\b", words):
        flag("the requirements are in inches but the drawing says millimetres")

    def diameter_check(label: str, dim: Dim, candidates: list[Printed]):
        low, high = dim.value - dim.minus, dim.value + dim.plus
        if any(p.low is not None and close(p.low, low) and close(p.high, high) for p in candidates):
            return
        same = [p for p in candidates if close(p.nominal, dim.value)]
        if any(p.low is None for p in same):
            return
        if same:
            flag(f"{label} {dim.value:g} is printed, but not with tolerance +{dim.plus:g}/-{dim.minus:g}", dim)
        else:
            flag(f"{label} {dim.value:g} is not printed on the drawing", dim)

    def printed(value: float) -> bool:
        return any(close(value, p.nominal) or (p.low is not None and (close(value, p.low) or close(value, p.high)))
                   for p in drawing.diameters)

    for f in manifest.features:
        if f.diameter is None:
            continue
        two_ended = f.kind in (FeatureKind.taper, FeatureKind.chamfer) or (
            f.diameter_end is not None and not close(f.diameter_end.value, f.diameter.value))
        if not two_ended:
            diameter_check(f"{f.id} diameter", f.diameter, drawing.diameters)
            continue
        end = f.diameter_end or f.diameter
        for dim, other in ((f.diameter, end), (end, f.diameter)):
            # a chamfer is dimensioned by one diameter and its size; the other diameter follows from them
            derived = f.kind == FeatureKind.chamfer and printed(other.value) and any(
                close(abs(other.value - dim.value), 2 * c.nominal) for c in drawing.chamfers)
            if not derived and not printed(dim.value):
                flag(f"{f.id} diameter {dim.value:g} is not printed on the drawing", dim)

    profile = [f for f in manifest.features if f.kind in PROFILE_KINDS or f.kind == FeatureKind.face]
    positions = [(f.id, d) for f in profile for d in (f.z_start, f.z_end) if d is not None]
    if manifest.overall_length:
        positions.append(("overall length", manifest.overall_length))
    terms = [p.nominal for p in drawing.lengths] + [p.nominal for p in drawing.chamfers]
    reachable = _sums(terms)
    reached = lambda value: any(abs(value - r) <= _SAME for r in reachable or ())
    # one end of a chamfer follows from the other and its printed size, also when that means subtracting
    derived = [b.value for f in manifest.features if f.kind == FeatureKind.chamfer and f.z_start and f.z_end
               for a, b in ((f.z_start, f.z_end), (f.z_end, f.z_start))
               if reached(a.value) and any(close(abs(b.value - a.value), c.nominal) for c in drawing.chamfers)]
    for label, dim in positions:
        if reachable is None:
            flag("too many printed numbers to check the positions against", dim)
            break
        if not reached(dim.value) and not any(close(dim.value, value) for value in derived):
            flag(f"{label}: position {dim.value:g} cannot be made from the printed lengths", dim)

    # everything printed must be used somewhere
    used = [d for f in manifest.features for d in (f.diameter, f.diameter_end) if d is not None]
    for p in drawing.diameters:
        if not any(close(p.nominal, d.value) or (p.low is not None and close(p.low, d.value - d.minus)
                                                 and close(p.high, d.value + d.plus))
                   or (p.low is not None and (close(p.low, d.value) or close(p.high, d.value))) for d in used):
            flag(f"the drawing shows {p.text.strip()} but no feature has that diameter")
    stations = {0.0} | {d.value for _, d in positions}
    other = [getattr(f, n).value for f in manifest.features for n in ("length", "depth", "radius") if getattr(f, n)]
    for p in drawing.lengths + drawing.chamfers:
        if p.reference:
            continue
        spanned = any(abs((b - a) - p.nominal) <= _SAME for a in stations for b in stations)
        if not spanned and not any(close(p.nominal, v) for v in other):
            flag(f"the drawing shows {p.text.strip()} but no distance in the requirements matches it")

    stock = manifest.stock_diameter
    if stock is not None and stock.source not in PERSON_SOURCES:
        diameter_check("stock diameter", stock, drawing.stock + typed.stock + typed.diameters + drawing.diameters)
    if manifest.material and not _material_written(manifest.material, drawing.everything, notes):
        flag(f"material {manifest.material!r} is not written on the drawing or in the notes")

    findings = [Finding(message=message, severity="error" if blocks else "warning") for message, blocks in problems]
    blocking = sum(blocks for _, blocks in problems)
    status = Status.UNKNOWN if blocking else Status.WARN if problems else Status.PASS
    summary = ("every number is printed on the drawing and every printed dimension is used" if status == Status.PASS
               else f"{len(problems)} number(s) to check against the drawing")
    return CheckResult(id="drawing_text", title=title, status=status, summary=summary, findings=findings,
                       assumptions=["only the PDF's text layer is read; it cannot tell which feature a number belongs to"])
