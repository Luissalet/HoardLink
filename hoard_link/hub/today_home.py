"""The Hub's front page, «Hoy» (facet ``today_home``): what happened and where to carry on, in one read.

``GET /api/today/home[?fresh=1][&period=24h|7d]`` and the read-only tool ``hub_today_home {fresh?, period?}`` answer
six blocks, composed in parallel. Each block has its own short deadline and fails alone (``state: "unavailable"`` with
a ``reason``): a slow or broken source never takes the page down. The whole answer is cached for a few seconds (per
period) and concurrent callers share one build.
Pass ``block=<name>`` to fetch one card independently.

**The memory panel's report never holds the page.** That report reads every running app (a few seconds; longer just
after the Hub starts, while apps come up), and two blocks used to wait for it whole and answer ``timeout``. Now the
report is read in the background (once shortly after the Hub starts, then whenever a page asks and it is older than
the cache), a block waits for it :data:`KNOWLEDGE_WAIT_S` at most, the last report still counts for
:data:`KNOWLEDGE_KEEP_S` while a new one is read, «attention» answers with its other sources meanwhile
(``partial: {memory: "warming"}``) and «freshness» reads the memory's own section alone.

* ``attention``: the warnings of the central memory panel (:mod:`knowledge_status`), the apps the last restore could
  not bring back (:mod:`app_restore`) and the apps of the keep-alive list that are down now (:mod:`keepalive`, read
  from the Hub's cached snapshot: nothing is probed here).
* ``memory``: the newest items recorded in the central memory, grouped by app (title, kind, when), each already
  resolved with «Abrir por URI» (:func:`open_uri.resolve`; ``open.memory_page`` when its app has no exact place for
  it). It asks the listing tool ``mopple_recent`` (``{limit, order_by: "recorded_from", since: <period>, group_by:
  "app"}``): the groups and their counts are the memory's own, for the whole window (``period``: the last 24 hours or
  7 days), each item says whether it is ``new`` or ``changed``, and ``kinds`` counts the window by type. While the
  central memory does not offer the tool, the block says so (``state: "unsupported"``, ``reason: "no_listing"``) and
  the Hub does not ask again for ten minutes.
* ``freshness``: per refresh source of the central memory, its last good refresh and whether it is late (the memory
  panel's short read of the memory's own section), and per app its newest item in the memory and whether its imports
  are behind (``apps``, from ``mopple_recent {limit: 0, counts: false, freshness: true}``).
* ``resume``: the items opened lately through ``POST /api/open`` (palette, this page) and the apps opened lately
  through the Hub, from a small bounded record in the Hub's data folder (``today_home.json``: URI, passage locator,
  title, app and time). ``POST /api/today/home/history/clear`` empties it and the setting
  ``POST /api/today/home/settings {history: false}`` stops recording (and empties it). Pins are explicit
  shortcuts kept independently of that history.
* ``apps``: running / stopped / on another machine, with the most used apps first as shortcuts.
* ``activity``: the family event bus of the last 24 hours as counts of event types per app (never the event data).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from typing import Any, Callable, Optional

from .. import trace
from .disks import size_text
from .events import INTERNAL_TYPES
from .facets import Facet, Request
from .knowledge_status import absorbed_host
from .live_map_moves import SILENT
from .open_uri import RUNNING as OPEN_RUNNING
from .open_uri import URI_RE, parse_uri, resolve
from .ops_watch import OpsWatch

logger = logging.getLogger("hoard_hub.today_home")

ROUTE = "/api/today/home"
TOOL_NAME = "hub_today_home"
RETURN_ROUTE = "/api/today/return"
RETURN_TOOL = "hub_return_point"
FILE_NAME = "today_home.json"
MEMORY_APP = "mopple"
RECENT_TOOL = "mopple_recent"
CACHE_TTL_S = 5.0
#: Every block must answer within this many seconds of the start of the build.
BLOCK_DEADLINE_S = 4.5
MEMORY_TIMEOUT_S = 3.0
UNSUPPORTED_MEMO_S = 600.0
MEMORY_LIMIT = 40
MEMORY_PER_APP = 4
MEMORY_GROUPS = 8
MEMORY_KINDS = 6
#: The windows the memory block can show («últimas 24 h», «últimos 7 días»); the first is the default.
PERIODS = ("24h", "7d")
BLOCKS = ("attention", "memory", "freshness", "resume", "apps", "activity")
#: How long the blocks wait for the memory panel's report before answering with what they have, and for how long
#: the last report still counts while a new one is being read.
KNOWLEDGE_WAIT_S = 3.5
KNOWLEDGE_KEEP_S = 120.0
#: A Hub that runs its scheduler reads the report once, this long after it starts, so the first page finds it ready.
WARM_DELAY_S = 4.0
#: How long a card keeps its last good answer to show (marked as old) while its source is slow or down.
LAST_GOOD_KEEP_S = 24 * 3600.0
HISTORY_KEEP = 50
HISTORY_SHOWN = 10
SAVED_SEARCHES_SHOWN = 5
APPS_KEEP = 40
SHORTCUTS = 8
ACTIVITY_WINDOW_S = 24 * 3600.0
ACTIVITY_SCAN = 2000
ACTIVITY_APPS = 8
ACTIVITY_TYPES = 4
TITLE_MAX = 160
RUNNING_STATES = ("running", "foreign", "starting")

#: Texts for the attention codes (the memory panel's codes plus this page's own).
CODES: dict[str, tuple[str, str]] = {
    "errors": ("Errores al consultar la memoria central", "Errors asking the central memory"),
    "mopple_unreachable": ("No alcanza la memoria central", "Cannot reach the central memory"),
    "refused": ("Publicaciones rechazadas", "Publications refused"),
    "unreachable": ("La aplicación no responde", "The application does not answer"),
    "mopple_down": ("La memoria central no está en marcha", "The central memory is not running"),
    "mopple_unreachable_api": ("La memoria central no responde a su estado", "The central memory does not answer its status"),
    "refresh_failed": ("Refresco fallido", "Refresh failed"),
    "refresh_conflict": ("Refresco en conflicto", "Refresh in conflict"),
    "refresh_stale": ("Sin refrescar en más de 2 días", "Not refreshed for more than 2 days"),
    "refresh_error": ("El refresco periódico ha fallado", "The periodic refresh failed"),
    "refresh_problems": ("El plan de refresco tiene entradas no válidas", "The refresh plan has invalid entries"),
    "refresh_long": ("Refresco de la memoria con más de 2 h de retraso", "Memory refresh is more than 2 hours overdue"),
    "backup_stale": ("No hay una copia completa de las últimas 30 h", "No complete backup in the last 30 hours"),
    "backup_incomplete": ("La última copia de todo el inventario omitió bases SQLite", "The latest full backup omitted SQLite databases"),
    "backup_same_disk": ("El almacén de copias comparte unidad con los datos", "The backup store shares a volume with app data"),
    "vectors_error": ("El relleno de vectores ha fallado", "The vector filler failed"),
    "restore_failed": ("No se pudo levantar al iniciar el Hub", "Could not be brought back when the Hub started"),
    "keepalive_down": ("Debería estar siempre en marcha y está caída", "Should always be running and is down"),
    "disk_low": ("Disco casi lleno", "Disk nearly full"),
    "disk_critical": ("Disco lleno: las aplicaciones pueden dejar de guardar", "Disk full: applications may stop saving"),
}


#: Event types that record the plumbing (tool calls, fetches, progress ticks, usage reports), not something that
#: happened to the person's things: «Actividad» counts them apart, below the facts.
INTERNAL_EXACT = frozenset({"hub.link.chat", "mcp.call", "tool.call", "notify.held", "notify.sent", trace.EVENT_TYPE, *INTERNAL_TYPES, *SILENT})
INTERNAL_SUFFIXES = (".progress", ".queued", ".heartbeat", ".ping", ".usage.reported", ".usage", ".tick", ".call",
                     ".polled", ".probe", ".lock.acquired", ".lock.released", ".lock.renewed")


#: Things that changed lately shown on top of «Actividad», each with its way in.
ACTIVITY_THINGS = 5


def internal_event(event_type: str) -> bool:
    t = str(event_type or "").strip().lower()
    # «things.changed», «desk.changed», «hub.summary.changed»: a page is told to draw again; nobody's thing is named.
    return t in INTERNAL_EXACT or t.endswith(INTERNAL_SUFFIXES) or (t.endswith(".changed") and (t.count(".") == 1 or t.startswith("hub.")))


#: The Hub pages an opened item can come back to, and how long the way back is kept.
ORIGIN_VIEWS = ("search", "today", "palette", "chat", "agora")
ORIGIN_HASH_MAX = 1200


def clean_origin(raw: Any) -> Optional[dict[str, str]]:
    """Where an item was opened from, as the page sends it: ``{view, hash, label}``. ``hash`` is one of the Hub's own
    page addresses (``#hub/...``: never a URL), ``label`` the query or the page's name. None when it is not usable."""
    if not isinstance(raw, dict):
        return None
    hash_ = str(raw.get("hash") or "").strip()
    if not hash_.startswith("#hub/") or len(hash_) > ORIGIN_HASH_MAX or any(c.isspace() for c in hash_):
        return None
    view = str(raw.get("view") or "").strip()
    return {"view": view if view in ORIGIN_VIEWS else "page", "hash": hash_, "label": _clip(raw.get("label"), 120)}


def _text(code: str) -> dict[str, str]:
    es, en = CODES.get(code, (code, code))
    return {"es": es, "en": en}


def _clip(value: Any, n: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _unwrap(answer: Any) -> Any:
    """A tool answer may come wrapped in ``result`` / ``content``; the search module knows every shape."""
    try:
        from .search import _unwrap as unwrap
        return unwrap(answer)
    except Exception:  # noqa: BLE001
        return answer


class _Block:
    """One block's answer: ``ok`` (with data), ``empty``, ``off``, ``unsupported`` or ``unavailable`` (with a reason)."""

    @staticmethod
    def ok(**data: Any) -> dict[str, Any]:
        return {"state": "ok", **data}

    @staticmethod
    def empty(**data: Any) -> dict[str, Any]:
        return {"state": "empty", **data}

    @staticmethod
    def unavailable(reason: str, **data: Any) -> dict[str, Any]:
        return {"state": "unavailable", "reason": reason, **data}


class TodayHomeFacet(Facet):
    id = "today_home"
    ui_scripts = ("today_home.js",)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.clock: Callable[[], float] = time.time
        self.cache_ttl_s = CACHE_TTL_S
        self.block_deadline_s = BLOCK_DEADLINE_S
        self.memory_timeout_s = MEMORY_TIMEOUT_S
        self._lock = threading.Lock()
        self._build_lock = threading.Lock()
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}        # period -> (monotonic time, answer)
        self._no_listing_until = 0.0
        self.knowledge_wait_s = KNOWLEDGE_WAIT_S
        self.knowledge_keep_s = KNOWLEDGE_KEEP_S
        self.warm_delay_s = WARM_DELAY_S
        self._kn_lock = threading.Lock()
        self._kn_report: Optional[tuple[float, dict[str, Any]]] = None    # (monotonic time, the panel's report)
        self._kn_done: Optional[threading.Event] = None                   # set when the read in flight ends
        self._warm_timer: Optional[threading.Timer] = None
        self.last_good_keep_s = LAST_GOOD_KEEP_S
        self._last_good: dict[str, tuple[float, dict[str, Any]]] = {}     # block (memory: per period) -> (time, answer)

        self._ops = OpsWatch(hub, lambda: self.clock(), self._notify_ops, self._settle_ops)
        self.path = os.path.join(hub.config.data_dir, FILE_NAME)
        self._store = self._load()

    # -- the small record ---------------------------------------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8-sig") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            raw = {}
        raw = raw if isinstance(raw, dict) else {}
        opened = [self._clean_entry(e) for e in raw.get("opened") or [] if isinstance(e, dict)]
        pins = [self._clean_entry(e) for e in raw.get("pins") or [] if isinstance(e, dict)]
        apps = raw.get("apps") if isinstance(raw.get("apps"), dict) else {}
        return {"history": raw.get("history") is not False,
                "opened": [e for e in opened if e][:HISTORY_KEEP],
                "pins": [e for e in pins if e],
                "apps": {str(k): {"count": int(v.get("count") or 0), "last_ts": float(v.get("last_ts") or 0)}
                         for k, v in apps.items() if isinstance(v, dict)}}

    @staticmethod
    def _clean_entry(raw: dict[str, Any]) -> Optional[dict[str, Any]]:
        try:
            _, body, fragment = parse_uri(raw.get("uri"))
        except ValueError:
            return None
        try:
            ts = float(raw.get("ts") or 0)
        except (TypeError, ValueError):
            ts = 0.0
        locator = raw.get("locator")
        locator = locator if isinstance(locator, str) and locator else fragment
        entry = {"uri": f"hoard://{body}", "title": _clip(raw.get("title"), TITLE_MAX),
                 "app": str(raw.get("app") or "")[:64], "ts": ts}
        if locator:
            entry["locator"] = locator
        if isinstance(raw.get("revision"), str):
            entry["revision"] = raw["revision"]
        if isinstance(raw.get("scope"), dict):
            scope = {name: raw["scope"][name] for name in ("sphere", "project", "world")
                     if isinstance(raw["scope"].get(name), str)}
            if scope:
                entry["scope"] = scope
        origin = clean_origin(raw.get("origin"))
        if origin:
            entry["origin"] = origin
        return entry

    def _save(self) -> bool:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._store, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            logger.warning("%s could not be written", self.path, exc_info=True)
            return False
        return True

    @staticmethod
    def _place(entry: dict[str, Any]) -> tuple[str, Optional[str]]:
        return entry["uri"], entry.get("locator")

    def set_pin(self, body: dict[str, Any]) -> dict[str, Any]:
        entry = self._clean_entry({**body, "ts": self.clock()})
        if entry is None:
            return {"ok": False, "status": 400, "error": "a family URI is required"}
        pinned = body.get("pinned") is not False
        place = self._place(entry)
        with self._lock:
            previous = self._store["pins"]
            matching = next((pin for pin in previous if self._place(pin) == place), None)
            if bool(matching) == pinned:
                return {"ok": True, "pinned": pinned}
            pins = [pin for pin in previous if self._place(pin) != place]
            self._store["pins"] = [entry, *pins] if pinned else pins
            if not self._save():
                self._store["pins"] = previous
                return {"ok": False, "status": 500, "error": "could not save pins"}
        self._cache.clear()
        return {"ok": True, "pinned": pinned}

    def history_enabled(self) -> bool:
        with self._lock:
            return bool(self._store["history"])

    def _touch_app(self, app_id: str, now: float) -> None:
        apps = self._store["apps"]
        row = apps.setdefault(app_id, {"count": 0, "last_ts": 0.0})
        row["count"] += 1
        row["last_ts"] = now
        if len(apps) > APPS_KEEP:
            for old in sorted(apps, key=lambda k: apps[k]["last_ts"])[: len(apps) - APPS_KEEP]:
                apps.pop(old, None)

    def record_open(self, uri: Any, title: Any = None, app: Any = None, origin: Any = None, *,
                    locator: Optional[str] = None) -> bool:
        """Note an item opened from the Hub (its URI and passage, title, app and time, and where it was opened from:
        the Hub page's address and its query, :func:`clean_origin`). False when the setting is off."""
        now = self.clock()
        entry = self._clean_entry({"uri": uri, "locator": locator, "title": title, "app": app, "ts": now,
                                   "origin": origin})
        if entry is None:
            return False
        with self._lock:
            if not self._store["history"]:
                return False
            same = [e for e in self._store["opened"] if e["uri"] == entry["uri"]]
            if not entry["title"]:
                entry["title"] = next((e["title"] for e in same if e["title"]), "")
            if "origin" not in entry:                       # opened again from Hoy: the way back stays
                back = next((e["origin"] for e in same if e.get("origin")), None)
                if back:
                    entry["origin"] = back
            self._store["opened"] = [entry] + [e for e in self._store["opened"] if self._place(e) != self._place(entry)]
            del self._store["opened"][HISTORY_KEEP:]
            if entry["app"]:
                self._touch_app(entry["app"], now)
            self._save()
        self._cache.clear()
        return True

    def return_point(self, uri: Any = None) -> dict[str, Any]:
        """The way back to where an item was opened from: for ``uri`` (any locator or fragment ignored), or the last
        item opened with one. ``{ok, found, uri, title, app, ts, origin: {view, hash, label}, url}`` where ``url`` is
        the Hub page that restores the query, the filters and the row (``found: false`` when there is none)."""
        want = str(uri or "").strip().partition("#")[0]
        with self._lock:
            rows = [dict(e) for e in self._store["opened"] if e.get("origin")]
        row = next((e for e in rows if e["uri"] == want), None) if want else (rows[0] if rows else None)
        facet, left = self._facet("coming_back"), None
        if facet is not None and (want or row):
            place = facet.place(want or row["uri"])
            left = {"last": place["last"], "left": place["left"], "beside": place["beside"], "days": place["days"]} if place.get("ok") and place.get("last") else None
        if row is None:
            return {"ok": True, "found": False, **({"uri": want} if want else {}), **({"where_left": left} if left else {})}
        base = str(getattr(self.hub.config, "url", "") or "").rstrip("/")
        return {"ok": True, "found": True, **row, **({"where_left": left} if left else {}), "url": f"{base}/{row['origin']['hash']}" if base else row["origin"]["hash"]}

    def record_app(self, app_id: Any) -> bool:
        """Note an app opened from the Hub. False when the setting is off."""
        app_id = str(app_id or "").strip()[:64]
        if not app_id:
            return False
        with self._lock:
            if not self._store["history"]:
                return False
            self._touch_app(app_id, self.clock())
            self._save()
        self._cache.clear()
        return True

    def clear_history(self) -> dict[str, Any]:
        with self._lock:
            self._store["opened"] = []
            self._store["apps"] = {}
            self._save()
        self._cache.clear()
        return {"ok": True, "settings": self.settings()}

    def settings(self) -> dict[str, Any]:
        with self._lock:
            return {"history": bool(self._store["history"])}

    def set_settings(self, body: dict[str, Any]) -> dict[str, Any]:
        if "history" in body and not isinstance(body.get("history"), bool):
            return {"ok": False, "status": 400, "error": "history must be true or false"}
        with self._lock:
            if "history" in body:
                self._store["history"] = body["history"]
                if not body["history"]:
                    self._store["opened"] = []
                    self._store["apps"] = {}
            self._save()
        self._cache.clear()
        return {"ok": True, "settings": self.settings()}

    # -- sources ------------------------------------------------------------------------------------------------------
    def _facet(self, facet_id: str) -> Any:
        try:
            return self.hub.facet(facet_id)
        except Exception:  # noqa: BLE001
            return None

    def _apps(self) -> list[dict[str, Any]]:
        try:
            apps = self.hub.snapshot().get("apps") or []
        except Exception:  # noqa: BLE001
            apps = []
        if apps:
            return [a for a in apps if isinstance(a, dict)]
        return [{**a.to_dict(check_icon=False), "state": "down"} for a in getattr(self.hub, "apps", [])]

    def _open_apps(self, apps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The entries «Abrir por URI» resolves against: the apps plus Faustus and the Hub's own spaces (Ágora, the
        agents' knowledge). The page's own app list when the facet is not there."""
        facet = self._facet("open_uri")
        if facet is not None and callable(getattr(facet, "_apps", None)):
            try:
                return facet._apps()
            except Exception:  # noqa: BLE001
                logger.debug("today_home: open_uri apps failed", exc_info=True)
        return apps

    def start(self) -> None:
        """Read the memory panel's report once, shortly after the Hub starts, off the request path: the first page
        then finds it ready instead of waiting for every app to answer. Only a Hub that runs its scheduler (a
        long-lived one) does it."""
        if not getattr(self.hub.config, "jobs_enabled", False):
            return
        self._ops.start()
        if self._facet("knowledge_status") is None:
            return
        self._warm_timer = threading.Timer(self.warm_delay_s, self.warm)
        self._warm_timer.daemon = True
        self._warm_timer.start()

    def close(self) -> None:
        self._ops.close()
        if self._warm_timer is not None:
            self._warm_timer.cancel()

    def _notify_ops(self, warning: dict[str, Any]) -> None:
        notify = self._facet("notify")
        if notify is not None:
            lang = getattr(self.hub.config, "language", "es")
            text = _text(warning["code"])
            # The key outlives a restart of the Hub: the same standing warning is not a new one each time it starts.
            notify.send(text.get(lang, text["es"]), warning.get("volume") or "", group="operations", channels_override=[],
                        dedupe_key=f"operations:{warning['code']}:{warning.get('volume') or ''}")

    def _settle_ops(self, active: set[tuple[str, str]]) -> None:
        """The notice of a warning that is no longer so does not go on waiting: a disk with room again, a backup made, or
        the backups turned off. A late refresh is not settled here: the panel that knows may not have answered yet."""
        notify = self._facet("notify")
        if notify is None:
            return
        still = {f"operations:{code}:{volume or ''}" for code, volume in active}
        waiting = notify.query("SELECT id, dedupe_key FROM notifications WHERE closed_ts IS NULL AND "
                               "(dedupe_key LIKE 'operations:backup%' OR dedupe_key LIKE 'operations:disk%')", ())
        notify.close_notices([row[0] for row in waiting if row[1] not in still], "resolved", self.clock())

    def warm(self) -> None:
        """Start reading the memory panel's report in the background (one read at a time); returns at once."""
        self._knowledge_read(False)

    def _knowledge_read(self, fresh: bool) -> Optional[threading.Event]:
        """Make sure one read of the report is in flight; the event is set when it ends. None without the panel."""
        ks = self._facet("knowledge_status")
        if ks is None:
            return None
        with self._kn_lock:
            if self._kn_done is not None and not self._kn_done.is_set():
                return self._kn_done
            done = self._kn_done = threading.Event()

        def work() -> None:
            try:
                report = ks.report(fresh=fresh)
                with self._kn_lock:
                    self._kn_report = (time.monotonic(), report)
            except Exception:  # noqa: BLE001
                logger.warning("today_home: the memory panel's report failed", exc_info=True)
            finally:
                done.set()

        threading.Thread(target=work, name="hub-today-home-knowledge", daemon=True).start()
        return done

    def _knowledge(self, fresh: bool = False) -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
        """``(report, info)``: the memory panel's report without ever holding the page for it. A report younger than
        the cache is used as it is. Otherwise a read starts in the background (or the one in flight is joined) and is
        given :attr:`knowledge_wait_s`; when it is not back by then, the last report still counts for
        :attr:`knowledge_keep_s` (``info: {stale: true, age_s}``), and with none yet the answer is ``(None,
        {warming: true})``: the read goes on and the next call finds it. ``(None, {})`` without the panel."""
        with self._kn_lock:
            kept = self._kn_report
        if kept and not fresh and time.monotonic() - kept[0] < self.cache_ttl_s:
            return kept[1], {"age_s": round(time.monotonic() - kept[0], 1)}
        done = self._knowledge_read(fresh)
        if done is None:
            return None, {}
        before = kept[0] if kept else None
        done.wait(self.knowledge_wait_s)
        with self._kn_lock:
            kept = self._kn_report
        if kept and kept[0] != before:
            return kept[1], {"age_s": round(time.monotonic() - kept[0], 1)}
        if kept and time.monotonic() - kept[0] < self.knowledge_keep_s:
            return kept[1], {"age_s": round(time.monotonic() - kept[0], 1), "stale": True}
        return None, ({"warming": True} if not done.is_set() else {"failed": True})

    # -- blocks ---------------------------------------------------------------------------------------------------------
    def _attention(self, knowledge: Callable[[], tuple[Optional[dict[str, Any]], dict[str, Any]]],
                   apps: list[dict[str, Any]]) -> dict[str, Any]:
        """Gather warnings from the memory, app watchers and operational checks while the memory report warms."""
        items: list[dict[str, Any]] = []
        sources: dict[str, str] = {}
        self._ops.start()
        by_id = {str(a.get("id")): a for a in apps}
        info: dict[str, Any] = {}
        try:
            report, info = knowledge()
        except Exception as exc:  # noqa: BLE001
            report = None
            sources["memory"] = f"{type(exc).__name__}"
        if report is None:
            sources.setdefault("memory", "warming" if info.get("warming") else "unavailable")
        else:
            for w in report.get("attention") or []:
                code = str(w.get("code") or "")
                items.append({"kind": "memory", "code": code, "app": w.get("app"), "name": w.get("name") or w.get("app"),
                              "lane": w.get("lane"), "source": w.get("source"), "text": _text(code),
                              "detail": _clip(w.get("detail"), 200) or None, "href": "#hub/knowledge_status"})
        yesterday = self._facet("yesterday")
        told = yesterday.attention() if yesterday is not None else []
        items[:0] = told
        restore = self._facet("app_restore")
        if restore is None:
            sources["restore"] = "unavailable"
        else:
            last = (restore.status() or {}).get("last") or {}
            for row in last.get("items") or []:
                app_id = str(row.get("app") or "")
                if (row.get("action") != "failed" or by_id.get(app_id, {}).get("state") in RUNNING_STATES
                        or any(i["app"] == app_id for i in told)):
                    continue
                items.append({"kind": "restore", "code": "restore_failed", "app": app_id,
                              "name": row.get("name") or app_id, "text": _text("restore_failed"),
                              "reason_text": row.get("reason_text"), "href": "#hub/apps",
                              "launchable": bool(by_id.get(app_id, {}).get("launchable"))})
        keep = self._facet("keepalive")
        if keep is None:
            sources["keepalive"] = "unavailable"
        else:
            for app_id in keep.apps():
                row = by_id.get(app_id)
                if row is None or row.get("where") or row.get("manually_stopped"):
                    continue
                if row.get("state") in RUNNING_STATES:
                    continue
                if any(i["app"] == app_id and (i["kind"] == "restore" or i["code"] == "mopple_down") for i in items):
                    continue                              # said already, in its own words
                items.append({"kind": "keepalive", "code": "keepalive_down", "app": app_id,
                              "name": row.get("name") or app_id, "text": _text("keepalive_down"), "href": "#hub/apps",
                              "launchable": bool(row.get("launchable"))})
        for facet in getattr(self.hub, "facets", None) or []:       # whoever else knows of something wrong now gives ``attention()``
            if facet is self or facet is yesterday or not callable(getattr(facet, "attention", None)):
                continue
            try:
                more = facet.attention()
            except Exception:  # noqa: BLE001 - one source less, said as such
                logger.debug("today_home: %s did not say what is wrong", facet.id, exc_info=True)
                sources[facet.id] = "failed"
                continue
            items += [{**row, "launchable": bool(row.get("launchable") and by_id.get(str(row.get("app")), {}).get("launchable"))}
                      for row in more if not (row.get("app") and any(i["app"] == row["app"] for i in items))]
        disks = self._facet("disks")
        for row in reversed(disks.low() if disks is not None else []):
            code = f"disk_{row['level']}"
            items.insert(0, {"kind": "disk", "code": code, "app": None, "text": _text(code), "href": "#hub/home",
                             "name": row["drive"],
                             "reason_text": {lang: (f"Quedan {size_text(row['free'], lang)} de {size_text(row['total'], lang)}"
                                                    if lang == "es" else f"{size_text(row['free'], lang)} left of "
                                                                         f"{size_text(row['total'], lang)}")
                                             for lang in ("es", "en")}})

        for warning in self._ops.warnings:
            code = warning["code"]
            if code == "disk_low":
                name = str(warning["volume"])
                if any(i["kind"] == "disk" and i["name"].rstrip("/\\") == name.rstrip("/\\") for i in items):
                    continue
                href = "#hub/resources"
                free = warning["free_bytes"] / 10**9
                reason_text = {"es": f"{free:.1f} GB libres", "en": f"{free:.1f} GB free"}
            else:
                name = "Hub"
                href = "#hub/backups"
                omitted = warning.get("sqlite_omitted")
                reason_text = ({"es": f"Bases omitidas: {omitted}", "en": f"Databases omitted: {omitted}"}
                               if omitted else None)
            items.append({"kind": "operations", "app": None, "name": name, "code": code, "text": _text(code),
                          "reason_text": reason_text, "href": href})
        if not items and {"memory", "restore", "keepalive"} <= set(sources):
            return _Block.unavailable("no_sources", sources=sources)
        out = {"items": items, "count": len(items), **({"partial": sources} if sources else {}),
               **({"memory_age_s": info["age_s"]} if info.get("stale") else {})}
        return _Block.ok(**out) if items else _Block.empty(**out)

    def _recent(self, args: dict[str, Any]) -> tuple[Any, Optional[str], Optional[int]]:
        """One ``mopple_recent`` call: ``(answer, error, HTTP status)``; ``error`` is None when it answered."""
        res = self.hub.call_app(MEMORY_APP, RECENT_TOOL, args, caller="hub", timeout=self.memory_timeout_s)
        inner = _unwrap(res.get("result")) if res.get("ok") else None
        if not res.get("ok"):
            return inner, str(res.get("error") or f"HTTP {res.get('status')}"), res.get("status")
        if isinstance(inner, dict) and inner.get("ok") is False:
            return inner, str(inner.get("error") or "failed"), res.get("status")
        return inner, None, res.get("status")

    def _memory(self, apps: list[dict[str, Any]], period: str = PERIODS[0]) -> dict[str, Any]:
        """What the central memory recorded in the period (``24h`` or ``7d``), by app: the listing tool's own groups
        and counts (``group_by: "app"``, the whole window counted by the memory), the newest items of each app with
        whether each is new or changed, and the types of the window."""
        memory = next((a for a in apps if a.get("id") == MEMORY_APP), None)
        if memory is None:
            return _Block.unavailable("memory_missing")
        if memory.get("state") not in OPEN_RUNNING:
            return _Block.unavailable("memory_down")
        if self.clock() < self._no_listing_until:
            return {"state": "unsupported", "reason": "no_listing", "tool": RECENT_TOOL}
        period = period if period in PERIODS else PERIODS[0]
        base = {"limit": MEMORY_LIMIT, "order_by": "recorded_from"}
        inner, error, status = self._recent({**base, "since": period, "group_by": "app"})
        windowed = True
        if error is not None and any(w in error.lower() for w in ("extra", "not permitted", "unexpected")):
            inner, error, status = self._recent(base)        # a listing from before windows and groups: the newest, flat
            windowed = False
        if error is not None:
            lowered = error.lower()
            if (status == 404 or "unknown tool" in lowered or "no such tool" in lowered
                    or "tool not found" in lowered):
                self._no_listing_until = self.clock() + UNSUPPORTED_MEMO_S
                return {"state": "unsupported", "reason": "no_listing", "tool": RECENT_TOOL}
            return _Block.unavailable("memory_error", error=_clip(error, 200))
        raw = []
        if isinstance(inner, dict):
            raw = inner.get("items") if isinstance(inner.get("items"), list) else inner.get("hits") or []
        elif isinstance(inner, list):
            raw = inner
        answer = inner if isinstance(inner, dict) else {}
        groups: dict[str, dict[str, Any]] = {}
        names = {str(a.get("id")): str(a.get("name") or a.get("id")) for a in apps}

        def group_of(app_id: str) -> dict[str, Any]:
            return groups.setdefault(app_id, {"app": app_id, "name": names.get(app_id, app_id), "items": [],
                                              "count": 0, "more": 0})

        counted = [g for g in answer.get("groups") or [] if isinstance(g, dict) and isinstance(g.get("key"), str)
                   and isinstance(g.get("count"), int)] if answer.get("group_by") == "app" else []
        for g in counted:                                   # the memory's own order: most items first
            group_of(g["key"])["count"] = g["count"]
        open_apps: Optional[list[dict[str, Any]]] = None

        def put(hit: Any) -> None:
            nonlocal open_apps
            if not isinstance(hit, dict):
                return
            uri = str(hit.get("uri") or hit.get("ref") or "").strip()
            m = URI_RE.match(uri)
            if not m:
                return
            app_id = str(hit.get("group") or hit.get("app") or hit.get("by_app") or hit.get("source_app") or m.group(1))
            when = next((hit[k] for k in ("recorded_from", "recorded_at", "created_at", "valid_from", "date")
                         if isinstance(hit.get(k), str) and hit[k].strip()), "")
            group = group_of(app_id)
            if not counted:
                group["count"] += 1
            if len(group["items"]) >= MEMORY_PER_APP:
                return
            if open_apps is None:
                open_apps = self._open_apps(apps)
            where = resolve(uri, None, open_apps)
            item = {"uri": uri, "title": _clip(hit.get("title") or uri, TITLE_MAX), "kind": _clip(hit.get("kind"), 40),
                    "when": when,
                    "open": {k: where.get(k) for k in ("ok", "exact", "app", "app_name", "action", "reason", "note",
                                                       "memory_page") if k in where}}
            if hit.get("change") in ("new", "changed"):
                item["change"] = hit["change"]
            group["items"].append(item)

        for hit in raw:
            put(hit)
        # A big import fills the page of the newest items by itself: the few things of the other apps are asked for apart.
        short = [g for g in list(groups.values())[:MEMORY_GROUPS] if counted and not g["items"] and g["count"]]
        if short and windowed:
            one = {"limit": MEMORY_PER_APP, "order_by": "recorded_from", "since": period, "counts": False}
            with ThreadPoolExecutor(max_workers=len(short), thread_name_prefix="hub-today-home-news") as pool:
                for group, (more, failed, _) in zip(short, pool.map(lambda g: self._recent({**one, "source_app": g["app"]}), short)):
                    for hit in (more.get("items") or []) if failed is None and isinstance(more, dict) else []:
                        put({**hit, "group": group["app"]} if isinstance(hit, dict) else hit)
        shown = [g for g in groups.values() if g["count"] or g["items"]]
        for g in shown:
            g["more"] = max(0, g["count"] - len(g["items"]))
        if not shown:
            return _Block.empty(period=period if windowed else None, periods=list(PERIODS), total=0)
        total = answer.get("total") if isinstance(answer.get("total"), int) else sum(g["count"] for g in shown)
        kinds = (answer.get("facets") or {}).get("kind") if isinstance(answer.get("facets"), dict) else None
        out: dict[str, Any] = {"groups": shown[:MEMORY_GROUPS], "more_groups": max(0, len(shown) - MEMORY_GROUPS),
                               "count": total, "total": total, "exact": bool(counted),
                               "period": period if windowed else None, "periods": list(PERIODS)}
        if isinstance(kinds, dict):
            ordered = sorted(((str(k), n) for k, n in kinds.items() if isinstance(n, int)), key=lambda kv: (-kv[1], kv[0]))
            out["kinds"] = [{"kind": k, "count": n} for k, n in ordered[:MEMORY_KINDS]]
        return _Block.ok(**out)

    def _app_freshness(self, apps: list[dict[str, Any]]) -> Optional[list[dict[str, Any]]]:
        """Per app, the newest item it has in the memory and whether its imports are behind: the listing tool's
        ``freshness`` without a query (``{limit: 0, counts: false, freshness: true}``). None when the memory did not
        say (down, an older version, an error)."""
        memory = next((a for a in apps if a.get("id") == MEMORY_APP), None)
        if memory is None or memory.get("state") not in OPEN_RUNNING or self.clock() < self._no_listing_until:
            return None
        inner, error, _status = self._recent({"limit": 0, "counts": False, "freshness": True})
        block = inner.get("freshness") if error is None and isinstance(inner, dict) else None
        if not isinstance(block, dict):
            return None
        from .search import freshness_view
        names = {str(a.get("id")): str(a.get("name") or a.get("id")) for a in apps}
        rows = [{"app": app_id, "name": names.get(app_id, app_id), "last_recorded": info.get("last_recorded"),
                 "stale": bool(info.get("stale")), **({"lag_s": info["lag_s"]} if "lag_s" in info else {}),
                 **({"failing": True} if info.get("failing") else {})}
                for app_id, info in freshness_view(block, self.clock()).items()]
        rows.sort(key=lambda r: (str(r["last_recorded"] or ""), r["app"]), reverse=True)
        return rows

    def _freshness(self, apps: list[dict[str, Any]], fresh: bool = False) -> dict[str, Any]:
        """How fresh the memory is, from the memory alone (never from the report of every app): its refresh sources
        (the panel's short read of the memory's own section) and, per app, its newest item and whether its imports are
        behind (the listing tool's ``freshness``). Either half may be missing (``partial``)."""
        ks = self._facet("knowledge_status")
        if ks is None or not callable(getattr(ks, "central", None)):
            return _Block.unavailable("no_panel")
        pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="hub-today-home-fresh")
        try:
            central_f = pool.submit(ks.central, fresh)
            apps_f = pool.submit(self._app_freshness, apps)
            central = central_f.result()
            try:
                by_app = apps_f.result()
            except Exception:  # noqa: BLE001
                logger.warning("today_home: the memory's freshness by app failed", exc_info=True)
                by_app = None
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        if not central.get("registered"):
            return _Block.unavailable("memory_missing")
        if not central.get("running"):
            return _Block.unavailable("memory_down")
        refresh = central.get("refresh") or {}
        partial: dict[str, str] = {}
        if not refresh.get("available"):
            if by_app is None:
                return _Block.unavailable("refresh_unreadable", error=_clip(refresh.get("error"), 200) or None)
            partial["sources"] = "unreadable"
        if by_app is None:
            partial["apps"] = "unavailable"
        sources = []
        for s in refresh.get("sources") or []:
            codes = list(s.get("attention") or [])
            sources.append({"name": s.get("name"), "last_ok": s.get("last_ok"), "age_s": s.get("age_s"),
                            "every_hours": s.get("every_hours"), "due": bool(s.get("due")), "ok": s.get("ok"),
                            "status": s.get("status"), "late": "refresh_stale" in codes,
                            "failed": "refresh_failed" in codes or "refresh_conflict" in codes})
        sources.sort(key=lambda s: (not (s["late"] or s["failed"]), -(s["age_s"] or 0), str(s["name"])))
        from .knowledge_status import STALE_AFTER_S
        out = {"sources": sources, "late": sum(s["late"] for s in sources), "failed": sum(s["failed"] for s in sources),
               "enabled": refresh.get("enabled"), "running": refresh.get("running"), "stale_after_s": STALE_AFTER_S,
               "apps": by_app or [], "apps_late": sum(1 for a in by_app or [] if a["stale"]),
               **({"partial": partial} if partial else {})}
        return _Block.ok(**out) if sources or by_app else _Block.empty(**out)

    def _with_places(self, opened: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """What was opened from the Hub together with what was used in the apps themselves, the last thing first, each with
        what was done last in it (:mod:`coming_back`). Two passages of one thing are two rows, as they were opened."""
        facet = self._facet("coming_back")
        try:
            places = facet.recent(HISTORY_SHOWN * 2)["places"] if facet is not None else []
        except Exception:  # noqa: BLE001 - the Hub's own record is enough
            logger.debug("today_home: the places did not answer", exc_info=True)
            places = []
        rows, newest = list(opened), {e["uri"]: e for e in reversed(opened)}
        for p in places:
            row = newest.get(p["uri"])
            if row is None:
                row = {"uri": p["uri"], "title": p["title"], "app": p["app"], "ts": 0.0}
                rows.append(row)
            row["ts"] = max(float(row.get("ts") or 0), float(p["at"]))
            if p.get("last"):
                row["last"] = p["last"]["text"]
        return sorted(rows, key=lambda e: -float(e.get("ts") or 0))[:HISTORY_SHOWN]

    def _resume(self, apps: list[dict[str, Any]]) -> dict[str, Any]:
        with self._lock:
            enabled = bool(self._store["history"])
            opened = [dict(e) for e in self._store["opened"][:HISTORY_SHOWN]]
            used = dict(self._store["apps"])
            pins = [dict(e) for e in self._store["pins"]]
        if enabled:
            opened = self._with_places(opened)
        open_apps = self._open_apps(apps) if opened or pins else apps
        extras: dict[str, Any] = {}
        saved = self._facet("saved_searches")
        searches = saved.list({}, limit=SAVED_SEARCHES_SHOWN)["searches"] if saved else []
        if searches:
            extras["searches"] = searches
        names, things = {str(a.get("id")): a for a in apps}, self._facet("materials")
        for e in pins + opened:
            if not e.get("title") and things is not None:             # opened by its address alone: it is called as it is called now
                e["title"] = str((things.look(e["uri"]) or {}).get("title") or "")
            where = resolve(e["uri"], e.get("locator"), open_apps)
            e["open"] = {k: where.get(k) for k in ("ok", "exact", "app", "app_name", "action", "reason", "note",
                                                   "memory_page", "hosted_in", "guest_name") if k in where}
            e["app_name"] = str(names.get(e["app"], {}).get("name") or where.get("app_name") or e["app"])
        if pins:
            extras["pins"] = pins
        if not enabled:
            return {"state": "off", "items": [], "apps": [], **extras}
        recent_apps = []
        for app_id, row in sorted(used.items(), key=lambda kv: -kv[1]["last_ts"])[:6]:
            app = names.get(app_id)
            if app is None:
                continue
            recent_apps.append({"id": app_id, "name": app.get("name") or app_id, "state": app.get("state"),
                                "where": app.get("where"), "launchable": bool(app.get("launchable")),
                                "last_ts": row["last_ts"], "count": row["count"]})
        out = {"items": opened, "apps": recent_apps, **extras}
        return _Block.ok(**out) if opened or recent_apps or extras else _Block.empty(**out)

    def _apps_block(self, apps: list[dict[str, Any]]) -> dict[str, Any]:
        if not apps:
            return _Block.empty(counts={"running": 0, "asleep": 0, "stopped": 0, "elsewhere": 0, "total": 0}, shortcuts=[])
        with self._lock:
            used = dict(self._store["apps"])
        keep = self._facet("keepalive")
        kept = keep.apps() if keep is not None else []
        counts = {"running": 0, "asleep": 0, "stopped": 0, "elsewhere": 0, "total": 0}
        rows = []
        for a in apps:
            if a.get("kind") not in (None, "app", "window-app") or absorbed_host(a.get("family")):
                continue
            where = a.get("where")
            bucket = ("elsewhere" if where else "asleep" if a.get("asleep") else
                      "running" if a.get("state") in RUNNING_STATES else "stopped")
            counts[bucket] += 1
            counts["total"] += 1
            rows.append({"id": a.get("id"), "name": a.get("name") or a.get("id"), "state": a.get("state"),
                         "bucket": bucket, "where": where or None, "launchable": bool(a.get("launchable"))})

        def rank(r: dict[str, Any]) -> tuple:
            u = used.get(str(r["id"]))
            return (0 if u else 1 if r["id"] in kept else 2, -(u["count"] if u else 0),
                    -(u["last_ts"] if u else 0), kept.index(r["id"]) if r["id"] in kept else 0, str(r["name"]).lower())

        shortcuts = sorted(rows, key=rank)[:SHORTCUTS]
        return _Block.ok(counts=counts, shortcuts=shortcuts)

    def _activity(self) -> dict[str, Any]:
        log = getattr(self.hub, "events", None)
        if log is None:
            return _Block.unavailable("no_bus")
        since = self.clock() - ACTIVITY_WINDOW_S
        per: dict[str, dict[str, int]] = {}
        capped = False
        if callable(getattr(log, "counts", None)):          # the whole window, counted by the bus itself
            for row in log.counts(since_ts=since):
                per.setdefault(str(row.get("source") or "?"), {})[str(row.get("type") or "?")] = int(row.get("count") or 0)
        else:
            events = log.query(since_ts=since, limit=ACTIVITY_SCAN)
            capped = len(events) >= ACTIVITY_SCAN
            for ev in events:
                types = per.setdefault(str(ev.get("source") or "?"), {})
                types[str(ev.get("type") or "?")] = types.get(str(ev.get("type") or "?"), 0) + 1
        if not per:
            return _Block.empty(window_s=ACTIVITY_WINDOW_S, total=0)
        names = {"hub": "Hub", **{str(a.get("id")): str(a.get("name") or a.get("id")) for a in self._apps()}}
        rows = []
        internal_types: dict[str, int] = {}
        internal_apps = set()
        total = 0
        for source, types in per.items():
            facts = {t: c for t, c in types.items() if not internal_event(t)}
            for t, c in types.items():
                total += c
                if t not in facts:
                    internal_types[t] = internal_types.get(t, 0) + c
                    internal_apps.add(source)
            if not facts:
                continue
            ordered = sorted(facts.items(), key=lambda kv: (-kv[1], kv[0]))
            rows.append({"app": source, "name": names.get(source, source), "total": sum(facts.values()),
                         "types": [{"type": t, "count": c} for t, c in ordered[:ACTIVITY_TYPES]],
                         "more_types": max(0, len(ordered) - ACTIVITY_TYPES)})
        rows.sort(key=lambda r: (-r["total"], r["app"]))
        inner = sorted(internal_types.items(), key=lambda kv: (-kv[1], kv[0]))
        out = {"window_s": ACTIVITY_WINDOW_S, "total": total, "capped": capped, "things": self._changed_things(log, since, names),
               "facts": sum(r["total"] for r in rows), "apps": rows[:ACTIVITY_APPS],
               "more_apps": max(0, len(rows) - ACTIVITY_APPS),
               "internal": {"total": sum(internal_types.values()), "apps": len(internal_apps),
                            "types": [{"type": t, "count": c} for t, c in inner[:ACTIVITY_TYPES]]}}
        return _Block.ok(**out) if rows else _Block.empty(**out)

    def _changed_things(self, log: Any, since: float, names: dict[str, str]) -> list[dict[str, Any]]:
        """The things the last day's events name, newest first and each once: ``{uri, title, app, app_name, type, ts,
        open}``. What was only opened, looked at or proposed by the plumbing is not a change."""
        about = getattr(log, "about_things", None)
        opener = self.hub.facet("open_uri") if hasattr(self.hub, "facet") else None
        if not callable(about) or opener is None:
            return []
        out: dict[str, dict[str, Any]] = {}
        for ev in about(since):
            data, kind = ev["data"], str(ev.get("type") or "")
            uri = str(data["uri"]).partition("#")[0]
            if uri in out or internal_event(kind) or kind.endswith((".opened", ".viewed", ".read", ".deleted", ".removed")):
                continue
            source = str(ev.get("source") or "")
            out[uri] = {"uri": uri, "title": _clip(data.get("title") or data.get("name"), 160), "app": source,
                        "app_name": names.get(source, source), "type": kind, "ts": ev.get("ts")}
            if len(out) >= ACTIVITY_THINGS:
                break
        rows, materials = [], self.hub.facet("materials")
        for row in out.values():
            if not row["title"] and materials is not None:                          # an event may carry the address alone
                try:
                    row["title"] = _clip((materials.look(row["uri"]) or {}).get("title"), 160)
                except Exception:  # noqa: BLE001 - a name that cannot be asked for does not take the card away
                    logger.debug("no name for %s", row["uri"], exc_info=True)
            where = opener.resolve(row["uri"], lookup_memory=False)
            if where.get("ok"):
                rows.append({**row, "open": {k: where[k] for k in ("ok", "url", "exact", "app", "app_name", "state", "action", "note")
                                             if k in where}})
        return rows

    # -- the last good answer of each card ------------------------------------------------------------------------------------
    def _keep_last_good(self, blocks: dict[str, Any], period: str) -> None:
        """Each card keeps its last good answer. A block that answered (``ok`` / ``empty``) gets ``updated_at`` (epoch
        seconds) and is remembered; a block that fails now (``unavailable``) keeps its own ``state`` and ``reason`` -
        the truth about the source right now - and, when an answer from the last :attr:`last_good_keep_s` exists, adds
        ``stale: true``, ``updated_at`` and ``age_s`` of that answer and the answer itself under ``last``. The page
        draws ``last`` with a clear «sin actualizar desde…» line and the reason next to it: never old data without
        saying so. The memory block is remembered per period."""
        now = self.clock()
        with self._lock:
            for name, block in list(blocks.items()):
                if not isinstance(block, dict):
                    continue
                key = f"{name}:{period}" if name == "memory" else name
                state = block.get("state")
                if state in ("ok", "empty"):
                    block["updated_at"] = now
                    self._last_good[key] = (now, block)
                elif state == "unavailable":
                    kept = self._last_good.get(key)
                    if kept is None:
                        continue
                    if now - kept[0] > self.last_good_keep_s:
                        self._last_good.pop(key, None)
                        continue
                    blocks[name] = {**block, "stale": True, "updated_at": kept[0], "age_s": int(max(0.0, now - kept[0])),
                                    "last": kept[1]}

    # -- composition ------------------------------------------------------------------------------------------------------
    def build(self, fresh: bool = False, period: str = PERIODS[0], names=BLOCKS) -> dict[str, Any]:
        """Every block now, in parallel; a block that raises or misses its deadline is ``unavailable`` alone.
        ``fresh`` also asks the memory panel to read the apps again instead of its few-seconds-old report. ``period``
        is the window of the memory block (:data:`PERIODS`). No block waits for the report of every app longer than
        :attr:`knowledge_wait_s`: «attention» answers with what it has and «freshness» reads the memory alone."""
        t0 = time.monotonic()
        period = period if period in PERIODS else PERIODS[0]
        pool = ThreadPoolExecutor(max_workers=7, thread_name_prefix="hub-today-home")
        try:
            apps_f = pool.submit(self._apps) if any(name != "activity" for name in names) else None
            knowledge_f = pool.submit(self._knowledge, fresh) if "attention" in names else None

            def left() -> float:
                return max(0.05, self.block_deadline_s - (time.monotonic() - t0))

            def apps() -> list[dict[str, Any]]:
                return apps_f.result(timeout=left())

            def knowledge() -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
                return knowledge_f.result(timeout=left())

            readers = {
                "attention": lambda: self._attention(knowledge, apps()),
                "memory": lambda: self._memory(apps(), period),
                "freshness": lambda: self._freshness(apps(), fresh),
                "resume": lambda: self._resume(apps()),
                "apps": lambda: self._apps_block(apps()),
                "activity": self._activity,
            }
            futures = {name: pool.submit(readers[name]) for name in names}
            blocks: dict[str, Any] = {}
            for name, fut in futures.items():
                try:
                    blocks[name] = fut.result(timeout=left())
                except FutureTimeout:
                    blocks[name] = _Block.unavailable("timeout")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("today_home block %s failed", name, exc_info=True)
                    blocks[name] = _Block.unavailable("error", error=_clip(f"{type(exc).__name__}: {exc}", 200))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        self._keep_last_good(blocks, period)
        return {"ok": True, "generated_ts": self.clock(), "took_ms": int((time.monotonic() - t0) * 1000),
                "settings": self.settings(), "period": period, "periods": list(PERIODS), "blocks": blocks}

    def report(self, fresh: bool = False, period: Any = None, block: Optional[str] = None) -> dict[str, Any]:
        period = period if period in PERIODS else PERIODS[0]
        if block:
            if block not in BLOCKS:
                return {"ok": False, "status": 400, "error": "unknown Today block"}
            return self.build(fresh, period, (block,))
        cached = self._cache.get(period)
        if cached and not fresh and time.monotonic() - cached[0] < self.cache_ttl_s:
            return {**cached[1], "cached": True}
        with self._build_lock:
            cached = self._cache.get(period)
            if cached and not fresh and time.monotonic() - cached[0] < self.cache_ttl_s:
                return {**cached[1], "cached": True}
            data = self.build(fresh, period)
            attention = data["blocks"].get("attention") or {}
            warming = (attention.get("partial") or {}).get("memory") == "warming" or "memory_age_s" in attention
            if not warming:                                 # an answer still waiting for the report is not kept
                self._cache[period] = (time.monotonic(), data)
            return {**data, "cached": False}

    # -- HTTP / tools -----------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path not in (ROUTE, RETURN_ROUTE):
            return None
        if req.caller() is None:
            return {"ok": False, "status": 401, "error": "a family bearer token (or the hub's own page) is required"}
        if req.path == RETURN_ROUTE:
            return self.return_point(req.q("uri"))
        return self.report(fresh=req.q_bool("fresh"), period=req.q("period"), block=req.q("block"))

    def post(self, req: Request) -> Optional[Any]:
        if req.path == ROUTE + "/pins":
            return self.set_pin(req.body or {})
        if req.path not in (ROUTE + "/settings", ROUTE + "/history/clear"):
            return None
        if req.caller() not in ("ui", "hub"):
            return {"ok": False, "status": 403, "error": "only the hub's own page or the hub token may do this"}
        if req.path == ROUTE + "/history/clear":
            return self.clear_history()
        return self.set_settings(req.body or {})

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [{
            "name": TOOL_NAME,
            "description": "How the Hub is and where to carry on / cómo está el Hub, qué ha pasado y por dónde seguir."
                           "\nSix blocks, each with its own state: what needs attention (central "
                           "memory warnings, apps the restore could not bring back, keep-alive apps that are down), the "
                           "newest items in the central memory by app (each with where it opens), the freshness of the "
                           "memory's refresh sources, the items and apps opened lately from the Hub, the apps running / "
                           "stopped / on another machine, and the family event bus of the last 24 h as counts of types per "
                           "app. Read only. Keywords: portada, inicio, resumen de la mañana, seguir donde lo dejé, novedades.",
            "inputSchema": {"type": "object", "properties": {
                "fresh": {"type": "boolean", "default": False,
                          "description": "Compose it again instead of the answer cached a few seconds ago."},
                "period": {"type": "string", "enum": list(PERIODS), "default": PERIODS[0],
                           "description": "The window of what is new in the central memory: the last 24 hours or 7 days."},
                "block": {"type": "string", "enum": list(BLOCKS), "description": "Fetch only this card."}},
                "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }, {
            "name": RETURN_TOOL,
            "description": "The way back to where an item was opened from, in the Hub or in any app / volver al punto "
                           "de partida.\nGiven a hoard:// URI, an app (the last item opened in it) or nothing (the "
                           "last one opened anywhere), returns where the person was (origin: app, page, title; url) "
                           "and, with go: true, takes them there: the window comes forward with the search, the "
                           "filters, the row and the scroll as they were. found: false when nothing was opened from "
                           "anywhere. Example: {\"uri\": \"hoard://kafka/document/41\", \"go\": true}. "
                           "Keywords: volver, de dónde venía, atrás, go back.",
            "inputSchema": {"type": "object", "properties": {
                "uri": {"type": "string", "description": "The item's hoard:// URI."},
                "app": {"type": "string", "description": "The app the person is in now."},
                "go": {"type": "boolean", "default": False, "description": "Go there instead of only saying where it is."}},
                "additionalProperties": False},
            "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
        }, {
            "name": "hub_pin_item",
            "description": "Pin a family item or passage to the Hub's Home and command palette, or remove it. "
                           "Keywords: fijar, favorito, marcador, bookmark, unpin.",
            "inputSchema": {"type": "object", "properties": {
                "uri": {"type": "string"},
                "locator": {"type": "string"},
                "revision": {"type": "string"},
                "scope": {"type": "object"},
                "title": {"type": "string"},
                "app": {"type": "string"},
                "pinned": {"type": "boolean", "default": True}},
                "required": ["uri"]},
            "annotations": {"idempotentHint": True},
        }]

    def handlers(self) -> dict[str, Any]:
        def hub_today_home(args: dict[str, Any]) -> dict[str, Any]:
            fresh = args.get("fresh")
            if isinstance(fresh, str):
                fresh = fresh.strip().lower() in ("1", "true", "yes", "on")
            return self.report(fresh=bool(fresh), period=args.get("period"), block=args.get("block"))

        def hub_return_point(args: dict[str, Any]) -> dict[str, Any]:
            uri, app, go = args.get("uri"), args.get("app"), args.get("go") in (True, "true", 1)
            arrivals = self.hub.facet("arrivals")
            found = arrivals.point(uri, app) if arrivals is not None else {"found": False}
            if found.get("found"):
                return arrivals.back(uri=uri, app=app) if go else found
            return self.return_point(uri) if not app else found
        return {TOOL_NAME: hub_today_home, RETURN_TOOL: hub_return_point,
                "hub_pin_item": self.set_pin}


__all__ = ["CODES", "PERIODS", "TodayHomeFacet"]
