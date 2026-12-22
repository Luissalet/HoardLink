"""``python -m hoard_link.hub`` — start the hub and open its window.

    python -m hoard_link.hub                  # server + desktop window
    python -m hoard_link.hub --no-window      # no window open; on Windows its icon, its key and the edge tray work
    python -m hoard_link.hub --browser        # server + a browser tab instead of a window
    python -m hoard_link.hub --port 8810 --roots "D:/apps;E:/more apps"
    python -m hoard_link.hub --profile video  # also start a profile once the hub is up

    python -m hoard_link.hub --install-autostart [--profile NAME] [--no-window | --window]
    python -m hoard_link.hub --uninstall-autostart
    python -m hoard_link.hub --autostart-status

The window is native (pywebview) when that package is installed, else a
Chromium ``--app`` window, else a browser tab. With ``exit_with_window``
(the default) the hub stops when its own window ends: closing the Hoard
Window leaves it in the notification area, and "Cerrar Hoard Hub" there
ends it. The apps it started keep running, on purpose — the hub is a
remote control, not a parent. A second launch of the desktop Hub opens another window on the
running one. A Hub with its own port and data is headless.
"""

from __future__ import annotations

import sys

if __name__ == "__main__":
    # Before the rest of the Hub is read, which takes seconds: the window is up meanwhile and says so.
    from .first_window import at_once
    at_once(sys.argv[1:])

import argparse
import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional

from . import DEFAULT_PORT, HUB_VERSION, SERVICE
from .config import HubConfig
from .core import Hub
from .isolation import LinuxJobs, enter_linux_service, service_cgroup
from . import autostart, desktop, first_window, procs, travel_state, ui_session, watchdog
from .server import make_server


def _already_running(url: str) -> bool:
    status, body = procs.fetch_json(url.rstrip("/") + "/api/health", timeout=1.0)
    return status is not None and isinstance(body, dict) and body.get("service") == SERVICE


def _open_own_window(cfg: HubConfig, mode: str) -> Optional[int]:
    """Returns the pid of a Chromium --app window when that route was used."""
    if mode == "browser":
        desktop.open_in_browser(ui_session.launch_url(cfg.url, cfg.data_dir))
        return None
    if first_window.process is not None:
        return first_window.process.pid          # it opened before the Hub was read
    icon = os.path.join(os.path.dirname(desktop.SHELL_DIR), "app-icon.png")
    res = desktop.open_window(cfg.url, desktop.HUB_WINDOW_ID, cfg.profiles_dir, browser=cfg.browser,
                              size=(int(cfg.window_size[0]), int(cfg.window_size[1])),
                              engine=cfg.window_engine, name="Hoard Hub", icon=icon,
                              browser_url=lambda: ui_session.launch_url(cfg.url, cfg.data_dir))
    return res.get("pid") if res.get("ok") and res.get("mode") == "app-window" else None


def _hold_for_trip(cfg: HubConfig, *, window: bool, mode: str) -> Optional[int]:
    """While the Hub is away (``travel_state.py``) this process only says so, and brings it back when asked. None: it is here."""
    from .travel_run import Job, Trip
    from .travel_stand import StandIn

    while travel_state.away(cfg.data_dir) is None:
        job = Job(Path(cfg.data_dir) / travel_state.FOLDER)
        if not (job.alive() and job.data.get("pid") != os.getpid() and job.data.get("phase") == "hub"):
            return None
        # The process of the trip is copying the Hub's data right now, and answers on its port in a moment.
        if _already_running(cfg.url):
            if window:
                _open_own_window(cfg, mode)
            return 0
        time.sleep(0.5)
    if _already_running(cfg.url):
        return None                    # the process that made the trip already answers for the Hub that is away
    trip = Trip(cfg.data_dir, port=cfg.port)
    stand = trip.stand = StandIn(trip)
    stand.open()
    stand.work(trip.resume)
    if window:
        _open_own_window(cfg, mode)
    stand.wait()
    return 0


def _stop_with_window(hub: Hub, cfg: HubConfig, pid: int) -> None:
    ps = procs._psutil()
    if ps is None:
        return
    try:
        ps.Process(pid).wait()
    except Exception:  # noqa: BLE001
        pass
    # A launch that only focused the window already open ends at once: follow the process that shows it.
    while True:
        time.sleep(1.0)
        if not desktop.list_windows(cfg.profiles_dir).get("_hub"):
            return hub.lifecycle.window_closed()


class _BesideFaustus:
    """On a trip the Hub is on Faustus's own machine: it also answers on the port where Faustus and Hermes look for it, the one
    the tunnel to the PC used (which may still be closing when this Hub starts)."""

    def __init__(self, hub: Hub, port: int):
        self.hub, self.port, self.server, self._stop = hub, port, None, threading.Event()
        threading.Thread(target=self._serve, name="hoard-hub-http-link", daemon=True).start()

    def _serve(self) -> None:
        said = False
        while not self._stop.is_set():
            try:
                self.server = make_server(self.hub, port=self.port)
            except OSError as exc:
                if not said:
                    logging.getLogger("hoard_hub").warning("the Hub's port for Faustus (%s) is taken, trying again: %s", self.port, exc)
                said = True
                self._stop.wait(5)
                continue
            self.server.serve_forever()
            return

    def shutdown(self) -> None:
        self._stop.set()
        if self.server is not None:
            self.server.shutdown()

    def server_close(self) -> None:
        if self.server is not None:
            self.server.server_close()


def _beside_faustus(hub: Hub) -> Optional[_BesideFaustus]:
    from .placement_remote import LINK_PORT

    if hub.placement.state().get("location") != "sparks" or hub.config.port != DEFAULT_PORT:
        return None
    return _BesideFaustus(hub, LINK_PORT)


def _start_profile(hub: Hub, name: str) -> dict:
    log = logging.getLogger("hoard_hub")
    if name not in hub.profiles():
        log.warning("--profile %s: no such profile (have: %s)", name, ", ".join(hub.profiles()) or "none")
        return {"ok": False, "error": f"unknown profile: {name}"}
    res = hub.profile_start(name, startup=True)
    if res.get("ok"):
        log.info("profile %s started", name)
    else:
        log.warning("profile %s: %s", name, res.get("error") or "some members did not start")
    return res


def _start_profile_remote(url: str, name: str) -> dict:
    from urllib.parse import quote
    status, body = procs.fetch_json_post(url.rstrip("/") + f"/api/profiles/{quote(name, safe='')}/start", {"startup": True})
    return body if isinstance(body, dict) else {"ok": False, "error": f"HTTP {status}"}


def _watchdog_command(args: argparse.Namespace) -> Optional[int]:
    """Handle --install/--uninstall-watchdog and --watchdog-status."""
    if not (args.install_watchdog or args.uninstall_watchdog or args.watchdog_status):
        return None
    env = dict(os.environ)
    for key, value in (("HOARD_HUB_PORT", args.port), ("HOARD_HUB_DATA_DIR", args.data_dir)):
        if value:
            env[key] = str(value)
    cfg = HubConfig.load(env=env)
    if args.install_watchdog:
        res = watchdog.install(cfg.port, watchdog.extra_args(args.port, args.data_dir, args.roots))
    elif args.uninstall_watchdog:
        res = watchdog.uninstall(cfg.port)
    else:
        res = watchdog.status(cfg.port, cfg.data_dir)
    print(watchdog.describe(res))
    return 0 if res.get("ok") else 1


def _autostart_command(args: argparse.Namespace) -> Optional[int]:
    """Handle --install/--uninstall-autostart and --autostart-status."""
    if not (args.install_autostart or args.uninstall_autostart or args.autostart_status):
        return None
    if args.install_autostart:
        env = dict(os.environ)
        if args.data_dir:
            env["HOARD_HUB_DATA_DIR"] = args.data_dir
        known = HubConfig.load(env=env).profiles or {}
        if args.profile and args.profile not in known:
            print(f"autostart: unknown profile '{args.profile}'; nothing installed")
            return 1
        extra: list[str] = []
        if args.port:
            extra += ["--port", str(args.port)]
        if args.data_dir:
            extra += ["--data-dir", os.path.abspath(args.data_dir)]
        if args.roots:
            extra += ["--roots", args.roots]
        res = autostart.install(args.profile, window=bool(args.window), extra=extra)
        if res.get("ok") and args.profile:
            env = dict(os.environ)
            if args.data_dir:
                env["HOARD_HUB_DATA_DIR"] = args.data_dir
            known = HubConfig.load(env=env).profiles or {}
            if args.profile not in known:
                print(f"warning: profile '{args.profile}' is not defined in hub.json yet "
                      f"(have: {', '.join(known) or 'none'})")
    elif args.uninstall_autostart:
        res = autostart.uninstall()
    else:
        res = autostart.status()
    print(autostart.describe(res))
    return 0 if res.get("ok") else 1


def _mend(cfg: HubConfig) -> None:
    """The computer went off while the Hub itself was changing version: its files go back to where they were before anything opens them."""
    from . import rollback
    try:
        photo = rollback.Photo.here()
        rec = photo.app("hub") if photo is not None else None
        if rec and rec.get("data") and os.path.normcase(rec["data"][0]["path"]) == os.path.normcase(os.path.abspath(cfg.data_dir)) and rollback.mend("hub"):
            logging.getLogger("hoard_hub").warning("the change of version of the Hub was cut half way: it is as it was before")
    except Exception:  # noqa: BLE001 - it opens anyway
        logging.getLogger("hoard_hub").exception("the change of version of the Hub could not be undone")


def lean_maths(env: dict[str, str], windows: bool = sys.platform == "win32", cores: Optional[int] = None) -> None:
    """On Windows numpy's OpenBLAS reserves some 32 MB per core in each process that imports it, used or not, and scipy as much again: 1.3 GB
    an app on 20 cores. The apps the Hub starts inherit eight threads, as fast for what they solve, unless the person set a number."""
    if windows and (cores or os.cpu_count() or 1) > 8:
        env.setdefault("OPENBLAS_NUM_THREADS", "8")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="hoard-hub", description="Desktop hub for a family of local, agent-controlled apps.")
    parser.add_argument("--port", type=int, default=None, help=f"listen port (default {DEFAULT_PORT})")
    parser.add_argument("--roots", default=None, help="folders that contain app folders, ';'-separated")
    parser.add_argument("--data-dir", default=None, help="where hub.json, logs, profiles and the token live")
    parser.add_argument("--no-window", action="store_true", help="do not open the hub's own window (on Windows its icon, its key and the tray at the edge still work)")
    parser.add_argument("--browser", action="store_true", help="open a browser tab instead of a window")
    parser.add_argument("--native", action="store_true", help="force a pywebview window (needs pywebview)")
    parser.add_argument("--stay", action="store_true", help="keep serving after the window closes")
    parser.add_argument("--profile", default=None, help="start this profile (hub.json) once the hub is up")
    parser.add_argument("--install-autostart", action="store_true",
                        help="Windows: start the hub at login (Startup folder); with --profile, --no-window/--window")
    parser.add_argument("--uninstall-autostart", action="store_true", help="remove the login autostart")
    parser.add_argument("--autostart-status", action="store_true", help="show whether the login autostart is set")
    parser.add_argument("--install-watchdog", action="store_true",
                        help="Windows: a scheduled task that starts the hub again when it falls (no window)")
    parser.add_argument("--uninstall-watchdog", action="store_true", help="remove that task")
    parser.add_argument("--watchdog-status", action="store_true", help="show whether the task is set and what it saw last")
    parser.add_argument("--window", action="store_true",
                        help="with --install-autostart: open the hub window at login (default: headless)")
    parser.add_argument("--isolated-unit", help=argparse.SUPPRESS)
    parser.add_argument("--verbose", "-v", action="store_true")
    parser.add_argument("--version", action="version", version=f"hoard-hub {HUB_VERSION}")
    args = parser.parse_args(argv)

    lean_maths(os.environ)
    env = dict(os.environ)
    if args.data_dir:
        env["HOARD_HUB_DATA_DIR"] = args.data_dir
    if args.roots:
        env["HOARD_HUB_ROOTS"] = args.roots
    if args.port:
        env["HOARD_HUB_PORT"] = str(args.port)
    fixture_jobs = None
    try:
        cfg = HubConfig.load(env=env)
        if cfg.isolated:
            cfg.validate_isolation()
        elif args.isolated_unit:
            raise ValueError("An isolated unit requires an isolated Hub. La unidad necesita un Hub aislado.")
    except (OSError, TypeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if cfg.isolated:
        if args.profile or args.install_autostart or args.uninstall_autostart or args.autostart_status:
            print("Session and profile startup are unavailable in an isolated Hub. "
                  "El Hub aislado no admite el inicio de sesión ni de perfiles.", file=sys.stderr)
            return 2
        try:
            recorded_url = Path(cfg.url_file).read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            recorded_url = ""
        except (OSError, UnicodeError) as exc:
            print(f"Could not read the Hub URL. No se pudo leer la URL del Hub: {exc}", file=sys.stderr)
            return 2
        if recorded_url == f"http://127.0.0.1:{DEFAULT_PORT}":
            print("An isolated Hub needs its own port and data folder. "
                  "El Hub aislado necesita su propio puerto y carpeta de datos.", file=sys.stderr)
            return 2
        args.no_window = True
        try:
            if sys.platform.startswith("linux"):
                if not args.isolated_unit:
                    return enter_linux_service(sys.argv[1:] if argv is None else argv, env)
                fixture_jobs = LinuxJobs(service_cgroup(args.isolated_unit))
            elif os.name != "nt" or args.isolated_unit:
                raise OSError("Isolated Hub startup requires Windows or a Linux systemd user service. "
                              "El Hub aislado necesita Windows o una unidad de usuario de systemd en Linux.")
        except (OSError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    else:
        code = _autostart_command(args)
        if code is None:
            code = _watchdog_command(args)
        if code is not None:
            return code
    from .hub_logging import configure as configure_logging
    # pythonw (the login autostart) has no console: a rotating hub.log, with the HTTP clients' per-request lines off.
    configure_logging(logging.DEBUG if args.verbose else logging.INFO, cfg.logs_dir, to_file=sys.stderr is None)

    if not cfg.isolated and travel_state.node_home() is None and not _already_running(cfg.url):
        # The family is on a Spark, or half way: nobody opens the copy of the data that stayed here.
        held = _hold_for_trip(cfg, window=not args.no_window, mode="browser" if args.browser else "window")
        if held is not None:
            return held

    if not cfg.isolated and _already_running(cfg.url):
        print(f"hoard-hub already running at {cfg.url}")
        if args.profile:
            res = _start_profile_remote(cfg.url, args.profile)
            print(f"profile {args.profile}: {'started' if res.get('ok') else res.get('error')}")
        if not args.no_window:
            _open_own_window(cfg, "browser" if args.browser else "window")
        return 0

    if not cfg.isolated:
        _mend(cfg)
    hub = Hub(cfg, fixture_jobs=fixture_jobs) if cfg.isolated else Hub(cfg)
    if not cfg.isolated:
        hub.link.warm_placed_registry()
    try:
        server = make_server(hub)
    except OSError as exc:
        print(f"cannot listen on {cfg.url}: {exc}", file=sys.stderr)
        hub.close()
        return 2
    hub.write_url_file()
    if not cfg.isolated:
        from .lifecycle import Lifecycle
        hub.lifecycle = Lifecycle(hub)
    watchdog.clear_closed(cfg.data_dir)
    thread = threading.Thread(target=server.serve_forever, name="hoard-hub-http", daemon=True)
    thread.start()
    beside = _beside_faustus(hub) if hub.placement.here else None
    if not cfg.isolated:
        if not hub.placement.here:
            hub.placement.link.start()  # Faustus on a Spark reaches this Hub through a tunnel while it is there
        app_host = hub.facet("app_host")
        if app_host is not None:
            app_host.serve()
        keepalive = hub.facet("keepalive")
        if keepalive is not None and keepalive.serve():
            print("keep-alive: " + ", ".join(keepalive.apps()))
    print(f"hoard-hub {HUB_VERSION} at {cfg.url} — {len(hub.apps)} apps from {', '.join(cfg.roots)}")
    if args.profile:
        threading.Thread(target=_start_profile, args=(hub, args.profile), name="hoard-hub-profile", daemon=True).start()

    def serve() -> int:
        control = None if cfg.isolated else hub.lifecycle
        action = None
        try:
            if control is not None:
                action = control.wait()
            else:
                while True:
                    time.sleep(3600)
        except KeyboardInterrupt:
            pass
        finally:
            for one in filter(None, (server, beside)):
                one.shutdown()
            hub.close()
            for one in filter(None, (server, beside)):
                one.server_close()
        if action == "restart":
            watchdog._spawn(watchdog.extra_args(cfg.port, cfg.data_dir, args.roots))
        return 0

    if args.no_window:
        outside = None if cfg.isolated else hub.facet("outside")
        if outside is not None:
            outside.stand_by(sys.argv[1:] if argv is None else argv)
        return serve()

    use_native = (args.native or desktop.hub_window_native_available()) and not args.browser
    if use_native:
        try:
            import webview  # type: ignore
            url = ui_session.launch_url(cfg.url, cfg.data_dir)
            webview.create_window("Hoard Hub", url, width=int(cfg.window_size[0]), height=int(cfg.window_size[1]),
                                  min_size=(720, 480))
            webview.start()
            if not args.stay and cfg.exit_with_window:
                watchdog.mark_closed(cfg.data_dir)
                server.shutdown()
                return 0
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("hoard_hub").warning("native window failed (%s); using a browser window", exc)
            use_native = False
    if not use_native:
        pid = _open_own_window(cfg, "browser" if args.browser else "window")
        if pid and not args.stay and cfg.exit_with_window:
            threading.Thread(target=_stop_with_window, args=(hub, cfg, pid), name="hoard-hub-window", daemon=True).start()
        return serve()
    server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
