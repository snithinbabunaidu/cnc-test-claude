"""Checks on what the control and machine would actually do with the program text.

The geometry checks ask whether the modeled cut makes the part. These ask whether the machine
is in a safe state while it cuts, and whether every word means to the control what it means here.
"""
from __future__ import annotations

from ..nc.interpreter import InterpretResult, Motion
from ..nc.parser import Program
from ..schemas import CheckResult, Finding, Status

# Letters whose value is a length, angle or feed: the control may rescale them without a decimal point.
_DECIMAL_LETTERS = frozenset("XZUWYVHCABIKRFE")
_LENGTH_LETTERS = frozenset("XZUWYVIKR")

_CODE_REASONS = {
    8: "is C-axis ON on this control, not coolant on",
    9: "is C-axis OFF on this control, not coolant off",
    10: "closes the main collet; the shop wrapper controls the collet",
    11: "opens the main collet; the shop wrapper controls the collet",
    98: "calls a subprogram that is not part of this program",
    99: "in a main program jumps back to the start",
}
_DIRECTION = {"cw": "forward (M03)", "ccw": "reverse (M04)"}


def check_number_format(prog: Program, machine: dict) -> CheckResult:
    """A control set for incremental input reads `Z1` as 0.0001 in, not 1 in (FANUC parameter 3401 bit 0).
    Unless the machine profile confirms calculator-style input, such words are rejected."""
    mode = str(machine.get("decimal_point_input", "unknown")).lower()
    increment = float(machine.get("least_input_increment", 0.0001))
    findings = []
    if mode != "calculator":
        for block in prog.blocks:
            for word in block.words:
                if word.letter not in _DECIMAL_LETTERS or "." in word.raw or word.value == 0:
                    continue
                if word.letter in _LENGTH_LETTERS:
                    meaning = f"may be read as {word.value * increment:.4f} in instead of {word.value:g}"
                else:
                    meaning = "may be read in least input increments"
                findings.append(Finding(block=block.label,
                                        message=f"{word.letter}{word.raw} has no decimal point and {meaning}"))
    return CheckResult(
        id="number_format", title="Numbers read the same way by the control",
        status=Status.FAIL if findings else Status.PASS,
        summary=f"{len(findings)} ambiguous number(s)" if findings else "every length and feed is unambiguous",
        findings=findings, assumptions=[f"decimal point input: {mode}"])


def check_allowed_codes(prog: Program, machine: dict) -> CheckResult:
    """Only the M codes that belong in this program section may appear."""
    title = "M codes allowed in this program section"
    section = machine.get("program_scope")
    allowed = (machine.get("section_m_codes") or {}).get(section)
    if allowed is None:
        return CheckResult(id="allowed_codes", title=title, status=Status.UNKNOWN,
                           summary=f"no allowed M-code list for program section {section!r}")
    allowed = {int(code) for code in allowed}
    waits = machine.get("wait_m_code_range") or []
    findings = []
    for block in prog.blocks:
        for code in block.m_codes():
            if code in allowed:
                continue
            if code in _CODE_REASONS:
                why = _CODE_REASONS[code]
            elif len(waits) == 2 and waits[0] <= code <= waits[1]:
                why = "waits for the other path, which this program does not contain"
            else:
                why = "is not allowed in this program section"
            findings.append(Finding(block=block.label, message=f"M{code:02d} {why}"))
    return CheckResult(
        id="allowed_codes", title=title, status=Status.FAIL if findings else Status.PASS,
        summary=f"{len(findings)} code(s) not allowed" if findings else f"all M codes belong in {section}",
        findings=findings)


def check_machine_state(res: InterpretResult, machine: dict, setup: dict) -> CheckResult:
    """While cutting: spindle in the tool's direction, coolant on, the tool's own wear offset applied."""
    tools = {int(t["number"]): t for t in setup.get("tools") or []}
    coolant_required = setup.get("coolant_required", True)
    coolant_code = int(machine.get("coolant_on_m", 8))
    problems: dict[str, list[Motion]] = {}
    unknowns: dict[str, list[Motion]] = {}
    for move in res.motions:
        if move.kind not in ("feed", "arc"):
            continue
        if coolant_required and not move.coolant:
            problems.setdefault(f"cutting with coolant off (coolant on is M{coolant_code:02d} on this control)",
                                []).append(move)
        tool = tools.get(move.tool)
        if tool is None:  # reported by the simulation coverage check
            continue
        direction = tool.get("spindle")
        if direction is None:
            unknowns.setdefault(f"the setup does not say which spindle direction tool {move.tool} cuts with",
                                []).append(move)
        elif move.spindle in _DIRECTION and move.spindle != direction:
            problems.setdefault(f"spindle running {_DIRECTION[move.spindle]} but tool {move.tool} cuts "
                                f"{_DIRECTION[direction]}", []).append(move)
        wanted = tool.get("wear_offset")
        if wanted is None:
            unknowns.setdefault(f"the setup does not assign a wear offset to tool {move.tool}", []).append(move)
        elif not move.offset:
            problems.setdefault(f"tool {move.tool} cutting with no wear offset; the setup assigns {wanted:02d}",
                                []).append(move)
        elif move.offset != wanted:
            problems.setdefault(f"wear offset {move.offset:02d} applied to tool {move.tool}; the setup assigns "
                                f"{wanted:02d}", []).append(move)

    findings = [Finding(block=moves[0].label, message=f"{text} ({len(moves)} cutting move(s))")
                for text, moves in list(problems.items()) + list(unknowns.items())]
    status = Status.FAIL if problems else Status.UNKNOWN if unknowns else Status.PASS
    return CheckResult(
        id="machine_state", title="Machine state while cutting", status=status,
        summary="spindle direction, coolant and wear offset correct" if status == Status.PASS
        else f"{len(findings)} machine state problem(s)",
        findings=findings, assumptions=["tool direction, offset and coolant rules come from the setup record"])
