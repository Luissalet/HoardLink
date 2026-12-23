"""What waits for the person, from every part of the Hub, in one list (facet ``waiting``).

Proposals of the apps, pieces of the night and its questions, the idea of the day, notices that expire, conversions that lack
a detail, orders, shortcuts, what is at the door without a place, results redone beside the old one. Each one stays with its
owner: here nothing is kept, only read, and an answer goes to the owner's own route.

**A part of the Hub says what it has waiting** with a method ``waiting()`` that returns rows (:func:`row`). The facets that
had none are read by the functions at the end of this file. A source that is slow or fails leaves its last word and does not
hold the others.

A row: ``{id, kind, app, app_name, uri, type, title, text: {es, en}, at, expires, n, image, open, actions, ref}``. ``id`` is
steady (``proposal:cicero/01KD…``); ``at`` and ``expires`` are epochs; ``n`` how many decisions it holds. An action is
``{id, label: {es, en}, path, body, ask?}``: whoever paints the row sends ``body`` to ``path`` with no need to know whose it
is. ``ask`` ``{arg, label, options?}`` says that the person has to write or choose something first, which goes in ``body[arg]``.

``GET /api/waiting?kind=&app=&limit=`` · ``GET /api/waiting/count`` · ``POST /api/waiting/act {id, action, value?}``. Tools
``hub_waiting`` and ``hub_waiting_act``. Event ``waiting.changed {total, expiring}`` when something enters or leaves.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Iterable, Optional
from urllib.parse import quote

from .. import fam_materials as fm
from ..since import resolve_since
from .facets import Facet, Request, deny_anonymous

logger = logging.getLogger("hoard_hub.waiting")

ROUTE = "/api/waiting"
FRESH_S = 4.0                    # an answer this new is not asked again
PATIENCE_S = 1.5                 # what the slow sources get before the list goes out with their last word
SOON_S = 36 * 3600.0
SETTLE_S = 1.0
#: Kinds, in the order they are shown when nothing expires: name on screen, singular.
KINDS: dict[str, dict[str, str]] = {
    "question": {"es": "Pregunta", "en": "Question"},
    "conversion": {"es": "Conversión a medias", "en": "Unfinished conversion"},
    "notice": {"es": "Aviso", "en": "Notice"},
    "night": {"es": "Hecho de noche", "en": "Made at night"},
    "piece": {"es": "Pieza de una orden", "en": "Piece of an order"},
    "proposal": {"es": "Propuesta", "en": "Proposal"},
    "shortcut": {"es": "Atajo", "en": "Shortcut"},
    "offer": {"es": "Versión nueva", "en": "New version"},
    "gate": {"es": "Entrega de producción", "en": "Production delivery"},
    "capture": {"es": "Sin sitio", "en": "No place yet"},
    "said": {"es": "Dicho sin conexión", "en": "Said without a connection"},
    "suggestion": {"es": "Idea del día", "en": "Idea of the day"},
}
#: Events after which the list may be another one.
HEARD = ("proposal.", "night.", "hub.summary.", "notify.", "materials.", "order.", "agora.order", "shortcut.", "capture.", "world.", "talk.")
KEEP, DISCARD = {"es": "Conservar", "en": "Keep"}, {"es": "Descartar", "en": "Discard"}
#: What a part of the Hub may say in one word, with the words of the button.
NAMED = {"keep": KEEP, "discard": DISCARD, "again": {"es": "Repetir", "en": "Do it again"}, "skip": {"es": "Saltar", "en": "Skip"}, "answer": {"es": "Contestar", "en": "Answer"},
         "change": {"es": "Así no", "en": "Not like this"}}


def both(es: Any, en: Any = None) -> dict[str, str]:
    return {"es": str(es or ""), "en": str(es if en is None else en or "")}


def _said(value: Any) -> dict[str, str]:
    return {"es": str(value.get("es") or value.get("en") or ""), "en": str(value.get("en") or value.get("es") or "")} if isinstance(value, dict) else both(value)


def _ts(value: Any) -> Optional[float]:
    """An epoch from an epoch or an ISO date; None when it says nothing."""
    if isinstance(value, bool) or value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return resolve_since(str(value))
    except ValueError:
        return None


def action(id: str, label: Any, path: str, body: Optional[dict[str, Any]] = None, *, ask: Optional[dict[str, Any]] = None,
           undo: Optional[tuple[str, dict[str, Any]]] = None) -> dict[str, Any]:
    out = {"id": id, "label": _said(label), "path": path, "body": body or {}}
    return {**out, **({"ask": ask} if ask else {}), **({"undo": {"path": undo[0], "body": undo[1]}} if undo else {})}


def row(id: str, kind: str, title: Any, *, text: Any = "", at: Any = None, expires: Any = None, app: str = "", uri: Any = None, type: str = "", n: int = 1,
        image: Any = None, open: Any = None, actions: Iterable[dict[str, Any]] = (), ref: Any = None, **more: Any) -> dict[str, Any]:
    """One thing that waits. Whatever a facet adds in ``more`` is passed on as it is."""
    title = title if isinstance(title, dict) else str(title or "")
    return {"id": id, "kind": kind, "app": app, "uri": uri or None, "type": type or None, "title": title, "text": _said(text), "at": _ts(at) or 0.0, "expires": _ts(expires),
            "n": max(1, int(n or 1)), "image": image or None, "open": open or uri or None, "actions": list(actions), "ref": ref, **more}


class WaitingFacet(Facet):
    id = "waiting"

    def __init__(self, hub: Any, *, clock: Callable[[], float] = time.time):
        super().__init__(hub)
        self.clock = clock
        self._lock = threading.Lock()
        self._last: dict[str, tuple[float, list[dict[str, Any]], str]] = {}       # source -> when, its rows, state
        self._running: dict[str, Any] = {}
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="waiting")
        self._seen: Optional[frozenset[str]] = None
        self._timer: Optional[threading.Timer] = None
        self._off: Optional[Callable[[], None]] = None
        self._closed = False

    def start(self) -> None:
        self._off = self.hub.events.subscribe(self._heard)

    def close(self) -> None:
        self._closed = True
        if self._off:
            self._off()
        with self._lock:
            if self._timer:
                self._timer.cancel()
        self._pool.shutdown(wait=False, cancel_futures=True)

    # -- sources -----------------------------------------------------------------
    def sources(self) -> dict[str, Callable[[], list[dict[str, Any]]]]:
        """Every facet with something to say: its own ``waiting()``, or the reader this file has for it."""
        out: dict[str, Callable[[], list[dict[str, Any]]]] = {}
        for facet in getattr(self.hub, "facets", []):
            if facet is self:
                continue
            own = getattr(facet, "waiting", None)
            if callable(own):
                out[facet.id] = lambda f=facet: [_full(f, r) for r in f.waiting()]
            elif facet.id in READERS:
                out[facet.id] = lambda f=facet: READERS[f.id](f, self.clock())
        return out

    def _ask(self, name: str, read: Callable[[], list[dict[str, Any]]]) -> None:
        try:
            found = read()
            rows = found.get("rows") or found.get("waiting") or [] if isinstance(found, dict) else found
            kept = (time.monotonic(), [r for r in rows or [] if isinstance(r, dict) and r.get("id") and r.get("title")], "ok")
        except Exception as exc:  # noqa: BLE001 - one source that fails leaves the rest, and its own last word
            if not self._closed:
                logger.warning("%s could not say what waits: %s", name, exc)
            kept = (time.monotonic(), self._last.get(name, (0, [], ""))[1], "error")
        with self._lock:
            self._last[name] = kept
            self._running.pop(name, None)

    def _read(self, fresh: bool = False) -> dict[str, str]:
        """Ask the sources whose answer is old, wait for them a moment, and say how each one is."""
        now, asked = time.monotonic(), []
        for name, read in self.sources().items():
            with self._lock:
                kept, running = self._last.get(name), self._running.get(name)
                if kept and now - kept[0] < (0.2 if fresh else FRESH_S):
                    continue
                if running is None:
                    try:
                        running = self._running[name] = self._pool.submit(self._ask, name, read)
                    except RuntimeError:                       # closing
                        continue
            asked.append((name, running))
        end = now + (PATIENCE_S * 4 if fresh else PATIENCE_S)
        for _name, running in asked:
            try:
                running.result(timeout=max(0.0, end - time.monotonic()))
            except Exception:  # noqa: BLE001 - still at it: its last word counts meanwhile
                pass
        with self._lock:
            late = set(self._running)
            return {name: "late" if name in late else state for name, (_at, _rows, state) in self._last.items()} | {name: "late" for name in late}

    # -- the list ----------------------------------------------------------------
    def rows(self, *, kind: str = "", app: str = "", fresh: bool = False) -> list[dict[str, Any]]:
        """What waits, what expires first. For any part of the Hub: ``hub.facet("waiting").rows()``."""
        self._read(fresh)
        with self._lock:
            found = [r for _at, rows, _state in self._last.values() for r in rows]
        now, out, seen = self.clock(), [], set()
        kinds, apps = {k for k in kind.split(",") if k}, {a for a in app.split(",") if a}
        shown = {str((r.get("ref") or {}).get("id")) for r in found if r["kind"] == "proposal" and isinstance(r.get("ref"), dict)}
        for r in found:
            if r["id"] in seen or kinds and r["kind"] not in kinds or apps and r["app"] not in apps:
                continue
            if r["kind"] != "proposal" and r.get("proposal") in shown:         # the same changes, told by who made them and by whose app they are
                continue
            seen.add(r["id"])
            out.append({**r, "app_name": self._app_name(r["app"]), "kind_name": KINDS.get(r["kind"], both(r["kind"]))})
        self._dress(out)
        order = {k: i for i, k in enumerate(KINDS)}

        def rank(r: dict[str, Any]) -> tuple:
            soon = r["expires"] is not None and r["expires"] < now + SOON_S
            return (not soon, r["expires"] if soon else 0, order.get(r["kind"], 99), -(r["at"] or 0))

        return sorted(out, key=rank)

    def _dress(self, rows: list[dict[str, Any]]) -> None:
        """What each thing is and its picture, from what the Hub keeps: no app is asked."""
        def nameless(r: dict[str, Any]) -> bool:
            return isinstance(r["title"], str) and r["title"].startswith("hoard://")
        wanted = sorted({r["uri"] for r in rows if r.get("uri") and (nameless(r) or not (r.get("type") and r.get("image")))})
        materials = self.hub.facet("materials")
        if not wanted or materials is None:
            return
        known: dict[str, Any] = {}
        try:
            for at in range(0, len(wanted), 400):
                part = wanted[at:at + 400]
                marks = ",".join("?" * len(part))
                known |= {t["uri"]: t for t in materials.rows(f"SELECT t.uri, t.type, t.title, p.aspect FROM things t LEFT JOIN previews p ON p.uri=t.uri WHERE t.uri IN ({marks})", tuple(part))}
        except Exception:  # noqa: BLE001 - only the pictures are lost
            logger.debug("the things of what waits could not be read", exc_info=True)
        for r in rows:
            thing = known.get(r.get("uri"))
            if thing is not None:
                r["type"], r["title"] = r.get("type") or thing["type"], thing["title"] if nameless(r) and thing["title"] else r["title"]
                r["image"] = r.get("image") or (f"/api/things/thumb?uri={quote(r['uri'], safe='')}" if thing["aspect"] else None)

    def _app_name(self, app_id: str) -> str:
        app = self.hub.get(app_id) if app_id else None
        return getattr(app, "name", "") or ("Faustus" if app_id == "faustus" else app_id)

    def list(self, *, kind: str = "", app: str = "", limit: int = 100, fresh: bool = False) -> dict[str, Any]:
        rows = self.rows(kind=kind, app=app, fresh=fresh)
        with self._lock:
            states = {name: ("late" if name in self._running else state) for name, (_at, _rows, state) in self._last.items()}
        return {"ok": True, "waiting": rows[:max(1, min(500, limit))], "counts": self._counts(rows), "sources": states}

    def _counts(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        now, by_kind, by_app = self.clock(), {}, {}
        for r in rows:
            by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
            by_app[r["app"]] = by_app.get(r["app"], 0) + 1
        return {"total": len(rows), "decisions": sum(r["n"] for r in rows), "expiring": sum(1 for r in rows if r["expires"] is not None and r["expires"] < now + SOON_S),
                "by_kind": by_kind, "by_app": by_app}

    # -- answering ---------------------------------------------------------------
    def act(self, id: Any, wanted: Any, value: Any = None) -> dict[str, Any]:
        """Carry an answer to its owner, through the owner's own route."""
        from . import facets as _facets
        found = next((r for r in self.rows(fresh=True) if r["id"] == str(id or "")), None)
        if found is None:
            return {"ok": False, "status": 404, "reason": "gone", "error": "that no longer waits / eso ya no espera"}
        step = next((a for a in found["actions"] if a["id"] == str(wanted or "")), None)
        if step is None:
            return {"ok": False, "status": 400, "error": "action: " + ", ".join(a["id"] for a in found["actions"])}
        body = dict(step["body"])
        if step.get("ask"):
            if value in (None, ""):
                return {"ok": False, "status": 400, "reason": "missing", "asks": step["ask"], "error": "value: " + step["ask"]["label"]["en"]}
            _put(body, step["ask"]["arg"], value)
        res = _facets.dispatch(self.hub.facets, Request(method="POST", path=step["path"], query={}, body=body, caller=lambda: "hub", agent=lambda: True, headers={}))
        res = res.payload if isinstance(res, _facets.Reply) else res
        with self._lock:
            self._last.clear()
        self._changed()
        return res if isinstance(res, dict) else {"ok": res is not None}

    # -- telling the open pages --------------------------------------------------
    def _heard(self, ev: dict[str, Any]) -> None:
        kind = str(ev.get("type") or "")
        if kind.startswith(HEARD) and not self._closed:
            self._changed()

    def _changed(self) -> None:
        with self._lock:
            if self._timer or self._closed:
                return
            self._timer = threading.Timer(SETTLE_S, self._tell)
            self._timer.daemon = True
            self._timer.start()

    def _tell(self) -> None:
        with self._lock:
            self._timer = None
        try:
            rows = self.rows(fresh=True)
        except Exception:  # noqa: BLE001 - closing, or a source in a bad moment: the next event asks again
            return
        now = frozenset(r["id"] for r in rows)
        if now != self._seen and not self._closed:
            first, self._seen = self._seen is None, now
            if not first or now:
                counts = self._counts(rows)
                self.hub.events.emit("waiting.changed", {"total": counts["total"], "expiring": counts["expiring"]}, source="hub")

    # -- routes and tools ---------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path not in (ROUTE, ROUTE + "/count"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        if req.path.endswith("/count"):
            return {"ok": True, **self._counts(self.rows(fresh=req.q_bool("fresh")))}
        return self.list(kind=str(req.q("kind") or ""), app=str(req.q("app") or ""), limit=req.q_int("limit", 100), fresh=req.q_bool("fresh"))

    def post(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE + "/act":
            return None
        return deny_anonymous(req) or self.act(req.body.get("id"), req.body.get("action"), req.body.get("value"))

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text = {"type": "string"}
        return [{
            "name": "hub_waiting",
            "description": "Everything that waits for the person's decision, from every app, what expires first / qué espera una decisión.\n"
                           "Proposals, pieces of the night, notices that expire, conversions that lack a detail, orders, shortcuts, things without a "
                           "place. Each row says its actions. Read only. Keywords: pendiente, por decidir, te espera, qué caduca.",
            "inputSchema": {"type": "object", "properties": {"kind": {"type": "string", "enum": list(KINDS)}, "app": text, "limit": {"type": "integer", "minimum": 1, "maximum": 500}},
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }, {
            "name": "hub_waiting_act",
            "description": "Answer one row of hub_waiting / contestar algo que espera.\nOnly what the person said. id and action come from the row; "
                           "value, when the action asks for something.",
            "inputSchema": {"type": "object", "properties": {"id": text, "action": text, "value": {}}, "required": ["id", "action"], "additionalProperties": False},
        }]

    def handlers(self) -> dict[str, Any]:
        def short(args: dict[str, Any]) -> dict[str, Any]:
            found = self.list(kind=str(args.get("kind") or ""), app=str(args.get("app") or ""), limit=int(args.get("limit") or 30), fresh=True)
            keep = ("id", "kind", "app", "uri", "title", "text", "expires", "n")
            return {**found, "waiting": [{**{k: r[k] for k in keep if r.get(k)}, "actions": [a["id"] + (" (value)" if a.get("ask") else "") for a in r["actions"]]} for r in found["waiting"]]}
        return {"hub_waiting": short, "hub_waiting_act": lambda a: self.act(a.get("id"), a.get("action"), a.get("value"))}


def _put(body: dict[str, Any], arg: str, value: Any) -> None:
    """``args.voice`` goes inside ``body["args"]``."""
    *path, last = str(arg).split(".")
    for part in path:
        body = body.setdefault(part, {})
    body[last] = value


def _full(facet: Any, r: dict[str, Any]) -> dict[str, Any]:
    """A row as a facet gives it, with everything a row has: its answers may be one word each."""
    ref = r.get("ref")
    more = {k: v for k, v in r.items() if k not in ("id", "kind", "title", "text", "at", "expires", "app", "uri", "type", "n", "image", "open", "href", "actions", "ref")}
    steps = [a if isinstance(a, dict) else _named(facet, r, str(a)) for a in r.get("actions") or ()]
    inside = ref if isinstance(ref, dict) else {}
    return row(str(r.get("id") or ""), str(r.get("kind") or ""), r.get("title"), text=r.get("text"), at=r.get("at"), expires=r.get("expires"), app=r.get("app") or "", uri=r.get("uri"),
               type=r.get("type") or "", n=r.get("n") or 1, image=r.get("image"), open=r.get("open") or r.get("href") or inside.get("url"), actions=[a for a in steps if a], ref=ref, **more)


def _named(facet: Any, r: dict[str, Any], name: str) -> Optional[dict[str, Any]]:
    ref, label = r.get("ref"), NAMED.get(name)
    if label is None:
        return None
    if facet.id == "orders" and isinstance(ref, dict):
        whose = {"id": ref["order"], "pieces": [ref["piece"]], "decision": name}
        if name == "change":
            return action(name, label, "/api/orders/decide", whose, ask={"arg": "note", "label": {"es": "Qué tiene que cambiar", "en": "What has to change"}})
        if name != "answer":
            return action(name, label, "/api/orders/decide", whose)
        asked = next((p.get("asks") for p in (facet.order(ref["order"]) or {}).get("pieces", ()) if p["id"] == ref["piece"]), None) or []
        first = next((a for a in asked if isinstance(a, dict) and a.get("arg")), None)
        return action(name, label, "/api/orders/answer", {"id": ref["order"], "piece": ref["piece"], "args": {}}, ask=_ask(first)) if first else None
    if facet.id == "shortcuts" and name != "answer":               # a missing detail is given in its own page
        return action(name, label, "/api/shortcuts/decide", {"run": ref, "decision": name})
    return None


def _ask(asked: dict[str, Any]) -> dict[str, Any]:
    out = {"arg": f"args.{asked['arg']}", "label": _said(asked.get("label") or asked["arg"])}
    return {**out, "options": asked["options"]} if asked.get("options") else out


# -- readers of the facets that do not say it themselves ------------------------------------------------------------
def _proposals(facet: Any, now: float) -> list[dict[str, Any]]:
    out = []
    for p in facet.list({"limit": 200}).get("proposals") or []:
        pending = int((p.get("counts") or {}).get("pending") or 0)
        if p.get("status") != "ready" or not pending:
            continue
        path = f"/api/proposals/{p['app']}/{p['id']}/decide"
        why = p.get("summary") or p.get("request") or ""
        said = both(f"{pending} {'cambio' if pending == 1 else 'cambios'}" + (f": {why}" if why else ""), f"{pending} {'change' if pending == 1 else 'changes'}" + (f": {why}" if why else ""))
        out.append(row(f"proposal:{p['app']}/{p['id']}", "proposal", p.get("title") or p.get("uri"), text=said, at=p.get("ready_at") or p.get("updated_at"), app=p["app"],
                       uri=p.get("uri"), n=pending, open=p.get("open"), ref={"app": p["app"], "id": p["id"]},
                       actions=[action("keep", KEEP, path, {"keep": "all"}, undo=(path[:-6] + "undo", {})), action("discard", DISCARD, path, {"discard": "all"}, undo=(path[:-6] + "undo", {}))]))
    return out


def _night(facet: Any, now: float) -> list[dict[str, Any]]:
    got, out = facet.deliveries(), []
    if not got.get("ok") and not got.get("pieces"):
        return out
    label = {"keep": KEEP, "discard": DISCARD, "continue": {"es": "Seguir", "en": "Continue"}}
    for p in got.get("pieces") or []:
        if p.get("state") != "ready":
            continue
        thing, path, proposal = p.get("thing") or {}, f"/api/night/deliveries/{p['id']}/decide", p.get("proposal") or {}
        out.append(row(f"night:{p['id']}", "night", p.get("title") or thing.get("title"), text=p.get("summary") or p.get("changes_text"), at=p.get("finished") or p.get("created"),
                       expires=p.get("due"), app=proposal.get("app") or thing.get("app") or "faustus", uri=thing.get("uri"), type=thing.get("type") or "",
                       image=(p.get("preview") or {}).get("image"), open=(p.get("preview") or {}).get("url") or thing.get("url"), ref={"id": p["id"]}, proposal=proposal.get("id"),
                       actions=[action(a, label[a], path, {"decision": a}, undo=(path, {"decision": "undo"}) if a != "continue" else None) for a in p.get("actions") or ("keep", "discard") if a in label]))
    for q in got.get("questions") or []:
        thing = q.get("thing") or {}
        out.append(row(f"question:{q['id']}", "question", q.get("title"), text=q.get("question"), at=got.get("ready_at"), app="faustus", uri=thing.get("uri"), ref={"id": q["id"]},
                       actions=[action("answer", NAMED["answer"], "/api/night/queue", {"answers": q["id"], "title": q.get("title") or "", **({"uri": thing["uri"]} if thing.get("uri") else {})},
                                       ask={"arg": "instruction", "label": _said(q.get("question"))})]))
    idea = got.get("suggestion") or {}
    if idea.get("state") == "open":
        path = f"/api/night/suggestion/{idea['id']}/decide"
        out.append(row(f"suggestion:{idea['id']}", "suggestion", _said(idea.get("text"))["es"], text=idea.get("text"), at=got.get("ready_at"), expires=idea.get("due"), app="faustus", ref={"id": idea["id"]},
                       actions=[action("order", idea.get("action") or {"es": "Encargar", "en": "Order"}, path, {"decision": "order", "when": "now"}),
                                action("tonight", {"es": "Esta noche", "en": "Tonight"}, path, {"decision": "order", "when": "tonight"}), action("dismiss", DISCARD, path, {"decision": "dismiss"})]))
    return out


def _notices(facet: Any, now: float) -> list[dict[str, Any]]:
    out = []
    for section in facet.compose(None, page=True).get("sections") or []:
        if section["id"] not in ("due", "waiting"):
            continue
        for line in section["lines"]:
            if line.get("folded") or line.get("snoozed") or line.get("expires") and line["expires"] < now:
                continue
            ids, act, verb = line["ids"], "/api/summary/act", line.get("action")
            back = (act, {"ids": ids, "action": "undo"})
            out.append(row(f"notice:{line['id']}", "notice", line["title"], text=line.get("detail"), at=line.get("ts"), expires=line.get("expires"), app=line.get("app") or "",
                           uri=line["thing"] if str(line.get("thing") or "").startswith("hoard://") else None, open=line.get("url"), ref={"ids": ids}, verb=verb,
                           actions=[action("done", {"es": "Hecho", "en": "Done"}, act, {"ids": ids, "action": "done"}, undo=back),
                                    action("tomorrow", {"es": "Posponer a mañana", "en": "Put off to tomorrow"}, act, {"ids": ids, "action": "snooze", "until": "tomorrow"}, undo=back),
                                    action("dismiss", {"es": "Apartar", "en": "Put aside"}, act, {"ids": ids, "action": "dismiss"}, undo=back),
                                    action("hours", {"es": "Posponer 3 horas", "en": "Put off for 3 hours"}, act, {"ids": ids, "action": "snooze", "until": "+3h"}, undo=back),
                                    action("week", {"es": "Posponer a la semana que viene", "en": "Put off to next week"}, act, {"ids": ids, "action": "snooze", "until": "week"}, undo=back)]))
    return out


def _conversions(facet: Any, now: float) -> list[dict[str, Any]]:
    out, resume = [], "/api/materials/convert/resume"
    for c in facet.runner.conversions(60).get("conversions") or []:
        state, source = c.get("state"), c.get("from") or {}
        if state not in ("needs_input", "needs_confirm"):
            continue
        label = _said((fm.label_of(c.get("to")) if c.get("to") else None) or "")
        common = dict(at=c.get("updated"), app=(c.get("steps") or [{}])[-1].get("app") or "", uri=source.get("uri"), ref={"id": c["id"]})
        if state == "needs_confirm":
            out.append(row(f"conversion:{c['id']}", "conversion", c.get("title") or source.get("title"), text=both("Se perdió la respuesta. ¿Se repite?", "The answer was lost. Do it again?"),
                           actions=[action("again", NAMED["again"], resume, {"id": c["id"], "confirm": True})], **common))
            continue
        asks = [a for a in c.get("asks") or [] if a.get("arg")]
        missing = [_said(a.get("label") or a["arg"]) for a in asks]
        out.append(row(f"conversion:{c['id']}", "conversion", c.get("title") or source.get("title"),
                       text=both("Falta un dato: " + ", ".join(m["es"] for m in missing), "A detail is missing: " + ", ".join(m["en"] for m in missing)),
                       actions=[action("answer", NAMED["answer"], resume, {"id": c["id"], "args": {}}, ask=_ask(asks[0]))] if asks else (),
                       asks=asks, gives=label, **common))
    return out


def _captures(facet: Any, now: float) -> list[dict[str, Any]]:
    out = []
    for e in facet.list({"state": "waiting", "limit": 100}).get("entries") or []:
        places, ask = e.get("places") or [], e.get("ask") or {}
        picked = next((p for p in places if p.get("picked")), None) if e.get("sure") else None
        steps = [action(p["id"], p.get("label") or p.get("app_name"), "/api/capture/place", {"id": e["id"], "choice": p["id"]}, undo=("/api/capture/undo", {"id": e["id"]})) for p in ([picked] if picked else places[:3])]
        if ask.get("arg"):                                               # what an app needs to know: each answer is a button
            steps = [action(f"answer-{n}", o["label"], "/api/capture/place", {"id": e["id"], "choice": o["id"], **({"into": o["value"]} if ask["arg"] == "into" else {"args": {ask["arg"]: o["value"]}})},
                            undo=("/api/capture/undo", {"id": e["id"]}))
                     for n, o in enumerate(ask["options"][:4])]
        out.append(row(f"capture:{e['id']}", "capture", e.get("title") or _said(e.get("label"))["es"], text=ask.get("text") or e.get("label"), at=e.get("at"), type=e.get("type") or "",
                       open=f"/capture?id={e['id']}", ref={"id": e["id"]}, actions=[*steps, action("discard", DISCARD, "/api/capture/discard", {"id": e["id"]}, undo=("/api/capture/restore", {"id": e["id"]}))]))
    return out


def _offers(facet: Any, now: float) -> list[dict[str, Any]]:
    """A result made again that stands beside the one there was."""
    out, mat = [], facet.mat
    for m in mat.made("m.offer='pending'", ()):
        shown = mat.made_row(m)
        new, source, path = shown["result"], shown.get("source") or {}, "/api/world/decide"
        out.append(row(f"offer:{m['id']}", "offer", new.get("title"), text=both(f"Rehecho desde «{source.get('title') or ''}»", f"Made again from “{source.get('title') or ''}”"), at=shown.get("made_at"),
                       app=new.get("app") or "", uri=new.get("uri"), type=new.get("type") or "", ref={"id": m["id"]},
                       actions=[action("keep", {"es": "Quedarse con el nuevo", "en": "Keep the new one"}, path, {"id": m["id"], "keep": True}, undo=("/api/world/undo", {"id": m["id"]})),
                                action("discard", {"es": "Quedarse con el de antes", "en": "Keep the old one"}, path, {"id": m["id"], "keep": False}, undo=("/api/world/undo", {"id": m["id"]}))]))
    return out


def _gates(facet: Any, now: float) -> list[dict[str, Any]]:
    """Deliveries of the Agora's production orders: they are looked at and decided in their own page."""
    from .agora_orders import pending_decisions
    out = []
    for g in pending_decisions(facet.agora, {"all_spaces": True}).get("rows") or []:
        pieces = g.get("pieces") or [v["title"] for v in g.get("variants") or []]
        said = ", ".join(str(x) for x in pieces[:4]) + ("…" if len(pieces) > 4 else "")
        out.append(row(f"gate:{g['key']}", "gate", g.get("order") or g.get("title"), text=both(": ".join(x for x in (str(g.get("title") or ""), said) if x)), app="hub", n=len(pieces) or 1,
                       image=g.get("image") if isinstance(g.get("image"), str) else None, open="#hub/pending_decisions", ref={"key": g["key"], "space": g.get("space")}))
    return out


READERS: dict[str, Callable[[Any, float], list[dict[str, Any]]]] = {
    "proposals": _proposals, "night": _night, "summaries": _notices, "materials": _conversions, "capture": _captures,
    "world": _offers, "agora": _gates,
}
