"""The Hub's front page, «Hoy» (facet ``today_home``): what happened and where to carry on, in one read.

``GET /api/today/home[?fresh=1]`` and the read-only tool ``hub_today_home {fresh?}`` answer six blocks, composed in
parallel. Each block has its own short deadline and fails alone (``state: "unavailable"`` with a ``reason``): a slow
or broken source never takes the page down. The whole answer is cached for a few seconds and concurrent callers share
one build.

* ``attention``: the warnings of the central memory panel (:mod:`knowledge_status`), the apps the last restore could
  not bring back (:mod:`app_restore`) and the apps of the keep-alive list that are down now (:mod:`keepalive`, read
  from the Hub's cached snapshot: nothing is probed here).
* ``memory``: the newest items recorded in the central memory, grouped by app (title, kind, when), each already
  resolved with «Abrir por URI» (:func:`open_uri.resolve`). The central memory's ``mopple_recall`` needs a non-empty
  query and has no "everything, newest first" mode, so this block asks the listing tool ``mopple_recent``
  (``{limit, order_by: "recorded_from"}``). While the central memory does not offer it, the block says so
  (``state: "unsupported"``, ``reason: "no_listing"``) and the Hub does not ask again for ten minutes.
* ``freshness``: per refresh source of the central memory, its last good refresh and whether it is late (the refresh
  state the memory panel already reads).
* ``resume``: the items opened lately through ``POST /api/open`` (palette, this page) and the apps opened lately
  through the Hub, from a small bounded record in the Hub's data folder (``today_home.json``: URI, title, app and
  time only; never any text). ``POST /api/today/home/history/clear`` empties it and the setting
  ``POST /api/today/home/settings {history: false}`` stops recording (and empties it).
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

from .facets import Facet, Request
from .knowledge_status import absorbed_host
from .open_uri import RUNNING as OPEN_RUNNING
from .open_uri import URI_RE, resolve

logger = logging.getLogger("hoard_hub.today_home")

ROUTE = "/api/today/home"
TOOL_NAME = "hub_today_home"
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
HISTORY_KEEP = 50
HISTORY_SHOWN = 10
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
    "vectors_error": ("El relleno de vectores ha fallado", "The vector filler failed"),
    "restore_failed": ("No se pudo levantar al iniciar el Hub", "Could not be brought back when the Hub started"),
    "keepalive_down": ("Debería estar siempre en marcha y está caída", "Should always be running and is down"),
}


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
        self._cache: Optional[tuple[float, dict[str, Any]]] = None
        self._no_listing_until = 0.0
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
        apps = raw.get("apps") if isinstance(raw.get("apps"), dict) else {}
        return {"history": raw.get("history") is not False,
                "opened": [e for e in opened if e][:HISTORY_KEEP],
                "apps": {str(k): {"count": int(v.get("count") or 0), "last_ts": float(v.get("last_ts") or 0)}
                         for k, v in apps.items() if isinstance(v, dict)}}

    @staticmethod
    def _clean_entry(raw: dict[str, Any]) -> Optional[dict[str, Any]]:
        uri = str(raw.get("uri") or "").strip()
        if not URI_RE.match(uri):
            return None
        try:
            ts = float(raw.get("ts") or 0)
        except (TypeError, ValueError):
            ts = 0.0
        return {"uri": uri[:2048], "title": _clip(raw.get("title"), TITLE_MAX), "app": str(raw.get("app") or "")[:64],
                "ts": ts}

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._store, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            logger.warning("%s could not be written", self.path, exc_info=True)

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

    def record_open(self, uri: Any, title: Any = None, app: Any = None) -> bool:
        """Note an item opened from the Hub (only URI, title, app and time). False when the setting is off."""
        now = self.clock()
        entry = self._clean_entry({"uri": uri, "title": title, "app": app, "ts": now})
        if entry is None:
            return False
        with self._lock:
            if not self._store["history"]:
                return False
            if not entry["title"]:
                entry["title"] = next((e["title"] for e in self._store["opened"] if e["uri"] == entry["uri"]), "")
            self._store["opened"] = [entry] + [e for e in self._store["opened"] if e["uri"] != entry["uri"]]
            del self._store["opened"][HISTORY_KEEP:]
            if entry["app"]:
                self._touch_app(entry["app"], now)
            self._save()
        self._cache = None
        return True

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
        self._cache = None
        return True

    def clear_history(self) -> dict[str, Any]:
        with self._lock:
            self._store["opened"] = []
            self._store["apps"] = {}
            self._save()
        self._cache = None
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
        self._cache = None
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

    def _knowledge(self, fresh: bool = False) -> Optional[dict[str, Any]]:
        ks = self._facet("knowledge_status")
        return ks.report(fresh=fresh) if ks is not None else None

    # -- blocks ---------------------------------------------------------------------------------------------------------
    def _attention(self, knowledge: Callable[[], Optional[dict[str, Any]]], apps: list[dict[str, Any]]) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        sources: dict[str, str] = {}
        by_id = {str(a.get("id")): a for a in apps}
        try:
            report = knowledge()
        except Exception as exc:  # noqa: BLE001
            report = None
            sources["memory"] = f"{type(exc).__name__}"
        if report is None:
            sources.setdefault("memory", "unavailable")
        else:
            for w in report.get("attention") or []:
                code = str(w.get("code") or "")
                items.append({"kind": "memory", "code": code, "app": w.get("app"), "name": w.get("name") or w.get("app"),
                              "lane": w.get("lane"), "source": w.get("source"), "text": _text(code),
                              "detail": _clip(w.get("detail"), 200) or None, "href": "#hub/knowledge_status"})
        restore = self._facet("app_restore")
        if restore is None:
            sources["restore"] = "unavailable"
        else:
            last = (restore.status() or {}).get("last") or {}
            for row in last.get("items") or []:
                app_id = str(row.get("app") or "")
                if row.get("action") != "failed" or by_id.get(app_id, {}).get("state") in RUNNING_STATES:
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
                if any(i["app"] == app_id and i["kind"] == "restore" for i in items):
                    continue
                items.append({"kind": "keepalive", "code": "keepalive_down", "app": app_id,
                              "name": row.get("name") or app_id, "text": _text("keepalive_down"), "href": "#hub/apps",
                              "launchable": bool(row.get("launchable"))})
        if len(sources) == 3:
            return _Block.unavailable("no_sources", sources=sources)
        out = {"items": items, "count": len(items), **({"partial": sources} if sources else {})}
        return _Block.ok(**out) if items else _Block.empty(**out)

    def _memory(self, apps: list[dict[str, Any]]) -> dict[str, Any]:
        memory = next((a for a in apps if a.get("id") == MEMORY_APP), None)
        if memory is None:
            return _Block.unavailable("memory_missing")
        if memory.get("state") not in OPEN_RUNNING:
            return _Block.unavailable("memory_down")
        if self.clock() < self._no_listing_until:
            return {"state": "unsupported", "reason": "no_listing", "tool": RECENT_TOOL}
        res = self.hub.call_app(MEMORY_APP, RECENT_TOOL, {"limit": MEMORY_LIMIT, "order_by": "recorded_from"},
                                caller="hub", timeout=self.memory_timeout_s)
        inner = _unwrap(res.get("result")) if res.get("ok") else None
        error: Optional[str] = None
        if not res.get("ok"):
            error = str(res.get("error") or "")
        elif isinstance(inner, dict) and inner.get("ok") is False:
            error = str(inner.get("error") or "failed")
        if error is not None:
            lowered = error.lower()
            if (res.get("status") == 404 or "unknown tool" in lowered or "no such tool" in lowered
                    or "tool not found" in lowered):
                self._no_listing_until = self.clock() + UNSUPPORTED_MEMO_S
                return {"state": "unsupported", "reason": "no_listing", "tool": RECENT_TOOL}
            return _Block.unavailable("memory_error", error=_clip(error or f"HTTP {res.get('status')}", 200))
        raw = []
        if isinstance(inner, dict):
            raw = inner.get("items") if isinstance(inner.get("items"), list) else inner.get("hits") or []
        elif isinstance(inner, list):
            raw = inner
        groups: dict[str, dict[str, Any]] = {}
        names = {str(a.get("id")): str(a.get("name") or a.get("id")) for a in apps}
        for hit in raw:
            if not isinstance(hit, dict):
                continue
            uri = str(hit.get("uri") or hit.get("ref") or "").strip()
            m = URI_RE.match(uri)
            if not m:
                continue
            app_id = str(hit.get("by_app") or hit.get("app") or hit.get("source_app") or m.group(1))
            when = next((hit[k] for k in ("recorded_from", "recorded_at", "created_at", "valid_from", "date")
                         if isinstance(hit.get(k), str) and hit[k].strip()), "")
            group = groups.setdefault(app_id, {"app": app_id, "name": names.get(app_id, app_id), "items": [], "more": 0})
            if len(group["items"]) >= MEMORY_PER_APP:
                group["more"] += 1
                continue
            where = resolve(uri, None, apps)
            group["items"].append({
                "uri": uri, "title": _clip(hit.get("title") or uri, TITLE_MAX), "kind": _clip(hit.get("kind"), 40),
                "when": when,
                "open": {k: where.get(k) for k in ("ok", "exact", "app", "app_name", "action", "reason", "note")
                         if k in where}})
        if not groups:
            return _Block.empty()
        return _Block.ok(groups=list(groups.values()), count=sum(len(g["items"]) + g["more"] for g in groups.values()))

    def _freshness(self, knowledge: Callable[[], Optional[dict[str, Any]]]) -> dict[str, Any]:
        report = knowledge()
        if report is None:
            return _Block.unavailable("no_panel")
        central = report.get("mopple") or {}
        if not central.get("registered"):
            return _Block.unavailable("memory_missing")
        if not central.get("running"):
            return _Block.unavailable("memory_down")
        refresh = central.get("refresh") or {}
        if not refresh.get("available"):
            return _Block.unavailable("refresh_unreadable", error=_clip(refresh.get("error"), 200) or None)
        sources = []
        for s in refresh.get("sources") or []:
            codes = list(s.get("attention") or [])
            sources.append({"name": s.get("name"), "last_ok": s.get("last_ok"), "age_s": s.get("age_s"),
                            "every_hours": s.get("every_hours"), "due": bool(s.get("due")), "ok": s.get("ok"),
                            "status": s.get("status"), "late": "refresh_stale" in codes,
                            "failed": "refresh_failed" in codes or "refresh_conflict" in codes})
        sources.sort(key=lambda s: (not (s["late"] or s["failed"]), -(s["age_s"] or 0), str(s["name"])))
        out = {"sources": sources, "late": sum(s["late"] for s in sources), "failed": sum(s["failed"] for s in sources),
               "enabled": refresh.get("enabled"), "running": refresh.get("running"),
               "stale_after_s": report.get("stale_after_s")}
        return _Block.ok(**out) if sources else _Block.empty(**out)

    def _resume(self, apps: list[dict[str, Any]]) -> dict[str, Any]:
        with self._lock:
            enabled = bool(self._store["history"])
            opened = [dict(e) for e in self._store["opened"][:HISTORY_SHOWN]]
            used = dict(self._store["apps"])
        if not enabled:
            return {"state": "off", "items": [], "apps": []}
        names = {str(a.get("id")): a for a in apps}
        for e in opened:
            where = resolve(e["uri"], None, apps)
            e["open"] = {k: where.get(k) for k in ("ok", "exact", "app", "app_name", "action", "reason", "note")
                         if k in where}
            e["app_name"] = str(names.get(e["app"], {}).get("name") or where.get("app_name") or e["app"])
        recent_apps = []
        for app_id, row in sorted(used.items(), key=lambda kv: -kv[1]["last_ts"])[:6]:
            app = names.get(app_id)
            if app is None:
                continue
            recent_apps.append({"id": app_id, "name": app.get("name") or app_id, "state": app.get("state"),
                                "where": app.get("where"), "launchable": bool(app.get("launchable")),
                                "last_ts": row["last_ts"], "count": row["count"]})
        out = {"items": opened, "apps": recent_apps}
        return _Block.ok(**out) if opened or recent_apps else _Block.empty(**out)

    def _apps_block(self, apps: list[dict[str, Any]]) -> dict[str, Any]:
        if not apps:
            return _Block.empty(counts={"running": 0, "stopped": 0, "elsewhere": 0, "total": 0}, shortcuts=[])
        with self._lock:
            used = dict(self._store["apps"])
        keep = self._facet("keepalive")
        kept = keep.apps() if keep is not None else []
        counts = {"running": 0, "stopped": 0, "elsewhere": 0, "total": 0}
        rows = []
        for a in apps:
            if a.get("kind") not in (None, "app", "window-app") or absorbed_host(a.get("family")):
                continue
            where = a.get("where")
            bucket = "elsewhere" if where else "running" if a.get("state") in RUNNING_STATES else "stopped"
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
        events = log.query(since_ts=since, limit=ACTIVITY_SCAN)
        per: dict[str, dict[str, int]] = {}
        for ev in events:
            per.setdefault(str(ev.get("source") or "?"), {}).setdefault(str(ev.get("type") or "?"), 0)
            per[str(ev.get("source") or "?")][str(ev.get("type") or "?")] += 1
        if not per:
            return _Block.empty(window_s=ACTIVITY_WINDOW_S, total=0)
        names = {"hub": "Hub", **{str(a.get("id")): str(a.get("name") or a.get("id")) for a in self._apps()}}
        rows = []
        for source, types in per.items():
            ordered = sorted(types.items(), key=lambda kv: (-kv[1], kv[0]))
            rows.append({"app": source, "name": names.get(source, source), "total": sum(types.values()),
                         "types": [{"type": t, "count": c} for t, c in ordered[:ACTIVITY_TYPES]],
                         "more_types": max(0, len(ordered) - ACTIVITY_TYPES)})
        rows.sort(key=lambda r: (-r["total"], r["app"]))
        return _Block.ok(window_s=ACTIVITY_WINDOW_S, total=len(events), capped=len(events) >= ACTIVITY_SCAN,
                         apps=rows[:ACTIVITY_APPS], more_apps=max(0, len(rows) - ACTIVITY_APPS))

    # -- composition ------------------------------------------------------------------------------------------------------
    def build(self, fresh: bool = False) -> dict[str, Any]:
        """Every block now, in parallel; a block that raises or misses its deadline is ``unavailable`` alone.
        ``fresh`` also asks the memory panel to read the apps again instead of its few-seconds-old report."""
        t0 = time.monotonic()
        pool = ThreadPoolExecutor(max_workers=7, thread_name_prefix="hub-today-home")
        try:
            apps_f = pool.submit(self._apps)
            knowledge_f = pool.submit(self._knowledge, fresh)

            def left() -> float:
                return max(0.05, self.block_deadline_s - (time.monotonic() - t0))

            def apps() -> list[dict[str, Any]]:
                return apps_f.result(timeout=left())

            def knowledge() -> Optional[dict[str, Any]]:
                return knowledge_f.result(timeout=left())

            futures = {
                "attention": pool.submit(lambda: self._attention(knowledge, apps())),
                "memory": pool.submit(lambda: self._memory(apps())),
                "freshness": pool.submit(lambda: self._freshness(knowledge)),
                "resume": pool.submit(lambda: self._resume(apps())),
                "apps": pool.submit(lambda: self._apps_block(apps())),
                "activity": pool.submit(self._activity),
            }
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
        return {"ok": True, "generated_ts": self.clock(), "took_ms": int((time.monotonic() - t0) * 1000),
                "settings": self.settings(), "blocks": blocks}

    def report(self, fresh: bool = False) -> dict[str, Any]:
        cached = self._cache
        if cached and not fresh and time.monotonic() - cached[0] < self.cache_ttl_s:
            return {**cached[1], "cached": True}
        with self._build_lock:
            cached = self._cache
            if cached and not fresh and time.monotonic() - cached[0] < self.cache_ttl_s:
                return {**cached[1], "cached": True}
            data = self.build(fresh)
            self._cache = (time.monotonic(), data)
            return {**data, "cached": False}

    # -- HTTP / tools -----------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE:
            return None
        if req.caller() is None:
            return {"ok": False, "status": 401, "error": "a family bearer token (or the hub's own page) is required"}
        return self.report(fresh=req.q_bool("fresh"))

    def post(self, req: Request) -> Optional[Any]:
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
            "description": "The Hub's front page «Hoy»: what happened and where to carry on / portada del Hub, qué ha "
                           "pasado, por dónde seguir.\nSix blocks, each with its own state: what needs attention (central "
                           "memory warnings, apps the restore could not bring back, keep-alive apps that are down), the "
                           "newest items in the central memory by app (each with where it opens), the freshness of the "
                           "memory's refresh sources, the items and apps opened lately from the Hub, the apps running / "
                           "stopped / on another machine, and the family event bus of the last 24 h as counts of types per "
                           "app. Read only. Keywords: portada, inicio, resumen de la mañana, seguir donde lo dejé, novedades.",
            "inputSchema": {"type": "object", "properties": {
                "fresh": {"type": "boolean", "default": False,
                          "description": "Compose it again instead of the answer cached a few seconds ago."}},
                "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }]

    def handlers(self) -> dict[str, Any]:
        def hub_today_home(args: dict[str, Any]) -> dict[str, Any]:
            fresh = args.get("fresh")
            if isinstance(fresh, str):
                fresh = fresh.strip().lower() in ("1", "true", "yes", "on")
            return self.report(fresh=bool(fresh))
        return {TOOL_NAME: hub_today_home}


__all__ = ["CODES", "TodayHomeFacet"]
