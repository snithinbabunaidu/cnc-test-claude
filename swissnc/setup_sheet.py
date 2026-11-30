"""The setup sheet: what the person at the machine has to set for one job's program.

Every value comes from the job (its program, requirements, check report and uploaded files) or from the
machine profile saved with the job. Nothing is filled in: what neither of them says is printed as not
recorded or unknown, and a profile value nobody has confirmed on the machine is printed as unverified.
Tool calls are read by the same interpreter the checks use.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Iterable

from .checks.confirmation import dimensions, open_items
from .nc.interpreter import InterpretResult, Interpreter, Motion
from .nc.parser import Program, parse_program
from .schemas import JobResult, RequirementsManifest, Source, Status
from .verify import decide_verdict, largest_bar, machine_for_run, sha256_text

NOT_RECORDED = "not recorded"
UNVERIFIED = "unverified"
UNCONFIRMED = "not confirmed"

_DRAWINGS = (".pdf", ".png", ".jpg", ".jpeg", ".dxf")
_PROGRAMS = (".nc", ".txt")
_SOURCES = {Source.drawing: "read from the drawing", Source.cad: "taken from CAD",
            Source.assumed: "assumed by the program", Source.reference_nc: "taken from a reference program",
            Source.confirmed: "marked confirmed, but not by whom"}
_SPINDLE = {"cw": "forward (M03)", "ccw": "reverse (M04)", "stop": "stopped"}
# tool fields with their own line on the sheet (or none needed); any other field is printed as it is
_TOOL_KEYS = {"number", "id", "name", "type", "spindle", "wear_offset", "nose_radius", "lead_angle_deg",
              "included_angle_deg", "edge_length", "holder", "insert_part_number", "holder_part_number"}


@dataclass
class Item:
    """One line of the sheet. A value of None is something neither the job nor the profile says."""
    label: str
    value: str | None
    source: str = ""
    flag: str = ""
    missing: str = NOT_RECORDED


@dataclass
class ToolCall:
    line: int  # line of the program text
    block: str  # N label, or "line 5"
    word: str  # the T word as written, such as "T0101"
    station: int | None  # as the check reads it; None: no station selected yet
    offset: int  # wear offset in effect after this word; 0 is none


@dataclass
class Station:
    station: int | None
    calls: list[ToolCall] = field(default_factory=list)
    offsets: list[int] = field(default_factory=list)  # wear offsets the program applies to this station
    record: list[Item] = field(default_factory=list)  # the setup record's tool; empty if it has none
    flag: str = ""
    warnings: list[str] = field(default_factory=list)


@dataclass
class SetupSheet:
    job_id: str
    made_at: str
    program_number: str | None
    nc_sha256: str
    tone: str  # "stop", "ask" or "go"
    headline: str
    approval: str
    failures: list[str]
    questions: list[str]
    warnings: list[str]
    not_covered: list[str]
    sections: dict[str, list[Item]]
    stations: list[Station]
    unread_tool_words: list[str]  # "N0100 T0303": T words in the text that the check does not read
    tool_notes: list[str]

    @property
    def tool_calls(self) -> list[ToolCall]:
        return sorted((c for s in self.stations for c in s.calls), key=lambda c: c.line)


def _num(value: float) -> str:
    """Four decimals, five when the fifth says something."""
    whole, decimals = f"{round(float(value), 5) + 0.0:.5f}".split(".")  # + 0.0 turns -0.0 into 0.0
    return f"{whole}.{decimals.rstrip('0').ljust(4, '0')}"


def _inches(value: object) -> object:
    """A length in inches; anything that is not a number (such as "unknown") is left as written."""
    return f"{_num(value)} in" if isinstance(value, (int, float)) else value


def _position(point: dict) -> str:
    return f"X{_num(point['x_dia'])} Z{_num(point['z'])}"


def _label(key: object) -> str:
    return str(key).replace("_", " ").capitalize()


def _text(value: object) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, dict):
        return ", ".join(f"{str(k).replace('_', ' ')} {_text(v)}" for k, v in value.items())
    if isinstance(value, list):
        return ", ".join(_text(v) for v in value)
    return str(value)


def _when(stamp: str) -> str:
    try:
        return datetime.fromisoformat(stamp).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        return stamp


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "unknown: the file is missing"


class _Profile:
    """The machine profile saved with the job, and how to print a value taken from it."""

    def __init__(self, machine: dict | None, setup_id: str):
        self.machine = machine or {}
        self.setup = (self.machine.get("setups") or {}).get(setup_id) or {}
        self.flag = "" if self.machine.get("verified") else UNVERIFIED
        self.missing = ("not recorded in the machine profile" if self.machine
                        else "unknown: no machine profile was saved with this job")

    def item(self, label: str, value: object, source: str = "machine profile") -> Item:
        if value is None or str(value).strip().lower() in ("", "unknown"):
            return Item(label, None, missing=self.missing)
        return Item(label, _text(value), source, self.flag)


# ----------------------------------------------------------------------------- sections
def _uploaded_programs(nc: str, mode: str, files: list[Path]) -> list[Item]:
    items = []
    for path in (p for p in files if p.suffix.lower() in _PROGRAMS):
        if mode != "audit":
            items.append(Item("Reference program", path.name, "uploaded for comparison; this sheet is not for it"))
        elif not path.is_file():
            items.append(Item("Uploaded file, SHA-256", None, missing=f"unknown: {path.name} is missing"))
        else:
            raw = path.read_bytes()
            if raw == nc.encode("utf-8"):
                same = "identical to the checked text"
            elif raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n") == nc.encode("utf-8"):
                same = "the checked text with other line endings"
            else:
                same = "NOT the same as the checked text: look at the file"
            items.append(Item("Uploaded file, SHA-256", hashlib.sha256(raw).hexdigest(),
                              f"{path.name} as uploaded: {same}"))
    return items


def _program_section(nc: str, number: str | None, run: InterpretResult | None, checked_by: str | None,
                     profile: _Profile, setup_id: str, mode: str, files: list[Path]) -> list[Item]:
    units = {"inch": "inch (G20)", "mm": "mm (G21)"}.get(run.final_state.units) if run else None
    limits = sorted({m.s_clamp_rpm for m in run.motions if m.kind == "spindle" and m.s_clamp_rpm}) if run else []
    scope = profile.machine.get("program_scope")
    if scope == "head1_machining_section":
        scope = ("HEAD1 machining section only. The shop's proven wrapper supplies the rest and is not part "
                 "of the check.")
    return [
        Item("Program number", number, "the program", missing="no O number in the program"),
        Item("SHA-256 checksum", sha256_text(nc), "of the program text; the .nc file the app exports has it"),
        Item("Lines", str(len(nc.splitlines())), "the program"),
        *_uploaded_programs(nc, mode, files),
        Item("Units", units, "the program", missing="unknown"),
        Item("Spindle speed limit", ", ".join(f"G50 S{v:g}" for v in limits) or None, "the program",
             missing="the program sets no G50 limit"),
        profile.item("Machine", profile.machine.get("display_name")),
        Item("Setup record", setup_id, "this job"),
        Item("Checked by", checked_by, "this job", missing="not checked"),
        profile.item("Program scope", scope),
    ]


def _dimension(label: str, key: str, manifest: RequirementsManifest | None, open_keys: set[str]) -> Item:
    dim = getattr(manifest, key) if manifest else None
    if dim is None:
        return Item(label, None)
    tolerance = f"+{_num(dim.plus)} / -{_num(dim.minus)}" if dim.plus or dim.minus else "(no tolerance given)"
    if dim.source == Source.user:
        who = "typed by a person"
    elif dim.source == Source.confirmed and manifest.review:
        who = f"confirmed by {manifest.review.by}"
    else:
        who = _SOURCES.get(dim.source, dim.source.value)
    if "Converted from mm" in (dim.note or ""):
        who += "; converted from mm"
    return Item(label, f"{_num(dim.value)} {dim.unit} {tolerance}", f"requirements: {who}",
                UNCONFIRMED if key in open_keys else "")


def _part_section(manifest: RequirementsManifest | None, open_keys: set[str], files: list[Path]) -> list[Item]:
    # The confirm screen does not show these three, so unless a person typed the requirements nobody checked them.
    typed = manifest is not None and all(dim.source == Source.user for _, _, dim in dimensions(manifest))
    name = manifest.part_name if manifest and manifest.part_name != "unnamed" else ""
    items = [Item(label, value or None, "requirements; compare with the drawing",
                  "" if typed or not value else UNCONFIRMED)
             for label, value in (("Part", name), ("Drawing number", manifest.drawing_ref if manifest else ""),
                                  ("Revision", manifest.revision if manifest else ""))]
    drawings = [Item("Drawing file", p.name, f"SHA-256 {_file_hash(p)}")
                for p in files if p.suffix.lower() in _DRAWINGS]
    items += drawings or [Item("Drawing file", None, missing="no drawing file in this job")]
    items.append(_dimension("Overall length", "overall_length", manifest, open_keys))
    if manifest is None:
        items.append(Item("Requirements", None, missing="this job has none"))
    elif open_keys:
        items.append(Item("Dimensions", f"{len(open_keys)} value(s) not yet confirmed by a person",
                          "requirements", UNCONFIRMED))
    else:
        items.append(Item("Dimensions", "every value typed or confirmed by a person", "requirements"))
    return items


def _bar_section(manifest: RequirementsManifest | None, open_keys: set[str], open_others: list[str],
                 profile: _Profile, checked: bool) -> list[Item]:
    material = manifest.material if manifest else ""
    condition = manifest.material_condition if manifest else ""
    if condition.lower() == "unknown":
        condition = ""
    flag = UNCONFIRMED if "material" in open_others else ""
    who = (f"confirmed by {manifest.review.by}" if manifest and manifest.review else "typed by a person")
    source = "requirements" if flag else f"requirements: {who}"
    items = [Item("Material", material or None, source, flag if material else ""),
             Item("Condition", condition or None, source, flag if condition else "", missing="unknown")]

    stock = manifest.stock_diameter if manifest else None
    if stock:
        nominal = stock.value
        items.append(_dimension("Bar diameter", "stock_diameter", manifest, open_keys))
    else:
        nominal = profile.setup.get("stock_diameter")
        items.append(profile.item("Bar diameter", _inches(nominal),
                                  "setup record, because the requirements give no bar size"))
    if checked and isinstance(nominal, (int, float)):
        if stock and stock.plus:
            origin, flag = "bar tolerance in the requirements", UNCONFIRMED if "stock_diameter" in open_keys else ""
        elif profile.setup.get("stock_tolerance"):
            origin, flag = "stock tolerance in the setup record", profile.flag
        else:
            origin, flag = "no stock tolerance is recorded", ""
        items.append(Item("Largest bar the check allowed for",
                          f"{_num(largest_bar(manifest, profile.setup, nominal))} in", origin, flag))
    front = profile.setup.get("stock_front_z")
    if isinstance(front, (int, float)):
        front = f"Z{_num(front)}" + (f" (the bar sticks out {_num(-front)} in ahead of Z0)" if front < 0 else "")
    items.append(profile.item("Bar end before facing", front, "setup record"))
    return items


def _holding_section(profile: _Profile) -> list[Item]:
    """Guide bushing and collet. The two sizes always have a line; any other profile or setup field with
    "bushing" or "collet" in its name is printed as well."""
    recorded = {**profile.machine, **profile.setup}  # a setup value overrides the machine's
    fitted = profile.machine.get("guide_bushing")
    items = [profile.item("Guide bushing", None if fitted is None
                          else "yes, this machine uses one" if fitted else "no"),
             profile.item("Cutting point to bushing face", _inches(recorded.get("tool_to_bushing_gap")),
                          "machine profile; depends on the setup")]
    done = {"guide_bushing", "tool_to_bushing_gap", "bushing_support_policy",  # the last is a checking rule
            "guide_bushing_size", "collet_size"}
    for part, size in (("bushing", "guide_bushing_size"), ("collet", "collet_size")):
        items.append(profile.item(_label(size), recorded.get(size)))
        items += [profile.item(_label(k), v) for k, v in recorded.items() if part in k.lower() and k not in done]
    return items


def _zero_section(run: InterpretResult | None, view: dict, profile: _Profile, mode: str) -> list[Item]:
    """`view` is the machine as the check reads the program (verify.machine_for_run)."""
    direction = profile.machine.get("z_positive_direction")
    diameters = profile.machine.get("diameter_programming")
    items = [profile.item("Work zero (Z0)", profile.machine.get("z_zero")),
             profile.item("+Z direction", direction and str(direction).replace("_", " ")),
             profile.item("X values", None if diameters is None else "diameters" if diameters else "radii"),
             Item("Where Z0 is on the machine", None, missing="not part of this job: set it on the machine")]
    start = view.get("initial_position_work_coords")
    if start:
        items.append(profile.item("Assumed start position", _position(start),
                                  "setup record; the axes must be here when the program starts"))
    else:
        why = ("no machine profile was saved with this job" if not profile.machine else
               "the check assumes none for an audited program" if mode == "audit" else "the setup record gives none")
        items.append(Item("Assumed start position", None, missing=f"unknown: {why}"))
    first = next((m for m in run.motions if m.is_move() and m.end), None) if run else None
    target = _position({"x_dia": first.end[0], "z": first.end[1]}) if first else ""
    items.append(Item("First move", f"{first.label}: {first.kind} to {target}" if first else None,
                      "the program", missing="unknown"))
    if run and any(m.kind == "ref_return" for m in run.motions):
        home = view.get("reference_position_work_coords")
        items.append(profile.item("Position after G28", home and _position(home),
                                  "setup record; assumed by the check for the axes a G28 block names"))
    return items


# ----------------------------------------------------------------------------- tools
def _tool_record(tool: dict) -> list[Item]:
    def item(label: str, value: object, show=_text) -> Item:
        if value is None or str(value).strip().lower() in ("", "unknown"):
            return Item(label, None)
        return Item(label, str(show(value)))

    def holder(box) -> str:
        try:
            return (f"Z {_num(box['dz_min'])} to {_num(box['dz_max'])}, radius {_num(box['dr_min'])} to "
                    f"{_num(box['dr_max'])} in from the tool tip")
        except (KeyError, TypeError, ValueError):
            return _text(box)

    items = [item("Tool", tool.get("name")), item("Type", tool.get("type")),
             item("Spindle", tool.get("spindle"), lambda v: _SPINDLE.get(v, v)),
             item("Assigned wear offset", tool.get("wear_offset"), lambda v: f"{int(v):02d}"),
             item("Nose radius", tool.get("nose_radius"), _inches),
             item("Insert angle", tool.get("included_angle_deg"), lambda v: f"{v} deg"),
             item("Holder lead angle", tool.get("lead_angle_deg"), lambda v: f"{v} deg"),
             item("Cutting edge length", tool.get("edge_length"), _inches),
             item("Space checked for the holder", tool.get("holder"), holder),
             item("Insert part number", tool.get("insert_part_number")),
             item("Holder part number", tool.get("holder_part_number"))]
    return items + [item(_label(k), v) for k, v in tool.items() if k not in _TOOL_KEYS]


def _station_warnings(entry: Station, tool: dict | None, cuts: list[Motion]) -> list[str]:
    """Where the program and the setup record differ for one station."""
    if entry.station is None:
        return ["The program applies an offset before it selects any station."]
    warnings = []
    if tool is None:
        warnings.append("Not in the setup record: the tool, its offset and its spindle direction are unknown.")
    if not cuts:
        warnings.append("Called, but makes no cutting move.")
    assigned = (tool or {}).get("wear_offset")
    expected = "" if assigned is None else f" The setup record assigns {int(assigned):02d}."
    if any(not m.offset for m in cuts):
        warnings.append("Cuts with no wear offset applied." + expected)
    if tool is None:
        return warnings
    if assigned is None:
        warnings.append("The setup record assigns no wear offset.")
    warnings += [f"Applies wear offset {o:02d}.{expected}" for o in entry.offsets
                 if assigned is not None and o != assigned]
    direction = tool.get("spindle")
    if direction is None:
        warnings.append("The setup record does not say which way the spindle turns.")
    else:
        warnings += [f"Cuts with the spindle {_SPINDLE.get(d, d)}; the setup record says "
                     f"{_SPINDLE.get(direction, direction)}."
                     for d in sorted({str(m.spindle) for m in cuts}) if d != direction]
    return warnings


def _doubt(call: Motion) -> str:
    """The interpreter's doubt about how the control reads a T word; the one it has now, in plain words."""
    if "4-digit T" in call.note:
        return (f"T{call.block.get('T').raw} is not written the Star way (T100 to T900, then T01 to T09). "
                "Check how the control reads it.")
    return call.note


def _reading(profile: _Profile) -> str:
    """How station and offset were taken from the T words."""
    form = profile.machine.get("tool_code_format")
    if form is None:
        return "The machine profile does not say how this control reads T words. They are read the FANUC way."
    way = ("the Star way (T100 to T900 pick a station, T01 to T09 apply an offset)" if form == "star_gang"
           else "the FANUC way (T0101 is station 1, offset 01)")
    return f"T words are read {way}, as the machine profile says{' (unverified)' if profile.flag else ''}."


def _tools(program: Program, run: InterpretResult | None, profile: _Profile,
           mode: str) -> tuple[list[Station], list[str], list[str]]:
    """The program's tool calls by station, the T words not read, and notes for under the table."""
    calls = [m for m in run.motions if m.kind == "tool_change"] if run else []
    read = {m.block.line_no for m in calls}  # the interpreter takes the first T word of a line it runs
    unread = [f"{b.label} T{w.raw}" for b in program.blocks for w in b.all("T")[int(b.line_no in read):]]
    if run is None:
        listed = f": {'; '.join(unread)}" if unread else ""
        return [], unread, [f"No machine profile was saved with this job, so the T words cannot be read{listed}."]

    stations: dict[int | None, Station] = {}
    for m in calls:
        entry = stations.setdefault(m.tool, Station(m.tool))
        entry.calls.append(ToolCall(m.block.line_no, m.label, f"T{m.block.get('T').raw}", m.tool, m.offset))
        if m.offset and m.offset not in entry.offsets:
            entry.offsets.append(m.offset)
    records = {int(t["number"]): t for t in profile.setup.get("tools") or []}
    cuts = [m for m in run.motions if m.kind in ("feed", "arc")]
    for number, entry in stations.items():
        tool = records.get(number)
        entry.warnings = _station_warnings(entry, tool, [m for m in cuts if m.tool == number])
        entry.warnings += [_doubt(m) for m in calls if m.tool == number and "verify" in (m.note or "")]
        if tool:
            entry.record, entry.flag = _tool_record(tool), profile.flag

    notes = [_reading(profile),
             "Offset values (tool geometry and wear) are not part of this job. Measure them and enter them at the "
             "machine."]
    if not calls:
        notes.append("The program calls no tool, so which tool is active is unknown.")
    early = next((m for m in cuts if m.tool is None), None)
    if early:
        notes.append(f"{early.label} cuts before the program selects a tool, so which tool cuts is unknown.")
    if unread:
        notes.append("T words the check does not read (after the program end, inside a G70/G71 cycle, or second "
                     f"on a line). Look at them in the program: {'; '.join(unread)}.")
    notes.append("The program's coordinates were calculated for the nose radius in the setup record. Another "
                 "radius changes the shape of the part." if mode == "generate" else
                 "The check simulated the setup record's tools. It does not know which tools this program was "
                 "written for.")
    return list(stations.values()), unread, notes


# ----------------------------------------------------------------------------- sheet
def _checked(result: JobResult, setup_id: str) -> bool:
    """Is the saved check report about this program, these requirements, this machine profile and setup?"""
    report = result.verification
    if report is None:
        return False
    machine = json.dumps(json.loads(json.dumps(result.machine_snapshot)), sort_keys=True)
    requirements = sha256_text(result.manifest.model_dump_json()) if result.manifest else ""
    return (report.nc_sha256 == sha256_text(result.nc_text) and report.manifest_sha256 == requirements
            and report.machine_sha256 == sha256_text(machine) and report.setup_id == setup_id)


def build_setup_sheet(result: JobResult | dict, *, mode: str, setup_id: str = "default", job_id: str = "",
                      files: Iterable[Path] = (), approval_current: bool = False,
                      now: datetime | None = None) -> SetupSheet:
    """`result` is a job's result and `files` its uploads. `approval_current` says that the saved review
    approval still matches the result. Raises ValueError for a job without a program."""
    if isinstance(result, dict):
        result = JobResult.model_validate(result)
    nc = result.nc_text
    if not nc:
        raise ValueError("This job has no NC program, so there is no setup sheet.")
    files = [Path(p) for p in files]
    manifest = result.manifest
    profile = _Profile(result.machine_snapshot, setup_id)
    report = result.verification if _checked(result, setup_id) else None
    program = parse_program(nc)
    number = f"O{program.program_number:04d}" if program.program_number is not None else None
    # read the program the way the check did: a program of ours starts at the setup's reference position
    view = machine_for_run(profile.machine, profile.setup, mode == "generate")
    run = Interpreter(view).run(program) if profile.machine else None
    open_values, open_others = open_items(manifest) if manifest else ([], [])
    open_keys = {key for key, _, _ in open_values}

    failures, questions, warnings, not_covered = [], [], [], []
    if report:
        failures = list(report.verdict_reasons) if report.verdict == "NO_GO" else []
        questions = decide_verdict([c for c in report.checks if c.status != Status.FAIL])[1]
        if manifest:
            questions += [f"From the requirements: {q.text}" for q in manifest.questions if not q.blocking]
        for check in (c for c in report.checks if c.status == Status.WARN):
            first = next((f for f in check.findings if f.severity == "warning"), None)
            detail = f". First one, {first.block}: {first.message}" if first and first.block else (
                f". First one: {first.message}" if first else "")
            warnings.append(f"{check.title}: {check.summary}{detail}")
        not_covered = list(report.not_covered)
    else:
        questions = ["No saved check matches this program, its requirements, its machine profile and its setup. "
                     "Run the job again."]
    if result.error:
        failures.append(f"The job stopped: {result.error}")
    front = profile.setup.get("stock_front_z")
    planned = result.plan.stock_protrusion_front if result.plan and mode == "generate" else None
    if front is not None and planned is not None and abs(abs(planned) - abs(front)) > 1e-6:
        warnings.append(f"The program was planned for {_num(abs(planned))} in of bar ahead of Z0, but the check "
                        f"used {_num(abs(front))} in from the setup record.")

    approval = result.approval or {}
    approved = bool(report and approval and approval_current)
    if result.error:
        tone, headline = "stop", "JOB FAILED. Do not run this program."
    elif not report:
        tone, headline = "stop", "NOT CHECKED. Do not run this program."
    elif report.verdict == "NO_GO":
        tone, headline = "stop", "NO-GO. Do not run this program."
    elif report.verdict == "QUESTION":
        tone, headline = "ask", "QUESTION. Do not run until the open questions are answered."
    elif approved:
        tone, headline = "go", "GO for a supervised first part. Approved after review."
    else:
        tone, headline = "ask", "GO for a supervised first part, but NOT APPROVED. Do not run it yet."
    if approved:
        approval_text = (f"Review approval by {approval.get('reviewer')} at {_when(str(approval.get('at')))}. "
                         "A review of a HEAD1 draft, not a production release.")
    elif approval:
        approval_text = "A saved review approval does not match this result, so it does not count."
    else:
        approval_text = "No review approval was recorded when this sheet was made."

    checked_by = f"SwissNC {report.software_version}" if report else None
    sections = {
        "Program": _program_section(nc, number, run, checked_by, profile, setup_id, mode, files),
        "Part and drawing": _part_section(manifest, open_keys, files),
        "Bar stock": _bar_section(manifest, open_keys, open_others, profile, bool(report)),
        "Guide bushing and collet": _holding_section(profile),
        "Work zero and start position": _zero_section(run, view, profile, mode),
    }
    stations, unread, tool_notes = _tools(program, run, profile, mode)
    if report and unread:
        warnings.append("The check did not read these T words, so its verdict does not cover them: "
                        f"{'; '.join(unread)}.")
    return SetupSheet(
        job_id=job_id, made_at=(now or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M UTC"),
        program_number=number, nc_sha256=sha256_text(nc), tone=tone, headline=headline,
        approval=approval_text, failures=failures, questions=questions, warnings=warnings,
        not_covered=not_covered, sections=sections, stations=stations, unread_tool_words=unread,
        tool_notes=tool_notes)


# ----------------------------------------------------------------------------- page
_STYLE = """
body { font: 12px/1.4 "Segoe UI", Arial, sans-serif; color: #000; background: #fff; margin: 16px auto;
       max-width: 900px; padding: 0 12px; }
h1 { font-size: 20px; margin: 4px 0; }
h2 { font-size: 13px; text-transform: uppercase; border-bottom: 2px solid #000; margin: 16px 0 6px;
     break-after: avoid; }
ul { margin: 4px 0; padding-left: 20px; }
table { width: 100%; border-collapse: collapse; }
table.sheet > thead > tr > td, table.sheet > tbody > tr > td { padding: 0; }
.ident { font-size: 10px; border-bottom: 1px solid #999; overflow-wrap: anywhere; margin-bottom: 6px; }
.data th, .data td { border: 1px solid #777; padding: 3px 6px; text-align: left; vertical-align: top;
                     overflow-wrap: anywhere; }
.data tr, .section { break-inside: avoid; }
.data th { background: #eee; overflow-wrap: normal; }
.fields th { width: 27%; }
.calls { white-space: nowrap; }
.tools td:nth-child(4) { width: 42%; }
.entry { display: inline-block; margin-right: 12px; }
.banner { border: 3px solid; padding: 8px 12px; margin: 8px 0; font-size: 16px; font-weight: 700; }
.stop { color: #a50016; }
.ask { color: #7a4f00; }
.go { color: #14602f; }
.tag { border: 1px solid #000; border-radius: 3px; padding: 0 4px; font-size: 9px; font-weight: 700;
       text-transform: uppercase; white-space: nowrap; }
.missing, .warn { font-weight: 700; }
.missing { font-style: italic; }
.source { color: #444; font-size: 10px; }
.mono { font-family: Consolas, monospace; }
.big { font-size: 16px; font-weight: 700; }
.write { width: 64px; }
.signoff th:first-child { width: 50%; }
.signoff td { height: 26px; }
@page { margin: 12mm; }
@media print { body { margin: 0; max-width: none; padding: 0; } .screen-only { display: none; } }
"""
_SIGN_OFF = ("Program checksum compared", "Bar, guide bushing and collet", "Tools in their stations, offsets entered",
             "Work zero and start position")


def render_html(sheet: SetupSheet) -> str:
    """One self-contained page without scripts, so that it can be saved and printed as it is."""
    def tag(flag: str) -> str:
        return f' <span class="tag">{escape(flag)}</span>' if flag else ""

    def value(item: Item) -> str:
        body = (f'<span class="missing">{escape(item.missing)}</span>' if item.value is None
                else f"<span>{escape(item.value)}</span>")
        return body + tag(item.flag)

    def fields(items: list[Item]) -> str:
        rows = "".join(
            f"<tr><th>{escape(i.label)}</th><td>{value(i)}"
            + (f' <span class="source">({escape(i.source)})</span>' if i.source and i.value is not None else "")
            + "</td></tr>" for i in items)
        return f'<table class="data fields">{rows}</table>'

    def listing(title: str, entries: list[str]) -> str:
        if not entries:
            return ""
        return f"<h2>{escape(title)}</h2><ul>" + "".join(f"<li>{escape(t)}</li>" for t in entries) + "</ul>"

    rows = []
    for s in sheet.stations:
        number = "none" if s.station is None else str(s.station)
        words = "<br>".join(f"{escape(c.word)} at {escape(c.block)}" for c in s.calls)
        offsets = ", ".join(f"{o:02d}" for o in s.offsets) or "none"
        record = (f"<div>{tag(s.flag)}</div>"
                  + "".join(f'<span class="entry">{escape(i.label)}: {value(i)}</span> ' for i in s.record)
                  if s.record else '<span class="missing">not in the setup record</span>')
        compare = ("".join(f'<div class="warn">{escape(w)}</div>' for w in s.warnings)
                   or "wear offset and spindle direction agree with the record")
        rows.append(f'<tr data-station="{number}"><td class="big">{number}</td><td class="mono calls">{words}</td>'
                    f'<td class="big">{offsets}</td><td>{record}</td><td>{compare}</td>'
                    '<td class="write"></td></tr>')
    if not rows:
        rows = ['<tr><td colspan="6"><span class="missing">no tool call read from the program</span></td></tr>']
    tools = ('<table class="data tools"><thead><tr><th>Station</th><th>Called by</th><th>Wear offset</th>'
             "<th>Setup record</th><th>Program against record</th><th>Set by</th></tr></thead>"
             f'<tbody>{"".join(rows)}</tbody></table>'
             + "<ul>" + "".join(f"<li>{escape(note)}</li>" for note in sheet.tool_notes) + "</ul>")

    order = ["Program", "Part and drawing", "Bar stock", "Guide bushing and collet", "Tools",
             "Work zero and start position"]
    body = "".join(f"<h2>{escape(title)}</h2>{tools}" if title == "Tools" else
                   f'<div class="section"><h2>{escape(title)}</h2>{fields(sheet.sections[title])}</div>'
                   for title in order)
    sign_off = ('<h2>Sign-off at the machine</h2><table class="data signoff">'
                "<tr><th>Check</th><th>By</th><th>Date</th></tr>"
                + "".join(f"<tr><th>{escape(step)}</th><td></td><td></td></tr>" for step in _SIGN_OFF)
                + "</table>")
    program = sheet.program_number or "no O number"
    ident = (f"SwissNC setup sheet · job {sheet.job_id or 'unnamed'} · {program} · SHA-256 {sheet.nc_sha256} · "
             f"made {sheet.made_at}")
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        f"<title>Setup sheet {escape(program)} {escape(sheet.job_id)}</title><style>{_STYLE}</style></head><body>"
        '<p class="screen-only source">To print, press Ctrl+P.</p>'
        f'<table class="sheet"><thead><tr><td><div class="ident">{escape(ident)}</div></td></tr></thead>'
        f"<tbody><tr><td><h1>Setup sheet {escape(program)}</h1>"
        f'<div class="banner {sheet.tone}">{escape(sheet.headline)}</div><p>{escape(sheet.approval)}</p>'
        '<p class="source">Values come from this job and the machine profile saved with it. "Not recorded" and '
        '"unknown" mean neither of them says it. "Unverified" means nobody has confirmed the value on the '
        "machine.</p>"
        + listing("Why it must not run", sheet.failures)
        + listing("Open questions", sheet.questions or ["None listed by the check."])
        + listing("Warnings", sheet.warnings)
        + body
        + listing("Not covered by the check", sheet.not_covered)
        + sign_off
        + "</td></tr></tbody></table></body></html>\n")


def setup_sheet_html(result: JobResult | dict, **details) -> str:
    """The printable sheet for a job; `details` are those of build_setup_sheet."""
    return render_html(build_setup_sheet(result, **details))
