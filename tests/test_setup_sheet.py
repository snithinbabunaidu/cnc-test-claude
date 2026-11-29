"""The setup sheet says what the program and the job say, and says so where they say nothing."""
import copy
import hashlib
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from swissnc.api.app import create_app
from swissnc.api.jobs import JobStore
from swissnc.api.review import approve
from swissnc.orchestrator import run_job
from swissnc.pipeline import JobInputs
from swissnc.schemas import JobResult
from swissnc.setup_sheet import build_setup_sheet, render_html

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "simple_step_manifest.json"
FRIEND = ROOT / "examples" / "o3201_friend.nc"
BASE = Path(__file__).parent / "fixtures" / "simple_step_base.nc"
ACK = ["drawing", "simulation", "setup", "evaluation_only"]

# several stations, an offset cancel, a station that never cuts, one the setup lacks and a call after the end
SEVERAL_TOOLS = """%
O0042;
(T900 IN A COMMENT IS NOT A TOOL CALL)
N0010 G20 G18 G40 G80 G99;
N0020 G00 X0.8000 Z-0.2500;
N0030 T100;
N0040 G00 X0.5000 Z-0.2500 T01;
N0050 G97 S2000 M03;
N0060 M25;
N0070 G01 X0.4500 F0.002;
N0080 T200;
N0090 G00 X0.5000 T02;
N0100 G01 X0.4600 F0.002;
N0110 G00 X0.6000 T00;
N0120 T300;
N0130 T100;
N0140 G00 X0.7000 T03;
N0150 M30;
N0160 T400;
%
"""


def run(job_dir, files, mode="generate"):
    job_dir.mkdir(parents=True, exist_ok=True)
    return run_job(JobInputs(job_dir, files, mode=mode, options={"provider": "manual"}), lambda _: None, lambda _: {})


def audit(job_dir, nc, manifest=DEMO):
    job_dir.mkdir(parents=True, exist_ok=True)
    path = job_dir / "program.nc"
    path.write_bytes(nc.encode("utf-8"))
    files = [path] + ([manifest] if manifest else [])
    return run(job_dir, files, mode="audit"), files


def section(sheet, name):
    return {item.label: item for item in sheet.sections[name]}


def program_t_words(nc):
    """Every T word of a program, found without swissnc's own parser."""
    return [word for line in nc.splitlines() for word in re.findall(r"T\d+", re.sub(r"\([^)]*\)", "", line))]


def star_offsets(words):
    """Station -> wear offsets, by the Star rule: T100 to T900 pick a station, T01 to T09 offset the picked one."""
    station, found = None, {}
    for word in words:
        number = int(word[1:])
        if number >= 100:
            station, offset = divmod(number, 100)
        else:
            offset = number
        applied = found.setdefault(station, [])
        if offset and offset not in applied:
            applied.append(offset)
    return found


# --------------------------------------------------------------------------- the tool list
@pytest.mark.parametrize("program", ["generated", "supplied", "several tools"])
def test_tool_list_matches_the_tool_calls_in_the_program(tmp_path, program):
    if program == "generated":
        result, files, mode = run(tmp_path / "job", [DEMO]), [DEMO], "generate"
    else:
        nc = FRIEND.read_text(encoding="utf-8") if program == "supplied" else SEVERAL_TOOLS
        (result, files), mode = audit(tmp_path / "job", nc), "audit"
    assert result.error is None
    words = program_t_words(result.nc_text)
    assert words

    sheet = build_setup_sheet(result, mode=mode, files=files)
    unread = [entry.split()[-1] for entry in sheet.unread_tool_words]
    assert [call.word for call in sheet.tool_calls] + unread == words  # unread ones only follow the program end
    for call in sheet.tool_calls:
        line = result.nc_text.splitlines()[call.line - 1]
        assert line.startswith(call.block) and call.word in line
    read = words[:len(words) - len(unread)]
    assert {s.station: s.offsets for s in sheet.stations} == star_offsets(read)

    rows = dict(re.findall(r'<tr data-station="(\w+)">(.*?)</tr>', render_html(sheet), re.S))
    assert set(rows) == {str(station) for station in star_offsets(read)}
    for station, offsets in star_offsets(read).items():
        number, offset_cell = re.findall(r'<td class="big">(.*?)</td>', rows[str(station)])
        assert number == str(station)
        assert offset_cell == (", ".join(f"{o:02d}" for o in offsets) or "none")
        called = [c.word for c in sheet.tool_calls if c.station == station]
        assert re.findall(r"(T\d+) at ", rows[str(station)]) == called


def test_tools_that_differ_from_the_setup_record_are_flagged(tmp_path):
    result, files = audit(tmp_path / "job", SEVERAL_TOOLS)
    sheet = build_setup_sheet(result, mode="audit", files=files)
    stations = {s.station: s for s in sheet.stations}
    one, two, three = (" ".join(stations[n].warnings) for n in (1, 2, 3))
    assert "Applies wear offset 03. The setup record assigns 01." in one
    assert stations[2].record == [] and "Not in the setup record" in two
    assert "Called, but makes no cutting move." in three
    assert sheet.unread_tool_words == ["N0160 T400"]
    assert any("N0160 T400" in note for note in sheet.tool_notes)

    cut_bare = SEVERAL_TOOLS.replace("N0040 G00 X0.5000 Z-0.2500 T01;", "N0040 G00 X0.5000 Z-0.2500;")
    result, files = audit(tmp_path / "bare", cut_bare)
    sheet = build_setup_sheet(result, mode="audit", files=files)
    assert "Cuts with no wear offset applied. The setup record assigns 01." in sheet.stations[0].warnings


def test_a_t_word_on_a_cycle_line_is_listed_as_unread(tmp_path):
    nc = BASE.read_text(encoding="utf-8").replace("N0080 M25;", "N0080 M25 T01 T05;")
    result, files = audit(tmp_path / "job", nc)
    sheet = build_setup_sheet(result, mode="audit", files=files)
    assert sheet.unread_tool_words == ["N0080 T05"]  # the check reads one T word on a line
    assert any("did not read these T words" in w and "N0080 T05" in w for w in sheet.warnings)  # at the top too
    friend = FRIEND.read_text(encoding="utf-8").replace("N0260 G70 P0130 Q0250;", "N0260 G70 P0130 Q0250 T0202;")
    result, files = audit(tmp_path / "cycle", friend)
    assert build_setup_sheet(result, mode="audit", files=files).unread_tool_words == ["N0260 T0202"]


# --------------------------------------------------------------------------- values and their absence
def test_sheet_identifies_program_part_and_bar(tmp_path):
    manifest = json.loads(DEMO.read_text(encoding="utf-8"))
    manifest.update(drawing_ref="D-1042", revision="C")
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    drawing = ROOT / "examples" / "simple_step_drawing.png"
    result = run(tmp_path / "job", [path, drawing])
    cad = tmp_path / "part.dxf"  # only its name and checksum go on the sheet
    cad.write_text("0\nEOF\n", encoding="utf-8")
    sheet = build_setup_sheet(result, mode="generate", files=[path, drawing, cad], job_id="job-1")

    checksum = hashlib.sha256(result.nc_text.encode("utf-8")).hexdigest()
    assert sheet.nc_sha256 == checksum == result.verification.nc_sha256
    program, part, bar = (section(sheet, n) for n in ("Program", "Part and drawing", "Bar stock"))
    assert program["SHA-256 checksum"].value == checksum
    assert program["Program number"].value == "O3301"
    assert part["Drawing number"].value == "D-1042" and part["Revision"].value == "C"
    drawings = {i.value: i.source for i in sheet.sections["Part and drawing"] if i.label == "Drawing file"}
    assert drawings == {p.name: f"SHA-256 {hashlib.sha256(p.read_bytes()).hexdigest()}" for p in (drawing, cad)}
    assert bar["Material"].value == "440C" and bar["Condition"].value == "annealed"
    assert bar["Bar diameter"].value == "0.3750 in +0.0005 / -0.0005"
    assert bar["Largest bar the check allowed for"].value == "0.3755 in"
    page = render_html(sheet)
    for text in (checksum, "D-1042", "job-1", "0.3750 in", "QUESTION"):
        assert text in page
    saved = (tmp_path / "job" / "artifacts" / "setup_sheet.html").read_text(encoding="utf-8")
    assert checksum in saved and "D-1042" in saved


def test_what_nobody_recorded_or_confirmed_is_printed_as_such(tmp_path):
    result = run(tmp_path / "job", [DEMO])
    sheet = build_setup_sheet(result, mode="generate", files=[DEMO])
    part, holding, zero = (section(sheet, n) for n in
                           ("Part and drawing", "Guide bushing and collet", "Work zero and start position"))
    assert part["Drawing number"].value is None and part["Revision"].value is None
    assert part["Drawing file"].value is None
    assert holding["Collet size"].value is None
    assert holding["Guide bushing size"].value is None
    assert zero["Where Z0 is on the machine"].value is None
    from_profile = [item for items in sheet.sections.values() for item in items
                    if item.value is not None and item.source.startswith(("machine profile", "setup record"))]
    assert from_profile and all(item.flag == "unverified" for item in from_profile)
    assert [s.flag for s in sheet.stations] == ["unverified"]
    assert any(note.endswith("as the machine profile says (unverified).") for note in sheet.tool_notes)
    record = {i.label: i.value for i in sheet.stations[0].record}
    assert record["Insert part number"] is None and record["Holder part number"] is None
    assert part["Part"].flag == ""  # a person typed these requirements
    assert sheet.headline.startswith("QUESTION")
    assert any("machine profile" in question for question in sheet.questions)
    page = render_html(sheet)
    assert "not recorded in the machine profile" in page and '<span class="tag">unverified</span>' in page

    # the start position is the one the check says it assumed
    assert zero["Assumed start position"].value == "X0.8000 Z-0.2500"
    assert any("initial position X0.8 Z-0.25" in a for a in result.verification.by_id("positions").assumptions)


def test_recorded_details_come_from_the_profile_saved_with_the_job(tmp_path, monkeypatch, verified_machine):
    setup = verified_machine["setups"]["default"]
    setup["collet_size"] = "test collet entry"
    setup["guide_bushing_type"] = "test bushing entry"  # its size stays unrecorded
    setup["reference_position_work_coords"] = {"x_dia": 0.9, "z": -0.3}
    setup["tools"][0].update(insert_part_number="test insert entry", coating="test coating entry")
    monkeypatch.setattr("swissnc.orchestrator.load_machine", lambda _: copy.deepcopy(verified_machine))
    result = run(tmp_path / "job", [DEMO])
    sheet = build_setup_sheet(result, mode="generate", files=[DEMO])  # the shipped profile has none of these

    holding = section(sheet, "Guide bushing and collet")
    assert holding["Collet size"].value == "test collet entry"
    assert holding["Guide bushing type"].value == "test bushing entry"
    assert holding["Guide bushing size"].value is None
    assert section(sheet, "Work zero and start position")["Assumed start position"].value == "X0.9000 Z-0.3000"
    record = {i.label: i.value for i in sheet.stations[0].record}
    assert record["Insert part number"] == "test insert entry" and record["Holder part number"] is None
    assert record["Coating"] == "test coating entry"
    assert '<span class="tag">unverified</span>' not in render_html(sheet)


def test_audit_without_requirements_prints_unknowns_not_guesses(tmp_path):
    result = run(tmp_path / "job", [FRIEND], mode="audit")
    sheet = build_setup_sheet(result, mode="audit", files=[FRIEND])
    part, bar, zero, program = (section(sheet, n) for n in
                                ("Part and drawing", "Bar stock", "Work zero and start position", "Program"))
    assert part["Part"].value is None and part["Requirements"].value is None
    assert part["Part"].flag == ""  # nothing to confirm where nothing is said
    assert bar["Material"].value is None and bar["Condition"].value is None
    assert bar["Bar diameter"].flag == "unverified" and "requirements give no bar size" in bar["Bar diameter"].source
    assert zero["Assumed start position"].value is None
    assert "audited" in zero["Assumed start position"].missing
    assert not any("initial position" in a for a in result.verification.by_id("positions").assumptions)
    assert zero["Position after G28"].value == "X0.8000 Z-0.2500"
    uploaded = program["Uploaded file, SHA-256"]
    assert uploaded.value == hashlib.sha256(FRIEND.read_bytes()).hexdigest()
    assert "NOT the same" not in uploaded.source
    assert sheet.headline.startswith("NO-GO") and sheet.failures
    assert any(warning.startswith("T0101 is not written the Star way") for warning in sheet.stations[0].warnings)


def test_values_a_program_read_stay_marked_until_a_person_confirms_them(tmp_path, confirm_all):
    manifest = json.loads(DEMO.read_text(encoding="utf-8"))
    manifest.update(revision="C")
    for feature in [manifest] + manifest["features"]:
        for dim in feature.values():
            if isinstance(dim, dict) and "source" in dim:
                dim["source"] = "drawing"
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    unconfirmed = build_setup_sheet(run(tmp_path / "open", [path]), mode="generate", files=[path])
    part, bar = section(unconfirmed, "Part and drawing"), section(unconfirmed, "Bar stock")
    for item in (part["Revision"], part["Overall length"], bar["Material"], bar["Bar diameter"]):
        assert item.flag == "not confirmed", item.label

    job = tmp_path / "confirmed"
    job.mkdir()
    result = run_job(JobInputs(job, [path], options={"provider": "manual"}), lambda _: None, lambda _: {}, confirm_all)
    confirmed = build_setup_sheet(result, mode="generate", files=[path])
    part, bar = section(confirmed, "Part and drawing"), section(confirmed, "Bar stock")
    for item in (part["Overall length"], bar["Material"], bar["Bar diameter"]):
        assert item.flag == "" and "Test machinist" in item.source, item.label
    assert part["Revision"].flag == "not confirmed"  # the confirm screen does not show the revision


def test_text_from_the_job_cannot_become_markup(tmp_path):
    manifest = json.loads(DEMO.read_text(encoding="utf-8"))
    manifest.update(part_name="<script>alert(1)</script>", revision='"><img src=x>')
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    result = run(tmp_path / "job", [path])
    page = render_html(build_setup_sheet(result, mode="generate", files=[path]))
    assert "<script" not in page and "<img" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page


# --------------------------------------------------------------------------- sheets that must say stop
@pytest.fixture
def go_result(tmp_path, monkeypatch, verified_machine):
    monkeypatch.setattr("swissnc.orchestrator.load_machine", lambda _: copy.deepcopy(verified_machine))
    result = run(tmp_path / "go", [DEMO])
    assert result.verification.verdict == "GO", result.summary
    return result


@pytest.mark.parametrize("change", [
    lambda r: setattr(r, "nc_text", r.nc_text + "(CHANGED)\n"),
    lambda r: setattr(r.manifest, "material", "other"),
    lambda r: r.machine_snapshot["setups"]["default"].update(stock_front_z=-0.05),
    lambda r: setattr(r.verification, "setup_id", "another"),
    lambda r: setattr(r, "verification", None),
])
def test_a_check_of_something_else_does_not_count(go_result, change):
    assert build_setup_sheet(go_result, mode="generate").headline.startswith("GO")
    change(go_result)
    sheet = build_setup_sheet(go_result, mode="generate")
    assert sheet.headline.startswith("NOT CHECKED") and sheet.tone == "stop"
    assert section(sheet, "Program")["Checked by"].value is None
    assert any("No saved check matches" in question for question in sheet.questions)


def test_planned_bar_end_that_differs_from_the_checked_one_is_pointed_out(go_result):
    assert not build_setup_sheet(go_result, mode="generate").warnings
    go_result.plan.stock_protrusion_front = 0.05
    assert "planned for 0.0500 in" in build_setup_sheet(go_result, mode="generate").warnings[0]


def test_job_that_stops_after_writing_a_program_gets_a_sheet_that_says_stop(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("check crashed")
    monkeypatch.setattr("swissnc.orchestrator.verify_program", broken)
    result = run(tmp_path / "job", [DEMO])
    assert result.error and result.nc_text
    page = (tmp_path / "job" / "artifacts" / "setup_sheet.html").read_text(encoding="utf-8")
    assert "JOB FAILED. Do not run this program." in page and "check crashed" in page


def test_no_program_means_no_sheet():
    with pytest.raises(ValueError, match="no NC program"):
        build_setup_sheet(JobResult(), mode="generate")


# --------------------------------------------------------------------------- the app
def test_app_opens_and_saves_the_sheet_and_shows_the_approval_only_while_it_holds(tmp_path, go_result):
    store = JobStore(tmp_path / "jobs")
    job = store.create("", "star_sv32jii_fanuc18itb", "generate")
    url = f"/api/jobs/{job.id}/setup-sheet"
    with TestClient(create_app(store)) as client:
        assert client.get(url).status_code == 409  # not finished
        store._finish(job, go_result)
        opened = client.get(url)
        assert opened.status_code == 200 and opened.headers["content-type"].startswith("text/html")
        assert opened.headers["content-disposition"].startswith("inline;")
        assert "default-src 'none'" in opened.headers["content-security-policy"]
        assert go_result.verification.nc_sha256 in opened.text and "NOT APPROVED" in opened.text
        saved = client.get(url + "?download=true")
        assert saved.headers["content-disposition"] == f'attachment; filename="SwissNC-{job.id}-setup-sheet.html"'

        job.result["approval"] = approve(job.result, "Test machinist", go_result.verification.nc_sha256, ACK)
        approved = client.get(url).text
        assert "Approved after review" in approved and "Test machinist" in approved
        exported = client.get(f"/api/jobs/{job.id}/nc").content  # the file the sheet's checksum is for
        assert hashlib.sha256(exported).hexdigest() == go_result.verification.nc_sha256
        job.result["summary"] += " (changed)"
        stale = client.get(url).text
        assert "NOT APPROVED" in stale and "does not match this result" in stale

        empty = store.create("", "star_sv32jii_fanuc18itb", "generate")
        store._finish(empty, JobResult(error="stopped early"))
        assert client.get(f"/api/jobs/{empty.id}/setup-sheet").status_code == 404
        assert client.get("/api/jobs/no-such-job/setup-sheet").status_code == 404
