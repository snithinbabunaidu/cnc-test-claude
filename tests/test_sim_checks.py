from pathlib import Path

import pytest

from swissnc.nc.interpreter import Interpreter
from swissnc.nc.parser import parse_program
from swissnc.schemas import RequirementsManifest, Status
from swissnc.sim.turning2d import Stock, ToolEnvelope, TurningSimulator
from swissnc.verify import build_tools, load_machine, verify_program

EX = Path(__file__).resolve().parent.parent / "examples"


def simulate(text, tol=0.0002):
    res = Interpreter({}).run(parse_program(text))
    stock = Stock(diameter=0.375, z_front=-0.03, z_back=6.0)
    tool = ToolEnvelope.od_turning(nose_radius=0.008)
    return TurningSimulator(stock, {1: tool}, tolerance=tol).run(res.motions)


GOOD = """N10 G20 G99;
N20 T0101;
N30 G97 S3000 M03;
N40 G00 X0.40 Z-0.03;
N50 G01 Z0.0 F0.002;
N60 G01 X0.0 F0.001;
N70 G00 X0.40;
N80 G00 Z-0.03;
N90 G01 X0.30 F0.001;
N100 G01 Z1.0 F0.002;
N110 G01 X0.40;
N120 G00 X0.6;
N130 M30;
"""


def test_good_program_has_no_collisions_and_turns_diameter():
    sim = simulate(GOOD)
    assert not sim.collisions
    assert abs(sim.radius_at(0.5) - 0.15) < 1e-6
    assert abs(sim.radius_at(1.5) - 0.1875) < 1e-6


def test_rapid_into_stock_is_caught():
    bad = GOOD.replace("N70 G00 X0.40;\nN80 G00 Z-0.03;", "N70 G00 X0.40 Z0.05;")
    sim = simulate(bad)
    labels = {c.motion.label for c in sim.collisions}
    assert "N0070" in labels


def simulate_setup_tool(blocks, holder=None):
    """The setup's turning tool on a 0.375 bar, optionally with another holder box."""
    machine = load_machine("star_sv32jii_fanuc18itb")
    if holder:
        machine["setups"]["default"]["tools"][0]["holder"] = holder
    program = "N10 G20 G99;\nN20 T100;\nN30 G97 S3000 M03;\n" + "".join(
        f"N{40 + 10 * i} {block};\n" for i, block in enumerate(blocks))
    motions = Interpreter(machine).run(parse_program(program)).motions
    return TurningSimulator(Stock(diameter=0.375, z_front=-0.03, z_back=8.0), build_tools(machine)).run(motions)


# One sloping line, cut both ways. The holder sits on the -Z side of the insert, so toward -Z it travels
# ahead, into bar the insert has not reached yet, and toward +Z it follows through the insert's own cut.
HOLDERS = pytest.mark.parametrize("holder, shallow, deep, contact_z", [
    (None, "X0.30", "X0.22", 0.62),  # as set up: 0.060 above the tip
    # closer to the tip and overlapping the insert; this cut is within the depth-of-cut limit
    ({"dz_min": -1.2, "dz_max": -0.10, "dr_min": 0.02, "dr_max": 0.8}, "X0.34", "X0.31", 1.22),
], ids=["setup-holder", "close-holder"])


@HOLDERS
def test_holder_running_ahead_into_uncut_bar_is_caught(holder, shallow, deep, contact_z):
    sim = simulate_setup_tool(["G00 X0.45 Z1.5", f"G01 {shallow} F0.001", f"G01 {deep} Z-0.05 F0.002"], holder)
    hit, = sim.collisions
    assert (hit.motion.label, hit.collision_part) == ("N0060", "holder")
    assert hit.collision_depth > 0.005
    # where the holder first reaches the bar, although it is clear of the bar again by the end of the move
    assert abs(hit.first_contact[0] - contact_z) < 0.01


@HOLDERS
def test_holder_following_its_own_cut_is_clear(holder, shallow, deep, contact_z):
    sim = simulate_setup_tool([f"G00 {deep} Z-0.5", "G01 Z-0.05 F0.002", f"G01 {shallow} Z1.5 F0.002"], holder)
    assert sim.moves[-1].removed_area > 0.01
    assert not sim.collisions


def test_friend_program_o3201_is_blocked():
    nc = (EX / "o3201_friend.nc").read_text()
    man = RequirementsManifest.model_validate_json((EX / "o3201_manifest.json").read_text())
    rep = verify_program(nc, man)
    assert rep.release == Status.FAIL
    coll = rep.by_id("collision")
    assert coll.status == Status.FAIL
    assert any(f.block == "N0100" for f in coll.findings), "retract after facing must be flagged"
    assert rep.by_id("bushing_support").status in (Status.FAIL, Status.WARN)
    # Star dialect: M08/M09 are C-axis codes, T0101 is not the gang format
    notes = " ".join(f.message for c in rep.checks for f in c.findings)
    assert "M08" in notes or "C-axis" in notes


def test_mutation_units_swap_is_blocked():
    nc = (EX / "o3201_friend.nc").read_text().replace("G20", "G21")
    man = RequirementsManifest.model_validate_json((EX / "o3201_manifest.json").read_text())
    rep = verify_program(nc, man)
    assert rep.by_id("units_modes").status == Status.FAIL


def test_unmodeled_code_blocks_release():
    nc = GOOD.replace("N120 G00 X0.6;", "N120 G00 X0.6;\nN125 G92 X0.3 Z0.5 F0.05;")
    rep = verify_program(nc, None)
    assert rep.by_id("dialect").status == Status.UNSUPPORTED
    assert rep.release != Status.PASS
