"""Drawing pages as pictures for a person to check against, with the place of each printed number.

Numbers are located only on PDF pages with their own text (a CAD export). Scans and images are shown
without marks. Boxes are fractions of the rendered page: x0, y0, x1, y1 from its top left corner.
"""
from __future__ import annotations

import ctypes
from pathlib import Path

from PIL import Image, ImageOps

from .checks.drawing_text import SCAN_SHARE, picture_share

MAX_PAGES = 8
_PDF_PIXELS = 2000  # longest side of a rendered PDF page
_IMAGE_PIXELS = 2400


def prepare(drawings: list[Path], out_dir: Path, log=lambda message: None) -> list[dict]:
    """Write drawing-page-N.png files into `out_dir` and describe them, in order."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pages: list[dict] = []
    for path in drawings:
        try:
            if path.suffix.lower() == ".pdf":
                _pdf_pages(path, out_dir, pages, log)
            elif len(pages) < MAX_PAGES:
                with Image.open(path) as original:
                    picture = ImageOps.exif_transpose(original).convert("RGB")
                picture.thumbnail((_IMAGE_PIXELS, _IMAGE_PIXELS))
                _add(pages, path, 1, picture, [], out_dir)
        except Exception as error:  # a page that cannot be shown must not stop the job: the list still works
            log(f"Could not show {path.name} on the confirm screen: {error}")
    return pages


def _add(pages: list, path: Path, number: int, picture: Image.Image, numbers: list, out_dir: Path) -> None:
    name = f"drawing-page-{len(pages) + 1}.png"
    picture.save(out_dir / name)
    pages.append({"image": name, "file": path.name, "page": number, "width": picture.width,
                  "height": picture.height, "numbers": numbers})


def _pdf_pages(path: Path, out_dir: Path, pages: list, log) -> None:
    import pypdfium2 as pdfium
    document = pdfium.PdfDocument(Path(path).read_bytes())
    try:
        for index in range(len(document)):
            if len(pages) >= MAX_PAGES:
                log(f"Only the first {MAX_PAGES} drawing pages are shown on the confirm screen.")
                break
            page = document[index]
            bitmap = page.render(scale=min(4.0, _PDF_PIXELS / max(page.get_size())))
            picture = bitmap.to_pil().convert("RGB")
            numbers = (printed_numbers(page, picture.width, picture.height)
                       if picture_share(page) < SCAN_SHARE else [])
            _add(pages, path, index + 1, picture, numbers, out_dir)
            bitmap.close()
            page.close()
    finally:
        document.close()


def printed_numbers(page, width: int, height: int) -> list[dict]:
    """Every number in the page's text, with its box on the page rendered `width` by `height` pixels.

    Two limits written ".3253 / .3213" also stand for their middle value, marked `pair`.
    """
    import pypdfium2.raw as raw
    textpage = page.get_textpage()
    found: list[dict] = []
    run: list[tuple[str, tuple]] = []
    between: list[str] = []  # characters since the previous number

    def device(x: float, y: float) -> tuple[float, float]:  # follows the page's rotation and crop box
        px, py = ctypes.c_int(), ctypes.c_int()
        raw.FPDF_PageToDevice(page, 0, 0, width, height, 0, x, y, ctypes.byref(px), ctypes.byref(py))
        return px.value / width, py.value / height

    def finish():
        text = "".join(c for c, _ in run).rstrip(".")
        if any(c.isdigit() for c in text) and text.count(".") <= 1:
            number = {"text": text, "value": float(text), "box": _around([box for _, box in run])}
            if found and "".join(between).strip() == "/":
                first = found[-1]
                found.append({"text": f"{first['text']} / {text}", "pair": True,
                              "value": round((first["value"] + number["value"]) / 2, 6),
                              "box": _around([first["box"], number["box"]])})
            found.append(number)
            between.clear()
        run.clear()

    try:
        for index in range(textpage.count_chars()):
            character = chr(raw.FPDFText_GetUnicode(textpage, index))
            if character not in "0123456789.":
                finish()
                between.append(character)
                continue
            left, bottom, right, top = textpage.get_charbox(index)
            (ax, ay), (bx, by) = device(left, bottom), device(right, top)
            box = (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
            if run and (_apart(run[-1][1], box) or (character == "." and any(c == "." for c, _ in run))):
                finish()  # two separate texts that follow each other in the file
            run.append((character, box))
        finish()
    finally:
        textpage.close()
    return found


def _around(boxes: list) -> list[float]:
    return [round(min(b[0] for b in boxes), 5), round(min(b[1] for b in boxes), 5),
            round(max(b[2] for b in boxes), 5), round(max(b[3] for b in boxes), 5)]


def _apart(a: tuple, b: tuple) -> bool:
    """Further apart than a character is big (a decimal point is tiny, so both neighbours count)."""
    gap = max(0.0, b[0] - a[2], a[0] - b[2]) + max(0.0, b[1] - a[3], a[1] - b[3])
    return gap > max(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1])
