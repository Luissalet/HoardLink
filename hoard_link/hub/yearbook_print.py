"""The yearbook as a PDF: the page the screen composes (``ui/yearbook_book.js``), printed by the Chromium the Hub already opens its
windows with. The page is written beside the book with its own pictures and fonts, so it is read from the disk and asks nothing
of anybody.

``HOARD_HUB_PRINT_BROWSER`` names another Chromium; ``HOARD_HUB_PRINT_ARGS`` adds arguments (a Linux container needs
``--no-sandbox``)."""

from __future__ import annotations

import glob
import html
import json
import os
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

from .._process import run_hidden
from . import desktop

UI = Path(__file__).with_name("ui")
FONTS = UI / "yearbook-fonts"
#: One weight in each file: a variable font would go into the PDF as drawings, not as a font.
FACES = (("Sans", "source-sans-400", 400, "normal"), ("Sans", "source-sans-600", 600, "normal"), ("Serif", "source-serif-400", 400, "normal"),
         ("Serif", "source-serif-400-italic", 400, "italic"))
TIMEOUT_S = 150
_one = threading.Lock()


def browser(preference: str = "auto") -> Optional[str]:
    found = os.environ.get("HOARD_HUB_PRINT_BROWSER") or desktop.find_browser(preference)
    if found or sys.platform.startswith("win"):
        return found
    root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or os.path.expanduser("~/.cache/ms-playwright")
    kept = sorted(glob.glob(os.path.join(root, "chromium-*", "chrome-linux*", "chrome")))
    return kept[-1] if kept else None


def page(book: dict[str, Any], pictures: str = "pics") -> str:
    """The whole book as one HTML page that composes itself."""
    data = json.dumps(book, ensure_ascii=False).replace("</", "<\\/")
    faces = "".join(f'@font-face{{font-family:"Yearbook {family}";src:url("fonts/{name}.woff2") format("woff2");font-weight:{weight};font-style:{style}}}'
                    for family, name, weight, style in FACES)
    script = (UI / "yearbook_book.js").read_text(encoding="utf-8")
    theme = json.dumps((UI.parent.parent / "ui" / "hoard-theme.css").read_text(encoding="utf-8")).replace("</", "<\\/")
    style = (UI / "yearbook_book.css").read_text(encoding="utf-8")
    return f"""<!doctype html><html lang="{book['lang']}"><head><meta charset="utf-8"><title>{html.escape(book['cover']['title']['text'])}</title>
<style>{faces} html,body{{margin:0;padding:0}} {style}</style></head><body><div class="yb-host" id="book"></div><script>{script}</script>
<script>(async () => {{
  const fonts = ['400 12px "Yearbook Sans"', '600 12px "Yearbook Sans"', '400 12px "Yearbook Serif"', 'italic 400 12px "Yearbook Serif"'];
  await Promise.all(fonts.map((f) => document.fonts.load(f, 'aáñ«»—').catch(() => 0)));
  Yearbook.tones = Yearbook.tonesIn({theme});
  const made = await Yearbook.compose({data}, {{ host: document.getElementById('book'), src: (p) => {json.dumps(pictures)} + '/' + p.file }});
  await Promise.all([...document.images].map((i) => i.decode().catch(() => 0)));
  document.documentElement.dataset.pages = made.pages.length;
}})();</script></body></html>"""


def pages_in(path: str) -> int:
    with open(path, "rb") as fh:
        return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", fh.read()))


def print_book(hub: Any, book: dict[str, Any], folder: str, out: str) -> dict[str, Any]:
    exe = browser(str(getattr(hub.config, "browser", None) or "auto"))
    if not exe:
        return {"ok": False, "code": "no_browser", "error": "Hace falta Edge o Chrome para hacer el PDF / Edge or Chrome is needed to make the PDF"}
    root = Path(folder)
    os.makedirs(root / "fonts", exist_ok=True)
    for _family, name, _weight, _style in FACES:
        shutil.copyfile(FONTS / f"{name}.woff2", root / "fonts" / f"{name}.woff2")
    source = root / "print.html"
    source.write_text(page(book), encoding="utf-8")
    fresh = out + ".new"
    with _one, tempfile.TemporaryDirectory(prefix="yearbook-", ignore_cleanup_errors=True) as profile:
        if os.path.exists(fresh):
            os.remove(fresh)
        args = [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--disable-background-networking",
                f"--user-data-dir={profile}", "--allow-file-access-from-files", "--no-pdf-header-footer", "--generate-pdf-document-outline", "--virtual-time-budget=60000",
                *os.environ.get("HOARD_HUB_PRINT_ARGS", "").split(), f"--print-to-pdf={fresh}", source.as_uri()]
        try:
            done = run_hidden(args, capture_output=True, timeout=TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - it did not start, or it took too long
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
        if not os.path.isfile(fresh):
            return {"ok": False, "error": (done.stderr or b"").decode("utf-8", "replace")[-300:] or "the browser wrote no file"}
        count = pages_in(fresh)
        if count < 6:
            os.remove(fresh)
            return {"ok": False, "error": f"the book came out with {count} pages"}
        os.replace(fresh, out)
    return {"ok": True, "pages": count}
