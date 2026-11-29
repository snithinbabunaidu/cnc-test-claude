"""A minimal vector PDF writer for the benchmark: lines, filled shapes and real, extractable text."""
from __future__ import annotations

SCALE = 0.36  # points per layout pixel: a 2200 x 1600 sheet becomes 11 x 8 inches


def write_pdf(operations: list[tuple], width_px: int, height_px: int, ink: tuple[int, int, int]) -> bytes:
    """Operations, in drawing order, in layout pixels with y downward:
    ("line", points, width) · ("polygon", points) · ("rect", box, "white" | None, outline width | None)
    ("text", x, baseline_y, text, size)
    """
    colour = " ".join(f"{c / 255:.3f}" for c in ink)
    point = lambda x, y: f"{x * SCALE:.2f} {(height_px - y) * SCALE:.2f}"
    out = [f"{colour} RG {colour} rg 1 J 1 j"]
    for op in operations:
        if op[0] == "line":
            first, *rest = op[1]
            path = f"{point(*first)} m " + " ".join(f"{point(*p)} l" for p in rest)
            out.append(f"{op[2] * SCALE:.2f} w {path} S")
        elif op[0] == "polygon":
            first, *rest = op[1]
            out.append(f"{point(*first)} m " + " ".join(f"{point(*p)} l" for p in rest) + " h f")
        elif op[0] == "rect":
            (x0, y0, x1, y1), fill, outline = op[1], op[2], op[3]
            rect = f"{point(x0, y1)} {(x1 - x0) * SCALE:.2f} {(y1 - y0) * SCALE:.2f} re"
            if fill == "white":
                out.append(f"1 1 1 rg {rect} f {colour} rg")
            if outline:
                out.append(f"{outline * SCALE:.2f} w {rect} S")
        elif op[0] == "text":
            _, x, baseline, text, size = op
            escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            out.append(f"BT /F1 {size * SCALE:.2f} Tf 1 0 0 1 {point(x, baseline)} Tm ({escaped}) Tj ET")
        else:
            raise ValueError(f"unknown drawing operation {op[0]!r}")
    stream = "\n".join(out).encode("cp1252")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width_px * SCALE:.2f} {height_px * SCALE:.2f}] "
         "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>").encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
    ]
    document = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(document))
        document += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    table = len(document)
    document += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    document += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    document += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{table}\n%%EOF\n".encode()
    return bytes(document)
