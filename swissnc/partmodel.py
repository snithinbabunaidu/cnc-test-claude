"""The part as the drawing states it.

Drawing dimensions as written, with where they are on the page, and the turned profile those
dimensions define, one segment at a time. Drawing readers are scored in this form. The planner and
checker still read a RequirementsManifest, so the model converts to and from it.

Coordinates: Z0 is the finished front face, +Z runs into the bar; diameters, not radii.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import Field

from .schemas import BaseModel, Dim, Feature, FeatureKind, Question, RequirementsManifest, Review

PROFILE_KINDS = (FeatureKind.od_cylinder, FeatureKind.neck, FeatureKind.flange, FeatureKind.taper,
                 FeatureKind.chamfer)
_MM_PER_INCH = 25.4


class DrawingDimension(BaseModel):
    """A dimension exactly as written on the drawing, and where it is."""
    id: str
    kind: Literal["diameter", "length", "chamfer", "stock"]
    text: str
    nominal: float
    plus: float = 0.0
    minus: float = 0.0
    unit: Literal["in", "mm"] = "in"
    reference: bool = False  # shown in parentheses: information, not a requirement
    page: int = 1
    box: Optional[tuple[float, float, float, float]] = None  # x0, y0, x1, y1 as fractions of the page


class Segment(BaseModel):
    """One stretch of the turned profile between two Z positions."""
    id: str
    kind: FeatureKind
    z_start: Dim
    z_end: Dim
    d_start: Dim
    d_end: Dim
    dimensions: list[str] = Field(default_factory=list)  # ids of the drawing dimensions that define it
    source_feature: Optional[Feature] = None  # manifest entry, for the fields a segment does not model


class PartModel(BaseModel):
    part_name: str = "unnamed"
    drawing_number: str = ""
    revision: str = ""
    units: Literal["in", "mm"] = "in"
    material: str = ""
    material_condition: str = ""
    stock_diameter: Optional[Dim] = None
    overall_length: Optional[Dim] = None
    general_tolerance: Optional[str] = None
    dimensions: list[DrawingDimension] = Field(default_factory=list)
    segments: list[Segment] = Field(default_factory=list)
    other_features: list[Feature] = Field(default_factory=list)  # faces, holes, threads, incomplete features
    questions: list[Question] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    extraction_notes: list[str] = Field(default_factory=list)
    confirmations: dict[str, list[str]] = Field(default_factory=dict)  # value path -> readers or people who agree
    review: Optional[Review] = None  # a person's check against the drawing, kept across conversions

    @classmethod
    def from_manifest(cls, manifest: RequirementsManifest) -> "PartModel":
        segments, others = [], []
        for feature in manifest.features:
            if feature.kind in PROFILE_KINDS and feature.diameter and feature.z_start and feature.z_end:
                segments.append(Segment(
                    id=feature.id, kind=feature.kind, z_start=feature.z_start, z_end=feature.z_end,
                    d_start=feature.diameter, d_end=feature.diameter_end or feature.diameter,
                    source_feature=feature))
            else:
                others.append(feature)
        segments.sort(key=lambda s: s.z_start.value)
        return cls(part_name=manifest.part_name, drawing_number=manifest.drawing_ref, revision=manifest.revision,
                   units=manifest.unit, material=manifest.material, material_condition=manifest.material_condition,
                   stock_diameter=manifest.stock_diameter, overall_length=manifest.overall_length,
                   general_tolerance=manifest.general_tolerance, segments=segments, other_features=others,
                   questions=manifest.questions, notes=manifest.notes,
                   extraction_notes=manifest.extraction_notes, review=manifest.review).model_copy(deep=True)

    def to_manifest(self) -> RequirementsManifest:
        features = [f.model_copy(deep=True) for f in self.other_features]
        for segment in self.segments:
            original = segment.source_feature
            feature = original.model_copy(deep=True) if original else Feature(id=segment.id, kind=segment.kind)
            feature.id, feature.kind = segment.id, segment.kind
            feature.z_start, feature.z_end = segment.z_start, segment.z_end
            feature.diameter = segment.d_start
            two_diameters = (segment.kind in (FeatureKind.taper, FeatureKind.chamfer)
                             or segment.d_end.value != segment.d_start.value
                             or (original is not None and original.diameter_end is not None))
            feature.diameter_end = segment.d_end if two_diameters else None
            features.append(feature)
        features.sort(key=lambda f: (f.z_start.value if f.z_start else float("inf"), f.kind != FeatureKind.face))
        return RequirementsManifest(
            part_name=self.part_name, drawing_ref=self.drawing_number, revision=self.revision, unit=self.units,
            material=self.material, material_condition=self.material_condition, stock_diameter=self.stock_diameter,
            overall_length=self.overall_length, general_tolerance=self.general_tolerance, features=features,
            notes=self.notes, questions=self.questions, extraction_notes=self.extraction_notes,
            review=self.review)

    def in_inches(self) -> "PartModel":
        """A copy with every length in inches. Drawing dimension texts stay as written."""
        part = self.model_copy(deep=True)

        def convert(value: Optional[Dim]):
            if value is not None and value.unit == "mm":
                value.value /= _MM_PER_INCH
                value.plus /= _MM_PER_INCH
                value.minus /= _MM_PER_INCH
                value.unit = "in"

        convert(part.stock_diameter)
        convert(part.overall_length)
        for segment in part.segments:  # a value shared by two fields is converted once: its unit marks it done
            for value in (segment.z_start, segment.z_end, segment.d_start, segment.d_end):
                convert(value)
        for feature in part.other_features:
            for name in ("z_start", "z_end", "diameter", "diameter_end", "length", "depth", "radius"):
                convert(getattr(feature, name))
        part.units = "in"
        return part
