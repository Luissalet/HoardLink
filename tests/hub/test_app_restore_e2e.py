"""End to end: a serving test Hub brings its apps back after a simulated PC restart, adopts them after a Hub-only
restart, reports an app that cannot start, does nothing with the setting off, and never opens a window.

Real processes on this machine, so it only runs when asked: ``HOARD_HUB_RESTORE_E2E=1``. Its files go under
``HOARD_HUB_RESTORE_E2E_DIR`` when set (else pytest's temporary folder) and are removed at the end.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from hoard_link._process import popen_hidden
from hoard_link.hub import procs

from .conftest import free_port, write_manifest

pytestmark = pytest.mark.skipif(os.environ.get("HOARD_HUB_RESTORE_E2E") != "1",
                                reason="spawns a test Hub and toy apps; set HOARD_HUB_RESTORE_E2E=1")
psutil = pytest.importorskip("psutil")

HARNESS = Path(__file__).with_name("restore_e2e_hub.py")
TOY = """import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
app_id, port, flags = sys.argv[1], int(sys.argv[2]), sys.argv[3]
if os.path.exists(os.path.join(flags, app_id + ".broken")):
    print("broken on purpose", flush=True)
    sys.exit(3)
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        b = json.dumps({"ok": True, "service": app_id + "-hoard"}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
HTTPServer(("127.0.0.1", port), H).serve_forever()
"""
TOYS = ("alpha", "bravo", "charlie", "svc", "broken")


#: The data folder of the test Hub: its token authenticates the calls (the restore routes refuse anonymous ones).
_DATA: list[Path] = []


def _headers():
    for data in _DATA[-1:]:
        try:
            return {"Authorization": "Bearer " + (data / "mcp-token").read_text(encoding="utf-8").strip()}
        except OSError:
            pass
    return {}


def _get(url):
    req = urllib.request.Request(url, headers={"Accept": "application/json", **_headers()})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=3.0) as resp:
            return json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read() or b"null")
        except ValueError:
            return None
    except (OSError, ValueError):
        return None


def _post(url, body=None):
    return procs.fetch_json_post(url, body or {}, timeout=60.0, headers=_headers())[1]


def _wait(pred, seconds, what):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = pred()
        if value:
            return value
        time.sleep(0.5)
    raise AssertionError(f"timed out waiting for {what}")


def _visible_windows():
    """``{hwnd: (pid, class)}`` of every visible top-level window on the desktop."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            name = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, name, 256)
            found[int(hwnd)] = (pid.value, name.value)
        return True

    user32.EnumWindows(each, 0)
    return found


CONSOLE_CLASSES = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow"}


class World:
    def __init__(self, base: Path):
        self.base = base
        self.data, self.root, self.flags = base / "data", base / "apps", base / "flags"
        for folder in (self.data, self.root, self.flags):
            folder.mkdir(parents=True, exist_ok=True)
        _DATA.append(self.data)
        (self.data / "keep-alive.json").write_text('{"apps": []}', encoding="utf-8")
        script = base / "toy_app.py"
        script.write_text(TOY, encoding="utf-8")
        self.ports = {}
        for app_id in TOYS:
            port = self.ports[app_id] = free_port()
            write_manifest(self.root / f"{app_id.title()}'s Hoard", app_id, port, launch={
                "kind": "process", "executable": sys.executable,
                "argv": [str(script), app_id, str(port), str(self.flags)], "cwd": f"{{{app_id.upper()}_DIR}}",
                "readiness": {"url": "{APP_URL}/api/health", "timeout_s": 15},
            }, extra={"x-family": {"service": True}} if app_id == "svc" else None)
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.hub = None
        self.hub_started = 0.0
        self.seen_pids: set[int] = set()

    def start_hub(self):
        env = {**os.environ, "HOARD_HUB_RESTORE_SETTLE_S": "1", "PYTHONUNBUFFERED": "1"}
        env.pop("HOARD_HUB_KEEP_ALIVE", None)
        log = open(self.base / "hub.log", "ab")
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        self.hub_started = time.time()
        self.hub = popen_hidden([sys.executable, str(HARNESS), str(self.port), str(self.data), str(self.root)],
                                cwd=str(HARNESS.parents[2]), env=env, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT, creationflags=flags)
        log.close()
        _wait(lambda: (_get(self.url + "/api/health") or {}).get("service") == "hoard-hub", 60, "the test hub")

    def report(self):
        status = _get(self.url + "/api/app-restore") or {}
        last = status.get("last") or {}
        if status.get("running") or (last.get("started_at") or 0) < self.hub_started:
            return None
        return last

    def app_pid(self, app_id):
        for conn in psutil.net_connections(kind="tcp"):
            if conn.status == psutil.CONN_LISTEN and conn.laddr and conn.laddr.port == self.ports[app_id]:
                return conn.pid
        return None

    def healthy(self, app_id):
        body = procs.fetch_json(f"http://127.0.0.1:{self.ports[app_id]}/api/health", timeout=1.0)[1]
        return isinstance(body, dict) and body.get("service") == f"{app_id}-hoard"

    def tree(self):
        root = psutil.Process(self.hub.pid)
        return [root, *root.children(recursive=True)]

    def kill_hub_only(self):
        root = psutil.Process(self.hub.pid)
        hub_procs = [root, *root.children(recursive=False)]   # the venv launcher and the Hub it runs
        for p in hub_procs:
            p.kill()
        psutil.wait_procs(hub_procs, timeout=10)

    def kill_everything(self):
        """A PC restart: the Hub and every app go down."""
        family = self.tree()
        app_pids = [self.app_pid(a) for a in TOYS]
        family += [psutil.Process(pid) for pid in app_pids if pid]
        for pid in app_pids:
            if pid:
                try:
                    proc = psutil.Process(pid)
                    family += [proc.parent()] if proc.parent() and proc.parent().name().lower().startswith("python") else []
                except psutil.Error:
                    pass
        for p in family:
            try:
                p.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(family, timeout=10)
        _wait(lambda: not any(self.app_pid(a) for a in TOYS), 20, "every app to go down")

    def no_new_windows(self, before):
        pids = set()
        for p in self.tree():
            pids.add(p.pid)
        for app_id in TOYS:
            pid = self.app_pid(app_id)
            if pid:
                proc = psutil.Process(pid)
                pids.update({proc.pid, *(c.pid for c in proc.children(recursive=True))})
                if proc.parent() is not None:
                    pids.add(proc.parent().pid)
        self.seen_pids |= pids
        new = {h: v for h, v in _visible_windows().items() if h not in before}
        offending = {h: v for h, v in new.items() if v[0] in self.seen_pids or v[1] in CONSOLE_CLASSES}
        assert not offending, f"windows appeared: {offending}"
        for pid in pids:                                   # and none of the processes owns a main window
            assert all(v[0] != pid for v in _visible_windows().values())

    def close(self):
        if self.hub is not None:
            try:
                for p in self.tree():
                    p.kill()
            except psutil.Error:
                pass
        for app_id in TOYS:
            pid = self.app_pid(app_id)
            if pid:
                try:
                    proc = psutil.Process(pid)
                    parent = proc.parent()
                    proc.kill()
                    if parent is not None and parent.name().lower().startswith("python") and parent.pid != os.getpid():
                        parent.kill()
                except psutil.Error:
                    pass


@pytest.mark.skipif(not sys.platform.startswith("win"), reason="window checks are Windows-only")
def test_restore_after_pc_restart_hub_restart_failure_and_setting_off(tmp_path):
    base_root = os.environ.get("HOARD_HUB_RESTORE_E2E_DIR")
    base = Path(base_root) / f"run-{os.getpid()}" if base_root else tmp_path / "e2e"
    windows_before = _visible_windows()
    world = World(base)
    timings = {}
    try:
        world.start_hub()
        _wait(world.report, 30, "the first boot pass")     # nothing remembered yet: an empty pass
        for app_id in TOYS:
            res = _post(f"{world.url}/api/apps/{app_id}/start")
            assert res and res.get("ok"), (app_id, res)
        remembered = _get(world.url + "/api/app-restore")["remembered"]
        assert remembered == sorted(TOYS)
        world.no_new_windows(windows_before)

        # 1. PC restart: everything dies; "broken" will now fail to start.
        (world.flags / "broken.broken").write_text("x", encoding="utf-8")
        world.kill_everything()
        t0 = time.monotonic()
        world.start_hub()
        report = _wait(world.report, 120, "the boot restore")
        timings["pc_restart_s"] = round(time.monotonic() - t0, 1)
        rows = {r["app"]: r for r in report["items"]}
        assert {a: rows[a]["action"] for a in TOYS} == {"alpha": "started", "bravo": "started", "charlie": "started",
                                                         "svc": "started", "broken": "failed"}
        assert rows["broken"]["reason"] == "start_failed" and rows["broken"]["attempts"] == 2
        assert rows["svc"]["tier"] == 0 and report["items"][0]["app"] == "svc"
        assert all(world.healthy(a) for a in ("alpha", "bravo", "charlie", "svc"))
        assert _get(world.url + "/api/app-restore")["remembered"] == sorted(TOYS)   # a failure is not a stop
        world.no_new_windows(windows_before)
        timings["pc_restart_report"] = {"duration_s": report["duration_s"], "counts": report["counts"]}

        # 2. Hub-only restart: the apps keep running and are adopted, not relaunched.
        pids = {a: world.app_pid(a) for a in ("alpha", "bravo", "charlie", "svc")}
        world.kill_hub_only()
        assert all(world.healthy(a) for a in pids)
        world.start_hub()
        report = _wait(world.report, 120, "the adopting restore")
        rows = {r["app"]: r for r in report["items"]}
        assert {a: rows[a]["action"] for a in pids} == {a: "adopted" for a in pids}
        assert {a: world.app_pid(a) for a in pids} == pids
        assert rows["broken"]["action"] == "failed"
        timings["hub_restart_report"] = {"duration_s": report["duration_s"], "counts": report["counts"]}

        # 3. Retry the failed one once it is fixed.
        (world.flags / "broken.broken").unlink()
        retried = _post(world.url + "/api/app-restore", {"only_failed": True, "wait": True})
        assert {r["app"]: r["action"] for r in retried["report"]["items"]} == {"broken": "started"}
        world.no_new_windows(windows_before)

        # 4. Setting off: nothing comes back.
        assert _post(world.url + "/api/app-restore/settings", {"restore_on_start": "off"})["ok"]
        world.kill_everything()
        world.start_hub()
        report = _wait(world.report, 60, "the disabled boot pass")
        assert report["enabled"] is False and report["items"] == []
        time.sleep(3)
        assert not any(world.app_pid(a) for a in TOYS)
        world.no_new_windows(windows_before)
        (base / "timings.json").write_text(json.dumps(timings, indent=2), encoding="utf-8")
        print("E2E timings:", json.dumps(timings))
    finally:
        world.close()
        if base_root:
            shutil.copy2(base / "hub.log", Path(base_root) / "last-hub.log") if (base / "hub.log").exists() else None
            shutil.copy2(base / "timings.json", Path(base_root) / "last-timings.json") if (base / "timings.json").exists() else None
            shutil.rmtree(base, ignore_errors=True)
