"""Restore at startup: the remembered running set, the restore plan and pass, the setting, the tools."""
from __future__ import annotations

import json
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from hoard_link.hub import app_restore, facets, keepalive, procs
from hoard_link.hub.app_restore import AppRestoreFacet, PlanItem, build_plan, critical_ids, execute, settings_of
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub
from hoard_link.hub.keepalive import KeepAliveFacet


def app(app_id, *, family=None, launchable=True, kind="app", port=None, readiness=True):
    launch = SimpleNamespace(readiness_url="http://x/api/health" if readiness else "", readiness_timeout_s=5.0)
    return SimpleNamespace(id=app_id, name=app_id.title(), family=dict(family or {}), launchable=launchable,
                           kind=kind, port=port, host="127.0.0.1", launch=launch)


# -- the plan --------------------------------------------------------------------------------------------------------

def test_plan_orders_needed_apps_first_and_names_every_skip():
    apps = {a.id: a for a in [
        app("zeta"), app("alpha"), app("mopple"), app("links"), app("writer", kind="window-app",
                                                                        family={"uses": ["links"]}),
        app("baird", family={"auto_start": False}), app("hermes"), app("hosted", launchable=False,
                                                                       family={"absorbed_by": {"id": "talos"}}),
        app("talos"), app("svc", family={"service": True}), app("static", launchable=False), app("quiet"),
        app("stopped")]}
    critical = critical_ids(apps.values(), ["hub", "talos"])
    assert {"mopple", "links", "svc", "talos"} <= critical and "hub" not in critical
    plan = build_plan(["zeta", "alpha", "links", "writer", "baird", "hermes", "hosted", "svc", "static", "quiet",
                       "stopped", "gone", "mopple"], apps.get, critical=critical, never=["quiet"],
                      placed=lambda i: "on the Spark" if i == "hermes" else None, stopped=lambda i: i == "stopped")
    order = [(i.app, i.skip) for i in plan]
    assert order[:6] == [("mopple", None), ("links", None), ("svc", None), ("talos", None), ("alpha", None),
                         ("zeta", None)]
    skips = dict(order[6:])
    assert skips == {"gone": "unknown", "writer": "window", "baird": "manual_only", "hermes": "placed",
                     "static": "not_launchable", "quiet": "never", "stopped": "stopped_by_hand"}
    talos = next(i for i in plan if i.app == "talos")
    assert talos.via == ["hosted"] and talos.tier == 0


def test_plan_brings_one_host_for_several_hosted_apps_and_skips_a_missing_host():
    apps = {"vulcan": app("vulcan"),
            "gepetto": app("gepetto", launchable=False, family={"absorbed_by": {"id": "vulcan"}}),
            "heron": app("heron", launchable=False, family={"absorbed_by": {"id": "vulcan"}}),
            "orphan": app("orphan", launchable=False, family={"absorbed_by": {"id": "nowhere"}}),
            "solo": app("solo", family={"absorbed_by": {"id": "vulcan", "standalone": True}})}
    plan = build_plan(["gepetto", "heron", "orphan", "solo"], apps.get)
    assert [(i.app, i.skip, i.via) for i in plan] == [("solo", None, []), ("vulcan", None, ["gepetto", "heron"]),
                                                      ("orphan", "host_unknown", [])]


# -- the pass --------------------------------------------------------------------------------------------------------

def test_execute_finishes_needed_apps_before_the_rest_and_limits_concurrency():
    plan = [PlanItem("mopple", tier=0), PlanItem("links", tier=0)] + [PlanItem(f"app{i}") for i in range(7)] + [
        PlanItem("skipme", skip="never")]
    lock = threading.Lock()
    live, peak, finished, order = [0], [0], [], []

    def one(item):
        with lock:
            order.append((item.app, set(finished)))
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(0.05)
        with lock:
            live[0] -= 1
            finished.append(item.app)
        if item.app == "app3":
            raise RuntimeError("boom")
        return {"action": "started"}

    rows = execute(plan, one, concurrency=3)
    assert peak[0] == 3
    for app_id, done_before in order:
        if app_id.startswith("app"):
            assert {"mopple", "links"} <= done_before
    by_app = {r["app"]: r for r in rows}
    assert by_app["app3"]["action"] == "failed" and "boom" in by_app["app3"]["detail"]
    assert all(by_app[f"app{i}"]["action"] == "started" for i in range(7) if i != 3)
    assert by_app["skipme"] == {**PlanItem("skipme", skip="never").to_dict(), "action": "skipped", "reason": "never"}


class RestoreHub:
    """Just what AppRestoreFacet and KeepAliveFacet use of the Hub."""

    def __init__(self, data_dir, apps):
        self.config = SimpleNamespace(data_dir=str(data_dir), isolated=False, apps={}, saved=0,
                                      directory_health_excluded_apps=[])
        self.config.save = lambda: setattr(self.config, "saved", self.config.saved + 1)
        self._apps = {a.id: a for a in apps}
        self.placement = SimpleNamespace(local_block=lambda _id: None)
        self.manual: dict[str, float] = {}
        self.results: dict[str, list[dict]] = {}
        self.calls: list[str] = []
        self.events: list[tuple[str, dict]] = []
        self.facets_by_id: dict[str, object] = {}

    @property
    def apps(self):
        return list(self._apps.values())

    def get(self, app_id):
        return self._apps.get(app_id)

    def facet(self, facet_id):
        return self.facets_by_id.get(facet_id)

    def automation_blocked(self, app_id):
        return app_id in self.manual

    def manual_stop_since(self, app_id):
        return self.manual.get(app_id)

    def _manual_stop(self, ids, stopped=True):
        for app_id in ids:
            if stopped:
                self.manual[app_id] = time.time()
            else:
                self.manual.pop(app_id, None)

    def _running_pid(self, _app):
        return 4242

    def start(self, app_id, wait=True, *, automatic=False):
        assert wait and automatic
        self.calls.append(app_id)
        queue = self.results.get(app_id) or [{"ok": True, "pid": 1, "ready": True}]
        res = queue.pop(0) if len(queue) > 1 else queue[0]
        if res.get("ready"):
            STATES[app_id] = "healthy"
        return dict(res, app=app_id)

    def _safe_emit(self, type, data):
        self.events.append((type, data))


STATES: dict[str, str] = {}


@pytest.fixture
def states(monkeypatch):
    STATES.clear()
    monkeypatch.setattr(procs, "health", lambda a, listeners=None: procs.Health(STATES.get(a.id, "down"),
                                                                                  detail="held by x"))
    monkeypatch.setattr(app_restore, "RETRY_PAUSE_S", 0.01)
    monkeypatch.setattr(app_restore, "HEALTH_WAIT_S", 0.2)
    return STATES


def make(tmp_path, *apps, remembered=(), keep=()):
    hub = RestoreHub(tmp_path, apps)
    (tmp_path / "keep-alive.json").write_text(json.dumps({"apps": list(keep)}), encoding="utf-8")
    (tmp_path / "running-apps.json").write_text(json.dumps({"apps": list(remembered), "version": 2}),
                                                encoding="utf-8")
    watch = KeepAliveFacet(hub)
    restore = AppRestoreFacet(hub)
    hub.facets_by_id.update(keepalive=watch, app_restore=restore)
    return hub, watch, restore


def test_restore_adopts_running_apps_starts_the_rest_retries_once_and_reports(tmp_path, states):
    hub, _, restore = make(tmp_path, app("mopple"), app("alive"), app("flaky"), app("broken"), app("taken"),
                           app("kept"), app("manual"), remembered=["mopple", "alive", "flaky", "broken", "taken",
                                                                   "manual"], keep=["kept"])
    states.update(alive="healthy", taken="foreign")
    hub.manual["manual"] = time.time()
    hub.results["flaky"] = [{"ok": False, "error": "process exited with code 1 before becoming ready"},
                            {"ok": True, "pid": 7, "ready": True}]
    hub.results["broken"] = [{"ok": False, "error": "could not start: no such file", "log_tail": ["a", "b"]}]
    report = restore.boot()
    rows = {r["app"]: r for r in report["items"]}
    assert rows["alive"]["action"] == "adopted" and rows["alive"]["pid"] == 4242
    assert rows["mopple"]["action"] == "started" and rows["mopple"]["tier"] == 0
    assert rows["flaky"]["action"] == "started" and rows["flaky"]["attempts"] == 2
    assert rows["broken"] == {**rows["broken"], "action": "failed", "reason": "start_failed", "attempts": 2,
                              "detail": "could not start: no such file", "log_tail": ["a", "b"]}
    assert rows["broken"]["reason_text"]["es"] and rows["broken"]["reason_text"]["en"]
    assert rows["taken"]["action"] == "failed" and rows["taken"]["reason"] == "port_taken"
    assert rows["kept"]["action"] == "started"
    assert rows["manual"]["action"] == "skipped" and rows["manual"]["reason"] == "stopped_by_hand"
    assert hub.calls.count("broken") == 2 and hub.calls.count("flaky") == 2 and "alive" not in hub.calls
    assert hub.calls[0] == "mopple"
    assert report["counts"] == {"started": 3, "adopted": 1, "failed": 2, "skipped": 1}
    saved = json.loads((tmp_path / app_restore.REPORT_FILE).read_text(encoding="utf-8"))
    assert saved["counts"] == report["counts"] and saved["trigger"] == "boot" and saved["duration_s"] is not None
    assert hub.events[-1][0] == "hub.apps.restored" and set(hub.events[-1][1]["failed_apps"]) == {"broken", "taken"}

    # Retrying only the failed ones: the broken app now starts, the port is still taken.
    hub.results["broken"] = [{"ok": True, "pid": 9, "ready": True}]
    hub.calls.clear()
    again = restore.retry_failed()["report"]
    assert {r["app"]: r["action"] for r in again["items"]} == {"broken": "started", "taken": "failed"}
    assert hub.calls == ["broken"]
    assert restore.retry_failed()["report"]["trigger"] == "retry"


def test_a_second_pass_while_one_runs_is_reported_not_started(tmp_path, states):
    hub, _, restore = make(tmp_path, app("slow"), remembered=["slow"])
    gate = threading.Event()
    original = hub.start

    def slow_start(app_id, wait=True, *, automatic=False):
        gate.wait(5)
        return original(app_id, wait, automatic=automatic)

    hub.start = slow_start
    first = restore.run("tool", wait=False)
    assert first["started"]
    for _ in range(100):
        if restore.status()["running"]:
            break
        time.sleep(0.01)
    second = restore.run("tool", wait=True)
    assert second["already_running"] and second["report"]["running"]
    assert restore.status()["running"]
    gate.set()
    for _ in range(100):
        if not restore.status()["running"]:
            break
        time.sleep(0.05)
    assert hub.calls == ["slow"]
    assert restore.status()["last"]["counts"] == {"started": 1}
    # Idempotent: everything is up now, so the next pass only adopts.
    assert restore.run("tool")["report"]["counts"] == {"adopted": 1}


def test_setting_off_skips_the_boot_pass_and_is_saved(tmp_path, states):
    hub, _, restore = make(tmp_path, app("a"), remembered=["a"])
    assert settings_of(hub.config) == {"restore_on_start": "on", "never_restore": []}
    res = restore.set_settings({"restore_on_start": "off"})
    assert res["ok"] and res["settings"]["restore_on_start"] == "off" and hub.config.saved == 1
    assert hub.config.apps["restore_on_start"] == "off"
    report = restore.boot()
    assert report["enabled"] is False and hub.calls == []
    assert restore.status()["last"]["enabled"] is False
    assert restore.set_settings({"app": "a", "never": True})["settings"]["never_restore"] == ["a"]
    assert restore.set_settings({"restore_on_start": True})["settings"] == {"restore_on_start": "on",
                                                                            "never_restore": ["a"]}
    assert restore.boot()["items"][0]["reason"] == "never" and hub.calls == []
    assert settings_of(SimpleNamespace(apps={"restore_on_start": False}))["restore_on_start"] == "off"
    assert settings_of(SimpleNamespace(apps="junk"))["restore_on_start"] == "on"


def test_isolated_hub_never_restores(tmp_path, states):
    hub, _, restore = make(tmp_path, app("a"), remembered=["a"])
    hub.config.isolated = True
    assert restore.boot() is None
    assert restore.run("tool")["code"] == "isolated_hub"
    assert restore.set_settings({"restore_on_start": "off"})["code"] == "isolated_hub"
    assert hub.calls == []


# -- the remembered set --------------------------------------------------------------------------------------------

@pytest.fixture
def listeners(monkeypatch):
    ports: dict[int, int] = {}
    created: dict[int, float] = {}
    monkeypatch.setattr(procs, "listening_pids", lambda: dict(ports) or {1: 1})
    monkeypatch.setattr(procs, "find_app_process", lambda a, l=None: (
        SimpleNamespace(pid=ports[a.port], created_at=created.get(a.port)) if a.port in ports else None))
    return ports, created


def saved_running(tmp_path):
    return json.loads((tmp_path / "running-apps.json").read_text(encoding="utf-8"))


def test_a_crash_keeps_the_app_remembered_and_only_an_explicit_stop_removes_it(tmp_path, states, listeners):
    ports, _ = listeners
    hub, watch, _ = make(tmp_path, app("a", port=5001), app("b", port=5002), remembered=["a", "b"])
    states.update(a="healthy", b="healthy")
    ports.update({5001: 11, 5002: 12})
    watch._observe_running()
    assert watch.remembered() == ["a", "b"]
    states.clear()
    ports.clear()                    # both fall on their own (or the PC shuts down)
    watch._observe_running()
    assert watch.remembered() == ["a", "b"]
    states["b"] = "foreign"          # something else took b's port: still remembered, the report will say why
    ports[5002] = 99
    watch._observe_running()
    assert watch.remembered() == ["a", "b"]
    watch.record_stopped(["a"])     # the person (or an agent through a tool) stopped it
    assert watch.remembered() == ["b"] and saved_running(tmp_path) == {"apps": ["b"], "version": 2}


def test_an_app_brought_back_outside_the_hub_after_a_manual_stop_is_remembered_again(tmp_path, states, listeners):
    ports, created = listeners
    hub, watch, _ = make(tmp_path, app("a", port=5001), app("old", port=5002))
    stop_time = time.time()
    hub.manual.update(a=stop_time, old=stop_time)
    states.update(a="healthy", old="healthy")
    ports.update({5001: 11, 5002: 12})
    created.update({5001: stop_time + 30, 5002: stop_time - 30})   # "old" survived a stop that failed
    watch._observe_running()
    assert watch.remembered() == ["a"]
    assert "a" not in hub.manual and "old" in hub.manual


def test_first_boot_with_an_older_file_seeds_with_every_live_app(tmp_path, states, listeners):
    ports, _ = listeners
    hub = RestoreHub(tmp_path, [app("a", port=5001), app("b", port=5002), app("c", port=5003),
                                app("baird", port=5004, family={"auto_start": False})])
    (tmp_path / "keep-alive.json").write_text('{"apps": []}', encoding="utf-8")
    (tmp_path / "running-apps.json").write_text('{"apps": ["c"]}', encoding="utf-8")
    hub.manual["b"] = time.time()
    watch = KeepAliveFacet(hub)
    watch.record_running("a")                 # a start before the seed keeps the file marked as unseeded
    assert saved_running(tmp_path)["version"] == 1
    states.update(a="healthy", b="healthy", baird="healthy")
    ports.update({5001: 1, 5002: 2, 5004: 4})
    assert sorted(watch.seed()) == ["a", "b"]
    assert watch.remembered() == ["a", "b", "c"] and "b" not in hub.manual
    assert saved_running(tmp_path) == {"apps": ["a", "b", "c"], "version": 2}
    assert watch.seed() == []                 # once only
    assert KeepAliveFacet(hub).seed() == []   # also after a restart of the Hub


def test_a_missing_file_seeds_too(tmp_path, states, listeners):
    ports, _ = listeners
    hub = RestoreHub(tmp_path, [app("a", port=5001)])
    states["a"] = "healthy"
    ports[5001] = 1
    watch = KeepAliveFacet(hub)
    assert watch.seed() == ["a"] and saved_running(tmp_path) == {"apps": ["a"], "version": 2}


def test_real_hub_records_starts_and_explicit_stops_but_not_automatic_restarts(tmp_path, monkeypatch):
    from hoard_link.hub import tools

    apps = {name: SimpleNamespace(id=name, name=name, family={}, launchable=True, launch=None, kind="app", port=None,
                                  host="127.0.0.1", folder=str(tmp_path / name)) for name in ("a", "b")}
    running: set[str] = set()
    monkeypatch.setattr(facets, "start_all", lambda *_: None)
    monkeypatch.setattr(procs, "health", lambda app, *_: procs.Health("healthy" if app.id in running else "down"))
    monkeypatch.setattr(procs, "start_app", lambda app, *_a, **_k: (running.add(app.id), {"ok": True, "ready": True})[1])
    monkeypatch.setattr(Hub, "_running_pid", lambda *_: None)
    monkeypatch.setattr(procs, "find_app_process", lambda *_a, **_k: None)
    cfg = HubConfig(data_dir=str(tmp_path / "data"), roots=[], icon_dirs=[], faustus_urls=[], jobs_enabled=False)
    hub = Hub(cfg, gpu_fn=lambda: [])
    try:
        hub._apps = apps
        hub.ports.prepare = lambda *_: {"ok": True}
        watch = hub.facet("keepalive")
        assert hub.facet("app_restore") is not None
        assert hub.start("a")["ok"] and hub.start("b")["ok"]
        assert watch.remembered() == ["a", "b"]
        running.discard("a")
        assert hub.restart("a", automatic=True)["ok"]          # a watchdog restart is not a stop
        assert watch.remembered() == ["a", "b"]
        assert hub.stop("b")["ok"]
        assert watch.remembered() == ["a"]
        assert hub.manual_stop_since("b") is not None and hub.manual_stop_since("a") is None
        saved = json.loads((tmp_path / "data" / "manual-stops.json").read_text(encoding="utf-8"))
        assert saved["stopped"] == ["b"] and set(saved["since"]) == {"b"}
        names = {t["name"] for t in tools.all_tools()}
        assert {"hub_restore_status", "hub_restore_apps"} <= names
        status = hub.facet("app_restore").handlers()["hub_restore_status"]({})
        assert status["remembered"] == ["a"] and status["settings"]["restore_on_start"] == "on"
        assert "app_restore.js" in hub.facet("app_restore").info()["ui_scripts"]
        res = hub.facet("app_restore").set_settings({"restore_on_start": "off"})
        assert res["ok"]
        assert json.loads((tmp_path / "data" / "hub.json").read_text(encoding="utf-8"))["apps"]["restore_on_start"] == "off"
        assert HubConfig.load(env={"HOARD_HUB_DATA_DIR": str(tmp_path / "data")}).apps["restore_on_start"] == "off"
    finally:
        hub.close()


def test_a_legacy_manual_stop_file_uses_its_write_time(tmp_path, monkeypatch):
    monkeypatch.setattr(facets, "start_all", lambda *_: None)
    data = tmp_path / "data"
    data.mkdir()
    (data / "manual-stops.json").write_text('{"stopped": ["x"]}', encoding="utf-8")
    hub = Hub(HubConfig(data_dir=str(data), roots=[], icon_dirs=[], faustus_urls=[], jobs_enabled=False),
              gpu_fn=lambda: [])
    try:
        assert abs(hub.manual_stop_since("x") - (data / "manual-stops.json").stat().st_mtime) < 1
    finally:
        hub.close()


# -- no windows ----------------------------------------------------------------------------------------------------

@pytest.mark.skipif(not procs.IS_WINDOWS, reason="Windows creation flags")
def test_apps_start_without_a_console_and_outside_the_hubs_job(monkeypatch):
    calls = []

    def fake_popen(cmd, creationflags=0, **kwargs):
        calls.append(creationflags)
        if creationflags & procs.CREATE_BREAKAWAY_FROM_JOB and len(calls) == 1 and fake_popen.deny:
            raise OSError(13, "Access is denied", None, 5)
        return SimpleNamespace(pid=1)

    fake_popen.deny = False
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    flags = procs._detached_kwargs(service=True)["creationflags"] | 0x10 | 0x08   # even when asked for a console
    procs.spawn_detached(["x"], creationflags=flags)
    no_window = subprocess.CREATE_NO_WINDOW
    assert calls[0] & no_window and calls[0] & procs.CREATE_BREAKAWAY_FROM_JOB
    assert not calls[0] & 0x10 and not calls[0] & 0x08                               # no new console, not detached
    assert calls[0] & subprocess.CREATE_NEW_PROCESS_GROUP and calls[0] & procs.NORMAL_PRIORITY_CLASS
    calls.clear()
    fake_popen.deny = True                                                           # a job that forbids leaving it
    procs.spawn_detached(["x"], creationflags=procs._detached_kwargs()["creationflags"])
    assert len(calls) == 2 and calls[1] & no_window and not calls[1] & procs.CREATE_BREAKAWAY_FROM_JOB


def test_start_app_spawns_through_the_windowless_path(tmp_path, monkeypatch):
    seen = {}

    def fake_spawn(cmd, **kwargs):
        seen.update(kwargs, cmd=cmd)
        return SimpleNamespace(pid=5, poll=lambda: 0, returncode=0)

    monkeypatch.setattr(procs, "spawn_detached", fake_spawn)
    monkeypatch.setattr(procs, "health", lambda *_: procs.Health("down"))
    launch = SimpleNamespace(executable="python", argv=["-m", "x"], cwd=str(tmp_path), env={}, readiness_url="",
                             readiness_timeout_s=1)
    target = SimpleNamespace(id="toy", launchable=True, launch=launch, launch_reason="", kind="app")
    assert procs.start_app(target, str(tmp_path))["ok"]
    assert seen["cmd"] == ["python", "-m", "x"] and seen["stdin"] is subprocess.DEVNULL
    if procs.IS_WINDOWS:
        assert seen["creationflags"] & subprocess.CREATE_NO_WINDOW
