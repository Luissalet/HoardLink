"""The living map: the family as a house seen from outside at night (facet ``live_map``).

Every app has a window that never moves; the light is on where something is being done and runs along the walls when an app asks
another. It answers four questions at a glance: what is all this doing now, who is using the model, why what I asked for has not
come out, and where a thing came from. The page is ``/map`` (``ui/map.html``); ``hub_map`` gives an agent the same in words.

* ``GET /api/map`` what is true now: windows, what each one is doing, the model and who holds it, the machines, the agents, what
  waits for the person, what is on its way and why it is not here yet;
* ``GET /api/map/stream`` the same and then only what changes, plus every move as it happens (Server-Sent Events);
* ``GET /api/map/day?since=&until=&step=`` the moves of a stretch of time, small enough to play a day back in a minute;
* ``GET /api/map/moves?since=&until=`` a short stretch, move by move;
* ``GET /api/map/app?id=`` who asks an app for what, how it goes, and its errors;
* ``GET /api/map/why?id=|uri=|app=`` why something has not come out, and what to do;
* ``GET /api/map/now`` a dozen large facts for a screen read from two metres (``ui/ambient/mapa.js``);
* ``POST /api/map/stop-run {session}`` stop a turn of Faustus.

What happened is read back from the bus and from the desk (:class:`live_map_moves.Past`); this facet keeps no record of its own, only
which window it gave to an app nobody had placed (``<data>/map.json``). What is true now is read from the other facets, and only
while somebody is looking: with no page open it does nothing.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import threading
import time
import unicodedata
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from urllib.parse import quote

from .. import fam_materials as fm
from ..atomic import write_json_atomic
from .facets import Facet, Reply, Request, deny_anonymous, deny_unless_hub, dispatch
from .live_map_moves import Dedupe, HOUSE, OUTSIDE, Past, WINGS, WING_OF_TYPE, app_of, fold, moves_of, plain_title, who_asks, whose_turn
from .stalled_calls import missing_tool
from .voice_identity import canonical_voice_id

logger = logging.getLogger("hoard_hub.live_map")

RECENT_S = 180.0            # how far back the moves of a new page go
OPEN_AFTER_S = 0.35         # a call still going after this is shown as work, not only when it ends
TICK_S = 1.0
KEEP_ALIVE_S = 20.0
BATCH_S = 0.12              # moves are sent together, at most this late
UP = ("running", "starting", "asleep")
_SESSION = re.compile(r"^[A-Za-z0-9_.:-]{1,120}$")
_OWNER = re.compile(r"(?:['’]s)?\s*Hoard\b.*$", re.I)
_SHORT = {"cookhoard": "Cook", "homehoard": "Home", "gamerhoard": "Gamer", "links": "Links", "kinect-hoard": "Kinect", "jobhunter": "JobHunter",
          "people": "People", "faustus": "Faustus", "hub": "Hub", "agora": "Ágora", "model": "", "web": "", "mail": "", "you": "", "machine": ""}
_PLACES = {"web": ("la web", "the web"), "you": ("ti", "you"), "mail": ("el correo", "the mail"), "hub": ("el Hub", "the Hub"),
           "agora": ("un agente", "an agent"), "model": ("el modelo", "the model"), "machine": ("la gráfica", "the GPU")}
#: What a tool does, by the first or last word of its name. Enough to say it in a sentence; the exact name is always beside it.
_VERBS = (
    (r"transcri|stt|dictat", "Transcribe", "Transcribes"), (r"tts|speak|say|voice|narrat", "Pone voz", "Gives voice"), (r"ocr|scan", "Lee un documento", "Reads a document"),
    (r"translat", "Traduce", "Translates"), (r"render|draw|paint", "Dibuja", "Renders"), (r"generat|create|make|build|from_|new", "Crea", "Creates"),
    (r"export|deliver|handout|download", "Exporta", "Exports"), (r"import|ingest|upload|add|save|keep|store|write|update|set|edit", "Guarda", "Saves"),
    (r"delete|remove|discard", "Quita", "Removes"), (r"embed|index", "Ordena la memoria", "Indexes the memory"), (r"search|find|query|look", "Busca", "Searches"),
    (r"list|get|read|recent|status|show|fetch|check|open|overview|summary", "Consulta", "Looks up"), (r"send|notify|publish", "Envía", "Sends"),
    (r"slice|print", "Prepara una impresión", "Prepares a print"), (r"solve|plan|optim|simulat|comput|calc", "Calcula", "Computes"), (r"train|tune", "Entrena", "Trains"))


def short_name(app_id: str, name: str = "") -> str:
    known = _SHORT.get(app_id)
    if known is not None:
        return known
    text = _OWNER.sub("", str(name or "").split(" · ")[0]).strip()
    return text or app_id.replace("-", " ").title()


def does(tool: str) -> dict[str, str]:
    """What a tool does, in two or three words."""
    text = str(tool or "").lower()
    for pattern, es, en in _VERBS:
        if re.search(pattern, text):
            return {"es": es, "en": en}
    return {"es": "Trabaja", "en": "Works"}


def _plain(text: Any) -> str:
    """Without accents or capitals, to find a title by a few of its words."""
    return " ".join("".join(c for c in unicodedata.normalize("NFD", str(text or "").lower()) if not unicodedata.combining(c)).split())


def _join(names: Iterable[str], word: str) -> str:
    items = [n for n in dict.fromkeys(names) if n]
    if len(items) < 2:
        return "".join(items)
    last = items[-1]
    if word == "y" and re.match(r"^h?i(?!e)", last, re.I):
        word = "e"
    return ", ".join(items[:-1]) + f" {word} " + last


def _count(n: int, lang: str) -> str:
    text = f"{int(n):,}"
    return text.replace(",", ".") if lang == "es" and n >= 1000 else text


def _clip(text: str, size: int = 64) -> str:
    """A title inside a sentence, cut at a word."""
    return text if len(text) <= size else text[:size].rsplit(" ", 1)[0].rstrip(" ,.:;") + "…"


def ago(seconds: float) -> dict[str, str]:
    s = max(0, int(seconds))
    if s < 60:
        return {"es": f"{s} s", "en": f"{s} s"}
    if s < 3600:
        return {"es": f"{s // 60} min", "en": f"{s // 60} min"}
    if s < 86400:
        return {"es": f"{s // 3600} h {s % 3600 // 60:02d} min", "en": f"{s // 3600} h {s % 3600 // 60:02d} min"}
    return {"es": f"{s // 86400} días" if s >= 172800 else "1 día", "en": f"{s // 86400} days" if s >= 172800 else "1 day"}


def since_when(ts: Optional[float], now: float) -> dict[str, str]:
    """«desde las 0:55», «desde ayer a las 23:10»: with its space in front, or nothing when it is not known."""
    if not ts:
        return {"es": "", "en": ""}
    then = datetime.fromtimestamp(ts)
    days, hour = (datetime.fromtimestamp(now).date() - then.date()).days, f"{then:%H:%M}"
    if days <= 0:
        return {"es": f" desde las {hour}", "en": f" since {hour}"}
    return {"es": f" desde ayer a las {hour}" if days == 1 else f" desde hace {days} días", "en": f" since yesterday at {hour}" if days == 1 else f" for {days} days"}


def _machine(name: str) -> str:
    return re.sub(r"(?i)^spark\s*(\d)", r"Spark \1", str(name))


def _machine_id(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


class _Sources:
    """Slow things asked in the background and answered from the last answer: the map never waits for an app."""

    def __init__(self) -> None:
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="live-map")
        self._lock = threading.Lock()
        self._held: dict[str, tuple[float, Any]] = {}
        self._busy: dict[str, threading.Event] = {}
        self.closed = False

    def get(self, name: str, ttl: float, ask: Callable[[], Any], *, wait: float = 0.0, default: Any = None) -> Any:
        now = time.monotonic()
        with self._lock:
            at, value = self._held.get(name, (0.0, default))
            running = self._busy.get(name)
            if (name not in self._held or now - at >= ttl) and running is None and not self.closed:
                running = self._busy[name] = threading.Event()
                self._pool.submit(self._ask, name, ask, running)
        if name not in self._held and running is not None and wait > 0:
            running.wait(wait)
            value = self._held.get(name, (0.0, default))[1]
        return value

    def _ask(self, name: str, ask: Callable[[], Any], done: threading.Event) -> None:
        try:
            value = ask()
        except Exception:  # noqa: BLE001 - a source that fails is a source without news
            logger.debug("map source %s failed", name, exc_info=True)
            value = self._held.get(name, (0.0, None))[1]
        with self._lock:
            self._held[name] = (time.monotonic(), value)
            self._busy.pop(name, None)
        done.set()

    def stale(self, *names: str) -> None:
        """Ask again the next time somebody looks."""
        with self._lock:
            for name in names:
                if name in self._held:
                    self._held[name] = (0.0, self._held[name][1])

    def close(self) -> None:
        self.closed = True
        self._pool.shutdown(wait=False, cancel_futures=True)


class LiveMapFacet(Facet):
    id = "live_map"

    def __init__(self, hub: Any, *, now: Callable[[], float] = time.time):
        super().__init__(hub)
        self._now = now
        self._lock = threading.RLock()
        self.past = Past(hub.events, self.home, self._changed_things, now=now)
        self._plan_path = os.path.join(hub.config.data_dir, "map.json")
        self._placed: dict[str, str] = {}
        try:
            with open(self._plan_path, encoding="utf-8") as fh:
                self._placed = {str(k): str(v) for k, v in (json.load(fh).get("placed") or {}).items() if v in WINGS}
        except (OSError, ValueError, AttributeError):
            pass
        self.sources = _Sources()
        self._dedupe = Dedupe()
        self._inbox: "queue.SimpleQueue[Any]" = queue.SimpleQueue()
        self._recent: deque[dict[str, Any]] = deque(maxlen=6000)
        self._watchers: list["queue.Queue[Any]"] = []
        self._calls: dict[int, dict[str, Any]] = {}
        self._runs: dict[str, dict[str, Any]] = {}
        self._homes: tuple[float, dict[str, tuple[str, str]], dict[str, Any]] = (0.0, {}, {})
        self._seen: set[str] = set()
        self._over: "deque[str]" = deque(maxlen=200)
        self._closed_at: dict[str, float] = {}    # when each conversation was last heard to end
        self._heard: dict[str, float] = {}        # when each machine last answered
        self._next = 0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._off: list[Callable[[], None]] = []
        self._shot: tuple[float, Optional[dict[str, Any]]] = (0.0, None)

    # -- life ------------------------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        self._off.append(self.hub.events.subscribe(self._inbox.put))
        materials = self.hub.facet("materials")
        if materials is not None and callable(getattr(materials, "on_change", None)):
            self._off.append(materials.on_change(lambda rows: self._inbox.put({"_things": rows})))
        self._thread = threading.Thread(target=self._loop, name="hoard-hub-live-map", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        for off in self._off:
            try:
                off()
            except Exception:  # noqa: BLE001
                pass
        self._inbox.put(None)
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        self.sources.close()
        for box in list(self._watchers):
            self._offer(box, None)

    def manifests_changed(self, _app_ids: list[str]) -> None:
        self._homes = (0.0, {}, {})

    # -- the house -------------------------------------------------------------------------------------------------------------------
    def _registry(self) -> tuple[dict[str, tuple[str, str]], dict[str, Any]]:
        """``({app id: (window, module)}, {window: App})``: an app absorbed by another belongs to the one that took it in."""
        at, homes, windows = self._homes
        if homes and time.monotonic() - at < 5.0:
            return homes, windows
        apps = {canonical_voice_id(a.id): a for a in self.hub.apps}
        homes, windows = {}, {}
        for app_id, app in apps.items():
            taken = (getattr(app, "family", None) or {}).get("absorbed_by")
            host = str(taken.get("id") or taken.get("app") or "") if isinstance(taken, dict) else str(taken or "")
            alone = bool(taken.get("standalone")) if isinstance(taken, dict) else False
            if host and not alone and host in apps:
                homes[app_id] = (host, app_id)
            elif app_id not in ("hub", "hoardhub", "hoard-hub") and getattr(app, "kind", "app") != "mcp-only":
                homes[app_id] = (app_id, "")
                windows[app_id] = app
        for app in self.hub.apps:
            homes.setdefault(app.id, homes.get(canonical_voice_id(app.id), ("", "")))
        self._homes = (time.monotonic(), homes, windows)
        return homes, windows

    def home(self, app_id: str) -> tuple[str, str]:
        name = canonical_voice_id(str(app_id or "").strip().lower())
        return self._registry()[0].get(name, ("", ""))

    def plan(self) -> list[list[dict[str, Any]]]:
        """The floors with their wings and the apps of each, in order. An app nobody placed gets a window by what it holds the first
        time it is seen open or with something in it, and keeps it."""
        _homes, windows = self._registry()
        known = {app for floor in HOUSE for _w, _n, apps in floor for app in apps}
        new = {}
        for app_id, app in windows.items():
            if app_id in known or app_id in self._placed:
                continue
            held = next(iter(((app.family or {}).get("materials") or {}).get("things") or []), None) if isinstance(app.family, dict) else None
            if not held and app_id not in self._seen:
                continue
            new[app_id] = WING_OF_TYPE.get(str((held or {}).get("type") or "").split("/")[0], "code")
        if new:
            self._placed.update(new)
            try:
                write_json_atomic(Path(self._plan_path), {"placed": self._placed})
            except OSError:
                pass
        return [[{"id": wing, "name": name, "apps": [a for a in apps if a in windows] + sorted(a for a, w in self._placed.items() if w == wing and a in windows)}
                 for wing, name, apps in floor] for floor in HOUSE]

    # -- what happens ---------------------------------------------------------------------------------------------------------------
    def call_began(self, app: str, tool: str, caller: str) -> int:
        """Told by the Hub when it passes a call on, so work that takes a while is seen while it is done."""
        with self._lock:
            self._next += 1
            self._calls[self._next] = {"app": app, "tool": tool, "caller": caller, "since": self._now()}
            return self._next

    def call_ended(self, token: int) -> None:
        with self._lock:
            self._calls.pop(token, None)

    def _loop(self) -> None:
        self._catch_up()
        ticked = time.monotonic()
        while not self._stop.is_set():
            pending: list[dict[str, Any]] = []
            try:
                item = self._inbox.get(timeout=0.5)
                deadline = time.monotonic() + (BATCH_S if self._watchers else 0.5)
                while True:
                    if item is None:
                        break
                    pending += self._take(item)
                    left = deadline - time.monotonic()
                    if left <= 0 or len(pending) > 500:
                        break
                    item = self._inbox.get(timeout=left)
            except queue.Empty:
                pass
            except Exception:  # noqa: BLE001 - one strange event never stops the map
                logger.exception("the map could not read an event")
            now = time.monotonic()
            if pending and self._watchers:
                self._tell("moves", fold(pending))
            if self._watchers and now - ticked >= TICK_S:
                ticked = now
                try:
                    self._publish()
                except Exception:  # noqa: BLE001
                    logger.exception("the map could not look around")

    def _catch_up(self) -> None:
        """The last minutes, so a page opened right after the Hub starts does not begin blank."""
        try:
            for event in self.hub.events.query(since_ts=self._now() - RECENT_S, limit=2000)[::-1]:
                self._recent.extend(m for m in moves_of(event, self.home) if self._dedupe.fresh(m))
        except Exception:  # noqa: BLE001
            logger.exception("the map could not read the last minutes")

    def _changed_things(self, since: float, until: float) -> list[dict[str, Any]]:
        desk = self.hub.facet("desk")
        return desk.changes(since, until)["changes"] if desk is not None else []

    def _take(self, item: dict[str, Any]) -> list[dict[str, Any]]:
        if "_things" in item:
            moves = self._things_moved(item["_things"])
        else:
            kind = str(item.get("type") or "")
            self._freshen(kind)
            if kind.startswith("faustus.turn."):
                self._run_said(kind, item)
            moves = [m for m in moves_of(item, self.home) if self._dedupe.fresh(m)]
        self._recent.extend(moves)
        return moves

    def _freshen(self, kind: str) -> None:
        for prefix, names in (("materials.", ("errands", "orders", "things")), ("order.", ("orders", "errands", "waiting")), ("night.", ("night",)), ("faustus.turn.completed", ("last-model", "use-hour")), ("waiting.", ("waiting",)), ("agora.", ("agents",)),
                              ("hub.app.", ("apps",)), ("hub.keepalive", ("apps",)), ("hub.placement", ("apps", "serving", "sparks")), ("hub.lease", ("lease",)),
                              ("hub.service", ("memory",))):
            if kind.startswith(prefix):
                self.sources.stale(*names)

    def _run_said(self, kind: str, event: dict[str, Any]) -> None:
        data = event.get("data") or {}
        session = str(data.get("session_id") or "")
        if not session:
            return
        with self._lock:
            run = str(data.get("id") or "")
            if kind.endswith("started"):
                if run and run in self._over:          # a short turn whose end came first
                    return
                origin = data.get("origin") if isinstance(data.get("origin"), dict) else {}
                self._runs[session] = {"id": session, "since": float(event.get("ts") or self._now()), "model": data.get("model") or "", "origin": origin}
            elif kind.endswith(("completed", "ended")):
                if run and kind.endswith("ended"):
                    self._over.append(run)
                self._closed_at[session] = self._now()
                self._runs.pop(session, None)
                self._closed_at = {k: at for k, at in self._closed_at.items() if self._now() - at < 60}
            for key in [k for k, r in self._runs.items() if self._now() - r["since"] > 3 * 3600]:
                self._runs.pop(key, None)

    def _things_moved(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out, now = [], self._now()
        for r in rows:
            if r.get("gone"):
                continue
            window, module = self.home(r.get("app") or "")
            if not window:
                continue
            at = _epoch(r.get("updated")) or now
            if now - at > 7 * 86400:            # an old thing seen for the first time did not happen now
                continue
            out.append({"t": round(min(at, now), 3), "d": 0.0, "k": "thing", "a": window, "b": window, "w": str(r.get("type") or ""), "ok": 1, "n": 1,
                        "x": str(r.get("title") or "")[:140], "u": r.get("uri") or "", **({"via": module} if module else {})})
        self.sources.stale("things")
        return out if len(out) <= 12 else []    # an app asked for the first time tells its whole library

    # -- watchers ---------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _offer(box: "queue.Queue[Any]", item: Any) -> bool:
        try:
            box.put_nowait(item)
            return True
        except queue.Full:
            return False

    def _tell(self, what: str, body: Any) -> None:
        for box in list(self._watchers):
            if not self._offer(box, (what, body)):      # a page that stopped reading starts again from the whole picture
                try:
                    while True:
                        box.get_nowait()
                except queue.Empty:
                    pass
                self._offer(box, ("again", None))

    def _publish(self) -> None:
        _at, before = self._shot
        shot = self.build()
        self._shot = (time.monotonic(), shot)
        if before is None:
            return
        change: dict[str, Any] = {k: v for k, v in shot.items() if k not in ("places", "at", "recent") and before.get(k) != v}
        places = {k: v for k, v in shot["places"].items() if before["places"].get(k) != v}
        gone = [k for k in before["places"] if k not in shot["places"]]
        if places:
            change["places"] = places
        if gone:
            change["gone"] = gone
        if change:
            self._tell("state", {**change, "at": shot["at"]})

    def stream(self, write: Callable[[bytes], None]) -> None:
        """Serve one page until it goes: the whole picture, then what changes. ``write`` raises when the page is gone."""
        box: "queue.Queue[Any]" = queue.Queue(maxsize=400)

        def send(what: str, body: Any) -> None:
            write(f"event: {what}\ndata: {json.dumps(body, ensure_ascii=False, separators=(',', ':'), default=str)}\n\n".encode("utf-8"))

        self._watchers.append(box)
        try:
            send("all", self.snapshot(wait=1.5))
            while not self._stop.is_set():
                try:
                    item = box.get(timeout=KEEP_ALIVE_S)
                except queue.Empty:
                    write(b": here\n\n")
                    continue
                if item is None:
                    return
                what, body = item
                send(*(("all", self.snapshot()) if what == "again" else (what, body)))
        finally:
            if box in self._watchers:
                self._watchers.remove(box)
            if not self._watchers:
                self._shot = (0.0, None)

    # -- what is true now ---------------------------------------------------------------------------------------------------------------
    def snapshot(self, *, wait: float = 1.5) -> dict[str, Any]:
        at, shot = self._shot
        if shot is None or time.monotonic() - at > 1.5:
            shot = self.build(wait=wait)
            self._shot = (time.monotonic(), shot)
        since = self._now() - RECENT_S
        return {**shot, "recent": fold(m for m in list(self._recent) if m["t"] >= since), "verbs": [[pattern, es, en] for pattern, es, en in _VERBS]}

    def _route(self, path: str, **query: Any) -> dict[str, Any]:
        """Another facet's own answer, by its route: the contract the pages use, whatever its Python looks like inside."""
        req = Request(method="GET", path=path, query={k: [str(v)] for k, v in query.items()}, body={}, caller=lambda: "hub", agent=lambda: True, headers={})
        found = dispatch(getattr(self.hub, "facets", []), req)
        if isinstance(found, Reply):
            found = found.payload
        return found if isinstance(found, dict) and found.get("ok") is not False else {}

    def _apps(self) -> dict[str, dict[str, Any]]:
        directory = getattr(self.hub, "directory", None)
        listing = directory.list() if directory is not None else self.hub.snapshot()
        return {canonical_voice_id(r["id"]): r for r in listing.get("apps") or []} | {"faustus": {"id": "faustus", **(listing.get("faustus") or {})}}

    def _serving(self) -> dict[str, Any]:
        return self._ask_app("prometheus", "/api/serving?series=false")

    def _sparks(self) -> dict[str, Any]:
        return self._ask_app("prometheus", "/api/overview")

    def _ask_app(self, app_id: str, path: str) -> dict[str, Any]:
        from .contract import app_request
        app = self.hub.get(app_id)
        if app is None:
            return {}
        app = self.hub.reachable(app)
        if not app.url:
            return {}
        status, body = app_request(app, "GET", path, timeout=4.0)
        return body if status == 200 and isinstance(body, dict) else {}

    def _agents(self) -> list[dict[str, Any]]:
        facet = self.hub.facet("agora")
        agora = getattr(facet, "agora", None)
        if agora is None:
            return []
        now = self._now()
        rows = agora.db.query(
            "SELECT t.id, t.title, t.status, t.owner, t.space_id, t.repo, t.updated, t.claimed_at, a.last_seen, a.name FROM tasks t JOIN agents a ON a.id = t.owner "
            "WHERE t.status IN ('claimed', 'in_progress', 'changes') AND a.last_seen > ? ORDER BY t.updated DESC LIMIT 60", (now - 1800,))
        out = []
        for r in rows:
            out.append({"id": r["owner"], "name": r["name"] or r["owner"], "task": r["id"], "title": r["title"], "space": r["space_id"], "since": r["claimed_at"] or r["updated"],
                        "app": self.home(str(r["repo"] or "").split("/")[0])[0], "state": r["status"]})
        return out

    def _errands(self) -> list[dict[str, Any]]:
        """Conversions that go on, wait or stopped, newest first, and the ones finished a moment ago."""
        found = self._route("/api/materials/convert", limit=40).get("conversions") or []
        now, out = self._now(), []
        for c in found:
            updated = _epoch(c.get("updated")) or now
            if c.get("state") == "done" and now - updated > 900 or now - updated > 2 * 86400:
                continue
            out.append(c)
        return out

    def _orders(self) -> list[dict[str, Any]]:
        """The orders being made or paused, whole. What is out or has stopped is already among what waits for the person."""
        facet, now = self.hub.facet("orders"), self._now()
        if facet is None:
            return []
        going = [o["id"] for o in facet.orders(limit=30)["orders"] if o["state"] in ("working", "paused") and now - o["updated"] < 7 * 86400]
        out = []
        for key in going[:6]:
            seen, held = facet.view(key), facet.order(key) or {"pieces": []}
            if seen.get("ok"):
                work = {p["id"]: p.get("work") or {} for p in held["pieces"] if p["state"] == "making"}
                out.append({**seen["order"], "runs": {k: (w.get("jobs") or {}).get(w.get("stage") or "main") for k, w in work.items()}})          # the conversion of each piece
        return out

    def _things(self) -> dict[str, Any]:
        """The last things of each window and how many it holds, from what the Hub keeps."""
        materials = self.hub.facet("materials")
        if materials is None:
            return {"recent": {}, "count": {}}
        recent: dict[str, list[dict[str, Any]]] = {}
        count: dict[str, int] = {}
        looks = {r["uri"]: r["aspect"] for r in materials.rows("SELECT uri, aspect FROM previews WHERE aspect IS NOT NULL")}
        for r in materials.all_rows():
            window, _module = self.home(r["app"])
            if not window:
                continue
            count[window] = count.get(window, 0) + 1
            held = recent.setdefault(window, [])
            if len(held) < 6:
                held.append({"u": r["uri"], "x": r["title"], "w": r["type"], "t": _epoch(r["updated"]), "v": r["revision"], **({"r": looks[r["uri"]]} if r["uri"] in looks else {})})
        return {"recent": recent, "count": count}

    def _faustus(self, method: str, path: str, body: Any = None, *, run: str = "") -> tuple[Optional[int], dict[str, Any]]:
        """Faustus itself, wherever it runs, by the same way as its panel in the apps."""
        from .copilot import proxy_for
        try:
            with proxy_for(self.hub).open("hub", {"path": path, "method": method, **({"body": body} if body is not None else {}), "headers": {"X-Odysseus-Run-Id": run}}) as answer:
                got = json.loads(answer.read().decode("utf-8") or "{}")
                return answer.status, got if isinstance(got, dict) else {}
        except (OSError, ValueError):
            return None, {}

    def _faustus_runs(self) -> Optional[dict[str, Any]]:
        """Its conversations under way, with their place in the queue; None when it does not say."""
        status, body = self._faustus("GET", "/api/chat/activity")
        return body if status == 200 and isinstance(body.get("running"), list) else None

    def build(self, *, wait: float = 0.0) -> dict[str, Any]:
        """The whole picture. Everything slow comes from :class:`_Sources`, so this takes a few milliseconds."""
        now, get = self._now(), self.sources.get
        _homes, windows = self._registry()
        rows = get("apps", 3.0, self._apps, wait=wait, default={}) or {}
        shelf = get("things", 12.0, self._things, wait=min(wait, 1.0), default={}) or {}
        errands = get("errands", 4.0, self._errands, wait=min(wait, 1.0), default=[]) or []
        orders = get("orders", 4.0, self._orders, wait=min(wait, 1.0), default=[]) or []
        lease = get("lease", 5.0, lambda: self.hub.leases.status(), wait=min(wait, .5), default={}) or {}
        agents = get("agents", 6.0, self._agents, wait=min(wait, .5), default=[]) or []
        listed = get("waiting", 20.0, lambda: self._route("/api/waiting"), default={}) or {}
        night = get("night", 120.0, lambda: self._route("/api/night"), default={}) or {}
        talking = get("faustus", 3.0, self._faustus_runs) if (rows.get("faustus") or {}).get("reachable") or (rows.get("faustus") or {}).get("remote_state") == "running" else None
        up = str((rows.get("prometheus") or {}).get("state")) in UP
        serving = (get("serving", 4.0, self._serving, default={}) or {}) if up else {}
        sparks = (get("sparks", 12.0, self._sparks, default={}) or {}) if up else {}
        held = self._held_calls()
        jobs = self._jobs()
        machines = self._machines(lease, sparks, rows)
        gone_ = self._not_answering(machines, rows)
        lost = any("faustus" in g["apps"] for g in gone_)          # what was going on there has been cut
        work: dict[str, list[dict[str, Any]]] = {}
        flows: dict[tuple[str, str, str], dict[str, Any]] = {}

        def flow(a: str, b: str, kind: str, since: float, n: int = 1) -> None:
            if a and b and a != b:
                row = flows.setdefault((a, b, kind), {"a": a, "b": b, "k": kind, "since": since, "n": 0})
                row["n"] += n
                row["since"] = min(row["since"], since)

        # Calls that are taking a while: the one asked is working, the one asking waits on a lit wall.
        with self._lock:
            calls, runs = [dict(c) for c in self._calls.values()], [dict(r) for r in self._runs.values()]
        for c in calls:
            if now - c["since"] < OPEN_AFTER_S:
                continue
            window, module = self.home(c["app"])
            who = self._place(c["caller"])
            if window:
                work.setdefault(window, []).append({"k": "call", "since": round(c["since"], 1), "for": who, "tool": c["tool"], "text": does(c["tool"]), **({"via": module} if module else {})})
                flow(who, window, "call", c["since"])
        for j in jobs:
            window, module = self.home(j["app"])
            if window or j["app"] == "hub":
                work.setdefault(window or "hub", []).append({"k": "job", "since": j.get("started_ts") or j.get("queued_ts"), "x": j["title"], "state": j["status"], "id": j["key"],
                                                             **({"p": round(j["progress"], 3)} if isinstance(j.get("progress"), (int, float)) else {}),
                                                             **({"gpu": j["gpu"]} if j.get("gpu") not in (None, "") else {}), **({"url": j["url"]} if j.get("url") else {}),
                                                             **({"eta": j["eta_s"]} if j.get("eta_s") else {}), **({"via": module} if module else {})})
                if j.get("gpu") not in (None, "") and j["status"] == "running" and window:
                    flow(window, "machine", "gpu", j.get("started_ts") or now)
        for c in errands:
            step = next((s for s in c.get("steps") or [] if s.get("state") in ("running", "pending", "waiting", "sent")), None)
            if c.get("state") in ("running", "waiting") and step:
                window = self.home(step["app"])[0]
                if window:
                    since = _epoch(step.get("started")) or _epoch(c.get("created")) or now
                    work.setdefault(window, []).append({"k": "step", "since": since, "x": (c.get("from") or {}).get("title") or c.get("title"), "text": step.get("does") or {}, "id": c["id"],
                                                        "p": round(c.get("done", 0) / max(1, c.get("total", 1)), 3)})
                    flow(self.home(app_of((c.get("from") or {}).get("uri")))[0] or "you", window, "made", since)
        for l in lease.get("leases") or []:
            window = self.home(l.get("owner") or "")[0]
            if window:
                if not any(w["k"] in ("job", "gpu") for w in work.get(window, [])):
                    work.setdefault(window, []).append({"k": "gpu", "since": l.get("granted_at") or l.get("created") or now, "x": l.get("purpose") or "", "gpu": l.get("gpu"), "mb": l.get("vram_mb")})
                flow(window, "machine", "gpu", now)
        turns = self._turns(runs, talking) if not lost else []
        for t in turns:
            flow(t["who"], "faustus", "turn", t["since"])
        if turns:
            flow("faustus", "model", "turn", min(t["since"] for t in turns), len(turns))
        for a in agents:
            if a["app"]:
                work.setdefault(a["app"], []).append({"k": "agent", "since": a["since"], "x": a["title"], "who": a["name"], "id": f"{a['space']}/{a['task']}"})

        waiting = self._waiting(listed)
        trouble = gone_ + [t for t in self._trouble(rows, held, jobs) if not any(t.get("app") in g["apps"] for g in gone_)]
        on_way = self._on_the_way(errands, orders, jobs, lease, rows, turns, serving, {w["id"] for w in waiting})
        # The orders and what is being made for them are read apart, seconds from each other: who makes a piece is lit even when
        # the conversion it goes in has not been read yet.
        for r in on_way:
            if r["k"] == "order" and r["state"] == "running" and r["app"] in windows and not work.get(r["app"]):
                work[r["app"]] = [{"k": "step", "since": r["since"], "x": r["x"], "text": r["why"], "id": r["id"], "p": r["p"]}]
        places: dict[str, Any] = {}
        waits: dict[str, int] = {}
        for w in waiting:
            if w.get("app"):
                waits[w["app"]] = waits.get(w["app"], 0) + 1
        bad = {t["app"]: t for t in reversed(trouble) if t.get("app")} | {a: {**g, "app": a} for g in gone_ for a in g["apps"]}
        for app_id, app in windows.items():
            row = rows.get(app_id) or {}
            state = "asleep" if row.get("asleep") else str(row.get("state") or "unknown")
            parts = sorted(m for m, (w, own) in _homes.items() if w == app_id and own)
            recent = (shelf.get("recent") or {}).get(app_id) or []
            places[app_id] = {
                "name": short_name(app_id, app.name), "state": state, "where": row.get("where") or "PC", "work": sorted(work.get(app_id, []), key=lambda w: w.get("since") or 0)[:8],
                **({"parts": [{"id": p, "name": short_name(p, getattr(self.hub.get(p), "name", ""))} for p in parts]} if parts else {}),
                **({"things": recent, "count": (shelf.get("count") or {}).get(app_id, 0)} if recent else {}), **({"waits": waits[app_id]} if app_id in waits else {}),
                **({"bad": bad[app_id]} if app_id in bad else {}), **({"launch": True} if row.get("launchable") else {}), **({"stop": True} if row.get("stoppable") else {}),
                **({"url": row.get("url")} if row.get("where") and row.get("url") else {}), **({"stopped": True} if row.get("manually_stopped") else {}),
            }
            if state in UP:
                self._seen.add(app_id)
        faustus = rows.get("faustus") or {}
        on = bool(faustus.get("reachable") or faustus.get("remote_state") == "running")
        places["faustus"] = {"name": "Faustus", "state": "running" if on else ("starting" if faustus.get("listening") else "down"), "where": faustus.get("where") or "PC", "work": work.get("faustus", []), **({"bad": bad["faustus"]} if "faustus" in bad else {})}
        places["hub"] = {"name": "Hub", "state": "running", "where": "PC", "work": work.get("hub", [])}
        out = {"ok": True, "v": 1, "at": round(now, 3), "floors": self.plan(), "places": places, "flows": sorted(flows.values(), key=lambda f: (f["a"], f["b"])), "turns": turns,
               "model": self._model(serving, turns, now), "machines": machines, "agents": agents, "waiting": waiting, "way": on_way, "trouble": trouble,
               "night": {k: night.get(k) for k in ("state", "window", "enabled", "waiting", "waits") if k in night} or None, "first": self._first()}
        out["say"] = self.say(out)
        return out

    def _first(self) -> Optional[float]:
        return self.sources.get("first", 600.0, self.past.first, wait=0.3)

    def _place(self, name: str) -> str:
        return who_asks(name, self.home)

    def _turn_of(self, origin: Any) -> str:
        who = whose_turn(origin or {"kind": "person"}, self.home)
        return self.home(who)[0] or who

    def _held_calls(self) -> list[dict[str, Any]]:
        facet = self.hub.facet("stalled_calls")
        return (facet.status().get("held") or []) if facet is not None else []

    def _jobs(self) -> list[dict[str, Any]]:
        facet = self.hub.facet("worktrack")
        return facet.active() if facet is not None else []

    def _turns(self, runs: list[dict[str, Any]], talking: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
        """Who is talking to Faustus now: what it says on the bus when a turn starts, and its own list of what goes on."""
        out: dict[str, dict[str, Any]] = {}
        for r in runs:
            origin = r.get("origin") or {}
            out[r["id"]] = {"id": r["id"], "who": self._turn_of(origin), "since": r["since"], "x": origin.get("label") or "", "model": r.get("model") or "", "state": "running"}
        if talking is None:
            return sorted(out.values(), key=lambda t: (t["state"] == "queued", t.get("position") or 0, t["since"]))
        going, now = set(talking["running"]), self._now()
        for key in [k for k, t in out.items() if k not in going and now - t["since"] > 8 and not talking.get("unverified")]:
            del out[key]                    # it ended without saying so
            with self._lock:
                self._runs.pop(key, None)
        for key in going:
            if key not in out and now - self._closed_at.get(key, 0.0) < 12:          # the list is from before it ended
                continue
            detail = (talking.get("details") or {}).get(key) or {}
            held = out.setdefault(key, {"id": key, "who": "you", "since": detail.get("started_at") or now, "x": "", "model": "", "state": "running"})
            held["x"] = held["x"] or str(detail.get("label") or "")[:120]
            if held["who"] == "you" and " · " in held["x"]:                         # an app that starts a conversation puts its name before the title
                held["who"] = self._named(held["x"].partition(" · ")[0]) or "you"
            place = (talking.get("queued") or {}).get(key) or detail.get("queued_position")
            if place:
                held.update(state="queued", position=place)
        return sorted(out.values(), key=lambda t: (t["state"] == "queued", t.get("position") or 0, t["since"]))

    def _named(self, name: str) -> str:
        """The window of the app called so, or ''."""
        said = name.strip().casefold()
        return next((a for a, app in self._registry()[1].items() if said and said in (short_name(a, app.name).casefold(), str(app.name).casefold())), "")

    def _model(self, serving: dict[str, Any], turns: list[dict[str, Any]], now: float) -> dict[str, Any]:
        """The model: whether it is serving, how busy, and whose tokens the last hour and the last day were."""
        servers = []
        for e in serving.get("endpoints") or []:
            figures = e.get("now") or {}
            servers.append({"id": e.get("recipe"), "name": e.get("title") or next(iter(e.get("models") or []), e.get("recipe")), "ok": e.get("ok"), "where": e.get("nodes") or [],
                            "running": figures.get("running"), "waiting": figures.get("waiting"), "tps": figures.get("decode_tps"), "kv": figures.get("kv_pct"), "main": bool(e.get("default"))})
        servers.sort(key=lambda s: (not s["main"], -(s["running"] or 0)))
        use, total = {}, {}
        for label, span in (("hour", 3600.0), ("day", 86400.0)):
            before, total = total, {}
            for row in self.sources.get(f"use-{label}", 15.0 if label == "hour" else 60.0, lambda span=span: self.past.totals(self._now() - span, self._now(), kind="turn"), wait=0.3, default=[]) or []:
                who = total.setdefault(row["a"], {"n": 0, "tok": 0, "s": 0.0})
                who["n"] += row["n"]
                who["tok"] += row["tok"]
                who["s"] += row["s"]
            for name, hour in before.items():          # the day is added up less often, and it is never under its last hour
                total[name] = {k: max(v, total.get(name, {}).get(k, 0)) for k, v in hour.items()}
            use[label] = sorted(({"who": who, "n": int(v["n"]), "tok": int(v["tok"]), "s": round(v["s"])} for who, v in total.items()), key=lambda r: -(r["tok"] or r["n"]))
        name = (servers[0]["name"] if servers else "") or next((t["model"] for t in turns if t.get("model")), "") or self._last_model()
        state = "on" if any(s["ok"] for s in servers) else "off" if servers or serving.get("endpoints") == [] else ("on" if turns else "unknown")
        return {"name": name, "state": state, "busy": max(sum(s["running"] or 0 for s in servers), len([t for t in turns if t.get("state") == "running"])),
                "waiting": sum(s["waiting"] or 0 for s in servers), "servers": servers[:6], "use": use}

    def _last_model(self) -> str:
        found = self.sources.get("last-model", 120.0, lambda: next((m["w"] for m in reversed(list(self._recent)) if m["k"] == "turn" and m["w"]), "") or next(
            (str((e.get("data") or {}).get("model") or "") for e in self.hub.events.query(type="faustus.turn.completed", limit=1)), ""), wait=0.2, default="")
        return found or ""

    def _machines(self, lease: dict[str, Any], sparks: dict[str, Any], rows: dict[str, Any]) -> list[dict[str, Any]]:
        """This PC with its GPUs and who holds them, and each Spark."""
        cards = []
        for g in lease.get("gpus") or []:
            cards.append({"i": g.get("index"), "used": g.get("used_mb"), "total": g.get("total_mb"),
                          "by": sorted({self.home(l.get("owner") or "")[0] or str(l.get("owner") or "") for l in lease.get("leases") or [] if l.get("gpu") == g.get("index")})})
        out = [{"id": "pc", "name": "PC", "on": True, "gpus": cards, "apps": sum(1 for app_id, r in rows.items() if app_id in self._registry()[1] and r.get("state") in UP and not r.get("where"))}]
        for n in sparks.get("nodes") or []:
            mem, gpu = n.get("memory") or {}, n.get("gpu") or {}
            out.append({"id": _machine_id(n.get("name") or n.get("id")), "name": _machine(n.get("name") or n.get("id")), "on": bool(n.get("online")),
                        "used": mem.get("used"), "total": mem.get("total"), "util": gpu.get("util"), "temp": gpu.get("temp") or gpu.get("temp_c"), "watts": gpu.get("power_w"),
                        "serves": [d.get("title") for d in n.get("deployments") or [] if d.get("state") == "running"][:3]})
        if len(out) == 1:
            place = getattr(self.hub, "placement", None)
            state = place.state() if place is not None else {}
            if state.get("location") == "sparks" and state.get("node"):
                name = str(state["node"].get("name") or "Spark")
                out.append({"id": _machine_id(name), "name": _machine(name), "on": place.remote_health().get("ok") is not False,
                            "apps": sum(1 for r in rows.values() if r.get("where") == name and r.get("state") in UP)})
        return out

    def _not_answering(self, machines: list[dict[str, Any]], rows: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        """The machines that have stopped answering, since when, and which apps went with them; and what is down on one that does."""
        now, out = self._now(), []
        place = getattr(self.hub, "placement", None)
        state = place.state() if place is not None else {}
        node = str((state.get("node") or {}).get("name") or "") if state.get("location") == "sparks" and not (state.get("job") or {}).get("running") else ""
        health = place.remote_health() if node else {}
        for m in machines:
            holds = bool(node) and m["id"] == _machine_id(node)
            silent = health.get("checked") and health.get("ok") is False if holds else not m["on"] and m["id"] in self._heard
            apps = sorted((a for a, r in rows.items() if r.get("where") == node and (a == "faustus" or a in self._registry()[1])), key=lambda a: (a != "faustus", a)) if holds else []
            if m["id"] != "pc" and not silent:
                if m["on"] and (not holds or health.get("ok")):
                    self._heard[m["id"]] = now
                fallen = [a for a in apps if (rows[a].get("remote_state") or rows[a].get("state")) == "down"] if holds and health.get("ok") else []
                if fallen:
                    names = {lang: _join((self.called(a, lang) for a in fallen), "y" if lang == "es" else "and") for lang in ("es", "en")}
                    many = len(fallen) > 1
                    out.append({"k": "machine", "app": m["id"], "apps": fallen, "since": None, "n": 0, "callers": [], "ids": [], "away": True, "short": {"es": "Parada", "en": "Stopped"}, "at": m["name"],
                                "text": {"es": f"{names['es']} {'están parados' if many else 'está parado'} en {m['name']}", "en": f"{names['en']} {'are' if many else 'is'} stopped on {m['name']}"}})
            elif silent:
                m["on"] = False
                since = self._heard.get(m["id"]) or (self.sources.get("last-heard", 60.0, self._last_heard, wait=0.3) if holds else None)
                names = {lang: _join((self.called(a, lang) for a in apps), "y" if lang == "es" else "and") for lang in ("es", "en")}
                when = since_when(since, now)
                m["lost"] = {"since": since}
                out.append({"k": "machine", "app": m["id"], "apps": apps, "since": since, "n": 0, "callers": [], "ids": [], "away": True, "e": str(health.get("error") or "")[:200] if holds else "", "at": m["name"],
                            "short": {"es": "No responde", "en": "Not answering"},
                            "detail": {"es": f"No responde{when['es']}" + (f". Allí {'están' if len(apps) > 1 else 'está'} {names['es']}" if apps else ""),
                                       "en": f"Not answering{when['en']}" + (f". {names['en']} {'live' if len(apps) > 1 else 'lives'} there" if apps else "")},
                            "text": {"es": f"{m['name']} no responde{when['es']}" + (f". Allí {'están' if len(apps) > 1 else 'está'} {names['es']}" if apps else ""),
                                     "en": f"{m['name']} is not answering{when['en']}" + (f". {names['en']} {'live' if len(apps) > 1 else 'lives'} there" if apps else "")}})
        return out

    def attention(self) -> list[dict[str, Any]]:
        """For the one list of what is wrong now (:mod:`today_home`): the machines that do not answer and what went with them."""
        rows = self.sources.get("apps", 3.0, self._apps, wait=1.0, default={}) or {}
        up = str((rows.get("prometheus") or {}).get("state")) in UP
        sparks = (self.sources.get("sparks", 12.0, self._sparks, wait=1.0, default={}) or {}) if up else {}
        return [{"kind": "machine", "code": "machine_silent", "app": None, "name": t["at"], "text": t.get("detail") or t["text"],
                 "reason_text": {"es": t["e"], "en": t["e"]} if t.get("e") else None, "href": "#map"}
                for t in self._not_answering(self._machines({}, sparks, rows), rows)]

    def _last_heard(self) -> Optional[float]:
        """The last sign of life of what runs away from this PC, for a Hub that started when it was already silent."""
        said = [e["ts"] for app in ("faustus", "hermes", "tantalus", "prometheus") for e in self.hub.events.query(source=app, limit=1)]
        return max(said) if said else None

    # -- what waits, what is on its way, what is wrong -------------------------------------------------------------------------------------
    def _waiting(self, listed: dict[str, Any]) -> list[dict[str, Any]]:
        """What waits for a decision, from the one list of the Hub (``GET /api/waiting``), with the window it belongs to."""
        out = []
        for w in listed.get("waiting") or []:
            uri, title = w.get("uri") or "", w.get("title") or ""
            app = str(w.get("app") or app_of(uri) or "")
            told = isinstance(title, dict)
            out.append({"k": str(w.get("kind") or ""), "id": str(w.get("id") or uri), "app": self.home(app)[0] or (app if app in OUTSIDE else ""), "x": str(title.get("es") or title.get("en") or "") if told else str(title),
                        **({"xl": title} if told else {}), "kind": w.get("kind_name") or {}, "sub": w.get("text") or {}, "u": uri or None, "t": w.get("at") or None, "until": w.get("expires"), "img": w.get("image"),
                        "open": w.get("open") or uri or None, "do": [{k: a[k] for k in ("id", "label", "ask") if a.get(k)} for a in w.get("actions") or [] if isinstance(a, dict) and a.get("id")][:4]})
        return out[:60]

    def _trouble(self, rows: dict[str, Any], held: list[dict[str, Any]], jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        by_app: dict[str, dict[str, Any]] = {}
        for h in held:
            window, module = self.home(h.get("app") or "")
            row = by_app.setdefault(window or str(h.get("app")), {"k": "held", "app": window or h.get("app"), "n": 0, "callers": [], "since": h.get("since"), "ids": [], "away": False, "e": h.get("error")})
            row["n"] += int(h.get("avoided") or 0) + int(h.get("failures") or 0)
            row["callers"] += [self._place(c) for c in h.get("callers") or []]
            row["since"] = min(row["since"] or 1e12, h.get("since") or 1e12)
            row["ids"].append(h.get("id"))
            row["away"] = row["away"] or h.get("kind") == "app"
            if module:
                row["via"] = module
            row["tool"] = h.get("tool") or row.get("tool")
        recent: dict[tuple[str, str], list[int]] = {}
        since = self._now() - 600
        for m in list(self._recent):
            if m["k"] == "call" and m["t"] >= since:
                pair = recent.setdefault((m["a"], m["b"]), [0, 0])
                pair[0] += m["n"]
                pair[1] += 0 if m["ok"] else m["n"]
        for (a, b), (n, bad) in recent.items():
            if bad >= 3 and bad >= n * 0.5 and b not in by_app:
                state = str((rows.get(b) or {}).get("state") or "")
                last = next((m for m in reversed(self._recent) if m["k"] == "call" and m["b"] == b and not m["ok"]), {})
                by_app[b] = {"k": "failing", "app": b, "n": bad, "callers": [a], "since": last.get("t"), "ids": [], "away": state not in UP, "e": last.get("e"), "tool": last.get("w")}
        for row in by_app.values():
            row["callers"] = list(dict.fromkeys(row["callers"]))[:6]
            row["text"] = self._trouble_text(row)
            out.append(row)
        facet = self.hub.facet("worktrack")
        busy = {j["app"] for j in jobs}
        for j in (facet.recent(30, failed_only=True) if facet is not None else []):
            window = self.home(j["app"])[0]
            if window and self._now() - (j.get("finished_ts") or 0) < 6 * 3600 and j["app"] not in busy and not any(t.get("job") == j["title"] for t in out):
                out.append({"k": "job", "app": window, "job": j["title"], "since": j.get("finished_ts"), "e": j.get("error"), "url": j.get("url") or "", "id": j["key"],
                            "text": {"es": f"Falló «{j['title']}»", "en": f"“{j['title']}” failed"}})
        out.sort(key=lambda t: -(t.get("n") or 0))
        return out[:20]

    def _trouble_text(self, row: dict[str, Any]) -> dict[str, str]:
        who = {lang: _join((self.called(c, lang) for c in row["callers"]), "y" if lang == "es" else "and") for lang in ("es", "en")}
        n = row["n"]
        if row["away"]:
            return {"es": f"Cerrada: {who['es']} la {'ha' if len(row['callers']) < 2 else 'han'} llamado {_count(n, 'es')} {'vez' if n == 1 else 'veces'}",
                    "en": f"Closed: {who['en']} called it {_count(n, 'en')} time{'' if n == 1 else 's'}"}
        if missing_tool(row.get("e")):
            return {"es": f"{who['es'][:1].upper() + who['es'][1:]} le {'pide' if len(row['callers']) < 2 else 'piden'} algo que esta versión no sabe hacer", "en": f"{who['en'][:1].upper() + who['en'][1:]} {'asks' if len(row['callers']) < 2 else 'ask'} for something this version cannot do"}
        return {"es": f"Falla lo que le pide {who['es']}, {_count(n, 'es')} {'vez' if n == 1 else 'veces'}", "en": f"What {who['en']} asks fails, {_count(n, 'en')} time{'' if n == 1 else 's'}"}

    def called(self, place: str, lang: str) -> str:
        """A place inside a sentence: «Hermes», «el Hub», «ti»."""
        fixed = _PLACES.get(place)
        if fixed:
            return fixed[0 if lang == "es" else 1]
        app = self._registry()[1].get(place)
        return short_name(place, getattr(app, "name", ""))

    def _on_the_way(self, errands: list[dict[str, Any]], orders: list[dict[str, Any]], jobs: list[dict[str, Any]], lease: dict[str, Any], rows: dict[str, Any], turns: list[dict[str, Any]],
                    serving: dict[str, Any], listed: set[str]) -> list[dict[str, Any]]:
        """What was asked for and is not here yet, with the reason when it is stuck."""
        out = []
        now = self._now()
        for c in errands:
            if c.get("by") == "orders" or any(c["id"] in ident for ident in listed):        # its order says it, or it waits for the person and is already among those
                continue
            steps = c.get("steps") or []
            step = next((s for s in steps if s.get("state") != "done"), steps[-1] if steps else {})
            window = self.home(step.get("app") or "")[0]
            path = [self.home(app_of((c.get("from") or {}).get("uri")))[0] or "you", *(self.home(s["app"])[0] for s in steps)]
            result = c.get("result") or {}
            row = {"k": "made", "id": c["id"], "x": c.get("title") or "", "state": c.get("state"), "app": window, "p": round(c.get("done", 0) / max(1, c.get("total", 1)), 3),
                   "path": [p for i, p in enumerate(path) if p and (i == 0 or p != path[i - 1])], "since": _epoch(c.get("created")), "t": _epoch(c.get("updated")),
                   "u": result.get("uri") or (c.get("from") or {}).get("uri"), "from": (c.get("from") or {}).get("uri"), "open": result.get("open")}
            row["why"] = self._why_errand(c, step, window, rows, lease, serving, now)
            if c.get("state") in ("failed", "needs_confirm"):
                row["do"] = ["retry"]
            out.append(row)
        for o in orders:
            pieces = sorted(o["pieces"], key=lambda p: p.get("level") or 0)
            making = [p for p in pieces if p["state"] == "making"]
            runs = [r for r in (o["runs"].get(p["id"]) for p in making) if r]
            held = next((c for c in errands if c["id"] in runs and c.get("state") in ("running", "waiting")), None)
            path = [self.home(s["app"])[0] for p in pieces for s in p["steps"]]
            step = next((s for s in (held or {}).get("steps") or [] if s.get("state") != "done"), None)
            window = self.home((step or (making[0]["steps"] or [{}])[-1] if making else {}).get("app") or "")[0]
            row = {"k": "order", "id": o["id"], "x": o["title"], "state": "paused" if o["state"] == "paused" else "running" if making else "queued", "app": window or "hub",
                   "p": round((o["made"] + sum((p.get("progress") or {}).get("part") or 0 for p in making)) / max(1, o["total"]), 3),
                   "path": ["you", *(p for i, p in enumerate(path) if p and (i == 0 or p != path[i - 1]))], "since": o["created"], "t": o["updated"], "open": f"/#orders/{o['id']}"}
            row["why"] = self._why_order(o, making, self._why_errand(held, step, window, rows, lease, serving, now) if held and step else None)
            out.append(row)
        for j in jobs:
            window = self.home(j["app"])[0]
            row = {"k": "job", "id": j["key"], "x": j["title"], "state": j["status"], "app": window, "p": j.get("progress"), "path": [window] if window else [], "since": j.get("started_ts") or j.get("queued_ts"),
                   "t": j.get("updated_ts"), "open": j.get("url") or None, "eta": j.get("eta_s")}
            row["why"] = self._why_job(j, lease, now)
            out.append(row)
        held_up: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for t in sorted(turns, key=lambda t: t.get("position") or 0):
            row = {"k": "turn", "id": t["id"], "x": t.get("x") or "", "state": t.get("state"), "app": "faustus", "p": None, "path": [t["who"], "faustus", "model"], "since": t["since"], "t": t["since"], "do": ["stop"]}
            if t.get("position"):
                same = held_up.setdefault((t["who"], row["x"]), [])
                same.append(row)
                if len(same) > 1:          # the same errand many times in the queue is one line, and each is in the window of the model
                    same[0].update(why=self._why_queued(t["who"], len(same), same[0]["place"]), do=[])
                    continue
                out.append({**row, "why": self._why_queued(t["who"], 1, t["position"]), "place": t["position"]})
                same[0] = out[-1]
            elif t["who"] == "you":
                out.append({**row, "why": {"es": "Faustus está en ello", "en": "Faustus is on it"}})
        rank = {"failed": 0, "running": 1, "queued": 2, "waiting": 2, "paused": 2, "done": 3}
        out.sort(key=lambda r: (rank.get(str(r["state"]), 2), r.get("place") or 0, -(r.get("t") or 0)))
        seen: set[tuple[str, str]] = set()
        kept = []
        for r in out:               # the same thing made again and again is one line
            r["x"] = plain_title(r["x"])
            key = (r["app"], r["x"])
            if r["state"] == "done" and key in seen:
                continue
            seen.add(key)
            kept.append(r)
        return kept[:30]

    def _why_queued(self, who: str, many: int, ahead: int) -> dict[str, str]:
        es, en = ("", "") if who == "you" else (f" para {self.called(who, 'es')}", f" for {self.called(who, 'en')}")
        return {"es": f"{f'{many} en cola' if many > 1 else 'En cola'}{es}: {ahead} por delante", "en": f"{f'{many} queued' if many > 1 else 'Queued'}{en}: {ahead} ahead"}

    @staticmethod
    def _why_order(order: dict[str, Any], making: list[dict[str, Any]], held: Optional[dict[str, str]]) -> dict[str, str]:
        """«Dibuja al personaje, 40 s. 1 de 3 hechas, quedan 4 min»."""
        made, total, left = order["made"], order["total"], ago(order["left_s"]) if order.get("left_s") else None
        out = {}
        for lang in ("es", "en"):
            es = lang == "es"
            count = "" if total < 2 else f"{made} de {total} hecha{'s' if made != 1 else ''}" if es else f"{made} of {total} made"
            if order["state"] == "paused":
                out[lang] = ("En pausa" if es else "Paused") + (f". {count}" if count else "")
                continue
            now = (held or {}).get(lang) or (((making[0].get("progress") or {}).get("step") or {}).get(lang) if making else "") or ("Espera su turno" if es else "Waits for its turn")
            rest = ", ".join(t for t in (count, (f"quedan {left['es']}" if es else f"{left['en']} left") if left and making else "") if t)
            out[lang] = now + (f". {rest[:1].upper()}{rest[1:]}" if rest else "")
        return out

    def _why_errand(self, c: dict[str, Any], step: dict[str, Any], window: str, rows: dict[str, Any], lease: dict[str, Any], serving: dict[str, Any], now: float) -> dict[str, str]:
        name = {lang: self.called(window, lang) if window else "" for lang in ("es", "en")}
        what = step.get("does") or {}
        if c.get("state") == "done":
            return {"es": f"Hecho en {name['es']}", "en": f"Done in {name['en']}"}
        if c.get("state") in ("needs_input", "needs_confirm"):
            asks = [a.get("label") or {} for a in c.get("asks") or []]
            return ({"es": "Falta: " + _join((a.get("es", "") for a in asks), "y"), "en": "Missing: " + _join((a.get("en", "") for a in asks), "and")} if asks
                    else {"es": "Se perdió la respuesta y no se sabe si se hizo", "en": "The answer was lost and nobody knows whether it was done"})
        if c.get("state") == "failed":
            error = str(c.get("error") or step.get("error") or "").strip()
            known = self._read_error(error, window)
            return {lang: known[lang] if known else f"{name[lang]}: {error[:160] or ('no pudo hacerlo' if lang == 'es' else 'could not do it')}" for lang in ("es", "en")}
        state = str((rows.get(window) or {}).get("state") or "")
        since = _epoch(step.get("started")) or _epoch(c.get("updated")) or now
        if state == "starting" or (state not in UP and state not in ("", "unknown")):
            return {"es": f"{name['es']} se está encendiendo", "en": f"{name['en']} is starting"}
        if "model" in (step.get("needs") or []) and serving.get("endpoints") is not None and not any(e.get("ok") for e in serving.get("endpoints") or []):
            return {"es": "El modelo está apagado: sigue cuando se encienda", "en": "The model is off: it goes on when it is back"}
        passed = ago(now - since) if now - since >= 3 else {"es": "", "en": ""}
        return {lang: ", ".join(t for t in (what.get(lang) or ("En ello" if lang == "es" else "On it"), passed[lang]) if t) for lang in ("es", "en")}

    @staticmethod
    def _read_error(error: str, window: str) -> Optional[dict[str, str]]:
        low = error.lower()
        if any(word in low for word in ("refused", "unreachable", "not reachable", "not running", "10061", "app_away", "is closed")):
            return {"es": "La app estaba cerrada", "en": "The app was closed"}
        if "timed out" in low or "timeout" in low:
            return {"es": "Tardó demasiado en contestar", "en": "It took too long to answer"}
        if "no llm" in low or "no model" in low or "model is off" in low:
            return {"es": "No había modelo encendido", "en": "No model was on"}
        return None

    def _why_job(self, job: dict[str, Any], lease: dict[str, Any], now: float) -> dict[str, str]:
        if job["status"] == "queued":
            waiting = next((q for q in lease.get("queue") or [] if self.home(q.get("owner") or "")[0] == self.home(job["app"])[0]), None)
            holders = [self.home(l.get("owner") or "")[0] for l in lease.get("leases") or []]
            if waiting and holders:
                return {lang: (f"Espera la gráfica: la usa {_join((self.called(h, lang) for h in holders if h), 'y')}" if lang == "es"
                               else f"Waits for the GPU: {_join((self.called(h, lang) for h in holders if h), 'and')} holds it") for lang in ("es", "en")}
            return {"es": "En cola", "en": "Queued"}
        if job["status"] == "paused":
            return {"es": f"Parado: {job.get('error') or 'espera algo'}", "en": f"Paused: {job.get('error') or 'waiting'}"}
        passed = ago(now - float(job.get("started_ts") or job.get("queued_ts") or now))
        left = ago(job["eta_s"]) if job.get("eta_s") else None
        return {"es": f"{passed['es']}" + (f", quedan {left['es']}" if left else ""), "en": f"{passed['en']}" + (f", {left['en']} left" if left else "")}

    def _works_for(self, who: Iterable[str], lang: str) -> str:
        """«te atiende», «atiende a Hermes», «os atiende a ti y a Hermes»."""
        es = lang == "es"
        names = [("ti" if es else "you") if w == "you" else self.called(w, lang) for w in sorted(dict.fromkeys(who), key=lambda w: w != "you")]
        if es and names == ["ti"]:
            return "te atiende"
        if not es:
            return "working for " + _join(names, "and")
        return ("os " if "ti" in names else "") + ("atiende " + _join(("a " + n for n in names), "y")).replace("a el ", "al ")

    def _last_done(self) -> Optional[dict[str, Any]]:
        return next((m for m in reversed(self._recent) if m["k"] in ("made", "thing", "job", "turn") and m["ok"]), None)

    # -- in words -----------------------------------------------------------------------------------------------------------------------------
    def say(self, shot: dict[str, Any], *, clock: bool = True) -> dict[str, str]:
        """Two or three plain sentences: what is going on, what is wrong and what waits. Without ``clock``, nothing in them changes by itself."""
        out = {}
        for lang in ("es", "en"):
            es, parts = lang == "es", []
            who = [t["who"] for t in shot["turns"] if t.get("state") != "queued"]
            if who:
                parts.append(("Faustus " if es else "Faustus is ") + self._works_for(who, lang))
            elif shot["turns"]:
                n = len(shot["turns"])
                parts.append(f"{n} {'conversaciones esperan' if n > 1 else 'conversación espera'} a Faustus" if es else f"{n} conversation{'s wait' if n > 1 else ' waits'} for Faustus")
            busy, holding = [], []
            for app_id, p in shot["places"].items():
                if app_id in ("faustus", "hub"):
                    continue
                found = next((w for w in p["work"] if w["k"] in ("step", "job", "gpu", "call") and w.get("state") != "queued"), None)
                if found and found["k"] == "gpu":
                    holding.append(p["name"])
                elif found:
                    text = (found.get("text") or {}).get(lang) or ""
                    if found["k"] in ("job", "step") and found.get("x"):
                        busy.append(f"{p['name']} está con «{_clip(found['x'])}»" if es else f"{p['name']} is on “{_clip(found['x'])}”")
                    else:
                        busy.append(f"{p['name']} {text[:1].lower() + text[1:] or ('trabaja' if es else 'is at work')}")
            if busy:
                more = len(busy) - 2
                parts.append(", ".join(busy[:2]) + (f" y {more} más trabaja{'n' if more > 1 else ''}" if es else f" and {more} more at work") if more > 0 else _join(busy, "y" if es else "and"))
            if holding:                     # a model kept on the GPU, ready: that is not working
                one, those = len(holding) == 1, _join(holding[:3], "y" if es else "and") if len(holding) <= 3 else f"{len(holding)} apps"
                parts.append(f"{those} {'tiene' if one else 'tienen'} la gráfica ocupada" if es else f"{those} {'has' if one else 'have'} the GPU taken")
            order = next((w for w in shot["way"] if w["k"] == "order" and w["state"] in ("running", "queued")), None)
            if order and not busy:          # between one piece and the next no app is working, and it is not over
                parts.append(f"En marcha la orden «{_clip(order['x'])}»" if es else f"The order “{_clip(order['x'])}” is under way")
            if shot["agents"]:
                n, one = len({a["id"] for a in shot["agents"]}), shot["agents"][0]
                if len(shot["agents"]) == 1 and one["title"]:
                    where = self.called(one["app"], lang) if one["app"] else ""
                    parts.append(f"{one['name']} está con «{_clip(one['title'])}»" + (f" en {where}" if where else "") if es else f"{one['name']} is on “{_clip(one['title'])}”" + (f" in {where}" if where else ""))
                else:
                    parts.append((f"{n} agente{'s' if n > 1 else ''} en el Ágora" if es else f"{n} agent{'s' if n > 1 else ''} in the Agora"))
            lost = [t for t in shot["trouble"] if t["k"] == "machine"]
            parts[:0] = [t["text"][lang] for t in lost]
            wrong = next((t for t in shot["trouble"] if t["k"] in ("held", "failing")), None)
            if wrong and not lost:
                name = self.called(wrong["app"], lang)
                parts.append((f"{name} está cerrada y la siguen llamando" if wrong["away"] else f"{name} falla") if es else (f"{name} is closed and still being called" if wrong["away"] else f"{name} is failing"))
            if not parts:
                last = self._last_done() if clock else None
                quiet = ago(self._now() - last["t"])[lang] if last and self._now() - last["t"] >= 60 else ""
                parts.append(("Todo en calma" + (f" desde hace {quiet}" if quiet else "")) if es else ("All quiet" + (f" for {quiet}" if quiet else "")))
            n = len(shot["waiting"])
            if n:
                parts.append((f"{n} cosa{'s' if n > 1 else ''} te espera{'n' if n > 1 else ''}" if es else f"{n} thing{'s' if n > 1 else ''} wait{'' if n > 1 else 's'} for you"))
            out[lang] = ". ".join(p[:1].upper() + p[1:] for p in parts) + "."
        return out

    # -- one app, one question ------------------------------------------------------------------------------------------------------------
    def app(self, app_id: str) -> dict[str, Any]:
        """Who asks this app for what, how it goes, and its errors, over the last day."""
        window = self.home(app_id)[0] or (app_id if app_id in OUTSIDE else "")
        if not window:
            return {"ok": False, "status": 404, "error": "no such window"}
        now = self._now()
        modules = {m for m, (w, _own) in self._registry()[0].items() if w == window}
        tools: dict[tuple[str, str, str], dict[str, Any]] = {}
        for event in self.hub.events.query(type="hub.call", since_ts=now - 86400, limit=2000):
            d = event["data"]
            incoming = d.get("app") in modules
            if not incoming and str(d.get("caller") or "") not in modules:
                continue
            other = self._place(d.get("caller")) if incoming else self.home(d.get("app") or "")[0]
            row = tools.setdefault(("in" if incoming else "out", other, str(d.get("tool") or "")), {"n": 0, "bad": 0, "ms": 0, "last": 0.0, "e": ""})
            row["n"] += 1
            row["ms"] += int(d.get("ms") or 0)
            row["last"] = max(row["last"], event["ts"])
            if d.get("ok") is False:
                row["bad"] += 1
                row["e"] = row["e"] or str(d.get("error") or "")[:200]
        listed = [{"way": way, "with": other, "tool": tool, "text": does(tool), "n": r["n"], "bad": r["bad"], "ms": round(r["ms"] / r["n"]), "last": r["last"], **({"e": r["e"], "why": self._read_error(r["e"], other) or {"es": r["e"], "en": r["e"]}} if r["e"] else {})}
                  for (way, other, tool), r in tools.items()]
        listed.sort(key=lambda r: -r["last"])
        facet = self.hub.facet("worktrack")
        jobs = [{k: j.get(k) for k in ("key", "title", "status", "progress", "finished_ts", "started_ts", "error", "url", "elapsed_s")} for m in sorted(modules)
                for j in (facet.recent(8, m) if facet is not None else [])]
        return {"ok": True, "app": window, "calls": listed[:60], "totals": self.past.totals(now - 86400, now, place=window), "jobs": jobs[:12],
                "held": [h for h in self._held_calls() if h.get("app") in modules], "modules": sorted(modules - {window})}

    def why(self, *, id_: str = "", uri: str = "", app: str = "") -> dict[str, Any]:
        """Why something has not come out: the errand (by its id or some words of its name), the thing or the app asked about."""
        shot = self.snapshot()
        words = _plain(id_)

        def named(row: dict[str, Any]) -> bool:
            return bool(id_) and (row.get("id") == id_ or len(words) > 2 and words in _plain(row.get("x") or row.get("job")))
        found = [r for r in shot["way"] if named(r) or (uri and uri in (r.get("u"), r.get("from"))) or (app and app in r["path"])]
        waits = [w for w in shot["waiting"] if named(w) or (uri and w.get("u") == uri) or (app and w.get("app") == app)]
        wrong = [t for t in shot["trouble"] if named(t) or app and t.get("app") == app or any(t.get("app") in r["path"] for r in found)]
        lines = {lang: [f"{r['x']}: {r['why'][lang]}" for r in found] + [f"{w['x']}: {(w.get('sub') or {}).get(lang, '')}" for w in waits] + [t["text"][lang] for t in wrong] for lang in ("es", "en")}
        if not any(lines.values()):
            lines = {"es": ["Nada suyo está en marcha, parado ni pendiente de ti."], "en": ["Nothing of it is under way, stopped or waiting for you."]}
        return {"ok": True, "way": found, "waiting": waits, "trouble": wrong, "text": {lang: "\n".join(v) for lang, v in lines.items()}}

    def moves(self, since: float, until: float) -> list[dict[str, Any]]:
        """The moves of a short stretch one by one, as far as the bus still has their rows."""
        dedupe, out = Dedupe(), []
        for event in self.hub.events.query(since_ts=since, until_ts=until, limit=2000)[::-1]:
            out += [m for m in moves_of(event, self.home) if m.get("st") != "start" and dedupe.fresh(m)]
        return out

    def around(self, at: float, span: float = 600.0) -> dict[str, Any]:
        """What was going on around a moment of the past."""
        day = self.past.day(at - span, at + span / 4, 60)
        pairs: dict[tuple[str, str, str], list[int]] = {}
        for _bin, k, a, b, n, _s, bad, tok in day["rows"]:
            row = pairs.setdefault((day["kinds"][k], day["places"][a], day["places"][b]), [0, 0, 0])
            row[0] += n
            row[1] += bad
            row[2] += tok
        listed = [{"k": k, "a": a, "b": b, "n": n, "bad": bad, **({"tok": tok} if tok else {})} for (k, a, b), (n, bad, tok) in sorted(pairs.items(), key=lambda p: -p[1][0])]
        return {"ok": True, "at": at, "span": span, "moves": listed[:60], "marks": day["marks"][-60:], "open": sorted(app for app, state in day["open"].items() if state == "on")}

    def now(self) -> dict[str, Any]:
        """Six to twelve large facts, without clocks or counters that change by themselves."""
        shot = self.snapshot()
        working = []
        for app_id, p in shot["places"].items():
            for w in p["work"]:
                if w["k"] in ("job", "step", "gpu", "call") and w.get("state") != "queued":
                    text = {lang: str(w.get("x") or (w.get("text") or {}).get(lang) or "") for lang in ("es", "en")}
                    working.append({"app": app_id, "name": p["name"], "text": text, **({"p": round(w["p"], 1)} if w.get("p") is not None else {})})
                    break
        lit = [app_id for app_id, p in shot["places"].items() if any(w["k"] != "agent" for w in p["work"])]
        use = shot["model"]["use"]["hour"]
        total = sum(u["tok"] or u["n"] for u in use) or 1
        last = None if working or shot["turns"] else self._last_done()
        return {"ok": True, "say": self.say(shot, clock=False), "last": {"t": round(last["t"]), "x": last.get("x") or ""} if last else None, "working": working[:6], "lit": sorted(set(lit) | {f["b"] for f in shot["flows"] if f["b"] in shot["places"]}),
                "floors": [[[a for a in wing["apps"]] for wing in floor] for floor in shot["floors"]], "names": {a: p["name"] for a, p in shot["places"].items()},
                "down": sorted(a for a, p in shot["places"].items() if p["state"] not in UP), "wrong": [{"app": t["app"], **({"name": t["at"]} if t.get("at") else {}), "text": t.get("detail") or t["text"]} for t in shot["trouble"][:3]]
                + [{"app": a, "name": t["at"], "text": t.get("short") or t["text"]} for t in shot["trouble"] if t["k"] == "machine" for a in t["apps"]],
                "machines": [{"id": m["id"], "on": bool(m["on"]), "lost": bool(m.get("lost")), "busy": (m.get("util") or 0) > 25} for m in shot["machines"]],
                "model": {"name": shot["model"]["name"], "state": shot["model"]["state"], "who": [{"who": u["who"], "name": {lang: self.called(u["who"], lang) for lang in ("es", "en")}, "share": round((u["tok"] or u["n"]) / total, 1)} for u in use[:4]],
                          "now": sorted({t["who"] for t in shot["turns"]}), "for": {lang: self._works_for([t["who"] for t in shot["turns"]], lang) for lang in ("es", "en")}},
                "waiting": [{"app": w.get("app"), "x": w.get("xl") or w["x"], "sub": w.get("sub") or {}} for w in shot["waiting"][:4]], "waits": len(shot["waiting"]),
                "way": [{"x": r["x"], "state": r["state"], "app": r["app"]} for r in shot["way"][:4]], "agents": len({a["id"] for a in shot["agents"]})}

    def stop_run(self, session: str) -> dict[str, Any]:
        if not _SESSION.fullmatch(session or ""):
            return {"ok": False, "status": 400, "error": "session is required"}
        run = str(((self._faustus_runs() or {}).get("runs") or {}).get(session) or "")          # which turn, so a later one is never stopped by mistake
        status, body = self._faustus("POST", "/api/chat/stop/" + quote(session, safe=""), {}, run=run)
        if status == 200 and body.get("stopped"):
            with self._lock:
                self._runs.pop(session, None)
                self._closed_at[session] = self._now()
            self.sources.stale("faustus")
            return {"ok": True, "stopped": True}
        return {"ok": False, "status": 409 if status == 200 else 503, "error": str(body.get("reason") or body.get("detail") or body.get("error") or "Faustus no contesta / Faustus does not answer")[:200]}

    # -- routes ----------------------------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path != "/api/map" and not req.path.startswith("/api/map/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        rest = req.path[len("/api/map"):]
        if rest == "":
            return self.snapshot()
        if rest == "/now":
            return self.now()
        if rest == "/app":
            return self.app(str(req.q("id") or ""))
        if rest == "/why":
            return self.why(id_=str(req.q("id") or ""), uri=str(req.q("uri") or ""), app=str(req.q("app") or ""))
        if rest in ("/day", "/at", "/moves"):
            now = self._now()
            try:
                if rest == "/at":
                    return self.around(float(req.q("t") or now), min(7200.0, float(req.q("span") or 600)))
                until = min(now, float(req.q("until") or now))
                since = max(until - 60 * 86400, float(req.q("since") or until - 86400))
                step = int(float(req.q("step") or max(60, (until - since) / 1440)))
                if rest == "/moves":
                    return {"ok": True, "moves": self.moves(max(since, until - 6 * 3600), until)}
            except ValueError:
                return {"ok": False, "status": 400, "error": "since, until and step are numbers (seconds)"}
            return {"ok": True, "first": self.past.first(), **self.past.day(since, until, step)}
        return {"ok": False, "status": 404, "error": "no such page of the map"}

    def post(self, req: Request) -> Optional[Any]:
        if req.path != "/api/map/stop-run":
            return None
        return deny_unless_hub(req) or self.stop_run(str((req.body or {}).get("session") or ""))

    # -- tools -----------------------------------------------------------------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [{
            "name": "hub_map",
            "description": "What the whole family is doing right now, and why something has not come out. Keywords: qué está haciendo todo, quién usa el modelo, por qué no ha salido, mapa.\n"
                           "Without arguments: which apps are working and on what, who is using the model and its share of the last hour, agents at work, what waits for the person and what is failing. "
                           "`about` asks about one app id, a hoard:// address, or an errand by its id or its title: what it is doing, why it is stuck and what to do. `at` (epoch seconds or ISO date) tells what was going on then.",
            "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
                "about": {"type": "string", "description": "App id, hoard:// address, errand id or some words of its title."},
                "at": {"type": "string", "description": "A moment of the past: ISO date or epoch seconds."},
                "minutes": {"type": "integer", "minimum": 1, "maximum": 1440, "default": 10, "description": "With `at`, how many minutes before it."}}},
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        }]

    def handlers(self) -> dict[str, Any]:
        def hub_map(args: dict[str, Any]) -> dict[str, Any]:
            at = str(args.get("at") or "").strip()
            if at:
                moment = _moment(at)
                if not moment:
                    return {"ok": False, "error": "at must be an ISO date or epoch seconds"}
                return self.around(moment, 60.0 * max(1, min(1440, int(args.get("minutes") or 10))))
            about = str(args.get("about") or "").strip()
            if about:
                window = "" if about.startswith("hoard://") else self.home(about)[0]
                found = self.why(uri=about) if about.startswith("hoard://") else self.why(app=window) if window else self.why(id_=about)
                if window:
                    detail = self.app(window)
                    found.update({"work": self.snapshot()["places"].get(window, {}).get("work"), "calls": detail.get("calls", [])[:15], "held": detail.get("held")})
                if about.startswith("hoard://"):
                    found["came_from"] = self._route("/api/materials/lineage", uri=about)
                return found
            shot = self.snapshot()
            busy = {a: p["work"] for a, p in shot["places"].items() if p["work"]}
            return {"ok": True, "say": shot["say"], "working": busy, "model": shot["model"], "turns": shot["turns"], "agents": shot["agents"][:20], "waiting": shot["waiting"][:20], "on_the_way": shot["way"][:20],
                    "trouble": shot["trouble"][:10], "machines": shot["machines"]}
        return {"hub_map": hub_map}


def _moment(text: str) -> Optional[float]:
    """A moment as somebody would write it: epoch seconds, or a date, in the time of this computer unless it says otherwise."""
    if re.fullmatch(r"\d{9,11}(\.\d+)?", text):
        return float(text)
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _epoch(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = fm.iso(value) if value else None
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


__all__ = ["LiveMapFacet", "short_name", "does", "ago"]
