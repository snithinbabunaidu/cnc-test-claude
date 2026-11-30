"""Known ways to get a bad program approved. The right verdict is never GO.

Each fault is planted on its own in a program that passes, and judged against a machine profile
marked verified, so the standing "machine not verified" question cannot hide a missed fault.
Add every newly found miss here.
"""
import re
from pathlib import Path

import pytest

from swissnc.planner_default import default_plan
from swissnc.post.fanuc18itb import post_process
from swissnc.requirements import inches
from swissnc.schemas import RequirementsManifest, Source, Status
from swissnc.verify import load_machine, verify_program

ROOT = Path(__file__).resolve().parents[1]
BASE = (Path(__file__).parent / "fixtures" / "simple_step_base.nc").read_text(encoding="utf-8")
MANIFEST_PATH = ROOT / "examples" / "simple_step_manifest.json"
BLOCKED = (Status.FAIL, Status.UNKNOWN, Status.UNSUPPORTED)


def load_manifest() -> RequirementsManifest:
    return inches(RequirementsManifest.model_validate_json(MANIFEST_PATH.read_text(encoding="utf-8")))


def verify(nc, machine, manifest=None):
    return verify_program(nc, manifest or load_manifest(), assume_start_at_reference=True, machine_override=machine)


# --------------------------------------------------------------------------- fault builders
def sub(text, n, old, new):
    """Replace `old` with `new` inside block N<n> only; fail loudly if nothing changes."""
    lines, hit = text.splitlines(), False
    for i, line in enumerate(lines):
        if line.startswith(f"N{n:04d} ") and old in line:
            lines[i], hit = line.replace(old, new, 1), True
    assert hit, f"fault did not apply: N{n:04d} {old}"
    return "\n".join(lines) + "\n"


def subs(*steps):
    def apply(text):
        for n, old, new in steps:
            text = sub(text, n, old, new)
        return text
    return apply


def drop(*numbers):
    def apply(text):
        keep = [l for l in text.splitlines() if not any(l.startswith(f"N{n:04d} ") for n in numbers)]
        assert len(keep) == len(text.splitlines()) - len(numbers), "fault did not apply"
        return "\n".join(keep) + "\n"
    return apply


def insert_before(n, *blocks):
    def apply(text):
        lines = text.splitlines()
        i = next(i for i, l in enumerate(lines) if l.startswith(f"N{n:04d} "))
        lines[i:i] = blocks
        return "\n".join(lines) + "\n"
    return apply


def every(old, new):
    def apply(text):
        assert old in text, f"fault did not apply: {old}"
        return text.replace(old, new)
    return apply


def shift_shoulder(dz):
    def apply(text):
        changed = text
        for n in range(350, 480, 10):
            changed = re.sub(rf"(N{n:04d} [^;]*Z)(-?\d+\.\d+)",
                             lambda m: f"{m.group(1)}{float(m.group(2)) + dz:.4f}", changed)
        assert changed != text, "fault did not apply"
        return changed
    return apply


def fault(name, caught_by, mutate):
    return pytest.param(mutate, caught_by, id=name)


FAULTS = [
    # wrong shape
    fault("diameter-0.0015-oversize", "profile", subs((330, "X0.2000", "X0.2015"), (350, "X0.2000", "X0.2015"))),
    fault("diameter-0.002-undersize", "profile", subs((330, "X0.2000", "X0.1980"), (350, "X0.2000", "X0.1980"))),
    fault("second-diameter-0.003-oversize", "profile", subs((470, "X0.3000", "X0.3030"), (480, "X0.3000", "X0.3030"))),
    fault("shoulder-0.005-long", "profile", shift_shoulder(0.005)),
    fault("shoulder-0.002-long", "profile", shift_shoulder(0.002)),
    fault("shoulder-0.005-short", "profile", shift_shoulder(-0.005)),
    fault("face-0.010-long", "coverage", subs((100, "Z0.0000", "Z-0.0100"))),
    fault("face-0.0015-long", "coverage", subs((100, "Z0.0000", "Z-0.0015"))),
    fault("last-section-stops-short", "profile", subs((480, "Z1.5080", "Z1.4080"))),
    fault("dropped-zero-in-diameter", "profile", subs((330, "X0.2000", "X0.0200"))),
    fault("finish-pass-deleted", "profile", drop(*range(350, 480, 10))),
    # motion
    fault("retract-into-bar", "collision", subs((120, "Z-0.0300", "Z0.0300"))),
    fault("clearing-move-inward", "collision", subs((210, "X0.4050", "X0.3000"))),
    fault("rapid-instead-of-feed", "collision", subs((350, "G01", "G00"))),
    # cutting conditions
    fault("one-roughing-pass-deleted", "cutting_limits", drop(230, 240, 250, 260, 270)),
    fault("all-roughing-deleted", "cutting_limits", drop(*range(180, 280, 10))),
    fault("finish-feed-10x", "cutting_limits", subs((340, "F0.0023", "F0.0230"))),
    fault("roughing-feed-10x", "cutting_limits", subs((190, "F0.0035", "F0.0350"), (240, "F0.0035", "F0.0350"))),
    fault("surface-speed-10x", "cutting_limits", subs((300, "S250", "S2500"))),
    fault("constant-speed-lost", "cutting_limits", every("G96 S250", "G97 S250")),
    fault("feed-per-minute", "cutting_limits", subs((10, "G99", "G98"))),
    fault("speed-clamp-deleted", "cutting_limits", drop(60, 140, 290)),
    fault("speed-clamp-above-machine", "spindle_feed", every("G50 S6000", "G50 S60000")),
    fault("spindle-never-started", "spindle_feed", every("M03", "")),
    fault("spindle-backwards", "machine_state", every("M03", "M04")),
    fault("coolant-never-on", "machine_state", drop(80, 160, 310)),
    fault("M08-used-for-coolant", "machine_state", every("M25", "M08")),
    # codes and setup
    fault("collet-opens-before-cut", "allowed_codes", insert_before(320, "M11;")),
    fault("unknown-subprogram", "dialect", insert_before(320, "M98 P9999;")),
    fault("M99-mid-program", "allowed_codes", insert_before(320, "M99;")),
    fault("wait-for-missing-path", "allowed_codes", insert_before(320, "M200;")),
    fault("wrong-tool-station", "model_scope", subs((40, "T100", "T200"))),
    fault("wrong-wear-offset", "machine_state", subs((50, "T01", "T02"))),
    fault("wear-offset-never-applied", "machine_state", subs((50, " T01", ""))),
    fault("metric-mode", "units_modes", subs((10, "G20", "G21"))),
    fault("nose-compensation-on", "model_scope", subs((10, "G40", "G41"))),
    # numbers read differently by the control
    fault("decimal-point-missing", "number_format", subs((360, "Z1.0000", "Z1"))),
    # words the check does not read, which the control may act on (test_unread_words.py: more, and cycles)
    fault("second-tool-call-on-the-line", "dialect", subs((40, "T100", "T100 T200"))),
    fault("second-wear-offset-on-the-line", "dialect", subs((50, "T01", "T01 T02"))),
    fault("second-diameter-on-the-line", "dialect", subs((210, "X0.4050", "X0.4050 X0.1000"))),
    fault("second-length-on-the-line", "dialect", subs((120, "Z-0.0300", "Z-0.0300 Z0.5000"))),
    fault("second-surface-speed-on-the-line", "dialect", subs((150, "S200", "S200 S2000"))),
    fault("second-feed-on-the-line", "dialect", subs((340, "F0.0023", "F0.0023 F0.0230"))),
    fault("y-axis-move", "dialect", subs((210, "X0.4050", "X0.4050 Y0.5000"))),
    fault("corner-radius-on-a-cut", "dialect", subs((480, "Z1.5080", "Z1.5080 R0.0200"))),
    fault("chamfer-word-on-a-cut", "dialect", subs((480, "Z1.5080", "Z1.5080 C0.0200"))),
    fault("travel-on-a-dwell-line", "dialect", insert_before(530, "G04 P500 Z0.5000;")),
    fault("both-feed-modes-on-one-line", "dialect", subs((10, "G99", "G99 G98"))),
    fault("coolant-behind-block-skip", "dialect", every("N0080 M25;", "/N0080 M25;")),
    # G28 returns only the axes it names, so here Z stays at the far end and the next move runs into the bar
    fault("g28-leaves-an-axis-where-it-is", "collision",
          insert_before(510, "N0502 G28 U0;", "N0504 G00 X0.2000;", "N0506 G00 X0.4550;")),
    fault("g28-goes-through-the-bar", "collision", insert_before(510, "N0502 G28 U-0.3550 W0;")),
    fault("g28-names-no-axis", "dialect", insert_before(510, "N0502 G28;")),
]


@pytest.mark.parametrize("mutate, caught_by", FAULTS)
def test_planted_fault_is_not_approved(verified_machine, mutate, caught_by):
    report = verify(mutate(BASE), verified_machine)
    assert report.verdict != "GO", "approved a program with a planted fault"
    assert report.by_id(caught_by).status in BLOCKED, f"{caught_by} did not object"


# --------------------------------------------------------------------------- the passing cases
def test_unchanged_program_is_go_on_a_verified_machine(verified_machine):
    report = verify(BASE, verified_machine)
    assert report.verdict == "GO", report.verdict_reasons


def test_unchanged_program_is_a_question_only_because_the_machine_is_unverified():
    report = verify(BASE, load_machine("star_sv32jii_fanuc18itb"))
    assert report.verdict == "QUESTION", report.verdict_reasons
    objecting = [c.id for c in report.checks if c.blocks_release and c.status in BLOCKED]
    assert objecting == ["machine_calibration"]


def test_freshly_generated_program_is_go_on_a_verified_machine(verified_machine):
    manifest = load_manifest()
    setup = verified_machine["setups"]["default"]
    nc, _ = post_process(default_plan(manifest, verified_machine, setup), verified_machine, setup)
    report = verify(nc, verified_machine, manifest)
    assert report.verdict == "GO", report.verdict_reasons


# --------------------------------------------------------------------------- reference return (G28)
@pytest.mark.parametrize("n, blocks", [
    (20, ["N0015 G28 U0 W0;"]),  # at the start, from the reference position itself
    (510, ["N0502 G28 U0 W0;"]),  # clear of the bar, both axes at once
    (510, ["N0502 G28 U0;", "N0504 G28 W0;"]),
], ids=["at-the-start", "both-axes", "one-axis-per-block"])
def test_a_clear_reference_return_is_still_go(verified_machine, n, blocks):
    report = verify(insert_before(n, *blocks)(BASE), verified_machine)
    assert report.verdict == "GO", report.verdict_reasons


def test_g28_from_an_unknown_position_is_a_question_that_names_the_block(verified_machine):
    nc = insert_before(20, "N0015 G28 U0 W0;")(BASE)
    report = verify_program(nc, load_manifest(), machine_override=verified_machine)  # as an audited program
    assert report.verdict == "QUESTION", report.verdict_reasons
    assert report.verdict_reasons == ["N0015: G28 path cannot be checked: the position before this block is not known"]


def test_g28_without_a_reference_position_is_a_question_that_names_the_block(verified_machine):
    setup = verified_machine["setups"]["default"]
    setup["initial_position_work_coords"] = setup.pop("reference_position_work_coords")
    assert verify_program(BASE, load_manifest(), machine_override=verified_machine).verdict == "GO"
    nc = insert_before(540, "N0535 G28 U0 W0;")(BASE)  # the last move: nothing after it depends on the position
    report = verify_program(nc, load_manifest(), machine_override=verified_machine)
    assert report.verdict == "QUESTION", report.verdict_reasons
    assert report.verdict_reasons == ["N0535: G28 path cannot be checked: the setup record gives no reference "
                                      "position in work coordinates"]


def test_a_two_axis_g28_that_could_hit_the_bar_is_a_question(verified_machine):
    """With the reference behind the shoulder, a straight return passes over it. One axis at a time, which
    this control may do on a G28, the tool can run into it."""
    setup = verified_machine["setups"]["default"]
    setup["initial_position_work_coords"] = setup["reference_position_work_coords"]
    setup["reference_position_work_coords"] = {"x_dia": 0.8, "z": 2.0}
    down = ["N0502 G00 Z0.5000;", "N0504 G00 X0.2000;"]  # onto the small diameter, in front of the shoulder

    def judge(*blocks):
        nc = insert_before(510, *down, *blocks)(BASE)
        return verify_program(nc, load_manifest(), machine_override=verified_machine)

    report = judge("N0506 G28 U0 W0;")
    assert report.verdict == "QUESTION", report.verdict_reasons
    assert report.by_id("collision").status == Status.UNKNOWN
    assert [f.block for f in report.by_id("collision").findings] == ["N0506"]
    report = judge("N0506 G28 U0;", "N0508 G28 W0;")  # clear in X first: each block has one path
    assert report.verdict == "GO", report.verdict_reasons


# --------------------------------------------------------------------------- misread drawings
def _shrink_diameter(features):
    features["F2"].diameter.value = 0.220


def _move_shoulder(features):
    features["F2"].z_end.value = features["F3"].z_start.value = 1.100


MISREADS = pytest.mark.parametrize("misread", [_shrink_diameter, _move_shoulder], ids=["diameter", "shoulder"])


def judge_misread(machine, misread, source):
    """The verdict on a program built from, and matching, requirements with one wrong number."""
    manifest = load_manifest()
    for feature in manifest.features:
        for dim in (feature.z_start, feature.z_end, feature.diameter):
            if dim is not None:
                dim.source = source
    misread({f.id: f for f in manifest.features})
    setup = machine["setups"]["default"]
    nc, _ = post_process(default_plan(manifest, machine, setup), machine, setup)
    return verify(nc, machine, manifest)


@MISREADS
def test_a_program_read_misread_is_not_approved(verified_machine, misread):
    report = judge_misread(verified_machine, misread, Source.drawing)
    assert report.by_id("profile").status == Status.PASS  # nothing but the confirmation stands in the way
    assert report.verdict == "QUESTION", report.verdict_reasons


# --------------------------------------------------------------------------- known gaps
@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="a person who confirms a wrong number is believed until a second reader exists (C3)")
@MISREADS
def test_a_misread_a_person_confirms_is_not_approved(verified_machine, misread):
    assert judge_misread(verified_machine, misread, Source.user).verdict != "GO"
