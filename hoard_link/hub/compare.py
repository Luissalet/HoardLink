"""What changed between two versions of a thing, or between two things (facet ``compare``, ``docs/commons/compare.md``).

``POST /api/compare {before, after, names?, limit?}`` and the tool ``hub_compare``. Each side is an address
(``hoard://…``, with ``?revision=…`` or ``?at=…`` for an earlier version), a text, a block of a preview, a whole preview
answer, a table, a list of records or any object. The arithmetic is in :mod:`hoard_link.fam_compare`; here the sides are
fetched: their previews whole, the bytes of their pictures, meshes and sounds, and the pages of their documents. The page paints it with
``<hoard-compare>``, which asks for the pages of a document here: ``GET /api/compare/sheets?src=`` (text, words with their boxes and pictures) and
``GET /api/compare/page?src=&n=&w=`` (a page drawn), and for what two videos have in common: ``GET /api/compare/film?before=&after=`` (shots, pairs
and changes). ``src``, ``before`` and ``after`` are there the address a preview gives for the file.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit

from .. import fam_compare
from . import compare_film, compare_pages
from .facets import Facet, Reply, Request, deny_anonymous

MAX_LIMIT = 5000
FILES = ("image", "mesh", "audio", "document", "video")   # blocks whose file is read to compare it
SHORT = 400
KEEP_FILES, KEEP_S = 6, 600.0        # documents in the hand while somebody looks at them


class CompareFacet(Facet):
    id = "compare"

    def __init__(self, hub: Any) -> None:
        super().__init__(hub)
        self._lock, self._reading = threading.Lock(), threading.Lock()
        self._told: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._files: OrderedDict[str, tuple[float, bytes]] = OrderedDict()
        self._sheets: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._drawn: OrderedDict[tuple[str, int, int], tuple[bytes, str]] = OrderedDict()

    def side(self, value: Any) -> Any:
        """What an address holds, with the files the comparison reads; anything else, as it came."""
        if not isinstance(value, str) or not value.strip().lower().startswith("hoard://"):
            return value
        address, _, query = value.strip().partition("?")
        asked = {k: v[0] for k, v in parse_qs(query).items()}
        materials = self.hub.facet("materials")
        if materials is None:
            raise LookupError("the list of things is not available")
        view = materials.preview(address, asked.get("revision", ""), asked.get("at", ""), True)
        if view.get("ok") is False or not isinstance(view.get("blocks"), list):
            raise LookupError(str(view.get("error") or "that thing could not be read"))
        return {**view, "blocks": [self._with_file(materials, b) if b.get("as") in FILES else {**b, "images": [self._with_file(materials, p) for p in b.get("images") or []]}
                                   if b.get("as") == "gallery" else b for b in view["blocks"]]}

    @staticmethod
    def _bytes(materials: Any, src: Any) -> Optional[bytes]:
        """The file behind the address a preview gives."""
        query = {k: v[0] for k, v in parse_qs(urlsplit(str(src or "")).query).items()}
        got = materials.kept_asset(query["kept"]) if query.get("kept") else materials.asset(query["app"], query["src"]) if query.get("app") and query.get("src") else None
        return got.body if isinstance(got, Reply) and got.body else None

    def _with_file(self, materials: Any, block: dict[str, Any]) -> dict[str, Any]:
        if block.get("lost"):
            return block
        body = self._bytes(materials, block.get("src"))
        if body is None:
            return block
        if block.get("as") != "document":
            return {**block, "bytes": body}
        try:
            return {**block, "sheets": self.sheets(body)}
        except (compare_pages.Unreadable, ImportError):
            return block

    @staticmethod
    def _papers(before: Any, after: Any) -> None:
        """Two documents of which one has no pages (Word against its PDF) are compared by their words."""
        rows = [[b for b in side.get("blocks") or [] if b.get("as") == "document" and b.get("sheets")] if isinstance(side, dict) and isinstance(side.get("blocks"), list) else [] for side in (before, after)]
        for pair in zip(*rows):
            if not all(b["sheets"]["pages"] for b in pair):
                for b in pair:
                    b.update({"as": "text", "format": "plain", "text": b["sheets"]["text"]})

    # -- the shots of two videos -------------------------------------------------------------------------------------------------------
    def film(self, a: bytes, b: bytes) -> dict[str, Any]:
        key = hashlib.sha1(a).hexdigest() + hashlib.sha1(b).hexdigest()
        with self._lock:
            known = self._told.get(key)
        if known is None:
            with self._reading:                                      # one at a time: it takes the machine for a while
                known = compare_film.compare_films(*(compare_film.read_film(v) for v in (a, b)))
            with self._lock:
                self._told[key] = known
                while len(self._told) > KEEP_FILES:
                    self._told.popitem(last=False)
        return known

    def _films(self, before: Any, after: Any) -> None:
        """What only two videos together say, in the block of the second."""
        rows = [[b for b in side.get("blocks") or [] if b.get("as") == "video" and b.get("bytes")] if isinstance(side, dict) and isinstance(side.get("blocks"), list) else [] for side in (before, after)]
        for x, y in zip(*rows):
            try:
                y["against"] = self.film(x["bytes"], y["bytes"])
            except (compare_film.Unreadable, ImportError):
                pass

    def _video(self, req: Request) -> Any:
        materials = self.hub.facet("materials")
        files = [self._bytes(materials, req.q(k)) if materials is not None else None for k in ("before", "after")]
        if not files[0] or not files[1]:
            return {"ok": False, "status": 404, "error": "that file is not there"}
        try:
            return {"ok": True, **self.film(*files)}
        except compare_film.Unreadable as exc:
            return {"ok": False, "status": 415, "error": str(exc)}
        except ImportError:
            return {"ok": False, "status": 501, "error": "ffmpeg is not installed"}

    # -- the pages of a document ------------------------------------------------------------------------------------------------------
    def sheets(self, body: bytes) -> dict[str, Any]:
        key = hashlib.sha1(body).hexdigest()
        with self._lock:
            known = self._sheets.get(key)
        if known is None:
            known = compare_pages.read_document(body)
            with self._lock:
                self._sheets[key] = known
                while len(self._sheets) > KEEP_FILES:
                    self._sheets.popitem(last=False)
        return known

    def _file(self, src: str) -> Optional[bytes]:
        with self._lock:
            kept = self._files.get(src)
            if kept and time.monotonic() - kept[0] < KEEP_S:
                self._files.move_to_end(src)
                return kept[1]
        materials = self.hub.facet("materials")
        body = self._bytes(materials, src) if materials is not None else None
        if body is not None:
            with self._lock:
                self._files[src] = (time.monotonic(), body)
                while len(self._files) > KEEP_FILES:
                    self._files.popitem(last=False)
        return body

    def _document(self, req: Request) -> Any:
        src = str(req.q("src") or "")
        drawing = req.path.endswith("/page")
        body = self._file(src) if drawing else None
        if body is None:                                             # what changed is asked first, and always looks again
            with self._lock:
                self._files.pop(src, None)
            body = self._file(src)
        if body is None:
            return {"ok": False, "status": 404, "error": "that file is not there"}
        try:
            if not drawing:
                return {"ok": True, **self.sheets(body)}
            n, wide = max(0, req.q_int("n", 0)), max(200, min(2400, req.q_int("w", 1000)))
            key = (hashlib.sha1(body).hexdigest(), n, wide)
            with self._lock:
                got = self._drawn.get(key)
            if got is None:
                got = compare_pages.draw_page(body, n, wide)
                with self._lock:
                    self._drawn[key] = got
                    while len(self._drawn) > 80:
                        self._drawn.popitem(last=False)
            return Reply(body=got[0], content_type=got[1], headers={"Cache-Control": "private, max-age=600"})
        except compare_pages.Unreadable as exc:
            return {"ok": False, "status": 415, "error": str(exc)}
        except ImportError:
            return {"ok": False, "status": 501, "error": "the reader of documents is not installed"}

    def compare(self, before: Any, after: Any, names: Any = None, limit: int = 0) -> dict[str, Any]:
        try:
            sides = [self.side(before), self.side(after)]
        except LookupError as exc:
            return {"ok": False, "status": 404, "error": str(exc)}
        self._papers(*sides)
        self._films(*sides)
        result = fam_compare.compare(*sides, names=names if isinstance(names, dict) else None)
        return {"ok": True, **(fam_compare.limited(result, max(1, min(MAX_LIMIT, limit))) if limit else result)}

    # -- routes and tool -----------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path in ("/api/compare/sheets", "/api/compare/page"):
            return deny_anonymous(req) or self._document(req)
        if req.path == "/api/compare/film":
            return deny_anonymous(req) or self._video(req)
        if req.path != "/api/compare":
            return None
        return deny_anonymous(req) or self._asked({"before": req.q("before"), "after": req.q("after"), "limit": req.q_int("limit")})

    def post(self, req: Request) -> Optional[Any]:
        if req.path != "/api/compare":
            return None
        return deny_anonymous(req) or self._asked(req.body if isinstance(req.body, dict) else {})

    def _asked(self, body: dict[str, Any]) -> dict[str, Any]:
        if body.get("before") is None and body.get("after") is None:
            return {"ok": False, "status": 400, "error": "before and after are required (one of them may be null: there was nothing)"}
        limit = body.get("limit")
        return self.compare(body.get("before"), body.get("after"), body.get("names"), limit if isinstance(limit, int) and not isinstance(limit, bool) else 0)

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        side = {"description": "An address (hoard://<app>/<kind>/<id>, with ?revision=<r> or ?at=<ISO date> for an earlier version), a text, a table {columns, rows}, a list of records or any object."}
        return [{"name": "hub_compare", "annotations": {"readOnlyHint": True},
                 "description": "What changed between two versions of a thing, or between two things / qué ha cambiado entre dos versiones.\nTexts by sentence and word (what moved is a move), "
                                "tables by cell and formula with rows followed when they move, pictures (how much and where), decks slide by slide, documents with the page, "
                                "sounds and videos with their seconds, solids (sizes, volume), objects by field. A one-line summary "
                                "with figures and each change with its place, before and after. hub_thing_versions lists the earlier versions kept. Long values are cut at 400 characters. "
                                "Keywords: comparar, diferencia, antes y después, versiones, diff.",
                 "inputSchema": {"type": "object", "additionalProperties": False, "required": ["before", "after"], "properties": {
                     "before": side, "after": side, "names": {"type": "object", "description": "What the fields of an object are called: {\"eyes\": \"Ojos\"}."},
                     "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 40}}}}]

    def handlers(self) -> dict[str, Any]:
        def cut(value: Any) -> Any:
            return value[:SHORT] + "…" if isinstance(value, str) and len(value) > SHORT else value

        def run(a: dict[str, Any]) -> dict[str, Any]:
            got = self.compare(a.get("before"), a.get("after"), a.get("names"), a.get("limit") or 40)
            got.pop("status", None)
            if got.get("changes"):                    # the pieces of a sentence are for painting it; before and after say the same
                got["changes"] = [{k: cut(v) for k, v in c.items() if k != "parts"} for c in got["changes"]]
            return got
        return {"hub_compare": run}


__all__ = ["CompareFacet"]
