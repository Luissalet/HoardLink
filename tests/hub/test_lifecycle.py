from types import SimpleNamespace

import pytest

from hoard_link import _hubclient
from hoard_link.hub import lifecycle, mcp, watchdog
from hoard_link.hub.keepalive import KeepAliveFacet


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


def test_restart(hub):
    assert lifecycle.operate(hub, "stop-other-app")["status"] == 400
    assert lifecycle.operate(hub, "restart")["ok"]
    assert hub.lifecycle.wait() == "restart"
    assert not watchdog.closed_by_person(hub.config.data_dir)
    del hub.lifecycle
    assert not lifecycle.operate(hub, "stop")["ok"]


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
