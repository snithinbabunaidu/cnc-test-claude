"""Has a person confirmed every value the program is built from?

A value counts as confirmed when a person typed it, or checked it against the drawing and said so.
Anything a program read (a model, an imported file, a reference program, a fallback) stays open until
then, even when other checks agree: they cannot tell which feature a number belongs to.
"""
from __future__ import annotations

from ..partmodel import PROFILE_KINDS
from ..schemas import CheckResult, Dim, Feature, FeatureKind, Finding, RequirementsManifest, Source, Status

PERSON_SOURCES = (Source.user, Source.confirmed)
FEATURE_DIMENSIONS = ("z_start", "z_end", "diameter", "diameter_end", "length", "angle_deg", "radius", "depth")
_LISTED = 6  # how many open values the question names


def dimensions(manifest: RequirementsManifest) -> list[tuple[str, str, Dim]]:
    """(key, label, value) of every dimension in the requirements. Keys are unique even if feature ids are not."""
    found = [(key, key.replace("_", " "), getattr(manifest, key))
             for key in ("stock_diameter", "overall_length") if getattr(manifest, key) is not None]
    for index, feature in enumerate(manifest.features):
        for name in FEATURE_DIMENSIONS:
            dim = getattr(feature, name)
            if dim is not None and not _is_datum(feature, name, dim):
                found.append((f"features.{index}.{name}", f"{feature.id} {name.replace('_', ' ')}", dim))
    return found


def _is_datum(feature: Feature, name: str, dim: Dim) -> bool:
    """Z0 is the front face by definition, so a zero position without a tolerance states nothing to confirm,
    unless the reader doubted it. (A stretch wrongly read as starting there overlaps another, which the
    geometry check fails.)"""
    return (name in ("z_start", "z_end") and feature.kind in (FeatureKind.face, *PROFILE_KINDS)
            and dim.value == 0 and not dim.plus and not dim.minus
            and dim.source != Source.assumed and dim.confidence >= 0.7)


def open_items(manifest: RequirementsManifest) -> tuple[list[tuple[str, str, Dim]], list[str]]:
    """The dimensions nobody has confirmed, and which of "material" and "complete" are open."""
    review = manifest.review
    # Without a review, only typed values count: a "confirmed" mark needs to say who confirmed it.
    accepted = PERSON_SOURCES if review else (Source.user,)
    values = [item for item in dimensions(manifest) if item[2].source not in accepted]
    if review is None:
        # A person who typed every value wrote the whole list; otherwise nobody has vouched for the rest either.
        return values, ["material", "complete"] if values else []
    return values, [name for name, done in (("material", review.material), ("complete", review.complete)) if not done]


def check_confirmed(manifest: RequirementsManifest) -> CheckResult:
    title = "Dimensions confirmed by a person"
    values, others = open_items(manifest)
    if not values and not others:
        summary = (f"every value typed or confirmed; checked by {manifest.review.by}" if manifest.review
                   else "every value typed by a person")
        return CheckResult(id="dimensions_confirmed", title=title, status=Status.PASS, summary=summary)
    findings = []
    if values:
        names = ", ".join(label for _, label, _ in values[:_LISTED])
        more = f" and {len(values) - _LISTED} more" if len(values) > _LISTED else ""
        findings.append(Finding(message=f"Confirm {len(values)} value(s) against the drawing: {names}{more}."))
    if "material" in others:
        findings.append(Finding(message=f"Confirm the material ({manifest.material or 'none given'}, condition "
                                        f"{manifest.material_condition or 'unknown'}) against the drawing."))
    if "complete" in others:
        findings.append(Finding(message="Confirm that nothing on the drawing is missing from the requirements."))
    findings += [Finding(severity="info", message=f"{label} = {dim.value:g}: not confirmed (source {dim.source.value})")
                 for _, label, dim in values]
    summary = f"{len(values)} value(s) not confirmed" if values else "the material or completeness is not confirmed"
    return CheckResult(id="dimensions_confirmed", title=title, status=Status.UNKNOWN, summary=summary,
                       findings=findings)
