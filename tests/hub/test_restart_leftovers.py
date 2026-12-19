import json
import socket

import pytest

from hoard_link.hub import mcp, procs
from .test_hub_and_server import served  # noqa: F401


def leftover():
    return {"ok": False, "error": "processes still running after stop",
            "pid": 800001, "stopped": [800001], "remaining": [800002]}


@pytest.mark.parametrize("automatic", [False, True])
def test_restart_when_only_a_child_remains(hub, monkeypatch, automatic):
    monkeypatch.setattr(hub, "_stop_app", lambda app: leftover())
    monkeypatch.setattr(procs, "pid_running", lambda pid: False)
    monkeypatch.setattr(hub, "start", lambda app, **kwargs: {"ok": True})
    result = hub.restart("launch", automatic=automatic)
    assert result["ok"] and result["stopped"] == leftover()


def test_restart_keeps_live_root_and_port_conflicts(hub, monkeypatch):
    app = hub.get("launch")
    monkeypatch.setattr(procs, "pid_running", lambda pid: True)
    assert not hub._can_restart(app, leftover())
    monkeypatch.setattr(procs, "pid_running", lambda pid: False)
    with socket.socket() as listener:
        listener.bind((app.host, app.port))
        listener.listen()
        assert not hub._can_restart(app, leftover())
    assert not hub._can_restart(app, dict(leftover(), stopped=[]))
    assert not hub._can_restart(app, {"ok": False, "error": "refusing"})


def test_restart_through_mcp_preserves_leftovers(served, monkeypatch):
    hub, url = served
    monkeypatch.setenv("HOARD_HUB_URL", url)
    monkeypatch.setattr(mcp, "_token", lambda: hub.token)
    monkeypatch.setenv("HOARD_HUB_AUTOSTART", "0")
    with monkeypatch.context() as patch:
        patch.setattr(hub, "_stop_app", lambda app: leftover())
        response = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "hub_restart_app", "arguments": {"app": "launch"}}})
    result = json.loads(response["result"]["content"][0]["text"])
    assert result["ok"] and result["stopped"]["remaining"] == [800002]
    assert procs.health(hub.get("launch")).state == "healthy"
