from pathlib import Path

from swissnc.post.fanuc18itb import compensate_tip_path, post_process
from swissnc.schemas import Operation, OperationPlan, ProfilePoint, RequirementsManifest, Status
from swissnc.verify import load_machine, verify_program

EX = Path(__file__).resolve().parent.parent / "examples"


def _plan(prof):
    return OperationPlan(machine_id="star_sv32jii_fanuc18itb", stock_protrusion_front=0.03, operations=[
        Operation(id="op1", kind="face", tool_id="1", feature_ids=["F1"], z=0.0, sfm=200, max_rpm=6000, feed_ipr=0.0015),
        Operation(id="op2", kind="rough_turn", tool_id="1", profile=prof, doc_radial=0.030, finish_allowance_x=0.006,
                  finish_allowance_z=0.002, sfm=200, max_rpm=6000, feed_ipr=0.003),
        Operation(id="op3", kind="turn_profile", tool_id="1", feature_ids=["F2"], profile=prof, sfm=250, max_rpm=6000, feed_ipr=0.0015),
    ])


def test_compensation_keeps_cylinders_and_faces_exact():
    prof = [(0.0, 0.10), (1.0, 0.10), (1.0, 0.15), (1.5, 0.15)]
    tip = compensate_tip_path(prof, 0.008)
    # a point on the first cylinder far from corners is at the programmed radius
    mid = min(tip, key=lambda p: abs(p[0] - 0.5))
    assert abs(mid[1] - 0.10) < 1e-4
    # the -Z-facing wall at z=1.0 is climbed at z=1.0 (tip z), not shifted
    wall = [p for p in tip if abs(p[0] - 1.0) < 1e-6]
    assert wall, "vertical wall must be present in the tip path"


def test_generated_program_is_collision_free_and_uses_star_codes():
    prof = [ProfilePoint(z=0.0, x_dia=0.200), ProfilePoint(z=1.0, x_dia=0.200), ProfilePoint(z=1.0, x_dia=0.300),
            ProfilePoint(z=1.5, x_dia=0.300)]
    mach = load_machine("star_sv32jii_fanuc18itb")
    nc, cov = post_process(_plan(prof), mach, mach["setups"]["default"])
    assert "M25" in nc and "M08" not in nc  # Star coolant code
    assert "T100" in nc and "T0101" not in nc  # Star gang tool call
    assert "(" not in nc.replace("(", "", 1) or all(line.count("(") <= 1 for line in nc.splitlines())
    rep = verify_program(nc, None, assume_start_at_reference=True)
    assert rep.by_id("syntax").status == Status.PASS
    assert rep.by_id("collision").status == Status.PASS
    assert rep.by_id("positions").status == Status.PASS
    assert rep.by_id("spindle_feed").status == Status.PASS


def test_generated_program_hits_a_simple_profile_within_tolerance():
    man = RequirementsManifest.model_validate_json((EX / "simple_step_manifest.json").read_text())
    prof = [ProfilePoint(z=z, x_dia=2 * r) for z, r in man.turned_profile()]
    mach = load_machine("star_sv32jii_fanuc18itb")
    nc, cov = post_process(_plan(prof), mach, mach["setups"]["default"])
    rep = verify_program(nc, man, covered_feature_ids={f for ids in cov.values() for f in ids} | {"F1"},
                         assume_start_at_reference=True)
    prof_check = rep.by_id("profile")
    assert prof_check.status in (Status.PASS, Status.WARN), prof_check.findings
    assert rep.by_id("collision").status == Status.PASS
