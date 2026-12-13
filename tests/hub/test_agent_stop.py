"""A stop made by an agent (a tool, a script, a rule, a restart) is not the person stopping the app.

It keeps the app remembered as running, holds automatic starts only for a while, and never outlives a Hub restart:
the next Hub brings the app back. The person's own stop (the page) still holds and is never downgraded.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from hoard_link.hub import core, facets, procs
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub


@pytest.fixture
def real_hub(tmp_path, monkeypatch):
    running: set[str] = set()
    monkeypatch.setattr(facets, "start_all", lambda *_: None)
    monkeypatch.setattr(procs, "health", lambda app, *_: procs.Health("healthy" if app.id in running else "down"))

    def start_app(app, *_a, **_k):
        running.add(app.id)
        return {"ok": True, "ready": True}

    monkeypatch.setattr(procs, "start_app", start_app)
    monkeypatch.setattr(Hub, "_running_pid", lambda *_: None)
    monkeypatch.setattr(procs, "find_app_process", lambda *_a, **_k: None)
    data = tmp_path / "data"

    def make():
        cfg = HubConfig(data_dir=str(data), roots=[], icon_dirs=[], faustus_urls=[], jobs_enabled=False)
        hub = Hub(cfg, gpu_fn=lambda: [])
        hub._apps = {name: SimpleNamespace(id=name, name=name, family={}, launchable=True, launch=None, kind="app",
                                           port=None, host="127.0.0.1", folder=str(tmp_path / name))
                     for name in ("a", "b", "c")}
        hub.ports.prepare = lambda *_: {"ok": True}
        return hub

    hubs: list[Hub] = []

    def factory():
        hub = make()
        hubs.append(hub)
        return hub

    yield factory, running, data
    for hub in hubs:
        hub.close()


def saved_stops(data):
    return json.loads((data / "manual-stops.json").read_text(encoding="utf-8"))


def test_agent_stop_keeps_the_app_remembered_and_a_new_hub_brings_it_back(real_hub):
    factory, running, data = real_hub
    hub = factory()
    for name in ("a", "b", "c"):
        assert hub.start(name)["ok"]
    watch = hub.facet("keepalive")
    assert watch.remembered() == ["a", "b", "c"]

    # An agent stops a and c (as the tool does); the person stops b on the page.
    res = hub.stop("a", by="agent")
    running.discard("a")
    assert res["ok"]
    hub.stop("c", by="agent")
    running.discard("c")
    hub.stop("b")
    running.discard("b")
    assert watch.remembered() == ["a", "c"]                  # only the person's stop forgets the app
    assert hub.automation_blocked("a") and hub.automation_blocked("b")
    assert hub.stopped_by("a") == "agent" and hub.stopped_by("b") == "person"
    assert saved_stops(data)["by"] == {"a": "agent", "c": "agent"}

    # The Hub restarts: the agent stops are released, the person's stop stands.
    hub.close()
    again = factory()
    assert not again.automation_blocked("a") and not again.automation_blocked("c")
    assert again.automation_blocked("b") and again.stopped_by("b") == "person"
    plan = {item.app: item.skip for item in again.facet("app_restore").plan() if item.app in ("a", "b", "c")}
    assert plan == {"a": None, "c": None}                     # b is not remembered any more: the person stopped it
    report = again.facet("app_restore").run("boot", only=["a", "c"])["report"]
    assert {r["app"]: r["action"] for r in report["items"]} == {"a": "started", "c": "started"}
    assert running == {"a", "c"}


def test_an_agent_never_downgrades_the_persons_stop(real_hub):
    factory, running, data = real_hub
    hub = factory()
    hub.start("a")
    hub.stop("a")                       # the person
    hub.stop("a", by="agent")           # then an agent stops it again
    assert hub.stopped_by("a") == "person" and "a" not in saved_stops(data)["by"]
    hub.close()
    assert factory().automation_blocked("a")


def test_restart_is_not_a_stop_even_when_the_start_fails(real_hub, monkeypatch):
    factory, running, data = real_hub
    hub = factory()
    hub.start("a")
    monkeypatch.setattr(procs, "start_app", lambda *_a, **_k: {"ok": False, "error": "boom"})
    running.discard("a")
    res = hub.restart("a")
    assert not res["ok"]
    assert hub.facet("keepalive").remembered() == ["a"]       # a failed restart must not forget it
    assert hub.stopped_by("a") is None                         # nothing holds it: the next restore starts it


def test_an_agent_stop_runs_out_and_the_watch_brings_the_app_back(real_hub, monkeypatch):
    factory, running, data = real_hub
    hub = factory()
    hub.start("a")
    hub.start("b")
    hub.stop("a", by="agent")
    hub.stop("b")
    running.difference_update({"a", "b"})
    watch = hub.facet("keepalive")
    assert hub.expired_agent_stops() == [] and watch.release_agent_stops() == []
    monkeypatch.setenv("HOARD_HUB_AGENT_STOP_HOLD_S", "0")
    assert hub.expired_agent_stops() == ["a"] and not hub.automation_blocked("a")
    assert hub.automation_blocked("b")                         # the person's stop never runs out
    assert watch.release_agent_stops() == ["a"]
    assert "a" in running and "b" not in running
    assert hub.stopped_by("a") is None and hub.expired_agent_stops() == []
    assert saved_stops(data)["stopped"] == ["b"]


def test_http_and_tool_stops_say_who_stopped(real_hub, monkeypatch):
    factory, running, data = real_hub
    hub = factory()
    hub.start("a")
    from hoard_link.hub import tools
    names = {t["name"] for t in tools.all_tools()}
    assert "hub_stop_app" in names
    calls = []
    monkeypatch.setattr(hub, "stop", lambda app_id, by="person": calls.append((app_id, by)) or {"ok": True})
    monkeypatch.setattr(hub, "stop_all", lambda by="person": calls.append(("*", by)) or {"ok": True})
    table = tools.handlers(hub)
    table["hub_stop_app"]({"app": "a"})
    table["hub_stop_all"]({})
    assert calls == [("a", "agent"), ("*", "agent")]


def test_hold_setting_is_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("HOARD_HUB_AGENT_STOP_HOLD_S", "90")
    assert core.agent_stop_hold_seconds() == 90
    monkeypatch.setenv("HOARD_HUB_AGENT_STOP_HOLD_S", "junk")
    assert core.agent_stop_hold_seconds() == core.AGENT_STOP_HOLD_S
    monkeypatch.delenv("HOARD_HUB_AGENT_STOP_HOLD_S")
    assert core.agent_stop_hold_seconds() == 1800.0


@pytest.mark.parametrize("by", ["person", "agent"])
def test_restore_never_releases_a_new_stop(real_hub, monkeypatch, by):
    factory, running, data = real_hub
    hub = factory()
    hub.start("a")
    hub.stop("a", by="agent")
    running.discard("a")
    monkeypatch.setenv("HOARD_HUB_AGENT_STOP_HOLD_S", "0")

    def during_restore(*_args, **_kwargs):
        monkeypatch.setenv("HOARD_HUB_AGENT_STOP_HOLD_S", "90")
        hub.stop("a", by=by)
        return {"ok": True}

    monkeypatch.setattr(hub.facet("app_restore"), "run", during_restore)
    hub.facet("keepalive").release_agent_stops()
    assert hub.stopped_by("a") == by
    assert saved_stops(data)["stopped"] == ["a"]


def test_stop_all_keeps_the_agent_origin_for_services(real_hub, monkeypatch):
    factory, _, _ = real_hub
    hub = factory()
    monkeypatch.setattr(hub.faustus_runtime, "available", lambda: True)
    monkeypatch.setattr(hub.faustus_runtime, "cancel_start", lambda: None)
    monkeypatch.setattr(hub.faustus_runtime, "run", lambda *_: {"ok": True})
    monkeypatch.setattr(hub.launcher, "services", lambda: [SimpleNamespace(id="fixture")])
    monkeypatch.setattr(hub.launcher, "statuses", lambda: [{"id": "fixture", "state": "running"}])
    monkeypatch.setattr(hub.launcher, "stop", lambda *_: {"ok": True})
    assert hub.stop_all(by="agent")["ok"]
    assert hub.stopped_by("faustus") == hub.stopped_by("service:fixture") == "agent"


def test_profile_tool_leaves_the_person_stop_intact(real_hub, monkeypatch):
    from hoard_link.hub import tools
    factory, _, _ = real_hub
    hub = factory()
    monkeypatch.setattr(hub, "profiles", lambda: {"work": SimpleNamespace(members=["a", "b"], commands=[])})
    hub.start("a")
    hub.stop("b")
    assert tools.handlers(hub)["hub_profile_stop"]({"name": "work"})["ok"]
    assert hub.stopped_by("a") == hub.stopped_by("profile:work") == "agent"
    assert hub.stopped_by("b") == "person"
    assert hub.facet("keepalive").remembered() == ["a"]
