"""The night turn of Faustus, for the Hub's page and for any agent (facet ``night``).

At night Faustus finishes up to three things the person left half done; in the morning they are kept or discarded.
Faustus does the work and keeps the pieces; the Hub forwards ``/api/night/…`` to ``/api/night-shift/…`` wherever
Faustus runs, and answers with the last pieces it saw while Faustus is down (``saved: true``).

* ``GET /api/night`` the pieces, the questions and the day's suggestion (Faustus's ``/deliveries``);
* ``GET /api/night/deliveries/<id>`` one whole, ``/preview`` (a page for a sandboxed frame) and ``/preview.png``;
* ``POST /api/night/deliveries/<id>/decide``, ``POST /api/night/suggestion/<id>/decide``;
* ``GET|POST /api/night/queue``, ``POST /api/night/queue/<id>/remove``: «do it tonight», from any thing of any app;
* ``GET /api/night/plan``, ``GET /api/night/pick``, ``POST /api/night/tonight``, ``POST /api/night/settings``.

Tools: ``hub_night`` (reads), ``hub_night_queue``, ``hub_night_decide``.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

from ..atomic import replace_with_retry
from .dojo import _NoRedirect, _url
from .facets import Facet, Reply, Request, deny_anonymous

ROUTE = "/api/night"
THERE = "/api/night-shift"
READS = re.compile(r"/(?:deliveries(?:/p_[0-9a-f]{12}(?:/preview(?:\.png)?)?)?|plan|pick|queue|settings|suggestion)")
WRITES = re.compile(r"/(?:deliveries/p_[0-9a-f]{12}/decide|suggestion/o_[0-9a-f]{12}/decide|queue|queue/m_[0-9a-f]{12}/remove|tonight|settings)")
FRAME = "sandbox allow-scripts; default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; script-src 'unsafe-inline'"
AWAY = "Faustus no contesta ahora / Faustus does not answer now"


class NightFacet(Facet):
    id = "night"

    def __init__(self, hub: Any):
        super().__init__(hub)
        self._path = os.path.join(hub.config.data_dir, "night.json")
        self._lock = threading.Lock()
        self._known = (0.0, "")
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    # -- Faustus -----------------------------------------------------------------
    def _base(self) -> str:
        """Where Faustus is. Its health probe is short and a Faustus at work can miss it, so an address that answered
        in the last two minutes is still asked."""
        found = _url(self.hub)
        if found:
            self._known = (time.monotonic(), found)
        elif (self.hub.placement.state().get("job") or {}).get("running") or time.monotonic() - self._known[0] > 120:
            return ""
        return self._known[1]

    def _ask(self, method: str, path: str, body: Any = None, timeout: float = 30.0) -> tuple[Optional[int], bytes, str]:
        """``(status, body, content type)``; status None when Faustus does not answer."""
        base = self._base()
        if not base:
            return None, b"", ""
        request = urllib.request.Request(base + THERE + path, method=method, headers={
            "Authorization": "Bearer " + self.hub.token, "Accept": "application/json", "Content-Type": "application/json"},
            data=json.dumps(body or {}, ensure_ascii=False).encode("utf-8") if method == "POST" else None)
        try:
            with self._opener.open(request, timeout=timeout) as answer:
                return answer.status, answer.read(), answer.headers.get_content_type()
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, exc.read(), exc.headers.get_content_type()
        except (OSError, ValueError):
            return None, b"", ""

    def _json(self, method: str, path: str, body: Any = None, timeout: float = 30.0) -> dict[str, Any]:
        status, raw, _kind = self._ask(method, path, body, timeout)
        if status is None:
            return {"ok": False, "status": 503, "code": "faustus_unavailable", "error": AWAY}
        try:
            data = json.loads(raw.decode("utf-8").replace(f'"{THERE}/', f'"{ROUTE}/'))
        except ValueError:
            data = None
        if status >= 400 or not isinstance(data, dict):
            detail = (data or {}).get("detail") or (data or {}).get("error") if isinstance(data, dict) else ""
            return {"ok": False, "status": status if status >= 400 else 502, "error": str(detail or f"HTTP {status}")[:400]}
        return data

    def _how(self) -> dict[str, Any]:
        """What the turn that goes on is really doing: resting because the person said so, or waiting for them to finish (``waits``)."""
        plan = self._json("GET", "/plan", timeout=12)
        now = plan.get("night") if isinstance(plan.get("night"), dict) else {}
        if now.get("state") in ("skipped", "stopped"):
            return {"state": now["state"]}
        return {"waits": str(now["waiting_for"])} if now.get("waiting_for") and not plan.get("making") else {}

    def deliveries(self, night: str = "") -> dict[str, Any]:
        """The pieces to show: from Faustus, or the last ones seen while it is down."""
        found = self._json("GET", "/deliveries" + ("?" + urllib.parse.urlencode({"night": night}) if night else ""), timeout=12)
        if night:
            return found
        if found.get("ok") and found.get("state") in ("planning", "working"):
            found = {**found, **self._how()}
        with self._lock:
            if found.get("ok"):
                try:
                    tmp = self._path + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as fh:
                        json.dump({"seen": time.time(), "night": found}, fh, ensure_ascii=False)
                    replace_with_retry(tmp, self._path)
                except OSError:
                    pass
                return found
            try:
                with open(self._path, encoding="utf-8") as fh:
                    kept = json.load(fh)
                return {**kept["night"], "saved": True, "seen": kept["seen"], "reason": found.get("error")}
            except (OSError, ValueError, KeyError, TypeError):
                return found

    # -- routes ------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        if req.path == ROUTE:
            return self.deliveries(str(req.q("night") or ""))
        rest = req.path[len(ROUTE):]
        if not READS.fullmatch(rest):
            return {"ok": False, "status": 404, "error": "no such page of the night"}
        if rest.endswith(("/preview", "/preview.png")):
            status, raw, kind = self._ask("GET", rest)
            if status != 200:
                return {"ok": False, "status": status or 503, "error": AWAY if status is None else "this piece has no preview"}
            picture = rest.endswith(".png")
            return Reply(body=raw, content_type="image/png" if picture else "text/html; charset=utf-8",
                         headers={"Cache-Control": "no-store", **({} if picture else {"Content-Security-Policy": FRAME})})
        return self._json("GET", rest, timeout=60 if rest == "/pick" else 20)

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        rest = req.path[len(ROUTE):]
        if not WRITES.fullmatch(rest):
            return {"ok": False, "status": 404, "error": "no such action of the night"}
        return self._json("POST", rest, req.body, timeout=240 if rest.endswith("/decide") else 30)

    # -- tools -------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text = {"type": "string"}
        return [{
            "name": "hub_night",
            "description": "What Faustus finished overnight and is waiting for a decision, with the day's suggestion / qué terminó "
                           "Faustus esta noche.\nwhat: deliveries (default; id for one whole piece), plan (hours, how it goes, "
                           "queue) or pick (what it would choose now and what it leaves out, with why). Read only. "
                           "Keywords: turno de noche, night shift, piezas.",
            "inputSchema": {"type": "object", "properties": {"what": {"type": "string", "enum": ["deliveries", "plan", "pick"]}, "id": text,
                                                             "night": {**text, "description": "YYYY-MM-DD of an earlier morning"}}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }, {
            "name": "hub_night_queue",
            "description": "Leave something for tonight / que lo haga esta noche.\nuri: any thing of any app; or session_id, document_id, "
                           "note_id, assignment_id of Faustus; or only an instruction. It is finished apart from the person's data and "
                           "shown in the morning to keep or discard. when=now makes it at once. convert (with uri): turn it into that kind of thing, "
                           "with the family's conversions; convertir de noche. remove: a mark to take off.",
            "inputSchema": {"type": "object", "properties": {k: text for k in ("uri", "title", "instruction", "session_id", "document_id", "note_id", "assignment_id", "convert", "remove")}
                            | {"when": {"type": "string", "enum": ["tonight", "now"]}}, "additionalProperties": False},
        }, {
            "name": "hub_night_decide",
            "description": "Carry out the person's decision about a piece of the night / conservar o descartar una pieza.\nOnly when the "
                           "person said it. decision: keep (changes: only those numbers), discard (reason), continue, undo; for a "
                           "suggestion (o_…): order or dismiss.",
            "inputSchema": {"type": "object", "properties": {"id": text, "decision": {"type": "string", "enum": ["keep", "discard", "continue", "undo", "order", "dismiss"]},
                                                             "changes": {"type": "array", "items": {"type": "integer"}}, "reason": text,
                                                             "when": {"type": "string", "enum": ["now", "tonight"]}},
                            "required": ["id", "decision"], "additionalProperties": False},
        }]

    def handlers(self) -> dict[str, Any]:
        def ident(value: Any, prefix: str) -> str:
            return str(value) if re.fullmatch(prefix + r"_[0-9a-f]{12}", str(value or "")) else ""

        def read(args: dict[str, Any]) -> dict[str, Any]:
            what = args.get("what") or "deliveries"
            if what == "deliveries" and args.get("id"):
                piece = ident(args["id"], "p")
                return self._json("GET", f"/deliveries/{piece}") if piece else {"ok": False, "error": "id is a piece, p_…"}
            return self.deliveries(str(args.get("night") or "")) if what == "deliveries" else self._json("GET", f"/{what}", timeout=60)

        def queue(args: dict[str, Any]) -> dict[str, Any]:
            if args.get("remove"):
                mark = ident(args["remove"], "m")
                return self._json("POST", f"/queue/{mark}/remove") if mark else {"ok": False, "error": "remove is a mark, m_…"}
            return self._json("POST", "/queue", {**args, "source": "hub"})

        def decide(args: dict[str, Any]) -> dict[str, Any]:
            piece, offer = ident(args.get("id"), "p"), ident(args.get("id"), "o")
            if not piece and not offer:
                return {"ok": False, "error": "id is a piece (p_…) or a suggestion (o_…)"}
            where = f"/deliveries/{piece}/decide" if piece else f"/suggestion/{offer}/decide"
            return self._json("POST", where, {k: args[k] for k in ("decision", "changes", "reason", "when") if args.get(k)}, timeout=240)
        return {"hub_night": read, "hub_night_queue": queue, "hub_night_decide": decide}


__all__ = ["NightFacet"]
