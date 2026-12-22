"""The first page of a PDF as a picture. The Hub has no PDF library of its own: it uses one of its Python, one of an app that
has it (its interpreter is in the app's manifest, so the app does not have to be running) or ``pdftoppm``. Drawing happens in a
process of its own: a damaged file cannot take the Hub with it."""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any, Iterable, Optional

from .. import proc

logger = logging.getLogger("hoard_hub.first_page")

WIDTH = 900
_CHECK = ("import importlib.util as u,sys;"
          "sys.exit(0 if (u.find_spec('pypdfium2') and u.find_spec('PIL')) or u.find_spec('pymupdf') or u.find_spec('fitz') else 3)")
_DRAW = r"""
import json, sys
src, out, width = sys.argv[1], sys.argv[2], int(sys.argv[3])
try:
    import pypdfium2, PIL
    doc = pypdfium2.PdfDocument(src); page = doc[0]
    picture = page.render(scale=width / page.get_width()).to_pil().convert("RGB")
    picture.save(out, "JPEG", quality=86); size = picture.size; pages = len(doc)
except ImportError:
    try: import pymupdf
    except ImportError: import fitz as pymupdf
    doc = pymupdf.open(src); page = doc[0]; zoom = width / page.rect.width
    drawn = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False); drawn.save(out, output="jpg")
    size = (drawn.width, drawn.height); pages = doc.page_count
print(json.dumps({"width": size[0], "height": size[1], "pages": pages}))
"""
_lock = threading.Lock()
_python: dict[str, Optional[str]] = {}


def interpreter(candidates: Iterable[str]) -> Optional[str]:
    """The first Python that can draw a page. Remembered for the life of the Hub."""
    with _lock:
        if "it" not in _python:
            _python["it"] = None
            for path in dict.fromkeys([sys.executable, *candidates]):
                name = os.path.basename(path or "").lower()
                if not path or not name.startswith("python") or not os.path.isfile(path):
                    continue
                try:
                    if proc.run([path, "-I", "-c", _CHECK], timeout=20).returncode == 0:
                        _python["it"] = path.replace("pythonw.exe", "python.exe") if os.path.isfile(path.replace("pythonw.exe", "python.exe")) else path
                        break
                except Exception:  # noqa: BLE001 - an interpreter that does not start is not the one
                    continue
        return _python["it"]


def draw(pdf: str, out: Path, candidates: Iterable[str] = (), *, width: int = WIDTH) -> Optional[dict[str, Any]]:
    """Writes ``out`` (a JPEG) and answers ``{"width", "height", "pages"}``, or None when there is nothing to draw it with."""
    out.parent.mkdir(parents=True, exist_ok=True)
    python = interpreter(candidates)
    if python:
        done = proc.run([python, "-I", "-c", _DRAW, pdf, str(out), str(width)], timeout=60)
        if done.returncode == 0:
            return json.loads(str(done.stdout).strip().splitlines()[-1])
        logger.info("the first page of %s could not be drawn: %s", os.path.basename(pdf), str(done.stderr)[-300:])
        return None
    tool = proc.which("pdftoppm")
    if not tool:
        return None
    done = proc.run([tool, "-jpeg", "-singlefile", "-f", "1", "-l", "1", "-scale-to-x", str(width), "-scale-to-y", "-1", pdf, str(out.with_suffix(""))], timeout=60)
    made = out.with_suffix(".jpg")
    if done.returncode != 0 or not made.is_file():
        return None
    if made != out:
        made.replace(out)
    info, pages = proc.which("pdfinfo"), None
    if info:
        said = str(proc.run([info, pdf], timeout=20).stdout)
        pages = next((int(line.split(":")[1]) for line in said.splitlines() if line.startswith("Pages:")), None)
    return {"width": None, "height": None, "pages": pages}


__all__ = ["draw", "interpreter"]
