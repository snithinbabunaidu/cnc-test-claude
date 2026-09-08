"""Smoke: build a plan for the O3201-derived manifest, post it, verify it. Run from repo root."""
from pathlib import Path

from swissnc.post.fanuc18itb import post_process
from swissnc.schemas import Operation, OperationPlan, ProfilePoint, RequirementsManifest
from swissnc.verify import load_machine, report_markdown, verify_program

man = RequirementsManifest.model_validate_json(Path("examples/o3201_manifest.json").read_text())
prof = [ProfilePoint(z=z, x_dia=2 * r) for z, r in man.turned_profile()]
plan = OperationPlan(machine_id="star_sv32jii_fanuc18itb", stock_protrusion_front=0.03, operations=[
    Operation(id="op1", kind="face", tool_id="1", feature_ids=["F1"], z=0.0, sfm=200, max_rpm=6000, feed_ipr=0.0015,
              description="face front"),
    Operation(id="op2", kind="rough_turn", tool_id="1", feature_ids=[], profile=prof, doc_radial=0.030,
              finish_allowance_x=0.006, finish_allowance_z=0.002, sfm=200, max_rpm=6000, feed_ipr=0.003,
              description="rough whole profile (re-enters bushing between passes)"),
    Operation(id="op3", kind="turn_profile", tool_id="1", feature_ids=["F2", "F3", "F4", "F5", "F6", "F7", "F8"],
              profile=prof, sfm=250, max_rpm=6000, feed_ipr=0.0015, description="finish profile"),
], assumptions=["smoke test plan"])
mach = load_machine("star_sv32jii_fanuc18itb")
setup = mach["setups"]["default"]
nc, cov = post_process(plan, mach, setup)
Path("examples/o3201_generated_smoke.nc").write_text(nc)
print(nc[:1800])
print("... total lines:", nc.count("\n"))
covered = {f for ids in cov.values() for f in ids}
rep = verify_program(nc, man, covered_feature_ids=covered, title="generated smoke", assume_start_at_reference=True)
md = report_markdown(rep)
import re
md = re.sub(r"(- \[warning\] N\d+: cutting at Z[^\n]*\n)+", "- [warning] ... bushing support warnings elided ...\n", md)
print(md[:6000])
Path("examples/o3201_generated_smoke.backplot.svg").write_text(rep.backplot_svg or "")
