"""Opt-in endurance check with the real local stdio fixture and HTTP server."""

import json
import os
from pathlib import Path
import sys
import time

import httpx
import psutil
import pytest

from hoard_link.hub import mcp_relay
from tests.hub.test_mcp_relay import _HEADERS, relay  # noqa: F401


@pytest.mark.skipif(os.environ.get("HOARD_TEST_RELAY_STRESS") != "1", reason="opt-in 200-client relay check")
def test_relay_sweeps_bridges_after_200_client_departures(relay, monkeypatch):
    cap = mcp_relay.MAX_SESSIONS_PER_APP
    monkeypatch.setattr(mcp_relay, "IDLE_CLOSE_S", 5)
    monkeypatch.setattr(mcp_relay, "DETACHED_CLOSE_S", 2)
    monkeypatch.setattr(mcp_relay, "SWEEP_S", .25)
    monkeypatch.setattr(mcp_relay, "SSE_KEEPALIVE_S", .1)
    script = (relay.root / "bridge.py").resolve()
    # Use the real interpreter to keep one OS process per bridge even on Windows venvs.
    manifest_path = relay.root / "faustus-plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["mcp"]["command"] = getattr(sys, "_base_executable", sys.executable)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    spawned = set()
    peak = 0
    launch = mcp_relay.proc.popen

    def is_bridge(child):
        try:
            return any(Path(arg) == script for arg in child.cmdline()[1:])
        except psutil.NoSuchProcess:
            return False

    def live_bridges():
        return sum(is_bridge(child) for child in psutil.Process().children())

    def launch_and_count(argv, **kwargs):
        nonlocal peak
        process = launch(argv, **kwargs)
        child = psutil.Process(process.pid)
        if is_bridge(child):
            spawned.add(child)
            peak = max(peak, sum(bridge.is_running() for bridge in spawned))
        return process

    monkeypatch.setattr(mcp_relay.proc, "popen", launch_and_count)

    modes = {"delete": 0, "leave": 0, "cut_stream": 0}
    endpoint = relay.url + "/api/mcp/apps/fixture/mcp"
    started = time.monotonic()
    for i in range(200):
        with httpx.Client(trust_env=False, timeout=15) as client:
            init = client.post(endpoint, headers=_HEADERS, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                           "clientInfo": {"name": f"endurance-{i}", "version": "1"}},
            })
            assert init.status_code == 200 and "Mcp-Session-Id" in init.headers, (i, init.status_code, init.text)
            assert "result" in init.json(), init.text
            headers = {**_HEADERS, "Mcp-Session-Id": init.headers["Mcp-Session-Id"]}
            ping = client.post(endpoint, headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "ping"})
            assert ping.status_code == 200 and ping.json()["result"] == {}, (i, ping.text)
            if i % 3 == 0:
                client.delete(endpoint, headers=headers).raise_for_status()
                modes["delete"] += 1
            elif i % 3 == 1:
                modes["leave"] += 1
            else:
                with client.stream("GET", endpoint, headers={**headers, "Accept": "text/event-stream"}) as stream:
                    stream.raise_for_status()
                    assert stream.headers["content-type"] == "text/event-stream"
                    assert next(stream.iter_lines()) == ": keepalive"
                modes["cut_stream"] += 1
            assert peak <= cap, (i, peak, cap)

    sweep_started = time.monotonic()
    deadline = sweep_started + 20
    while (live_bridges() or relay.facet.session_count()) and time.monotonic() < deadline:
        time.sleep(.05)
    print(json.dumps({"clients": modes, "fixture_processes_started": len(spawned), "peak": peak,
                      "cap": cap, "live_bridges": live_bridges(), "sessions": relay.facet.session_count(),
                      "seconds": round(time.monotonic() - started, 2),
                      "sweep_seconds": round(time.monotonic() - sweep_started, 2)}))
    assert len(spawned) == 200 and 0 < peak <= cap
    assert live_bridges() == 0
    assert relay.facet._sessions == {}
