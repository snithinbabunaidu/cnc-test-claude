from pathlib import Path

from swissnc.nc.interpreter import Interpreter
from swissnc.nc.parser import parse_program
from swissnc.schemas import RequirementsManifest, Status
from swissnc.sim.turning2d import Stock, ToolEnvelope, TurningSimulator
from swissnc.verify import verify_program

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
