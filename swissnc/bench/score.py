"""Compare what a drawing reader answered with the truth, value by value.

The number that matters is the silent error: a wrong, missing or invented value that the reader did
not flag (low confidence, assumed, or covered by a question). Flagged values reach a person; silent
ones would flow into a program. Everything is compared in inches, to 0.00005 in. Diameters of
cylinders are compared by their acceptance limits, so "limits" and "plus/minus" styles agree.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ..partmodel import PartModel, Segment
from ..schemas import Dim, FeatureKind, RequirementsManifest, Source

TOLERANCE_IN = 5e-5
LOW_CONFIDENCE = 0.7


@dataclass
class ValueResult:
    name: str  # field, e.g. "diameter_max"
    outcome: str  # correct | wrong | missing
    flagged: bool = False
    truth: object = None
    answer: object = None


@dataclass
class CaseScore:
    values: list[ValueResult] = field(default_factory=list)
    spurious_silent: int = 0
    spurious_flagged: int = 0
    answered: bool = True

    @property
    def all_correct(self) -> bool:
        return all(v.outcome == "correct" for v in self.values) and not (self.spurious_silent or self.spurious_flagged)

    @property
    def silent_error(self) -> bool:
        return self.spurious_silent > 0 or any(v.outcome != "correct" and not v.flagged for v in self.values)


def load_answer(path: Path) -> PartModel:
    """An answer file is either a RequirementsManifest (what today's readers produce) or a PartModel."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "features" in data:
        return PartModel.from_manifest(RequirementsManifest.model_validate(data))
    return PartModel.model_validate(data)


def _text_matches(truth: str, answer: str) -> bool:
    plain = lambda s: re.sub(r"[^A-Z0-9]", "", s.upper())
    return bool(plain(answer)) and plain(truth) in plain(answer)


def _uncertain(value: Dim | None) -> bool:
    return value is not None and (value.source == Source.assumed or value.confidence < LOW_CONFIDENCE)


def _segment_questioned(answer: PartModel, segment: Segment) -> bool:
    open_on_feature = segment.source_feature is not None and bool(segment.source_feature.open_questions)
    return open_on_feature or any(segment.id in q.feature_ids for q in answer.questions)


def _match_segments(truth: PartModel, answer: PartModel) -> dict[int, int]:
    """Pair each true segment with the answered one covering most of it (at least half)."""
    pairs = []
    for i, t in enumerate(truth.segments):
        length = max(t.z_end.value - t.z_start.value, 1e-9)
        for j, a in enumerate(answer.segments):
            overlap = min(t.z_end.value, a.z_end.value) - max(t.z_start.value, a.z_start.value)
            if overlap / length >= 0.5:
                kind_penalty = 0 if t.kind == a.kind else 1
                pairs.append((-overlap / length, kind_penalty, abs(a.z_start.value - t.z_start.value), i, j))
    matched, used = {}, set()
    for *_, i, j in sorted(pairs):
        if i not in matched and j not in used:
            matched[i] = j
            used.add(j)
    return matched


def _segment_values(segment: Segment) -> dict[str, tuple[float, Dim]]:
    values = {"z_start": (segment.z_start.value, segment.z_start), "z_end": (segment.z_end.value, segment.z_end)}
    if segment.kind in (FeatureKind.taper, FeatureKind.chamfer):
        values["taper_start_diameter"] = (segment.d_start.value, segment.d_start)
        values["taper_end_diameter"] = (segment.d_end.value, segment.d_end)
    else:
        d = segment.d_start
        values["diameter_min"] = (d.value - d.minus, d)
        values["diameter_max"] = (d.value + d.plus, d)
    return values


def score_case(truth: PartModel, answer: PartModel | None) -> CaseScore:
    drawing_units = truth.units
    truth = truth.in_inches()
    if answer is None:  # no usable answer: nothing can be approved, so every value counts as flagged
        score = CaseScore(answered=False)
        count = 3 + (2 if truth.stock_diameter else 0) + (1 if truth.overall_length else 0)  # units, material x2
        count += sum(len(_segment_values(s)) for s in truth.segments)
        score.values = [ValueResult("no answer", "missing", flagged=True) for _ in range(count)]
        return score

    units = answer.units
    answer = answer.in_inches()
    blocked = any(q.blocking for q in answer.questions)
    score = CaseScore()

    def judge(name, truth_value, answer_value, flagged, same):
        outcome = "missing" if answer_value is None else "correct" if same else "wrong"
        score.values.append(ValueResult(name, outcome, outcome != "correct" and flagged, truth_value, answer_value))

    judge("units", drawing_units, units, blocked, units == drawing_units)
    for name in ("material", "material_condition"):
        given = getattr(answer, name) or None
        judge(name, getattr(truth, name), given, blocked,
              given is not None and _text_matches(getattr(truth, name), given))

    close = lambda a, b: abs(a - b) <= TOLERANCE_IN
    if truth.stock_diameter:
        t, a = truth.stock_diameter, answer.stock_diameter
        for name, pick in (("stock_min", lambda d: d.value - d.minus), ("stock_max", lambda d: d.value + d.plus)):
            judge(name, pick(t), pick(a) if a else None, _uncertain(a) if a else blocked,
                  a is not None and close(pick(t), pick(a)))
    if truth.overall_length:
        a = answer.overall_length
        judge("overall_length", truth.overall_length.value, a.value if a else None, _uncertain(a) if a else blocked,
              a is not None and close(truth.overall_length.value, a.value))

    matched = _match_segments(truth, answer)
    for i, segment in enumerate(truth.segments):
        j = matched.get(i)
        found = answer.segments[j] if j is not None else None
        # compare with the truth's kind, so a taper answered as a cylinder is judged on its diameters
        given = _segment_values(found.model_copy(update={"kind": segment.kind})) if found else {}
        for name, (value, _) in _segment_values(segment).items():
            if found is None:
                judge(name, value, None, blocked, False)
                continue
            other, dim = given[name]
            judge(name, value, other, _uncertain(dim) or _segment_questioned(answer, found), close(value, other))

    for j, extra in enumerate(answer.segments):
        if j not in matched.values():
            if _segment_questioned(answer, extra) or _uncertain(extra.d_start) or _uncertain(extra.z_end):
                score.spurious_flagged += 1
            else:
                score.spurious_silent += 1
    return score


def summarize(scores: list[CaseScore]) -> dict:
    outcomes = Counter()
    by_field: dict[str, Counter] = {}
    for s in scores:
        for v in s.values:
            key = v.outcome if v.outcome == "correct" else f"{v.outcome}_{'flagged' if v.flagged else 'silent'}"
            outcomes[key] += 1
            if v.name != "no answer":
                by_field.setdefault(v.name, Counter())[key] += 1
    total = sum(outcomes.values())
    return {
        "cases": len(scores),
        "cases_without_answer": sum(not s.answered for s in scores),
        "values": total,
        **{k: outcomes[k] for k in ("correct", "wrong_flagged", "wrong_silent", "missing_flagged", "missing_silent")},
        "invented_segments_silent": sum(s.spurious_silent for s in scores),
        "invented_segments_flagged": sum(s.spurious_flagged for s in scores),
        "values_correct_share": outcomes["correct"] / total if total else 0.0,
        "parts_all_correct": sum(s.all_correct for s in scores),
        "parts_with_silent_error": sum(s.silent_error for s in scores),
        "by_field": {name: {"correct": c["correct"], "total": sum(c.values()),
                            "silent": c["wrong_silent"] + c["missing_silent"]}
                     for name, c in sorted(by_field.items())},
    }


def score_run(cases: Path, answers: Path, limit: int | None = None) -> dict:
    """Score every case that was attempted: it has an answer file, or an error file from the reader."""
    cases, answers = Path(cases), Path(answers)
    index = json.loads((cases / "index.json").read_text(encoding="utf-8"))
    scores, groups, unreadable = [], {}, []
    for entry in index:
        answer_path = answers / f"{entry['id']}.json"
        if not answer_path.exists() and not (answers / f"{entry['id']}.error.txt").exists():
            continue
        truth = PartModel.model_validate_json((cases / "truth" / f"{entry['id']}.json").read_text(encoding="utf-8"))
        answer = None
        if answer_path.exists():
            try:
                answer = load_answer(answer_path)
            except (ValueError, KeyError) as problem:
                unreadable.append(f"{entry['id']}: {problem}"[:300])
        result = score_case(truth, answer)
        scores.append(result)
        for group in ("scan" if entry["scan"] else "clean", entry["units"], entry["scheme"]):
            groups.setdefault(group, []).append(result)
        if limit and len(scores) >= limit:
            break
    report = summarize(scores)
    report["cases_in_set"] = len(index)
    report["unreadable_answers"] = unreadable
    report["groups"] = {name: {k: v for k, v in summarize(members).items() if k != "by_field"}
                        for name, members in sorted(groups.items())}
    return report


def format_report(report: dict) -> str:
    lines = [
        f"Cases scored: {report['cases']} of {report['cases_in_set']} (without a usable answer: "
        f"{report['cases_without_answer']})",
        f"Values: {report['values']}   correct {report['correct']} ({report['values_correct_share']:.1%})",
        f"  wrong:   {report['wrong_silent']} silent, {report['wrong_flagged']} flagged",
        f"  missing: {report['missing_silent']} silent, {report['missing_flagged']} flagged",
        f"  invented segments: {report['invented_segments_silent']} silent, "
        f"{report['invented_segments_flagged']} flagged",
        f"Parts entirely correct: {report['parts_all_correct']} of {report['cases']}",
        f"Parts with at least one silent error: {report['parts_with_silent_error']} of {report['cases']}",
        "", "Field                  correct / total   silent errors",
    ]
    for name, f in report["by_field"].items():
        lines.append(f"{name:22s} {f['correct']:6d} / {f['total']:<6d}   {f['silent']}")
    lines.append("")
    for name, g in report["groups"].items():
        lines.append(f"{name:10s} {g['values_correct_share']:.1%} of values correct, "
                     f"{g['parts_with_silent_error']}/{g['cases']} parts with a silent error")
    return "\n".join(lines)
