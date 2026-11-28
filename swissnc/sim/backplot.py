"""SVG backplot: stock before/after, tool path (rapid vs feed), collision markers, target profile."""
from __future__ import annotations
from html import escape

from shapely.geometry import MultiPolygon, Polygon

from .turning2d import SimResult


def _poly_paths(poly) -> list[list[tuple[float, float]]]:
    geoms = poly.geoms if isinstance(poly, MultiPolygon) else [poly]
    out = []
    for g in geoms:
        if isinstance(g, Polygon) and not g.is_empty:
            out.append(list(g.exterior.coords))
    return out


def backplot_svg(sim: SimResult, target: list[tuple[float, float]] | None = None, width: int = 1100,
                 z_range: tuple[float, float] | None = None, title: str = "") -> str:
    minz, _, maxz, maxr = sim.initial_stock.bounds
    if z_range:
        minz, maxz = z_range
    else:
        # focus on the region actually visited by the tool, plus margin
        zs = [p for mv in sim.moves for p in (mv.start[0], mv.end[0])]
        if zs:
            minz = min(min(zs), minz) - 0.1
            maxz = min(max(zs) + 0.3, maxz)
    rs = [p for mv in sim.moves for p in (mv.start[1], mv.end[1])]
    maxr = max([maxr] + rs) + 0.05
    span_z = max(maxz - minz, 1e-6)
    scale = (width - 80) / span_z
    # mirror the profile to show a full-part silhouette (r and -r)
    height = int(2 * maxr * scale) + 80
    height = max(height, 260)
    # vertical exaggeration if the part is very long and thin
    vscale = scale
    if 2 * maxr * scale < 160:
        vscale = 160 / (2 * maxr)
        height = int(2 * maxr * vscale) + 80

    def X(z):
        return 40 + (z - minz) * scale

    def Y(r):
        return height / 2 - r * vscale

    def path(pts, close=False):
        d = " ".join(f"{'M' if i == 0 else 'L'}{X(z):.2f},{Y(r):.2f}" for i, (z, r) in enumerate(pts))
        return d + (" Z" if close else "")

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="100%" '
             f'style="background:#0f1115;font-family:ui-monospace,monospace;font-size:11px">']
    if title:
        parts.append(f'<text x="40" y="18" fill="#c8ccd4">{escape(title)}</text>')
    # initial stock outline (mirrored)
    for pts in _poly_paths(sim.initial_stock):
        parts.append(f'<path d="{path(pts, True)}" fill="none" stroke="#3a3f4b" stroke-dasharray="4 3"/>')
        parts.append(f'<path d="{path([(z, -r) for z, r in pts], True)}" fill="none" stroke="#3a3f4b" stroke-dasharray="4 3"/>')
    # final stock
    for pts in _poly_paths(sim.final_stock):
        parts.append(f'<path d="{path(pts, True)}" fill="#2b4c7e" fill-opacity="0.55" stroke="#7fb3ff" stroke-width="1"/>')
        parts.append(f'<path d="{path([(z, -r) for z, r in pts], True)}" fill="#2b4c7e" fill-opacity="0.55" stroke="#7fb3ff" stroke-width="1"/>')
    # target profile
    if target:
        parts.append(f'<path d="{path(target)}" fill="none" stroke="#ffd166" stroke-width="1.2" stroke-dasharray="6 3"/>')
        parts.append(f'<path d="{path([(z, -r) for z, r in target])}" fill="none" stroke="#ffd166" stroke-width="1.2" stroke-dasharray="6 3"/>')
    # centerline and Z0
    parts.append(f'<line x1="{X(minz):.1f}" y1="{Y(0):.1f}" x2="{X(maxz):.1f}" y2="{Y(0):.1f}" stroke="#555" stroke-dasharray="8 4"/>')
    if minz <= 0 <= maxz:
        parts.append(f'<line x1="{X(0):.1f}" y1="20" x2="{X(0):.1f}" y2="{height - 20}" stroke="#666"/>')
        parts.append(f'<text x="{X(0) + 3:.1f}" y="{height - 24}" fill="#999">Z0</text>')
    # tool path
    for mv in sim.moves:
        col = "#ff6b6b" if mv.kind == "rapid" else "#6ee7b7"
        dash = ' stroke-dasharray="3 3"' if mv.kind == "rapid" else ""
        parts.append(f'<line x1="{X(mv.start[0]):.2f}" y1="{Y(mv.start[1]):.2f}" x2="{X(mv.end[0]):.2f}" y2="{Y(mv.end[1]):.2f}" '
                     f'stroke="{col}" stroke-width="{1.0 if mv.kind == "rapid" else 1.4}"{dash} opacity="0.9">'
                     f'<title>{mv.motion.label} {mv.kind} {mv.motion.expanded_from or ""}</title></line>')
    for mv in sim.collisions:
        z, r = mv.first_contact or mv.start
        parts.append(f'<circle cx="{X(z):.2f}" cy="{Y(r):.2f}" r="6" fill="none" stroke="#ff3b3b" stroke-width="2">'
                     f'<title>COLLISION {mv.motion.label} depth {mv.collision_depth:.4f}</title></circle>')
        parts.append(f'<text x="{X(z) + 8:.1f}" y="{Y(r) - 8:.1f}" fill="#ff5c5c">{mv.motion.label}</text>')
    # scale bar and legend
    parts.append(f'<text x="40" y="{height - 8}" fill="#8a90a0">Z {minz:.2f} .. {maxz:.2f} in   |   '
                 f'<tspan fill="#6ee7b7">feed</tspan> <tspan fill="#ff6b6b">rapid</tspan> '
                 f'<tspan fill="#7fb3ff">final stock</tspan> <tspan fill="#ffd166">target</tspan> '
                 f'<tspan fill="#ff3b3b">collision</tspan></text>')
    parts.append("</svg>")
    return "\n".join(parts)
