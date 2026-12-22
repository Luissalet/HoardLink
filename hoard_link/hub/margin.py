"""What the margin of a thing has to say, asked once (facet ``margin``).

Every app writes one line for a thing on screen, ``<hoard-related uri="hoard://…">``. What the Hub has about it is of
several owners: the changes proposed for it, what it was made from and what came out of it, where it is embedded, where
the person left it. ``GET /api/things/margin?uri=`` says which of them have something, so the page loads and shows only
those, in the same order in every app::

    {"ok": true, "uri": "hoard://cicero/deck/7", "sections": [
        {"id": "proposals", "order": 20, "tag": "hoard-proposal", "script": "proposals.js", "n": 3, "attrs": {"brief": ""}}, …]}

``tag`` is an element that takes a ``uri``; ``script``, the file of the family that brings it; ``uris``, the things it
names, that the panel of what is known does not repeat. Up to order 50 they go above what the memory relates, the others
below. A facet with something to say about a thing has ``margin(uri)`` ->
``[section(…)]`` and no app writes anything else; it answers from what it keeps, without calling any app. Here are the
readers of the facets that have no ``margin`` of their own.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Iterable, Optional

from .. import fam_materials as fm
from .facets import Facet, Request, deny_anonymous

logger = logging.getLogger("hoard_hub.margin")


def section(id: str, order: int, tag: str, script: str, n: int = 1, *, uris: Iterable[Any] = (), attrs: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """A part of the margin: ``tag`` with this thing's ``uri``, brought by ``/api/family/<script>``."""
    named = [u for u in dict.fromkeys(uris) if u][:60]
    return {"id": id, "order": order, "tag": tag, "script": script, "n": n, **({"uris": named} if named else {}), **({"attrs": attrs} if attrs else {})}


def _place(facet: Any, uri: str) -> list[dict[str, Any]]:
    """Where the person left it, when that was days ago and there is something to pick up."""
    found = facet.place(uri)
    last = found.get("last") or {}
    if not last or (found.get("days") or 0) < 2 or not (last.get("quote") or found.get("left") or found.get("since") or found.get("beside")):
        return []
    return [section("place", 10, "hoard-place", "place.js")]


def _proposals(facet: Any, uri: str) -> list[dict[str, Any]]:
    left = sum((p.get("counts") or {}).get("pending") or 0 for p in facet.list({"status": "ready,open", "limit": 500})["proposals"] if fm.same_thing(p["uri"], uri))
    return [section("proposals", 20, "hoard-proposal", "proposals.js", left, attrs={"brief": ""})] if left else []


def _world(facet: Any, uri: str) -> list[dict[str, Any]]:
    out, origin, made = [], facet.from_made(uri).get("from"), facet.made_of(uri)["made"]
    if origin:
        out.append(section("from", 30, "hoard-made-from", "world.js", uris=[origin["uri"]]))
    if made:
        out.append(section("made", 35, "hoard-made", "world.js", len(made), uris=[r["result"]["uri"] for r in made]))
    return out


def _embeds(facet: Any, uri: str) -> list[dict[str, Any]]:
    around = facet.around(uri)
    n = len(around["in"]) + len(around["holds"])
    return [section("embeds", 60, "hoard-embedded", "embed.js", n)] if n else []


READERS: dict[str, Callable[[Any, str], list[dict[str, Any]]]] = {"coming_back": _place, "proposals": _proposals, "world": _world, "embeds": _embeds}


class MarginFacet(Facet):
    id = "margin"

    def of(self, uri: Any) -> dict[str, Any]:
        """The parts of the margin of a thing, in order. One that fails leaves the others."""
        ref = fm.parse_uri(uri)
        if ref is None:
            return {"ok": False, "status": 400, "reason": "bad_uri", "error": "uri must be hoard://<app>/<kind>/<id>"}
        out: list[dict[str, Any]] = []
        for facet in getattr(self.hub, "facets", []):
            own = getattr(facet, "margin", None)
            read = own if callable(own) else (lambda u, f=facet: READERS[f.id](f, u)) if facet.id in READERS else None
            if read is None or facet is self:
                continue
            try:
                out += [s for s in read(ref.uri) or [] if s.get("tag") and s.get("script")]
            except Exception:  # noqa: BLE001
                logger.exception("%s could not say what it has about %s", facet.id, ref.uri)
        return {"ok": True, "uri": ref.uri, "sections": sorted(out, key=lambda s: (s.get("order") or 100, s["id"]))}

    def get(self, req: Request) -> Optional[Any]:
        if req.path != "/api/things/margin":
            return None
        return deny_anonymous(req) or self.of(req.q("uri"))


__all__ = ["MarginFacet", "section"]
