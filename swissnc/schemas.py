"""Typed records shared by every stage. These are the contract between the
requirements extractor, the planner, the postprocessor, the verifier and the UI.

Design rule: a number without a source is not a requirement. Every dimension
carries `source` (where it came from) and `confidence`. Unknowns stay unknown.
"""
from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel as PydanticBaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema


class BaseModel(PydanticBaseModel):
    model_config = ConfigDict(allow_inf_nan=False)


# ----------------------------------------------------------------------------- requirements
class Source(str, Enum):
    drawing = "drawing"  # read from the uploaded drawing
    cad = "cad"  # from STEP/CAD
    user = "user"  # answered by the user in the clarification step
    assumed = "assumed"  # filled by the system; must be flagged in the report
    reference_nc = "reference_nc"  # inferred from a reference program
    confirmed = "confirmed"  # read by a program, then checked against the drawing by a person


class Dim(BaseModel):
    value: float
    plus: float = 0.0  # upper tolerance (+)
    minus: float = 0.0  # lower tolerance (magnitude)
    unit: Literal["in", "mm"] = "in"
    source: Source = Source.drawing
    confidence: float = Field(1.0, ge=0.0, le=1.0)
    note: Optional[str] = None


class FeatureKind(str, Enum):
    face = "face"
    od_cylinder = "od_cylinder"
    shoulder = "shoulder"
    chamfer = "chamfer"
    groove = "groove"
    neck = "neck"
    flange = "flange"
    taper = "taper"
    radius = "radius"
    thread = "thread"
    knurl = "knurl"
    cross_hole = "cross_hole"
    axial_hole = "axial_hole"
    flat = "flat"
    slot = "slot"
    cutoff = "cutoff"
    other = "other"


class Feature(BaseModel):
    id: str
    kind: FeatureKind
    description: str = ""
    z_start: Optional[Dim] = None  # from the finished front face (Z0), +Z toward the guide bushing
    z_end: Optional[Dim] = None
    diameter: Optional[Dim] = None
    diameter_end: Optional[Dim] = None  # for tapers
    length: Optional[Dim] = None
    angle_deg: Optional[Dim] = None
    radius: Optional[Dim] = None
    depth: Optional[Dim] = None
    count: Optional[int] = None
    angular_positions_deg: list[float] = Field(default_factory=list)
    surface_finish: Optional[str] = None
    notes: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)


class Question(BaseModel):
    id: str
    text: str
    why: str = ""
    feature_ids: list[str] = Field(default_factory=list)
    default_if_unanswered: Optional[str] = None
    blocking: bool = True


class Review(BaseModel):
    """A person's check, against the drawing, of values a program read."""
    by: str
    at: str = ""
    drawings: list[str] = Field(default_factory=list)  # sha256 of the drawing files that were checked
    material: bool = False  # material and condition are right
    complete: bool = False  # nothing on the drawing is missing from the requirements


class RequirementsManifest(BaseModel):
    part_name: str = "unnamed"
    drawing_ref: str = ""
    revision: str = ""
    unit: Literal["in", "mm"] = "in"
    material: str = ""
    material_condition: str = ""  # annealed / hardened / unknown
    stock_diameter: Optional[Dim] = None
    overall_length: Optional[Dim] = None
    general_tolerance: Optional[str] = None
    features: list[Feature] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    extraction_notes: list[str] = Field(default_factory=list)
    review: SkipJsonSchema[Optional[Review]] = None  # written by SwissNC's confirm step; no model is asked for it

    def turned_profile(self) -> list[tuple[float, float]]:
        """Best-effort (z, r) polyline of the intended outer profile from Z0 to the last turned feature.
        Only axisymmetric OD features contribute. Returns [] if nothing usable."""
        segs = []
        for f in self.features:
            if f.kind in (FeatureKind.od_cylinder, FeatureKind.neck, FeatureKind.flange) and f.diameter and f.z_start and f.z_end:
                segs.append((f.z_start.value, f.z_end.value, f.diameter.value / 2.0, f.diameter.value / 2.0))
            elif f.kind == FeatureKind.taper and f.diameter and f.diameter_end and f.z_start and f.z_end:
                segs.append((f.z_start.value, f.z_end.value, f.diameter.value / 2.0, f.diameter_end.value / 2.0))
            elif f.kind == FeatureKind.chamfer and f.diameter and f.diameter_end and f.z_start and f.z_end:
                segs.append((f.z_start.value, f.z_end.value, f.diameter.value / 2.0, f.diameter_end.value / 2.0))
        segs.sort(key=lambda s: s[0])
        pts: list[tuple[float, float]] = []
        for z0, z1, r0, r1 in segs:
            if pts and abs(pts[-1][0] - z0) > 1e-9:
                # gap: keep last radius to the next start (reported elsewhere as a coverage issue)
                pts.append((z0, pts[-1][1]))
            if not pts or abs(pts[-1][1] - r0) > 1e-9 or abs(pts[-1][0] - z0) > 1e-9:
                pts.append((z0, r0))
            pts.append((z1, r1))
        return pts


# ----------------------------------------------------------------------------- operation plan
class OpKind(str, Enum):
    face = "face"
    turn_profile = "turn_profile"  # single-pass Swiss turning along a (z, r) contour
    rough_turn = "rough_turn"  # multi-pass roughing (discouraged on Swiss; needs justification)
    chamfer = "chamfer"
    groove = "groove"
    cross_drill = "cross_drill"
    axial_drill = "axial_drill"
    cutoff = "cutoff"
    knurl = "knurl"
    thread = "thread"
    unsupported = "unsupported"


class ProfilePoint(BaseModel):
    z: float
    x_dia: float
    feature_id: Optional[str] = None
    kind: Literal["line", "arc_cw", "arc_ccw"] = "line"
    arc_radius: Optional[float] = None


class Operation(BaseModel):
    id: str
    kind: OpKind
    tool_id: str
    feature_ids: list[str] = Field(default_factory=list)
    description: str = ""
    profile: list[ProfilePoint] = Field(default_factory=list)  # for turn_profile / chamfer / face
    z: Optional[float] = None  # for single-position ops (face, groove, drill)
    x_dia: Optional[float] = None
    depth: Optional[float] = None
    width: Optional[float] = None
    sfm: Optional[float] = None
    rpm: Optional[float] = None
    max_rpm: Optional[float] = None
    feed_ipr: Optional[float] = None
    doc_radial: Optional[float] = None  # depth of cut for roughing
    finish_allowance_x: float = 0.0
    finish_allowance_z: float = 0.0
    approach_clearance_x: float = 0.015  # diameter clearance above stock for approach
    approach_clearance_z: float = 0.030  # in front of the face
    coolant: bool = True
    justification: str = ""


class OperationPlan(BaseModel):
    manifest_hash: str = ""
    machine_id: str = ""
    setup_id: str = ""
    stock_protrusion_front: float = 0.030  # raw bar sticks out this far in front of Z0 before facing
    operations: list[Operation] = Field(default_factory=list)
    unfulfilled_feature_ids: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    rationale: str = ""


# ----------------------------------------------------------------------------- verification
class Status(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    WARN = "WARN"
    UNKNOWN = "UNKNOWN"
    UNSUPPORTED = "UNSUPPORTED"
    NOT_RUN = "NOT_RUN"


class Finding(BaseModel):
    block: Optional[str] = None  # N label
    message: str
    severity: Literal["error", "warning", "info"] = "error"
    data: dict = Field(default_factory=dict)


class CheckResult(BaseModel):
    id: str
    title: str
    status: Status
    summary: str = ""
    findings: list[Finding] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    blocks_release: bool = True


class VerificationReport(BaseModel):
    nc_sha256: str = ""
    manifest_sha256: str = ""
    machine_id: str = ""
    checks: list[CheckResult] = Field(default_factory=list)
    release: Status = Status.NOT_RUN
    release_reasons: list[str] = Field(default_factory=list)
    # What the tool tells a person: NO_GO (a check failed), QUESTION (something is unknown or
    # unconfirmed) or GO (for a supervised first part, within what is listed in not_covered).
    verdict: Literal["GO", "NO_GO", "QUESTION"] = "QUESTION"
    verdict_reasons: list[str] = Field(default_factory=list)
    not_covered: list[str] = Field(default_factory=list)
    backplot_svg: Optional[str] = None
    profile_deviation_max_in: Optional[float] = None
    software_version: str = ""
    machine_sha256: str = ""
    setup_id: str = "default"
    simulation: Optional[dict] = None

    def by_id(self, cid: str) -> Optional[CheckResult]:
        return next((c for c in self.checks if c.id == cid), None)


# ----------------------------------------------------------------------------- job / pipeline events
class JobStage(str, Enum):
    queued = "queued"
    ingest = "ingest"
    requirements = "requirements"
    clarify = "clarify"
    confirm = "confirm"
    plan = "plan"
    post = "post"
    verify = "verify"
    critique = "critique"
    gate = "gate"
    done = "done"
    failed = "failed"


class PipelineEvent(BaseModel):
    type: Literal["stage", "log", "question", "confirm", "artifact", "done", "error", "llm"]
    stage: Optional[JobStage] = None
    message: str = ""
    data: dict = Field(default_factory=dict)


class JobResult(BaseModel):
    manifest: Optional[RequirementsManifest] = None
    plan: Optional[OperationPlan] = None
    nc_text: Optional[str] = None
    verification: Optional[VerificationReport] = None
    critique: Optional[dict] = None
    iterations: int = 0
    release: Status = Status.NOT_RUN
    summary: str = ""
    extraction_review: Optional[dict] = None
    reference_verification: Optional[VerificationReport] = None
    ai_required: bool = False
    machine_snapshot: Optional[dict] = None
    approval: Optional[dict] = None
    confirmation: Optional[dict] = None  # who confirmed which values, and what they changed
    error: Optional[str] = None
