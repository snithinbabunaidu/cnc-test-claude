"""Turn DXF text, with its control codes and formatting, into what is shown on the drawing.

Stacked tolerances come out the way a PDF drawing writes them: "+.001/-.002", or ".480 / .479" for two
limits. A symbol that cannot be told for certain comes out as U+FFFD, so nothing reads as a number
that is not one.
"""
from __future__ import annotations

import re

UNKNOWN = "\ufffd"
_PERCENT = {"c": "Ø", "d": "°", "p": "±", "%": "%"}
_NUMBER = r"(?:\d+(?:[.,]\d*)?|[.,]\d+)"
_ARGUMENT_CODES = "ACcHWQTpFf"  # formatting that runs up to a semicolon
_LONGEST_CODE = 200  # characters from a formatting code to its semicolon
_UNICODE = re.compile(r"\\U\+([0-9A-Fa-f]{4})")
_MULTIBYTE = re.compile(r"\\M\+\d")
_DIAMETER_SIGNS = "\u2205\u2300\u00f8\u03a6\u03c6"  # other characters drawings use for Ø


def same_signs(text: str) -> str:
    """One spelling for the symbols that matter in a dimension."""
    for sign in _DIAMETER_SIGNS:
        text = text.replace(sign, "Ø")
    text = text.replace("\u2212", "-").replace("\u00d7", "X").replace("\u00ba", "°").replace("\u00a0", " ")
    return text.replace("+/-", "±")


def plain(raw: str, mtext: bool = False) -> str:
    """`raw` as shown. `mtext` also reads the formatting of multiline text and dimension text."""
    out: list[str] = []
    symbol_font = [False]  # per brace level: AutoCAD's gdt fonts draw letters as symbols
    index, end = 0, len(raw)
    while index < end:
        character = raw[index]
        if raw.startswith("%%", index) and index + 2 < end:
            code = raw[index + 2].lower()
            digits = raw[index + 2:index + 5]
            if code in _PERCENT:
                out.append(_PERCENT[code])
                index += 3
                continue
            if code in "uok":  # underline, overline, strike-through
                index += 3
                continue
            if len(digits) == 3 and digits.isdigit():
                out.append(chr(int(digits)))
                index += 5
                continue
        if character == "\\":
            unicode_code = _UNICODE.match(raw, index)
            if unicode_code:
                out.append(chr(int(unicode_code.group(1), 16)))
                index += 7
                continue
            code = raw[index + 1] if index + 1 < end else ""
            if _MULTIBYTE.match(raw, index):
                out.append(UNKNOWN)
                index += 8
                continue
            if mtext and code:
                if code in "\\{}":
                    out.append(code)
                    index += 2
                    continue
                if code in "PXN":  # new paragraph, below the dimension line, new column
                    out.append("\n")
                    index += 2
                    continue
                if code == "~":
                    out.append(" ")
                    index += 2
                    continue
                if code in "LlOoKk":
                    index += 2
                    continue
                if code in _ARGUMENT_CODES and (stop := raw.find(";", index + 2, index + _LONGEST_CODE)) >= 0:
                    if code in "Ff":
                        symbol_font[-1] = "gdt" in raw[index + 2:stop].lower()
                    index = stop + 1
                    continue
                if code == "S" and (stop := _stack_end(raw, index + 2)) >= 0:
                    out.append(_stack(raw[index + 2:stop]))
                    index = stop + 1
                    continue
        if mtext and character == "{":
            symbol_font.append(symbol_font[-1])
            index += 1
            continue
        if mtext and character == "}":
            if len(symbol_font) > 1:
                symbol_font.pop()
            index += 1
            continue
        if mtext and character == "^" and index + 1 < end and raw[index + 1] in "IJM ":
            out.append({"I": " ", "J": "\n", "M": "", " ": "^"}[raw[index + 1]])
            index += 2
            continue
        if symbol_font[-1] and not character.isspace():
            character = "Ø" if character == "n" else UNKNOWN
        out.append(character)
        index += 1
    return same_signs("".join(out))


def _stack_end(raw: str, start: int) -> int:
    index = start
    while index < min(len(raw), start + _LONGEST_CODE):
        if raw[index] == "\\":
            index += 2
            continue
        if raw[index] == ";":
            return index
        index += 1
    return -1


def _stack(content: str) -> str:
    """Two pieces of text set one above the other: a tolerance, two limits or a fraction."""
    parts = re.match(r"((?:\\.|[^\\^/#])*)([\^/#])(.*)\Z", content, re.DOTALL)
    if not parts:
        return UNKNOWN
    upper, divider, lower = plain(parts[1]).strip(), parts[2], plain(parts[3].replace("\\;", ";")).strip()
    both_decimal = all(re.fullmatch(r"\d*[.,]\d+", part) for part in (upper, lower))
    if divider != "^":
        return f" {upper} / {lower}" if both_decimal else f" {upper}/{lower}"
    if not upper or not lower:
        return UNKNOWN
    signed = re.fullmatch(rf"([+\-±]?)\s*({_NUMBER})", upper), re.fullmatch(rf"([+\-±]?)\s*({_NUMBER})", lower)
    if all(signed) and any(part[1] for part in signed):
        (top_sign, top), (bottom_sign, bottom) = (part.groups() for part in signed)
        zero = lambda text: float(text.replace(",", ".")) == 0
        top_sign = top_sign or ("+" if zero(top) else "")
        bottom_sign = bottom_sign or ("-" if zero(bottom) else "")
        if top_sign in ("+", "-") and bottom_sign in ("+", "-"):
            return f" {top_sign}{top}/{bottom_sign}{bottom}"
        return UNKNOWN
    if all(re.fullmatch(_NUMBER, part) for part in (upper, lower)):
        return f" {upper} / {lower}"
    return UNKNOWN
