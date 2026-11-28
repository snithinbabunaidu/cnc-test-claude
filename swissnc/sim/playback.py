"""Display geometry from the exact verification run; no second interpretation."""
from shapely.geometry import box


def playback_data(sim, tools, target=None):
    bounds = sim.initial_stock.bounds
    zs = [p[0] for move in sim.moves for p in (move.start, move.end)]
    z0 = min(bounds[0], min(zs, default=bounds[0])) - .08
    z1 = min(bounds[2], max(zs, default=bounds[2]) + .25)
    clip = box(z0, 0, z1, max(bounds[3], 1) * 2)
    stocks, index = [], {}

    def stock_id(poly):
        key = poly.wkb
        if key not in index:
            # Display simplification only; all checks use the unsimplified polygon.
            clipped = poly.intersection(clip).simplify(.0005, preserve_topology=True)
            geoms = getattr(clipped, "geoms", [clipped])
            rings = []
            for g in geoms:
                if g.geom_type == "Polygon" and not g.is_empty:
                    rings.append([[round(z, 6), round(r, 6)] for z, r in g.exterior.coords])
            index[key] = len(stocks)
            stocks.append(rings)
        return index[key]

    initial = stock_id(sim.initial_stock)
    moves = []
    for move in sim.moves:
        m = move.motion
        moves.append({"block": m.label, "line": m.block.line_no, "code": m.block.text,
                      "kind": move.kind, "start": move.start, "end": move.end, "tool": m.tool,
                      "collision": move.collision, "collision_part": move.collision_part,
                      "contact": move.first_contact, "notes": move.notes,
                      "stock": stock_id(move.stock_after if move.stock_after is not None else sim.final_stock)})
    return {"scope": "3D revolution of the verified 2D HEAD1 turning cross-section. Tool thickness is illustrative. "
                     "Not a full-machine collision model; HEAD2, collets and guide-bushing bodies are not modeled.",
            "unit": "in", "display_tolerance": .0005, "bounds": [z0, z1, bounds[3]],
            "initial": initial, "stocks": stocks, "moves": moves, "target": target or [],
            "tools": {str(k): [{"name": p.name, "points": p.points, "cutting": p.cutting} for p in t.parts]
                      for k, t in tools.items()}}
