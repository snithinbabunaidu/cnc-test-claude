import pytest

from swissnc.nc.parser import parse_program
from swissnc.nc.interpreter import Interpreter


def run(text, machine=None):
    return Interpreter(machine or {}).run(parse_program(text))


def test_parse_words_and_comments():
    p = parse_program("%\nO0001;\nN10 G20 G18 (SAFE) G40;\nN20 G00 X0.39 Z0.05;\n%\n")
    assert p.program_number == 1
    b = p.blocks[2]
    assert b.seq == 10 and b.comments == ["SAFE"] and b.g_codes() == [20.0, 18.0, 40.0]
    assert not p.issues


def test_unrecognised_text_is_an_issue():
    p = parse_program("N10 G01 X1.0 hello;\n")
    assert any("unrecognised" in i for _, i in p.issues)


def test_absolute_and_incremental():
    r = run("N10 G20;\nN20 G00 X0.5 Z0.0;\nN30 G01 U-0.1 W0.2 F0.002;\n")
    moves = [m for m in r.motions if m.is_move()]
    assert moves[1].kind == "feed" and moves[1].end == (0.4, 0.2)


def test_g28_makes_position_unknown():
    r = run("N10 G20;\nN20 G28 U0 W0;\nN30 G00 X0.5 Z0.0;\n")
    mv = [m for m in r.motions if m.is_move()][0]
    assert mv.start is None


@pytest.mark.parametrize("words, ends_at, passes", [
    ("U0", (0.8, 1.0), [(0.8, 1.0)]),
    ("W0", (0.5, -0.25), [(0.5, -0.25)]),
    ("X0.3", (0.8, 1.0), [(0.3, 1.0), (0.8, 1.0)]),
    ("U-0.2 W0.5", (0.8, -0.25), [(0.3, 1.5), (0.8, -0.25)]),
    ("", (0.5, 1.0), []),  # G28 alone: nothing is known to move
    ("H0", (0.5, 1.0), []),  # another axis
])
def test_g28_moves_only_the_named_axes(words, ends_at, passes):
    machine = {"initial_position_work_coords": {"x_dia": 0.5, "z": 1.0},
               "reference_position_work_coords": {"x_dia": 0.8, "z": -0.25}}
    r = run(f"N10 G20;\nN20 G28 {words};\n", machine)
    assert (r.final_state.x_dia, r.final_state.z) == ends_at
    assert [m.end for m in r.motions if m.is_move()] == passes


def test_unsupported_codes_are_reported_not_skipped():
    r = run("N10 G20;\nN20 G92 X1.0 Z2.0 F0.05;\nN30 M56;\n")
    notes = [m.note for m in r.unsupported]
    assert any("G92" in n for n in notes) and any("M56" in n for n in notes)


def test_g71_g70_expand_and_skip_profile_blocks():
    prog = """N10 G20 G99;
N20 T0101;
N30 G97 S3000 M03;
N40 G00 X0.40 Z-0.03;
N50 G71 U0.02 R0.005;
N60 G71 P70 Q90 U0.002 W0.001 F0.002;
N70 G00 X0.20;
N80 G01 Z1.0;
N90 G01 X0.40;
N100 G70 P70 Q90;
N110 G00 X0.6 Z-0.1;
N120 M30;
"""
    r = run(prog)
    labels = [m.label for m in r.motions if m.is_move()]
    # profile blocks are executed only inside the cycles: N70..N90 never appear as top-level moves
    tops = [m for m in r.motions if m.is_move() and m.expanded_from is None]
    assert all(m.label not in ("N0070", "N0080", "N0090") for m in tops)
    assert any((m.expanded_from or "").startswith("G71 Type I rough pass") for m in r.motions)
    assert any((m.expanded_from or "").startswith("G70 finish") for m in r.motions)
    # last top-level move is N110 from the cycle start point
    assert tops[-1].label == "N0110" and tops[-1].start == (0.40, -0.03)
