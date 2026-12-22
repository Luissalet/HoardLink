import json
import socket
import threading

import pytest

from hoard_link.hub import core, mcp, procs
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


def held_port(app):
    listener = socket.socket()
    listener.bind((app.host, app.port))
    listener.listen()
    return listener


@pytest.mark.parametrize("automatic", [False, True])
def test_restart_waits_for_a_child_that_lets_go_of_the_port_late(hub, monkeypatch, automatic):
    listener = held_port(hub.get("launch"))
    started = []
    monkeypatch.setattr(hub, "_stop_app", lambda app: leftover())
    monkeypatch.setattr(procs, "pid_running", lambda pid: False)
    monkeypatch.setattr(hub, "start", lambda app, **kwargs: started.append(listener.fileno()) or {"ok": True})
    late = threading.Timer(1.0, listener.close)
    late.start()
    try:
        assert hub.restart("launch", automatic=automatic)["ok"]
    finally:
        late.join()
        listener.close()
    assert started == [-1]                                   # only once the port was free


def test_restart_gives_up_on_a_port_nobody_lets_go(hub, monkeypatch):
    listener = held_port(hub.get("launch"))
    monkeypatch.setattr(core, "RESTART_WAIT_S", 0.5)
    monkeypatch.setattr(hub, "_stop_app", lambda app: leftover())
    monkeypatch.setattr(procs, "pid_running", lambda pid: False)
    monkeypatch.setattr(hub, "start", lambda app, **kwargs: pytest.fail("started on a port that is taken"))
    try:
        assert hub.restart("launch") == leftover()
    finally:
        listener.close()


def test_restart_does_not_wait_when_the_stop_was_refused(hub, monkeypatch):
    monkeypatch.setattr(core.time, "sleep", lambda s: pytest.fail("waited for nothing"))
    assert not hub._ready_to_restart(hub.get("launch"), {"ok": False, "error": "refusing"})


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


def test_the_apps_reserve_memory_for_eight_threads_of_maths_and_no_more_unless_told():
    from hoard_link.hub.__main__ import lean_maths
    seen = []
    for windows, cores, env in ((True, 20, {}), (True, 20, {"OPENBLAS_NUM_THREADS": "20"}), (True, 8, {}), (False, 20, {})):
        lean_maths(env, windows, cores)
        seen.append(env.get("OPENBLAS_NUM_THREADS"))
    assert seen == ["8", "20", None, None]
