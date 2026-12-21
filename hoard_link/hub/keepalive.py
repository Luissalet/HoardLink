"""Apps that live as long as the Hub does.

Some apps do their work on a clock of their own (a discovery feed that syncs
every few hours, a link library that downloads in the background, the
paperwork deadlines): when one of them is down nobody notices until the
work it should have done is missing. The keep-alive list names those apps.
The serving Hub starts them when it comes up and starts them again when
they fall, looking every minute.

* The list lives in ``<data>/keep-alive.json`` (``{"apps": [...]}``); with no
  file it is :data:`DEFAULT_APPS`. The page, the HTTP API and the MCP tools
  add or remove apps.
* An app whose manifest says ``auto_start: false`` and the apps in
  :data:`NEVER` are never kept alive: they start only when the person asks.
* A manual stop by the person (the Hub page) persists across Hub restarts. The
  app stays stopped until someone explicitly starts it again. A stop by an
  agent, a tool, a rule or a restart keeps the app remembered, holds automatic
  starts for a while (``HOARD_HUB_AGENT_STOP_HOLD_S``) and is released when the
  Hub starts; once its hold runs out the watch brings the app back
  (:meth:`KeepAliveFacet.release_agent_stops`).
* The Hub remembers the local apps that were running (``running-apps.json``):
  an app joins when it is started or seen answering and leaves only when it
  is stopped on purpose; an app that falls on its own stays. The serving Hub
  brings them back once at startup through the ``app_restore`` facet (staged,
  reported, ``apps.restore_on_start``). Only the keep-alive selection
  receives ongoing restarts.
* An app on a Spark (placement) or whose port answers as another program is
  left alone. A start that fails waits longer before the next try, up to half
  an hour, so a broken app is not hammered.
* Only the Hub that serves (``python -m hoard_link.hub``) runs the watch: a
  Hub object built by a test or a tool never starts anything. The variable
  ``HOARD_HUB_KEEP_ALIVE=0`` turns the watch off for a whole process (a test
  Hub on another port).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Iterable
from typing import Any, Optional

from ..atomic import read_json, write_json_atomic
from . import lifecycle, procs
from .config import REPO_DIR
from .facets import Facet, Request, deny_anonymous, deny_unless_hub
from .isolation import passive_error
from .voice_identity import equivalent_ids

logger = logging.getLogger("hoard_hub.keepalive")

DEFAULT_APPS = ("darwin", "links", "talos", "kafka", "mopple")
NEVER = frozenset({"baird"})
CHECK_S = 60.0
BOOT_DELAY_S = 3.0
BACKOFF_MAX_S = 1800.0
FILE_NAME = "keep-alive.json"
RUNNING_FILE = "running-apps.json"
#: ``running-apps.json`` written by a Hub that only removes apps on an explicit stop. An older file is topped up
#: once with every app found answering on the first boot pass (the seed).
RUNNING_VERSION = 2


def disabled_by_env(env: Optional[dict[str, str]] = None) -> bool:
    value = (env if env is not None else os.environ).get("HOARD_HUB_KEEP_ALIVE", "")
    return value.strip().lower() in ("0", "off", "false", "no")


class KeepAliveFacet(Facet):
    id = "keepalive"

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.path = os.path.join(hub.config.data_dir, FILE_NAME)
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._state: dict[str, dict[str, Any]] = {}
        self._last_check: Optional[float] = None
        self._apps = self._load()
        self._running_path = os.path.join(hub.config.data_dir, RUNNING_FILE)
        raw = read_json(self._running_path)
        apps = raw.get("apps") if isinstance(raw, dict) else None
        self._running = set(self._clean(apps)) if isinstance(apps, list) else set()
        self._saved_running = self._running.copy()
        version = raw.get("version") if isinstance(raw, dict) else None
        self._seed_pending = not (isinstance(version, int) and version >= RUNNING_VERSION)
        self._seeded: Optional[list[str]] = None
        self._running_revision = 0

    # -- the list -----------------------------------------------------------------------------------------------
    def _load(self) -> list[str]:
        try:
            with open(self.path, encoding="utf-8-sig") as fh:
                raw = json.load(fh)
            apps = raw.get("apps") if isinstance(raw, dict) else None
            if isinstance(apps, list):
                return self._clean(apps)
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            logger.warning("keep-alive list unreadable at %s; using the default list", self.path)
        return list(DEFAULT_APPS)

    @staticmethod
    def _clean(apps: list[Any]) -> list[str]:
        out: list[str] = []
        for a in apps:
            if isinstance(a, str) and a.strip() and a.strip() not in out and a.strip() not in NEVER:
                out.append(a.strip())
        return out

    def _save(self) -> None:
        write_json_atomic(self.path, {"apps": self._apps})

    def apps(self) -> list[str]:
        with self._lock:
            return list(self._apps)

    def refusal(self, app_id: str) -> Optional[str]:
        """Why ``app_id`` cannot be kept alive (None = it can)."""
        if app_id in NEVER:
            return "Esta app solo se arranca a mano: no se mantiene viva."
        app = self.hub.get(app_id)
        if app is None:
            return f"No hay ninguna app «{app_id}» en el catálogo."
        if app.family.get("auto_start") is False:
            return "Su manifiesto pide que solo se arranque a mano (auto_start: false)."
        if not app.launchable:
            return "El Hub no sabe arrancarla: no tiene orden de arranque."
        return None

    def set(self, app_id: str, keep: bool) -> dict[str, Any]:
        if getattr(self.hub.config, "isolated", False):
            return passive_error()
        app_id = str(app_id or "").strip()
        if not app_id:
            return {"ok": False, "error": "falta la app"}
        if keep:
            why = self.refusal(app_id)
            if why:
                return {"ok": False, "app": app_id, "error": why}
        with self._lock:
            if keep and app_id not in self._apps:
                self._apps.append(app_id)
            elif not keep and app_id in self._apps:
                self._apps.remove(app_id)
                self._state.pop(app_id, None)
            self._save()
        invalidate = getattr(self.hub, "invalidate_snapshot", None)
        if invalidate:
            invalidate()                      # the page shows the new mark on its next read
        if keep:
            self._wake.set()                  # a serving Hub brings it up now, not in a minute
        return {"ok": True, "app": app_id, "keep": keep, "apps": self.apps()}

    def record_running(self, app_id: str) -> None:
        if self.refusal(app_id) is None:
            self._update_running(started=(app_id,))

    def record_stopped(self, app_ids: list[str]) -> None:
        self._update_running(stopped=(alias for app_id in app_ids for alias in equivalent_ids(app_id)))

    def remembered(self) -> list[str]:
        """The local apps the Hub remembers as running (what a restore brings back)."""
        with self._lock:
            return sorted(self._running)

    def _update_running(self, started: Iterable[str] = (), stopped: Iterable[str] = (),
                        *, revision: Optional[int] = None, force: bool = False) -> None:
        with self._lock:
            # A sample must not overwrite a newer start or manual stop.
            if revision is not None and revision != self._running_revision:
                return
            self._running_revision += 1
            self._running.difference_update(stopped)
            self._running.update(started)
            if force or self._running != self._saved_running:
                version = 1 if self._seed_pending else RUNNING_VERSION
                try:
                    write_json_atomic(self._running_path, {"apps": sorted(self._running), "version": version})
                except OSError:
                    logger.exception("Could not save the running apps")
                else:
                    self._saved_running = self._running.copy()

    def _local_candidates(self) -> list[Any]:
        excluded = set(self.hub.config.directory_health_excluded_apps)
        return [app for app in self.hub.apps
                if app.port is not None and app.host in ("localhost", "127.0.0.1", "::1") and app.id not in excluded
                and not self.refusal(app.id) and not self.hub.placement.local_block(app.id)]

    def seed(self) -> list[str]:
        """Once per data folder written by an older Hub: add every local app answering now to the remembered set
        and drop the stale manual stop of each (it is running, so the stop no longer holds)."""
        with self._lock:
            if not self._seed_pending:
                return []
        listeners = procs.listening_pids()
        live = [app.id for app in self._local_candidates()
                if app.port in listeners and procs.health(app, listeners).state == "healthy"] if listeners else []
        blocked = [app_id for app_id in live if self.hub.automation_blocked(app_id)]
        if blocked:
            self.hub._manual_stop(blocked, False)
        with self._lock:
            self._seed_pending = False
            self._seeded = sorted(live)
        self._update_running(started=live, force=True)
        logger.info("running apps seeded with %s", ", ".join(live) or "nothing")
        return live

    def _observe_running(self) -> None:
        """Sample local listeners for apps started outside the Hub. Only adds: an app that falls on its own (or
        that a PC restart takes down) stays remembered; only an explicit stop removes it."""
        with self._lock:
            revision = self._running_revision
        listeners = procs.listening_pids()
        if not listeners:
            return  # The serving Hub itself has a listener. The sample is unavailable.
        started, unblocked = set(), []
        for app in self._local_candidates():
            if app.port not in listeners:
                continue
            health = procs.health(app, listeners)
            if health.state != "healthy" or getattr(health, "asleep", False):      # asleep: open at the app host, but nobody has used it
                continue
            if self.hub.automation_blocked(app.id):
                # Stopped by hand, then brought back outside the Hub: count it only when the process began
                # after the stop (a stop that failed leaves the old process answering, and that must not undo it).
                since = self.hub.manual_stop_since(app.id)
                process = procs.find_app_process(app, listeners)
                if since is None or process is None or process.created_at is None or process.created_at <= since + 1:
                    continue
                unblocked.append(app.id)
            started.add(app.id)
        if unblocked:
            self.hub._manual_stop(unblocked, False)
        self._update_running(started, revision=revision)

    def release_agent_stops(self) -> list[str]:
        """Bring back the remembered apps an agent stopped once that stop's hold has run out (one restore pass, one
        try each: a failure is in the restore report and is not retried every minute). Returns the apps it tried."""
        snapshot = getattr(self.hub, "expired_agent_stop_snapshot", None)
        expired = snapshot() if callable(snapshot) else {}
        if not expired:
            return []
        remembered = set(self.remembered())
        wanted = sorted(app_id for app_id in expired if app_id in remembered)
        restore = self.hub.facet("app_restore")
        if wanted and restore is not None:
            res = restore.run("agent-stop-expired", only=wanted, wait=True)
            if res.get("already_running"):
                return []          # a pass is under way; the next look tries again
        self.hub._manual_stop(list(expired), False, expired=expired)
        if wanted:
            logger.info("agent stops ran out; brought back: %s", ", ".join(wanted))
        return wanted

    # -- the watch -----------------------------------------------------------------------------------------------
    @property
    def serving(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def serve(self) -> bool:
        """Start the watch (the serving Hub calls this once it listens). False when it is turned off."""
        if getattr(self.hub.config, "isolated", False) or disabled_by_env() or self.serving:
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="hoard-hub-keepalive", daemon=True)
        self._thread.start()
        return True

    def close(self) -> None:
        self._stop.set()
        self._wake.set()

    def _run(self) -> None:
        from .app_restore import settle_seconds

        if self._stop.wait(max(BOOT_DELAY_S, settle_seconds())):
            return
        try:
            self.seed()
        except Exception:  # noqa: BLE001 - the restore still runs on what was saved
            logger.exception("running apps seed failed")
        restore = self.hub.facet("app_restore")
        if restore is not None and not self._stop.is_set():
            try:
                restore.boot()   # The remembered apps come back before the keep-alive list is looked at.
            except Exception:  # noqa: BLE001 - the watch keeps going
                logger.exception("app restore boot pass failed")
        try:
            self.check(boot=True)
            self._observe_running()
        except Exception:  # noqa: BLE001 - the watch keeps going
            logger.exception("keep-alive boot pass failed")
        while not self._stop.is_set():
            self._wake.wait(CHECK_S)
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                self.check()
                self._observe_running()
                self.release_agent_stops()
            except Exception:  # noqa: BLE001
                logger.exception("keep-alive pass failed")

    def check(self, boot: bool = False) -> list[dict[str, Any]]:
        """Check the keep-alive list (the previous session comes back through the ``app_restore`` facet)."""
        if getattr(self.hub.config, "isolated", False):
            return []
        ids = self.apps()
        done: list[dict[str, Any]] = []
        now = time.time()
        for app_id in ids:
            entry = self._entry(app_id)
            if self.refusal(app_id) or self.hub.placement.local_block(app_id):
                continue
            app = self.hub.get(app_id)
            health = procs.health(app)
            entry["state"] = health.state
            if health.state != "down":
                if health.state == "healthy":
                    entry["attempts"] = 0
                    entry["next_try_ts"] = None
                continue
            if self.hub.automation_blocked(app_id):
                continue
            if entry.get("next_try_ts") and now < entry["next_try_ts"]:
                continue
            res = self.hub.start(app_id, wait=False, automatic=True)
            entry["last_start_ts"] = now
            entry["last_result"] = {k: res.get(k) for k in ("ok", "error", "pid", "already") if k in res}
            entry["starts"] = entry.get("starts", 0) + 1
            # Attempts since it was last seen healthy: 1 min, 2, 4… up to half an hour between tries.
            entry["attempts"] = entry.get("attempts", 0) + 1
            entry["next_try_ts"] = now + min(BACKOFF_MAX_S, CHECK_S * (2 ** (entry["attempts"] - 1)))
            self.hub._safe_emit("hub.keepalive.started", {"app": app_id, "boot": boot, "ok": bool(res.get("ok")),
                                                          "error": res.get("error"), "attempt": entry["attempts"]})
            done.append({"app": app_id, **entry["last_result"]})
        self._last_check = now
        return done

    def _entry(self, app_id: str) -> dict[str, Any]:
        with self._lock:
            return self._state.setdefault(app_id, {"attempts": 0, "starts": 0})

    # -- views ------------------------------------------------------------------------------------------------------
    def status(self, probe: bool = True) -> dict[str, Any]:
        if getattr(self.hub.config, "isolated", False):
            return {"ok": True, "serving": False, "apps": []}
        rows = []
        for app_id in self.apps():
            app = self.hub.get(app_id)
            entry = dict(self._entry(app_id))
            if probe and app is not None:
                entry["state"] = procs.health(app).state
            rows.append({"id": app_id, "name": app.name if app else app_id, "known": app is not None,
                         "refusal": self.refusal(app_id), "placement": self.hub.placement.local_block(app_id),
                         "manually_stopped": self.hub.automation_blocked(app_id), **entry})
        return {"ok": True, "serving": self.serving, "disabled_by_env": disabled_by_env(), "interval_s": CHECK_S,
                "last_check_ts": self._last_check, "apps": rows, "never": sorted(NEVER), "file": self.path}

    def watchdog(self, action: str) -> dict[str, Any]:
        """The Windows task that starts the Hub again when the Hub itself falls (:mod:`watchdog`)."""
        from . import watchdog
        config = self.hub.config
        if getattr(config, "isolated", False):
            return passive_error()
        if action == "status":
            return watchdog.status(config.port, config.data_dir)
        if action == "install":
            own = [] if os.path.abspath(config.data_dir) == os.path.abspath(str(REPO_DIR / "data")) else [
                "--port", str(config.port), "--data-dir", os.path.abspath(config.data_dir)]
            return watchdog.install(config.port, own)
        if action == "uninstall":
            return watchdog.uninstall(config.port)
        return {"ok": False, "status": 400, "error": "action must be status, install or uninstall"}

    def get(self, req: Request) -> Optional[Any]:
        if req.path == "/api/hub-lifecycle":
            return deny_unless_hub(req) or lifecycle.operate(self.hub, "status")
        if req.path == "/api/keep-alive":
            return self.status(probe=not req.q_bool("quick"))
        if req.path == "/api/hub-watchdog":
            return deny_anonymous(req) or self.watchdog("status")
        return None

    def post(self, req: Request) -> Optional[Any]:
        if req.path == "/api/hub-lifecycle":
            return deny_unless_hub(req) or lifecycle.operate(self.hub, req.body.get("action"),
                                                              force=req.body.get("force") is True)
        if req.path == "/api/keep-alive":
            return self.set(req.body.get("app", ""), bool(req.body.get("keep", True)))
        if req.path == "/api/hub-watchdog":
            return deny_unless_hub(req) or self.watchdog(str(req.body.get("action") or "status"))
        return None

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [
            {"name": "hub_keep_alive_status",
             "description": "List the apps the Hub keeps alive: started with the Hub and started again when they fall "
                            "(checked every minute). Shows each one's state, failed starts and whether the person stopped it. "
                            "Keywords: mantener viva, siempre encendida, relanzar, keep alive.",
             "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
             "annotations": {"readOnlyHint": True}},
            {"name": "hub_keep_alive_set",
             "description": "Add an app to the keep-alive list (keep=true: the Hub starts it now and whenever it falls) or remove "
                            "it (keep=false). Apps that must be started by hand (auto_start false) are refused. "
                            "Keywords: mantener viva, dejar de relanzar.",
             "inputSchema": {"type": "object", "properties": {"app": {"type": "string"}, "keep": {"type": "boolean"}},
                             "required": ["app"], "additionalProperties": False}},
            {"name": "hub_lifecycle",
             "description": "Check the Hub without waking it, explicitly start it from local stdio, restart or "
                            "stop the headless Hub when idle. Only stop or restart when requested. "
                            "Check status again for a new generation after restart. Iniciar, reiniciar o parar el Hub.",
             "inputSchema": {"type": "object", "properties": {
                 "action": {"type": "string", "enum": ["status", "start", "restart", "stop"], "default": "status"}},
                 "additionalProperties": False}},
            {"name": "hub_watchdog",
             "description": "The Windows scheduled task that starts the Hub again when the Hub itself falls (it looks every "
                            "2 minutes, opens no window and never stops anything). status says whether it is there and "
                            "what it saw last; install creates or replaces it and uninstall removes it, only when the "
                            "person asks. Keywords: vigilante del hub, que el hub vuelva solo, watchdog.",
             "inputSchema": {"type": "object", "properties": {
                 "action": {"type": "string", "enum": ["status", "install", "uninstall"], "default": "status"}},
                 "additionalProperties": False}},
        ]

    def handlers(self) -> dict[str, Any]:
        return {"hub_keep_alive_status": lambda args: self.status(),
                "hub_keep_alive_set": lambda args: self.set(args.get("app", ""), bool(args.get("keep", True))),
                "hub_lifecycle": lambda args: lifecycle.operate(self.hub, args.get("action", "status")),
                "hub_watchdog": lambda args: self.watchdog(str(args.get("action") or "status"))}
