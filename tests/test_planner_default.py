from pathlib import Path

from swissnc.planner_default import default_plan
from swissnc.post.fanuc18itb import post_process
from swissnc.schemas import OpKind, RequirementsManifest, Status
from swissnc.verify import load_machine, verify_program

EX = Path(__file__).resolve().parent.parent / "examples"


def _run(manifest_file: str, machine=None):
    man = RequirementsManifest.model_validate_json((EX / manifest_file).read_text())
    mach = machine or load_machine("star_sv32jii_fanuc18itb")
    setup = mach["setups"]["default"]
    plan = default_plan(man, mach, setup)
    nc, cov = post_process(plan, mach, setup)
    covered = {f for ids in cov.values() for f in ids}
    unf = {fid: "declared" for fid in plan.unfulfilled_feature_ids}
    rep = verify_program(nc, man, covered_feature_ids=covered, assume_start_at_reference=True, unfulfilled=unf,
                         machine_override=mach)
    return man, plan, nc, rep


def test_simple_step_part_releases_without_a_model(verified_machine):
    man, plan, nc, rep = _run("simple_step_manifest.json", verified_machine)
    assert [o.kind for o in plan.operations] == [OpKind.face, OpKind.rough_turn, OpKind.turn_profile]
    assert plan.unfulfilled_feature_ids == []
    assert rep.release == Status.PASS, rep.release_reasons
    assert rep.verdict == "GO"


def test_pin_declares_what_the_od_tool_cannot_make():
    man, plan, nc, rep = _run("o3201_manifest.json")
    # the neck (F5) and the tail behind the flange (F8) start at +Z-facing shoulders; F9 is the cut-off
    assert set(plan.unfulfilled_feature_ids) >= {"F5", "F8", "F9"}
    assert rep.by_id("collision").status == Status.PASS
    assert rep.by_id("profile").status in (Status.PASS, Status.WARN), rep.by_id("profile").findings
    cov = rep.by_id("coverage")
    assert cov.status == Status.FAIL and "declared unfulfilled" in cov.summary
    # the program itself is emitted and parseable
    assert "M30" in nc and "T100" in nc
