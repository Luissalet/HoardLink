"""What changed between two versions of a thing, or between two things (facet ``compare``, ``docs/commons/compare.md``).

``POST /api/compare {before, after, names?, limit?}`` and the tool ``hub_compare``. Each side is an address
(``hoard://…``, with ``?revision=…`` or ``?at=…`` for an earlier version), a text, a block of a preview, a whole preview
answer, a table, a list of records or any object. The arithmetic is in :mod:`hoard_link.fam_compare`; here the sides are
fetched: their previews whole, and the bytes of their pictures and meshes. The page paints it with ``<hoard-compare>``.
"""

from __future__ import annotations

from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit

from .. import fam_compare
from .facets import Facet, Reply, Request, deny_anonymous

MAX_LIMIT = 5000
FILES = ("image", "mesh", "audio")   # blocks whose file is read to compare it
SHORT = 400


class CompareFacet(Facet):
    id = "compare"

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
    def _with_file(materials: Any, block: dict[str, Any]) -> dict[str, Any]:
        query = {k: v[0] for k, v in parse_qs(urlsplit(str(block.get("src") or "")).query).items()}
        got = materials.kept_asset(query["kept"]) if query.get("kept") else materials.asset(query["app"], query["src"]) if query.get("app") and query.get("src") else None
        return {**block, "bytes": got.body} if isinstance(got, Reply) and got.body else block

    def compare(self, before: Any, after: Any, names: Any = None, limit: int = 0) -> dict[str, Any]:
        try:
            sides = [self.side(before), self.side(after)]
        except LookupError as exc:
            return {"ok": False, "status": 404, "error": str(exc)}
        result = fam_compare.compare(*sides, names=names if isinstance(names, dict) else None)
        return {"ok": True, **(fam_compare.limited(result, max(1, min(MAX_LIMIT, limit))) if limit else result)}

    # -- routes and tool -----------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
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
                                "tables by cell and formula with rows followed when they move, pictures (how much and where), solids (sizes, volume), objects by field. A one-line summary "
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
