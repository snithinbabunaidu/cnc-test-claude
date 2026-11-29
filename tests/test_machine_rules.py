"""The rules behind the verdict, one behaviour at a time."""
from pathlib import Path

from swissnc.checks.limits import held_depth
from swissnc.requirements import inches
from swissnc.schemas import CheckResult, RequirementsManifest, Status
from swissnc.verify import decide_verdict, verify_program

from test_fault_injection import BASE, drop, insert_before, load_manifest, subs, verify

ROOT = Path(__file__).resolve().parents[1]


def test_verdict_prefers_no_go_over_question_and_question_over_go():
    def check(status, blocks=True):
        return CheckResult(id="c", title="C", status=status, blocks_release=blocks)

    assert decide_verdict([check(Status.PASS), check(Status.WARN)])[0] == "GO"
    assert decide_verdict([check(Status.PASS), check(Status.UNKNOWN)])[0] == "QUESTION"
    assert decide_verdict([check(Status.UNSUPPORTED), check(Status.FAIL)])[0] == "NO_GO"
    assert decide_verdict([check(Status.FAIL, blocks=False), check(Status.PASS)])[0] == "GO"


def test_whole_numbers_are_accepted_when_the_control_is_confirmed_to_read_them_that_way(verified_machine):
    verified_machine["decimal_point_input"] = "calculator"
    report = verify(subs((360, "Z1.0000", "Z1"))(BASE), verified_machine)
    assert report.by_id("number_format").status == Status.PASS
    assert report.verdict == "GO", report.verdict_reasons


def test_zero_without_a_decimal_point_is_not_ambiguous(verified_machine):
    report = verify(subs((100, "Z0.0000", "Z0"))(BASE), verified_machine)
    assert report.by_id("number_format").status == Status.PASS


def test_collar_left_just_past_a_shoulder_is_not_hidden_by_the_corner_fillet(verified_machine):
    # material left on the diameter just past the 1.000 shoulder, within 0.010 in of it
    nc = drop(*range(360, 480, 10))(BASE)
    nc = insert_before(480, "G01 X0.3500 Z1.0000;", "G01 X0.3500 Z1.0200;", "G01 X0.3000 Z1.0201;")(nc)
    report = verify(nc, verified_machine)
    assert report.by_id("profile").status == Status.FAIL, report.by_id("profile").findings
    assert report.verdict == "NO_GO"


def test_rapid_that_only_clears_a_nominal_bar_is_caught_on_the_largest_bar(verified_machine):
    # X0.3748 clears a 0.3750 bar within the contact tolerance but not a 0.3755 bar
    nc = insert_before(510, "G00 Z1.6000;", "G00 X0.3748;", "G00 Z2.0000;", "G00 X0.4550;")(BASE)
    report = verify(nc, verified_machine)
    assert report.by_id("collision").status == Status.FAIL
    manifest = load_manifest()
    manifest.stock_diameter.plus = 0.0
    verified_machine["setups"]["default"]["stock_tolerance"] = 0.0
    assert verify(nc, verified_machine, manifest).by_id("collision").status == Status.PASS


def test_finish_cycle_without_its_own_feed_is_a_question():
    program = """N10 G20 G99;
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
    report = verify_program(program, None)
    dialect = report.by_id("dialect")
    assert dialect.status == Status.UNKNOWN
    assert any("G70" in f.message for f in dialect.findings)
    with_feed = program.replace("N80 G01 Z1.0;", "N80 G01 Z1.0 F0.0015;")
    assert verify_program(with_feed, None).by_id("dialect").status == Status.PASS


def test_unknown_material_is_a_question(verified_machine):
    manifest = load_manifest()
    manifest.material = "mystery alloy"
    report = verify(BASE, verified_machine, manifest)
    assert report.by_id("cutting_limits").status == Status.UNKNOWN
    assert report.verdict == "QUESTION"
    assert any("cutting limits" in r for r in report.verdict_reasons)


def test_shoulder_arrival_is_not_counted_as_a_deep_cut(verified_machine):
    from swissnc.nc.interpreter import Interpreter
    from swissnc.nc.parser import parse_program
    from swissnc.sim.turning2d import Stock, TurningSimulator
    from swissnc.verify import build_tools

    setup = verified_machine["setups"]["default"]
    machine = dict(verified_machine, initial_position_work_coords=setup["reference_position_work_coords"])
    motions = Interpreter(machine).run(parse_program(BASE)).motions
    sim = TurningSimulator(Stock(diameter=0.3755, z_front=-0.03, z_back=8.0), build_tools(machine),
                           keep_history=True).run(motions)
    finish = next(m for m in sim.moves if m.motion.label == "N0350")
    kind, depth = held_depth(finish, hold=0.020)
    assert kind == "radial" and 0.025 < depth < 0.030  # the pass takes 0.0275 and meets 0.0875 at the shoulder


def test_o3201_stays_no_go():
    nc = (ROOT / "examples" / "o3201_friend.nc").read_text()
    manifest = inches(RequirementsManifest.model_validate_json(
        (ROOT / "examples" / "o3201_manifest.json").read_text()))
    report = verify_program(nc, manifest)
    assert report.verdict == "NO_GO"
    assert report.by_id("allowed_codes").status == Status.FAIL  # M08/M09 are C-axis codes here
