"""2D axisymmetric turning simulation.

The stock is a polygon in the (z, r) half-plane (r >= 0). Every tool is a set of
convex polygons expressed relative to the programmed point (the imaginary tool
nose). A move sweeps each convex polygon along the path; the swept region is the
convex hull of the polygon at the start and at the end (exact for convex shapes
and straight moves; arcs are chorded).

  * feed move : stock <- stock - swept(insert); the holder must not touch what is
                left, nor material it reaches before the insert cuts it (a holder
                that travels ahead of the insert)
  * rapid move: no polygon of the tool may touch stock

Everything is in programmed units (inches for this project). X inputs are
diameters and are halved here.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from shapely.geometry import LineString, MultiLineString, MultiPoint, MultiPolygon, Point, Polygon
from shapely.ops import unary_union

from ..nc.interpreter import Motion

_REACH = 100.0  # in; farther apart than any two points of one tool


# ----------------------------------------------------------------------------- tools
@dataclass
class ConvexPart:
    name: str
    points: list[tuple[float, float]]  # (dz, dr) relative to programmed point
    cutting: bool  # True for the insert, False for holder/body

    def polygon_at(self, z: float, r: float) -> Polygon:
        return Polygon([(z + dz, r + dr) for dz, dr in self.points])


@dataclass
class ToolEnvelope:
    name: str
    parts: list[ConvexPart]
    nose_radius: float = 0.0
    notes: list[str] = field(default_factory=list)

    @classmethod
    def od_turning(cls, nose_radius: float = 0.008, lead_angle_deg: float = 93.0,
                   included_angle_deg: float = 35.0, edge_length: float = 0.35,
                   holder: dict | None = None, name: str = "OD turning") -> "ToolEnvelope":
        """Right-hand OD turning tool cutting toward +Z, body on the -Z/+r side.

        The nose arc has its center at (-rn, +rn) so it is tangent to the lines
        dz=0 and dr=0 through the programmed point: this is the FANUC imaginary
        tool nose convention for a tool whose body lies at -Z / +X.
        """
        rn = nose_radius
        a1 = math.radians(lead_angle_deg)
        a2 = math.radians(lead_angle_deg + included_angle_deg)
        c = (-rn, rn)
        f1 = (c[0] + edge_length * math.cos(a1), c[1] + edge_length * math.sin(a1))
        f2 = (c[0] + edge_length * math.cos(a2), c[1] + edge_length * math.sin(a2))
        tri = Polygon([c, f1, f2])
        insert = tri.buffer(rn, quad_segs=12) if rn > 0 else tri
        # make the two tangent points exact so a cylinder/face lands on the programmed size
        hull = unary_union([insert, Point(-rn, 0.0), Point(0.0, rn)]).convex_hull
        pts = list(hull.exterior.coords)[:-1]
        parts = [ConvexPart("insert", pts, cutting=True)]
        if holder:
            # holder given as a box relative to the programmed point: dz_min, dz_max, dr_min, dr_max
            parts.append(ConvexPart("holder", [
                (holder["dz_min"], holder["dr_min"]), (holder["dz_max"], holder["dr_min"]),
                (holder["dz_max"], holder["dr_max"]), (holder["dz_min"], holder["dr_max"]),
            ], cutting=False))
        return cls(name=name, parts=parts, nose_radius=rn)

    @classmethod
    def point_tool(cls, name: str = "point") -> "ToolEnvelope":
        """Zero-size tool: useful for pure path checks."""
        e = 1e-6
        return cls(name=name, parts=[ConvexPart("tip", [(-e, -e), (e, -e), (e, e), (-e, e)], cutting=True)])


# ----------------------------------------------------------------------------- stock
@dataclass
class Stock:
    diameter: float
    z_front: float  # raw bar end (negative = protrudes in front of Z0)
    z_back: float  # how far the modeled bar extends toward the bushing/headstock
    polygon: Polygon = field(init=False)

    def __post_init__(self):
        r = self.diameter / 2.0
        self.polygon = Polygon([(self.z_front, 0.0), (self.z_back, 0.0), (self.z_back, r), (self.z_front, r)])

    @property
    def radius(self) -> float:
        return self.diameter / 2.0


# ----------------------------------------------------------------------------- results
@dataclass
class MoveResult:
    index: int
    motion: Motion
    kind: str
    start: tuple[float, float]  # (z, r)
    end: tuple[float, float]
    removed_area: float = 0.0
    collision: bool = False
    collision_part: str | None = None
    collision_area: float = 0.0
    collision_depth: float = 0.0  # max penetration (approx, inches)
    first_contact: tuple[float, float] | None = None  # (z, r) of programmed point at first contact
    notes: list[str] = field(default_factory=list)
    stock_after: Polygon | None = None
    cut: object = None  # (Multi)Polygon of material the cutting edge removed on this move


@dataclass
class SimResult:
    moves: list[MoveResult]
    final_stock: Polygon
    initial_stock: Polygon
    tolerance: float

    @property
    def collisions(self) -> list[MoveResult]:
        return [m for m in self.moves if m.collision]

    def radius_at(self, z: float, polygon: Polygon | None = None) -> float:
        """Outer radius of the (final) stock at z; 0 if no material."""
        poly = polygon or self.final_stock
        line = LineString([(z, -1.0), (z, 10.0)])
        inter = poly.intersection(line)
        if inter.is_empty:
            return 0.0
        return max(c[1] for g in getattr(inter, "geoms", [inter]) for c in g.coords)


# ----------------------------------------------------------------------------- helpers
def _sweep(part: ConvexPart, p0: tuple[float, float], p1: tuple[float, float]) -> Polygon:
    a = part.polygon_at(*p0)
    b = part.polygon_at(*p1)
    return unary_union([a, b]).convex_hull


def _sweep_shape(shape, p0: tuple[float, float], p1: tuple[float, float]):
    """_sweep for a shape that need not be convex or in one piece: all it covers going from p0 to p1."""
    pieces = []
    for g in getattr(shape, "geoms", [shape]):
        if g.geom_type != "Polygon" or g.is_empty:
            continue
        a = [(z + p0[0], r + p0[1]) for z, r in g.exterior.coords]
        b = [(z + p1[0], r + p1[1]) for z, r in g.exterior.coords]
        sides = [MultiPoint([a[k], a[k + 1], b[k + 1], b[k]]).convex_hull for k in range(len(a) - 1)]
        pieces += [Polygon(a), Polygon(b), *(s for s in sides if s.geom_type == "Polygon")]
    return unary_union(pieces) if pieces else Polygon()


def _ahead_sweep(part: ConvexPart, cutters: list[ConvexPart], p0: tuple[float, float], p1: tuple[float, float]):
    """All that is covered, going from p0 to p1, by the portion of `part` with no insert in front of it.

    A point of the tool that has an insert ahead of it along the move gets to bar material only after
    that insert has been there. The rest of the part gets there first: all of a holder that travels
    ahead of the insert, none of one that follows it. The part may overlap an insert."""
    dz, dr = p1[0] - p0[0], p1[1] - p0[1]
    length = math.hypot(dz, dr)
    if length < 1e-9:
        return Polygon()
    back = (-dz / length * _REACH, -dr / length * _REACH)
    ahead = part.polygon_at(0.0, 0.0)
    for cutter in cutters:  # take away everything that has this insert in front of it
        ahead = ahead.difference(_sweep(cutter, (0.0, 0.0), back))
    return _sweep_shape(ahead, p0, p1)


def _chord_arc(m: Motion, n: int = 24) -> list[tuple[float, float]]:
    """Discretize an arc motion into (z, r) points including both ends."""
    (x0, z0), (x1, z1) = m.start, m.end
    r0, r1 = x0 / 2.0, x1 / 2.0
    cx, cz = m.arc["center"][0] / 2.0, m.arc["center"][1]
    a0 = math.atan2(r0 - cx, z0 - cz)
    a1 = math.atan2(r1 - cx, z1 - cz)
    cw = m.arc["cw"]
    d = a1 - a0
    # choose sweep direction: cw in the (z, r) plane means decreasing angle
    if cw and d > 0:
        d -= 2 * math.pi
    if (not cw) and d < 0:
        d += 2 * math.pi
    rad = m.arc["radius"]
    pts = []
    for k in range(n + 1):
        a = a0 + d * k / n
        pts.append((cz + rad * math.cos(a), cx + rad * math.sin(a)))
    pts[0] = (z0, r0)
    pts[-1] = (z1, r1)
    return pts


def _penetration_depth(inter, poly) -> float:
    """Approximate max penetration: largest distance from a point of the
    intersection to the boundary of the tool area (one polygon or several) it entered."""
    if inter.is_empty:
        return 0.0
    outline = poly.exterior if hasattr(poly, "exterior") else MultiLineString([g.exterior for g in poly.geoms])
    best = 0.0
    geoms = getattr(inter, "geoms", [inter])
    for g in geoms:
        if g.is_empty or not hasattr(g, "exterior"):
            continue
        # sample interior points on a grid of the bbox
        minz, minr, maxz, maxr = g.bounds
        n = 12
        for i in range(n + 1):
            for j in range(n + 1):
                p = Point(minz + (maxz - minz) * i / n, minr + (maxr - minr) * j / n)
                if g.contains(p):
                    best = max(best, outline.distance(p))
        best = max(best, g.representative_point().distance(outline))
    return best


# ----------------------------------------------------------------------------- simulator
class TurningSimulator:
    def __init__(self, stock: Stock, tools: dict[int, ToolEnvelope], default_tool: ToolEnvelope | None = None,
                 tolerance: float = 0.0002, keep_history: bool = False):
        self.stock = stock
        self.tools = tools
        self.default_tool = default_tool or ToolEnvelope.point_tool()
        self.tol = tolerance
        self.keep_history = keep_history

    def tool_for(self, m: Motion) -> ToolEnvelope:
        if m.tool is not None and m.tool in self.tools:
            return self.tools[m.tool]
        return self.default_tool

    def run(self, motions: list[Motion]) -> SimResult:
        stock = self.stock.polygon
        results: list[MoveResult] = []
        for idx, m in enumerate(motions):
            if not m.is_move() or m.start is None or m.end is None:
                continue
            tool = self.tool_for(m)
            if m.kind == "arc" and m.arc:
                pts = _chord_arc(m)
            else:
                pts = [(m.start[1], m.start[0] / 2.0), (m.end[1], m.end[0] / 2.0)]
            res = MoveResult(index=idx, motion=m, kind=m.kind, start=pts[0], end=pts[-1])
            if m.tool is not None and m.tool not in self.tools:
                res.notes.append(f"tool {m.tool} has no envelope in setup; point tool used")
            for seg in range(len(pts) - 1):
                p0, p1 = pts[seg], pts[seg + 1]
                # on a feed move the inserts cut; the other parts, and every part on a rapid, must miss the bar
                cutters = [] if m.kind == "rapid" else [part for part in tool.parts if part.cutting]
                uncut = stock  # the bar as this segment finds it
                for part in cutters:
                    swept = _sweep(part, p0, p1)
                    before = stock.area
                    removed = stock.intersection(swept)
                    if not removed.is_empty:
                        res.cut = removed if res.cut is None else res.cut.union(removed)
                    stock = stock.difference(swept)
                    if isinstance(stock, MultiPolygon):
                        # material no longer connected to the bar (a facing slug, a parted piece)
                        # falls away; keep the component that still reaches the modeled bar end
                        z_back = self.stock.z_back
                        keep = [g for g in stock.geoms if g.bounds[2] >= z_back - 1e-6]
                        dropped = [g for g in stock.geoms if g.bounds[2] < z_back - 1e-6]
                        if dropped:
                            res.notes.append(f"{len(dropped)} separated piece(s) removed from the model (slug/part-off)")
                        stock = unary_union(keep) if keep else Polygon()
                    res.removed_area += before - stock.area
                for part in tool.parts:
                    if m.kind == "rapid" or not part.cutting:
                        self._check_contact(res, part, cutters, p0, p1, uncut, stock)
            if m.kind == "feed" and res.removed_area <= 1e-10:
                res.notes.append("air cut (no material removed)")
            if m.kind in ("feed", "arc") and m.spindle == "stop":
                res.notes.append("feed move with spindle stopped")
            if self.keep_history:
                res.stock_after = stock
            results.append(res)
        return SimResult(moves=results, final_stock=stock, initial_stock=self.stock.polygon, tolerance=self.tol)

    def _check_contact(self, res: MoveResult, part: ConvexPart, cutters: list[ConvexPart],
                       p0: tuple[float, float], p1: tuple[float, float], before: Polygon, after: Polygon) -> None:
        """Record a collision if a part that must not cut meets the bar on this segment.

        `before` is the bar as the segment found it and `after` what the inserts leave of it. The part
        must miss what they leave, and also material they remove if it gets there before they do. A part
        that follows its own cut only ever meets the first."""
        swept = _sweep(part, p0, p1)
        remaining = self._contact(swept.intersection(after), swept)
        early = None
        gone = swept.intersection(before).difference(after) if cutters else Polygon()
        if gone.area > 1e-10:  # the part crosses material this segment removes: did it get there first?
            ahead = _ahead_sweep(part, cutters, p0, p1)
            early = self._contact(gone.intersection(ahead), ahead)
        hits = [hit for hit in (remaining, early) if hit]
        if not hits:
            return
        if not res.collision:
            if early:
                met = unary_union([material for material, _ in hits])
                res.first_contact = self._first_contact(part, p0, p1, met, swept=True)
            else:
                res.first_contact = self._first_contact(part, p0, p1, after)
        res.collision = True
        res.collision_part = part.name
        res.collision_area += sum(material.area for material, _ in hits)
        res.collision_depth = max(res.collision_depth, *(depth for _, depth in hits))

    def _contact(self, material, tool_area) -> tuple | None:
        """(material, depth) if a tool area is into this bar material deeper than the contact tolerance."""
        if material.is_empty or material.area <= 1e-10:
            return None
        depth = _penetration_depth(material, tool_area)
        return (material, depth) if depth > self.tol else None

    def _first_contact(self, part: ConvexPart, p0, p1, stock: Polygon, swept: bool = False) -> tuple[float, float]:
        """Bisection along the move for the first parameter where the part touches stock. With swept=True
        it tests all the part has covered up to that parameter, which also finds material that the part
        is clear of again by the end of the move."""
        lo, hi = 0.0, 1.0

        def point(t: float) -> tuple[float, float]:
            return (p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t)

        def touches(t: float) -> bool:
            poly = _sweep(part, p0, point(t)) if swept else part.polygon_at(*point(t))
            inter = poly.intersection(stock)
            return (not inter.is_empty) and _penetration_depth(inter, poly) > self.tol

        if touches(0.0):
            return p0
        for _ in range(24):
            mid = (lo + hi) / 2
            if touches(mid):
                hi = mid
            else:
                lo = mid
        return point(hi)


# ----------------------------------------------------------------------------- comparison
@dataclass
class ProfileDeviation:
    z: float
    r_target: float
    r_actual: float

    @property
    def dev(self) -> float:
        return self.r_actual - self.r_target  # + excess material, - gouge


def compare_profile(sim: SimResult, target: list[tuple[float, float]], step: float = 0.002,
                    z_range: tuple[float, float] | None = None) -> list[ProfileDeviation]:
    """Sample the final stock outer radius against a target (z, r) polyline."""
    zs = [p[0] for p in target]
    z0, z1 = (z_range or (min(zs), max(zs)))
    out = []
    n = max(1, int((z1 - z0) / step))
    for k in range(n + 1):
        z = z0 + (z1 - z0) * k / n
        rt = _interp_profile(target, z)
        if rt is None:
            continue
        out.append(ProfileDeviation(z=z, r_target=rt, r_actual=sim.radius_at(z)))
    return out


def _interp_profile(target: list[tuple[float, float]], z: float) -> float | None:
    best = None
    for k in range(len(target) - 1):
        (z0, r0), (z1, r1) = target[k], target[k + 1]
        lo, hi = min(z0, z1), max(z0, z1)
        if lo - 1e-9 <= z <= hi + 1e-9:
            if abs(z1 - z0) < 1e-12:
                v = max(r0, r1)
            else:
                v = r0 + (r1 - r0) * (z - z0) / (z1 - z0)
            best = v if best is None else max(best, v)
    return best
