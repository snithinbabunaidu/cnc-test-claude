"""The benchmark must state answers that its drawings really contain, and score them strictly."""
import itertools
import json

import pytest

from swissnc.bench.__main__ import main
from swissnc.bench.generate import make_case
from swissnc.bench.score import load_answer, score_case, score_run
from swissnc.partmodel import PartModel
from swissnc.schemas import Question

SEEDS = range(1, 41)


@pytest.fixture(scope="module")
def cases():
    return {seed: make_case(seed, scan=False) for seed in SEEDS}


def test_every_dimension_is_inside_the_page_and_texts_do_not_overlap(cases):
    for seed, (_, part, _, _) in cases.items():
        boxes = [d.box for d in part.dimensions]
        assert all(0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1 for x0, y0, x1, y1 in boxes), seed
        for a, b in itertools.combinations(boxes, 2):
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1], f"seed {seed}: overlap {a} {b}"


def test_the_written_dimensions_determine_every_station(cases):
    """Rebuild each Z position from the datum using only the length dimensions on the drawing."""
    for seed, (_, part, _, _) in cases.items():
        stations = sorted({s.z_start.value for s in part.segments} | {s.z_end.value for s in part.segments})
        chamfer = next((s.z_end.value for s in part.segments if s.kind.value == "chamfer"), None)
        known = {0.0} | ({chamfer} if chamfer else set())
        lengths = [d.nominal for d in part.dimensions if d.kind == "length" and not d.reference]
        for _ in stations:
            for station in stations:
                if any(abs(abs(station - k) - value) < 1e-6 for k in known for value in lengths):
                    known.add(station)
        assert {round(s, 6) for s in stations} <= {round(k, 6) for k in known}, seed


def test_segments_are_contiguous_and_end_at_the_overall_length(cases):
    for seed, (_, part, _, _) in cases.items():
        assert part.segments[0].z_start.value == 0, seed
        for before, after in zip(part.segments, part.segments[1:]):
            assert before.z_end.value == pytest.approx(after.z_start.value), seed
        if part.overall_length:
            assert part.segments[-1].z_end.value == pytest.approx(part.overall_length.value), seed


def test_cases_cover_the_variants(cases):
    facts = [f for _, _, f, _ in cases.values()]
    assert {f["units"] for f in facts} == {"in", "mm"}
    assert {f["scheme"] for f in facts} == {"baseline", "chain", "mixed"}
    assert {f["datum"] for f in facts} == {"left", "right"}
    kinds = {s.kind.value for _, part, _, _ in cases.values() for s in part.segments}
    assert kinds == {"od_cylinder", "taper", "chamfer"}


def test_a_case_is_reproducible_and_a_scan_keeps_its_boxes_on_the_text():
    first, second = make_case(7, scan=True), make_case(7, scan=True)
    assert first[0].tobytes() == second[0].tobytes() and first[1] == second[1]
    image, part = first[0], first[1]
    for d in part.dimensions:
        x0, y0, x1, y1 = d.box
        region = image.crop((int(x0 * image.width), int(y0 * image.height),
                             int(x1 * image.width) + 1, int(y1 * image.height) + 1))
        assert region.getextrema()[0] < 120, f"no ink inside the box of {d.text}"


def test_the_truth_scores_perfectly_also_after_a_manifest_round_trip(cases):
    for seed, (_, part, _, _) in cases.items():
        for answer in (part, PartModel.from_manifest(part.to_manifest())):
            score = score_case(part, answer)
            assert score.all_correct and not score.silent_error, (seed, [v for v in score.values if v.outcome != "correct"])


def _a_case():
    return make_case(1, scan=False)[1]


def test_a_wrong_diameter_is_silent_unless_flagged():
    truth = _a_case()
    answer = truth.model_copy(deep=True)
    segment = next(s for s in answer.segments if s.kind.value == "od_cylinder")
    segment.d_start.value += 0.5 if truth.units == "mm" else 0.02
    score = score_case(truth, answer)
    assert score.silent_error and {v.name for v in score.values if v.outcome == "wrong"} == {"diameter_min",
                                                                                          "diameter_max"}
    segment.d_start.confidence = 0.4
    assert not score_case(truth, answer).silent_error


def test_a_missing_segment_is_silent_unless_the_reader_asked_a_question():
    truth = _a_case()
    answer = truth.model_copy(deep=True)
    answer.segments.pop()
    assert score_case(truth, answer).silent_error
    answer.questions = [Question(id="Q1", text="The far end is unreadable. What is it?")]
    score = score_case(truth, answer)
    assert not score.silent_error and not score.all_correct


def test_an_invented_segment_is_counted():
    truth = _a_case()
    answer = truth.model_copy(deep=True)
    extra = answer.segments[-1].model_copy(deep=True)
    extra.id, extra.z_start.value, extra.z_end.value = "S99", extra.z_end.value, extra.z_end.value + 5
    answer.segments.append(extra)
    assert score_case(truth, answer).spurious_silent == 1


def test_millimetre_and_inch_answers_agree():
    truth = next(make_case(s, scan=False)[1] for s in itertools.count(1) if make_case(s, scan=False)[1].units == "mm")
    converted = truth.in_inches()
    score = score_case(truth, converted)
    assert [v.name for v in score.values if v.outcome != "correct"] == ["units"]  # the drawing is metric


def test_command_line_generates_and_scores(tmp_path, capsys):
    cases, answers = tmp_path / "cases", tmp_path / "answers"
    main(["generate", "--out", str(cases), "--count", "4", "--seed", "100"])
    answers.mkdir()
    index = json.loads((cases / "index.json").read_text())
    truth = json.loads((cases / "truth" / f"{index[0]['id']}.json").read_text())
    (answers / f"{index[0]['id']}.json").write_text(json.dumps(truth))
    part = PartModel.model_validate(truth)
    (answers / f"{index[1]['id']}.json").write_text(
        PartModel.model_validate_json((cases / "truth" / f"{index[1]['id']}.json").read_text()).to_manifest()
        .model_dump_json())
    (answers / f"{index[2]['id']}.error.txt").write_text("model timed out")
    assert load_answer(answers / f"{index[0]['id']}.json") == part
    report = score_run(cases, answers)
    assert (report["cases"], report["cases_without_answer"], report["parts_all_correct"]) == (3, 1, 2)
    main(["score", "--cases", str(cases), "--answers", str(answers), "--json", str(tmp_path / "r.json")])
    assert "Parts with at least one silent error: 0 of 3" in capsys.readouterr().out
