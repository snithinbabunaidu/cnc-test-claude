"""Modal interpreter for FANUC 16i/18i-TB style lathe programs (G-code system A).

It turns a parsed Program into a flat list of Motion events (rapid, feed, arc,
dwell, tool change, spindle, coolant, reference return, end, unsupported).
Canned cycles G71/G70 are *expanded* into the primitive moves the control would
make, under explicitly documented assumptions (see the G71 docstring).

Conventions:
* X words are diameters (diameter programming). Internally we keep the
  programmed diameter (x_dia); the simulator converts to radius.
* Z is the programmed workpiece Z. On a Swiss-type machine Z0 is the finished
  front face and +Z runs toward the guide bushing (into the bar).
* U/W are incremental X (diameter) and Z per G-code system A. G90/G91 are NOT
  absolute/incremental in system A (G90 is a turning cycle) and are reported as
  UNSUPPORTED rather than guessed.

Anything the interpreter does not model is emitted as an `unsupported` event and
is never silently skipped; the verifier turns these into UNSUPPORTED results. That
covers single words too: on every line the control runs, a word the interpreter does
not read (an unknown letter, a second word for one place, a code on a cycle line)
is reported, because the control may act on it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Literal

from .parser import Block, Program

MotionKind = Literal[
    "rapid", "feed", "arc", "dwell", "tool_change", "spindle", "coolant",
    "ref_return", "end", "unsupported", "uncertain", "note",
]


@dataclass
class ModalState:
    units: str = "unknown"  # "inch" | "mm" | "unknown"  (G20/G21)
    plane: str = "G18"
    motion: str | None = None  # "G00","G01","G02","G03"
    feed_mode: str = "G99"  # G98 per minute, G99 per revolution
    comp: str = "G40"  # G40/G41/G42
    css: bool = False  # G96 constant surface speed
    s_value: float | None = None  # programmed S (rpm or sfm depending on css)
    s_clamp_rpm: float | None = None  # G50 S
    spindle: str = "stop"  # stop|cw|ccw
    coolant: bool = False
    feed: float | None = None
    tool: int | None = None
    offset: int | None = None
    x_dia: float | None = None  # current programmed X (diameter)
    z: float | None = None
    position_known: bool = False


@dataclass
class Motion:
    kind: MotionKind
    block: Block
    start: tuple[float, float] | None = None  # (x_dia, z)
    end: tuple[float, float] | None = None
    feed: float | None = None
    feed_mode: str | None = None
    css: bool | None = None
    s_value: float | None = None
    s_clamp_rpm: float | None = None
    spindle: str | None = None
    tool: int | None = None
    offset: int | None = None  # wear offset in effect
    coolant: bool | None = None
    comp: str | None = None
    arc: dict | None = None  # {"cw": bool, "center": (x_dia, z), "radius": r}
    expanded_from: str | None = None  # e.g. "G71 rough pass 3 of 9"
    note: str | None = None
    state: ModalState | None = None  # snapshot after this event
    path_unconfirmed: bool = False  # a rapid on X and Z that the control may not make in a straight line
    unchecked: str | None = None  # ref_return only: why its path could not be checked

    @property
    def label(self) -> str:
        return self.block.label

    def is_move(self) -> bool:
        return self.kind in ("rapid", "feed", "arc")


@dataclass
class InterpretResult:
    motions: list[Motion]
    final_state: ModalState
    notes: list[str] = field(default_factory=list)

    @property
    def unsupported(self) -> list[Motion]:
        return [m for m in self.motions if m.kind == "unsupported"]


# G-code system A modal groups we model. Anything else -> unsupported.
_MOTION_G = {0.0: "G00", 1.0: "G01", 2.0: "G02", 3.0: "G03"}
_KNOWN_G = {
    0.0, 1.0, 2.0, 3.0, 4.0, 18.0, 20.0, 21.0, 28.0, 40.0, 41.0, 42.0, 50.0,
    70.0, 71.0, 80.0, 96.0, 97.0, 98.0, 99.0,
}
# Codes that cannot both apply to one line. Which of two the control would use is not confirmed.
_G_GROUPS = ((0.0, 1.0, 2.0, 3.0), (4.0, 28.0, 50.0, 70.0, 71.0), (20.0, 21.0), (40.0, 41.0, 42.0),
             (96.0, 97.0), (98.0, 99.0))
_PROFILE_G = (0.0, 1.0, 2.0, 3.0, 40.0, 41.0, 42.0)  # read between the P and Q blocks of G71 and G70


_GENERIC_M = {
    0: {"name": "program stop", "effect": "program_stop"},
    1: {"name": "optional stop", "effect": "program_stop"},
    2: {"name": "program end", "effect": "program_end"},
    30: {"name": "program end", "effect": "program_end"},
    3: {"name": "spindle CW", "effect": "spindle_cw"},
    4: {"name": "spindle CCW", "effect": "spindle_ccw"},
    5: {"name": "spindle stop", "effect": "spindle_stop"},
    8: {"name": "coolant on", "effect": "coolant_on"},
    9: {"name": "coolant off", "effect": "coolant_off"},
}


class Interpreter:
    def __init__(self, machine: dict | None = None):
        self.machine = machine or {}
        self.extra_m = {int(k): v for k, v in (self.machine.get("m_codes") or {}).items()}
        self.g71_type2 = self.machine.get("g71_type2_supported", "unknown")

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _pos(st: ModalState) -> tuple[float, float] | None:
        if st.x_dia is None or st.z is None:
            return None
        return (st.x_dia, st.z)

    @staticmethod
    def _target(blk: Block, st: ModalState) -> tuple[float | None, float | None, bool]:
        """Resolve X/Z/U/W words into an absolute (x_dia, z). Returns (x, z, moved)."""
        x = st.x_dia
        z = st.z
        moved = False
        if blk.has("X"):
            x = blk.get("X").value
            moved = True
        if blk.has("U"):
            x = None if x is None else x + blk.get("U").value
            moved = True
        if blk.has("Z"):
            z = blk.get("Z").value
            moved = True
        if blk.has("W"):
            z = None if z is None else z + blk.get("W").value
            moved = True
        return x, z, moved

    @staticmethod
    def _arc_places(blk: Block, motion: str | None) -> tuple[str, ...]:
        """The words that shape an arc: R, or else I and K. On any other line they would mean something else."""
        if motion not in ("G02", "G03") or not any(blk.has(letter) for letter in "XZUW"):
            return ()
        return ("R",) if blk.has("R") else ("I", "K")

    @staticmethod
    def _audit(blk: Block, places: tuple[str, ...], g_read: tuple[float, ...] | None = None,
               m_read: bool = True, where: str = "") -> list[Motion]:
        """Events for what a line the control runs says and the check does not read, so it cannot pass.
        Each entry of `places` takes one word ("XU": an X or a U). G and M words may repeat; where only some
        G codes, or no M codes, are read, `g_read` and `m_read` say so."""
        events: list[Motion] = []
        if blk.block_skip:
            events.append(Motion("uncertain", blk, note=(
                "block skip '/': checked only as the program runs with the skip switch off")))
        taken: dict[str, str] = {}
        for word in blk.words:
            name = f"{word.letter}{word.raw}"
            if word.letter == "G":
                read = g_read is None or word.value in g_read
            elif word.letter == "M":
                read = m_read
            else:
                place = next((p for p in places if word.letter in p), None)
                if place in taken:
                    events.append(Motion("unsupported", blk, note=(
                        f"{name} is not read by the check: it already took {taken[place]} on this line")))
                    continue
                read = place is not None
                if read:
                    taken[place] = name
            if not read:
                events.append(Motion("unsupported", blk, note=f"{name}{where} is not read by the check"))
        for group in _G_GROUPS:
            together = sorted({g for g in blk.g_codes() if g in group})
            if len(together) > 1:
                codes = " and ".join(f"G{g:g}" for g in together)
                events.append(Motion("unsupported", blk, note=(
                    f"{codes} on one line: which one the control uses is not confirmed")))
        return events

    def _audit_profile(self, pblocks: list[Block]) -> list[Motion]:
        """_audit for the blocks of a cycle's profile, once each although G71 and G70 both run them."""
        events: list[Motion] = []
        motion = "G01"
        for b in pblocks:
            for g in b.g_codes():
                motion = _MOTION_G.get(g, motion)
            if b.line_no in self._audited_profile:
                continue
            self._audited_profile.add(b.line_no)
            # F and S: G71 ignores them between P and Q, as the control does; G70 reads them
            events += self._audit(b, ("XU", "ZW", "F", "S") + self._arc_places(b, motion), g_read=_PROFILE_G,
                                  m_read=False, where=" inside a G70/G71 profile")
        return events

    # ------------------------------------------------------------------ main
    def run(self, prog: Program) -> InterpretResult:
        st = ModalState()
        out: list[Motion] = []
        notes: list[str] = []
        self._audited_profile: set[int] = set()  # line numbers
        # Where are the axes when the program starts? Only the setup record can say.
        start = self.machine.get("initial_position_work_coords")
        if start:
            st.x_dia, st.z = float(start["x_dia"]), float(start["z"])
            st.position_known = True
            notes.append(f"initial position X{st.x_dia} Z{st.z} taken from the setup record (assumption)")
        blocks = prog.blocks
        i = 0
        ended = False
        while i < len(blocks) and not ended:
            blk = blocks[i]
            if len(out) > 50000:
                out.append(Motion('unsupported', blk, note='Expanded motion count exceeds the 50,000-event evaluation limit'))
                break
            i += 1
            if blk.is_percent or (not blk.words and blk.seq is None):
                continue
            gcodes = blk.g_codes()
            mcodes = blk.m_codes()

            # ---- canned cycles first (they consume following blocks)
            if 71.0 in gcodes:
                consumed, ev, st = self._g71(prog, i - 1, st)
                out.extend(ev)
                i += consumed
                # the control resumes after the Q block of the cycle
                if consumed and i - 1 < len(blocks):
                    q = blocks[i - 1].get("Q")
                    qi = prog.find_seq(q.as_int()) if q is not None else None
                    if qi is not None and qi >= i:
                        i = qi + 1
                continue
            if 70.0 in gcodes:
                ev, st = self._g70(prog, blk, st)
                out.extend(ev)
                continue

            # ---- modal settings
            for g in gcodes:
                if g not in _KNOWN_G:
                    out.append(Motion("unsupported", blk, note=f"G{g:g} not modeled"))
                st.motion = _MOTION_G.get(g, st.motion)  # also on a G04 or G28 line
            if 4.0 in gcodes:
                places = ("T", "S", "F", "XUP")  # X, U or P is the dwell time
            else:
                places = ("T", "S", "F", "XU", "ZW")
                if 28.0 not in gcodes:
                    places += self._arc_places(blk, st.motion)
            out.extend(self._audit(blk, places))  # before this line's events: the last of them carries the state
            if 20.0 in gcodes:
                st.units = "inch"
            if 21.0 in gcodes:
                st.units = "mm"
            if 98.0 in gcodes:
                st.feed_mode = "G98"
            if 99.0 in gcodes:
                st.feed_mode = "G99"
            if 40.0 in gcodes:
                st.comp = "G40"
            if 41.0 in gcodes:
                st.comp = "G41"
            if 42.0 in gcodes:
                st.comp = "G42"
            if 50.0 in gcodes:
                if blk.has("S"):
                    st.s_clamp_rpm = blk.get("S").value
                    out.append(Motion("spindle", blk, s_clamp_rpm=st.s_clamp_rpm, note="G50 max rpm clamp"))
                if any(blk.has(letter) for letter in "XZUW"):
                    out.append(Motion("unsupported", blk, note="G50 coordinate system preset with X/Z not modeled"))
                elif not blk.has("S"):
                    out.append(Motion("unsupported", blk, note="G50 without S/X/Z"))
            if 96.0 in gcodes:
                st.css = True
            if 97.0 in gcodes:
                st.css = False
            if blk.has("S") and 50.0 not in gcodes:
                st.s_value = blk.get("S").value
            if blk.has("F"):
                st.feed = blk.get("F").value

            # ---- tool change
            if blk.has("T"):
                t = blk.get("T").as_int()
                raw = blk.get("T").raw
                fmt = self.machine.get("tool_code_format", "fanuc")
                if fmt == "star_gang":
                    if t >= 100:
                        st.tool, st.offset = divmod(t, 100)
                        note = f"T{raw} -> gang station {st.tool}, offset {st.offset:02d}"
                        if len(raw) >= 4 and st.tool < 10:
                            note += " (4-digit T with station < 10 is FANUC style, not Star gang T100..T900: verify)"
                    else:
                        st.offset = t
                        note = f"T{raw} -> wear offset {t:02d} on current station {st.tool}"
                else:
                    st.tool, st.offset = divmod(t, 100) if t >= 100 else (t, 0)
                    note = f"T{raw} -> tool {st.tool}, offset {st.offset}"
                out.append(Motion("tool_change", blk, tool=st.tool, offset=st.offset, note=note))

            # ---- M codes: semantics come from the machine profile; generic FANUC otherwise
            for m in mcodes:
                if m in (98, 99):
                    out.append(Motion("unsupported", blk, note=f"M{m}: subprogram calls and returns are not modeled"))
                    continue
                spec = self.extra_m.get(m)
                if spec is None and not self.extra_m:
                    spec = _GENERIC_M.get(m)
                if spec is None:
                    lo, hi = self.machine.get("wait_m_code_range") or (None, None)
                    if lo is not None and lo <= m <= hi:
                        spec = {"name": "wait code (two-path synchronisation)", "effect": "wait"}
                if spec is None:
                    out.append(Motion("unsupported", blk, note=f"M{m} not in machine profile"))
                    continue
                eff = spec.get("effect", "note") if isinstance(spec, dict) else "note"
                name = spec.get("name", "") if isinstance(spec, dict) else str(spec)
                warn = spec.get("warn") if isinstance(spec, dict) else None
                if eff == "spindle_cw":
                    st.spindle = "cw"
                    out.append(Motion("spindle", blk, spindle="cw", css=st.css, s_value=st.s_value,
                                      s_clamp_rpm=st.s_clamp_rpm))
                elif eff == "spindle_ccw":
                    st.spindle = "ccw"
                    out.append(Motion("spindle", blk, spindle="ccw", css=st.css, s_value=st.s_value,
                                      s_clamp_rpm=st.s_clamp_rpm))
                elif eff == "spindle_stop":
                    st.spindle = "stop"
                    out.append(Motion("spindle", blk, spindle="stop"))
                elif eff == "coolant_on":
                    st.coolant = True
                    out.append(Motion("coolant", blk, note="on"))
                elif eff == "coolant_off":
                    st.coolant = False
                    out.append(Motion("coolant", blk, note="off"))
                elif eff == "program_end":
                    out.append(Motion("end", blk, note=f"M{m:02d} {name}"))
                    ended = True
                elif eff == "program_stop":
                    out.append(Motion("note", blk, note=f"M{m:02d} {name}"))
                elif eff == "wait":
                    out.append(Motion("note", blk, note=f"M{m} {name}: requires the matching code in the other path"))
                else:
                    out.append(Motion("note", blk, note=f"M{m} = {name}"))
                if warn:
                    out.append(Motion("note", blk, note=f"WARNING M{m}: {warn}"))

            # ---- dwell
            if 4.0 in gcodes:
                out.append(Motion("dwell", blk, note="G04"))
                continue

            # ---- reference return
            if 28.0 in gcodes:
                out.extend(self._g28(blk, st, notes))
                continue

            # ---- motion
            x, z, moved = self._target(blk, st)
            if moved:
                start = self._pos(st)
                if x is None or z is None:
                    out.append(Motion("unsupported", blk,
                                      note="move from unknown position (incremental word with unknown start)"))
                    st.x_dia, st.z = x, z
                    continue
                end = (x, z)
                if st.motion is None:
                    out.append(Motion("unsupported", blk, note="axis words with no motion mode active"))
                elif st.motion == "G00":
                    out.append(self._mk("rapid", blk, start, end, st))
                elif st.motion == "G01":
                    out.append(self._mk("feed", blk, start, end, st))
                else:
                    out.append(self._arc(blk, start, end, st))
                st.x_dia, st.z = x, z
                st.position_known = start is not None
            if out:
                out[-1].state = replace(st)
        return InterpretResult(motions=out, final_state=st, notes=notes)

    def _mk(self, kind: MotionKind, blk: Block, start, end, st: ModalState,
            expanded_from: str | None = None, note: str | None = None) -> Motion:
        return Motion(kind, blk, start=start, end=end, feed=st.feed if kind != "rapid" else None,
                      feed_mode=st.feed_mode, css=st.css, s_value=st.s_value, s_clamp_rpm=st.s_clamp_rpm,
                      spindle=st.spindle, tool=st.tool, offset=st.offset, coolant=st.coolant, comp=st.comp,
                      expanded_from=expanded_from, note=note)

    def _g28(self, blk: Block, st: ModalState, notes: list[str]) -> list[Motion]:
        """G28: each axis the block names rapids to the intermediate point the block gives and then to the
        machine reference. An axis it does not name stays where it is (FANUC). Moves `st` there.

        Both stretches are emitted as rapid moves, so they are checked like any other rapid. The second
        one is marked `path_unconfirmed` when it moves X and Z: this control keeps it straight only with
        parameters 1401#1 and 1015#4 both 1, which nobody has confirmed. Where the path cannot be known,
        the ref_return event says why."""
        named_x = blk.has("X") or blk.has("U")
        named_z = blk.has("Z") or blk.has("W")
        ref = self.machine.get("reference_position_work_coords")
        start = self._pos(st)
        x, z, _ = self._target(blk, st)  # the intermediate point; an unnamed axis keeps its value
        via = None if x is None or z is None else (x, z)
        end_x = (float(ref["x_dia"]) if ref else None) if named_x else x
        end_z = (float(ref["z"]) if ref else None) if named_z else z
        home = None if end_x is None or end_z is None else (end_x, end_z)
        unchecked = None
        if named_x or named_z:
            if start is None:
                unchecked = "the position before this block is not known"
            elif not ref:
                unchecked = "the setup record gives no reference position in work coordinates"
        events = [Motion("ref_return", blk, start=start, end=via, unchecked=unchecked,
                         note=("G28: path to intermediate point then machine reference; "
                               "reference position in work coords comes from setup"))]
        if not (named_x or named_z) and not any(blk.has(letter) for letter in "YVCHABE"):
            events.append(Motion("uncertain", blk, note=(
                "G28 names no axis (X, U, Z or W): what this control then moves is not confirmed")))
        for begin, finish, stretch, on_to_reference in ((start, via, "G28 to the intermediate point", False),
                                                        (via, home, "G28 on to the reference position", True)):
            if begin is None or finish is None or begin == finish:
                continue
            st.x_dia, st.z = finish
            move = self._mk("rapid", blk, begin, finish, st, expanded_from=stretch)
            move.path_unconfirmed = on_to_reference and begin[0] != finish[0] and begin[1] != finish[1]
            move.state = replace(st)
            events.append(move)
        st.x_dia, st.z = end_x, end_z
        st.position_known = home is not None
        if ref and (named_x or named_z):
            if named_x and named_z:
                taken = f"the position is taken as the setup's reference position X{end_x} Z{end_z}"
            else:
                axis, value = ("X", end_x) if named_x else ("Z", end_z)
                taken = f"{axis} is taken as the setup's reference position {axis}{value}"
            note = f"after {blk.label} G28 {taken} (assumption)"
            if note not in notes:
                notes.append(note)
        return events

    def _arc(self, blk: Block, start, end, st: ModalState) -> Motion:
        cw = st.motion == "G02"
        if start is None:
            return Motion("unsupported", blk, note="arc from unknown position")
        r_word = blk.get("R")
        i_word = blk.get("I")
        k_word = blk.get("K")
        sx, sz = start[0] / 2.0, start[1]
        ex, ez = end[0] / 2.0, end[1]
        if r_word is not None:
            radius = abs(r_word.value)
            dx, dz = ex - sx, ez - sz
            d = math.hypot(dx, dz)
            if d == 0 or d > 2 * radius + 1e-9:
                return Motion("unsupported", blk, note="arc R smaller than half chord or zero-length arc")
            h = math.sqrt(max(radius * radius - (d / 2) ** 2, 0.0))
            mx, mz = (sx + ex) / 2, (sz + ez) / 2
            # unit normal to the chord in the (r, z) plane
            nr, nz = -dz / d, dx / d
            c1 = (mx + nr * h, mz + nz * h)
            c2 = (mx - nr * h, mz - nz * h)
            flip = bool(self.machine.get("arc_direction_flip", False))
            # orientation of start->end about c1 in the (z, r) plane
            cross1 = (sz - c1[1]) * (ex - c1[0]) - (sx - c1[0]) * (ez - c1[1])
            want_cw = cw != flip
            center = c1 if ((cross1 < 0) == want_cw) else c2
            if r_word.value < 0:  # negative R selects the larger (>180 deg) arc
                center = c2 if center == c1 else c1
        elif i_word is not None or k_word is not None:
            ci = i_word.value if i_word else 0.0
            ck = k_word.value if k_word else 0.0
            center = (sx + ci, sz + ck)
            radius = math.hypot(sx - center[0], sz - center[1])
        else:
            return Motion("unsupported", blk, note="arc without R or I/K")
        m = self._mk("arc", blk, start, end, st)
        m.arc = {"cw": cw, "center": (center[0] * 2.0, center[1]), "radius": radius}
        return m

    # ------------------------------------------------------------------ G70 / G71
    @staticmethod
    def _profile_blocks(prog: Program, blk: Block) -> tuple[list[Block], str | None]:
        p = blk.get("P")
        q = blk.get("Q")
        if p is None or q is None:
            return [], "P/Q missing"
        pi = prog.find_seq(p.as_int())
        qi = prog.find_seq(q.as_int())
        if pi is None or qi is None or qi < pi:
            return [], f"P{p.raw}/Q{q.raw} sequence numbers not found in order"
        return prog.blocks[pi:qi + 1], None

    @staticmethod
    def _trace_profile(pblocks: list[Block], st: ModalState):
        """Return profile vertices [(x_dia, z, motion, block)] starting from the cycle start point.
        Arcs in the profile are approximated by chords for the roughing model (noted)."""
        pts: list[tuple[float, float, str, Block]] = []
        x, z = st.x_dia, st.z
        motion = "G01"
        notes: list[str] = []
        for b in pblocks:
            for g in b.g_codes():
                motion = _MOTION_G.get(g, motion)
            if b.has("X"):
                x = b.get("X").value
            if b.has("U") and x is not None:
                x += b.get("U").value
            if b.has("Z"):
                z = b.get("Z").value
            if b.has("W") and z is not None:
                z += b.get("W").value
            if x is None or z is None:
                notes.append(f"{b.label}: profile point undefined (unknown start)")
                continue
            if motion in ("G02", "G03"):
                notes.append(f"{b.label}: arc in profile approximated by chord in roughing model")
            pts.append((x, z, motion, b))
        return pts, notes

    def _g71(self, prog: Program, idx: int, st: ModalState) -> tuple[int, list[Motion], ModalState]:
        """Expand a two-block G71 (FANUC 16i/18i format).

        Block 1: G71 U(depth per pass, radius) R(retract, radius)
        Block 2: G71 P Q U(finish allowance, diameter) W(finish allowance Z) F

        Model assumptions (see docs/VERIFICATION_MODEL.md):
          A1 Passes are parallel to Z from the cycle start point C, stepping in X by U each pass.
          A2 Each pass feeds toward the profile end from C.z until it meets the allowance-offset
             profile, then retracts 45 deg by R and rapids back to C.z.
          A3 After the last level a semi-finish pass follows the allowance profile at feed.
          A4 Non-monotonic profiles (Type II) are expanded pocket-by-pocket; whether Type II is
             installed on the control is a separate UNKNOWN unless the machine profile says so.
        """
        b1 = prog.blocks[idx]
        ev = self._audit(b1, ("U", "R"), g_read=(71.0,), m_read=False, where=" on a G71 line")
        if idx + 1 >= len(prog.blocks):
            return 0, ev + [Motion("unsupported", b1, note="G71 first block at end of program")], st
        b2 = prog.blocks[idx + 1]
        if 71.0 not in b2.g_codes():
            return 0, ev + [Motion("unsupported", b1,
                                   note="G71 second block (P/Q) missing; single-block G71 format not modeled")], st
        ev += self._audit(b2, ("P", "Q", "U", "W", "F"), g_read=(71.0,), m_read=False, where=" on a G71 line")
        depth = b1.get("U").value if b1.has("U") else None
        retract = b1.get("R").value if b1.has("R") else 0.0
        allow_x = b2.get("U").value if b2.has("U") else 0.0
        allow_z = b2.get("W").value if b2.has("W") else 0.0
        feed = b2.get("F").value if b2.has("F") else st.feed
        if depth is None or depth <= 0:
            return 1, ev + [Motion("unsupported", b1, note="G71 depth U missing or non-positive")], st
        if st.x_dia is None or st.z is None:
            return 1, ev + [Motion("unsupported", b1, note="G71 with unknown cycle start position")], st
        pblocks, err = self._profile_blocks(prog, b2)
        if err:
            return 1, ev + [Motion("unsupported", b2, note=f"G71 {err}")], st
        ev += self._audit_profile(pblocks)
        pts, notes = self._trace_profile(pblocks, st)
        for n in notes:
            ev.append(Motion("note", b2, note=n))
        if len(pts) < 2:
            return 1, ev + [Motion("unsupported", b2, note="G71 profile has fewer than two points")], st
        first_blk = pblocks[0]
        type2_signal = first_blk.has("X") and first_blk.has("Z")
        xs = [p[0] for p in pts]
        zs = [p[1] for p in pts]
        mono_x = (all(xs[k] <= xs[k + 1] for k in range(len(xs) - 1))
                  or all(xs[k] >= xs[k + 1] for k in range(len(xs) - 1)))
        mono_z = (all(zs[k] <= zs[k + 1] for k in range(len(zs) - 1))
                  or all(zs[k] >= zs[k + 1] for k in range(len(zs) - 1)))
        cycle_type = "II" if (type2_signal or not mono_x) else "I"
        if cycle_type == "II":
            ev.append(Motion("note", b2, note=(
                f"G71 profile is Type II (first block has X and Z: {type2_signal}; X monotonic: {mono_x}); "
                f"Type II support on this control: {self.g71_type2}")))
            if self.g71_type2 is not True:
                ev.append(Motion("unsupported", b2,
                                 note="G71 Type II support has not been confirmed in the machine profile"))
        if not mono_z:
            ev.append(Motion("unsupported", b2, note="G71 profile not monotonic in Z; not allowed by G71"))
            return 1, ev, st

        cx, cz = st.x_dia, st.z
        cr = cx / 2.0
        # Allowance-offset profile in (r, z): r + allow_x/2, z + allow_z
        prof = [((p[0] / 2.0) + allow_x / 2.0, p[1] + allow_z) for p in pts]
        z_dir = 1.0 if prof[-1][1] >= prof[0][1] else -1.0
        r_min = min(r for r, _ in prof)
        if cr + 1e-9 < max(p[0] / 2.0 for p in pts):
            ev.append(Motion("unsupported", b2,
                             note="G71 cycle start point is inside the profile (ID roughing) - not modeled"))
            return 1, ev, st

        def r_at(z: float) -> float:
            best = None
            for k in range(len(prof) - 1):
                (r0, z0), (r1, z1) = prof[k], prof[k + 1]
                lo, hi = min(z0, z1), max(z0, z1)
                if lo - 1e-9 <= z <= hi + 1e-9:
                    if abs(z1 - z0) < 1e-12:
                        val = max(r0, r1)
                    else:
                        t = (z - z0) / (z1 - z0)
                        val = r0 + t * (r1 - r0)
                    best = val if best is None else max(best, val)
            if best is None:
                best = prof[-1][0] if (z - prof[-1][1]) * z_dir > 0 else prof[0][0]
            return best

        z_end = prof[-1][1]
        z_start = cz
        n_samp = max(200, int(abs(z_end - z_start) / 0.001))
        if n_samp > 20000 or (cr - r_min) / depth > 1000:
            return 1, ev + [Motion('unsupported', b2,
                                   note='G71 exceeds the evaluation limits (20 in span / 1,000 passes)')], st
        zsamp = [z_start + (z_end - z_start) * k / n_samp for k in range(n_samp + 1)]
        rsamp = [r_at(z) for z in zsamp]

        cur = (cx, cz)

        def rapid(to, label):
            nonlocal cur
            m = self._mk("rapid", b2, cur, to, st, expanded_from=label)
            cur = to
            return m

        def cut(to, label):
            nonlocal cur
            m = self._mk("feed", b2, cur, to, st, expanded_from=label)
            m.feed = feed
            cur = to
            return m

        levels = []
        level = cr - depth
        while level > r_min + 1e-9:
            levels.append(level)
            level -= depth
        n_levels = len(levels)
        for k, lv in enumerate(levels, start=1):
            intervals = []
            inside = False
            za = None
            for zq, rq in zip(zsamp, rsamp):
                if rq < lv - 1e-9 and not inside:
                    inside, za = True, zq
                elif rq >= lv - 1e-9 and inside:
                    intervals.append((za, zq))
                    inside = False
            if inside:
                intervals.append((za, zsamp[-1]))
            if not intervals:
                continue
            for j, (za, zb) in enumerate(intervals):
                tag = f"G71 Type {cycle_type} rough pass {k}/{n_levels}"
                if len(intervals) > 1:
                    tag += f" pocket {j + 1}"
                ev.append(rapid((cx, za), tag + " position"))
                if abs(za - z_start) < 1e-9:
                    ev.append(rapid((lv * 2.0, za), tag + " infeed at cycle start Z"))
                else:
                    # pocket wall: Type II descends along the contour at cutting feed
                    ev.append(rapid(((lv + depth) * 2.0, za), tag + " approach pocket from previous level"))
                    ev.append(cut((lv * 2.0, za), tag + " descend pocket wall"))
                ev.append(cut((lv * 2.0, zb), tag))
                ev.append(cut(((lv + retract) * 2.0, zb - z_dir * retract), tag + " retract"))
                ev.append(rapid((cx, zb - z_dir * retract), tag + " lift"))
            ev.append(rapid((cx, cz), tag + " return"))
        # A3 semi-finish along the allowance profile. The approach from C to the first
        # profile point uses the motion mode of the first P block (rapid for G00, feed otherwise),
        # exactly as the control executes that block.
        first_motion = pts[0][2]
        if first_motion == "G00":
            ev.append(rapid((prof[0][0] * 2.0, prof[0][1]), "G71 semi-finish approach (P block G00)"))
        else:
            ev.append(cut((prof[0][0] * 2.0, prof[0][1]), "G71 semi-finish approach (P block G01)"))
        for r, z in prof[1:]:
            ev.append(cut((r * 2.0, z), "G71 semi-finish along allowance profile"))
        ev.append(rapid((cx, cur[1]), "G71 semi-finish lift"))
        ev.append(rapid((cx, cz), "G71 return to cycle start"))
        st.x_dia, st.z = cx, cz
        ev.append(Motion("note", b2, note=(
            f"G71 expanded: {n_levels} levels of {depth} radial, allowance U{allow_x} W{allow_z}, F{feed}")))
        return 1, ev, st

    def _g70(self, prog: Program, blk: Block, st: ModalState) -> tuple[list[Motion], ModalState]:
        ev = self._audit(blk, ("P", "Q"), g_read=(70.0,), m_read=False, where=" on a G70 line")
        pblocks, err = self._profile_blocks(prog, blk)
        if err:
            return ev + [Motion("unsupported", blk, note=f"G70 {err}")], st
        ev += self._audit_profile(pblocks)
        if st.x_dia is None or st.z is None:
            return ev + [Motion("unsupported", blk, note="G70 with unknown start position")], st
        cx, cz = st.x_dia, st.z
        sub = replace(st)
        x, z = sub.x_dia, sub.z
        motion = sub.motion or "G01"
        if not any(b.has("F") for b in pblocks):
            # The FANUC manual says an F word in the G71 block does not apply to G70. Which feed the
            # control then uses has not been confirmed on this machine.
            ev.append(Motion("uncertain", blk, note=(
                f"G70 with no feed between its P and Q blocks: simulated at the earlier modal F{sub.feed}; "
                "confirm what this control does")))
        for b in pblocks:
            for g in b.g_codes():
                if g in _MOTION_G:
                    motion = _MOTION_G[g]
                elif g == 41.0:
                    sub.comp = "G41"
                elif g == 42.0:
                    sub.comp = "G42"
                elif g == 40.0:
                    sub.comp = "G40"
            if b.has("F"):
                sub.feed = b.get("F").value
            if b.has("S"):
                sub.s_value = b.get("S").value
            nx, nz, moved = self._target(b, sub)
            if not moved:
                continue
            start = (x, z)
            end = (nx, nz)
            kind = "rapid" if motion == "G00" else ("feed" if motion == "G01" else "arc")
            if kind == "arc":
                m = self._arc(b, start, end, replace(sub, motion=motion))
            else:
                m = self._mk(kind, b, start, end, sub)
            m.expanded_from = f"G70 finish ({blk.label})"
            ev.append(m)
            x, z = nx, nz
            sub.x_dia, sub.z = x, z
        ev.append(self._mk("rapid", blk, (x, z), (cx, cz), sub, expanded_from="G70 return to cycle start"))
        st.x_dia, st.z = cx, cz
        st.feed = sub.feed
        st.comp = sub.comp
        return ev, st
