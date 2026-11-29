"""The confirm screen on generated PDF drawings: how much a person checks, and how much is marked for them.

Values are matched to printed numbers by the same rule as the screen (frontend/confirm.js, marksFor).
"""
from __future__ import annotations

import statistics
from pathlib import Path

from ..checks.confirmation import dimensions
from ..drawing_pages import prepare
from .generate import make_pdf_case

_SAME = 1e-6


def _matches(numbers: list[dict], value: float, plus: float, minus: float) -> list[dict]:
    wanted = [v for v in (value, value + plus, value - minus) if abs(v) > _SAME]
    return [n for n in numbers if any(abs(n["value"] - v) <= _SAME for v in wanted)]


def _overlap(a, b) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def measure_screen(count: int, seed: int, workdir: Path) -> dict:
    path = Path(workdir) / "part.pdf"
    per_drawing, values, marked, printed, located = [], 0, 0, 0, 0
    for case in range(seed, seed + count):
        document, part, _ = make_pdf_case(case)
        path.write_bytes(document)
        numbers = prepare([path], Path(workdir) / "pages")[0]["numbers"]
        items = dimensions(part.to_manifest())
        per_drawing.append(len(items))
        values += len(items)
        marked += sum(bool(_matches(numbers, d.value, d.plus, d.minus)) for _, _, d in items)
        printed += len(part.dimensions)  # the generator knows where it wrote each one
        located += sum(any(_overlap(n["box"], d.box) for n in _matches(numbers, d.nominal, d.plus, d.minus))
                       for d in part.dimensions)
    return {"drawings": count, "first_seed": seed, "values": values, "marked": marked, "printed": printed,
            "located": located, "per_drawing": {"median": statistics.median(per_drawing),
                                                "least": min(per_drawing), "most": max(per_drawing)}}


def format_screen(report: dict) -> str:
    per = report["per_drawing"]
    return "\n".join([
        f"{report['drawings']} PDF drawings from seed {report['first_seed']}",
        f"values to check per drawing: median {per['median']:g} ({per['least']} to {per['most']})",
        f"values with a printed number to mark: {report['marked']} of {report['values']} "
        f"({100 * report['marked'] / report['values']:.1f}%); the others are not printed as they stand",
        f"printed dimensions marked where they were written: {report['located']} of {report['printed']}"])
