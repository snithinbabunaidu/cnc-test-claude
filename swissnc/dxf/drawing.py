"""What a DXF drawing states: its dimensions, its other visible text and its units.

A dimension's value is the text the drawing shows for it, checked against the geometry it measures,
against the text typed over it and against the tolerance in its style. Whatever disagrees, or cannot
be read, is listed as a problem for a person. The part's geometry is not interpreted, so nothing here
says which feature a number belongs to.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import tags
from .text import UNKNOWN, plain, same_signs

LINEAR, ALIGNED, ANGULAR, DIAMETRIC, RADIAL, ANGULAR_3_POINT, ORDINATE = range(7)
_ANGLES = (ANGULAR, ANGULAR_3_POINT)
UNIT_NAMES = {"in": "inches", "mm": "millimetres"}
_FILE_UNITS = {1: "in", 4: "mm"}  # $INSUNITS; 0 means not stated
_DEEPEST, _MOST_ENTITIES, _MOST_DIMENSIONS = 16, 500_000, 2000
_LONGEST_DIMENSION = 200  # characters
_SAME = 1e-6
_NOT_READ = {
    "ACAD_PROXY_ENTITY": "object(s) made by another program", "OLE2FRAME": "embedded object(s)",
    "OLEFRAME": "embedded object(s)", "IMAGE": "picture(s)", "PDFUNDERLAY": "PDF underlay(s)",
    "DWFUNDERLAY": "underlay(s)", "DGNUNDERLAY": "underlay(s)", "ARC_DIMENSION": "arc length dimension(s)",
    "LARGE_RADIAL_DIMENSION": "jogged radius dimension(s)", "TOLERANCE": "geometric tolerance frame(s)",
}
# text that states a dimension rather than, say, a drawing number or a scale
_CALLOUT = re.compile(r"Ø|±|\d\s*X\s*45|\+\s*[\d.]+\s*/?\s*-\s*[\d.]|(?<![A-Z0-9])S?R\s*(?:\.\d|\d+\.\d)"
                      r"|\b(?:STOCK|BAR|DIA|DIAMETER)\b|TOLERANCE|\.X{1,4}\b")

_N = r"(?:\d+\.\d*|\.\d+|\d+)"
_DEVIATION = (rf"(?:\s*±\s*(?P<both>{_N})\s*°?"
              rf"|\s*(?P<s1>[+\-])\s*(?P<d1>{_N})\s*°?\s*/?\s*(?P<s2>[+\-])\s*(?P<d2>{_N})\s*°?)?")
_VALUE = re.compile(rf"(?P<prefix>S?Ø|S?R)?\s*(?P<value>{_N})(?:\s*/\s*(?:S?Ø|S?R)?\s*(?P<other>{_N})|{_DEVIATION})")
_ANGLE = re.compile(rf"(?P<value>{_N})\s*°?(?:\s*(?P<minutes>\d+)\s*'(?:\s*(?P<seconds>{_N})\s*\")?)?{_DEVIATION}")
_CHAMFERS = tuple(re.compile(pattern) for pattern in (
    rf"(?P<size>{_N}){_DEVIATION}\s*X\s*(?P<angle>{_N})\s*°",
    rf"(?P<size>{_N}){_DEVIATION}\s*X\s*(?P<angle>45)",
    rf"(?P<angle>{_N})\s*°\s*X\s*(?P<size>{_N}){_DEVIATION}",
    rf"C\s*(?P<size>{_N}){_DEVIATION}"))


@dataclass
class Dimension:
    kind: str  # diameter | length | radius | angle | chamfer
    text: str  # as the drawing shows it
    nominal: float
    low: float | None = None  # the limits it states itself, if it states a tolerance
    high: float | None = None
    places: int = 0  # decimals it is written with: general tolerances go by them
    reference: bool = False  # in parentheses or marked REF: information, not a requirement
    basic: bool = False  # a theoretically exact dimension: no tolerance applies to it
    limits: bool = False  # written as two limits
    unit: str | None = None  # a unit written with the number
    angle: float | None = None  # of a chamfer, in degrees
    doubt: str = ""  # why a person must look at it; also listed in the drawing's problems


@dataclass
class DxfDrawing:
    name: str
    unit: str | None = None  # None when the file does not say, or says two things
    dimensions: list[Dimension] = field(default_factory=list)
    text: list[str] = field(default_factory=list)  # every visible line of text outside the dimensions
    callouts: list[str] = field(default_factory=list)  # the lines among them that state dimensions
    error: str = ""  # the file could not be read at all
    problems: list[str] = field(default_factory=list)  # unclear or not read: for a person
    notes: list[str] = field(default_factory=list)  # for information
    unread: list[str] = field(default_factory=list)  # what unread or doubtful dimensions and text show or measure

    def summary(self) -> str:
        if self.error:
            return f"{self.name}: not read: {self.error}"
        unit = UNIT_NAMES.get(self.unit, "units unclear")
        return f"{self.name}: {unit}, {len(self.dimensions)} dimension(s), {len(self.problems)} thing(s) to check"


def read_dxf(path: Path) -> DxfDrawing:
    """Never raises for a bad file: an unreadable drawing is reported in `error`."""
    name = Path(path).name
    try:
        return _read(tags.load(Path(path).read_bytes()), DxfDrawing(name))
    except tags.Unreadable as error:
        return DxfDrawing(name, error=str(error))
    except Exception as error:  # a file nobody foresaw must become a question, not stop the job
        return DxfDrawing(name, error=f"it could not be read ({type(error).__name__}: {error})")


def _read(dxf: tags.Dxf, drawing: DxfDrawing) -> DxfDrawing:
    found = _Found()
    unread: Counter = Counter()
    for record, paper in _everything(dxf, found):
        if record.type == "DIMENSION":
            found.dimensions += 1
            if found.dimensions > _MOST_DIMENSIONS:
                raise tags.Unreadable(f"it has more than {_MOST_DIMENSIONS} dimensions")
            _dimension(dxf, record, paper, drawing, found)
        elif record.type in _NOT_READ:
            unread[_NOT_READ[record.type]] += 1
        elif record.type in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF", "MULTILEADER"):
            drawing.text += _lines(record)

    drawing.callouts = [line for line in drawing.text if not found.dimensions or _CALLOUT.search(line.upper())]
    drawing.problems += sorted(found.problems)
    drawing.problems += [f"it contains {count} {what}, which SwissNC does not read" for what, count in unread.items()]
    garbled = [line for line in drawing.text if UNKNOWN in line]
    if garbled:
        drawing.problems.append(f"{len(garbled)} line(s) of text have symbols that cannot be read, first: {garbled[0]!r}")
        drawing.unread += garbled
    if found.computed:
        drawing.problems.append(f"{len(found.computed)} dimension(s) have no drawn text, so their values were worked "
                                f"out from the geometry: {', '.join(found.computed[:6])}")
    if found.hidden:
        drawing.notes.append(f"{found.hidden} dimension(s) on layers that are off, frozen or not printed, or "
                             "marked invisible, were not read")
    if not found.dimensions:
        if any(any(c.isdigit() for c in line) for line in drawing.text):
            drawing.notes.append("it has no dimension objects: numbers were taken from its text only")
        else:
            drawing.problems.append("no dimensions and no numbers in text were found (drawn as plain lines?)")
    _units(dxf, drawing, found)
    return drawing


# --------------------------------------------------------------------------- what is visible
@dataclass
class _Found:
    """What the walk over the file notices on the way."""
    dimensions: int = 0
    hidden: int = 0
    visited: int = 0
    problems: set = field(default_factory=set)
    computed: list = field(default_factory=list)
    written_units: dict = field(default_factory=dict)  # unit -> where it is written
    converted_units: set = field(default_factory=set)  # units a dimension style converts the geometry into
    unconverted: bool = False  # some dimension shows the geometry's own unit


def _layer_of(record: tags.Record, inherited: str | None) -> str:
    name = (record.text(8, "0") or "0").upper()
    return inherited if name == "0" and inherited else name  # layer 0 in a block takes the insert's layer


def _visible(dxf: tags.Dxf, record: tags.Record, inherited: str | None) -> bool:
    layer = dxf.layers.get(_layer_of(record, inherited), tags.Layer())
    return record.integer(60) != 1 and not (layer.off or layer.frozen or not layer.plotted)


def _everything(dxf: tags.Dxf, found: _Found):
    """(entity, in paper space) for all that shows in model space and on the layouts."""
    for record, top in _walk(dxf, dxf.entities, found):
        yield record, top.integer(67) == 1
    for name, block in dxf.blocks.items():
        if re.fullmatch(r"\*PAPER_SPACE\d*", name):  # layouts other than the one that was open
            for record, _ in _walk(dxf, block.entities, found, seen=(name,)):
                yield record, True


def _walk(dxf, entities, found: _Found, layer: str | None = None, seen: tuple = (), top=None):
    """(visible entity, the entity of the outer level it came through), looking inside inserted blocks."""
    rest = iter(entities)  # an insert's attributes follow it
    for record in rest:
        found.visited += 1
        if found.visited > _MOST_ENTITIES:
            raise tags.Unreadable("it has too many entities, or blocks that repeat each other without end")
        outer = top or record
        if record.type == "INSERT":
            attributes = []
            if record.integer(66) == 1:
                for follower in rest:
                    if follower.type == "SEQEND":
                        break
                    if follower.type != "ATTRIB":  # going on would swallow entities that are not attributes
                        raise tags.Unreadable("the attributes of an inserted block are not closed as they should be")
                    attributes.append(follower)
            own = _layer_of(record, layer)
            if record.integer(60) == 1 or dxf.layers.get(own, tags.Layer()).frozen:
                continue  # nothing of a frozen or invisible insert shows
            for attribute in attributes:
                if not attribute.integer(70) & 1 and _visible(dxf, attribute, own):
                    yield attribute, outer
            yield from _block(dxf, record.text(2), found, own, seen, outer)
        elif record.type == "ACAD_TABLE":
            if _visible(dxf, record, layer):
                yield from _block(dxf, record.text(2), found, _layer_of(record, layer), seen, outer)
        elif not _visible(dxf, record, layer):
            found.hidden += record.type == "DIMENSION"
        elif record.type == "ATTDEF":  # only a constant one shows, and only where its block is inserted
            if seen and record.integer(70) & 3 == 2:
                yield record, outer
        elif record.type != "ATTRIB" or not record.integer(70) & 1:  # 1: an invisible attribute
            yield record, outer


def _block(dxf, name: str, found: _Found, layer: str, seen: tuple, top):
    key = name.upper()
    block = dxf.blocks.get(key)
    if block is None:
        found.problems.add(f"a block named {name!r} is used but is not in the file")
    elif block.external:
        found.problems.add(f"the block {name!r} is a reference to another file, whose contents are not here")
    elif key in seen or len(seen) >= _DEEPEST:
        found.problems.add(f"the block {name!r} contains itself or is nested too deeply")
    else:
        yield from _walk(dxf, block.entities, found, layer, seen + (key,), top)


def _lines(record: tags.Record) -> list[str]:
    """The lines of text an entity shows."""
    if record.type == "MULTILEADER":
        shown = [plain(value, mtext=True) for value in record.every(304) if not value.startswith("LEADER_LINE")]
    elif record.type == "MTEXT":
        shown = [plain("".join(record.every(3)) + record.text(1), mtext=True)]
    else:
        shown = [plain(record.text(1))]
        if record.type in ("ATTRIB", "ATTDEF") and shown[0].strip():
            shown = [f"{record.text(2).strip()}: {shown[0]}"]  # the tag says what a title block field is
    return [line.strip() for text in shown for line in text.split("\n") if line.strip()]


# --------------------------------------------------------------------------- one dimension
class _Settings:
    """A dimension's settings: its style with its own overrides on top."""

    def __init__(self, dxf: tags.Dxf, record: tags.Record):
        self.values = dict(dxf.styles.get((record.text(3) or "STANDARD").upper(), {}))
        data = record.application_data("ACAD")
        # 1000 DSTYLE, 1002 {, then pairs of (1070 variable, value) up to 1002 }
        start = next((i for i, (code, value) in enumerate(data) if code == 1000 and value.strip() == "DSTYLE"), None)
        if start is not None:
            pairs = data[start + 2:]
            for (code, variable), (_, value) in zip(pairs[::2], pairs[1::2]):
                if code != 1070:
                    break
                self.values[int(variable)] = value

    def number(self, code: int, default: float = 0.0) -> float:
        return tags.as_number(self.values[code], f"dimension setting {code}") if code in self.values else default

    def text(self, code: int) -> str:
        return self.values.get(code, "")


def _dimension(dxf, record: tags.Record, paper: bool, drawing: DxfDrawing, found: _Found) -> None:
    kind = record.integer(70) & 7
    typed_raw = record.text(1)
    if kind > ORDINATE:
        drawing.problems.append(f"a dimension of unknown type {kind} was not read")
        drawing.unread.append(typed_raw)
        return
    if typed_raw and not typed_raw.strip():
        drawing.notes.append("a dimension whose text is switched off was not read")
        return
    settings = _Settings(dxf, record)
    angle = kind in _ANGLES
    factor = settings.number(144, 1.0) or 1.0  # what the measured length is multiplied by before it is shown
    if factor < 0:  # a negative factor applies on layouts only
        factor = -factor if paper else 1.0
    if angle:
        factor = 1.0
    comma = settings.number(278, 46) == 44
    measured = _measure(record, kind)
    typed = " ".join(plain(typed_raw, mtext=True).split())
    pieces = _drawn_text(dxf, record)
    sizes = [] if measured is None else [f"{measured * factor:.6f}"]
    if len(pieces) > 1:
        drawing.problems.append("a dimension is drawn in several pieces and was not read: "
                                + " | ".join(pieces))
        drawing.unread += pieces + sizes
        return
    computed = not pieces and (not typed or "<>" in typed)
    shown = pieces[0] if pieces else typed
    if computed:
        shown = None if measured is None else _composed(settings, kind, measured * factor, typed)
    if not shown:
        drawing.problems.append("a dimension has no text, and none can be worked out from it: not read")
        drawing.unread += sizes
        return
    dimension = read_text(shown, kind, comma)
    if isinstance(dimension, str):
        drawing.problems.append(f"the dimension {shown[:_LONGEST_DIMENSION]!r} was not read: {dimension}")
        drawing.unread += [shown] + sizes
        return

    doubts = []
    geometry = None if measured is None else measured * factor
    rounding = 0.0 if angle else settings.number(45)
    if geometry is None:
        doubts.append("cannot be checked against the geometry")
    else:
        decimals = dimension.places
        # the text can look coarser than the style's precision: typed instead of measured (".2" must not hide
        # a .24), or with trailing zeros left off ("1.5" for 1.5000)
        typed_over = typed and "<>" not in typed
        shortened = 271 in settings.values and int(settings.number(78)) & 8
        if not angle and (typed_over or shortened):
            decimals = max(decimals, int(settings.number(271, 4)))
        slack = 0.5 * 10 ** -decimals + rounding / 2 + _SAME
        if dimension.limits:
            agrees = dimension.low - slack <= geometry <= dimension.high + slack
            if agrees and dimension.kind == "length":  # positions add up with the nominal the part was drawn at
                dimension.nominal = min(dimension.high, max(dimension.low, round(geometry, dimension.places)))
        else:
            agrees = abs(dimension.nominal - geometry) <= slack
        if dimension.kind == "chamfer" and not agrees:  # measured along the chamfered face instead
            agrees = abs(dimension.nominal * math.sqrt(2) - geometry) <= slack * math.sqrt(2)
        if not agrees:
            doubts.append(f"does not match its geometry, which measures {geometry:.6g}")
    stored = record.number(42)  # the measurement the CAD program saved, if any
    if stored is not None and kind == ORDINATE:
        stored = abs(stored)
    if stored is not None and stored > 0 and measured is not None:
        expected = (math.radians(measured), measured) if angle else (measured, measured * factor)
        if not any(abs(stored - value) <= max(5e-4, 1e-4 * value) for value in expected):
            doubts.append("has a saved measurement that disagrees with its geometry")
    if pieces and typed and not _drawn_as_typed(typed, dimension, kind, comma):
        doubts.append(f"is typed as {typed!r} but drawn differently")
    plus, minus = settings.number(47), settings.number(48)
    if pieces and (settings.number(71) or settings.number(72)) and (plus or minus):
        places = int(settings.number(272, settings.number(271, 4)))
        slack = 0.5 * 10 ** -places + _SAME
        base = geometry if settings.number(72) and geometry is not None else dimension.nominal
        if settings.number(72):
            slack += 0.5 * 10 ** -dimension.places
        if dimension.low is None or abs(dimension.high - (base + plus)) > slack \
                or abs(dimension.low - (base - minus)) > slack:
            doubts.append(f"has a tolerance setting of +{plus:g}/-{minus:g} that its text does not show")
    if settings.number(147) < 0:  # a negative text gap draws the box of a basic dimension
        dimension.basic = True
    if computed:
        found.computed.append(shown)
    if doubts:
        dimension.doubt = "; ".join(doubts)
        drawing.problems.append(f"the dimension {shown!r} {dimension.doubt}")
        drawing.unread += sizes  # what it measures is in doubt too, not only what it says
    if computed:
        dimension.doubt = dimension.doubt or "has no drawn text"
    drawing.dimensions.append(dimension)

    if not angle:
        if abs(factor / 25.4 - 1) < 1e-3:
            found.converted_units.add("mm")
        elif abs(factor * 25.4 - 1) < 1e-3:
            found.converted_units.add("in")
        else:  # any other factor is the scale of a view: the unit stays the geometry's
            found.unconverted = True
        suffix = plain(settings.text(3), mtext=True).upper()
        written = dimension.unit or ("in" if '"' in suffix else "mm" if re.search(r"\bMM\b", suffix) else None)
        if written:
            found.written_units.setdefault(written, "a unit written with a dimension")


def _same(a: float | None, b: float | None) -> bool:
    return a is not None and b is not None and abs(a - b) <= _SAME


def _drawn_text(dxf: tags.Dxf, record: tags.Record) -> list[str]:
    """The text drawn for a dimension: the text entities in its own block of lines, arrows and text."""
    block = dxf.blocks.get(record.text(2).upper()) if record.text(2) else None
    pieces = []
    for entity in block.entities if block else []:
        follows = (entity.text(8, "0") or "0") == "0"  # layer 0 follows the dimension, which shows
        if entity.type in ("TEXT", "MTEXT") and entity.integer(60) != 1 and (follows or _visible(dxf, entity, None)):
            pieces.append(" ".join(_lines(entity)))
    return [piece for piece in pieces if piece]


def _drawn_as_typed(typed: str, drawn: Dimension, kind: int, comma: bool) -> bool:
    """Whether the drawn text still shows what was typed for the dimension."""
    if "<>" in typed:  # typed around the measurement: every typed number and Ø must be in the drawn text
        around = typed.replace("<>", " ")
        numbers = lambda text: [float(n.replace(",", ".")) for n in re.findall(r"\d*[.,]?\d+", text)]
        missing = [n for n in numbers(around) if not any(_same(n, m) for m in numbers(drawn.text))]
        return not missing and ("Ø" not in around or "Ø" in same_signs(drawn.text))
    meant = read_text(typed, kind, comma)
    return (not isinstance(meant, str) and meant.kind == drawn.kind and _same(meant.nominal, drawn.nominal)
            and (meant.low is None or (_same(meant.low, drawn.low) and _same(meant.high, drawn.high))))


def _measure(record: tags.Record, kind: int) -> float | None:
    """What the dimension measures on the geometry, in drawing units or degrees; None if it cannot be told."""
    needed = {LINEAR: (13, 14), ALIGNED: (13, 14), ANGULAR: (10, 13, 14, 15, 16), DIAMETRIC: (10, 15),
              RADIAL: (10, 15), ANGULAR_3_POINT: (10, 13, 14, 15), ORDINATE: (10, 13)}[kind]
    points = {code: record.point(code) for code in needed}
    if any(point is None for point in points.values()):
        return None
    mirrored = record.number(230, 1.0) < 0  # drawn from behind: some points and angles are then flipped
    if kind == ALIGNED:
        return math.dist(points[13], points[14])
    if kind in (DIAMETRIC, RADIAL):
        return math.dist(points[10], points[15])
    if kind == ORDINATE:
        axis = 0 if record.integer(70) & 64 else 1
        return None if record.number(51, 0.0) else abs(points[13][axis] - points[10][axis])
    if mirrored:
        return None
    if kind == LINEAR:
        turn = math.radians(record.number(50, 0.0))
        return abs((points[14][0] - points[13][0]) * math.cos(turn)
                   + (points[14][1] - points[13][1]) * math.sin(turn))
    if kind == ANGULAR_3_POINT:
        direction = lambda p: math.degrees(math.atan2(p[1] - points[15][1], p[0] - points[15][0]))
        sweep = (direction(points[14]) - direction(points[13])) % 360
        return sweep if (direction(points[10]) - direction(points[13])) % 360 <= sweep else 360 - sweep
    return _between_lines(points[13], points[14], points[15], points[10], points[16])


def _between_lines(a, b, c, d, arc) -> float | None:
    """The angle between lines a-b and c-d in the sector that holds the point of the dimension's arc."""
    first, second = (b[0] - a[0], b[1] - a[1]), (d[0] - c[0], d[1] - c[1])
    cross = lambda u, v: u[0] * v[1] - u[1] * v[0]
    area = cross(first, second)
    if abs(area) < 1e-12:
        return None
    along = cross((c[0] - a[0], c[1] - a[1]), second) / area
    toward = (arc[0] - a[0] - along * first[0], arc[1] - a[1] - along * first[1])
    s, t = cross(toward, second) / area, cross(first, toward) / area
    if abs(s) < 1e-12 or abs(t) < 1e-12:
        return None
    cosine = (first[0] * second[0] + first[1] * second[1]) / (math.hypot(*first) * math.hypot(*second))
    cosine *= math.copysign(1, s) * math.copysign(1, t)
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def _composed(settings: _Settings, kind: int, value: float, typed: str) -> str | None:
    """The text a CAD program would draw from the settings, for a dimension saved without its drawing."""
    angle = kind in _ANGLES
    rounding = 0.0 if angle else settings.number(45)
    if rounding:
        value = round(value / rounding) * rounding
    if angle and settings.number(275):
        return None  # degrees-minutes, grads or radians
    places = max(0, int(settings.number(179) if angle else settings.number(271, 4)))
    zeros = int(settings.number(78))

    def written(number: float, decimals: int) -> str:
        text = f"{number:.{decimals}f}"
        if zeros & 8 and "." in text:
            text = text.rstrip("0").rstrip(".")
        return text[1:] if zeros & 4 and text.startswith("0.") else text

    prefix, suffix = "", ""
    if not angle:
        before, marked, after = plain(settings.text(3), mtext=True).partition("<>")
        prefix, suffix = (before, after) if marked else ("", before)
        prefix = prefix or {DIAMETRIC: "Ø", RADIAL: "R"}.get(kind, "")
    text = f"{prefix}{written(value, places)}{'°' if angle else suffix}"
    plus, minus = settings.number(47), settings.number(48)
    tolerance_places = int(settings.number(272, places))
    if settings.number(72) and (plus or minus):
        text = f"{prefix}{written(value + plus, places)} / {written(value - minus, places)}{suffix}"
    elif settings.number(71) and (plus or minus):
        text += (f" ±{plus:.{tolerance_places}f}" if abs(plus - minus) < 1e-12
                 else f" {plus:+.{tolerance_places}f}/{-minus:+.{tolerance_places}f}")
    if settings.number(278, 46) == 44:
        text = text.replace(".", ",")
    return typed.replace("<>", text) if typed else text


def read_text(shown: str, kind: int, comma: bool = False) -> Dimension | str:
    """The value a dimension's text states, or the reason it cannot be told."""
    if len(shown) > _LONGEST_DIMENSION:
        return "it is too long to be a dimension"
    if UNKNOWN in shown:
        return "it has a symbol that cannot be read"
    text = " ".join(same_signs(shown).split())
    if comma:
        text = re.sub(r"(?<!\.),(?=\d)", ".", text)
    elif re.search(r"\d,\d", text):
        return "it has a comma inside a number"
    text = re.sub(r"(?<![A-Z])DIA(?:METER)?(?![A-Z])\.?", "Ø", text.upper()).strip()

    def take(pattern: str):
        """Remove every match and return the first."""
        nonlocal text
        first = re.search(pattern, text)
        if first:
            text = " ".join(re.sub(pattern, " ", text).split())
        return first

    second_unit = take(r"\[([^\[\]]*)\]")
    unit = "in" if "°" not in text and take(r'(?<=[\d.])\s*(?:"|(?:IN|INCH|INCHES)\b\.?)') else None
    if take(r"(?<=[\d.])\s*MM\b"):
        unit = "mm"
    if kind == ORDINATE:  # the sign only says which side of the datum; the number is the distance from it
        take(r"\A-\s*(?=[\d.])")
    reference = bool(take(r"\bREF(?:ERENCE)?\b\.?"))
    basic = bool(take(r"\b(?:BASIC|BSC)\b\.?"))
    if re.search(r"\b(?:MAX|MIN)(?:IMUM)?\b", text):
        return "it is a one-sided limit (MAX or MIN)"
    take(r"\(\s*\d+\s*(?:X|PLCS?\.?|PLACES)\s*\)|\b\d+\s*(?:PLCS?\b\.?|PLACES\b)|\bTYP\b\.?|\bTHRU(?:\s+ALL\b)?")
    if text.endswith("Ø") and text.count("Ø") == 1:  # ".250 DIA" is the same as "Ø.250"
        text = "Ø" + text[:-1].strip()

    def chamfer_in(candidate: str):
        if kind in (LINEAR, ALIGNED):
            return next((m for m in (p.fullmatch(candidate) for p in _CHAMFERS) if m), None)
        return None

    chamfer = chamfer_in(text)
    if not chamfer:  # "2X" in front is a count, unless it is the size of a chamfer
        text = re.sub(r"^\d+\s*X(?=\s*[ØR(]|\s+[\d.])", "", text).strip()
        chamfer = chamfer_in(text)
    bracketed = re.fullmatch(r"(S?Ø|S?R)?\s*\((.*)\)", text)
    if bracketed:
        reference, text = True, (bracketed[1] or "") + bracketed[2].strip()

    if chamfer:
        size = chamfer["size"]
        result = Dimension("chamfer", shown, float(size), places=_places(size),
                           angle=float(chamfer.groupdict().get("angle") or 45))
        _tolerance(result, chamfer)
    elif kind in _ANGLES:
        match = _ANGLE.fullmatch(text)
        if not match:
            return "it is not an angle in a form that is understood"
        value = float(match["value"]) + float(match["minutes"] or 0) / 60 + float(match["seconds"] or 0) / 3600
        places = 4 if match["minutes"] else _places(match["value"])
        result = Dimension("angle", shown, value, places=places)
        _tolerance(result, match)
    elif "°" in text:
        return "it is an angle on a dimension that measures a length"
    else:
        match = _VALUE.fullmatch(text)
        if not match:
            return "it is not a number in a form that is understood"
        prefix = match["prefix"] or ""
        what = ("diameter" if "Ø" in prefix else "radius" if prefix
                else {DIAMETRIC: "diameter", RADIAL: "radius"}.get(kind, "length"))
        if (kind, what) in ((DIAMETRIC, "radius"), (RADIAL, "diameter")):
            return f"it reads as a {what} on a dimension that measures something else"
        value, other = match["value"], match["other"]
        result = Dimension(what, shown, float(value), places=_places(value))
        if other:
            if "." not in value or "." not in other:
                return "it reads as a fraction, not as two limits"
            low, high = sorted((float(value), float(other)))
            result.nominal, result.low, result.high = round((low + high) / 2, 8), low, high
            result.places, result.limits = max(_places(value), _places(other)), True
        else:
            _tolerance(result, match)
    if second_unit:
        unit_of_two = _second_unit(result, second_unit[1])
        if not unit_of_two:
            return "its two units disagree or cannot be read"
        unit = unit_of_two
    result.reference, result.basic, result.unit = reference, basic, unit
    return result


def _places(number: str) -> int:
    return len(number.split(".")[1]) if "." in number else 0


def _tolerance(result: Dimension, match: re.Match) -> None:
    groups = match.groupdict()
    if groups.get("both"):
        spread = float(groups["both"])
        result.low, result.high = result.nominal - spread, result.nominal + spread
    elif groups.get("d1"):
        offsets = [float(groups["s1"] + groups["d1"]), float(groups["s2"] + groups["d2"])]
        result.low, result.high = result.nominal + min(offsets), result.nominal + max(offsets)


def _second_unit(result: Dimension, written: str) -> str | None:
    """The unit of the first number, if the bracketed one is the same size in the other unit."""
    number = re.search(_N, written.replace(",", "."))
    if not number:
        return None
    other, rough = float(number[0]), 0.5 * 10 ** -_places(number[0])
    values = [v for v in (result.nominal, result.low, result.high) if v is not None]
    for unit, factor in (("in", 25.4), ("mm", 1 / 25.4)):
        if any(abs(value * factor - other) <= rough + 0.5 * 10 ** -result.places * factor + _SAME
               for value in values):
            return unit
    return None


# --------------------------------------------------------------------------- units
def _units(dxf: tags.Dxf, drawing: DxfDrawing, found: _Found) -> None:
    """The unit the dimensions are shown in, if everything that says something about it agrees."""
    code = int(tags.as_number((dxf.header.get("$INSUNITS") or ["0"])[0], "$INSUNITS"))
    in_file = _FILE_UNITS.get(code)
    words = "\n".join(drawing.text).upper()
    claims = dict(found.written_units)
    if re.search(r"\bINCH(?:ES)?\b|\bUNITS?\s*[:=]?\s*IN\b", words):
        claims.setdefault("in", "its text")
    if re.search(r"\b(?:MILLIMET(?:ER|RE)S?|METRIC)\b|\bDIMENSIONS?\b[^\n]{0,30}\bMM\b|\bUNITS?\s*[:=]?\s*MM\b", words):
        claims.setdefault("mm", "its text")
    for unit in found.converted_units:
        claims.setdefault(unit, "a dimension style that converts the geometry")
    if in_file and (found.unconverted or not found.converted_units):
        claims.setdefault(in_file, "the file's units setting")
    trouble = []
    if code not in (0, *_FILE_UNITS):
        trouble.append(f"the file's units setting is neither inches nor millimetres ($INSUNITS {code})")
    if in_file in found.converted_units:
        trouble.append(f"a dimension style converts to {UNIT_NAMES[in_file]} although the file is already in them")
    if len(claims) == 1 and not trouble:
        drawing.unit = next(iter(claims))
    elif not claims and not trouble:
        drawing.problems.append("it does not say whether it is in inches or millimetres")
    else:
        said = [f"{UNIT_NAMES[unit]} by {where}" for unit, where in sorted(claims.items())]
        drawing.problems.append("its units are unclear: " + "; ".join(said + trouble))
