"""The app host: hosted apps are loaded when they are used and leave the memory when they are not.

An app whose manifest says ``x-family.hosted`` can run under one small process, the *front* (``host_front.py``), instead of
as a permanent process of its own. The front keeps the app's port, so nothing that links to the app changes; the app itself
is loaded on the first request (``host_worker.py``) with the shared code of this repository instead of the copy it vendors,
and is closed after a while without use. The repository of the app keeps working on its own, unchanged.

``x-family.hosted`` is ``true``, ``false`` or::

    {"ok": true, "sleep": true, "idle_minutes": 10, "why": {"es": "…", "en": "…"}}

``ok: false`` with ``why`` says the app cannot be hosted. ``sleep: false`` is for an app with work of its own (a clock, a
queue): it is loaded at once, stays loaded and is loaded again if it falls. An app reports work in progress in the
``busy`` field of its health answer, and is never put to sleep while it says so, computes, has child processes or serves
an open request.

The Hub decides which of those apps it hosts (``<data>/app-host.json``: the switch, the idle time and the apps left out). A
hosted app that does not load falls back by itself: first to its vendored library, then to a process of its own.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

from ..atomic import read_json, write_json_atomic
from . import procs
from .facets import Facet, Request, deny_anonymous, deny_unless_hub
from .isolation import passive_error
from .registry import App

logger = logging.getLogger("hoard_hub.app_host")

SERVICE = "hoard-app-host"
FILE_NAME = "app-host.json"
IDLE_MINUTES = 10.0
WATCH_S = 20.0
STATUS_REUSE_S = 1.0
LIBRARY = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
LIBRARY_JS = LIBRARY.parent / "js"
OPTIONS_WITH_VALUE = ("-X", "-W")
NODE_OPTIONS_WITH_VALUE = ("-r", "--require", "--import", "-C", "--conditions")


def declared(app: App) -> dict[str, Any]:
    """The app's ``x-family.hosted``, normalised: ``{ok, declared, sleep, idle_minutes, why}``."""
    raw = app.family.get("hosted") if isinstance(app.family, dict) else None
    block = raw if isinstance(raw, dict) else {}
    minutes = block.get("idle_minutes")
    why = block.get("why")
    return {"declared": raw is not None, "ok": raw is True or bool(block) and block.get("ok", True) is True,
            "sleep": block.get("sleep", True) is not False,
            "idle_minutes": float(minutes) if isinstance(minutes, (int, float)) and minutes > 0 else None,
            "why": why if isinstance(why, dict) else {"es": str(why), "en": str(why)} if why else None}


def python_command(argv: list[str]) -> Optional[tuple[list[str], list[str]]]:
    """``(interpreter options, ["-m", module, …] or [script, …])``; None for anything else (``-c``, an ``.exe``)."""
    flags, rest = [], list(argv)
    while rest and rest[0].startswith("-") and rest[0] != "-m":
        if rest[0].startswith("-c"):
            return None
        flags.append(rest.pop(0))
        if flags[-1] in OPTIONS_WITH_VALUE and rest:
            flags.append(rest.pop(0))
    if rest[:1] == ["-m"] and len(rest) > 1 or rest and rest[0].lower().endswith((".py", ".pyw")):
        return flags, rest
    return None


def node_command(argv: list[str]) -> Optional[tuple[list[str], list[str]]]:
    """The same for ``node``: ``(options, [script, …])``."""
    flags, rest = [], list(argv)
    while rest and rest[0].startswith("-"):
        if rest[0] in ("-e", "--eval", "-p", "--print"):
            return None
        flags.append(rest.pop(0))
        if flags[-1] in NODE_OPTIONS_WITH_VALUE and rest:
            flags.append(rest.pop(0))
    return (flags, rest) if rest and rest[0].lower().endswith((".js", ".mjs", ".cjs")) else None


def app_command(executable: str, argv: list[str]) -> Optional[dict[str, Any]]:
    """What the front needs to run a launch command, ``{kind, flags, argv}``; None when it can only be started as it is."""
    name = os.path.basename(executable).lower()
    kind = "node" if name in ("node", "node.exe") else "python" if name.startswith("python") else ""
    parts = {"node": node_command, "python": python_command}[kind](argv) if kind else None
    return {"kind": kind, "flags": parts[0], "argv": parts[1]} if parts else None


def shared_code(app: App, kind: str) -> dict[str, Any]:
    """Where the shared package is: this repository's, and the folders of the app that vendor it."""
    if kind == "node":
        return {"library_dir": str(LIBRARY_JS), "code_dirs": [os.path.join(app.folder, "server")]}
    from .drift import find_vendored
    return {"library_dir": str(LIBRARY), "code_dirs": sorted({str(copy.parent) for copy in find_vendored(app.folder, LIBRARY)})}


def base_python(python: str) -> Optional[str]:
    """Windows: the interpreter behind a virtual environment's ``python.exe``, which only starts that one and waits."""
    if not procs.IS_WINDOWS:
        return None
    try:
        for line in (Path(python).resolve().parents[1] / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip().lower() == "home":
                found = Path(value.strip()) / "python.exe"
                return str(found) if found.is_file() else None
    except (OSError, IndexError, UnicodeError):
        pass
    return None


class AppHostFacet(Facet):
    id = "app_host"
    ui_scripts = ("app_host.js",)

    def __init__(self, hub: Any):
        super().__init__(hub)
        config = hub.config
        self.path = os.path.join(config.data_dir, FILE_NAME)
        self.folder = os.path.join(config.data_dir, "host")
        raw = read_json(self.path)
        raw = raw if isinstance(raw, dict) else {}
        minutes = raw.get("idle_minutes")
        self.settings: dict[str, Any] = {
            "enabled": raw.get("enabled", True) is not False,
            "idle_minutes": float(minutes) if isinstance(minutes, (int, float)) and minutes > 0 else IDLE_MINUTES,
            "off": sorted({a for a in raw.get("off") or [] if isinstance(a, str)}),
        }
        self.port = raw["port"] if isinstance(raw.get("port"), int) else int(config.port) + 1
        self._lock = threading.RLock()
        self._start_lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._cache: tuple[float, Optional[dict[str, Any]]] = (0.0, None)
        self._opened: dict[str, str] = {}       # app id -> the spec last given to the front
        self._busy: dict[str, str] = {}         # app id -> why the front could not take its port
        self._active = False

    # -- the front -----------------------------------------------------------------------------------------------------
    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _call(self, path: str, body: Optional[dict[str, Any]] = None, timeout: float = 5.0) -> Optional[dict[str, Any]]:
        status, answer = (procs.fetch_json(self.url + path, timeout=timeout) if body is None
                          else procs.fetch_json_post(self.url + path, body, timeout=timeout))
        return answer if status is not None and isinstance(answer, dict) else None

    def _front(self) -> Optional[dict[str, Any]]:
        answer = self._call("/api/health", timeout=2.0)
        return answer if answer and answer.get("service") == SERVICE else None

    def _ensure_front(self) -> bool:
        """Start the front when it is not there. It outlives the Hub, like the apps do."""
        with self._start_lock:
            if self._front() is not None:
                return True
            os.makedirs(self.folder, exist_ok=True)
            os.makedirs(self.hub.config.logs_dir, exist_ok=True)
            log = os.path.join(self.hub.config.logs_dir, "app-host.log")
            from .hub_logging import roll_if_large
            roll_if_large(log)
            env = {k: v for k, v in os.environ.items() if k.upper() not in ("HOARD_HUB_TOKEN", "HOARD_HUB_TOKEN_FILE")}
            python = sys.executable
            if os.path.basename(python).lower() == "pythonw.exe" and os.path.isfile(python[:-5] + ".exe"):
                python = python[:-5] + ".exe"
            base = base_python(python)
            ways = [([python], env)]
            if base:                        # one process instead of the two a virtual environment starts on Windows
                ways.insert(0, ([base], {**env, "__PYVENV_LAUNCHER__": python}))
            with self._lock:
                self._opened.clear()
            for start, variables in ways:
                try:
                    with open(log, "ab") as out:
                        front = procs.spawn_detached(
                            [*start, str(HERE / "host_front.py"), "--port", str(self.port), "--folder", self.folder],
                            cwd=self.folder, env=variables, stdin=procs.subprocess.DEVNULL, stdout=out,
                            stderr=procs.subprocess.STDOUT, close_fds=True, **procs._detached_kwargs(service=True))
                except OSError as exc:
                    logger.warning("the app host could not start: %s", exc)
                    continue
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline and front.poll() is None:
                    if self._front() is not None:
                        return True
                    time.sleep(0.1)
            logger.warning("the app host does not answer on port %s: see %s", self.port, log)
            return False

    def status(self, fresh: bool = False) -> Optional[dict[str, Any]]:
        """What the front says now (one look serves the callers of the same second); None when it is not running."""
        if not self._active:
            return None
        with self._lock:
            at, seen = self._cache
            if not fresh and time.monotonic() - at < STATUS_REUSE_S:
                return seen
            seen = self._call("/status")
            if seen is not None and seen.get("service") != SERVICE:
                seen = None
            self._cache = (time.monotonic(), seen)
            return seen

    def row(self, app_id: str, fresh: bool = False) -> Optional[dict[str, Any]]:
        """The front's row of an app it holds, or None."""
        seen = self.status(fresh)
        return next((r for r in (seen or {}).get("apps") or [] if r.get("id") == app_id), None)

    # -- which apps ----------------------------------------------------------------------------------------------------
    def refusal(self, app: App) -> Optional[dict[str, str]]:
        """Why ``app`` cannot be hosted here (es/en), or None."""
        block = declared(app)
        if block["declared"] and not block["ok"]:
            return block["why"] or {"es": "Su manifiesto pide un proceso propio.", "en": "Its manifest asks for its own process."}
        if app.kind != "app" or app.launch is None or not app.launchable:
            return {"es": "El Hub no sabe arrancarla aquí.", "en": "The Hub cannot start it here."}
        if app.port is None or app.host not in ("127.0.0.1", "localhost"):
            return {"es": "No está en este equipo.", "en": "It is not on this machine."}
        if app_command(app.launch.executable, app.launch.argv) is None:
            return {"es": "No es una app de Python ni de Node.", "en": "It is neither a Python nor a Node app."}
        if not block["declared"]:
            return {"es": "Su manifiesto no dice que pueda alojarse.", "en": "Its manifest does not say it can be hosted."}
        return None

    def hosts(self, app: App) -> bool:
        """Whether the Hub hosts ``app`` (it may be asleep, loaded or not open yet)."""
        return (self._active and self.settings["enabled"] and app.id not in self.settings["off"]
                and self.refusal(app) is None and not self.hub.placement.local_block(app.id))

    def _spec(self, app: App) -> dict[str, Any]:
        launch, block = app.launch, declared(app)
        command = app_command(launch.executable, launch.argv)
        env = self.hub.launch_env(app)
        return {"id": app.id, "name": app.name, "port": app.port, "cwd": launch.cwd, "app_dir": app.folder,
                **command, **shared_code(app, command["kind"]), "python": launch.executable,
                "base_python": base_python(launch.executable) if command["kind"] == "python" else None,
                "env": env, "logs_dir": os.path.abspath(self.hub.config.logs_dir),
                "token_file": app.token_file, "data_dir": app.data_dir, "service": app.expect_service,
                "health": app.health_path, "sleep": block["sleep"],
                "idle_s": round((block["idle_minutes"] or self.settings["idle_minutes"]) * 60),
                "timeout": max(launch.readiness_timeout_s, 20.0)}

    def _open(self, app: App) -> Optional[dict[str, Any]]:
        """Give the app to the front (idempotent)."""
        spec = self._spec(app)
        text = json.dumps(spec, sort_keys=True)
        if self._opened.get(app.id) == text and self.row(app.id) is not None:
            return {"ok": True, "app": app.id}
        answer = self._call("/open", {"app": spec}, timeout=20.0)
        with self._lock:
            self._cache = (0.0, None)
            if answer and answer.get("ok"):
                self._opened[app.id] = text
                self._busy.pop(app.id, None)
            elif answer:
                self._busy[app.id] = str(answer.get("error") or "")
        return answer

    # -- what core.py asks ---------------------------------------------------------------------------------------------
    def start_app(self, app: App, *, load: bool = True) -> Optional[dict[str, Any]]:
        """Open ``app`` and, with ``load``, load it now. None when the usual start must be used instead."""
        if not self._ensure_front():
            return None
        opened = self._open(app)
        if opened is None or not opened.get("ok"):
            return None                     # its port is taken (perhaps by the app itself, on its own): core.py looks into it
        log = os.path.join(self.hub.config.logs_dir, f"{app.id}.log")
        if not load and declared(app)["sleep"]:
            row = self.row(app.id, fresh=True) or {}
            return {"ok": True, "hosted": True, "ready": True, "asleep": row.get("state") == "asleep", "pid": row.get("pid"),
                    "log": log, "detail": "its port answers and the app loads with the first request"}
        answer = self._call("/load", {"id": app.id}, timeout=app.launch.readiness_timeout_s * 3 + 30)
        with self._lock:
            self._cache = (0.0, None)
        if answer is None:
            return None
        return {"ok": bool(answer.get("ok")), "hosted": True, "ready": bool(answer.get("ok")), "pid": answer.get("pid"),
                "log": log, "load_ms": answer.get("ms"), **({"already": True} if answer.get("already") else {}),
                **({"error": answer.get("error"), "log_tail": answer.get("log_tail")} if not answer.get("ok") else {})}

    def stop_app(self, app: App) -> Optional[dict[str, Any]]:
        """Close an app the front holds: its process ends and its port is free. None when the front does not hold it."""
        if self.row(app.id, fresh=True) is None:
            return None
        answer = self._call("/close", {"id": app.id}, timeout=30.0)
        with self._lock:
            self._cache = (0.0, None)
            self._opened.pop(app.id, None)
        if answer is None:
            return {"ok": False, "error": "the app host did not answer"}
        return {"ok": bool(answer.get("ok")), "hosted": True, "pid": answer.get("pid"), "stopped": [answer["pid"]] if answer.get("pid") else [],
                **({"error": answer.get("error")} if not answer.get("ok") else {})}

    def process(self, port: Optional[int]) -> Optional[tuple[bool, Optional[int]]]:
        """For ``procs``: ``(True, pid of the app or None)`` when the front holds ``port``, else None."""
        for row in (self.status() or {}).get("apps") or []:
            if row.get("port") == port:
                return True, row.get("pid")
        return None

    def view(self, app: App) -> Optional[dict[str, Any]]:
        """What an app's row in the snapshot says about being hosted."""
        row = self.row(app.id)
        if row is None:
            return None
        return {k: row.get(k) for k in ("state", "sleep", "idle_s", "unused_s", "open_requests", "library", "loads", "load_ms",
                                        "memory_mb", "error")}

    # -- the watch -----------------------------------------------------------------------------------------------------
    def serve(self) -> bool:
        """Start hosting (only the Hub that serves does). ``HOARD_HUB_APP_HOST=0`` leaves every app on its own."""
        if (getattr(self.hub.config, "isolated", False) or self._thread is not None
                or os.environ.get("HOARD_HUB_APP_HOST", "").strip().lower() in ("0", "off", "false", "no")):
            return False
        self._active = True
        procs.hosted_process, procs.host_pid = self.process, lambda: (self.status() or {}).get("pid")
        self._thread = threading.Thread(target=self._run, name="hoard-hub-app-host", daemon=True)
        self._thread.start()
        return True

    def close(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._active:
            self._active = False
            procs.hosted_process = procs.host_pid = None

    def manifests_changed(self, _app_ids: list[str]) -> None:
        self._wake.set()

    def _run(self) -> None:
        yesterday = self.hub.facet("yesterday")
        while not self._stop.is_set():
            try:
                if yesterday is not None:       # from here on an app may load without the Hub knowing
                    yesterday.before_hosting([app for app in self.hub.apps if self.hosts(app) and self.row(app.id) is None])
                self.sync()
                if yesterday is not None:
                    yesterday.hosted((self.status() or {}).get("apps") or [])
            except Exception:  # noqa: BLE001 - the watch keeps going
                logger.exception("app host pass failed")
            self._wake.wait(WATCH_S)
            self._wake.clear()

    def sync(self) -> list[str]:
        """Every hosted app open at the front, except the ones stopped on purpose; the front itself, alive and current."""
        wanted = [app for app in self.hub.apps if self.hosts(app) and app.family.get("auto_start") is not False
                  and not self.hub.automation_blocked(app.id)]
        held = {row["id"] for row in (self.status(fresh=True) or {}).get("apps") or []}
        left = [app_id for app_id in held if (app := self.hub.get(app_id)) is None or not self.hosts(app)]
        if left:
            for app_id in left:             # switched off, moved to a Spark or gone: its port is free again
                self._call("/close", {"id": app_id}, timeout=30.0)
                self._opened.pop(app_id, None)
        if not wanted and not held:
            return []
        self._renew()
        if not self._ensure_front():
            return []
        for app in wanted:
            if self._stop.is_set():
                break
            with self.hub.start_lock(app.id):
                if not self.hub.automation_blocked(app.id):
                    self._open(app)
        return [app.id for app in wanted]

    def _renew(self) -> None:
        """The host's own code changed: a new front takes over, and the loaded apps join it without a pause of their own."""
        seen = self.status()
        if not seen or not seen.get("code"):
            return
        code = max((HERE / name).stat().st_mtime_ns for name in ("host_front.py", "host_worker.py"))
        if seen["code"] == code or any(r.get("open_requests") for r in seen.get("apps") or []):
            return
        self._call("/quit", {"keep": True})
        for _ in range(50):
            if self._front() is None:
                break
            time.sleep(0.1)
        with self._lock:
            self._opened.clear()
            self._cache = (0.0, None)

    # -- settings, page and tools --------------------------------------------------------------------------------------
    def save(self, **values: Any) -> None:
        with self._lock:
            self.settings.update(values)
            raw = read_json(self.path)
            write_json_atomic(self.path, {**(raw if isinstance(raw, dict) else {}), **self.settings})

    def overview(self) -> dict[str, Any]:
        seen = self.status(fresh=True)
        rows = {r["id"]: r for r in (seen or {}).get("apps") or []}
        apps, others = [], []
        for app in sorted(self.hub.apps, key=lambda a: a.name.lower()):
            why = self.refusal(app)
            if why is not None:
                if app.kind != "mcp-only" and not app.family.get("absorbed_by"):
                    others.append({"id": app.id, "name": app.name, "why": why, "declared": declared(app)["declared"]})
                continue
            row = {k: v for k, v in rows.get(app.id, {}).items() if k != "id"}
            apps.append({"id": app.id, "name": app.name, "hosted": app.id not in self.settings["off"],
                         "sleep": declared(app)["sleep"], "state": row.get("state") or "closed", **row,
                         **({"port_taken": self._busy[app.id]} if app.id in self._busy else {})})
        loaded = [a for a in apps if a["state"] in ("loaded", "alone")]
        return {"ok": True, "enabled": self.settings["enabled"], "active": self._active, "idle_minutes": self.settings["idle_minutes"],
                "front": {k: seen.get(k) for k in ("pid", "port", "started", "memory_mb")} if seen else None,
                "loaded": len(loaded), "asleep": sum(a["state"] == "asleep" for a in apps),
                "memory_mb": round(sum(a.get("memory_mb") or 0 for a in loaded) + ((seen or {}).get("memory_mb") or 0), 1),
                "apps": apps, "own_process": others}

    def change(self, args: dict[str, Any]) -> dict[str, Any]:
        """``{enabled?, idle_minutes?, app?, hosted?, action?: load | sleep}``."""
        if getattr(self.hub.config, "isolated", False):
            return passive_error()
        app = None
        if args.get("app"):
            app = self.hub.get(str(args["app"]))
            if app is None:
                return {"ok": False, "status": 404, "error": f"unknown app: {args['app']}"}
        if isinstance(args.get("enabled"), bool):
            self.save(enabled=args["enabled"])
        if args.get("idle_minutes") is not None:
            try:
                minutes = float(args["idle_minutes"])
            except (TypeError, ValueError):
                minutes = 0
            if not 1 <= minutes <= 1440:
                return {"ok": False, "status": 400, "error": "idle_minutes must be between 1 and 1440"}
            self.save(idle_minutes=minutes)
        if app is not None and isinstance(args.get("hosted"), bool):
            why = self.refusal(app)
            if args["hosted"] and why is not None:
                return {"ok": False, "status": 409, "error": why["en"], "error_es": why["es"]}
            running = procs.health(app).state == "healthy" and self.row(app.id) is None
            off = set(self.settings["off"]) - {app.id} | (set() if args["hosted"] else {app.id})
            self.save(off=sorted(off))
            if args["hosted"] and running:
                self.hub.restart(app.id)            # from its own process to the host
        action = args.get("action")
        if action:
            if app is None or action not in ("load", "sleep"):
                return {"ok": False, "status": 400, "error": "action is load or sleep, with an app"}
            if action == "load":
                started = self.hub.start(app.id, wait=True)
                if not started.get("ok"):
                    return {**started, "status": 409}
            else:
                answer = self._call("/sleep", {"id": app.id}, timeout=30.0)
                if not answer or not answer.get("ok"):
                    return {"ok": False, "status": 409, "error": (answer or {}).get("error") or "the app host did not answer"}
        if self._active and not action:
            self.sync()
        self.hub.invalidate_snapshot()
        return self.overview()

    def get(self, req: Request) -> Optional[Any]:
        if req.path == "/api/app-host":
            return deny_anonymous(req) or self.overview()
        return None

    def post(self, req: Request) -> Optional[Any]:
        if req.path == "/api/app-host":
            return deny_unless_hub(req) or self.change(req.body if isinstance(req.body, dict) else {})
        return None

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [
            {"name": "hub_app_host",
             "description": "The app host: which apps are loaded, which are asleep (they answer on their port and load with the "
                            "first request), how much memory each uses, how long it has been unused, and why the rest keep a "
                            "process of their own. Keywords: anfitrión, apps alojadas, dormida, en reposo, memoria.",
             "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
             "annotations": {"readOnlyHint": True}},
            {"name": "hub_app_host_set",
             "description": "Change the app host: hosted=true|false for one app (false gives it its own permanent process), "
                            "action=load|sleep for one app now, idle_minutes before an unused app goes to sleep, or enabled "
                            "for all of them. Keywords: alojar, dormir app, cargar app, liberar memoria, tiempo de reposo.",
             "inputSchema": {"type": "object", "properties": {
                 "app": {"type": "string"}, "hosted": {"type": "boolean"},
                 "action": {"type": "string", "enum": ["load", "sleep"]},
                 "idle_minutes": {"type": "number", "minimum": 1, "maximum": 1440}, "enabled": {"type": "boolean"}},
                 "additionalProperties": False}},
        ]

    def handlers(self) -> dict[str, Any]:
        def strip(res: dict[str, Any]) -> dict[str, Any]:
            res.pop("status", None)
            return res
        return {"hub_app_host": lambda _a: self.overview(), "hub_app_host_set": lambda a: strip(self.change(a or {}))}


__all__ = ["AppHostFacet", "base_python", "declared", "python_command"]
