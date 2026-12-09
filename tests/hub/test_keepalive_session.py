"""Restore previously running applications on the serving Hub's boot pass."""
from types import SimpleNamespace

import pytest

from hoard_link.hub import facets, procs
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub


@pytest.mark.parametrize("manually_stop", [False, True], ids=["all-running", "manual-stop"])
def test_cold_boot_restores_previous_app_session(tmp_path, monkeypatch, manually_stop):
    ids = ("fixture-a", "fixture-b", "fixture-c")
    apps = {name: SimpleNamespace(id=name, family={}, launchable=True, launch=None)
            for name in (*ids, "explicit-only", "on-demand")}
    apps["explicit-only"].family["auto_start"] = False
    cfg = HubConfig(data_dir=str(tmp_path), roots=[], icon_dirs=[], faustus_urls=[], jobs_enabled=False)
    (tmp_path / "keep-alive.json").write_text('{"apps": []}', encoding="utf-8")
    running = set()
    started = []

    def start_fixture(app, *_args, **_kwargs):
        started.append(app.id)
        running.add(app.id)
        return {"ok": True, "ready": True}

    def stop_fixture(_hub, app):
        running.discard(app.id)
        return {"ok": True}

    monkeypatch.setattr(facets, "start_all", lambda *_: None)
    monkeypatch.setattr(procs, "health",
                        lambda app: procs.Health("healthy" if app.id in running else "down"))
    monkeypatch.setattr(procs, "start_app", start_fixture)
    monkeypatch.setattr(Hub, "_running_pid", lambda *_: None)
    monkeypatch.setattr(Hub, "_stop_app", stop_fixture)

    def new_hub():
        hub = Hub(cfg, gpu_fn=lambda: [])
        hub._apps = apps
        hub.ports.prepare = lambda *_: {"ok": True}
        return hub

    first = new_hub()
    try:
        assert first.facet("keepalive").check(boot=True) == []
        assert not started
        for app_id in (*ids, "explicit-only"):
            assert first.start(app_id)["ok"]
        if manually_stop:
            assert first.stop(ids[-1])["ok"]
        running.clear()  # A PC restart also takes down every app process.
        started.clear()
        second = new_hub()
        try:
            watch = second.facet("keepalive")
            assert watch.check() == []
            assert watch.check(boot=True) == []          # the keep-alive list alone does not restore
            assert not started
            report = second.facet("app_restore").boot()
            assert set(started) == set(ids[:-1] if manually_stop else ids)
            outcome = {row["app"]: (row["action"], row.get("reason")) for row in report["items"]}
            if manually_stop:
                assert ids[-1] not in outcome          # an explicit stop made the Hub forget it
            assert watch.apps() == []
            assert not watch.check()
            if manually_stop:
                assert second.automation_blocked(ids[-1])
                assert second.start(ids[-1])["ok"]
                assert not second.automation_blocked(ids[-1])
        finally:
            second.close()
    finally:
        first.close()
