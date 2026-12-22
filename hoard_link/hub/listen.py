"""The list to listen to, from any app (facet ``listen``).

The voice app keeps the list, prepares the sound and plays it; the Hub takes things to it, opening it when it is closed,
and answers with the last list it saw while it is away (``saved: true``).

* ``GET /api/listen`` the list in order, what is left of it and when it will be ready; ``?minutes=45&rate=1.2``, what fits;
* ``POST /api/listen`` ``{things: [{uri | url | text | path, title?}], style?: "read" | "talk", when?: "free" | "now", first?}``.

Tool: ``hub_listen``. What the list can do beyond that (order, marks, places) are the tools of the voice app itself.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Optional

from hoard_link.atomic import write_text_atomic

from .facets import Facet, Request, deny_anonymous

ROUTE = "/api/listen"
APP = "boltagon"
MAX_THINGS = 40


class ListenFacet(Facet):
    id = "listen"

    def __init__(self, hub: Any):
        super().__init__(hub)
        self._path = os.path.join(hub.config.data_dir, "listen.json")
        self._lock = threading.Lock()

    def _call(self, tool: str, arguments: dict[str, Any], timeout: float) -> dict[str, Any]:
        answer = self.hub.call_app(APP, tool, arguments, timeout=timeout)
        if answer.get("ok") and isinstance(answer.get("result"), dict):
            return {"ok": True, **answer["result"]}
        error = answer.get("error")
        found = error.get("detail", error) if isinstance(error, dict) else error
        text = (found.get("details") or {}).get("message_es") or found.get("message") if isinstance(found, dict) else found
        return {"ok": False, "status": answer.get("status"), "code": str(found.get("code") or "") if isinstance(found, dict) else "",
                "error": str(text or "the list to listen to does not answer")[:400]}

    # -- reading -----------------------------------------------------------------
    def listing(self, minutes: float = 0, rate: float = 1.0) -> dict[str, Any]:
        found = self._call("listening_queue", {"minutes": minutes, "rate": rate} if minutes else {}, 20)
        if minutes:
            return found
        with self._lock:
            if found["ok"]:
                try:
                    write_text_atomic(self._path, json.dumps({"seen": time.time(), "list": found}, ensure_ascii=False))
                except OSError:
                    pass
                return found
            try:
                with open(self._path, encoding="utf-8") as fh:
                    kept = json.load(fh)
                return {**kept["list"], "saved": True, "seen": kept["seen"], "reason": found["error"]}
            except (OSError, ValueError, KeyError, TypeError):
                return found

    # -- adding ------------------------------------------------------------------
    def add(self, body: dict[str, Any]) -> dict[str, Any]:
        things = body.get("things") if isinstance(body.get("things"), list) else [body]
        shared = {key: body[key] for key in ("style", "when", "first", "voice") if body.get(key) not in (None, "")}
        wanted = [{**shared, **{key: thing[key] for key in ("uri", "url", "text", "path", "title") if thing.get(key)}} for thing in things[:MAX_THINGS] if isinstance(thing, dict)]
        wanted = [thing for thing in wanted if any(thing.get(key) for key in ("uri", "url", "text", "path"))]
        if not wanted:
            return {"ok": False, "status": 400, "error": "send things: [{uri | url | text | path}]"}
        for thing in wanted:            # one source each: the address says more than a copy
            for key in ("path", "url", "text") if thing.get("uri") else ("text",) if thing.get("path") or thing.get("url") else ():
                thing.pop(key, None)
        why = self._awake()
        if why:
            return {"ok": False, "status": 503, "code": "app_away", "error": why}
        added, failed = [], []
        for thing in wanted[::-1] if shared.get("first") else wanted:
            answer = self._call("listening_add", thing, 100)
            (added if answer["ok"] else failed).append(answer if answer["ok"] else {**{key: thing[key] for key in ("uri", "title") if key in thing}, "error": answer["error"], "code": answer["code"]})
        if not added:
            return {"ok": False, "status": 409, "code": failed[0]["code"], "error": failed[0]["error"], "failed": failed}
        return {"ok": True, "added": [{"existing": item.get("existing", False), "place": item.get("place"), **(item.get("reading") or {})} for item in added], "failed": failed}

    def _awake(self) -> str:
        """Open the voice app when it is closed; the reason when it cannot be."""
        app = self.hub.app(APP)
        if app is None:
            return "Boltagon no está instalado / Boltagon is not installed"
        if self.hub.call_app(APP, "listening_queue", {}, timeout=8).get("status") is not None:
            return ""
        started = self.hub.start(app.id, wait=True)
        return "" if started.get("ok") else f"Boltagon no arranca / Boltagon did not start: {started.get('error') or ''}".strip()

    # -- routes and tool ---------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE:
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        try:
            minutes, rate = float(req.q("minutes") or 0), float(req.q("rate") or 1)
        except ValueError:
            return {"ok": False, "status": 400, "error": "minutes and rate are numbers"}
        return self.listing(max(0.0, min(minutes, 1440)), max(0.5, min(rate, 3)))

    def post(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE:
            return None
        return deny_anonymous(req) or self.add(req.body)

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text = {"type": "string"}
        return [{
            "name": "hub_listen",
            "description": "The list to listen to on the road / lista para escuchar, leer en voz alta luego.\nWith things ({uri | url | text | path, title}), puts them on it: "
                           "a saved page, a chapter, a document, a recording of any app; style=talk makes a conversation between two voices that explain and question it. "
                           "Without things, reads the list and when it will be ready; minutes: what fits in that time. Keywords: escuchar, audiolibro, podcast, viaje, listen later.",
            "inputSchema": {"type": "object", "properties": {
                "things": {"type": "array", "maxItems": MAX_THINGS, "items": {"type": "object", "properties": {k: text for k in ("uri", "url", "text", "path", "title")}}},
                "style": {"type": "string", "enum": ["read", "talk"]}, "when": {"type": "string", "enum": ["free", "now"]}, "first": {"type": "boolean"},
                "minutes": {"type": "number"}, "rate": {"type": "number"}}, "additionalProperties": False},
        }]

    def handlers(self) -> dict[str, Any]:
        return {"hub_listen": lambda args: self.add(args) if args.get("things") else self.listing(float(args.get("minutes") or 0), float(args.get("rate") or 1))}


__all__ = ["ListenFacet"]
