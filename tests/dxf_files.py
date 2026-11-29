"""Writes small ASCII DXF drawings, laid out the way AutoCAD 2013 saves them, for tests.

A dimension carries its definition points, the measurement the CAD program saved, and its own block
holding what is drawn: lines, an arrow and the text. What the text says is given by the test.
"""
from __future__ import annotations

import math


class Dxf:
    def __init__(self, insunits: int | None = 1, version: str = "AC1027"):
        self.insunits, self.version = insunits, version
        self.layers = {"0": (0, 7, 1), "DIM": (0, 3, 1), "TEXT": (0, 7, 1), "Defpoints": (0, 7, 0)}  # flags, colour, plot
        self.styles: dict[str, dict[int, object]] = {"Standard": {}}
        self.blocks: dict[str, tuple[int, list]] = {}
        self.entities: list = []
        self._handle, self._dimensions = 0x100, 0

    def _next_handle(self) -> str:
        self._handle += 1
        return f"{self._handle:X}"

    def entity(self, kind: str, body: list, layer: str = "0", paper: bool = False, extended: list = ()) -> list:
        head = [(0, kind), (5, self._next_handle()), (100, "AcDbEntity")] + ([(67, 1)] if paper else [])
        return head + [(8, layer), *body, *extended]

    def line(self, a, b, layer="0"):
        self.entities.append(self.entity("LINE", [(100, "AcDbLine"), *_point(10, a), *_point(11, b)], layer))

    def text(self, value: str, at=(0, 0), layer="TEXT", paper=False):
        self.entities.append(self.entity("TEXT", [(100, "AcDbText"), *_point(10, at), (40, 0.1), (1, value)],
                                         layer, paper))

    def mtext(self, value: str, at=(0, 0), layer="TEXT", paper=False):
        self.entities.append(self._mtext(value, at, layer, paper))

    def _mtext(self, value, at, layer, paper=False):
        chunks = [(3, value[i:i + 250]) for i in range(0, max(len(value) - 250, 0), 250)]
        tail = value[250 * len(chunks):]
        return self.entity("MTEXT", [(100, "AcDbMText"), *_point(10, at), (40, 0.1), (71, 5), *chunks, (1, tail)],
                           layer, paper)

    def raw(self, kind: str, body: list = (), layer="0", paper=False):
        self.entities.append(self.entity(kind, list(body), layer, paper))

    def block(self, name: str, entities: list, flags: int = 0):
        self.blocks[name] = (flags, entities)

    def attdef(self, tag: str, default: str, flags: int = 0) -> list:
        return self.entity("ATTDEF", [(100, "AcDbText"), *_point(10, (0, 0)), (40, 0.1), (1, default),
                                      (100, "AcDbAttributeDefinition"), (3, tag), (2, tag), (70, flags)])

    def insert(self, name: str, attributes: dict | None = None, layer="0", paper=False, flags: int = 0):
        follow = bool(attributes)
        self.entities.append(self.entity("INSERT", [(100, "AcDbBlockReference")] + ([(66, 1)] if follow else [])
                                         + [(2, name), *_point(10, (0, 0))], layer, paper))
        for tag, value in (attributes or {}).items():
            self.entities.append(self.entity("ATTRIB", [(100, "AcDbText"), *_point(10, (0, 0)), (40, 0.1), (1, value),
                                                        (100, "AcDbAttribute"), (2, tag), (70, flags)], layer, paper))
        if follow:
            self.entities.append(self.entity("SEQEND", [], layer, paper))

    # ------------------------------------------------------------------ dimensions
    def dimension(self, kind: int, points: dict, drawn, measurement: float | None, typed: str = "",
                  style: str = "Standard", layer: str = "DIM", paper: bool = False, overrides: dict | None = None,
                  extra: list = (), into: list | None = None):
        """`drawn`: the text in the dimension's block, a list for several pieces, None for no block at all."""
        self._dimensions += 1
        name = f"*D{self._dimensions}"
        body = [(100, "AcDbDimension"), (280, 0)]
        if drawn is not None:
            pieces = drawn if isinstance(drawn, list) else [drawn]
            content = [self.entity("LINE", [(100, "AcDbLine"), *_point(10, (0, 0)), *_point(11, (1, 0))]),
                       self.entity("SOLID", [(100, "AcDbTrace"), *_point(10, (0, 0)), *_point(11, (0.1, 0.02))]),
                       *[self._mtext(piece, (0.5, 0.1 * i), "0") for i, piece in enumerate(pieces)],
                       self.entity("POINT", [(100, "AcDbPoint"), *_point(10, (0, 0))], "Defpoints")]
            self.block(name, content, flags=1)
            body.append((2, name))
        body += [*_point(10, points.get(10, (0, 0))), *_point(11, points.get(11, (0, 0))), (70, kind | 32), (71, 5)]
        if measurement is not None:
            body.append((42, measurement))
        if typed:
            body.append((1, typed))
        body.append((3, style))
        body.append((100, "AcDbAlignedDimension"))
        for code in (13, 14, 15, 16):
            if code in points:
                body += _point(code, points[code])
        body += list(extra)
        extended = []
        if overrides:
            extended = [(1001, "ACAD"), (1000, "DSTYLE"), (1002, "{")]
            for variable, value in overrides.items():
                code = 1000 if isinstance(value, str) else 1040 if isinstance(value, float) else 1070
                extended += [(1070, variable), (code, value)]
            extended.append((1002, "}"))
        tags = self.entity("DIMENSION", body, layer, paper, extended)
        tags[2:2] = [(102, "{ACAD_REACTORS"), (330, "1F"), (102, "}")]
        (self.entities if into is None else into).append(tags)

    def linear(self, a, b, drawn, rotation: float = 0.0, measurement="geometry", **options):
        turn = math.radians(rotation)
        value = abs((b[0] - a[0]) * math.cos(turn) + (b[1] - a[1]) * math.sin(turn))
        self.dimension(0, {10: (b[0], b[1] - 0.4), 11: ((a[0] + b[0]) / 2, a[1] - 0.4), 13: a, 14: b}, drawn,
                       value if measurement == "geometry" else measurement, extra=[(50, rotation)], **options)

    def aligned(self, a, b, drawn, **options):
        self.dimension(1, {10: b, 13: a, 14: b}, drawn, math.dist(a, b), **options)

    def diameter(self, centre, size, drawn, **options):
        x, y = centre
        self.dimension(3, {10: (x - size / 2, y), 15: (x + size / 2, y)}, drawn, size, **options)

    def radius(self, centre, size, drawn, **options):
        x, y = centre
        edge = (x + size * math.cos(0.7), y + size * math.sin(0.7))
        self.dimension(4, {10: centre, 15: edge}, drawn, size, **options)

    def angle(self, vertex, first, second, arc, drawn, degrees, **options):
        """Three-point angle; `degrees` is what the saved measurement says."""
        self.dimension(5, {10: arc, 13: first, 14: second, 15: vertex}, drawn, math.radians(degrees), **options)

    def angle_between_lines(self, first, second, arc, drawn, degrees, **options):
        self.dimension(2, {13: first[0], 14: first[1], 15: second[0], 10: second[1], 16: arc}, drawn,
                       math.radians(degrees), **options)

    def ordinate(self, datum, feature, drawn, along_x=True, **options):
        value = feature[0] - datum[0] if along_x else feature[1] - datum[1]
        self.dimension(6 | (64 if along_x else 0), {10: datum, 13: feature, 14: (feature[0], feature[1] - 0.3)},
                       drawn, value, **options)

    # ------------------------------------------------------------------ the file
    def render(self, ending: str = "\r\n") -> bytes:
        tags = [(0, "SECTION"), (2, "HEADER"), (9, "$ACADVER"), (1, self.version), (9, "$DWGCODEPAGE"),
                (3, "ANSI_1252")]
        if self.insunits is not None:
            tags += [(9, "$INSUNITS"), (70, self.insunits)]
        tags += [(9, "$MEASUREMENT"), (70, 0), (0, "ENDSEC")]
        tags += [(0, "SECTION"), (2, "TABLES"), (0, "TABLE"), (2, "LAYER"), (70, len(self.layers))]
        for name, (flags, colour, plot) in self.layers.items():
            tags += [(0, "LAYER"), (5, self._next_handle()), (100, "AcDbSymbolTableRecord"),
                     (100, "AcDbLayerTableRecord"), (2, name), (70, flags), (62, colour), (6, "Continuous"),
                     (290, plot)]
        tags += [(0, "ENDTAB"), (0, "TABLE"), (2, "DIMSTYLE"), (70, len(self.styles))]
        for name, values in self.styles.items():
            tags += [(0, "DIMSTYLE"), (105, self._next_handle()), (100, "AcDbSymbolTableRecord"),
                     (100, "AcDbDimStyleTableRecord"), (2, name), (70, 0), *values.items()]
        tags += [(0, "ENDTAB"), (0, "ENDSEC"), (0, "SECTION"), (2, "BLOCKS")]
        for name, (flags, content) in {"*Model_Space": (0, []), "*Paper_Space": (0, []), **self.blocks}.items():
            tags += [(0, "BLOCK"), (5, self._next_handle()), (100, "AcDbEntity"), (8, "0"), (100, "AcDbBlockBegin"),
                     (2, name), (70, flags), *_point(10, (0, 0)), (3, name), (1, "")]
            for entity in content:
                tags += entity
            tags += [(0, "ENDBLK"), (5, self._next_handle()), (100, "AcDbEntity"), (8, "0"), (100, "AcDbBlockEnd")]
        tags += [(0, "ENDSEC"), (0, "SECTION"), (2, "ENTITIES")]
        for entity in self.entities:
            tags += entity
        tags += [(0, "ENDSEC"), (0, "EOF")]
        return "".join(f"{code:>3}{ending}{value}{ending}" for code, value in tags).encode("utf-8")


def _point(code: int, point) -> list:
    return [(code, point[0]), (code + 10, point[1]), (code + 20, 0.0)]
