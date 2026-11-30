"""What a line the control runs says and the check does not read is reported, so it cannot get a go."""
from pathlib import Path

import pytest

from swissnc.nc.interpreter import Interpreter
from swissnc.nc.parser import parse_program

FRIEND = Path(__file__).resolve().parents[1] / "examples" / "o3201_friend.nc"
CYCLE = """N10 G20 G99;
N20 T0101;
N30 G97 S3000 M03;
N40 G00 X0.40 Z-0.03;
N50 G71 U0.02 R0.005;
N60 G71 P70 Q90 U0.002 W0.001 F0.002;
N70 G00 X0.20;
N80 G01 Z1.0 F0.0015;
N90 G01 X0.40;
N100 G70 P70 Q90;
N110 G00 X0.6 Z-0.1;
N120 M30;
"""
START = "N10 G20 G99;\nN20 G00 X0.2000 Z0.0000;\n"


def reported(program: str) -> list[str]:
    run = Interpreter({}).run(parse_program(program))
    return [f"{m.label}: {m.note}" for m in run.motions if m.kind in ("unsupported", "uncertain")]


@pytest.mark.parametrize("line, added", [
    ("N20 T0101;", "T0202"),
    ("N40 G00 X0.40 Z-0.03;", "U0.01"),
    ("N50 G71 U0.02 R0.005;", "T0202"),
    ("N50 G71 U0.02 R0.005;", "M05"),
    ("N50 G71 U0.02 R0.005;", "G96"),
    ("N60 G71 P70 Q90 U0.002 W0.001 F0.002;", "S3000"),
    ("N60 G71 P70 Q90 U0.002 W0.001 F0.002;", "M05"),
    ("N70 G00 X0.20;", "T0202"),
    ("N80 G01 Z1.0 F0.0015;", "M05"),
    ("N80 G01 Z1.0 F0.0015;", "R0.01"),
    ("N80 G01 Z1.0 F0.0015;", "Z0.5"),
    ("N80 G01 Z1.0 F0.0015;", "G04"),
    ("N100 G70 P70 Q90;", "M05"),
    ("N100 G70 P70 Q90;", "T0202"),
    ("N100 G70 P70 Q90;", "F0.01"),
    ("N110 G00 X0.6 Z-0.1;", "B1.0"),
    ("N120 M30;", "H1.0"),
])
def test_an_added_word_is_reported_once(line, added):
    assert line in CYCLE
    found = reported(CYCLE.replace(line, f"{line[:-1]} {added};"))
    label = f"N{int(line.split()[0][1:]):04d}"
    assert len([f for f in found if f.startswith(label) and f"{added} " in f]) == 1, found


def test_a_program_that_says_only_what_is_read_reports_nothing():
    assert reported(CYCLE) == []
    friend = reported(FRIEND.read_text(encoding="utf-8"))
    assert not [f for f in friend if "not read" in f or "which one" in f or "block skip" in f], friend


@pytest.mark.parametrize("lines", [
    "N30 G03 X0.3000 Z0.0500 R0.0500 F0.002;",
    "N30 G03 X0.3000 Z0.0500 I0.0500 K0.0000 F0.002;",
    "N30 G03 X0.3000 Z0.0500 R0.0500 F0.002;\nN40 X0.3500 Z0.0750 R0.0250;",
    "N30 G04 X0.5;",
    "N30 G04 U0.5;",
    "N30 G04 P500;",
    "N30 G28 U0 W0;",
    "N30 G50 S5000;",
    "N30 G96 S200 M03 M08;",
])
def test_ordinary_lines_report_nothing(lines):
    assert reported(START + lines) == []


@pytest.mark.parametrize("lines, said", [
    ("N30 G03 X0.3000 Z0.0500 R0.0500 I0.0500 F0.002;", "I0.0500 is not read"),
    ("N30 G02 I-0.0500 F0.002;", "I-0.0500 is not read"),  # a full circle: no X or Z
    ("N30 G01 X0.3000 K-0.0100 F0.002;", "K-0.0100 is not read"),
    ("N30 G04 X0.5 P500;", "P500 is not read by the check: it already took X0.5"),
    ("N30 G50 S5000 X0.5000 Z0.1000;", "G50 coordinate system preset"),
    ("N30 G96 G97 S200 M03;", "G96 and G97 on one line"),
    ("N30 G40 G42;", "G40 and G42 on one line"),
    ("N30 N31 M05;", "N31 is not read"),
    ("/N30 M05;", "block skip"),
])
def test_unclear_lines_are_reported(lines, said):
    found = reported(START + lines)
    assert any(said in f for f in found), found


def test_block_skip_inside_a_cycle_is_reported():
    found = reported(CYCLE.replace("N90 G01 X0.40;", "/N90 G01 X0.40;"))
    assert found == ["N0090: block skip '/': checked only as the program runs with the skip switch off"]


def test_a_cycle_without_a_finish_pass_reports_its_profile_too():
    program = CYCLE.replace("N100 G70 P70 Q90;\n", "").replace("N80 G01 Z1.0 F0.0015;", "N80 G32 Z1.0 F0.0015;")
    assert any("G32 inside a G70/G71 profile" in f for f in reported(program))


def test_a_motion_code_on_a_reference_return_line_still_sets_the_mode():
    run = Interpreter({}).run(parse_program("N10 G20;\nN20 G01 X0.5 Z0.0 F0.002;\nN30 G00 G28 U0 W0;\n"
                                            "N40 X0.6 Z-0.1;\n"))
    assert [m.kind for m in run.motions if m.label == "N0040"] == ["rapid"]
