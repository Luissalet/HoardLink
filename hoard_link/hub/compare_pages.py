"""The pages of a document as the comparison reads them: the running text, where each word of it is, and the pictures.

:func:`read_pages` gives a *sheet*: ``{text, pages: [[w, h]…], words: [[start, end, page, x0, y0, x1, y1]…], pictures: [[page, digest, x0, y0,
x1, y1]…]}``, with the boxes from 0 to 1. The words carry their place in ``text``, so a change of the text has its boxes on the page. What a
document repeats on every page (heads, feet, page numbers) is left out of the text, a word cut at the end of a line is one word, and a
paragraph that goes on in the next page is one paragraph: only what somebody wrote is compared, not where the lines happened to break.
"""

from __future__ import annotations

import io
import re
import threading
from collections import Counter
from typing import Any

MAX_PAGES = 600
_turn = threading.Lock()                       # the library cannot run two calls at once
_ENDS = re.compile(r"[.!?…:;»”\"')\]]\s*$")
_NUMBER = re.compile(r"^\W*(p[áa]g(ina|\.)?|page)?\s*(\d+|[ivxlc]+)(\s*(/|de|of)\s*\d+)?\W*$", re.I)


class Unreadable(ValueError):
    """Not a document this can open."""


def _library() -> Any:
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf  # type: ignore[no-redef]
    return pymupdf


def _kind(data: bytes) -> str:
    if data[:1024].lstrip().startswith(b"%PDF") or b"%PDF" in data[:1024]:
        return "pdf"
    if data[:2] == b"PK":
        head = data[:4000]
        return "epub" if b"epub" in head else "docx" if b"word/" in data[:200_000] else "pptx" if b"ppt/" in data[:200_000] else "xps" if b".fpage" in data[:200_000] else ""
    return ""


def _open(data: bytes) -> Any:
    kind = _kind(data)
    if not kind:
        raise Unreadable("this kind of document cannot be read page by page")
    try:
        doc = _library().open(stream=data, filetype=kind)
    except Exception as exc:  # noqa: BLE001 - a broken file
        raise Unreadable(str(exc)) from None
    if doc.needs_pass:
        doc.close()
        raise Unreadable("the document has a password")
    return doc


def _r(v: float) -> float:
    return round(min(1.0, max(0.0, v)), 4)


def read_text(data: bytes) -> dict[str, Any]:
    """The words of a document without pages of its own (Word, slides, OpenDocument, RTF, a web page, plain text), laid out as
    :func:`read_pages` does, with no pages: such a pair is compared as a text."""
    from ..docs import readers_lite

    got = readers_lite.read_any("", data)
    parts = []
    for unit in got.get("units") or []:
        title, text = str(unit.get("title") or "").strip(), str(unit.get("text") or "").strip()
        parts.append(text if not title or text.startswith(title) else f"{title}\n\n{text}")
    text = "\n\n".join(p for p in parts if p)
    if not text:
        raise Unreadable(str(got.get("error") or "there are no words in that document"))
    return {"text": text, "words": [], "pages": [], "pictures": []}


def read_document(data: bytes) -> dict[str, Any]:
    """The pages when they can be read, or else the words."""
    try:
        return read_pages(data)
    except (Unreadable, ImportError) as why:
        try:
            return read_text(data)
        except Unreadable:
            raise why from None


def read_pages(data: bytes) -> dict[str, Any]:
    pages, lines, pictures = [], [], []         # a line: [page, block, y0, y1, [(x0, y0, x1, y1, word)…]]
    with _turn, _open(data) as doc:
        for n, page in enumerate(doc):
            if n >= MAX_PAGES:
                break
            wide, high = max(1.0, page.rect.width), max(1.0, page.rect.height)
            pages.append([round(wide, 1), round(high, 1)])
            last = None
            for x0, y0, x1, y1, word, block, line, _k in page.get_text("words"):
                if last != (block, line):
                    last = (block, line)
                    lines.append([n, block, y0 / high, y1 / high, []])
                lines[-1][4].append((_r(x0 / wide), _r(y0 / high), _r(x1 / wide), _r(y1 / high), word))
            for info in page.get_image_info(hashes=True):
                x0, y0, x1, y1 = info["bbox"]
                box = [_r(x0 / wide), _r(y0 / high), _r(x1 / wide), _r(y1 / high)]
                if box[2] - box[0] > 0.02 and box[3] - box[1] > 0.02:
                    pictures.append([n, info["digest"].hex()[:16], *box])
    return {"pages": pages, "pictures": pictures, **_running(lines, len(pages))}


def _running(lines: list[list[Any]], count: int) -> dict[str, Any]:
    """The text as somebody wrote it, and each word with its place in it."""
    def plain(line: list[Any]) -> str:
        return re.sub(r"\d+", "#", " ".join(w[4] for w in line[4])).strip().lower()

    edge = [k for k, line in enumerate(lines) if line[3] < 0.12 or line[2] > 0.88]
    times = Counter((plain(lines[k]), round(lines[k][2] * 40)) for k in edge)
    often = max(3, count * 0.4)
    again = {k for k in edge if times[(plain(lines[k]), round(lines[k][2] * 40))] >= often or _NUMBER.match(" ".join(w[4] for w in lines[k][4]))}
    out: set[int] = set()
    for page in range(count):                                          # from the edge inwards, and only what stands apart from the rest
        here = [k for k, line in enumerate(lines) if line[0] == page]
        for rows, gap in ((sorted(here, key=lambda k: lines[k][2]), lambda k, q: lines[q][2] - lines[k][3]), (sorted(here, key=lambda k: -lines[k][3]), lambda k, q: lines[k][2] - lines[q][3])):
            held = []
            for k, q in zip(rows, [*rows[1:], None]):
                if k not in again:
                    break
                held.append(k)
                if q is None or gap(k, q) > 0.6 * (lines[k][3] - lines[k][2]):
                    out.update(held)
    text, words, was = [], [], None
    size = 0

    def put(s: str) -> None:
        nonlocal size
        text.append(s)
        size += len(s)

    for k, line in enumerate(lines):
        if k in out or not line[4]:
            continue
        here = (line[0], line[1])
        said = "".join(text[-1:])
        if was is not None:
            first = line[4][0][4]
            goes_on = not _ENDS.search(said) and first[:1].islower()       # the paragraph goes on in another block, column or page
            hyphen = len(said) > 2 and said[-1] in "-\u00ad\u2010" and said[-2].isalpha() and first[:1].islower() and (here == was or goes_on)
            if hyphen:
                text[-1], size = said[:-1], size - 1
                words[-1][1] -= 1
            elif here == was or goes_on:
                put(" ")
            else:
                put("\n\n")
        was = here
        for n, (x0, y0, x1, y1, word) in enumerate(line[4]):
            if n:
                put(" ")
            words.append([size, size + len(word), line[0], x0, y0, x1, y1])
            put(word)
    return {"text": "".join(text), "words": words}


def draw_page(data: bytes, page: int, width: int) -> tuple[bytes, str]:
    """A page as a picture ``width`` pixels wide: ``(bytes, content type)``."""
    with _turn, _open(data) as doc:
        if not 0 <= page < len(doc):
            raise Unreadable(f"the document has no page {page + 1}")
        one = doc[page]
        scale = width / max(1.0, one.rect.width)
        drawn = one.get_pixmap(matrix=_library().Matrix(scale, scale), alpha=False)
        raw, size = bytes(drawn.samples), (drawn.width, drawn.height)
        plain = drawn.tobytes("png") if drawn.n != 3 else b""
    if plain:
        return plain, "image/png"
    try:
        from PIL import Image
    except ImportError:
        with _turn, _open(data) as doc:
            return doc[page].get_pixmap(matrix=_library().Matrix(scale, scale), alpha=False).tobytes("png"), "image/png"
    out = io.BytesIO()
    Image.frombytes("RGB", size, raw).save(out, "WEBP", quality=88, method=2)
    return out.getvalue(), "image/webp"
