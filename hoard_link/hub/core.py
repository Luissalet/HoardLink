"""The hub itself: one object the HTTP API, the MCP bridge and the tests
all talk to. Holds the configuration, the scanned apps, and does the
actions; knows nothing about HTTP.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from ipaddress import ip_address
import secrets
import socket
import threading
from urllib.parse import urlsplit
import time
from typing import Any, Callable, Optional

from ..service_contracts import LEGACY_EMBED_IDS, OWNERS, SERVICE_TOOLS
from .. import trace
from . import HUB_VERSION, SERVICE
from .config import HubConfig
from .browser_lanes import LaneArbiter
from .lease import LeaseArbiter
from .profiles import CommandRunner, Profile, parse as parse_profiles
from .registry import App, scan
from . import actions as _actions, audit as _audit, contract, desktop, procs, voice_routing
from .backup import DEFAULT_MAX_FILE_MB, DEFAULT_MAX_SQLITE_MB, BackupStore
from .events import EventLog
from .jobs import Scheduler
from .isolation import passive_error
from .linkchat import LinkService
from .repos import RepoMonitor, RepoSettings
from .rules import RuleEngine
from .faustus import FaustusRuntime
from .travel_state import FROM_DOOR
from .voice_identity import VOICE_APP_ALIASES, equivalent_ids

BACKENDS_CACHE_S = 8.0
FAUSTUS_CACHE_S = 6.0
MEMORY_KEPT_S = 5.0                # what the GPUs hold: older than this another look is taken while the last one is served
MEMORY_OLD_S = 60.0                # and older than this it is waited for
#: Who stopped an app. The person's stop (the Hub page, the tray) holds until the person starts it again and the
#: app leaves the remembered running set. Any other stop (an agent's tool call, a script with the bearer token, a
#: rule, the stop half of a restart) keeps the app remembered and only holds automatic starts for
#: ``HOARD_HUB_AGENT_STOP_HOLD_S`` (30 min by default) or until the Hub restarts; then the app comes back by itself.
STOP_BY_PERSON = "person"
STOP_BY_AGENT = "agent"
#: how long a restart waits for what is left of the old server to let go of its port
RESTART_WAIT_S = 15.0
AGENT_STOP_HOLD_S = 1800.0


def agent_stop_hold_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get("HOARD_HUB_AGENT_STOP_HOLD_S", AGENT_STOP_HOLD_S)))
    except ValueError:
        return AGENT_STOP_HOLD_S


log = logging.getLogger(__name__)



def default_call_reason(caller: str) -> str:
    """The reason the hub gives an app when one of its own steps (or another app) writes through it."""
    who = str(caller or "hub").strip() or "hub"
    if who.startswith("rule:"):
        return f"Automatic step of the Hub rule {who[5:]}"[:300]
    if who.startswith("job:"):
        return f"Automatic step of the Hub job {who[4:]}"[:300]
    if who in ("hub", "hub-tool"):
        return "Automatic step run by the Hub"
    return f"Requested by {who} through the Hub"[:300]


def hosted_module(app: App) -> Optional[tuple[str, str]]:
    """``(host id, module)`` of an app that lives inside another (``x-family.absorbed_by`` without
    ``standalone: true``); None for any other app."""
    family = app.family if isinstance(app.family, dict) else {}
    absorbed = family.get("absorbed_by")
    if not isinstance(absorbed, dict) or not isinstance(absorbed.get("id"), str) or not absorbed["id"].strip():
        return None
    if absorbed.get("standalone", family.get("standalone")) is True:
        return None
    module = absorbed.get("module")
    return absorbed["id"].strip(), module.strip() if isinstance(module, str) else ""


MODULE_OFF_CODES = ("module_disabled", "module_off", "module is off", "module disabled")


def module_off(health: procs.Health) -> bool:
    """True when a host answered a hosted app's route saying that module is switched off (HTTP 409, or an error
    body naming it): the host runs, the hosted app does not."""
    if health.status == 409:
        return True
    body = health.body
    if isinstance(body, dict) and health.status is not None and health.status >= 400:
        text = " ".join(str(body.get(k) or "") for k in ("error", "code", "detail")).lower()
        return any(code in text for code in MODULE_OFF_CODES)
    return False


class Hub:
    def __init__(self, config: Optional[HubConfig] = None, *, gpu_fn: Optional[Callable[[], list[Any]]] = None,
                 fixture_jobs=None):
        self.config = config or HubConfig.load()
        fixture_root = self.config.validate_isolation() if self.config.isolated else None
        self.fixture_root = fixture_root
        self.fixture_jobs = fixture_jobs
        self._apps: dict[str, App] = {}
        self._trace_catalogues: dict[str, tuple[str, str, frozenset[str]]] = {}
        self._snapshot_epoch = object()
        self._lock = threading.RLock()
        # Starts in flight: app id -> (pid, spawned at). A start that is not
        # ready yet must not be spawned a second time (open() right after a
        # no-wait start, a profile and "start all" at once...).
        self._inflight: dict[str, tuple[int, float]] = {}
        self._spawned: dict[str, int] = {}   # app id -> pid of the last process the hub spawned for it
        self._start_locks: dict[str, threading.Lock] = {}
        self._spawned_created: dict[str, float] = {}
        self._adopted_services: dict[str, tuple[int, float]] = {}
        self._stopping_all = threading.Event()
        self._stop_all_lock = threading.Lock()
        self._manual_stops: set[str] = set()
        self._backends_cache: tuple[float, dict[str, Any]] = (0.0, {})
        self._memory_turn = threading.Lock()
        self._memory_seen: tuple[float, Optional[dict[str, Any]]] = (float("-inf"), None)
        self._memory_look: Optional[threading.Event] = None
        self._faustus_cache: tuple[float, dict[str, Any]] = (0.0, {})
        self._faustus_refreshing = threading.Event()
        self.started_at = time.time()
        os.makedirs(self.config.data_dir, exist_ok=True)
        os.makedirs(self.config.logs_dir, exist_ok=True)
        os.makedirs(self.config.profiles_dir, exist_ok=True)
        from .ports import PortAssignments
        self.ports = PortAssignments(os.path.join(self.config.data_dir, "app-ports.json"))
        # When each manual stop was made (an older file has no times: its write time stands in, which is never
        # earlier than the stop itself).
        self._manual_stop_since: dict[str, float] = {}
        self._manual_stop_by: dict[str, str] = {}      # only agent stops are listed; a missing entry is the person's
        try:
            stops_path = os.path.join(self.config.data_dir, "manual-stops.json")
            with open(stops_path, encoding="utf-8") as fh:
                saved = json.load(fh)
            self._manual_stops = set(saved.get("stopped", []))
            since = saved.get("since") if isinstance(saved.get("since"), dict) else {}
            fallback = os.path.getmtime(stops_path)
            self._manual_stop_since = {app_id: float(since[app_id]) if isinstance(since.get(app_id), (int, float))
                                       else fallback for app_id in self._manual_stops}
            by = saved.get("by") if isinstance(saved.get("by"), dict) else {}
            # A stop made by an agent, a tool or a restart only holds while the Hub that took it runs: a Hub that
            # starts brings those apps back (only the person's own stops outlive a Hub restart).
            agent_stops = {app_id for app_id in self._manual_stops if by.get(app_id) == STOP_BY_AGENT}
            self._manual_stops -= agent_stops
            self._manual_stop_since = {k: v for k, v in self._manual_stop_since.items() if k in self._manual_stops}
            if agent_stops:
                log.info("stops made by agents released at start: %s", ", ".join(sorted(agent_stops)))
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        self.faustus_runtime = FaustusRuntime(self.config)
        # Where Faustus, Hermes and Prometheus run (this PC or a Spark, never both): while they are on the Spark no start here.
        from .placement import Placement
        self.placement = Placement(self)
        self.token = self._load_token()
        # The GPU/VRAM lease arbiter: one queue for every app on this machine.
        self.leases = LeaseArbiter(self.config.leases_file, gpu_fn=(lambda: []) if fixture_root else gpu_fn,
                                   headroom_mb=int(self.config.lease_headroom_mb or 0),
                                   protected_gpus=self.config.protected_gpus)
        # Browser lanes: one holder at a time per site / browser profile (Agora #265).
        self.lanes = LaneArbiter(self.config.lanes_file)
        # External commands of the profiles (ComfyUI instances, scripts...).
        # the shared backends (ComfyUI, Ollama, configured servers) any app of
        # the family can start without Faustus: same files as the apps use
        from ..launch import Launcher
        from .local_programs import portable_tool_dirs

        self.launcher = (Launcher(self.config.data_dir, app="hub") if fixture_root
                         else Launcher(app="hub", tool_dirs=portable_tool_dirs(self.config.roots)))
        self.commands = CommandRunner(os.path.join(self.config.data_dir, "commands.json"), self.config.logs_dir)
        # The family's nervous system: the event log every app writes to,
        # rules that react to it, jobs on a clock, and the backup store.
        self.events = EventLog(self.config.events_file, keep=int(self.config.events_keep or 20000),
                               trace_settings=self.config.trace, trace_tools=self._trace_tools)
        self.leases.on_event = self._lease_event
        self.lanes.on_event = self._lane_event
        runner = lambda acts, ctx, caller: _actions.run_all(self, acts, ctx, caller=caller)  # noqa: E731
        self.rules = RuleEngine(self.config.rules_file, self.events, runner, enabled=not self.config.isolated)
        self.jobs = Scheduler(self.config.jobs_file, runner, events=self.events, enabled=not self.config.isolated)
        bk = self.config.backup or {}
        self.backups = BackupStore(self.config.backup_dir, exclude=list(bk.get("exclude") or []),
                                   max_file_mb=float(bk.get("max_file_mb") or DEFAULT_MAX_FILE_MB),
                                   max_sqlite_mb=float(bk.get("max_sqlite_mb") or DEFAULT_MAX_SQLITE_MB),
                                   full_sources=self.backup_sources)
        # The Repos facet: reads the family's git repositories, never changes one. Nothing is scanned until
        # someone asks (the page, a tool, a job); the last snapshot is only loaded from data/repos.json.
        self.repos = RepoMonitor(self.config.data_dir, self._repo_settings, lambda: self.apps,
                                 emit=lambda t, d: self.events.emit(t, d, source="hub"),
                                 lang_fn=lambda: self.config.language)
        # Models for every app (Hoard Link 0.6): chat/vision over HTTP through the hub's own Link.
        self.link = LinkService(self.config, emit=lambda t, d: self.events.emit(t, d, source="hub"),
                                placement=self.placement.state)
        if not self.config.isolated:
            procs._protected_pids()  # warm the ancestor list once, off the request path
        from .manifest_watch import ManifestWatch
        # Manifests edited while the Hub runs are noticed and read again (manifest_watch.py).
        self.manifests = ManifestWatch(self._reload_manifest, self.rescan, enabled=not self.config.isolated)
        self.rescan()
        # Facets (0.7): notifications, spheres, mail, chats, Today, references, search, jobs view, purchases.
        from . import facets as _facets
        self.facets = _facets.load_all(self)
        if not self.config.isolated:
            self.events.start_trace_retention()
            if self.config.jobs_enabled:
                self.jobs.start()
            _facets.start_all(self.facets)

    def facet(self, facet_id: str) -> Any:
        """The facet with that id (``notify``, ``spheres``…) or None."""
        return getattr(self, "_facets_by_id", {}).get(facet_id)

    def _repo_settings(self) -> RepoSettings:
        """The Repos facet's settings: ``hub.json`` ``repos`` plus the hub's own roots and Faustus folder."""
        cfg = RepoSettings.from_config(self.config.repos, self.config.faustus_dir)
        cfg.roots = [*self.config.roots, *cfg.roots]
        return cfg

    def _lease_event(self, kind: str, lease: dict[str, Any]) -> None:
        try:
            self.events.emit("hub.lease." + kind, {k: lease.get(k) for k in ("lease_id", "owner", "purpose", "gpu", "vram_mb")})
        except Exception:  # noqa: BLE001
            pass

    def _lane_event(self, kind: str, lane: dict[str, Any]) -> None:
        try:
            self.events.emit("hub.lane." + kind, {k: lane.get(k) for k in ("lease_id", "holder", "purpose", "domain", "profile", "reason", "forced", "waited_s", "held_s") if lane.get(k) not in (None, "")})
        except Exception:  # noqa: BLE001
            pass

    def emit(self, type: str, data: Optional[dict[str, Any]] = None, *, source: str = "hub") -> Optional[dict[str, Any]]:
        return self.events.emit(type, data, source=source)

    def close(self) -> None:
        from . import facets as _facets
        _facets.close_all(getattr(self, "facets", []))
        if not self.config.isolated:
            try:
                self.placement.link.stop()
            except Exception:  # noqa: BLE001
                pass
        for part in (self.jobs, self.rules, self.link, self.events):
            try:
                part.close()
            except Exception:  # noqa: BLE001
                pass

    # -- token / files -----------------------------------------------------
    def _load_token(self) -> str:
        path = self.config.token_file
        try:
            with open(path, "r", encoding="utf-8") as fh:
                tok = fh.read().strip()
                if tok:
                    return tok
        except OSError:
            pass
        tok = secrets.token_urlsafe(32)
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(tok)
        except OSError:
            pass
        return tok

    def write_url_file(self) -> None:
        try:
            with open(self.config.url_file, "w", encoding="utf-8") as fh:
                fh.write(self.config.url)
        except OSError:
            pass

    # -- apps ---------------------------------------------------------------
    def _launch_overrides(self) -> Optional[dict[str, Any]]:
        """``launch_overrides`` from ``hub.json``, re-read on every rescan so an edit takes
        effect without restarting the hub; the loaded config is the fallback."""
        path = os.path.join(self.config.data_dir, "hub.json")
        try:
            with open(path, "r", encoding="utf-8-sig") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                # Removing the key (or the whole entry) must undo the override
                # too, not leave the last one loaded in memory.
                overrides = raw.get("launch_overrides")
                self.config.launch_overrides = overrides if isinstance(overrides, dict) else {}
        except (OSError, ValueError):
            pass
        value = self.config.launch_overrides
        return value if isinstance(value, dict) and value else None

    def _scan_options(self) -> dict[str, Any]:
        return {"faustus_dir": self.config.faustus_dir, "faustus_python": self.config.faustus_python,
                "icon_dirs": self.config.icon_dirs, "exclude_ids": self.config.exclude_ids + [SERVICE, "hoardhub"],
                "launch_overrides": None if self.config.isolated else self._launch_overrides(),
                "fixture_root": self.fixture_root}

    def rescan(self) -> list[App]:
        from . import registry as _registry
        _registry._icon_cache.clear()  # a rescan must see icons added a moment ago
        apps = scan(self.config.roots, **self._scan_options())
        with self._lock:
            if self.config.isolated:
                from .isolated_apps import isolated_catalog
                apps = isolated_catalog(apps, self.config)
            else:
                self.ports.restore(apps)
            self._apps = {a.id: a for a in apps}
            self._trace_catalogues.clear()
        watch = getattr(self, "manifests", None)
        if watch is not None:
            watch.record(apps)
        if getattr(self, "facets", None) is not None:
            self._manifests_changed([a.id for a in apps], announce=False)
        return apps

    def _reload_manifest(self, app_id: str) -> tuple[bool, str]:
        """Read one app's manifest again and publish it in place of the old reading (``ManifestWatch``)."""
        old = self._apps.get(app_id)
        if old is None or not old.manifest_path:
            return False, "unknown app"
        if old.id == "writer":
            # Writer picks between several folders (the source checkout wins): only a full scan decides that.
            self.rescan()
            return old.id in self._apps, "every root scanned again"
        folder = os.path.dirname(os.path.abspath(old.manifest_path))
        found = scan([folder], **self._scan_options())
        if not found:
            return False, "the manifest has no usable id or app block, or its app is excluded"
        new = found[0]
        if new.id != old.id:
            self.rescan()
            return True, f"the id changed to {new.id}: every root scanned again"
        self.ports.restore([new])
        with self._lock:
            apps = dict(self._apps)
            apps[new.id] = new
            self._apps = apps          # published as a whole, like a rescan
            self._trace_catalogues.pop(app_id, None)
        self.manifests.record_one(new.id, new.manifest_path)
        self._manifests_changed([new.id])
        return True, ""

    def _manifests_changed(self, app_ids: list[str], *, announce: bool = True) -> None:
        """Drop what was derived from the old manifests: the snapshot, and every facet that keeps a view of them."""
        self.invalidate_snapshot()
        for facet in getattr(self, "facets", None) or []:
            hook = getattr(facet, "manifests_changed", None)
            if callable(hook):
                try:
                    hook(list(app_ids))
                except Exception:  # noqa: BLE001 - one facet never keeps the others stale
                    log.exception("facet %s could not drop its view of the manifests", getattr(facet, "id", "?"))
        if announce:
            self._safe_emit("hub.manifest.reloaded", {"apps": list(app_ids)})

    def check_manifests(self, app_ids: Optional[list[str]] = None, *, reason: str = "request") -> list[str]:
        """Compare the manifests of ``app_ids`` (all when None) with the disk now; the ids read again."""
        watch = getattr(self, "manifests", None)
        if watch is None:
            return []
        try:
            return watch.check(app_ids, reason=reason)
        except Exception:  # noqa: BLE001
            log.exception("manifest check failed")
            return []

    @property
    def apps(self) -> list[App]:
        # Rescan publishes a new map as a whole. Readers need no lock while it is prepared.
        return list(self._apps.values())

    @property
    def app_count(self) -> int:
        return len(self._apps)

    def get(self, app_id: str) -> Optional[App]:
        watch = getattr(self, "manifests", None)
        if watch is not None and watch.due():
            watch.maybe_check()
        apps = self._apps
        app = apps.get(app_id)
        if app is not None:
            return app
        alternate = VOICE_APP_ALIASES.get(app_id)
        app = apps.get(alternate) if alternate else None
        if app is not None:
            log.warning("App ID %s resolved to %s during the voice app transition", app_id, app.id)
        return app

    def app_status(self, app: App, listeners: Optional[dict[int, int]] = None,
                   windows: Optional[dict[str, list[dict[str, Any]]]] = None,
                   health: Optional[procs.Health] = None) -> dict[str, Any]:
        if self.config.isolated:
            return {**app.to_dict(), "state": "down", "health": procs.Health("down").to_dict(),
                    "process": None, "windows": [], "stoppable": False, "manually_stopped": False,
                    "log": os.path.join(self.config.logs_dir, f"{app.id}.log")}
        h = health if health is not None else procs.health(app)
        proc = procs.find_app_process(app, listeners)
        if windows is None:
            windows = desktop.list_windows(self.config.profiles_dir)
        state = h.state
        if state == "down" and proc is not None:
            state = "starting"  # a listener with no healthy answer yet
        if state == "healthy":
            state = "running"
        d = app.to_dict()
        d.update({
            "state": state,
            "health": h.to_dict(),
            "process": proc.to_dict() if proc else None,
            "windows": windows.get(app.id, []),
            "log": os.path.join(self.config.logs_dir, f"{app.id}.log"),
            "stoppable": bool(proc) and h.state == "healthy" and not proc.protected,
            "manually_stopped": self.automation_blocked(app.id),
        })
        app_host = self.facet("app_host")
        under_host = app_host.view(app) if app_host is not None else None
        if under_host is not None:
            # Loaded on demand by the app host: an app at rest is available, with no process of its own.
            d["hosted"] = under_host
            d["asleep"] = getattr(h, "asleep", False)
            d["stoppable"] = True
        hosted = hosted_module(app)
        hosted_off = hosted is not None and module_off(h)
        if hosted_off:
            # The host answers, but this module is switched off in it: the hosted app is not running.
            host_id, module = hosted
            d.update({"state": "down", "hosted_off": True, "hosted_in": host_id, "module": module,
                      "health": {**d["health"], "state": "hosted_off",
                                 "detail": f"module {module or app.id} is off in {host_id}"},
                      "stoppable": False})
        travel = self.facet("travel")
        if travel is not None and travel.at_home(app):
            d.update({"state": "down", "where": "PC", "launchable": False, "launch_reason": "Se ha quedado en el PC.", "stoppable": False})
        remote = self._on_spark(app)
        if remote is not None:
            # It runs on the Spark (Ejecutar en): its state is the Spark's, not this PC's empty port. Opened there, managed
            # from the placement control, never started or stopped here.
            d.update({"state": remote["state"], "where": remote["where"], "url": remote["url"] or d.get("url"),
                      "health": {**d["health"], "state": remote["state"], "detail": remote["detail"]},
                      "process": None, "stoppable": False, "launchable": False,
                      "launch_reason": f"Corre en {remote['where']}; se mueve desde «Ejecutar en»."})
        elif procs.IS_WINDOWS and not hosted_off:
            self._adopt_service_process(app, h, proc)
        return d

    def _adopt_service_process(self, app: App, health: procs.Health, process: Optional[procs.ProcInfo]) -> None:
        if (app.kind != "app" or not app.launchable or not app.expect_service or health.state != "healthy"
                or process is None or process.protected or process.created_at is None):
            return
        if app.host != "localhost":
            try:
                if not ip_address(app.host).is_loopback:
                    return
            except ValueError:
                return
        identity = (process.pid, process.created_at)
        with self._lock:
            if self._adopted_services.get(app.id) == identity:
                return
            self._adopted_services[app.id] = identity
        procs.set_tree_priority(*identity, procs.NORMAL_PRIORITY_CLASS)

    SNAPSHOT_REUSE_S = 1.5

    def snapshot(self) -> dict[str, Any]:
        """Several Hub pages, the MCP tools and the copilot all poll this; one probe serves every caller
        that asks within a moment, and concurrent callers wait for the probe already running."""
        watch = getattr(self, "manifests", None)
        if watch is not None and watch.due():
            watch.maybe_check()
        lock = self.__dict__.setdefault("_snapshot_lock", threading.Lock())
        with lock:
            cached = self.__dict__.get("_snapshot_cache")
            if cached and time.monotonic() - cached[0] < self.SNAPSHOT_REUSE_S and cached[1] is self._snapshot_epoch:
                return cached[2]
            epoch = self._snapshot_epoch
            data = self._snapshot_now()
            self._snapshot_cache = (time.monotonic(), epoch, data)
            return data

    def invalidate_snapshot(self) -> None:
        """After an action the next read must probe again, not reuse the moment-old answer."""
        procs.forget_listeners()
        self._snapshot_epoch = object()

    def _snapshot_now(self) -> dict[str, Any]:
        if self.config.isolated:
            apps = [self.app_status(app) for app in self.apps]
            return self._snapshot_data(apps, {}, self.faustus_status())
        apps_now = self.apps
        excluded_apps = self.config.directory_health_excluded_apps
        if not isinstance(excluded_apps, list) or any(
            not isinstance(app_id, str) or not app_id.strip() for app_id in excluded_apps
        ):
            raise ValueError("directory_health_excluded_apps must be a list of app IDs")
        excluded_ids = {app_id.strip().casefold() for app_id in excluded_apps}

        def directory_health(app):
            if app.id.casefold() in excluded_ids:
                return procs.Health("unknown")
            return procs.health(app, listeners)

        # Every probe in parallel: a closed loopback port costs ~1s on
        # Windows, and a dozen of them in a row would make the page crawl.
        with ThreadPoolExecutor(max_workers=max(4, len(apps_now) + 3)) as pool:
            fut_windows = pool.submit(desktop.list_windows, self.config.profiles_dir)
            fut_faustus = pool.submit(self.faustus_status)
            listeners = procs.listening_pids()
            healths = list(pool.map(directory_health, apps_now))
            windows = fut_windows.result()
            faustus = fut_faustus.result()
            apps = list(pool.map(lambda ah: self.app_status(ah[0], listeners, windows, ah[1]), zip(apps_now, healths)))
        for app in apps:
            if app["id"].casefold() in excluded_ids:
                app["health_check_excluded"] = True
        remote_faustus = self.placement.remote_app("faustus")
        if remote_faustus is not None:
            faustus = {**faustus, "where": remote_faustus["where"], "remote_state": remote_faustus["state"],
                       "remote_url": remote_faustus["url"], "remote_detail": remote_faustus["detail"]}
        return self._snapshot_data(apps, windows, faustus)

    def _snapshot_data(self, apps, windows, faustus, *, sampled=True):
        isolated = self.config.isolated
        profiles = self.profiles_status({a["id"]: a["state"] for a in apps}) if sampled else {"profiles": []}
        running = sum(1 for a in apps if a["state"] == "running")
        keepalive = self.facet("keepalive")
        kept = set(keepalive.apps()) if sampled and keepalive is not None and not isolated else set()
        for a in apps:
            a["keep_alive"] = any(app_id in kept for app_id in equivalent_ids(a["id"]))
        sparks = self.facet("sparks")
        return {
            "service": SERVICE,
            "version": HUB_VERSION,
            "apps": apps,
            "counts": {"total": len(apps), "running": running,
                       "windows": sum(len(v) for k, v in windows.items() if not k.startswith("_"))},
            "roots": list(self.config.roots),
            "faustus": faustus,
            "placement": ({"ok": True, "location": "pc", "isolated": True} if isolated
                          else self.placement.status() if sampled else {"ok": False, "location": "unknown"}),
            "sparks": (sparks.view() if sparks is not None and sampled and not isolated else {"ok": True, "checked": None, "sparks": []}),
            "profiles": profiles["profiles"],
            "hub": {"url": self.config.url, "data_dir": self.config.data_dir, "uptime_s": int(time.time() - self.started_at),
                    "browser": desktop.find_browser(self.config.browser) if sampled and not isolated else None,
                    "window_engine": ("headless" if isolated else desktop.window_engine(self.config.window_engine)
                                      if sampled else self.config.window_engine),
                    "psutil": procs._psutil() is not None if sampled else None,
                    "events": self.events.last_id, "rules": len(self.rules.rules), "jobs": len(self.jobs.jobs),
                    "backup_dir": self.backups.root},
        }

    # -- actions --------------------------------------------------------------
    def automation_blocked(self, target: str) -> bool:
        modes = self.facet("modes")
        if modes is not None and any(modes.sleeping(app_id) for app_id in equivalent_ids(target)):
            return True                                # the active mode lets it sleep: only an explicit start wakes it
        with self._lock:
            return self._stopping_all.is_set() or any(app_id in self._manual_stops and not self._agent_hold_over(app_id)
                                                      for app_id in equivalent_ids(target))

    def _agent_hold_over(self, app_id: str) -> bool:
        """True for an agent's stop whose hold has run out (the person's stops never run out)."""
        if getattr(self, "_manual_stop_by", {}).get(app_id) != STOP_BY_AGENT:
            return False
        since = getattr(self, "_manual_stop_since", {}).get(app_id)
        return since is None or time.time() - since >= agent_stop_hold_seconds()

    def stopped_by(self, target: str) -> Optional[str]:
        """``"person"`` or ``"agent"`` for an app stopped on purpose (and still held), else None."""
        with self._lock:
            held = [app_id for app_id in equivalent_ids(target)
                    if app_id in self._manual_stops and not self._agent_hold_over(app_id)]
            if not held:
                return None
            by = getattr(self, "_manual_stop_by", {})
            return STOP_BY_PERSON if any(by.get(app_id) != STOP_BY_AGENT for app_id in held) else STOP_BY_AGENT

    def expired_agent_stops(self) -> list[str]:
        """Apps stopped by an agent whose hold has run out: the keep-alive watch brings them back."""
        return sorted(self.expired_agent_stop_snapshot())

    def expired_agent_stop_snapshot(self) -> dict[str, Optional[float]]:
        """A restore can outlive a stop. Match the timestamp and origin again when it finishes."""
        with self._lock:
            return {key: self._manual_stop_since.get(key) for key in self._manual_stops
                    if self._agent_hold_over(key)}

    def manual_stop_since(self, target: str) -> Optional[float]:
        """When ``target`` (or its alias) was last stopped by hand, or None when it is not."""
        with self._lock:
            times = [getattr(self, "_manual_stop_since", {}).get(app_id) for app_id in equivalent_ids(target)
                     if app_id in self._manual_stops]
        times = [t for t in times if t is not None]
        return max(times) if times else None

    def _manual_stop(self, targets: list[str], stopped: bool = True, *, by: str = STOP_BY_PERSON,
                     expired: Optional[dict[str, Optional[float]]] = None) -> None:
        """Record (or clear) a stop on purpose. ``by="agent"`` keeps the apps remembered as running and holds
        automatic starts only for a while (see :data:`STOP_BY_AGENT`); a person's stop is never downgraded by a
        later agent stop."""
        with self._lock:
            if not hasattr(self, "_manual_stop_since"):
                self._manual_stop_since = {}
            if not hasattr(self, "_manual_stop_by"):
                self._manual_stop_by = {}
            forget: list[str] = []
            if stopped:
                now = time.time()
                for target in targets:
                    person_held = target in self._manual_stops and self._manual_stop_by.get(target) != STOP_BY_AGENT
                    if by == STOP_BY_AGENT and person_held:
                        continue                       # the person's stop stands
                    self._manual_stops.add(target)
                    self._manual_stop_since[target] = now
                    if by == STOP_BY_AGENT:
                        self._manual_stop_by[target] = STOP_BY_AGENT
                    else:
                        self._manual_stop_by.pop(target, None)
                        forget.append(target)
            elif expired is not None:
                # Match exact keys. An equivalent ID may now carry a separate stop by the person.
                stale = [key for key in targets if key in expired and self._agent_hold_over(key)
                         and self._manual_stop_since.get(key) == expired[key]]
                if not stale:
                    return
                self._manual_stops.difference_update(stale)
            else:
                self._manual_stops.difference_update(app_id for target in targets for app_id in equivalent_ids(target))
            self._manual_stop_since = {k: v for k, v in self._manual_stop_since.items() if k in self._manual_stops}
            self._manual_stop_by = {k: v for k, v in self._manual_stop_by.items() if k in self._manual_stops}
            path = os.path.join(self.config.data_dir, "manual-stops.json")
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"stopped": sorted(self._manual_stops),
                           "since": {k: round(v, 3) for k, v in sorted(self._manual_stop_since.items())},
                           "by": dict(sorted(self._manual_stop_by.items()))}, fh)
            os.replace(tmp, path)
            if forget and (watch := self.facet("keepalive")) is not None:
                watch.record_stopped(forget)

    def start(self, app_id: str, wait: bool = True, *, automatic: bool = False) -> dict[str, Any]:
        if self.config.isolated:
            return passive_error()
        app = self.get(app_id)
        if app is None:
            return {"ok": False, "error": f"unknown app: {app_id}"}
        app_id = app.id
        if automatic and app.family.get("auto_start") is False:
            return {"ok": False, "app": app_id, "error": "This app must be started explicitly."}
        elsewhere = self.placement.local_block(app_id) or self._travel_block(app)
        if elsewhere:
            return {"ok": False, "app": app_id, "error": elsewhere, "placement": True}
        with self._lock:
            lock = self._start_locks.setdefault(app_id, threading.RLock())
        with lock:  # one start per app at a time
            if self._stopping_all.is_set() or (automatic and self.automation_blocked(app_id)):
                return {"ok": False, "app": app_id, "error": "manually stopped; start it explicitly to resume"}
            if not automatic:
                self._manual_stop([app_id], False)
            yesterday = self.facet("yesterday")
            if yesterday is not None:
                yesterday.before_start(app)     # the first time with a newer version, its photo gets the last it did
            app_host = self.facet("app_host")
            res = (app_host.start_app(app, load=not automatic) if app_host is not None and app_host.hosts(app) else None)
            pending = self._pending_start(app) if res is None else None
            if res is not None:
                pass                    # loaded by the app host, or open there and waiting for its first request
            elif pending is not None:
                res = self._await_ready(app, pending) if wait else {"ok": True, "already": True, "pid": pending,
                                                                       "detail": "already starting"}
            else:
                allocation = self.ports.prepare(app, self.apps, self.config.port)
                if not allocation.get("ok"):
                    return dict(allocation, app=app_id)
                launch_app = app
                if app.launch:
                    launch_app = replace(app, launch=replace(app.launch, env=self.launch_env(app)))
                res = procs.start_app(launch_app, self.config.logs_dir, wait=wait)
                if allocation.get("previous_port"):
                    res.update(previous_port=allocation["previous_port"], port=allocation["port"])
                if res.get("ok") and res.get("pid"):
                    with self._lock:
                        self._spawned[app_id] = int(res["pid"])
                        created = procs.proc_info(int(res["pid"])).created_at
                        if created is not None:
                            self._spawned_created[app_id] = created
                        if not res.get("ready"):
                            self._inflight[app_id] = (int(res["pid"]), time.time())
            if res.get("ok") and not res.get("pid"):
                # "already running/starting" (e.g. it became healthy while a
                # slow probe ran): name the process that serves it.
                res["pid"] = self._running_pid(app)
            if res.get("ok"):
                with self._lock:
                    if automatic:
                        expired = self.expired_agent_stop_snapshot()
                        if expired:
                            self._manual_stop(list(equivalent_ids(app_id)), False, expired=expired)
                    watch = self.facet("keepalive")
                    if watch is not None and not self.automation_blocked(app_id):
                        watch.record_running(app_id)
        res["app"] = app_id
        if res.get("ok") and not res.get("already"):
            self._safe_emit("hub.app.started", {"app": app_id, "pid": res.get("pid"), "ready": res.get("ready")})
        if yesterday is not None:
            yesterday.started(app, res)         # and one that does not start three times in a row goes back
        return res


    def launch_env(self, app: App) -> dict[str, Optional[str]]:
        """The variables ``app`` is started with, on its own or under the app host (None removes one)."""
        env = dict(app.launch.env) if app.launch else {}
        if app.id == "vulcan" and (programs := self.facet("local_programs")):
            env.update(programs.vulcan_blender_env() or {})
        if app.id == "writer":
            env["HOARD_HUB_DATA_DIR"] = self.config.data_dir
        return procs.app_launch_env(env, self.config.url, app_id=app.id)

    def _travel_block(self, app: App) -> Optional[str]:
        """Why a trip keeps ``app`` from starting here (its data is on the other side, or on its way)."""
        travel = self.facet("travel")
        if travel is None:
            return None
        return "Se ha quedado en el PC." if travel.at_home(app) else travel.blocks(app.id)

    def start_lock(self, app_id: str) -> Any:
        """The lock that serialises starting, stopping and opening one app."""
        with self._lock:
            return self._start_locks.setdefault(app_id, threading.RLock())

    def _safe_emit(self, type: str, data: dict[str, Any]) -> None:
        try:
            self.events.emit(type, data)
        except Exception:  # noqa: BLE001
            pass

    def _running_pid(self, app: App) -> Optional[int]:
        """The pid the hub spawned for ``app`` when it still runs (on Windows a
        venv python.exe is a launcher whose child listens, so prefer the
        spawned one), else whoever listens on the app's port, else None."""
        with self._lock:
            pid = self._spawned.get(app.id)
        if pid is not None and procs.pid_running(pid):
            return pid
        proc = procs.find_app_process(app)
        return proc.pid if proc else None

    def _spawned_process(self, app_id: str) -> Optional[procs.ProcInfo]:
        with self._lock:
            pid = self._spawned.get(app_id)
            created = self._spawned_created.get(app_id)
        if pid is None or created is None or not procs.pid_running(pid):
            return None
        process = procs.proc_info(pid)
        if process.created_at is not None and abs(process.created_at - created) < .01:
            return process
        return None

    def _pending_start(self, app: App) -> Optional[int]:
        """Pid of a start of ``app`` that is still booting, else None."""
        with self._lock:
            rec = self._inflight.get(app.id)
        if rec is None:
            return None
        pid, t0 = rec
        timeout = app.launch.readiness_timeout_s if app.launch else 30.0
        if time.time() - t0 > timeout or not procs.pid_running(pid) or procs.health(app).state == "healthy":
            with self._lock:
                self._inflight.pop(app.id, None)
            return None
        return pid

    def _await_ready(self, app: App, pid: int) -> dict[str, Any]:
        timeout = app.launch.readiness_timeout_s if app.launch else 30.0
        deadline = time.time() + timeout
        while time.time() < deadline:
            h = procs.health(app)
            if h.state == "healthy":
                with self._lock:
                    self._inflight.pop(app.id, None)
                return {"ok": True, "pid": pid, "ready": True, "health": h.to_dict(), "detail": "was already starting"}
            if not procs.pid_running(pid):
                with self._lock:
                    self._inflight.pop(app.id, None)
                return {"ok": False, "pid": pid, "error": "the process that was starting exited",
                        "log_tail": procs.tail(os.path.join(self.config.logs_dir, f"{app.id}.log"), 30)}
            time.sleep(0.5)
        return {"ok": True, "pid": pid, "ready": False, "detail": f"not ready after {timeout:.0f}s (still starting?)"}

    def stop(self, app_id: str, *, by: str = STOP_BY_PERSON) -> dict[str, Any]:
        """Stop an app on purpose. ``by`` says who: the person (the page, the tray) or an agent (a tool call, a
        script with the bearer token, a rule, a restart): see :data:`STOP_BY_AGENT`."""
        if self.config.isolated:
            return passive_error()
        app = self.get(app_id)
        if app is None:
            return {"ok": False, "error": f"unknown app: {app_id}"}
        app_id = app.id
        by = STOP_BY_AGENT if by == STOP_BY_AGENT else STOP_BY_PERSON
        # Record intent before probing/killing: a queued recovery rule must not undo it.
        record = (lambda: self._manual_stop([app_id], by=by)) if by == STOP_BY_AGENT else (lambda: self._manual_stop([app_id]))
        record()
        with self._lock:
            lock = self._start_locks.setdefault(app_id, threading.RLock())
        with lock:
            record()
            self._stopping_by = {**getattr(self, "_stopping_by", {}), app_id: by}   # named in hub.app.stopped
            try:
                res = self._stop_app(app)
            finally:
                self._stopping_by = {k: v for k, v in self._stopping_by.items() if k != app_id}
            return res

    def _stop_app(self, app: App) -> dict[str, Any]:
        app_id = app.id
        app_host = self.facet("app_host")
        hosted = app_host.stop_app(app) if app_host is not None else None
        if hosted is not None:
            desktop.close_windows(app_id, self.config.profiles_dir)
            if hosted.get("ok"):
                by = getattr(self, "_stopping_by", {}).get(app_id)
                self._safe_emit("hub.app.stopped", {"app": app_id, "pid": hosted.get("pid"), **({"by": by} if by else {})})
            return {**hosted, "app": app_id}
        h = procs.health(app)
        proc = procs.find_app_process(app)
        tracked = self._spawned_process(app_id)
        owned = tracked is not None
        if tracked is not None:
            proc = tracked  # stop the launcher too, including a server still booting

        # The remembered running set changes only on an explicit stop (``stop`` records it through _manual_stop):
        # an automatic restart that goes through here must not make the app forget it should be running.
        if proc is None:
            desktop.close_windows(app_id, self.config.profiles_dir)
            return {"ok": True, "app": app_id, "detail": "not running"}
        if h.state == "foreign":
            return {"ok": False, "app": app_id, "error": "refusing: " + h.detail}
        if h.state == "down" and not owned:
            # Something listens but does not answer: only stop it when it is
            # clearly this app (its folder in the command line / cwd).
            folder = app.folder.lower()
            if folder not in (proc.cmdline or "").lower() and folder != (proc.cwd or "").lower():
                return {"ok": False, "app": app_id,
                        "error": f"port {app.port} is held by pid {proc.pid} ({proc.name}) which does not look like {app.name}"}
        res = procs.terminate_tree(proc.pid, created_at=proc.created_at)
        res["app"] = app_id
        res["pid"] = proc.pid
        # Its windows are pointless without the server behind them.
        desktop.close_windows(app_id, self.config.profiles_dir)
        if res.get("ok"):
            with self._lock:
                self._inflight.pop(app_id, None)
                self._spawned.pop(app_id, None)
                self._spawned_created.pop(app_id, None)
            by = getattr(self, "_stopping_by", {}).get(app_id)
            self._safe_emit("hub.app.stopped", {"app": app_id, "pid": proc.pid, **({"by": by} if by else {})})
        return res

    def restart(self, app_id: str, *, automatic: bool = False) -> dict[str, Any]:
        """Stop then start. An app that declares native module switches gets the ones that were on put back on."""
        if self.config.isolated:
            return passive_error()
        production = self.facet("production")
        app = self.get(app_id)
        if app is not None:
            app_id = app.id
            if self.check_manifests([app_id], reason="restart"):
                app = self.get(app_id)          # restarted with what its manifest says now
        before = None
        if production is not None and app is not None and app.family.get("module_controls"):
            try:
                before = production.remember_modules(app_id) if procs.health(app).state == "healthy" else None
            except Exception:  # noqa: BLE001 - a restart is never held back by what it could not read
                before = None
        result = self._restart(app_id, automatic=automatic)
        if before is not None and "stopped" in result and not result.get("skipped"):
            try:
                result["modules"] = production.restore_modules(app_id, before, started=bool(result.get("ok")))
            except Exception as exc:  # noqa: BLE001 - the restart itself succeeded; say what the restore did not
                result["modules"] = {"before": before["rows"], "after": None, "restored": [], "unread_before": before["errors"],
                                     "failed": [{"error": f"{type(exc).__name__}: {exc}", "error_es": f"{type(exc).__name__}: {exc}"}],
                                     "message": {"es": "No se pudieron restaurar los módulos tras el reinicio.",
                                                 "en": "The modules could not be restored after the restart."}}
        return result

    @staticmethod
    def _can_restart(app: Optional[App], stopped: dict[str, Any]) -> bool:
        """A slow descendant need not keep a stopped server offline."""
        if stopped.get("ok"):
            return True
        pid = stopped.get("pid")
        if (not app or not app.port or not stopped.get("remaining")
                or not pid or pid not in stopped.get("stopped", ()) or procs.pid_running(pid)):
            return False
        if app.host not in ("127.0.0.1", "localhost", "::1"):
            return False
        try:
            with socket.socket(socket.AF_INET6 if app.host == "::1" else socket.AF_INET) as probe:
                probe.bind((app.host, app.port))
        except OSError:
            return False
        return True

    def _ready_to_restart(self, app: Optional[App], stopped: dict[str, Any]) -> bool:
        """Like :meth:`_can_restart`, giving what is still dying ``RESTART_WAIT_S`` to let go of the port: a child that
        takes three seconds instead of two must not leave the app off."""
        deadline = time.monotonic() + RESTART_WAIT_S
        while not self._can_restart(app, stopped):
            if not stopped.get("remaining") or time.monotonic() >= deadline:
                return False
            time.sleep(0.2)
        return True

    def _restart(self, app_id: str, *, automatic: bool = False) -> dict[str, Any]:
        if automatic:
            app = self.get(app_id)
            if app is None:
                return {"ok": False, "error": f"unknown app: {app_id}"}
            app_id = app.id
            if app.family.get("auto_start") is False:
                return {"ok": True, "app": app_id, "skipped": True, "reason": "This app must be started explicitly."}
            with self._lock:
                lock = self._start_locks.setdefault(app_id, threading.RLock())
            with lock:
                if self.automation_blocked(app_id):
                    return {"ok": False, "error": "manually stopped; start it explicitly to resume"}
                busy = self.work_in_progress(app)
                if busy:
                    # A watchdog or a rule never cuts a job in half: the app says what it is doing and the restart waits
                    # for the next look (an explicit restart still goes through).
                    return {"ok": True, "app": app_id, "skipped": True, "busy": busy,
                            "reason": "work in progress; not restarted automatically"}
                stopped = self._stop_app(app)
                if not self._ready_to_restart(app, stopped):
                    return stopped
                started = self.start(app_id, automatic=True)
                started["stopped"] = stopped
                return started
        # The stop half of a restart is never the person stopping the app: it stays remembered as running.
        stopped = self.stop(app_id, by=STOP_BY_AGENT)
        if not self._ready_to_restart(self.get(app_id), stopped):
            return stopped
        time.sleep(0.5)
        started = self.start(app_id, automatic=automatic)
        started["stopped"] = stopped
        return started

    @staticmethod
    def work_in_progress(app: App) -> Optional[dict[str, Any]]:
        """What the app reports as work in progress in its own ``/api/health`` (``busy``), or None.

        An app that is mid-job (a video digest, a download) says so there; a supervisor that restarts it would throw that
        work away. Only the app's own answer counts: an app that does not report ``busy`` is never held back."""
        try:
            status, body = procs.fetch_json(app.health_url(), timeout=3.0)
        except Exception:  # noqa: BLE001 - an app that does not answer is not "busy", it is down
            return None
        if status is None or not isinstance(body, dict):
            return None
        busy = body.get("busy")
        if isinstance(busy, dict) and busy.get("working"):
            return busy
        return None

    def open(self, app_id: str, mode: str = "window", autostart: bool = True, *, automatic: bool = False) -> dict[str, Any]:
        if self.config.isolated:
            return passive_error()
        if (app := self.get(app_id)) is not None:
            app_id = app.id
        with self._lock:
            lock = self._start_locks.setdefault(app_id, threading.RLock())
        # The stop uses this same lock and closes windows after a pending open finishes.
        with lock:
            return self._open_app(app_id, mode, autostart, automatic=automatic)

    def _open_app(self, app_id: str, mode: str, autostart: bool, *, automatic: bool = False) -> dict[str, Any]:
        if self._stopping_all.is_set() or (automatic and self.automation_blocked(app_id)):
            return {"ok": False, "error": "manually stopped; start it explicitly to resume"}
        app = self.get(app_id)
        if app is None:
            return {"ok": False, "error": f"unknown app: {app_id}"}

        def focus_window(target: App, state: str) -> dict[str, Any]:
            from .open_uri import deliver_open, open_route_of
            route = open_route_of(target.family)
            if route is None:
                return {"ok": False, "app": target.id, "mode": "app", "error": "app has no open_route to focus its window"}
            return {**deliver_open(target, route, {}, state), "app": target.id}

        away = getattr(self.placement, "here", False) or FROM_DOOR.get()
        if mode == "page" and not away and app.kind == "window-app":
            return {"ok": False, "app": app_id, "code": "only_here", "error": f"{app.name} solo se abre en su ordenador / {app.name} only opens on its own computer"}
        if away or mode == "page":
            # Whoever asks is not at this machine: they open it in their own page, at the address that reaches it.
            if self._on_spark(app) is None and procs.health(app).state != "healthy":
                started = self.start(app_id, wait=True, automatic=automatic)
                if not started.get("ok"):
                    return {**started, "app": app_id}
            return {"ok": True, "app": app_id, "mode": "url", "url": self.reachable(app).url + "/", "name": app.name,
                    **({"offline": True} if app.family.get("offline") is True else {})}      # the phone may go there again without a connection
        remote = self._on_spark(app)
        if remote is not None and remote["url"]:
            # Running on the Spark: open it there (its tailnet address) instead of starting a second copy here.
            if app.kind == "window-app":
                res = focus_window(replace(app, url=remote["url"]), remote["state"])
            elif mode == "browser":
                res = desktop.open_in_browser(remote["url"])
            else:
                res = desktop.open_window(remote["url"], app.id, self.config.profiles_dir, browser=self.config.browser,
                                          size=(int(self.config.window_size[0]), int(self.config.window_size[1])),
                                          engine=self.config.window_engine, name=app.name, icon=app.icon_path, home=remote["url"])
            res.update(app=app_id, where=remote["where"])
            return res
        h = procs.health(app)
        started: Optional[dict[str, Any]] = None
        if h.state == "down" and autostart and app.launchable:
            started = self.start(app_id, wait=True, automatic=automatic)
            if not started.get("ok"):
                started["app"] = app_id
                return started
            if app.kind == "window-app":
                return started  # the exe opens its own window
        elif h.state == "down" and not app.launchable:
            return {"ok": False, "app": app_id, "detail": app.launch_reason,
                    "error": f"{app.name} está parada y no se puede encender desde aquí / {app.name} is stopped and cannot be started here"}
        if app.kind == "window-app":
            return focus_window(app, h.state)
        if mode == "browser":
            res = desktop.open_in_browser(app.url)
        else:
            res = desktop.open_window(app.url, app.id, self.config.profiles_dir, browser=self.config.browser,
                                      size=(int(self.config.window_size[0]), int(self.config.window_size[1])),
                                      engine=self.config.window_engine, name=app.name, icon=app.icon_path, home=app.url)
        res["app"] = app_id
        if started:
            res["started"] = started
        return res

    def close_windows(self, app_id: str) -> dict[str, Any]:
        if self.config.isolated:
            return passive_error()
        if (app := self.get(app_id)) is not None:
            app_id = app.id
        res = desktop.close_windows(app_id, self.config.profiles_dir)
        res["app"] = app_id
        return res

    def open_folder(self, app_id: str) -> dict[str, Any]:
        app = self.get(app_id)
        if app is None:
            return {"ok": False, "error": f"unknown app: {app_id}"}
        if self.config.isolated:
            return {"ok": True, "path": app.folder, "mode": "headless"}
        return desktop.open_folder(app.folder)

    def open_repo_folder(self, name: str) -> dict[str, Any]:
        """Open a scanned repository's folder in the file manager (only ones the Repos facet knows)."""
        rec, candidates = self.repos.find(name)
        if rec is None:
            return {"ok": False, "error": f"unknown repo: {name}", "candidates": candidates}
        if self.config.isolated:
            return {"ok": True, "path": rec["path"], "repo": rec["name"], "mode": "headless"}
        res = desktop.open_folder(rec["path"])
        res["repo"] = rec["name"]
        return res

    def log_tail(self, app_id: str, lines: int = 80) -> dict[str, Any]:
        app = self.get(app_id)
        if app is None:
            return {"ok": False, "error": f"unknown app: {app_id}"}
        path = os.path.join(self.config.logs_dir, f"{app.id}.log")
        return {"ok": True, "app": app_id, "path": path, "lines": procs.tail(path, lines)}

    def start_all(self, *, automatic: bool = False) -> dict[str, Any]:
        if self.config.isolated:
            return passive_error()
        results = [self.start(a.id, wait=False, automatic=automatic) for a in self.apps
                   if a.launchable and a.family.get("auto_start") is not False and not self.placement.local_block(a.id)]   # the ones running on a Spark are not "down"
        faustus = (self.faustus_start(automatic=automatic)
                   if self.faustus_runtime.available() and not self.placement.local_block("faustus") else {"ok": True, "skipped": True})
        return {"ok": all(r.get("ok") for r in results) and faustus["ok"], "results": results, "faustus": faustus}

    def stop_all(self, *, by: str = STOP_BY_PERSON) -> dict[str, Any]:
        if self.config.isolated:
            return passive_error()
        with self._stop_all_lock:
            self._stopping_all.set()
            try:
                apps = self.apps
                targets = ([a.id for a in apps] + ["faustus"] + ["profile:" + name for name in self.profiles()] +
                           ["service:" + svc.id for svc in self.launcher.services()])
                self._manual_stop(targets, by=by) if by == STOP_BY_AGENT else self._manual_stop(targets)
                origin = {"by": by} if by == STOP_BY_AGENT else {}
                faustus = self.faustus_stop(**origin) if self.faustus_runtime.available() else {"ok": True, "skipped": True}
                with ThreadPoolExecutor(max_workers=8) as pool:
                    results = list(pool.map(lambda a: self.stop(a.id, by=by) if by == STOP_BY_AGENT else self.stop(a.id), apps))
                commands = [self.commands.stop(c) for p in self.profiles().values() for c in p.commands]
                services = [self.service_stop(s["id"], **origin) for s in self.launcher.statuses()
                            if s.get("stoppable") or s.get("state") in ("running", "starting")]
                all_results = results + commands + services + [faustus]
                return {"ok": all(r.get("ok") for r in all_results), "results": results,
                        "commands": commands, "services": services, "faustus": faustus}
            finally:
                self._stopping_all.clear()

    # -- profiles -------------------------------------------------------------
    def profiles(self) -> dict[str, Profile]:
        with self._lock:
            return parse_profiles(self.config.read_profiles())[0]

    def profile_patch(self, name, apps=None, desktop=None):
        from .profile_editor import patch
        return patch(self, name, {} if apps is None else apps, {} if desktop is None else desktop)

    def profiles_status(self, app_states: Optional[dict[str, str]] = None) -> dict[str, Any]:
        """Every profile with the state of each member. ``app_states``
        (id -> state, from a snapshot) avoids probing the apps twice."""
        with self._lock:
            profiles, problems = parse_profiles(self.config.read_profiles())
        if self.config.isolated:
            return {"ok": True, "profiles": [], "problems": problems}
        if app_states is None:
            wanted = {a for p in profiles.values() for a in p.members}
            apps = [a for a in self.apps if any(app_id in wanted for app_id in equivalent_ids(a.id))]
            with ThreadPoolExecutor(max_workers=max(2, len(apps))) as pool:
                healths = list(pool.map(procs.health, apps))
            app_states = {a.id: ("running" if h.state == "healthy" else h.state) for a, h in zip(apps, healths)}
        cmds = [c for p in profiles.values() for c in p.commands]
        with ThreadPoolExecutor(max_workers=max(2, len(cmds))) as pool:
            cmd_status = dict(zip([c.id for c in cmds], pool.map(self.commands.status, cmds)))
        out = []
        for p in profiles.values():
            members = []
            for app_id in p.members:
                app = self.get(app_id)
                state = app_states.get(app.id, app_states.get(app_id, "down")) if app else "unknown"
                members.append({"id": app_id, "kind": "app", "name": app.name if app else app_id,
                                "state": state, "desktop": app_id in p.desktop})
            members += [{"id": c.id, "kind": "command", "name": c.name, "state": cmd_status[c.id]["state"],
                         "pid": cmd_status[c.id]["pid"], "health": c.health} for c in p.commands]
            total = len(members)
            running = sum(1 for m in members if m["state"] == "running")
            state = "empty" if not total else ("running" if running == total else ("partial" if running else "stopped"))
            out.append({"name": p.name, "state": state, "running": running, "total": total, "members": members,
                        "apps": list(p.apps), "desktop": list(p.desktop), "commands": [c.to_dict() for c in p.commands]})
        return {"ok": True, "profiles": out, "problems": problems}

    def profile_status(self, name: str) -> dict[str, Any]:
        for p in self.profiles_status()["profiles"]:
            if p["name"] == name:
                return dict(p, ok=True)
        return {"ok": False, "error": f"unknown profile: {name}", "profiles": list(self.profiles())}

    def profile_start(self, name: str, *, automatic: bool = False, startup: bool = False) -> dict[str, Any]:
        """Start the profile's apps and commands together (not waiting for
        each), then open its desktop apps as windows (that waits for them)."""
        if self.config.isolated:
            return passive_error()
        p = self.profiles().get(name)
        if p is None:
            return {"ok": False, "error": f"unknown profile: {name}", "profiles": list(self.profiles())}
        automatic = automatic or startup
        members = p.members
        if automatic:
            members = [a for a in members if (app := self.get(a)) is None or app.family.get("auto_start") is not False]
        if self._stopping_all.is_set() or (automatic and
                (self.automation_blocked("profile:" + name) or any(self.automation_blocked(a) for a in members))):
            return {"ok": False, "error": "profile was manually stopped; start it explicitly to resume"}
        if not automatic:
            self._manual_stop(["profile:" + name], False)
        unknown = [a for a in members if self.get(a) is None]
        known = [a for a in members if a not in unknown]
        # A desktop app is started by open() itself (which waits for it to be
        # ready before opening the window); starting it here too would race.
        plain = [a for a in known if a not in p.desktop]
        desktop = [a for a in known if a in p.desktop]
        n = max(2, len(known) + len(p.commands))
        with ThreadPoolExecutor(max_workers=n) as pool:
            fut_apps = [pool.submit(self.start, a, False, automatic=automatic) for a in plain]
            fut_cmds = [pool.submit(self.commands.start, c) for c in p.commands]
            fut_desk = [pool.submit(self.open, a, "window", True, automatic=automatic) for a in desktop]
            app_res = [f.result() for f in fut_apps]
            cmd_res = [f.result() for f in fut_cmds]
            desk_res = [f.result() for f in fut_desk]
        results = app_res + cmd_res + desk_res
        return {"ok": not unknown and all(r.get("ok") for r in results), "profile": name,
                "apps": app_res, "commands": cmd_res, "desktop": desk_res,
                "unknown": unknown, **({"error": "unknown apps: " + ", ".join(unknown)} if unknown else {})}

    def profile_stop(self, name: str, *, by: str = STOP_BY_PERSON) -> dict[str, Any]:
        if self.config.isolated:
            return passive_error()
        p = self.profiles().get(name)
        if p is None:
            return {"ok": False, "error": f"unknown profile: {name}", "profiles": list(self.profiles())}
        self._manual_stop(["profile:" + name], by=by)
        cmd_res = [self.commands.stop(c) for c in p.commands]
        app_res = [self.stop(a, by=by) for a in p.members if self.get(a) is not None]
        results = cmd_res + app_res
        errors = [r.get("error") for r in results if not r.get("ok")]
        return {"ok": not errors, "profile": name, "apps": app_res, "commands": cmd_res,
                **({"error": "; ".join(str(e) for e in errors)} if errors else {})}

    # -- the family: calls between apps, backups, audit -------------------------
    def guest(self, app_id: str) -> Any:
        """The facet that stands for a program which is not an app (Blender), or None."""
        return next((f for f in getattr(self, "facets", None) or [] if f.guest and f.guest["id"] == app_id), None)

    def call_app(self, app_id: str, tool: str, arguments: Optional[dict[str, Any]] = None, *,
                 caller: str = "hub", timeout: float = 120.0, reason: Optional[str] = None,
                 agent: Optional[str] = None, session: Optional[str] = None) -> dict[str, Any]:
        """Route shared tools while preserving explicit calls to unrelated app tools."""
        context = {"caller": caller, "timeout": timeout, "reason": reason, "agent": agent, "session": session}
        tool = str(tool or "").strip()
        guest = self.guest(app_id)
        if guest is not None:
            run = guest.handlers().get(tool)
            if run is None:
                return {"ok": False, "app": app_id, "tool": tool, "status": 404, "error": f"unknown tool: {tool}"}
            result = run(arguments if isinstance(arguments, dict) else {})
            return {"ok": True, "app": app_id, "tool": tool, "result": result}
        if app_id in LEGACY_EMBED_IDS and tool in SERVICE_TOOLS["embed"]:
            owner = OWNERS["embed"]
            res = self._call_app_direct(owner, tool, arguments, **context)
            return {**res, "service_owner": owner}
        service = voice_routing.requested_service(app_id, tool)
        fallback_service = self._service_with_fallback(app_id, tool)
        if fallback_service is not None:
            return self._call_with_fallback(fallback_service, app_id, tool, arguments, context)
        if service is not None:
            return voice_routing.call(
                self, service, app_id, tool, arguments if isinstance(arguments, dict) else {}, caller,
                lambda owner, name, args: self._call_app_direct(owner, name, args, **context),
            )
        return self._call_app_direct(app_id, tool, arguments, **context)

    # -- family services with an always-on fallback -------------------------------------------------------------
    # A family service whose owner lives inside a desktop app can have a windowless
    # app that serves the same tools with the same model (manifest ``x-family.service_fallback: "<service>"``). Its
    # tools go to the owner while the owner answers and to the fallback otherwise, so the service never depends on a
    # window being open. Only read-only tools are listed in such a service, so trying the fallback after an owner that
    # failed to answer never does the work twice.

    def service_fallback_app(self, service: str) -> Optional[App]:
        """The app that serves ``service`` when its owner does not (``x-family.service_fallback``), or None."""
        if service == "embed":
            return None  # An old fallback manifest must never change the model behind an index.
        return next((a for a in self.apps
                     if (getattr(a, "family", None) or {}).get("service_fallback") == service), None)

    def _service_with_fallback(self, app_id: str, tool: str) -> Optional[str]:
        app = self.get(app_id)
        target = app.id if app is not None else app_id
        for service, owner in OWNERS.items():
            if owner == target and tool in SERVICE_TOOLS.get(service, ()) and self.service_fallback_app(service) is not None:
                return service
        return None

    def _listening(self, app: Optional[App]) -> Optional[bool]:
        """Whether something listens on ``app``'s local port now (None when that cannot be told)."""
        if app is None or app.port is None:
            return None
        try:
            procs.forget_listeners()
            listeners = procs.listening_pids()
        except Exception:  # noqa: BLE001 - unknown, not down
            return None
        return (app.port in listeners) if listeners else None

    def service_served_by(self, app_id: str, *, owner_running: Optional[bool] = None) -> Optional[str]:
        """Report a healthy fallback even if the owner's host port is shared with a disabled module."""
        app = self.get(app_id)
        if app is None or owner_running:
            return None

        def healthy(candidate: App) -> bool:
            if self._listening(candidate) is False:
                return False
            sample = procs.health(candidate)
            return sample.state == "healthy" and sample.status is not None and 200 <= sample.status < 300

        for service, owner in OWNERS.items():
            fallback = self.service_fallback_app(service) if owner == app.id else None
            if fallback is None or (owner_running is None and healthy(app)):
                continue
            if healthy(fallback):
                return fallback.id
        return None

    def _call_with_fallback(self, service: str, app_id: str, tool: str, arguments: Optional[dict[str, Any]],
                            context: dict[str, Any]) -> dict[str, Any]:
        owner = self.get(app_id)
        fallback = self.service_fallback_app(service)
        if owner is not None and self._listening(owner) is not False:
            res = self._call_app_direct(owner.id, tool, arguments, **context)
            failed_to_serve = not res.get("ok") and (res.get("status") is None or res.get("status") in (404, 409, 502, 503)
                                                     or any(c in str(res.get("error") or "").lower() for c in MODULE_OFF_CODES))
            if res.get("ok") or not failed_to_serve or fallback is None:
                return {**res, "service_owner": owner.id}
        if fallback is None:
            return self._call_app_direct(app_id, tool, arguments, **context)
        if self._listening(fallback) is False and fallback.launchable and not self.automation_blocked(fallback.id):
            self.start(fallback.id, wait=True, automatic=True)     # kept alive anyway; this covers the first call
        res = self._call_app_direct(fallback.id, tool, arguments, **context)
        return {**res, "service_owner": fallback.id, "service_fallback_for": app_id}

    def _call_app_direct(self, app_id: str, tool: str, arguments: Optional[dict[str, Any]] = None, *,
                         caller: str = "hub", timeout: float = 120.0, reason: Optional[str] = None,
                         agent: Optional[str] = None, session: Optional[str] = None) -> dict[str, Any]:
        """Run a tool of one app with that app's own token (the proxy).

        Apps with accountable agents refuse writes without a ``reason``. The hub's own steps (rules, jobs, purchases,
        search, media flows) and the calls other apps make through the hub get a default reason that names the
        caller (or the agent named by ``X-Agent-Id``); an agent using ``hub_call_app`` (caller ``hub-tool``) must give its
        own, so it is told why it is asked when it forgets."""
        app = self.get(app_id)
        if app is None:
            return {"ok": False, "error": f"unknown app: {app_id}", "apps": [a.id for a in self.apps]}
        app_id = app.id
        args = arguments if isinstance(arguments, dict) else {}
        shelf = self.facet("skills")
        if shelf is not None and tool in ("skills_list", "skill_read"):
            return shelf.proxy_read(app, tool, args)
        app = self.reachable(app)
        if not app.url:
            return {"ok": False, "app": app_id, "error": app.launch_reason, "status": 409}
        if args.get("_mode") or args.get("_proposal"):
            from .proposals import check_call
            refused, args = check_call(self, app, tool, args)
            if refused is not None:
                return refused
        stalled = self.facet("stalled_calls")
        held = stalled.admit(app, tool, args, caller) if stalled is not None else None
        if held is not None:
            return held
        given = reason if isinstance(reason, str) and reason.strip() else args.get("reason")
        if not (isinstance(given, str) and given.strip()) and caller != "hub-tool":
            given = default_call_reason(agent if agent and agent != caller else caller)
        trace_allowed = not trace.current_header() or self.events.trace_enabled(caller, app_id)
        live_map = self.facet("live_map")
        going = live_map.call_began(app_id, tool, caller) if live_map is not None else 0
        try:
            with nullcontext() if trace_allowed else trace.incoming(None):
                res = contract.call_app(app, tool, args, timeout=timeout, caller=caller,
                                        reason=given if isinstance(given, str) else None,
                                        agent=agent or caller, session=session)
        finally:
            if live_map is not None:
                live_map.call_ended(going)
        if stalled is not None:
            stalled.record(app, tool, args, caller, res)
        self._safe_emit("hub.call", {"app": app_id, "tool": tool, "ok": res.get("ok"), "ms": res.get("ms"),
                                     "caller": caller, "contract": res.get("contract"), "error": res.get("error")})
        return res

    def _trace_tools(self, app_id: str) -> Optional[frozenset[str]]:
        """Read only registered manifests and catalogues already seen by app_tools."""
        with self._lock:
            app = self._apps.get(app_id) or self._apps.get(VOICE_APP_ALIASES.get(app_id))
            if app is None:
                return None
            cached = self._trace_catalogues.get(app.id)
        check = app.family.get("link_check")
        check = check if isinstance(check, dict) else {}
        names = check.get("tools")
        tools = {name for name in names if trace.is_name(name)} if isinstance(names, list) else set()
        health = check.get("health_tool")
        if trace.is_name(health):
            tools.add(health)
        if cached is not None and cached[:2] == (app.url, app.token_file):
            tools.update(cached[2])
        return frozenset(tools)

    def app_tools(self, app_id: str) -> dict[str, Any]:
        app = self.get(app_id)
        if app is None and app_id in LEGACY_EMBED_IDS:
            # Service-only aliases must never expose unrelated tools or launch controls.
            owner = OWNERS["embed"]
            catalog = self.app_tools(owner)
            if not catalog.get("ok"):
                return catalog
            return {**catalog, "app": app_id, "service_owner": owner, "instructions": "",
                    "tools": [t for t in catalog["tools"] if isinstance(t, dict) and t.get("name") in SERVICE_TOOLS["embed"]]}
        if app is None:
            return {"ok": False, "error": f"unknown app: {app_id}"}
        app = self.reachable(app)
        if not app.url:
            return {"ok": False, "app": app_id, "error": app.launch_reason, "status": 409}
        result = contract.app_tools(app)
        rows = result.get("tools")
        if result.get("ok") and isinstance(rows, list):
            names = frozenset(row["name"] for row in rows[:2000]
                              if isinstance(row, dict) and trace.is_name(row.get("name")))
            with self._lock:
                if self._apps.get(app.id) is app:
                    self._trace_catalogues[app.id] = (app.url, app.token_file, names)
            toolbox = self.facet("toolbox")
            if toolbox is not None:
                toolbox.keep(app.id, result)
        return result

    def _on_spark(self, app: App) -> Optional[dict[str, Any]]:
        """Where ``app`` runs while it is on a Spark («Ejecutar en»), or None when it runs here. A module that lives
        inside another app moves with its host: the host's state and machine, and its own path at the host's address."""
        remote = self.placement.remote_app(app.id)
        if remote is None and (travel := self.facet("travel")) is not None:
            remote = travel.elsewhere(app.id)          # it travelled and has not come back yet
        hosted = hosted_module(app) if remote is None else None
        host = self.placement.remote_app(hosted[0]) if hosted is not None else None
        if host is None:
            return remote
        parts, own = urlsplit(str(host.get("url") or "")), urlsplit(app.url or "")
        known = bool(parts.scheme and parts.netloc)
        return {**host, "url": f"{parts.scheme}://{parts.netloc}{own.path}" if known else ""}

    def reachable(self, app: App) -> App:
        """``app`` with the address that reaches it now: while it runs on a Spark («Ejecutar en»), the published
        address there instead of this PC's empty port (with the module's path when it lives inside the app that
        moved); otherwise ``app`` itself."""
        try:
            remote = self._on_spark(app) if getattr(self, "placement", None) is not None else None
        except Exception:  # noqa: BLE001 - the placement state is advisory here
            remote = None
        if not remote or not remote.get("url"):
            return app
        parts = urlsplit(remote["url"])
        if not parts.scheme or not parts.netloc:
            return app
        path = parts.path.rstrip("/") if hosted_module(app) is not None else ""
        return replace(app, url=f"{parts.scheme}://{parts.netloc}{path}")

    def token_owner(self, token: str, claimed: str = "") -> Optional[str]:
        owner = contract.token_owner(token, self.apps, self.token, claimed)
        if owner is None and token:
            # A listed instance of an app (another data folder) speaks as that app.
            inst = self.facet("instances")
            if inst is not None:
                owner = inst.owner(token)
        return owner

    def backup_sources(self, only: Optional[list[str]] = None) -> dict[str, str]:
        plan = self.backup_source_inventory(only)
        if plan["source_errors"]:
            raise ValueError("; ".join(e["error"] for e in plan["source_errors"]))
        return plan["sources"]

    def backup_source_inventory(self, only: Optional[list[str]] = None) -> dict[str, Any]:
        from .backup_sources import inventory
        return inventory(self.apps, self.config.data_dir, only)

    def backup_run(self, apps: Optional[list[str]] = None, label: str = "") -> dict[str, Any]:
        plan = self.backup_source_inventory(apps)
        if plan["source_errors"]:
            return {"ok": False, "error": "; ".join(e["error"] for e in plan["source_errors"]),
                    "source_errors": plan["source_errors"]}
        sources = plan["sources"]
        unknown = [a for a in (apps or []) if a not in sources]
        if unknown:
            return {"ok": False, "error": "unknown apps: " + ", ".join(unknown)}
        res = self.backups.snapshot(sources, label=label, full=not apps)
        if res.get("ok") or res.get("snapshot"):
            self._safe_emit("hub.backup.done" if res.get("ok") else "hub.backup.failed",
                            {"snapshot": res.get("snapshot"), "apps": sorted(sources), "files": res.get("totals", {}).get("files"),
                             "new_bytes": res.get("totals", {}).get("new_bytes"),
                             "errors": res.get("totals", {}).get("errors"),
                             "sqlite_omitted": res.get("sqlite_omitted", 0)})
        return res

    def backup_restore(self, snapshot: str, app_id: str, *, dest: Optional[str] = None, in_place: bool = False) -> dict[str, Any]:
        restore_options = {}
        if app_id == "atlas-files":
            error = "restore shared files into a separate folder outside the original storage roots"
            if in_place:
                return {"ok": False, "error": error}
            from pathlib import Path
            from .backup_sources import read_shared_root
            atlas = self.get("atlas")
            try:
                current = read_shared_root(atlas.data_dir) if atlas and atlas.data_dir else None
            except (OSError, ValueError, TypeError):
                current = None

            def destination_guard(destination, original):
                try:
                    target = Path(destination).resolve()
                    for folder in (original, current):
                        if folder and Path(folder).is_absolute():
                            root = Path(folder).resolve()
                            if target.is_relative_to(root) or root.is_relative_to(target):
                                return error
                except (OSError, ValueError, RuntimeError):
                    return "invalid restore destination"
                return None

            restore_options["destination_guard"] = destination_guard
        running: Optional[bool] = None
        if in_place:
            app = self.get(app_id)
            running = app is not None and procs.health(app).state == "healthy"
        res = self.backups.restore(snapshot, app_id, dest=dest, in_place=in_place, app_running=running, **restore_options)
        self._safe_emit("hub.backup.restored" if res.get("ok") else "hub.backup.restore_failed",
                        {"snapshot": snapshot, "app": app_id, "dest": res.get("dest"), "in_place": in_place, "error": res.get("error")})
        return res

    def family_audit(self, probe: bool = True) -> dict[str, Any]:
        if self.config.isolated:
            return passive_error()
        return _audit.audit(self.apps, self.config.url, probe=probe)

    # -- surroundings ---------------------------------------------------------
    def faustus_status(self) -> dict[str, Any]:
        """Cached: a Faustus busy with a long model turn can take seconds to
        answer its health check, and that must never slow the hub's own
        page. The first call probes synchronously; later calls return the
        last answer and refresh it in the background when it is older than
        ``FAUSTUS_CACHE_S``."""
        if self.config.isolated:
            return {"reachable": False, "url": None, "status": None, "body": None,
                    "available": False, "startable": False, "stoppable": False, "manually_stopped": False}
        ts, cached = self._faustus_cache
        age = time.time() - ts
        if cached and age < FAUSTUS_CACHE_S:
            return cached
        if cached:
            if not self._faustus_refreshing.is_set():
                self._faustus_refreshing.set()
                threading.Thread(target=self._refresh_faustus, name="hoard-hub-faustus", daemon=True).start()
            return cached
        return self._refresh_faustus()

    def _refresh_faustus(self) -> dict[str, Any]:
        result = {"reachable": False, "url": self.config.faustus_urls[0] if self.config.faustus_urls else None,
                  "status": None, "body": None}
        try:
            for url in self.config.faustus_urls:
                status, body = procs.fetch_json(url.rstrip("/") + "/api/health", timeout=3.0)
                if status is not None:
                    result = {"reachable": status < 500, "url": url, "status": status,
                              "body": body if isinstance(body, dict) else None}
                    break
        finally:
            if not result["reachable"]:
                # A Faustus whose health check times out while its port is still held is busy, not off:
                # offering Start there would launch a second server against the same port.
                try:
                    port = urlsplit(result["url"] or "").port
                    pid = procs.listening_pids().get(port) if port else None
                except Exception:  # noqa: BLE001
                    pid = None
                if pid:
                    result.update(listening=True, pid=pid)
            result.update(available=self.faustus_runtime.available(),
                          manually_stopped=self.automation_blocked("faustus"))
            result["startable"] = (result["available"] and not result["reachable"] and not result.get("listening")
                                   and not self.placement.local_block("faustus"))
            result["stoppable"] = result["available"]
            self._faustus_cache = (time.time(), result)
            self._faustus_refreshing.clear()
        return result

    def faustus_start(self, *, automatic: bool = False) -> dict[str, Any]:
        if self.config.isolated:
            return passive_error()
        with self._lock:
            lock = self._start_locks.setdefault("faustus", threading.RLock())
        elsewhere = self.placement.local_block("faustus")
        if elsewhere:
            return {"ok": False, "error": elsewhere, "placement": True}
        with lock:
            if self._stopping_all.is_set() or (automatic and self.automation_blocked("faustus")):
                return {"ok": False, "error": "stop all is still in progress"}
            self._manual_stop(["faustus"], False)
            self.faustus_runtime.prepare_start()
            res = self.faustus_runtime.run("start")
            self._faustus_cache = (0.0, {})
            if res.get("ok"):
                self._safe_emit("hub.faustus.started", {"port": res.get("port")})
            return res

    def faustus_stop(self, *, by: str = STOP_BY_PERSON) -> dict[str, Any]:
        if self.config.isolated:
            return passive_error()
        if getattr(self.placement, "here", False):
            return {"ok": True, "skipped": True, "detail": "Faustus has its own service on this Spark"}
        self._manual_stop(["faustus"], by=by)
        self.faustus_runtime.cancel_start()
        with self._lock:
            lock = self._start_locks.setdefault("faustus", threading.RLock())
        with lock:
            self._manual_stop(["faustus"], by=by)
            res = self.faustus_runtime.run("stop-all")
            self._faustus_cache = (0.0, {})
            if res.get("ok"):
                self._safe_emit("hub.faustus.stopped", {})
            return res

    def services(self) -> dict[str, Any]:
        """Local backend servers (ComfyUI, Ollama, backends.json commands):
        running, down or startable, who started them."""
        if self.config.isolated:
            return {"ok": True, "isolated": True, "items": [], "gpus": [], "config_path": ""}
        from ..launch import list_gpus

        items = self.launcher.statuses()
        return {"ok": True, "items": items, "gpus": list_gpus(), "config_path": str(self.launcher.config_path)}

    def gpu_memory(self) -> dict[str, Any]:
        if self.config.isolated:
            return passive_error()
        from ..launch import memory

        return {"ok": True, **memory(self.launcher)}

    def gpu_memory_seen(self) -> dict[str, Any]:
        """The same for the pages, which ask whenever an app starts or stops: the last look, while another is taken when it is
        old. One look at a time: each runs ``nvidia-smi`` and reads every process, and a page has few connections to wait with."""
        with self._memory_turn:
            at, kept = self._memory_seen
            if time.monotonic() - at > MEMORY_KEPT_S and self._memory_look is None:
                self._memory_look = threading.Event()
                threading.Thread(target=self._look_at_memory, args=(self._memory_look,), name="hub-gpu-memory", daemon=True).start()
            look = self._memory_look
        if look is not None and (kept is None or time.monotonic() - at > MEMORY_OLD_S):
            look.wait(20.0)
            kept = self._memory_seen[1]
        return kept or {"ok": False, "error": "La memoria no se ha podido leer / the memory could not be read"}

    def _look_at_memory(self, done: threading.Event) -> None:
        try:
            found = self.gpu_memory()
        except Exception:  # noqa: BLE001 - the last look stays
            log.warning("the GPU memory could not be read", exc_info=True)
            found = self._memory_seen[1]
        with self._memory_turn:
            self._memory_seen, self._memory_look = (time.monotonic(), found), None
        done.set()

    def service_start(self, service_id: str, gpu: Any = None, wait_s: float = 0.0, *,
                      automatic: bool = False, lease_id: str | None = None,
                      work_lease_id: str | None = None) -> dict[str, Any]:
        if self.config.isolated:
            return passive_error()
        if self._stopping_all.is_set() or (automatic and self.automation_blocked("service:" + service_id)):
            return {"ok": False, "error": "stop all is still in progress"}
        self._manual_stop(["service:" + service_id], False)
        service_id = str(service_id or "")
        wait_s = max(0.0, min(float(wait_s or 0), 300.0))
        if service_id == "comfyui" or service_id.startswith(("comfyui@", "comfyui:")):
            from .service_leases import start_comfy

            res = start_comfy(self.launcher, self.leases, service_id, gpu, wait_s,
                              lease_id=lease_id, work_lease_id=work_lease_id)
        elif lease_id or work_lease_id:
            return {"ok": False, "service": service_id,
                    "error": "This service cannot attach a GPU lease / Este servicio no admite una reserva de GPU"}
        else:
            res = self.launcher.start(service_id, gpu=gpu, wait_s=wait_s)
        if res.get("ok"):
            self._backends_cache = (0.0, None)
            try:
                self.events.emit("hub.service.started", {"service": res.get("service"), "gpu": res.get("gpu"),
                                                         "already": bool(res.get("already"))}, source="hub")
            except Exception:  # noqa: BLE001 - the bus is best effort
                pass
        return res

    def service_stop(self, service_id: str, *, expected_pid: int | None = None, by: str = STOP_BY_PERSON) -> dict[str, Any]:
        if self.config.isolated:
            return passive_error()
        with self.launcher._lock:
            if expected_pid is not None:
                try:
                    owned = self.launcher._owned(self.launcher.get(service_id).id)
                except KeyError:
                    owned = None
                if not owned or owned["pid"] != expected_pid:
                    return {"ok": False, "service": service_id,
                            "error": "The original service process has changed / El proceso original del servicio ha cambiado"}
            self._manual_stop(["service:" + service_id], by=by)
            res = self.launcher.stop(str(service_id or ""))
        if res.get("ok"):
            if service_id == "comfyui" or service_id.startswith(("comfyui@", "comfyui:")):
                self.leases.status()  # release the reservation for the exited process
            self._backends_cache = (0.0, None)
            try:
                self.events.emit("hub.service.stopped", {"service": res.get("service")}, source="hub")
            except Exception:  # noqa: BLE001
                pass
        return res

    def backends(self, force: bool = False) -> dict[str, Any]:
        if self.config.isolated:
            return {"ok": True, "isolated": True, "capabilities": {}, "gpus": []}
        ts, cached = self._backends_cache
        if not force and cached and time.time() - ts < BACKENDS_CACHE_S:
            return cached
        result = _backends_now(self.config)
        self._backends_cache = (time.time(), result)
        return result


def _backends_now(config: HubConfig) -> dict[str, Any]:
    """What Hoard Link resolves for every capability right now, plus GPU
    free memory — the library used for what it is for."""
    try:
        from hoard_link import CAPABILITIES, Link, LinkConfig, gpu_free_mb
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"hoard_link not importable: {exc}", "capabilities": {}}

    async def run() -> dict[str, Any]:
        cfg = LinkConfig.load(None, app="hoard-hub")
        cfg = LinkConfig(app="hoard-hub", only_resident=True, faustus_urls=tuple(config.faustus_urls),
                         faustus_token=cfg.faustus_token, comfy_url=cfg.comfy_url, capabilities=cfg.capabilities,
                         use_routes=cfg.use_routes, routes_file=cfg.routes_file)
        async with Link(cfg) as link:
            status = await link.status()
        return {cap: status[cap] for cap in CAPABILITIES}

    try:
        caps = asyncio.run(run())
        ok = True
        error = None
    except Exception as exc:  # noqa: BLE001
        caps, ok, error = {}, False, str(exc)
    gpus: list[dict[str, Any]] = []
    try:
        for g in gpu_free_mb():
            gpus.append({"index": getattr(g, "index", None), "name": getattr(g, "name", ""),
                         "free_mb": getattr(g, "free_mb", None), "total_mb": getattr(g, "total_mb", None)})
    except Exception:  # noqa: BLE001
        gpus = []
    return {"ok": ok, "error": error, "capabilities": caps, "gpus": gpus, "checked_at": time.time()}


def _invalidating(method):
    import functools

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        finally:
            self.invalidate_snapshot()
    return wrapper


# Every state-changing action makes the next snapshot probe again instead of reusing the shared one.
for _name in ("start", "stop", "restart", "open", "close_windows", "start_all", "stop_all", "faustus_start",
              "faustus_stop", "rescan"):
    setattr(Hub, _name, _invalidating(getattr(Hub, _name)))
del _name
