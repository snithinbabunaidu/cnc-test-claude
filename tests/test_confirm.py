"""A person confirms every value a program read, or the verdict is a question."""
import copy
import hashlib
import io
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from swissnc.agents.agents import Critique, ExtractionReview
from swissnc.api.app import create_app
from swissnc.api.jobs import JobStore
from swissnc.bench.generate import make_pdf_case
from swissnc.bench.pdf import write_pdf
from swissnc.bench.screen import measure_screen
from swissnc.checks.confirmation import check_confirmed, dimensions
from swissnc.confirm import apply_review, as_machine_read, confirm_request
from swissnc.drawing_pages import prepare
from swissnc.orchestrator import run_job
from swissnc.pipeline import JobInputs
from swissnc.schemas import RequirementsManifest, Review, Source, Status

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
LINES = ["Ø.200 ±.001", "Ø.300 ±.001", "1.000 ±.001", "1.500 ±.001", "MATERIAL: 440C ANNEALED",
         "STOCK: Ø.375 ±.0005 BAR", "UNITS: INCHES"]
DRAWING = write_pdf([("text", 100, 100 + 60 * i, line, 30) for i, line in enumerate(LINES)], 2200, 1600, (0, 0, 0))


def demo(source=Source.drawing):
    manifest = RequirementsManifest.model_validate_json(
        (EXAMPLES / "simple_step_manifest.json").read_text(encoding="utf-8"))
    for _, _, dim in dimensions(manifest):
        dim.source = source
    return manifest


# --------------------------------------------------------------------------- the rule
def test_typed_requirements_need_no_confirmation():
    assert check_confirmed(demo(Source.user)).status == Status.PASS


@pytest.mark.parametrize("source", [Source.drawing, Source.cad, Source.assumed, Source.reference_nc, Source.confirmed])
def test_values_nobody_vouched_for_are_a_question(source):
    result = check_confirmed(demo(source))  # a "confirmed" mark without a review says nothing about who confirmed
    assert result.status == Status.UNKNOWN
    asked = [f.message for f in result.findings if f.severity == "error"]
    assert len(asked) == 3 and "material" in asked[1] and "missing" in asked[2]


def test_one_open_value_is_named():
    manifest = demo(Source.user)
    manifest.features[1].diameter.source = Source.drawing
    result = check_confirmed(manifest)
    assert result.status == Status.UNKNOWN
    assert "F2 diameter" in result.findings[0].message


def test_the_datum_is_not_asked_for():
    manifest = demo()
    for feature in manifest.features[:2]:  # the face and the first diameter start at Z0
        feature.z_start.plus = feature.z_start.minus = 0.0
    manifest.features[0].z_end.plus = manifest.features[0].z_end.minus = 0.0
    labels = [label for _, label, _ in dimensions(manifest)]
    assert not {"F1 z start", "F1 z end", "F2 z start"} & set(labels) and "F2 z end" in labels
    manifest.features[1].z_start.plus = 0.001  # a tolerance on it is a claim like any other
    manifest.features[0].z_start.confidence = 0.4  # and so is a reader's doubt
    asked = [label for _, label, _ in dimensions(manifest)]
    assert "F2 z start" in asked and "F1 z start" in asked and "F1 z end" not in asked


def test_a_review_must_cover_material_and_completeness():
    manifest = demo(Source.confirmed)
    manifest.review = Review(by="A person", material=True, complete=False)
    assert check_confirmed(manifest).status == Status.UNKNOWN
    manifest.review.complete = True
    assert check_confirmed(manifest).status == Status.PASS


def test_a_model_cannot_claim_a_persons_confirmation():
    claimed = demo(Source.user)
    claimed.features[1].diameter.source = Source.confirmed
    claimed.review = Review(by="the model", material=True, complete=True)
    read = as_machine_read(claimed)
    assert read.review is None
    assert {dim.source for _, _, dim in dimensions(read)} == {Source.drawing}
    assert "review" not in RequirementsManifest.model_json_schema()["properties"]


# --------------------------------------------------------------------------- applying a person's answers
def answers(manifest, change=None, **extra):
    request = confirm_request(manifest, [], [])
    values = {i["key"]: {k: i[k] for k in ("value", "plus", "minus")} for i in request["items"]}
    for item in request["items"]:
        if change and item["label"] in change:
            values[item["key"]].update(change[item["label"]])
    return {"reviewer": "A person", "values": values, "material_confirmed": True, "complete": True} | extra


def test_agreeing_and_correcting_are_recorded_differently():
    manifest = demo()
    result, record = apply_review(manifest, answers(manifest, {"F2 diameter": {"value": 0.21}}), ["abc"])
    sources = {label: dim.source for _, label, dim in dimensions(result)}
    assert sources["F2 diameter"] == Source.user and sources["F3 diameter"] == Source.confirmed
    assert result.features[1].diameter.value == 0.21 and "A person changed 0.2" in result.features[1].diameter.note
    assert [c["label"] for c in record["changes"]] == ["F2 diameter"] and record["open"] == []
    assert result.review.drawings == ["abc"] and check_confirmed(result).status == Status.PASS
    assert manifest.features[1].diameter.value == 0.2 and manifest.review is None  # the original is untouched


def test_values_left_alone_stay_open():
    manifest = demo()
    response = answers(manifest)
    first = next(iter(response["values"]))
    del response["values"][first]
    result, record = apply_review(manifest, response, [])
    assert record["open"] == ["stock diameter"] and check_confirmed(result).status == Status.UNKNOWN


@pytest.mark.parametrize("response, message", [
    ({"reviewer": " ", "values": {}, "complete": True}, "name"),
    ({"reviewer": "A", "values": {"features.9.diameter": {"value": 1, "plus": 0, "minus": 0}}}, "Unknown"),
    ({"reviewer": "A", "values": {"stock_diameter": {"value": 0.375, "plus": -0.001, "minus": 0}}}, "sign"),
], ids=["no-name", "unknown-value", "negative-tolerance"])
def test_answers_that_cannot_be_applied_are_refused(response, message):
    with pytest.raises(ValueError, match=message):
        apply_review(demo(), response, [])


# --------------------------------------------------------------------------- the step inside a job
def run(tmp_path, monkeypatch, machine, manifest, confirm=None, document=DRAWING):
    monkeypatch.setattr("swissnc.orchestrator.load_machine", lambda _: copy.deepcopy(machine))
    (tmp_path / "drawing.pdf").write_bytes(document)
    (tmp_path / "manifest.json").write_text(manifest.model_dump_json(), encoding="utf-8")
    result = run_job(JobInputs(tmp_path / "job", [tmp_path / "drawing.pdf", tmp_path / "manifest.json"],
                               options={"provider": "manual"}), lambda _: None, lambda _: {}, confirm)
    assert result.error is None, result.summary
    return result


def test_a_correction_flows_into_the_program(tmp_path, monkeypatch, verified_machine, confirm_all):
    manifest = demo()
    manifest.features[2].diameter.value = 0.31  # misread
    seen = {}

    def correct(request):
        seen.update(request)
        response = confirm_all(request)
        key = next(i["key"] for i in request["items"] if i["label"] == "F3 diameter")
        response["values"][key]["value"] = 0.3
        return response

    result = run(tmp_path, monkeypatch, verified_machine, manifest, correct)
    assert result.verification.verdict == "GO", result.verification.verdict_reasons
    assert result.manifest.features[2].diameter.value == 0.3
    assert "X0.3000" in result.nc_text and "X0.3100" not in result.nc_text
    assert result.confirmation["changes"][0]["to"]["value"] == 0.3
    # the screen was told what looks wrong, and where the right numbers are printed
    assert any("0.31 is not printed" in warning for warning in seen["warnings"])
    printed = {number["value"] for page in seen["pages"] for number in page["numbers"]}
    assert 0.2 in printed and 0.31 not in printed  # the screen can mark F2's diameter, but not the misread one
    assert (tmp_path / "job" / "artifacts" / seen["pages"][0]["image"]).is_file()


@pytest.mark.parametrize("response", [None, {"skip": True}], ids=["no-answer", "skip"])
def test_skipping_the_check_ends_in_a_question(tmp_path, monkeypatch, verified_machine, response):
    result = run(tmp_path, monkeypatch, verified_machine, demo(), lambda request: response)
    assert result.verification.verdict == "QUESTION" and result.confirmation is None
    assert any("Confirm" in reason for reason in result.verification.verdict_reasons)


def test_a_half_finished_check_ends_in_a_question(tmp_path, monkeypatch, verified_machine, confirm_all):
    def half(request):
        response = confirm_all(request)
        response["values"] = dict(list(response["values"].items())[:3])
        return response

    result = run(tmp_path, monkeypatch, verified_machine, demo(), half)
    assert result.verification.verdict == "QUESTION"
    assert result.verification.by_id("dimensions_confirmed").status == Status.UNKNOWN


def test_typed_requirements_do_not_stop_the_job(tmp_path, monkeypatch, verified_machine):
    asked = []
    result = run(tmp_path, monkeypatch, verified_machine, demo(Source.user), asked.append)
    assert asked == [] and result.verification.verdict == "GO", result.verification.verdict_reasons


@pytest.mark.parametrize("same_drawing", [True, False], ids=["same", "another"])
def test_confirmations_only_hold_for_the_drawing_they_were_made_on(tmp_path, monkeypatch, verified_machine,
                                                                   same_drawing):
    manifest = demo(Source.confirmed)
    checked = hashlib.sha256(DRAWING if same_drawing else b"revision A").hexdigest()
    manifest.review = Review(by="A person", drawings=[checked], material=True, complete=True)
    asked = []
    result = run(tmp_path, monkeypatch, verified_machine, manifest, asked.append)
    assert bool(asked) != same_drawing
    assert result.verification.verdict == ("GO" if same_drawing else "QUESTION")


def test_a_models_reading_always_reaches_a_person(tmp_path, monkeypatch, verified_machine):
    claimed = demo(Source.user)
    claimed.review = Review(by="the model", material=True, complete=True)
    monkeypatch.setattr("swissnc.orchestrator.load_machine", lambda _: copy.deepcopy(verified_machine))
    monkeypatch.setattr("swissnc.orchestrator.extract_requirements", lambda *a, **k: claimed)
    monkeypatch.setattr("swissnc.orchestrator.review_extraction",
                        lambda *a: ExtractionReview(consistent=True, summary="agrees"))
    monkeypatch.setattr("swissnc.orchestrator.critique_program",
                        lambda *a: Critique(ready_for_human_simulation_review=True))
    (tmp_path / "drawing.pdf").write_bytes(DRAWING)
    asked = []
    result = run_job(JobInputs(tmp_path / "job", [tmp_path / "drawing.pdf"], options={"provider": "ollama"}),
                     lambda _: None, lambda _: {}, asked.append)
    assert result.error is None, result.summary
    assert asked and all(item["open"] for item in asked[0]["items"])
    assert result.verification.by_id("drawing_review").status == Status.PASS  # a second model agreeing is not enough
    assert result.verification.verdict == "QUESTION"


# --------------------------------------------------------------------------- pages and marks
def overlaps(a, b):
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def test_every_printed_dimension_is_marked_where_it_is(tmp_path):
    """Generated drawings know where each dimension was written."""
    for seed in range(400, 430):
        document, part, _ = make_pdf_case(seed)
        path = tmp_path / f"{seed}.pdf"
        path.write_bytes(document)
        page = prepare([path], tmp_path / str(seed))[0]
        for dim in part.dimensions:
            written = {round(v, 6) for v in (dim.nominal, dim.nominal + dim.plus, dim.nominal - dim.minus)}
            assert any(round(n["value"], 6) in written and overlaps(n["box"], dim.box) for n in page["numbers"]), (
                seed, dim.text)


def test_a_pair_of_limits_also_marks_its_middle_value(tmp_path):
    (tmp_path / "limits.pdf").write_bytes(
        write_pdf([("text", 100, 100, "Ø.1097 / .1087", 30)], 2200, 1600, (0, 0, 0)))
    numbers = prepare([tmp_path / "limits.pdf"], tmp_path / "pages")[0]["numbers"]
    assert [(n["value"], n.get("pair", False)) for n in numbers] == [(0.1097, False), (0.1092, True), (0.1087, False)]
    first, middle, last = (n["box"] for n in numbers)
    assert middle[0] == first[0] and middle[2] == last[2]


def test_two_callouts_that_touch_are_read_apart(tmp_path):
    (tmp_path / "touching.pdf").write_bytes(
        write_pdf([("text", 100, 100, "+.000/-.002.025 X 45°", 30)], 2200, 1600, (0, 0, 0)))
    numbers = prepare([tmp_path / "touching.pdf"], tmp_path / "pages")[0]["numbers"]
    assert [n["value"] for n in numbers] == [0.0, 0.002, 0.025, 45.0]


def test_the_screen_measurement_counts_values_and_marks(tmp_path):
    report = measure_screen(3, 1, tmp_path)
    assert report["located"] == report["printed"] > 0
    assert 0 < report["marked"] <= report["values"] and report["per_drawing"]["least"] > 0


def test_scans_and_images_are_shown_without_marks(tmp_path):
    Image.new("RGB", (4000, 3000), "white").save(tmp_path / "photo.jpg")
    (tmp_path / "broken.png").write_bytes(b"not a picture")
    messages = []
    pages = prepare([tmp_path / "photo.jpg", tmp_path / "broken.png"], tmp_path / "pages", messages.append)
    assert [(p["file"], p["numbers"], max(p["width"], p["height"])) for p in pages] == [("photo.jpg", [], 2400)]
    assert "broken.png" in messages[0]


# --------------------------------------------------------------------------- through the web API
def wait_for(job, status):
    deadline = time.monotonic() + 30
    while job.status != status:
        assert job.status != "failed" and time.monotonic() < deadline, (job.status, job.error)
        time.sleep(0.02)


def test_confirming_through_the_api(tmp_path, monkeypatch, verified_machine, confirm_all):
    monkeypatch.setattr("swissnc.orchestrator.load_machine", lambda _: copy.deepcopy(verified_machine))
    store = JobStore(tmp_path / "jobs")
    job = store.create("", "star_sv32jii_fanuc18itb", "generate", options={"provider": "manual"})
    (job.dir / "inputs" / "drawing.pdf").write_bytes(DRAWING)
    (job.dir / "inputs" / "manifest.json").write_text(demo().model_dump_json(), encoding="utf-8")
    job.files = [job.dir / "inputs" / "drawing.pdf", job.dir / "inputs" / "manifest.json"]
    with TestClient(create_app(store)) as client:
        store.start(job)
        wait_for(job, "waiting_for_confirmation")
        request = client.get(f"/api/jobs/{job.id}").json()["confirm_request"]
        page = client.get(f"/api/jobs/{job.id}/pages/{request['pages'][0]['image']}")
        assert page.status_code == 200 and page.content.startswith(b"\x89PNG")
        assert client.get(f"/api/jobs/{job.id}/pages/manifest.json").status_code == 404
        another = client.post("/api/jobs", files=[("files", ("a.nc", b"%\nM30\n%", "text/plain"))])
        assert another.status_code == 409
        url = f"/api/jobs/{job.id}/confirm"
        response = confirm_all(request)
        assert client.post(url, json=response | {"reviewer": ""}).status_code == 409
        assert client.post(url, json=response | {"values": {"nonsense": {"value": 1, "plus": 0, "minus": 0}}}
                           ).status_code == 409
        key = next(iter(response["values"]))
        negative = {key: {"value": 0.375, "plus": -1, "minus": 0}}
        assert client.post(url, json=response | {"values": negative}).status_code == 422
        assert client.post(url, json=response, headers={"Origin": "https://evil.example"}).status_code == 403
        assert job.status == "waiting_for_confirmation"
        assert client.post(url, json=response).status_code == 200
        wait_for(job, "done")
        assert client.post(url, json=response).status_code == 409
        finished = client.get(f"/api/jobs/{job.id}").json()
        assert finished["confirm_request"] is None
        assert finished["result"]["verification"]["verdict"] == "GO"
        assert finished["result"]["confirmation"]["reviewer"] == "Test machinist"
        bundle = zipfile.ZipFile(io.BytesIO(client.get(f"/api/jobs/{job.id}/bundle").content))
        assert {"artifacts/confirmation.json", "artifacts/drawing-page-1.png"} <= set(bundle.namelist())
