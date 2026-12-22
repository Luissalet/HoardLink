"""Calls between apps that keep failing the same way stop, wait longer each time and say it once (facet ``stalled_calls``).

A rule, a job, a watcher or another app repeats a call to an app that is closed thousands of times a day. The Hub
notices it at the one point those calls pass (``Hub._call_app_direct`` and the rule steps of :mod:`actions`):

* **The app is away** (closed, unreachable): after :data:`AFTER` failed calls in a row, whatever the tool and whoever
  calls, the next ones are answered at once with ``code: app_away``. Each asks first, cheaply, whether the app's port
  answers; the moment it does, or the app's start event arrives, calls go through again.
* **The same call fails the same way** (same caller, app, tool and arguments, same error): after :data:`AFTER` times it
  is held and tried again after a wait that grows (:data:`WAITS_S`). A change in the arguments is another call; times
  and request ids do not count as a change. Meanwhile the Hub looks once a minute whether it is still the same app: when
  it has started again or has other tools, whoever did it and on whatever machine, everything goes through again.

Once nobody has asked for it again in half an hour, it is no longer held nor counted among what is wrong.

What the person does on the Hub's own page and what an agent asks with ``hub_call_app`` is never held for its own
errors, only told that the app is away. The person is notified once, quietly, and not at all when they closed the app
themselves. ``GET /api/stalled-calls``, ``POST /api/stalled-calls/retry`` and the tools ``hub_stalled_calls`` and
``hub_stalled_retry`` list what is held and let it through.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import socket
import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from . import contract
from .facets import Facet, Request, deny_anonymous
from .voice_identity import equivalent_ids

logger = logging.getLogger("hoard_hub.stalled_calls")

AFTER = 3
WAITS_S = (60.0, 300.0, 900.0, 1800.0, 3600.0, 7200.0)      # the last one repeats
QUIET_S = 6 * 3600.0        # failures further apart than this are not a run of failures
ALIVE_CACHE_S = 3.0
PROBE_S = 0.4
LOOK_S = 60.0               # how often an app with held calls is asked whether it is still the same one
KEEP = 400
#: Callers with somebody waiting for the answer: their own mistakes are not a loop.
ATTENDED = ("ui", "hub-tool")

_VOLATILE_KEYS = frozenset({"ts", "now", "at", "time", "timestamp", "since", "until", "request_id", "client_request_id",
                            "idempotency_key", "trace_id", "nonce", "session", "reason"})
_MOMENT = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?|\b1[6-9]\d{8}(?:\.\d+|\d{3})?\b")
_AWAY = re.compile(r"not reachable|connection ?refused|connecterror|winerror 100(?:60|61)|timed out|not_running|app[-_]closed|"
                   r"is not running, so its data|actively refused|failed to establish|no route to host", re.I)

_MISSING = re.compile(r"unknown tool|no such tool|tool not found|has no tool", re.I)
OVER_S = 1800.0             # a held call nobody has asked for again in this long, and twice its wait, is no longer a fault

_TEXT = {
    "es": {"away_title": "{app} está cerrada", "away_body": "{callers} la necesita. Al abrirla se reanuda solo.",
           "call_title": "{caller}: falla siempre lo mismo en {app}", "call_body": "{tool}: {error}"},
    "en": {"away_title": "{app} is closed", "away_body": "{callers} needs it. Opening it resumes everything.",
           "call_title": "{caller}: the same thing keeps failing in {app}", "call_body": "{tool}: {error}"},
}


def _steady(value: Any) -> Any:
    """Arguments without what changes on every call: moments and request ids."""
    if isinstance(value, dict):
        return {str(k): _steady(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
                if str(k).lower() not in _VOLATILE_KEYS}
    if isinstance(value, (list, tuple)):
        return [_steady(v) for v in value]
    if isinstance(value, str):
        return _MOMENT.sub("#", value)
    if isinstance(value, float) and value > 1_600_000_000:
        return "#"
    return value


def call_key(caller: str, app: str, tool: str, args: Any) -> str:
    text = json.dumps(_steady(args or {}), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(f"{caller}\0{app}\0{tool}\0{text}".encode("utf-8", "replace")).hexdigest()[:16]


def missing_tool(error: Any) -> bool:
    """The app does not have what it is asked for: an older version of it, or a caller that should not ask."""
    return bool(_MISSING.search(str(error or "")))


def app_away(res: dict[str, Any]) -> bool:
    """The answer says the app is not there (not that it refused this call)."""
    if res.get("ok") or res.get("outcome_unknown"):
        return False
    text = f"{res.get('code') or ''} {res.get('error') or ''}"
    if res.get("status") is None:
        # A slow app is there. A refused or silent port is not.
        return res.get("transport") != "timeout" and bool(_AWAY.search(text))
    return res.get("status") in (409, 502, 503) and bool(re.search(r"not_running|app[-_]closed|is not running", text, re.I))


def failure_mark(res: dict[str, Any]) -> str:
    error = _MOMENT.sub("#", str(res.get("error") or ""))[:160]
    error = re.sub(r"[0-9a-f]{8,}|\d{4,}", "#", error)
    return f"{res.get('status')}|{res.get('code') or ''}|{error}"


class StalledCallsFacet(Facet):
    id = "stalled_calls"

    def __init__(self, hub: Any, *, clock: Callable[[], float] = time.time,
                 alive: Optional[Callable[[Any], Optional[bool]]] = None,
                 signs: Optional[Callable[[Any], Optional[dict[str, str]]]] = None):
        super().__init__(hub)
        self.clock = clock
        self._signs_of = signs or self._signs
        self._seen: dict[str, dict[str, Any]] = {}      # app -> {at, signs}: which run of it the held calls failed against
        self._looking: set[str] = set()
        self._alive_probe = alive or self._answers
        self._lock = threading.RLock()
        self._rows: dict[str, dict[str, Any]] = {}
        self._alive_at: dict[str, tuple[float, Optional[bool]]] = {}
        self._believed: dict[str, int] = {}        # app -> times its port answered and its calls failed all the same
        self._unsubscribe: Optional[Callable[[], None]] = None

    def start(self) -> None:
        events = getattr(self.hub, "events", None)
        if events is not None and self._unsubscribe is None:
            self._unsubscribe = events.subscribe(self._on_event)

    def close(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    def _on_event(self, event: dict[str, Any]) -> None:
        if event.get("type") == "hub.app.started" and (event.get("data") or {}).get("app"):
            app_id = str(event["data"]["app"])
            with self._lock:
                self._believed.pop(app_id, None)
            self.app_is_back(app_id)

    # -- is it there? ----------------------------------------------------------
    def _answers(self, app: Any) -> Optional[bool]:
        """Whether something listens at the app's address now. A connection, not a request: it costs the app nothing."""
        parts = urlsplit(app.url or "")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if not parts.hostname:
            return False
        if parts.hostname in ("127.0.0.1", "localhost", "::1"):
            listening = self.hub._listening(app) if app.port == port and callable(getattr(self.hub, "_listening", None)) else None
            if listening is not None:
                return listening
        try:
            with socket.create_connection((parts.hostname, port), timeout=PROBE_S):
                return True
        except OSError:
            return False

    def _alive(self, app: Any) -> Optional[bool]:
        now = time.monotonic()
        with self._lock:
            at, value = self._alive_at.get(app.id, (float("-inf"), None))
        if now - at < ALIVE_CACHE_S:
            return value
        try:
            value = self._alive_probe(app)
        except Exception:  # noqa: BLE001 - unknown, not away
            value = None
        with self._lock:
            self._alive_at[app.id] = (time.monotonic(), value)
        return value

    # -- is it still the same one? -----------------------------------------------
    def _signs(self, app: Any) -> Optional[dict[str, str]]:
        """What tells one run of an app from another: when it started, its commit and its tools. ``{}`` when nobody
        answers there; None when it could not be known now."""
        app = self.hub.reachable(app) if callable(getattr(self.hub, "reachable", None)) else app
        listed = contract.app_tools(app, timeout=4.0)
        if listed.get("transport") == "connection_failed":
            return {}
        signs: dict[str, str] = {}
        if listed.get("ok"):
            tools = sorted((str(t.get("name")), sorted((t.get("inputSchema") or {}).get("properties") or ())) for t in listed["tools"] if isinstance(t, dict))
            signs["tools"] = hashlib.sha256(json.dumps(tools).encode()).hexdigest()[:16]
        status, run = contract.app_request(app, "GET", "/api/family/faults/version", timeout=4.0)
        if status == 200 and isinstance(run, dict) and run.get("started"):
            signs["run"] = f"{run.get('commit')}|{run.get('started')}"
        return signs or None

    def _look(self, app_id: str) -> None:
        """Ask, in the background and at most once every :data:`LOOK_S`, whether the app is another run of itself."""
        now = self.clock()
        with self._lock:
            if app_id in self._looking or now - self._seen.get(app_id, {}).get("at", float("-inf")) < LOOK_S:
                return
            self._looking.add(app_id)
        threading.Thread(target=self._look_now, args=(app_id,), name=f"stalled-{app_id}", daemon=True).start()

    def _look_now(self, app_id: str) -> bool:
        """True when it was another one and what was held against it goes through again."""
        try:
            app = self.hub.get(app_id)
            signs = self._signs_of(app) if app is not None else None
            with self._lock:
                before = self._seen.get(app_id, {}).get("signs")
                self._seen[app_id] = {"at": self.clock(), "signs": before if signs is None else signs}
            if not signs or before is None or before and all(before.get(k, v) == v for k, v in signs.items()):
                return False
            self.app_is_back(app_id)
            return True
        except Exception:  # noqa: BLE001 - looked at again later
            logger.debug("could not look at %s", app_id, exc_info=True)
            return False
        finally:
            with self._lock:
                self._looking.discard(app_id)

    # -- the rule --------------------------------------------------------------
    def admit(self, app: Any, tool: str, args: Any, caller: str) -> Optional[dict[str, Any]]:
        """None when the call may go, else its answer. Never raises: a broken guard lets calls through."""
        try:
            now = self.clock()
            with self._lock:
                away = self._rows.get("app:" + app.id)
                away = away if away and away["held"] else None
            if away is not None:
                alive = self._alive(app)
                if alive and self._believed.get(app.id, 0) >= 2:
                    alive = None                    # a tunnel or a host answers for it, not the app: only time tells
                if alive:
                    self._believed[app.id] = self._believed.get(app.id, 0) + 1
                    self.app_is_back(app.id)
                elif alive is False or now < away["retry_at"]:
                    return self._refuse(away, app, tool, now, checked=alive is False)
                else:
                    self._attempt(away, now)
            if str(caller) in ATTENDED:
                return None
            with self._lock:
                row = self._rows.get(call_key(caller, app.id, tool, args))
                if row is None or not row["held"]:
                    return None
                if now >= row["retry_at"]:
                    self._attempt(row, now)
                    return None
            self._look(app.id)
            return self._refuse(row, app, tool, now)
        except Exception:  # noqa: BLE001
            logger.exception("stalled-call check failed open")
            return None

    def _attempt(self, row: dict[str, Any], now: float) -> None:
        """One real call goes through; the rest keep waiting until it answers (or for a while, if it never does)."""
        with self._lock:
            row["retry_at"] = now + min(300.0, WAITS_S[min(row["step"], len(WAITS_S)) - 1])

    def _refuse(self, row: dict[str, Any], app: Any, tool: str, now: float, *, checked: bool = False) -> dict[str, Any]:
        with self._lock:
            row["avoided"] += 1
            row["last_asked"] = now
            wait = ALIVE_CACHE_S if checked else max(1.0, row["retry_at"] - now)
            base = {"ok": False, "app": app.id, "tool": tool, "status": None, "ms": 0, "paused": True,
                    "stalled_id": row["id"], "failures": row["failures"], "since": row["first_at"]}
        if row["kind"] == "app":
            return {**base, "code": "app_away", "error": f"{app.name} is not running", "checks_itself": checked,
                    "retry_after_s": round(wait, 1), "retry_at": round(now + wait, 1), "fix": f"hub_start_app {app.id}"}
        return {**base, "code": "repeated_failure", "retry_after_s": round(wait, 1), "retry_at": round(now + wait, 1),
                "error": f"held after failing {row['failures']} times the same way: {row['error']}"}

    def record(self, app: Any, tool: str, args: Any, caller: str, res: dict[str, Any]) -> None:
        """Book how a call that did go through ended."""
        try:
            now = self.clock()
            if app_away(res):
                self._failed("app:" + app.id, "app", app, "", caller, "away", str(res.get("error") or ""), now)
                return
            with self._lock:
                self._believed.pop(app.id, None)
                was_away = self._rows.get("app:" + app.id)
            if was_away is not None:
                self.app_is_back(app.id)
            if str(caller) in ATTENDED:
                return
            key = call_key(caller, app.id, tool, args)
            if res.get("ok") or res.get("outcome_unknown"):
                with self._lock:
                    row = self._rows.pop(key, None)
                if row is not None and row["held"]:
                    self._resumed(row)
                return
            self._failed(key, "call", app, tool, caller, failure_mark(res), str(res.get("error") or ""), now)
        except Exception:  # noqa: BLE001
            logger.exception("stalled-call bookkeeping failed")

    def _failed(self, key: str, kind: str, app: Any, tool: str, caller: str, mark: str, error: str, now: float) -> None:
        with self._lock:
            row = self._rows.get(key)
            if row is None or row["mark"] != mark or (not row["held"] and now - row["last_at"] > QUIET_S):
                row = {"id": hashlib.sha256(key.encode()).hexdigest()[:10], "kind": kind, "app": app.id, "tool": tool,
                       "caller": caller, "callers": [], "mark": mark, "failures": 0, "avoided": 0, "step": 0, "held": False,
                       "first_at": now, "retry_at": 0.0, "last_asked": None}
                self._rows[key] = row
            row["failures"] += 1
            row["last_at"], row["error"] = now, " ".join(error.split())[:300]
            if caller not in row["callers"]:
                row["callers"] = (row["callers"] + [caller])[-8:]
            # An app that seemed back and was not is held again at the first failure.
            enough = row["failures"] >= AFTER or (kind == "app" and self._believed.get(app.id, 0) > 0)
            newly = enough and not row["held"]
            if enough:
                row["held"] = True
                row["step"] += 1
                row["retry_at"] = now + WAITS_S[min(row["step"], len(WAITS_S)) - 1]
            if len(self._rows) > KEEP:
                for old in sorted(self._rows, key=lambda k: self._rows[k]["last_at"])[:len(self._rows) - KEEP]:
                    self._rows.pop(old, None)
            told = dict(row)
        if kind == "call" and told["failures"] > 1:
            self._look(app.id)
        if newly:
            self._stopped(told, app)

    def _stopped(self, row: dict[str, Any], app: Any) -> None:
        self.hub._safe_emit("hub.calls.stopped", {k: row[k] for k in ("id", "kind", "app", "tool", "caller", "failures", "error")})
        blocked = getattr(self.hub, "automation_blocked", None)
        if row["kind"] == "app" and callable(blocked) and blocked(app.id):
            return                                  # the person closed it: they know
        notify = self.hub.facet("notify")
        if notify is None:
            return
        text = _TEXT[notify._lang()]
        values = {"app": app.name, "callers": self._who(row["caller"]), "caller": self._who(row["caller"]),
                  "tool": row["tool"], "error": row["error"]}
        name = "away" if row["kind"] == "app" else "call"
        notify.send(text[name + "_title"].format(**values), text[name + "_body"].format(**values), app="hub", priority="low",
                    group="stalled-calls", dedupe_key="stalled:" + row["id"], icon_app=app.id)

    def _who(self, caller: str) -> str:
        app = self.hub.get(caller) if callable(getattr(self.hub, "get", None)) else None
        return getattr(app, "name", None) or {"hub": "Hub"}.get(caller, caller)

    def _resumed(self, row: dict[str, Any]) -> None:
        self.hub._safe_emit("hub.calls.resumed", {k: row[k] for k in ("id", "kind", "app", "tool", "caller", "failures", "avoided")})

    # -- lifting ---------------------------------------------------------------
    def app_is_back(self, app_id: str) -> int:
        """The app started or answered: everything held against it goes through again."""
        ids = set(equivalent_ids(app_id)) | {app_id}
        with self._lock:
            keys = [k for k, r in self._rows.items() if r["app"] in ids]
            rows = [self._rows.pop(k) for k in keys]
            for i in ids:
                self._alive_at.pop(i, None)
                self._seen.pop(i, None)
        held = [r for r in rows if r["held"]]
        for row in held:
            self._resumed(row)
        return len(held)

    def retry(self, target: str = "", *, app: str = "") -> int:
        """Let what is held go through now: one row by id, everything of an app, or all of it."""
        with self._lock:
            keys = [k for k, r in self._rows.items() if r["held"] and (not target or r["id"] == target) and (not app or r["app"] == app)]
            rows = [self._rows.pop(k) for k in keys]
            self._alive_at.clear()
            self._believed.clear()
        for row in rows:
            self._resumed(row)
        return len(rows)

    # -- what is held ----------------------------------------------------------
    def _forget_over(self, now: float) -> None:
        """Whoever called has stopped calling: nothing is failing any more."""
        with self._lock:
            over = [k for k, r in self._rows.items() if r["held"]
                    and now - max(r["last_at"], r["last_asked"] or 0.0) > max(OVER_S, 2 * WAITS_S[min(r["step"], len(WAITS_S)) - 1])]
            rows = [self._rows.pop(k) for k in over]
        for row in rows:
            self._resumed(row)

    def status(self) -> dict[str, Any]:
        now = self.clock()
        self._forget_over(now)
        with self._lock:
            rows = [dict(r) for r in self._rows.values() if r["held"]]
        out = []
        for r in sorted(rows, key=lambda r: -r["avoided"]):
            app = self.hub.get(r["app"])
            out.append({"id": r["id"], "kind": r["kind"], "app": r["app"], "app_name": getattr(app, "name", r["app"]),
                        "tool": r["tool"] or None, "callers": r["callers"], "error": r["error"], "failures": r["failures"],
                        "avoided": r["avoided"], "since": r["first_at"], "retry_at": r["retry_at"],
                        "retry_after_s": max(0, round(r["retry_at"] - now)), "checks_itself": r["kind"] == "app"})
        return {"ok": True, "held": out, "count": len(out), "avoided": sum(r["avoided"] for r in out)}

    def attention(self) -> list[dict[str, Any]]:
        """For the one list of what is wrong now (:mod:`today_home`): the apps somebody calls and calls in vain, one line each."""
        blocked, by_app = getattr(self.hub, "automation_blocked", None), {}
        for r in self.status()["held"]:
            if r["checks_itself"] and callable(blocked) and blocked(r["app"]):
                continue                                # the person closed it: they know
            by_app.setdefault(r["app"], []).append(r)
        out = []
        for app, rows in by_app.items():
            if not rows[0]["checks_itself"]:
                self._look(app)                         # it may be another one by now, even if nobody has called since
            who, away = list(dict.fromkeys(self._who(c) for r in rows for c in r["callers"]))[:3], any(r["checks_itself"] for r in rows)
            both = {"es": [{"Hub": "el Hub"}.get(w, w) for w in who], "en": [{"Hub": "the Hub"}.get(w, w) for w in who]}
            es, en = (", ".join(l[:-1]) + (f" {link} " if len(l) > 1 else "") + l[-1] for l, link in ((both["es"], "y"), (both["en"], "and")))
            lacks = not away and all(missing_tool(r["error"]) for r in rows)
            some, name = len(who) > 1, re.sub(r"['’]s Hoard$", "", str(rows[0]["app_name"]))
            if away:
                text = {"es": f"Está cerrada y {es} la {'necesitan' if some else 'necesita'}", "en": f"It is closed and {en} {'need' if some else 'needs'} it"}
                brief = {"es": f"{name} está cerrada y {es} la {'necesitan' if some else 'necesita'}", "en": f"{name} is closed and {en} {'need' if some else 'needs'} it"}
            elif lacks:
                text = {"es": f"No sabe hacer lo que le {'piden' if some else 'pide'} {es}: hay que actualizarla", "en": f"It cannot do what {en} {'ask' if some else 'asks'} of it: it has to be updated"}
                brief = {"es": f"{name} no sabe hacer lo que le {'piden' if some else 'pide'} {es}: actualízala", "en": f"{name} cannot do what {en} {'ask' if some else 'asks'} of it: update it"}
            else:
                text = {"es": f"Falla lo que le {'piden' if some else 'pide'} {es}. Puedes volver a intentarlo, y se intenta solo cuando se actualice o se reinicie", "en": f"What {en} {'ask' if some else 'asks'} of it fails. You can try again, and it is tried by itself when it is updated or restarted"}
                brief = {"es": f"{name} falla en lo que le {'piden' if some else 'pide'} {es}: volver a intentar", "en": f"{name} fails at what {en} {'ask' if some else 'asks'} of it: try again"}
            error = str(rows[0]["error"] or "")[:200]
            out.append({"kind": "calls", "code": "calls_held", "app": app, "name": rows[0]["app_name"], "text": text, "brief": brief, "reason_text": None if away or not error else {"es": error, "en": error},
                        "href": "#hub/apps" if lacks else "#hub/trace_graph", "launchable": away,
                        **({} if away or lacks else {"act": {"label": {"es": "Volver a intentar", "en": "Try again"}, "path": "/api/stalled-calls/retry", "body": {"app": app}}})})
        return out

    def get(self, req: Request) -> Optional[Any]:
        if req.path == "/api/stalled-calls":
            return deny_anonymous(req) or self.status()
        return None

    def post(self, req: Request) -> Optional[Any]:
        if req.path == "/api/stalled-calls/retry":
            return deny_anonymous(req) or self._retry(req.body or {})
        return None

    def _retry(self, args: dict[str, Any]) -> dict[str, Any]:
        lifted = self.retry(str(args.get("id") or ""), app=str(args.get("app") or ""))
        return {"ok": True, "lifted": lifted, **{k: v for k, v in self.status().items() if k in ("held", "count")}}

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [
            {"name": "hub_stalled_calls",
             "description": "Calls between apps that are held because they kept failing the same way: which app and tool, who "
                            "calls, the error, how many calls were avoided and when it is tried again. A closed app shows as "
                            "kind app and resumes by itself when it starts. Keywords: llamadas paradas, app cerrada, fallo "
                            "repetido, reintento, stuck calls, circuit breaker.",
             "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
             "annotations": {"readOnlyHint": True}},
            {"name": "hub_stalled_retry",
             "description": "Let held calls through now instead of waiting: one by id (from hub_stalled_calls), all of an app, "
                            "or everything when neither is given. Keywords: reanudar llamadas, reintentar ahora, levantar.",
             "inputSchema": {"type": "object", "properties": {
                 "id": {"type": "string", "description": "id of one held row"},
                 "app": {"type": "string", "description": "app id: everything held against it"}},
                 "additionalProperties": False}},
        ]

    def handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        return {"hub_stalled_calls": lambda _args: self.status(), "hub_stalled_retry": self._retry}
