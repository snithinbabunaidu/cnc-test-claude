"""Model-free checks on the requirements: one possible part, and numbers that are on the drawing."""
import copy
import io
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from PIL import Image

from swissnc.bench.generate import generate
from swissnc.bench.misreads import measure
from swissnc.bench.pdf import write_pdf
from swissnc.checks.drawing_text import check_drawing_text, parse_drawing_text, pdf_text
from swissnc.checks.geometry import check_geometry
from swissnc.orchestrator import run_job
from swissnc.partmodel import PartModel
from swissnc.pipeline import JobInputs
from swissnc.schemas import Dim, Feature, FeatureKind, RequirementsManifest, Source, Status
from swissnc.verify import TEXT_ONLY, UNCONFIRMED

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
LINES = ["Ø.200 ±.001", "Ø.300 ±.001", "1.000 ±.001", "1.500 ±.001", "MATERIAL: 440C ANNEALED",
         "STOCK: Ø.375 ±.0005 BAR", "UNITS: INCHES"]
TEXT = "\n".join(LINES)


def demo(source=Source.drawing):
    manifest = RequirementsManifest.model_validate_json(
        (EXAMPLES / "simple_step_manifest.json").read_text(encoding="utf-8"))
    for dim in [manifest.stock_diameter, manifest.overall_length] + [
            d for f in manifest.features for d in (f.z_start, f.z_end, f.diameter) if d is not None]:
        dim.source = source
    return manifest


# --------------------------------------------------------------------------- one possible part
@pytest.mark.parametrize("name", ["simple_step_manifest.json", "o3201_manifest.json"])
def test_example_requirements_describe_one_part(name):
    manifest = RequirementsManifest.model_validate_json((EXAMPLES / name).read_text(encoding="utf-8"))
    assert check_geometry(manifest).status == Status.PASS, check_geometry(manifest).findings


def edit(change):
    manifest = demo()
    change({f.id: f for f in manifest.features}, manifest)
    return check_geometry(manifest)


@pytest.mark.parametrize("change", [
    lambda f, m: setattr(f["F3"].z_start, "value", 0.9),                      # two stretches overlap
    lambda f, m: setattr(f["F2"].diameter, "value", 0.45),                    # thicker than the bar
    lambda f, m: setattr(f["F3"].z_end, "value", 0.8),                        # ends before it starts
    lambda f, m: setattr(m.overall_length, "value", 1.2),                     # runs past the overall length
    lambda f, m: setattr(f["F2"].diameter, "plus", -0.001),                   # negative tolerance
], ids=["overlap", "thicker-than-bar", "ends-before-start", "past-overall", "negative-tolerance"])
def test_contradictions_fail(change):
    assert edit(change).status == Status.FAIL


@pytest.mark.parametrize("change", [
    lambda f, m: setattr(f["F3"].z_start, "value", 1.1),                      # gap between stretches
    lambda f, m: setattr(f["F2"].z_start, "value", 0.1),                      # nothing at the front face
    lambda f, m: setattr(m.overall_length, "value", 1.8),                     # nothing before the end
    lambda f, m: setattr(f["F3"], "diameter", None),                          # a diameter missing
], ids=["gap", "no-front", "short", "no-diameter"])
def test_missing_information_is_a_question(change):
    assert edit(change).status == Status.UNKNOWN


# --------------------------------------------------------------------------- the drawing's text
def test_correct_numbers_pass():
    result = check_drawing_text(demo(), TEXT)
    assert result.status == Status.PASS, result.findings


@pytest.mark.parametrize("change, expected", [
    (lambda f, m: setattr(f["F3"].diameter, "value", 0.31), "diameter 0.31 is not printed"),
    (lambda f, m: setattr(f["F2"].diameter, "plus", 0.01), "not with tolerance"),
    (lambda f, m: (setattr(f["F2"].z_end, "value", 1.1), setattr(f["F3"].z_start, "value", 1.1)), "position 1.1"),
    (lambda f, m: setattr(m, "material", "303"), "material"),
    (lambda f, m: setattr(m.stock_diameter, "value", 0.5), "stock diameter 0.5"),
], ids=["diameter", "tolerance", "position", "material", "stock"])
def test_a_wrong_machine_read_number_becomes_a_question(change, expected):
    manifest = demo()
    change({f.id: f for f in manifest.features}, manifest)
    result = check_drawing_text(manifest, TEXT)
    assert result.status == Status.UNKNOWN
    assert any(expected in f.message for f in result.findings), [f.message for f in result.findings]


def test_a_value_a_person_typed_is_only_warned_about():
    manifest = demo(Source.user)
    manifest.features[2].diameter.value = 0.31
    assert check_drawing_text(manifest, TEXT).status == Status.WARN


def test_a_printed_dimension_nobody_used_is_reported():
    manifest = demo()
    result = check_drawing_text(manifest, TEXT + "\nØ.150\n.750")
    assert {"Ø.150" in f.message or ".750" in f.message for f in result.findings} == {True}
    assert len(result.findings) == 2


def test_tolerance_styles_and_general_tolerance_are_read():
    parsed = parse_drawing_text("Ø.2069 / .2059\nØ.250 +.000/-.002\nØ.300\n(1.500)\n.XXX ±.005\n"
                                "DWG NO: SN-30312 REV A\n2 PLACES\n.050 X 45°", "in")
    assert [(round(p.low, 4), round(p.high, 4)) for p in parsed.diameters] == [
        (0.2059, 0.2069), (0.248, 0.25), (0.295, 0.305)]
    assert [(p.nominal, p.reference) for p in parsed.lengths] == [(1.5, True)]
    assert [p.nominal for p in parsed.chamfers] == [0.05]


def test_material_inside_another_number_does_not_count():
    manifest = demo()
    manifest.material = "303"
    result = check_drawing_text(manifest, TEXT + "\nDWG NO: SN-30345")
    assert any("material" in f.message for f in result.findings)


def test_angles_are_not_read_as_lengths():
    parsed = parse_drawing_text("30°\n7.5 °\n45 ±1°\n12.0", "mm")
    assert [p.nominal for p in parsed.lengths] == [12.0]


def with_back_chamfer(start, end_diameter):
    manifest = demo()
    last = manifest.features[2]
    chamfer = Feature(id="F4", kind=FeatureKind.chamfer, z_start=Dim(value=start), z_end=Dim(value=1.5),
                      diameter=Dim(value=0.3), diameter_end=Dim(value=end_diameter))
    last.z_end = Dim(value=start)
    manifest.features.append(chamfer)
    return check_drawing_text(manifest, TEXT + "\n.050 X 45°")


def test_a_chamfer_at_the_far_end_follows_from_its_size():
    result = with_back_chamfer(1.45, 0.2)
    assert result.status == Status.PASS, [f.message for f in result.findings]


@pytest.mark.parametrize("start, end_diameter", [(1.43, 0.2), (1.45, 0.22)], ids=["position", "diameter"])
def test_a_wrong_chamfer_is_still_noticed(start, end_diameter):
    assert with_back_chamfer(start, end_diameter).status == Status.UNKNOWN


# --------------------------------------------------------------------------- a whole job with a PDF drawing
def pdf(lines):
    return write_pdf([("text", 100, 100 + 60 * i, line, 30) for i, line in enumerate(lines)], 2200, 1600, (0, 0, 0))


def pdf_with_picture(lines, share):
    """A drawing PDF with a raster picture over that share of the page, as a scan or a logo would be."""
    document = pdfium.PdfDocument(pdf(lines))
    page = document[0]
    width, height = page.get_size()
    jpeg = io.BytesIO()
    Image.new("L", (8, 8), 255).save(jpeg, "JPEG")
    picture = pdfium.PdfImage.new(document)
    picture.load_jpeg(jpeg, inline=True)
    picture.set_matrix(pdfium.PdfMatrix().scale(width, height * share))
    page.insert_obj(picture)
    page.gen_content()
    saved = io.BytesIO()
    document.save(saved)
    return saved.getvalue()


@pytest.mark.parametrize("share, read", [(0.1, True), (1.0, False)], ids=["logo", "scan"])
def test_text_on_a_scanned_page_is_not_relied_on(tmp_path, share, read):
    (tmp_path / "drawing.pdf").write_bytes(pdf_with_picture(LINES, share))
    assert ("MATERIAL" in pdf_text(tmp_path / "drawing.pdf")) == read


def run(tmp_path, monkeypatch, machine, manifest, document, extra=(), confirm=None):
    monkeypatch.setattr("swissnc.orchestrator.load_machine", lambda _: copy.deepcopy(machine))
    (tmp_path / "drawing.pdf").write_bytes(document)
    (tmp_path / "manifest.json").write_text(manifest.model_dump_json(), encoding="utf-8")
    files = [tmp_path / "drawing.pdf", tmp_path / "manifest.json", *extra]
    result = run_job(JobInputs(tmp_path / "job", files, options={"provider": "manual"}), lambda _: None, lambda _: {},
                     confirm)
    assert result.error is None, result.summary
    return result


def job(*args, **kwargs):
    return run(*args, **kwargs).verification


def test_a_job_with_matching_drawing_text_can_go_once_confirmed(tmp_path, monkeypatch, verified_machine, confirm_all):
    report = job(tmp_path, monkeypatch, verified_machine, demo(), pdf(LINES), confirm=confirm_all)
    assert report.verdict == "GO", report.verdict_reasons
    assert report.by_id("drawing_text").status == Status.PASS
    assert report.not_covered[0].startswith("Dimensions rest on one person and the PDF's text")


def test_matching_drawing_text_alone_is_not_enough_for_go(tmp_path, monkeypatch, verified_machine):
    report = job(tmp_path, monkeypatch, verified_machine, demo(), pdf(LINES))
    assert report.by_id("drawing_text").status == Status.PASS
    assert report.verdict == "QUESTION", report.verdict_reasons
    assert TEXT_ONLY in report.not_covered


def test_a_misread_diameter_that_is_not_on_the_drawing_stops_the_job(tmp_path, monkeypatch, verified_machine):
    manifest = demo()
    manifest.features[2].diameter.value = 0.31  # the program is generated from, and matches, the wrong number
    report = job(tmp_path, monkeypatch, verified_machine, manifest, pdf(LINES))
    assert report.by_id("profile").status == Status.PASS
    assert report.verdict == "QUESTION" and report.by_id("drawing_text").status == Status.UNKNOWN


def test_a_reference_program_gets_the_same_requirement_checks(tmp_path, monkeypatch, verified_machine):
    manifest = demo()
    manifest.features[2].diameter.value = 0.31
    reference = tmp_path / "reference.nc"
    reference.write_bytes((EXAMPLES.parent / "tests" / "fixtures" / "simple_step_base.nc").read_bytes())
    result = run(tmp_path, monkeypatch, verified_machine, manifest, pdf(LINES), [reference])
    assert result.reference_verification.by_id("drawing_text").status == Status.UNKNOWN
    assert result.reference_verification.verdict != "GO"
    assert TEXT_ONLY in result.reference_verification.not_covered


def test_a_drawing_without_a_text_layer_is_said_to_be_unchecked(tmp_path, monkeypatch, verified_machine):
    report = job(tmp_path, monkeypatch, verified_machine, demo(), pdf([]))
    assert report.by_id("drawing_text") is None
    assert UNCONFIRMED in report.not_covered


# --------------------------------------------------------------------------- generated PDFs
def test_generated_pdfs_have_text_and_correct_answers_pass_both_checks(tmp_path):
    generate(tmp_path, 15, seed=300, vector=True)
    for path in sorted((tmp_path / "images").glob("*.pdf")):
        part = PartModel.model_validate_json((tmp_path / "truth" / f"{path.stem}.json").read_text(encoding="utf-8"))
        text = pdf_text(path)
        assert text
        manifest = part.to_manifest()
        for check in (check_drawing_text(manifest, text), check_geometry(manifest)):
            assert check.status == Status.PASS, (path.stem, [f.message for f in check.findings])


def test_planted_mistakes_are_measured(tmp_path):
    report = measure(25, 1, tmp_path)
    assert report["false_alarms"] == []
    assert report["mistakes"]["a digit of a diameter misread"]["caught"] == 25
    assert report["mistakes"]["two diameters swapped"]["caught"] == 0  # a known limit of reading text only
