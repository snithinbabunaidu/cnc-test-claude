"""DXF drawings: dimensions, text and units are read, compared with the requirements and filled in where
that cannot be mistaken. Every drawing here is generated for the test (dxf_files.py); mistakes are
planted in them one at a time and each must end in a question."""
import copy
import hashlib
import json
import time
from pathlib import Path

import pytest
from dxf_files import Dxf
from fastapi.testclient import TestClient

from swissnc.api.app import create_app
from swissnc.api.jobs import JobStore
from swissnc.bench.pdf import write_pdf
from swissnc.checks.confirmation import dimensions
from swissnc.checks.dxf_dimensions import check_dxf, fill_from_dxf
from swissnc.dxf import read_dxf
from swissnc.dxf.drawing import ALIGNED, ANGULAR, DIAMETRIC, LINEAR, RADIAL, read_text
from swissnc.dxf.text import plain
from swissnc.orchestrator import run_job
from swissnc.pipeline import JobInputs
from swissnc.schemas import Dim, Feature, FeatureKind, RequirementsManifest, Review, Source, Status
from swissnc.settings import Settings

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def demo(source=Source.drawing):
    manifest = RequirementsManifest.model_validate_json(
        (EXAMPLES / "simple_step_manifest.json").read_text(encoding="utf-8"))
    for _, _, dim in dimensions(manifest):
        dim.source = source
    return manifest


def sheet(insunits=1, units_note="UNITS: INCHES", f2=r"\A1;%%c.200%%p.001", f3=r"\A1;%%c.300%%p.001", **options):
    """The example pin as a DXF: front face at x = 10, the axis along x."""
    d = Dxf(insunits, **options)
    for a, b in (((10, 0.1), (11, 0.1)), ((11, 0.15), (11.5, 0.15)), ((10, -0.1), (10, 0.1))):
        d.line(a, b)
    if f2 is not None:
        d.linear((10.5, -0.1), (10.5, 0.1), f2, rotation=90, typed="%%c<>%%p.001" if "p.001" in f2 else "")
    if f3 is not None:
        d.linear((11.25, -0.15), (11.25, 0.15), f3, rotation=90)
    d.linear((10, -0.1), (11, -0.15), r"\A1;1.000%%p.001", typed="<>%%p.001")
    d.linear((10, -0.1), (11.5, -0.15), r"\A1;1.500%%p.001")
    d.text("STOCK: %%c.375 %%p.0005 BAR")
    if units_note:
        d.text(units_note)
    d.block("TITLE", [d.attdef("MATERIAL", "-"), d.attdef("SCALE", "-"), d.attdef("COMPANY", "TEST SHOP", flags=2)])
    d.insert("TITLE", {"MATERIAL": "440C ANNEALED", "SCALE": "2:1"}, paper=True)
    return d


def read(drawing, folder, name="part.dxf"):
    path = Path(folder) / name
    path.write_bytes(drawing if isinstance(drawing, bytes) else drawing.render())
    return read_dxf(path)


def checks(manifest, reading):
    return {c.id: c for c in check_dxf(manifest, [reading])}


def messages(check):
    return [f.message for f in check.findings]


# --------------------------------------------------------------------------- reading a drawing
def test_a_drawing_is_read(tmp_path):
    reading = read(sheet(), tmp_path)
    assert (reading.error, reading.unit, reading.problems) == ("", "in", [])
    assert [(d.kind, d.nominal, round(d.low, 4), round(d.high, 4)) for d in reading.dimensions] == [
        ("diameter", 0.2, 0.199, 0.201), ("diameter", 0.3, 0.299, 0.301), ("length", 1.0, 0.999, 1.001),
        ("length", 1.5, 1.499, 1.501)]
    # a title block's filled-in fields carry their tag; of its fixed fields only the constant one shows
    assert reading.text == ["STOCK: Ø.375 ±.0005 BAR", "UNITS: INCHES", "MATERIAL: 440C ANNEALED", "SCALE: 2:1",
                            "COMPANY: TEST SHOP"]
    assert reading.callouts == ["STOCK: Ø.375 ±.0005 BAR"]


def test_the_matching_drawing_passes_both_checks(tmp_path):
    found = checks(demo(), read(sheet(), tmp_path))
    assert {c.status for c in found.values()} == {Status.PASS}, [messages(c) for c in found.values()]
    assert set(found) == {"dxf_read", "dxf_dimensions"}


def test_every_kind_of_dimension_is_read(tmp_path):
    d = Dxf()
    d.diameter((0, 0), 0.25, "%%c.250")
    d.radius((0, 0), 0.015, "R.015")
    d.aligned((0, 0), (0.03, 0.04), ".050")
    d.angle((0, 0), (1, 0), (0.70710678, 0.70710678), (0.9, 0.35), "45%%d", 45)
    d.angle_between_lines(((0, 0), (1, 0)), ((0, 0), (0.8660254, 0.5)), (0.95, 0.25), "30%%d", 30)
    d.ordinate((10, 0), (10.75, 0.3), ".750")
    d.ordinate((0, 1), (0.2, 1.4), ".400", along_x=False)
    d.linear((0, 0), (0.02, -0.02), "<> X 45%%d".replace("<>", ".020"), typed="<> X 45%%d")
    d.linear((0, 0), (0.707107, 0.707107), "1.000", rotation=45)
    reading = read(d, tmp_path)
    assert reading.problems == []
    assert [(v.kind, v.nominal) for v in reading.dimensions] == [
        ("diameter", 0.25), ("radius", 0.015), ("length", 0.05), ("angle", 45.0), ("angle", 30.0), ("length", 0.75),
        ("length", 0.4), ("chamfer", 0.02), ("length", 1.0)]


@pytest.mark.parametrize("raw, kind, expected", [
    ("%%c.250 %%p.001", LINEAR, ("diameter", 0.25, 0.249, 0.251)),
    (r"\A1;%%c.250{\H0.7x;\S+.000^ -.002;}", LINEAR, ("diameter", 0.25, 0.248, 0.25)),
    (r".750{\H0.7x;\S+.002^+.001;}", LINEAR, ("length", 0.75, 0.751, 0.752)),
    (r".750{\H0.7x;\S+.001^ 0;}", LINEAR, ("length", 0.75, 0.75, 0.751)),
    (r"%%c{\H0.7x;\S.4800^.4790;}", DIAMETRIC, ("diameter", 0.4795, 0.479, 0.48)),
    ("%%c.4800/.4790", LINEAR, ("diameter", 0.4795, 0.479, 0.48)),
    (r"{\Fgdt;n}.250", LINEAR, ("diameter", 0.25, None, None)),
    (r"{\fArial|b0|i0;\U+2205.250}", LINEAR, ("diameter", 0.25, None, None)),
    (".250 DIA.", LINEAR, ("diameter", 0.25, None, None)),
    (".250 %%p.001 DIA", LINEAR, ("diameter", 0.25, 0.249, 0.251)),
    (r".250 DIA\PTHRU ALL", LINEAR, ("diameter", 0.25, None, None)),
    ("DIA .250", LINEAR, ("diameter", 0.25, None, None)),
    ("2X %%c.125 THRU", DIAMETRIC, ("diameter", 0.125, None, None)),
    ("2X .050", LINEAR, ("length", 0.05, None, None)),
    ("%%c.125 (2 PLACES)", DIAMETRIC, ("diameter", 0.125, None, None)),
    ("R.015 TYP", RADIAL, ("radius", 0.015, None, None)),
    (".020 X 45%%d", LINEAR, ("chamfer", 0.02, None, None)),
    ("1 X 45%%d", LINEAR, ("chamfer", 1.0, None, None)),
    ("2X .020 X 45%%d", LINEAR, ("chamfer", 0.02, None, None)),
    ("C0.5", LINEAR, ("chamfer", 0.5, None, None)),
    ("45%%d30'", ANGULAR, ("angle", 45.5, None, None)),
    ("2X 45%%d%%p1%%d", ANGULAR, ("angle", 45.0, 44.0, 46.0)),
    ("0.4800 [12.192]", LINEAR, ("length", 0.48, None, None)),
])
def test_dimension_text_is_understood(raw, kind, expected):
    result = read_text(plain(raw, mtext=True), kind)
    if expected is None:
        assert isinstance(result, str), result
        return
    assert not isinstance(result, str), result
    assert (result.kind, round(result.nominal, 6), result.low and round(result.low, 6),
            result.high and round(result.high, 6)) == expected


def test_reference_basic_and_written_units():
    assert read_text("(.500)", LINEAR).reference and read_text(".500 REF", ALIGNED).reference
    assert read_text("(%%c.500)".replace("%%c", "Ø"), LINEAR).reference
    assert read_text(".500 BASIC", LINEAR).basic
    assert read_text('.500"', LINEAR).unit == "in" and read_text("12.7 mm", LINEAR).unit == "mm"
    assert read_text(".500 IN", LINEAR).unit == "in" and read_text(".500 INCHES", LINEAR).unit == "in"
    assert read_text(".5000 [12.700]", LINEAR).unit == "in" and read_text("12.70 [.500]", LINEAR).unit == "mm"
    assert read_text("12,50", LINEAR, comma=True).nominal == 12.5


@pytest.mark.parametrize("raw, kind", [
    ("SEE NOTE 3", LINEAR), ("1/2", LINEAR), (r"\S1#2;", LINEAR), (".500 MAX", LINEAR), (".500 MIN.", LINEAR),
    ("1/4-20 UNC", DIAMETRIC), (r"{\Fgdt;j}.250", LINEAR), (".250 DEEP", LINEAR), ("%%c.250", RADIAL),
    ("R.250", DIAMETRIC), ("30%%d", LINEAR), ("12,50", LINEAR), ("0.4800 [12.500]", LINEAR), ("A", LINEAR),
    ("%%c.250 X .500", LINEAR), (r"\S+.001^abc;", LINEAR), (r".250\Z", LINEAR), ("", LINEAR),
])
def test_what_cannot_be_told_is_not_guessed(raw, kind):
    assert isinstance(read_text(plain(raw, mtext=True), kind), str)


# --------------------------------------------------------------------------- planted mistakes in the drawing
def also(**dimension):
    """Add one more diameter dimension, 0.200 across, to the drawing."""
    def change(d):
        dimension.setdefault("drawn", "%%c.200")
        d.linear((10.6, -0.1), (10.6, 0.1), rotation=90, **dimension)
    return change


def circular_block(d):
    d.block("A", [d.entity("INSERT", [(100, "AcDbBlockReference"), (2, "A"), (10, 0), (20, 0)])])
    d.insert("A")


PLANTED = {
    "typed-over-geometry": (also(drawn="%%c.210", typed="%%c.210"), "does not match its geometry"),
    "drawn-text-not-the-typed": (also(typed="%%c.210"), "is typed as"),
    "typed-tolerance-not-drawn": (also(drawn="%%c.200%%p.001", typed="%%c<>%%p.002"), "is typed as"),
    "saved-measurement": (also(measurement=0.25), "saved measurement"),
    "style-tolerance-not-drawn": (also(overrides={71: 1, 47: 0.002, 48: 0.002}), "tolerance setting"),
    "drawn-in-pieces": (also(drawn=["%%c.200", "+.001"]), "several pieces"),
    "no-drawn-text": (also(drawn=None), "no drawn text"),
    "unreadable": (also(drawn="SEE NOTE 1"), "was not read"),
    "one-sided": (also(drawn="%%c.200 MAX"), "one-sided"),
    "geometric-tolerance": (lambda d: d.raw("TOLERANCE"), "geometric tolerance"),
    "proxy": (lambda d: d.raw("ACAD_PROXY_ENTITY"), "another program"),
    "picture": (lambda d: d.raw("IMAGE"), "picture"),
    "external-reference": (lambda d: (d.block("XR", [], flags=4), d.insert("XR")), "another file"),
    "missing-block": (lambda d: d.insert("NOPE"), "not in the file"),
    "block-in-itself": (circular_block, "contains itself"),
    "unreadable-symbol": (lambda d: d.mtext(r"{\Fgdt;j} .002 A"), "cannot be read"),
}


@pytest.mark.parametrize("mistake", PLANTED, ids=str)
def test_a_mistake_in_the_drawing_becomes_a_question(tmp_path, mistake):
    change, expected = PLANTED[mistake]
    drawing = sheet()
    change(drawing)
    reading = read(drawing, tmp_path)
    assert any(expected in problem for problem in reading.problems), (reading.error, reading.problems)
    asked = checks(demo(), reading)["dxf_read"]
    assert asked.status == Status.UNKNOWN and any(expected in m for m in messages(asked))
    assert checks(demo(Source.user), reading)["dxf_read"].status == Status.WARN  # a person vouched for the values


def test_fewer_decimals_typed_over_do_not_hide_a_difference(tmp_path):
    d = Dxf()
    d.linear((0, 0), (0.24, 0), ".2", typed=".2")
    d.linear((0, 0), (0.25, 0), ".25", typed=".25")  # the same size, only written shorter
    assert [p for p in read(d, tmp_path).problems] == ["the dimension '.2' does not match its geometry, "
                                                       "which measures 0.24"]


def test_zeros_left_off_do_not_hide_a_difference_either(tmp_path):
    d = Dxf()
    d.styles["SHORT"] = {271: 4, 78: 8}  # four decimals, trailing zeros left off
    d.linear((0, 0), (1.54, 0), "1.5", style="SHORT")  # stale text: the style would draw 1.54
    d.linear((0, 0), (1.5, 0), "1.5", style="SHORT")
    assert read(d, tmp_path).problems == ["the dimension '1.5' does not match its geometry, which measures 1.54"]


def test_a_negative_ordinate_is_a_distance_from_the_datum(tmp_path):
    d = Dxf()
    d.ordinate((10, 0), (9.25, 0.3), "-.750")  # a part drawn with its front face on the right
    reading = read(d, tmp_path)
    assert reading.problems == [] and [v.nominal for v in reading.dimensions] == [0.75]
    assert isinstance(read_text("-.750", LINEAR), str)  # anywhere else a minus sign is not understood


def test_hostile_text_is_dealt_with_quickly(tmp_path):
    d = sheet()
    also(drawn="1" * 50_000 + "x")(d)
    d.mtext("\\A" * 100_000)
    d.mtext("\\S" * 100_000)
    d.mtext("{" * 100_000)
    started = time.monotonic()
    reading = read(d, tmp_path)
    check_dxf(demo(), [reading])
    assert time.monotonic() - started < 20 and any("too long" in problem for problem in reading.problems)


def test_a_diameter_typed_over_the_wrong_geometry_does_not_pass(tmp_path):
    """The classic: the text says .200 but the part was drawn at .210."""
    drawing = sheet(f2=None)
    drawing.linear((10.5, -0.105), (10.5, 0.105), "%%c.200%%p.001", rotation=90, typed="%%c.200%%p.001")
    found = checks(demo(), read(drawing, tmp_path))
    assert found["dxf_read"].status == Status.UNKNOWN
    assert "does not match its geometry, which measures 0.21" in messages(found["dxf_read"])[0]
    assert found["dxf_dimensions"].status == Status.PASS  # the numbers themselves agree: only the question stops it


@pytest.mark.parametrize("insunits, note, unit, said", [
    (1, "", "in", ""), (4, "", "mm", ""), (0, "UNITS: INCHES", "in", ""),
    (0, "ALL DIMENSIONS IN MM", "mm", ""), (None, "", None, "does not say"), (0, "", None, "does not say"),
    (4, "UNITS: INCHES", None, "unclear"), (6, "", None, "unclear"), (6, "UNITS: INCHES", None, "unclear"),
    (1, "DIMENSIONS IN INCHES [MILLIMETERS]", None, "unclear"),
])
def test_units_are_taken_only_when_everything_agrees(tmp_path, insunits, note, unit, said):
    reading = read(sheet(insunits, note), tmp_path)
    assert reading.unit == unit
    assert any(said in p for p in reading.problems) if said else not reading.problems, reading.problems


@pytest.mark.parametrize("note, unit", [("", "mm"), ("UNITS: INCHES", None)], ids=["converted", "contradicted"])
def test_a_style_that_converts_the_geometry_changes_the_unit(tmp_path, note, unit):
    d = Dxf(1)
    d.styles["METRIC"] = {144: 25.4}
    d.linear((0, 0), (0.2, 0), "5.08", style="METRIC")
    if note:
        d.text(note)
    reading = read(d, tmp_path)
    assert reading.unit == unit and [v.nominal for v in reading.dimensions] == [5.08]
    assert not any("geometry" in p for p in reading.problems if "units" not in p), reading.problems


def test_a_view_scale_keeps_the_unit_and_matches_the_geometry(tmp_path):
    d = Dxf(1)
    d.linear((0, 0), (0.4, 0), ".200", overrides={144: 0.5})  # a view drawn twice full size
    reading = read(d, tmp_path)
    assert (reading.unit, reading.problems) == ("in", [])


def test_a_comma_for_a_decimal_point_follows_the_style(tmp_path):
    d = Dxf(4)
    d.styles["ISO"] = {278: 44}
    d.linear((0, 0), (12.5, 0), "12,50", style="ISO")
    assert [v.nominal for v in read(d, tmp_path).dimensions] == [12.5]


def test_a_dimension_without_drawn_text_is_worked_out_from_its_settings(tmp_path):
    d = Dxf()
    d.styles["T"] = {271: 3, 78: 4, 71: 1, 47: 0.002, 48: 0.001, 272: 3}
    d.linear((0, 0), (0.7501, 0), None, style="T")
    reading = read(d, tmp_path)
    (value,) = reading.dimensions
    assert (value.text, value.nominal, round(value.low, 4), round(value.high, 4)) == (
        ".750 +0.002/-0.001", 0.75, 0.749, 0.752)
    assert any("no drawn text" in p for p in reading.problems)


@pytest.mark.parametrize("hide", ["frozen", "off", "not-plotted", "invisible", "in-a-frozen-block"])
def test_what_does_not_show_is_not_read(tmp_path, hide):
    d = sheet(f3=None)
    d.layers["OLD"] = {"frozen": (1, 7, 1), "off": (0, -7, 1), "not-plotted": (0, 7, 0)}.get(hide, (1, 7, 1))
    if hide == "invisible":
        d.linear((11.25, -0.15), (11.25, 0.15), "%%c.300%%p.001", rotation=90)
        d.entities[-1].insert(6, (60, 1))  # among the entity's own groups, after its reactors
    elif hide == "in-a-frozen-block":
        inside = []
        d.linear((11.25, -0.15), (11.25, 0.15), "%%c.300%%p.001", rotation=90, layer="0", into=inside)
        d.block("OLDVIEW", inside)
        d.insert("OLDVIEW", layer="OLD")
    else:
        d.linear((11.25, -0.15), (11.25, 0.15), "%%c.300%%p.001", rotation=90, layer="OLD")
    reading = read(d, tmp_path)
    assert [v.nominal for v in reading.dimensions] == [0.2, 1.0, 1.5]
    found = checks(demo(), reading)["dxf_dimensions"]
    assert found.status == Status.UNKNOWN and any("diameter 0.3 is not printed" in m for m in messages(found))


def test_a_dimension_with_its_text_switched_off_is_not_read(tmp_path):
    d = sheet()
    also(drawn="%%c.200", typed=" ")(d)
    reading = read(d, tmp_path)
    assert len(reading.dimensions) == 4 and any("switched off" in n for n in reading.notes)


def test_dimensions_inside_blocks_and_on_other_layouts_are_read(tmp_path):
    d = Dxf()
    inside, layout = [], []
    d.diameter((0, 0), 0.25, "%%c.250", into=inside)
    d.block("VIEW", inside)
    d.insert("VIEW")
    d.diameter((0, 0), 0.125, "%%c.125", into=layout)
    d.block("*Paper_Space0", layout)
    d.raw("MULTILEADER", [(300, "CONTEXT_DATA{"), (302, "LEADER{"), (304, "LEADER_LINE{"), (305, "}"),
                          (303, "}"), (304, r"\A1;.020 X 45%%d"), (301, "}")])
    d.block("*T1", [d.entity("MTEXT", [(10, 0), (20, 0), (1, "CALLOUT %%c.0625")])])
    d.raw("ACAD_TABLE", [(100, "AcDbBlockReference"), (2, "*T1"), (10, 0), (20, 0)])
    reading = read(d, tmp_path)
    assert sorted(v.nominal for v in reading.dimensions) == [0.125, 0.25]
    assert reading.callouts == [".020 X 45°", "CALLOUT Ø.0625"]


def test_long_and_older_encodings_are_read(tmp_path):
    d = sheet(version="AC1015")
    d.mtext("NOTE " + "x" * 600 + " %%c.062")
    data = d.render(ending="\n").decode("utf-8").replace("%%c.375", "Ø.375").encode("cp1252")
    reading = read(data, tmp_path)
    assert reading.error == "" and "STOCK: Ø.375 ±.0005 BAR" in reading.text
    assert any(line.endswith("Ø.062") and len(line) > 600 for line in reading.text)


@pytest.mark.parametrize("data, said", [
    (b"AutoCAD Binary DXF\r\n\x1a\x00\x01\x02", "binary"),
    (b"AC1032\x00\x00\x00", "DWG"),
    (b"this is not a drawing\nat all\n", "group code"),
    (b"", "end mark"),
    (sheet().render()[:-200], "cut off"),
    (b"  0\r\nSECTION\r\n  2\r\nHEADER\r\n  0\r\nENDSEC\r\n  0\r\nEOF\r\n", "no drawing section"),
    (sheet().render().replace(b" 13\r\n10.5\r\n", b" 13\r\nten\r\n"), "should be a number"),
    (sheet().render().replace(b" 70\r\n32\r\n", b" 70\r\nnan\r\n"), "finite"),
], ids=["binary", "dwg", "text-file", "empty", "truncated", "header-only", "bad-number", "not-finite"])
def test_an_unreadable_file_is_always_a_question(tmp_path, data, said):
    reading = read(data, tmp_path)
    assert said in reading.error, reading
    for manifest in (demo(), demo(Source.user)):  # even typed values: the file could not be looked at
        found = checks(manifest, reading)
        assert set(found) == {"dxf_read"} and found["dxf_read"].status == Status.UNKNOWN


def test_attributes_that_are_never_closed_do_not_swallow_the_drawing(tmp_path):
    d = Dxf()
    d.block("TITLE", [])
    d.raw("INSERT", [(100, "AcDbBlockReference"), (66, 1), (2, "TITLE"), (10, 0), (20, 0)])
    d.diameter((0, 0), 0.25, "%%c.250")
    assert "not closed" in read(d, tmp_path).error


def test_a_drawing_of_bare_lines_is_a_question(tmp_path):
    d = Dxf()
    d.line((0, 0), (1, 0))
    assert any("plain lines" in p for p in read(d, tmp_path).problems)


def test_blocks_that_multiply_without_end_are_refused(tmp_path):
    d = Dxf()
    nest = lambda name: d.entity("INSERT", [(100, "AcDbBlockReference"), (2, name), (10, 0), (20, 0)])
    for level in range(12):
        d.block(f"B{level}", [nest(f"B{level + 1}") for _ in range(4)])
    d.block("B12", [])
    d.insert("B0")
    started = time.monotonic()
    assert "too many entities" in read(d, tmp_path).error and time.monotonic() - started < 30


# --------------------------------------------------------------------------- planted mistakes in the requirements
@pytest.mark.parametrize("change, expected", [
    (lambda f, m: setattr(f["F3"].diameter, "value", 0.31), "diameter 0.31 is not printed"),
    (lambda f, m: setattr(f["F2"].diameter, "plus", 0.01), "not with tolerance"),
    (lambda f, m: (setattr(f["F2"].z_end, "value", 1.1), setattr(f["F3"].z_start, "value", 1.1)), "position 1.1"),
    (lambda f, m: setattr(m.overall_length, "value", 1.6), "position 1.6"),
    (lambda f, m: setattr(m, "material", "303"), "material"),
    (lambda f, m: setattr(m.stock_diameter, "value", 0.5), "stock diameter 0.5"),
    (lambda f, m: m.features.pop(2), "no feature has that diameter"),
    (lambda f, m: setattr(f["F3"], "radius", Dim(value=0.02)), "radius 0.02 is not dimensioned"),
    (lambda f, m: setattr(f["F3"], "angle_deg", Dim(value=30)), "angle 30 is not dimensioned"),
], ids=["diameter", "tolerance", "position", "length", "material", "stock", "dropped", "radius", "angle"])
def test_a_wrong_requirement_becomes_a_question(tmp_path, change, expected):
    manifest = demo()
    change({f.id: f for f in manifest.features}, manifest)
    found = checks(manifest, read(sheet(), tmp_path))["dxf_dimensions"]
    assert found.status == Status.UNKNOWN, messages(found)
    assert any(expected in m for m in messages(found)), messages(found)


def test_a_value_a_person_typed_is_only_warned_about(tmp_path):
    manifest = demo(Source.user)
    manifest.features[2].diameter.value = 0.31
    assert checks(manifest, read(sheet(), tmp_path))["dxf_dimensions"].status == Status.WARN


@pytest.mark.parametrize("add, expected", [
    (lambda d: d.diameter((0, 0), 0.15, "%%c.150"), "shows Ø.150 but no feature has that diameter"),
    (lambda d: d.linear((0, 0), (0.6, 0), ".600"), "shows .600 but no distance"),
    (lambda d: d.radius((0, 0), 0.015, "R.015"), "shows R.015 but no feature has that radius"),
    (lambda d: d.text("%%c.0625 THRU"), "shows Ø.0625 but no feature has that diameter"),
    (lambda d: d.mtext("R.010 2 PLACES"), "but no feature has that radius"),
    (lambda d: d.angle((0, 0), (1, 0), (0.8660254, 0.5), (0.9, 0.2), "30%%d", 30), "no feature has that angle"),
], ids=["diameter", "length", "radius", "diameter-in-text", "radius-in-text", "angle"])
def test_a_dimension_nobody_used_is_reported(tmp_path, add, expected):
    drawing = sheet()
    add(drawing)
    found = checks(demo(), read(drawing, tmp_path))["dxf_dimensions"]
    assert found.status == Status.UNKNOWN and any(expected in m for m in messages(found)), messages(found)


def test_radius_and_chamfer_angle_dimensions_can_be_used(tmp_path):
    manifest = demo()
    manifest.features[2].radius = Dim(value=0.015)
    manifest.features[2].z_end = Dim(value=1.48, plus=0.001, minus=0.001)
    manifest.features.append(Feature(id="F4", kind=FeatureKind.chamfer, z_start=Dim(value=1.48),
                                     z_end=Dim(value=1.5), diameter=Dim(value=0.3),
                                     diameter_end=Dim(value=0.26), angle_deg=Dim(value=45)))
    drawing = sheet()
    drawing.radius((11, 0.1), 0.015, "R.015")
    drawing.linear((11.48, 0.15), (11.5, 0.13), ".020 X 45%%d", typed="<> X 45%%d")
    found = checks(manifest, read(drawing, tmp_path))["dxf_dimensions"]
    assert found.status == Status.PASS, messages(found)


def test_a_general_tolerance_note_applies_to_bare_dimensions(tmp_path):
    drawing = sheet(f2="%%c.200", f3="%%c.300")
    drawing.text(".XXX %%p.001")
    reading = read(drawing, tmp_path)
    assert checks(demo(), reading)["dxf_dimensions"].status == Status.PASS
    loose = demo()
    loose.features[1].diameter.plus = loose.features[1].diameter.minus = 0.002
    assert any("not with tolerance" in m for m in messages(checks(loose, reading)["dxf_dimensions"]))


def test_numbers_in_another_unit_are_not_compared(tmp_path):
    found = checks(demo(), read(sheet(4, "UNITS: MM"), tmp_path))
    assert set(found) == {"dxf_read"} and found["dxf_read"].status == Status.UNKNOWN
    assert any("in millimetres but the requirements are in inches" in m for m in messages(found["dxf_read"]))


def test_an_exploded_drawing_is_read_from_its_text(tmp_path):
    d = Dxf()
    for i, line in enumerate(["%%c.200 %%p.001", "%%c.300 %%p.001", "1.000 %%p.001", "1.500 %%p.001"]):
        d.text(line, (0, i))
    reading = read(d, tmp_path)
    assert reading.dimensions == [] and any("no dimension objects" in n for n in reading.notes)
    assert checks(demo(), reading)["dxf_dimensions"].status == Status.PASS
    wrong = demo()
    wrong.features[2].diameter.value = 0.31
    assert checks(wrong, reading)["dxf_dimensions"].status == Status.UNKNOWN


def test_only_what_a_drawing_states_is_held_against_it(tmp_path):
    d = sheet(units_note="")
    d.entities = [e for e in d.entities if e[0][1] == "DIMENSION" or e[0][1] == "LINE"]
    manifest = demo()
    manifest.material = "303"  # this DXF names no material and no stock: other checks and the person do
    assert checks(manifest, read(d, tmp_path))["dxf_dimensions"].status == Status.PASS


def test_a_reference_dimension_need_not_be_used(tmp_path):
    d = sheet()
    d.linear((0, 0), (0.7, 0), "(.700)")
    d.diameter((0, 0), 0.5, "(%%c.500)")
    assert checks(demo(), read(d, tmp_path))["dxf_dimensions"].status == Status.PASS


# --------------------------------------------------------------------------- filling in
def bare(source=Source.drawing):
    """Requirements a reader left without tolerances on the diameters and without a stock size."""
    manifest = demo(source)
    for feature in manifest.features[1:]:
        feature.diameter.plus = feature.diameter.minus = 0.0
    manifest.stock_diameter = None
    return manifest


def test_missing_tolerances_and_stock_are_taken_from_the_drawing_and_stay_open(tmp_path):
    before = bare()
    manifest, lines = fill_from_dxf(before, [read(sheet(), tmp_path)])
    assert [(d.value, d.plus, d.minus, d.source) for d in (manifest.features[1].diameter,
                                                           manifest.features[2].diameter,
                                                           manifest.stock_diameter)] == [
        (0.2, 0.001, 0.001, Source.cad), (0.3, 0.001, 0.001, Source.cad), (0.375, 0.0005, 0.0005, Source.cad)]
    assert len(lines) == 3 and "taken from the DXF: Ø.200±.001" in manifest.features[1].diameter.note
    assert manifest.features[1].z_end == before.features[1].z_end  # no position or length is ever filled
    assert before.features[1].diameter.plus == 0 and before.stock_diameter is None  # the original is untouched


@pytest.mark.parametrize("source", [Source.user, Source.confirmed])
def test_what_a_person_typed_or_confirmed_is_never_touched(tmp_path, source):
    manifest, _ = fill_from_dxf(bare(source), [read(sheet(), tmp_path)])
    assert manifest.features[1].diameter.plus == 0 and manifest.features[1].diameter.source == source


def test_a_stated_tolerance_is_never_replaced(tmp_path):
    manifest = demo()
    manifest.features[1].diameter.plus = 0.005
    filled, lines = fill_from_dxf(manifest, [read(sheet(), tmp_path)])
    assert filled.features[1].diameter.plus == 0.005 and lines == []


@pytest.mark.parametrize("second", [
    also(drawn="%%c.200%%p.002"),  # two tolerances for the same size
    also(drawn="%%c.200"),  # stated once without any
    also(drawn="%%c.200%%p.001", measurement=0.25),  # a doubtful dimension among them
    lambda d: d.diameter((0, 0), 0.2, None, overrides={71: 1, 47: 0.001, 48: 0.001}),  # one that nothing shows
], ids=["disagreeing", "untoleranced", "doubtful", "not-drawn"])
def test_nothing_is_filled_when_the_drawing_leaves_room_for_doubt(tmp_path, second):
    d = sheet()
    second(d)
    manifest, _ = fill_from_dxf(bare(), [read(d, tmp_path)])
    assert manifest.features[1].diameter.plus == 0 and manifest.features[1].diameter.source == Source.drawing
    assert manifest.features[2].diameter.plus == 0.001  # the other diameter is as clear as before


@pytest.mark.parametrize("insunits, note", [(0, ""), (4, "UNITS: MM"), (4, "UNITS: INCHES")],
                         ids=["unitless", "other-unit", "contradiction"])
def test_nothing_is_filled_unless_the_units_are_stated_and_agree(tmp_path, insunits, note):
    manifest, lines = fill_from_dxf(bare(), [read(sheet(insunits, note), tmp_path)])
    assert lines == [] and manifest == bare()


def test_two_drawings_that_disagree_fill_nothing(tmp_path):
    first = read(sheet(), tmp_path, "a.dxf")
    second = read(sheet(f2="%%c.200%%p.002"), tmp_path, "b.dxf")
    manifest, _ = fill_from_dxf(bare(), [first, second])
    assert manifest.features[1].diameter.plus == 0 and manifest.features[2].diameter.plus == 0.001


def test_limits_and_general_tolerances_are_filled_around_the_value(tmp_path):
    d = sheet(f2=r"%%c{\S.2000^.1990;}", f3="%%c.300")
    d.text(".XXX %%p.005")
    manifest, _ = fill_from_dxf(bare(), [read(d, tmp_path)])
    assert [(f.diameter.plus, f.diameter.minus) for f in manifest.features[1:]] == [(0.0, 0.001), (0.005, 0.005)]


@pytest.mark.parametrize("add", [
    lambda d: also(drawn="%%c.200 MAX")(d),  # an unread dimension showing the same size
    lambda d: also(drawn="SEE NOTE 4")(d),  # an unread dimension measuring it
    lambda d: also(drawn=["%%c.200", "+.003"])(d),
    lambda d: also(drawn="%%c.210", typed="%%c.210")(d),  # measures it, but says something else
    lambda d: d.mtext(r"{\Fgdt;j} %%c.200"),  # text that cannot be fully read
    lambda d: d.text("PLATE %%c.200 %%p.003 AFTER GRIND"),  # a note that says something else
], ids=["one-sided", "unreadable", "pieces", "typed-over", "garbled", "note"])
def test_anything_else_that_shows_the_number_stops_the_filling(tmp_path, add):
    d = sheet()
    add(d)
    manifest, _ = fill_from_dxf(bare(), [read(d, tmp_path)])
    assert manifest.features[1].diameter.plus == 0 and manifest.features[2].diameter.plus == 0.001


def test_plain_text_alone_never_supplies_a_tolerance(tmp_path):
    d = sheet(f2=None)
    d.text("%%c.200 %%p.001")
    reading = read(d, tmp_path)
    assert checks(demo(), reading)["dxf_dimensions"].status == Status.PASS  # it counts as stated
    assert fill_from_dxf(bare(), [reading])[0].features[1].diameter.plus == 0


def stock_stated(tmp_path, line):
    d = sheet()
    d.entities = [e for e in d.entities if not any(str(value).startswith("STOCK:") for _, value in e)]
    d.text(line)
    return fill_from_dxf(bare(), [read(d, tmp_path)])[0].stock_diameter


@pytest.mark.parametrize("line", ["STOCK: %%c.375 BAR", "BAR STOCK %%c.375", "%%c.375 %%p.0005 BAR",
                                  "STOCK SIZE: %%c.375", "RAW STOCK %%c.375"])
def test_a_line_that_states_the_bar_fills_the_stock(tmp_path, line):
    stock = stock_stated(tmp_path, line)
    assert stock is not None and (stock.value, stock.source) == (0.375, Source.cad)


@pytest.mark.parametrize("line", ["LEAVE .010 STOCK ON %%c.200 FOR GRIND", "GRIND STOCK %%c.200",
                                  "%%c.200 AFTER BAR PULL", "STOCK: %%c.375 OR %%c.500"])
def test_other_talk_of_stock_does_not_set_the_bar_size(tmp_path, line):
    assert stock_stated(tmp_path, line) is None


# --------------------------------------------------------------------------- a whole job with a DXF drawing
def run(tmp_path, monkeypatch, machine, manifest, drawing, confirm=None, extra=()):
    monkeypatch.setattr("swissnc.orchestrator.load_machine", lambda _: copy.deepcopy(machine))
    (tmp_path / "part.dxf").write_bytes(drawing if isinstance(drawing, bytes) else drawing.render())
    files = [tmp_path / "part.dxf", *extra]
    if manifest:
        (tmp_path / "manifest.json").write_text(manifest.model_dump_json(), encoding="utf-8")
        files.append(tmp_path / "manifest.json")
    return run_job(JobInputs(tmp_path / "job", files, options={"provider": "manual"}), lambda _: None, lambda _: {},
                   confirm)


def test_a_job_with_a_matching_dxf_can_go_once_confirmed(tmp_path, monkeypatch, verified_machine, confirm_all):
    asked = {}

    def answer(request):
        asked.update(request)
        return confirm_all(request)

    result = run(tmp_path, monkeypatch, verified_machine, demo(), sheet(), answer)
    report = result.verification
    assert report.verdict == "GO", report.verdict_reasons
    assert report.by_id("dxf_read").status == report.by_id("dxf_dimensions").status == Status.PASS
    assert report.not_covered[0].startswith("Dimensions rest on one person and the DXF's dimensions")
    assert "DXF files are not drawn here: open part.dxf" in asked["warnings"][0] and asked["pages"] == []
    diameter = next(i for i in asked["items"] if i["label"] == "F2 diameter")
    assert [[round(v, 4) for v in d["values"]] for d in diameter["dxf"] if 0.2 in d["values"]] == [[0.2, 0.199, 0.201]]
    position = next(i for i in asked["items"] if i["label"] == "F2 z end")
    assert {d["text"] for d in position["dxf"]} == {"1.000±.001", "1.500±.001"}  # lengths, never diameters
    saved = json.loads((tmp_path / "job" / "artifacts" / "dxf_reading.json").read_text(encoding="utf-8"))
    assert saved[0]["unit"] == "in" and len(saved[0]["dimensions"]) == 4


def test_filled_values_wait_for_a_person_and_then_reach_the_program(tmp_path, monkeypatch, verified_machine,
                                                                    confirm_all):
    asked = {}

    def answer(request):
        asked.update(request)
        return confirm_all(request)

    result = run(tmp_path, monkeypatch, verified_machine, bare(), sheet(), answer)
    shown = {i["label"]: (i["source"], i["open"], i["plus"]) for i in asked["items"]}
    assert shown["F2 diameter"] == ("cad", True, 0.001) and shown["stock diameter"] == ("cad", True, 0.0005)
    assert result.verification.verdict == "GO", result.verification.verdict_reasons
    assert result.manifest.features[1].diameter.source == Source.confirmed
    assert result.manifest.stock_diameter.value == 0.375
    original = json.loads((tmp_path / "job" / "artifacts" / "manifest_original.json").read_text(encoding="utf-8"))
    assert original["stock_diameter"] is None  # what the job was given is kept as it was


def test_filled_values_nobody_confirms_end_in_a_question(tmp_path, monkeypatch, verified_machine):
    result = run(tmp_path, monkeypatch, verified_machine, bare(), sheet())
    assert result.verification.verdict == "QUESTION"
    assert result.verification.by_id("dimensions_confirmed").status == Status.UNKNOWN
    assert result.verification.not_covered[0].startswith("Drawing numbers were compared with the DXF's dimensions")


def test_a_planted_drawing_mistake_stops_a_job_nobody_confirmed(tmp_path, monkeypatch, verified_machine):
    drawing = sheet()
    also(drawn="%%c.210", typed="%%c.210")(drawing)
    result = run(tmp_path, monkeypatch, verified_machine, demo(), drawing)
    assert result.verification.verdict == "QUESTION"
    assert any("does not match its geometry" in reason for reason in result.verification.verdict_reasons)


def test_typed_requirements_go_with_a_matching_dxf_and_are_warned_about_otherwise(tmp_path, monkeypatch,
                                                                                  verified_machine):
    asked = []
    drawing = sheet()
    drawing.diameter((0, 0), 0.15, "%%c.150")
    report = run(tmp_path, monkeypatch, verified_machine, demo(Source.user), drawing, asked.append).verification
    assert asked == [] and report.verdict == "GO", report.verdict_reasons
    assert report.by_id("dxf_dimensions").status == Status.WARN


def test_an_unreadable_dxf_stops_even_typed_requirements(tmp_path, monkeypatch, verified_machine):
    report = run(tmp_path, monkeypatch, verified_machine, demo(Source.user), b"AutoCAD Binary DXF\r\n").verification
    assert report.verdict == "QUESTION" and "binary DXF" in report.verdict_reasons[0]


def test_a_dxf_alone_is_not_enough(tmp_path, monkeypatch, verified_machine):
    result = run(tmp_path, monkeypatch, verified_machine, None, sheet())
    assert "A DXF alone is not enough" in result.error


@pytest.mark.parametrize("same", [True, False], ids=["same", "revised"])
def test_a_confirmation_belongs_to_the_dxf_it_was_made_on(tmp_path, monkeypatch, verified_machine, same):
    drawing = sheet().render()
    manifest = demo(Source.confirmed)
    checked = hashlib.sha256(drawing if same else b"revision A").hexdigest()
    manifest.review = Review(by="A person", drawings=[checked], material=True, complete=True)
    asked = []
    result = run(tmp_path, monkeypatch, verified_machine, manifest, drawing, asked.append)
    assert bool(asked) != same and result.verification.verdict == ("GO" if same else "QUESTION")


def test_a_pdf_and_a_dxf_are_both_checked(tmp_path, monkeypatch, verified_machine, confirm_all):
    lines = ["Ø.200 ±.001", "Ø.300 ±.001", "1.000 ±.001", "1.500 ±.001", "MATERIAL: 440C ANNEALED",
             "STOCK: Ø.375 ±.0005 BAR", "UNITS: INCHES"]
    pdf = tmp_path / "print.pdf"
    pdf.write_bytes(write_pdf([("text", 100, 100 + 60 * i, line, 30) for i, line in enumerate(lines)],
                              2200, 1600, (0, 0, 0)))
    result = run(tmp_path, monkeypatch, verified_machine, demo(), sheet(), confirm_all, extra=[pdf])
    report = result.verification
    assert report.verdict == "GO", report.verdict_reasons
    assert report.by_id("drawing_text").status == report.by_id("dxf_dimensions").status == Status.PASS
    assert report.not_covered[0].startswith("Dimensions rest on one person and the PDF's text and the DXF's")


def test_a_dxf_can_be_uploaded_and_downloaded_again(tmp_path, monkeypatch, verified_machine):
    monkeypatch.setattr("swissnc.orchestrator.load_machine", lambda _: copy.deepcopy(verified_machine))
    monkeypatch.setattr("swissnc.api.app.read_settings", lambda: Settings(provider="manual"))
    drawing = sheet().render()
    with TestClient(create_app(JobStore(tmp_path / "jobs"))) as client:
        files = [("files", ("Part.DXF", drawing, "application/octet-stream")),
                 ("files", ("manifest.json", demo(Source.user).model_dump_json().encode(), "application/json"))]
        created = client.post("/api/jobs", files=files)
        assert created.status_code == 201, created.text
        url = f"/api/jobs/{created.json()['job_id']}"
        deadline = time.monotonic() + 30
        while (job := client.get(url).json())["status"] not in ("done", "failed"):
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert job["status"] == "done" and job["result"]["verification"]["verdict"] == "GO", job["error"]
        download = client.get(f"{url}/inputs/Part.DXF")
        assert download.content == drawing and download.headers["content-type"] == "image/vnd.dxf"
        assert ".dxf" in client.get("/api/config").json()["allowed_extensions"]
