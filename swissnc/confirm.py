"""The confirm step: show a person every value next to the drawing, and record what they say."""
from __future__ import annotations

from datetime import datetime, timezone

from .checks.confirmation import FEATURE_DIMENSIONS, PERSON_SOURCES, dimensions, open_items
from .schemas import RequirementsManifest, Review, Source

_SAME = 1e-6
# which of a DXF's numbers can state which value; anything not named here is a position or a length
_DXF_KINDS = {"stock_diameter": ("stock", "diameter"), "diameter": ("diameter",), "diameter_end": ("diameter",),
              "radius": ("radius",), "angle_deg": ("angle",)}


def as_machine_read(manifest: RequirementsManifest) -> RequirementsManifest:
    """A copy in which nothing counts as a person's. For model output, whatever it claims about itself."""
    result = manifest.model_copy(deep=True)
    for _, _, dim in dimensions(result):
        if dim.source in PERSON_SOURCES:
            dim.source = Source.drawing
    result.review = None
    return result


def confirm_request(manifest: RequirementsManifest, pages: list[dict], warnings: list[str],
                    dxf: list[dict] | None = None) -> dict:
    """What the confirm screen shows: every value and whether it is open, and the drawing pages with the
    place of each printed number, so the screen can mark where a value (also a corrected one) is written.
    `dxf` lists what DXF drawings state ({kind, values, text}); each value gets the entries of its kind."""
    open_values, others = open_items(manifest)
    open_keys = {key for key, _, _ in open_values}
    items = []
    for key, label, dim in dimensions(manifest):
        parts = key.split(".")
        feature = manifest.features[int(parts[1])] if parts[0] == "features" else None
        items.append({
            "key": key, "label": label, "feature": feature.id if feature else None,
            "kind": feature.kind.value if feature else None,
            "description": feature.description if feature else "",
            "name": parts[-1].replace("_", " "), "value": dim.value, "plus": dim.plus, "minus": dim.minus,
            "unit": dim.unit, "source": dim.source.value, "confidence": dim.confidence, "note": dim.note,
            "open": key in open_keys})
        if dxf is not None:
            kinds = _DXF_KINDS.get(parts[-1], ("length",))
            items[-1]["dxf"] = [{"text": d["text"], "values": d["values"]} for d in dxf if d["kind"] in kinds]
    listed = {item["key"].rsplit(".", 1)[0] for item in items}
    return {
        "unit": manifest.unit,
        "pages": pages,
        "items": items,
        # features without a value to confirm are still part of what must be complete
        "features": [{"id": f.id, "kind": f.kind.value, "description": f.description,
                      "datum_only": f"features.{index}" not in listed
                      and any(getattr(f, name) is not None for name in FEATURE_DIMENSIONS)}
                     for index, f in enumerate(manifest.features)],
        "material": {"material": manifest.material, "condition": manifest.material_condition,
                     "open": "material" in others},
        "complete_open": "complete" in others,
        "warnings": warnings,
    }


def apply_review(manifest: RequirementsManifest, response: dict, drawing_hashes: list[str],
                 now: datetime | None = None) -> tuple[RequirementsManifest, dict]:
    """The requirements after a person's answers, and the record of those answers.

    `response`: reviewer, values {key: {value, plus, minus}} for each value the person confirmed (as
    shown, or corrected), material and material_condition (if corrected), material_confirmed, complete.
    Raises ValueError for an answer that cannot be applied.
    """
    reviewer = str(response.get("reviewer") or "").strip()
    answers = response.get("values") or {}
    confirmed_anything = bool(answers or response.get("material_confirmed") or response.get("complete"))
    if confirmed_anything and not reviewer:
        raise ValueError("Enter your name to confirm values.")
    result = manifest.model_copy(deep=True)
    found = {key: (label, dim) for key, label, dim in dimensions(result)}
    unknown = sorted(set(answers) - set(found))
    if unknown:
        raise ValueError(f"Unknown value(s): {', '.join(unknown)}")

    changes = []
    for key, answer in answers.items():
        label, dim = found[key]
        new = {name: float(answer[name]) for name in ("value", "plus", "minus")}
        if new["plus"] < 0 or new["minus"] < 0:
            raise ValueError(f"{label}: tolerances are entered without a sign.")
        before = {name: getattr(dim, name) for name in new}
        if any(abs(new[name] - before[name]) > _SAME for name in new):
            dim.note = (f"{reviewer} changed {dim.value:g} +{dim.plus:g}/-{dim.minus:g} "
                        f"(source {dim.source.value})")
            dim.value, dim.plus, dim.minus = new["value"], new["plus"], new["minus"]
            dim.source = Source.user
            changes.append({"key": key, "label": label, "from": before, "to": new})
        elif dim.source != Source.user:
            dim.source = Source.confirmed
        dim.confidence = 1.0

    for name in ("material", "material_condition"):
        text = response.get(name)
        if text is not None and text.strip() != getattr(result, name):
            changes.append({"key": name, "label": name.replace("_", " "), "from": getattr(result, name),
                            "to": text.strip()})
            setattr(result, name, text.strip())

    at = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    if confirmed_anything:
        result.review = Review(by=reviewer, at=at, drawings=drawing_hashes,
                               material=bool(response.get("material_confirmed")),
                               complete=bool(response.get("complete")))
    still_open, others = open_items(result)
    record = {"reviewer": reviewer, "at": at, "confirmed": [found[key][0] for key in answers], "changes": changes,
              "material_confirmed": bool(response.get("material_confirmed")),
              "complete": bool(response.get("complete")),
              "open": [label for _, label, _ in still_open] + others}
    return result, record
