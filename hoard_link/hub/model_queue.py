"""Who has the language model, who waits for it and what each app spends (facet ``model``).

The queue lives beside the model (Prometheus puts it in front of the server; :mod:`hoard_link.modelq` is the caller's side of it). The Hub reads it
and passes on what the person decides:

* ``GET /api/model/queue``: what is being answered, who waits with their place and time, and whether the model is there;
* ``GET /api/model/spend?days=&app=``: machine time, answers and what came of them, by app and function;
* ``POST /api/model/pace`` ``{app, task?, pace}``: ``normal``, ``slow`` (one at a time), ``night`` (only at night) or ``off``;
* ``POST /api/model/cancel`` ``{ticket}``: stops it in the server too;
* ``POST /api/model/served`` ``{work, kept, discarded}``: what became of a piece of work.

It also keeps count of what the person keeps and discards of what agents propose, and puts it on the account of the function that spent the model
on it: the proposal says of which piece of work it is (``work``), and so did the calls.

Tools: ``hub_model_queue``, ``hub_model_spend``, ``hub_model_pace``, ``hub_model_cancel``. Page: System, Model (``ui/model_queue.js``).
"""

from __future__ import annotations

import contextlib
import json
import logging
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from .. import atomic, modelq
from .facets import Facet, Request, deny_anonymous
from .model_words import words

logger = logging.getLogger("hoard_hub.model")

ROUTE = "/api/model"
PACES = ("normal", "slow", "night", "off")
AWAY = {"es": "La cola del modelo no contesta", "en": "The model's queue does not answer"}
KEEP = 2000                   # pieces of work whose decisions are still counted
#: What is not an app but asks for the model.
NAMES = {"ui": "Hub", "hub": "Hub", "codex": "Codex", "claude": "Claude", "opencode": "OpenCode", "faustus": "Faustus"}


class ModelFacet(Facet):
    id = "model"
    ui_scripts = ("model_queue.js",)
    ui_deferred_tab = ("model", "Modelo", "Model", 57)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self._lock = threading.Lock()
        self._path = Path(hub.config.data_dir) / "model-queue-works.json"
        self._works: Optional[dict[str, Any]] = None
        self._off: Optional[Callable[[], None]] = None
        self._asked = 0.0
        self._stop = threading.Event()
        self._own: dict[str, tuple[float, dict[str, Any]]] = {}

    first_look_s = 40.0

    def start(self) -> None:
        self._off = self.hub.events.subscribe(self._heard)
        config = self.hub.config
        if getattr(config, "jobs_enabled", False) and not getattr(config, "isolated", False):
            threading.Thread(target=self._keep_known, name="hoard-hub-model-where", daemon=True).start()

    def _keep_known(self) -> None:
        """Where the queue is, written down for every app of this machine: with the model unloaded nobody lists it, and they can still say so."""
        wait = self.first_look_s
        while not self._stop.wait(wait):
            if modelq.remembered() is None and self._find():
                logger.info("the model's queue is at %s", (modelq.remembered() or {}).get("base"))
            wait = 600.0

    def close(self) -> None:
        self._stop.set()
        if self._off is not None:
            self._off()

    # -- the door ------------------------------------------------------------------
    def _ask(self, method: str, what: str, body: Optional[dict[str, Any]] = None, query: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """The queue itself; when its address is not known, or it does not answer there, Prometheus says where it is."""
        for again in (False, True):
            row = modelq.remembered()
            if row is not None:
                url = f"{modelq.root_of(row['base'])}/hoard/{what}" + ("?" + urllib.parse.urlencode(query) if query else "")
                request = urllib.request.Request(url, method=method, data=json.dumps(body).encode("utf-8") if body is not None else None, headers={"Content-Type": "application/json"})
                try:
                    with modelq._opener.open(request, timeout=5.0) as answer:
                        data = json.loads(answer.read() or b"{}")
                    return data if isinstance(data, dict) else {"ok": False, **AWAY}
                except urllib.error.HTTPError as exc:
                    try:
                        data = json.loads(exc.read())
                    except ValueError:
                        data = {}
                    return {**(data if isinstance(data, dict) else {}), "ok": False, "status": exc.code, "error": str((data or {}).get("error") or f"HTTP {exc.code}")}
                except (urllib.error.URLError, OSError, ValueError):
                    pass
            if again or not self._find():
                break
        return {"ok": False, "status": 503, "error": AWAY["es"], "code": "queue_away", "text": AWAY}

    def _find(self) -> bool:
        now = time.monotonic()
        if self._asked and now - self._asked < 30.0:
            return False
        self._asked = now
        try:
            res = self.hub.call_app("prometheus", "model_queue", {}, timeout=6.0)
        except Exception:  # noqa: BLE001 - an app that is not there is an answer too
            return False
        found = res.get("result") if isinstance(res, dict) else None
        if not isinstance(found, dict) or not found.get("url") or not found.get("model"):
            return False
        modelq.remember(str(found["url"]), str(found["model"]))
        return True

    # -- what it says --------------------------------------------------------------
    def _computer(self, address: str) -> str:
        """The queue calls who does not say which app it is by its address: that is a computer of the house with a name."""
        placement = getattr(self.hub, "placement", None)
        with contextlib.suppress(Exception):                                         # the list of the Sparks is Prometheus' and may be missing
            if placement is not None and (name := placement.spark_at(address)):
                return name
        with contextlib.suppress(OSError):
            if address in {row[4][0] for row in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}:
                return "PC"
        return address

    def _name(self, app: str) -> str:
        if app.startswith("equipo-"):
            return self._computer(app[len("equipo-"):])
        known = self.hub.get(app) if app else None
        return getattr(known, "name", "") or NAMES.get(app) or (app[:1].upper() + app[1:])

    def _named(self, row: dict[str, Any]) -> dict[str, Any]:
        app, task = str(row.get("app") or ""), str(row.get("task") or "")
        return {**row, "app_name": self._name(app), "label": self._own_words(app).get(task) or words(task)}

    def _own_words(self, app: str) -> dict[str, Any]:
        """How an app calls its functions, when it says so: ``x-family.model_tasks`` of its manifest, ``{"offer-check": {"es", "en"}}``."""
        path = getattr(self.hub.get(app), "manifest_path", "") if app else ""
        if not path:
            return {}
        try:
            changed = Path(path).stat().st_mtime
            if self._own.get(path, (0.0, {}))[0] != changed:
                data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
                said = (data.get("x-family") or {}).get("model_tasks") if isinstance(data, dict) else None
                self._own[path] = (changed, {k: v for k, v in said.items() if isinstance(v, dict) and v.get("es")} if isinstance(said, dict) else {})
        except (OSError, ValueError, AttributeError):
            return {}
        return self._own[path][1]

    def queue(self) -> dict[str, Any]:
        found = self._ask("GET", "queue")
        for key in ("running", "waiting", "paused"):
            if isinstance(found.get(key), list):
                found[key] = [self._named(r) for r in found[key]]
        return found

    def spend(self, days: int = 1, app: str = "") -> dict[str, Any]:
        found = self._ask("GET", "spend", query={"days": max(1, min(int(days or 1), 366)), **({"app": app} if app else {})})
        if isinstance(found.get("rows"), list):
            found["rows"] = [self._named(r) for r in found["rows"]]
        return found

    def pace(self, app: str, pace: str, task: str = "", by: str = "") -> dict[str, Any]:
        if not str(app or "").strip() or pace not in PACES:
            return {"ok": False, "status": 400, "error": f"app and pace ({', '.join(PACES)}) are required"}
        done = self._ask("POST", "pace", {"app": app, "task": task, "pace": pace, "by": by})
        if done.get("ok"):
            self.hub._safe_emit("model.pace.changed", {"app": app, "task": task, "pace": pace})
        return done

    def cancel(self, ticket: str) -> dict[str, Any]:
        return self._ask("POST", "cancel", {"ticket": str(ticket or "")})

    def served(self, work: str, kept: int = 0, discarded: int = 0) -> dict[str, Any]:
        return self._ask("POST", "served", {"work": str(work or ""), "kept": int(kept or 0), "discarded": int(discarded or 0)})

    # -- what it was good for --------------------------------------------------------
    def _heard(self, event: dict[str, Any]) -> None:
        kind = str(event.get("type") or "")
        if kind.endswith((".proposal.ready", ".proposal.changed")) and isinstance(event.get("data"), dict):
            threading.Thread(target=self._count, args=(kind.split(".", 1)[0], event["data"]), name="hoard-hub-model-count", daemon=True).start()

    def _count(self, app: str, data: dict[str, Any]) -> None:
        key = f"{app}:{data.get('proposal') or ''}"
        counts = data.get("counts") if isinstance(data.get("counts"), dict) else None
        with self._lock:
            if self._works is None:
                kept = atomic.read_json(self._path, {})
                self._works = kept if isinstance(kept, dict) else {}
            of, sums = self._works.setdefault("of", {}), self._works.setdefault("sums", {})
            if data.get("work"):
                of[key] = str(data["work"])[:200]
            work = of.get(key)
            if work is None:
                return
            if counts is not None:
                # Several proposals of the same piece of work add up, and deciding one again replaces what was said of it.
                sums.setdefault(work, {})[key] = [int(counts.get("kept") or 0), int(counts.get("discarded") or 0)]
            total = [sum(v[i] for v in sums.get(work, {}).values()) for i in (0, 1)]
            for book in (of, sums):
                while len(book) > KEEP:
                    del book[next(iter(book))]
            try:
                atomic.write_json_atomic(self._path, self._works, fsync=False)
            except OSError:
                logger.warning("could not keep what was decided", exc_info=True)
        if counts is not None:
            self.served(work, *total)

    # -- http ------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path == modelq.WAITS_PATH:
            return deny_anonymous(req) or modelq.answer("GET", req.path)[1]
        if req.path == ROUTE + "/queue":
            return deny_anonymous(req) or self.queue()
        if req.path == ROUTE + "/spend":
            return deny_anonymous(req) or self.spend(req.q_int("days", 1), str(req.q("app") or ""))
        return None

    def post(self, req: Request) -> Optional[Any]:
        if req.path == modelq.CANCEL_PATH:
            denied = deny_anonymous(req)
            if denied:
                return denied
            status, body = modelq.answer("POST", req.path, req.body)
            return {**body, **({"status": status} if status != 200 else {})}
        if req.path not in (ROUTE + "/pace", ROUTE + "/cancel", ROUTE + "/served"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        b = req.body
        if req.path.endswith("/pace"):
            return self.pace(str(b.get("app") or ""), str(b.get("pace") or ""), str(b.get("task") or ""), by=str(req.caller() or ""))
        if req.path.endswith("/cancel"):
            return self.cancel(b.get("ticket"))
        try:
            return self.served(b.get("work"), b.get("kept") or 0, b.get("discarded") or 0)
        except (TypeError, ValueError):
            return {"ok": False, "status": 400, "error": "kept and discarded are numbers"}

    # -- tools -----------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text = {"type": "string"}
        app = {"type": "string", "description": "app id, as hub_model_spend gives it"}
        task = {"type": "string", "description": "one function of the app; without it, the whole app"}
        return [
            {"name": "hub_model_queue", "annotations": {"readOnlyHint": True},
             "description": "Who is using the family's language model now, who waits with their place and time, and whether it is loaded (state away: why and "
                            "back_at). Look here when an answer is slow. Keywords: cola del modelo, quién usa el modelo, por qué tarda, model busy.",
             "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
            {"name": "hub_model_spend", "annotations": {"readOnlyHint": True},
             "description": "What each app and each of its functions spends of the language model: machine time, answers, tokens, and what came of it (kept, "
                            "discarded). Keywords: cuánto gasta, consumo del modelo, model usage by app.",
             "inputSchema": {"type": "object", "properties": {"days": {"type": "integer", "minimum": 1, "maximum": 366, "description": "1 is today"}, "app": app}, "additionalProperties": False}},
            {"name": "hub_model_pace",
             "description": "Slow an app, or one of its functions, down in the model's queue, only when the person asks for it. pace: normal; slow (one at a time, "
                            "after the rest); night (only at night with nobody around); off (refused). What a person asks for is never held back. Undo it with normal.",
             "inputSchema": {"type": "object", "properties": {"app": app, "task": task, "pace": {"type": "string", "enum": list(PACES)}}, "required": ["app", "pace"], "additionalProperties": False}},
            {"name": "hub_model_cancel",
             "description": "Stop one call to the model, waiting or half answered, also in the server. ticket: from hub_model_queue.",
             "inputSchema": {"type": "object", "properties": {"ticket": text}, "required": ["ticket"], "additionalProperties": False}},
        ]

    def handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        return {"hub_model_queue": lambda _a: self.queue(), "hub_model_spend": lambda a: self.spend(a.get("days") or 1, str(a.get("app") or "")),
                "hub_model_pace": lambda a: self.pace(str(a.get("app") or ""), str(a.get("pace") or ""), str(a.get("task") or ""), by="agent"),
                "hub_model_cancel": lambda a: self.cancel(a.get("ticket"))}
