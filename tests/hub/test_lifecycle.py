import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace

import pytest

from hoard_link import _hubclient
from hoard_link.hub import lifecycle, mcp, watchdog
from hoard_link.hub.keepalive import KeepAliveFacet
from hoard_link.hub.agora_console import AgoraConsoleFacet
from hoard_link.hub.hub_app_calls import HubAppCallsFacet
from hoard_link.hub import tools


@pytest.fixture
def hub(tmp_path):
    integration = SimpleNamespace(active={})
    hub = SimpleNamespace(config=SimpleNamespace(data_dir=str(tmp_path)),
                          facet={"integration": integration}.get,
                          jobs=SimpleNamespace(list=lambda: []),
                          link=SimpleNamespace(gate=SimpleNamespace(active=0, waiting=0)),
                          leases=SimpleNamespace(status=lambda: {"leases": [], "queue": []}))
    hub.lifecycle = lifecycle.Lifecycle(hub)
    return hub


def test_busy_and_stop(hub):
    control = hub.lifecycle
    active = hub.facet("integration").active
    active["task"] = "run"
    assert control.request("restart")["blockers"] == ["integration"]
    active.clear()
    assert control.request("stop")["ok"]
    assert control.request("restart")["status"] == 409
    assert control.wait() == "stop"
    assert watchdog.closed_by_person(hub.config.data_dir)


def test_the_person_can_close_a_busy_hub(hub):
    hub.facet("integration").active["task"] = "run"
    assert not lifecycle.operate(hub, "stop")["ok"]
    assert lifecycle.operate(hub, "stop", force=True)["ok"]
    assert hub.lifecycle.wait() == "stop"
    assert watchdog.closed_by_person(hub.config.data_dir)


def test_the_hub_stops_when_its_window_ends(hub):
    hub.facet("integration").active["task"] = "run"
    hub.lifecycle.window_closed()
    assert hub.lifecycle.wait() == "stop"
    assert watchdog.closed_by_person(hub.config.data_dir)


def test_restart(hub):
    assert lifecycle.operate(hub, "stop-other-app")["status"] == 400
    assert lifecycle.operate(hub, "restart")["ok"]
    assert hub.lifecycle.wait() == "restart"
    assert not watchdog.closed_by_person(hub.config.data_dir)
    del hub.lifecycle
    assert not lifecycle.operate(hub, "stop")["ok"]


def test_existing_post_blocks_shutdown(hub):
    control = hub.lifecycle
    assert control.admit_post() and control.admit_post()
    assert control.request("restart")["blockers"] == ["http"]
    control.finish_post()
    assert control.request("restart")["ok"]
    assert not control.admit_post()
    control.finish_post()
    assert control.wait() == "restart"


def test_automations_and_app_proxy_cannot_stop_server(hub):
    hub.get = lambda name: None
    args = {"action": "stop", "hub_operator": True}
    assert tools.call(hub, "hub_lifecycle", args)["status"] == 403
    req = SimpleNamespace(path="/api/apps/hoardhub/call", caller=lambda: "darwin",
                          body={"tool": "hub_lifecycle", "arguments": args})
    assert HubAppCallsFacet(hub).post(req).status == 403
    assert hub.lifecycle.action is None


def test_other_space_turn():
    def view(db):
        db.executescript("CREATE TABLE leader_turns(state); CREATE TABLE workers(state);")
        return SimpleNamespace(_db_lock=threading.Lock(), _db=lambda: db)

    with closing(sqlite3.connect(":memory:")) as root, closing(sqlite3.connect(":memory:")) as other:
        console = view(root)
        console._space_views_lock = threading.Lock()
        console._space_views = {"example": view(other)}
        assert not AgoraConsoleFacet.busy_for_shutdown(console)
        other.execute("INSERT INTO leader_turns VALUES ('working')")
        assert AgoraConsoleFacet.busy_for_shutdown(console)


@pytest.mark.parametrize("who,code", [(None, 401), ("darwin", 403)])
def test_own_token_required(hub, who, code):
    req = SimpleNamespace(path="/api/hub-lifecycle", caller=lambda: who, body={"action": "stop"})
    assert KeepAliveFacet(hub).post(req)["status"] == code
    assert KeepAliveFacet(hub).get(req)["status"] == code
    assert hub.lifecycle.action is None


def test_offline_status_never_launches(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp, "_hub_up", lambda: False)
    monkeypatch.setattr(mcp, "_request", lambda *a, **kw: (None, None))
    monkeypatch.setattr(_hubclient, "hub_up", lambda url: False)
    monkeypatch.setattr(_hubclient, "start_headless", lambda url: pytest.fail("unexpected launch"))
    monkeypatch.setenv("HOARD_HUB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HOARD_HUB_AUTOSTART", "1")
    watchdog.mark_closed(str(tmp_path))
    assert not _hubclient.ensure_hub()
    request = {"method": "tools/call", "params": {"name": "hub_lifecycle"}}
    assert "unreachable" in mcp.handle(request)["result"]["content"][0]["text"]
    calls = []
    monkeypatch.setattr(_hubclient, "ensure_hub", lambda url, explicit: calls.append(explicit))
    request["params"]["arguments"] = {"action": "start"}
    assert mcp.handle(request)["result"]["isError"]
    assert calls == [True]


def test_a_restart_keeps_the_card_reservations(hub):
    held = {"leases": [{"owner": "voice"}], "queue": []}
    hub.leases.status = lambda: held
    assert hub.lifecycle.request("stop")["blockers"] == ["gpu"]
    held["queue"].append({"owner": "render"})
    assert hub.lifecycle.request("restart")["blockers"] == ["gpu"]
    held["queue"].clear()
    assert hub.lifecycle.request("restart")["ok"]
