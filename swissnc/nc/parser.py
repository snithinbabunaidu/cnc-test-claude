"""Tokenizer for FANUC-style lathe programs.

Produces a list of Block objects. Each block keeps its original text, line number,
sequence number (N word), comments, and a list of (letter, value) words in order.
The parser is deliberately dumb: it never interprets meaning. Anything it cannot
tokenize is recorded on the block as a parse issue rather than silently dropped.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterator

_WORD_RE = re.compile(r"([A-Za-z])\s*([+-]?(?:\d+\.?\d*|\.\d+))")
_COMMENT_RE = re.compile(r"\(([^)]*)\)")


@dataclass
class Word:
    letter: str
    value: float
    raw: str  # original text of the numeric part, e.g. "0130" so P/Q keep zero padding

    def as_int(self) -> int:
        return int(round(self.value))


@dataclass
class Block:
    line_no: int  # 1-based physical line in the file
    text: str  # original line without newline
    words: list[Word] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)
    seq: int | None = None  # N word
    program_number: int | None = None  # O word
    is_percent: bool = False
    block_skip: bool = False  # leading '/'
    issues: list[str] = field(default_factory=list)

    def get(self, letter: str) -> Word | None:
        for w in self.words:
            if w.letter == letter:
                return w
        return None

    def all(self, letter: str) -> list[Word]:
        return [w for w in self.words if w.letter == letter]

    def has(self, letter: str) -> bool:
        return self.get(letter) is not None

    def g_codes(self) -> list[float]:
        return [w.value for w in self.words if w.letter == "G"]

    def m_codes(self) -> list[int]:
        return [w.as_int() for w in self.words if w.letter == "M"]

    @property
    def label(self) -> str:
        return f"N{self.seq:04d}" if self.seq is not None else f"line {self.line_no}"


@dataclass
class Program:
    blocks: list[Block]
    program_number: int | None = None
    source_text: str = ""

    def __iter__(self) -> Iterator[Block]:
        return iter(self.blocks)

    def find_seq(self, seq: int) -> int | None:
        """Index of the block with sequence number seq, or None."""
        for i, b in enumerate(self.blocks):
            if b.seq == seq:
                return i
        return None

    @property
    def issues(self) -> list[tuple[Block, str]]:
        return [(b, i) for b in self.blocks for i in b.issues]


def parse_block(line_no: int, text: str) -> Block:
    blk = Block(line_no=line_no, text=text.rstrip("\r\n"))
    body = blk.text.strip()
    if not body:
        return blk
    if body == "%":
        blk.is_percent = True
        return blk
    # Pull comments out first so their contents are never tokenized as words.
    for m in _COMMENT_RE.finditer(body):
        blk.comments.append(m.group(1).strip())
    body = _COMMENT_RE.sub(" ", body)
    if "(" in body or ")" in body:
        blk.issues.append("unbalanced parenthesis in comment")
        body = body.replace("(", " ").replace(")", " ")
    body = body.replace(";", " ").strip()
    if body.startswith("/"):
        blk.block_skip = True
        body = body[1:].strip()
    pos = 0
    for m in _WORD_RE.finditer(body):
        gap = body[pos:m.start()].strip()
        if gap:
            blk.issues.append(f"unrecognised text {gap!r}")
        letter = m.group(1).upper()
        raw = m.group(2)
        try:
            value = float(raw)
        except ValueError:
            blk.issues.append(f"bad number {raw!r} for {letter}")
            continue
        if letter == "N" and blk.seq is None:
            blk.seq = int(round(value))
        elif letter == "O" and blk.program_number is None:
            blk.program_number = int(round(value))
        else:
            blk.words.append(Word(letter=letter, value=value, raw=raw))
        pos = m.end()
    tail = body[pos:].strip()
    if tail:
        blk.issues.append(f"unrecognised text {tail!r}")
    return blk


def parse_program(text: str) -> Program:
    blocks = [parse_block(i + 1, line) for i, line in enumerate(text.splitlines())]
    prog = Program(blocks=blocks, source_text=text)
    for b in blocks:
        if b.program_number is not None:
            prog.program_number = b.program_number
            break
    return prog
