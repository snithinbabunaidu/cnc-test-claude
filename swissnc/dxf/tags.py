"""The structure of an ASCII DXF file: its header, layers, dimension styles, blocks and entities.

A DXF file is a long list of pairs, a group code on one line and its value on the next. Entities that
carry dimensions or text are kept whole; of everything else only the type and layer. Anything that
breaks the format raises Unreadable: a half-read drawing is worse than none.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

# entities whose contents are read; of the others only the type and where they are
_KEPT = frozenset({"DIMENSION", "TEXT", "MTEXT", "ATTRIB", "ATTDEF", "INSERT", "SEQEND", "MULTILEADER", "ACAD_TABLE"})
_PLACEMENT = (8, 60, 67)  # layer, invisible, paper space
_MOST_PAIRS = 5_000_000
_MULTIBYTE_PAGES = {"932": "cp932", "936": "gbk", "949": "cp949", "950": "cp950"}


class Unreadable(ValueError):
    """The file cannot be read as an ASCII DXF."""


class Record:
    """One entity or table entry. Its own pairs and its extended data are kept apart."""

    def __init__(self, kind: str, pairs: list[tuple[int, str]]):
        self.type = kind
        self.pairs: list[tuple[int, str]] = []
        self.extended: list[tuple[int, str]] = []
        group = False  # inside a {...} application group: only references to other objects
        for index, (code, value) in enumerate(pairs):
            if code >= 1000:
                self.extended = pairs[index:]
                break
            if code == 101:  # an embedded object repeats group codes with other meanings
                break
            if code == 102:
                group = value.startswith("{")
            elif not group:
                self.pairs.append((code, value))

    def every(self, code: int) -> list[str]:
        return [value for c, value in self.pairs if c == code]

    def text(self, code: int, default: str = "") -> str:
        return next((value for c, value in self.pairs if c == code), default)

    def number(self, code: int, default: float | None = None) -> float | None:
        value = next((value for c, value in self.pairs if c == code), None)
        return default if value is None else as_number(value, f"{self.type} group {code}")

    def integer(self, code: int, default: int = 0) -> int:
        return int(self.number(code, default))

    def point(self, code: int) -> tuple[float, float] | None:
        x = self.number(code)
        return None if x is None else (x, self.number(code + 10, 0.0))

    def application_data(self, name: str) -> list[tuple[int, str]]:
        found, wanted = [], False
        for code, value in self.extended:
            if code == 1001:
                wanted = value.strip().upper() == name
            elif wanted:
                found.append((code, value))
        return found


def as_number(value: str, where: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise Unreadable(f"{where} should be a number, not {value.strip()!r}") from None
    if not math.isfinite(number):
        raise Unreadable(f"{where} is not a finite number")
    return number


@dataclass(frozen=True)
class Layer:
    off: bool = False
    frozen: bool = False
    plotted: bool = True


@dataclass
class Block:
    name: str
    external: bool = False  # its contents live in another file
    entities: list[Record] = field(default_factory=list)


@dataclass
class Dxf:
    header: dict[str, list[str]] = field(default_factory=dict)
    layers: dict[str, Layer] = field(default_factory=dict)  # names in upper case, here and below
    styles: dict[str, dict[int, str]] = field(default_factory=dict)
    blocks: dict[str, Block] = field(default_factory=dict)
    entities: list[Record] = field(default_factory=list)


def load(data: bytes) -> Dxf:
    if data.startswith(b"AutoCAD Binary DXF"):
        raise Unreadable("it is a binary DXF: save it as an ASCII (text) DXF")
    if re.match(rb"AC10\d\d", data):
        raise Unreadable("it is a DWG file, not a DXF: export it as DXF")
    dxf, section, block = Dxf(), None, None
    sections = set()
    for kind, pairs in _records(_decode(data).split("\n")):
        if kind == "SECTION":
            section = next((value.strip() for code, value in pairs if code == 2), "")
            sections.add(section)
            if section == "HEADER":
                _header(dxf, pairs)
        elif kind == "ENDSEC":
            section = block = None
        elif section == "TABLES":
            _table_entry(dxf, kind, pairs)
        elif section == "BLOCKS":
            if kind == "BLOCK":
                record = Record(kind, pairs)
                block = Block(record.text(2), external=bool(record.integer(70) & 12))
                dxf.blocks[block.name.upper()] = block
            elif kind == "ENDBLK":
                block = None
            elif block is not None:
                block.entities.append(_entity(kind, pairs))
        elif section == "ENTITIES":
            dxf.entities.append(_entity(kind, pairs))
    if "ENTITIES" not in sections:
        raise Unreadable("it has no drawing section: it is not a complete DXF drawing")
    return dxf


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    head = data[:200_000]

    def variable(name: bytes) -> str:
        found = re.search(re.escape(name) + rb"[ \t\r]*\n[ \t]*\d+[ \t\r]*\n[ \t]*([^\r\n]*)", head)
        return found.group(1).decode("ascii", errors="ignore").strip() if found else ""

    version, page = variable(b"$ACADVER"), re.sub(r"\D", "", variable(b"$DWGCODEPAGE"))
    if version < "AC1021" and page:  # before AutoCAD 2007 text is in the system's code page
        try:
            return data.decode(_MULTIBYTE_PAGES.get(page, f"cp{page}"), errors="replace")
        except LookupError:
            pass
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        if version >= "AC1021":
            return data.decode("utf-8-sig", errors="replace")
        return data.decode("cp1252", errors="replace")


def _records(lines: list[str]):
    """(type, pairs) of every record up to the end mark."""
    kind, pairs = None, []
    for index in range(0, len(lines) - 1, 2):
        if index // 2 >= _MOST_PAIRS:
            raise Unreadable("it is too large to read")
        try:
            code = int(lines[index])
        except ValueError:
            raise Unreadable(f"line {index + 1} should be a DXF group code") from None
        value = lines[index + 1].rstrip("\r")
        if code == 999:  # comment
            continue
        if code == 0:
            if kind is not None:
                yield kind, pairs
            kind, pairs = value.strip(), []
            if kind == "EOF":
                return
        elif kind is None:
            raise Unreadable("it does not begin like a DXF file")
        else:
            pairs.append((code, value))
    raise Unreadable("it ends before its end mark: the file may be cut off")


def _header(dxf: Dxf, pairs: list) -> None:
    name = None
    for code, value in pairs:
        if code == 9:
            name = value.strip()
            dxf.header[name] = []
        elif name:
            dxf.header[name].append(value.strip())


def _table_entry(dxf: Dxf, kind: str, pairs: list) -> None:
    if kind == "LAYER":
        record = Record(kind, pairs)
        dxf.layers[record.text(2).upper()] = Layer(off=record.integer(62, 7) < 0,
                                                   frozen=bool(record.integer(70) & 1),
                                                   plotted=record.integer(290, 1) != 0)
    elif kind == "DIMSTYLE":
        record = Record(kind, pairs)
        dxf.styles[record.text(2).upper()] = dict(record.pairs)


def _entity(kind: str, pairs: list) -> Record:
    if kind not in _KEPT:
        pairs = [(code, value) for code, value in pairs if code in _PLACEMENT]
    return Record(kind, pairs)
