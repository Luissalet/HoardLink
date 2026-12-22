"""Real stdio children and an SDK client over the Hub's normal HTTP server."""
import asyncio
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
import queue
import sys
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from hoard_link.hub import registry
from hoard_link.hub.events import EventLog
from hoard_link.hub.mcp_relay import McpRelayFacet, launch_spec
from hoard_link.hub.server import make_server


BRIDGE = '''import json, os, sys, time
from pathlib import Path
def send(message):
    print(json.dumps({"jsonrpc":"2.0", **message}), flush=True)
pending = None
trace = None
for line in sys.stdin:
    message = json.loads(line)
    method = message.get("method")
    ident = message.get("id")
    if method == "initialize":
        trace = Path.cwd() / (message["params"]["clientInfo"]["name"] + ".stdin.jsonl")
    if trace is not None:
        with trace.open("a", encoding="utf-8") as file:
            file.write(json.dumps(message) + "\\n")
    if method == "initialize":
        send({"id":ident, "result":{"protocolVersion":message["params"]["protocolVersion"], "capabilities":{"tools":{"listChanged":True}, "prompts":{}, "resources":{}}, "serverInfo":{"name":"fixture", "version":"1"}, "instructions":"Read the app skills before acting"}})
    elif method == "tools/list":
        if (trace.parent / "hold-list").exists():
            end = time.monotonic() + 15
            while (trace.parent / "hold-list").exists() and time.monotonic() < end:
                time.sleep(.02)
        schema = trace.parent / "test-schema.txt"
        name = schema.read_text(encoding="ascii").strip() if schema.is_file() else "read"
        send({"id":ident, "result":{"tools":[{"name":name, "description":"Read fixture", "inputSchema":{"type":"object"}, "annotations":{"readOnlyHint":True}}]}})
    elif method == "prompts/list":
        send({"id":ident, "result":{"prompts":[{"name":"skills", "description":"App procedures"}]}})
    elif method == "resources/list":
        send({"id":ident, "result":{"resources":[]}})
    elif method == "tools/call":
        arguments = message["params"].get("arguments", {})
        if arguments.get("exit"):
            sys.exit(2)
        if arguments.get("immediate"):
            if "catalog_notice" in arguments:
                send({"method":"notifications/tools/list_changed","params":arguments["catalog_notice"]})
            for index in range(arguments.get("progress", 0)):
                send({"method":"notifications/progress","params":{"progress":index}})
            send({"id":ident, "result":{"content":[{"type":"text", "text":"read from PC"}]}})
            continue
        pending = ident
        send({"method":"notifications/tools/list_changed"})
        send({"id":"server-ping", "method":"ping"})
    elif ident == "server-ping":
        send({"id":pending, "result":{"content":[{"type":"text", "text":"read from PC"}], "structuredContent":{"cwd":os.getcwd(), "url":os.environ["APP_ENDPOINT"], "token_file":os.environ["APP_TOKEN_FILE"]}, "isError":False}})
    elif method == "ping":
        send({"id":ident, "result":{}})
'''


@pytest.fixture
def relay(tmp_path):
    script = tmp_path / "bridge.py"
    script.write_text(BRIDGE, encoding="utf-8")
    manifest = {"schema": 1, "id": "fixture", "name": "Fixture", "defaults": {"TOKEN_FILE": "{FIXTURE_DIR}/data/token"},
                "app": {"url_default": "http://127.0.0.1:59381", "ui_url": "{APP_URL}"},
                "mcp": {"transport": "stdio", "command": sys.executable, "args": ["{FIXTURE_DIR}/bridge.py"],
                        "env": {"APP_ENDPOINT": "{APP_URL}", "APP_TOKEN_FILE": "{TOKEN_FILE}"}}}
    path = tmp_path / "faustus-plugin.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    app = registry.read_manifest(path)
    from hoard_link.hub.config import HubConfig
    apps = [app]
    hub = SimpleNamespace(config=HubConfig(port=0, data_dir=str(tmp_path / "hub"), faustus_python=sys.executable),
                          token="hub-secret", apps=apps, events=EventLog(None),
                          _snapshot_epoch=object(), snapshot=lambda: {"apps": []},
                          get=lambda ident: next((candidate for candidate in apps if candidate.id == ident), None))
    facet = McpRelayFacet(hub)
    hub.facets = [facet]
    hub.facet = lambda ident: facet if ident == facet.id else None
    hub.token_owner = lambda value: "hub" if value == hub.token else None
    server = make_server(hub, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_port}", facet=facet, app=app, root=tmp_path, hub=hub)
    finally:
        facet.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        hub.events.close()


def test_manifest_resolution_uses_installed_pc_paths_and_assigned_port(relay):
    relay.app.url = "http://127.0.0.1:59382"
    argv, env = launch_spec(relay.hub, relay.app)
    assert argv == [sys.executable, str(relay.root) + "/bridge.py"]
    assert env["APP_ENDPOINT"] == relay.app.url
    assert env["APP_TOKEN_FILE"] == relay.app.token_file


def test_connecting_a_bridge_never_lets_it_start_the_app(relay):
    manifest = json.loads((relay.root / "faustus-plugin.json").read_text(encoding="utf-8"))
    manifest["x-family"] = {"canonical_id": "new-name"}
    manifest["mcp"]["env"]["OLD_NAME_URL"] = "{APP_URL}"
    (relay.root / "faustus-plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    _, env = launch_spec(relay.hub, relay.app)
    assert [env[name + "_BRIDGE_AUTOSTART"] for name in ("FIXTURE", "NEW_NAME", "OLD_NAME")] == ["0", "0", "0"]
    assert relay.facet.describe("fixture")["folder"] == str(relay.root)


@pytest.fixture
def placed(relay):
    relay.app.id = "prometheus"
    manifest = json.loads((relay.root / "faustus-plugin.json").read_text(encoding="utf-8"))
    manifest["mcp"]["command"] = "{PYTHON}"
    manifest["defaults"]["PYTHON"] = sys.executable
    (relay.root / "faustus-plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    state = {"location": "sparks", "node": {"ssh": "Spark3", "name": "Spark3"},
             "urls": {"prometheus": "https://spark3.example.ts.net:5205/"}, "job": {"running": False}}
    relay.hub.placement = SimpleNamespace(state=lambda: state)
    return state


def test_placed_bridge_uses_remote_runtime_and_token_without_starting_app(relay, placed):
    import shlex
    from hoard_link.hub.placement import SPARK_STACK
    argv, env = launch_spec(relay.hub, relay.app)
    assert argv[0] == "ssh"
    assert argv[-2] == "Spark3"
    command = shlex.split(argv[-1])
    assert command[:3] == ["cd", SPARK_STACK + "/prometheus", "&&"]
    assert "APP_ENDPOINT=http://127.0.0.1:5205" in command
    assert "APP_TOKEN_FILE=" + SPARK_STACK + "/prometheus/data/token" in command
    assert "PROMETHEUS_BRIDGE_AUTOSTART=0" in command
    assert SPARK_STACK + "/prometheus/venv/bin/python" in command
    assert SPARK_STACK + "/prometheus/bridge.py" in command
    assert str(relay.root) not in argv[-1]
    placed["location"] = "pc"
    assert launch_spec(relay.hub, relay.app)[0][0] == sys.executable


def test_placed_health_and_metadata_follow_placement(relay, placed):
    seen = []
    def ssh(command, **kwargs):
        seen.append(command)
        return json.dumps([200, {"service": "prometheus-hoard"}])
    relay.hub.placement._ssh = ssh
    description = relay.facet.describe("prometheus", check=True)
    assert description["app_url"] == placed["urls"]["prometheus"].rstrip("/")
    assert description["location"] == "sparks"
    assert description["health"]["body"] == {"service": "prometheus-hoard"}
    assert description["health"]["reachable"] is True
    assert len(seen) == 1
    assert "/prometheus/data/token" in seen[0]
    assert relay.facet._sessions == {}


@pytest.mark.parametrize("error", [OSError("SSH unavailable"), ValueError("bad remote response")])
def test_placed_health_failure_does_not_probe_pc_or_start_bridge(relay, placed, monkeypatch, error):
    def fail(*args, **kwargs):
        raise error
    relay.hub.placement._ssh = fail
    from hoard_link.hub import contract
    monkeypatch.setattr(contract, "_get", lambda *args: pytest.fail("PC health must not be used"))
    result = relay.facet.describe("prometheus", check=True)
    assert result["health"]["reachable"] is False
    assert result["health"]["status_code"] is None
    assert relay.facet._sessions == {}


def test_placed_legacy_resolution_still_matches_saved_pc_command(relay, placed):
    with httpx.Client(trust_env=False) as client:
        response = client.post(relay.url + "/api/mcp/resolve", headers={"Authorization": "Bearer hub-secret"},
            json={"command": sys.executable, "args": [str(relay.root) + "/bridge.py"]})
    assert response.json()["app"]["id"] == "prometheus"


@pytest.mark.parametrize(("changes", "error"), [
    ({"job": {"running": True}}, "placement is moving"),
    ({"node": None}, "No target Spark is configured"),
])
def test_unavailable_placement_never_spawns_pc_bridge(relay, placed, changes, error):
    placed.update(changes)
    with pytest.raises(ValueError, match=error):
        launch_spec(relay.hub, relay.app)
    with httpx.Client(trust_env=False) as client:
        response = client.post(relay.url + "/api/mcp/resolve", headers={"Authorization": "Bearer hub-secret"},
            json={"command": sys.executable, "args": [str(relay.root) + "/bridge.py"]})
    assert response.status_code == 422
    assert error in response.json()["error"]
    assert relay.facet._sessions == {}


def test_metadata_requires_existing_hub_credential_and_never_starts_child(relay):
    with httpx.Client(trust_env=False) as client:
        assert client.get(relay.url + "/api/mcp/apps/fixture").status_code == 401
        response = client.get(relay.url + "/api/mcp/apps/fixture", headers={"Authorization": "Bearer hub-secret"})
        assert response.status_code == 200
        assert response.json()["app_url"] == relay.app.url
        assert "token" not in response.text
        assert relay.facet._sessions == {}
        own = client.get(relay.url + "/api/mcp/apps/hoardhub", headers={"Authorization": "Bearer hub-secret"})
        assert own.status_code == 200
        assert own.json()["app_url"] == relay.hub.config.url


def test_legacy_resolution_matches_only_installed_manifest(relay):
    argv, _ = launch_spec(relay.hub, relay.app)
    with httpx.Client(trust_env=False) as client:
        headers = {"Authorization": "Bearer hub-secret"}
        payload = {"command": argv[0], "args": argv[1:]}
        response = client.post(relay.url + "/api/mcp/resolve", json=payload, headers=headers)
        assert response.json()["app"]["id"] == "fixture"
        payload["args"] = ["someone-elses-server.py"]
        assert client.post(relay.url + "/api/mcp/resolve", json=payload, headers=headers).json() == {"app": None}
        assert client.post(relay.url + "/api/mcp/resolve", json=payload).status_code == 401
    assert relay.facet._sessions == {}


@pytest.mark.asyncio
async def test_sdk_initialization_tools_skills_server_ping_and_cleanup(relay):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async with streamablehttp_client(relay.url + "/api/mcp/apps/fixture/mcp", headers={"Authorization": "Bearer hub-secret"}) as (read, write, _):
        async with ClientSession(read, write) as session:
            initialized = await session.initialize()
            assert initialized.instructions == "Read the app skills before acting"
            assert (await session.list_tools()).tools[0].annotations.readOnlyHint is True
            assert (await session.list_prompts()).prompts[0].name == "skills"
            assert (await session.list_resources()).resources == []
            child = next(iter(relay.facet._sessions.values()))
            result = await asyncio.wait_for(session.call_tool("read", {}), timeout=10)
            assert result.content[0].text == "read from PC"
            assert result.structuredContent["url"] == relay.app.url
            assert result.structuredContent["token_file"] == relay.app.token_file
            assert str(relay.root).lower() == result.structuredContent["cwd"].lower()
            assert next(iter(relay.facet._sessions.values())) is child
    assert relay.facet._sessions == {}
    assert child.process.poll() is not None


@pytest.mark.asyncio
async def test_child_exit_unblocks_inflight_request(relay):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async with streamablehttp_client(relay.url + "/api/mcp/apps/fixture/mcp", headers={"Authorization": "Bearer hub-secret"}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            from mcp.shared.exceptions import McpError
            with pytest.raises(McpError, match="bridge exited"):
                await asyncio.wait_for(session.call_tool("read", {"exit": True}), timeout=5)
    assert relay.facet._sessions == {}


def test_a_bridge_that_needs_its_app_gets_it_opened_once(relay):
    script = relay.root / "bridge.py"
    script.write_text("import sys\nfrom pathlib import Path\nif not (Path.cwd() / 'open').exists(): sys.exit('open the app')\n" + script.read_text(encoding="utf-8"), encoding="utf-8")
    asked, works = [], [False]

    def start(app_id, wait=False):
        asked.append((app_id, wait))
        if works[0]:
            (relay.root / "open").write_text("", encoding="utf-8")
        return {"ok": works[0]}
    relay.hub.start = start
    hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "client", "version": "1"}}}
    with httpx.Client(trust_env=False, timeout=30, headers={"Authorization": "Bearer hub-secret", "Accept": "application/json, text/event-stream"}) as client:
        post = lambda: client.post(relay.url + "/api/mcp/apps/fixture/mcp", json=hello)          # noqa: E731
        assert "exited" in post().text and asked == [("fixture", True)]                         # it does not start: said once, not for ever
        works[0] = True
        assert "protocolVersion" in post().text and len(asked) == 2 and len(relay.facet._sessions) == 1
        relay.hub.automation_blocked = lambda app_id: True                                      # the person closed it on purpose
        (relay.root / "open").unlink()
        assert "exited" in post().text and len(asked) == 2


def test_missing_session_auth_and_cross_site_requests(relay):
    endpoint = relay.url + "/api/mcp/apps/fixture/mcp"
    with httpx.Client(trust_env=False) as client:
        for _ in range(10):
            unauthorized = client.post(endpoint, json={})
            assert unauthorized.status_code == 401
        headers = {"Authorization": "Bearer hub-secret"}
        assert client.post(endpoint, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 404
        assert client.delete(endpoint, headers=headers).status_code == 404
        assert client.post(endpoint, headers={**headers, "Sec-Fetch-Site": "cross-site"}, json={}).status_code == 403
    assert relay.facet._sessions == {}


def test_document_sized_messages_reuse_the_session(relay):
    endpoint = relay.url + "/api/mcp/apps/fixture/mcp"
    headers = {"Authorization": "Bearer hub-secret"}
    with httpx.Client(trust_env=False) as client:
        response = client.post(endpoint, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "fixture", "version": "1"}}})
        assert response.status_code == 200
        headers["Mcp-Session-Id"] = response.headers["Mcp-Session-Id"]
        try:
            response = client.post(endpoint, headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "ping",
                "params": {"document": "x" * (5 * 1024 * 1024)}})
            assert response.json() == {"jsonrpc": "2.0", "id": 2, "result": {}}
            assert len(relay.facet._sessions) == 1
            wrong_app = client.post(relay.url + "/api/mcp/apps/another/mcp", headers=headers,
                json={"jsonrpc": "2.0", "id": 3, "method": "ping"})
            assert wrong_app.status_code == 404
        finally:
            assert client.delete(endpoint, headers=headers).status_code == 200
    assert relay.facet._sessions == {}


_NOTICE = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
_HEADERS = {"Authorization": "Bearer hub-secret"}


def _checkout(root, revision):
    head = root / ".git" / "HEAD"
    head.parent.mkdir(exist_ok=True)
    head.write_text(revision + "\n", encoding="ascii")


def _wait_for_checkout(relay, app="fixture"):
    facet = relay.facet
    with facet._catalog_changed:
        assert facet._catalog_changed.wait_for(lambda: app not in facet._catalog_jobs, timeout=3)


def _start(relay, app="fixture", *, ready=True):
    relay.hub.events.emit("hub.app.started", {"app": app, "ready": ready})
    _wait_for_checkout(relay, app)


class _Peer:
    def __init__(self, client, relay, label, app):
        self.client = client
        self.endpoint = f"{relay.url}/api/mcp/apps/{app}/mcp"
        self.trace = relay.root / f"{label}.stdin.jsonl"
        self.label = label
        self.sent = []
        self.headers = _HEADERS.copy()
        self.session = None
        self.call("initialize", protocolVersion="2024-11-05", capabilities={},
                  clientInfo={"name": label, "version": "1"})
        self.session = relay.facet._sessions[self.headers["Mcp-Session-Id"]]

    def call(self, method, **params):
        message = {"jsonrpc": "2.0", "id": len(self.sent) + 1, "method": method, "params": params}
        self.sent.append(message)
        reply = self.client.post(self.endpoint, headers=self.headers, json=message).raise_for_status()
        self.headers["Mcp-Session-Id"] = reply.headers["Mcp-Session-Id"]
        return reply.json()["result"]

    def close(self):
        if self.session is None:
            return
        if not self.session._closed:
            self.client.delete(self.endpoint, headers=self.headers).raise_for_status()
        self.session = None
        received = [json.loads(line) for line in self.trace.read_text(encoding="utf-8").splitlines()]
        assert received == self.sent
        print(json.dumps({"client": self.label, "client_messages": len(self.sent), "bridge_stdin": len(received),
                          "methods": [row["method"] for row in received], "exact_match": True}))

    @contextmanager
    def listen(self):
        started = threading.Event()
        messages = queue.Queue()
        errors = []

        def listen():
            try:
                with httpx.stream("GET", self.endpoint, headers=self.headers, trust_env=False, timeout=8) as response:
                    response.raise_for_status()
                    started.set()
                    for line in response.iter_lines():
                        if line.startswith("data: "):
                            messages.put(json.loads(line[6:]))
            except Exception as exc:
                errors.append(exc)
                started.set()

        worker = threading.Thread(target=listen, daemon=True)
        worker.start()
        try:
            # The same budget as the stream's own connect timeout: 3 s was missed under the full parallel run.
            assert started.wait(8) and not errors
            yield messages
        finally:
            self.close()
            worker.join(timeout=3)
            assert not worker.is_alive() and not errors


@contextmanager
def _peer(relay, label, app="fixture"):
    with httpx.Client(trust_env=False, timeout=3) as client:
        peer = _Peer(client, relay, label, app)
        try:
            _wait_for_checkout(relay, app)
            yield peer
        finally:
            peer.close()


def _metadata(relay):
    return httpx.get(f"{relay.url}/api/mcp/apps/fixture", headers=_HEADERS, trust_env=False).raise_for_status().json()


def test_idle_bridge_exit_removes_session_without_a_followup_post(relay):
    with _peer(relay, "idle-exit") as peer, _peer(relay, "unaffected") as other:
        session_id = peer.session.id
        assert relay.facet._sessions[session_id] is peer.session
        assert peer.call("ping") == {}
        # EOF is caused by the fixture bridge's own exit after stdin closes.
        peer.session.process.stdin.close()
        assert peer.session.process.wait(timeout=10) == 0

        deadline = time.monotonic() + 3
        while session_id in relay.facet._sessions and time.monotonic() < deadline:
            time.sleep(.01)
        assert peer.session._closed
        assert session_id not in relay.facet._sessions
        assert other.call("ping") == {}
        assert peer.client.get(peer.endpoint, headers=peer.headers).status_code == 404

        with _peer(relay, "after-exit") as replacement:
            assert replacement.call("ping") == {}
            assert set(relay.facet._sessions) == {other.session.id, replacement.session.id}


def test_idle_bridge_exit_stays_tracked_until_its_notice_timer_finishes(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    expired, release = threading.Event(), threading.Event()
    real_expire = relay.facet._expire_notice

    def hold_expiry(session):
        expired.set()
        assert release.wait(5)
        real_expire(session)

    monkeypatch.setattr(relay.facet, "_expire_notice", hold_expiry)
    monkeypatch.setattr(mcp_relay, "NOTICE_WINDOW", .25)
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "eof-and-close") as peer, ThreadPoolExecutor(max_workers=1) as executor:
        _checkout(relay.root, "b" * 40)
        _start(relay)
        assert expired.wait(2)
        session = peer.session
        timer, = session._notice_timers
        real_join = timer.join
        eof_waiting = threading.Event()
        joined = threading.Barrier(3)

        def observed_join():
            eof_waiting.set()
            joined.wait(timeout=3)
            real_join()

        monkeypatch.setattr(timer, "join", observed_join)
        session.process.stdin.close()
        try:
            assert eof_waiting.wait(2)
            assert session._closed and relay.facet._sessions[session.id] is session
            closure = executor.submit(relay.facet.close)
            joined.wait(timeout=2)
            assert not closure.done()
        finally:
            release.set()
        closure.result(3)
        assert not timer.is_alive()
        assert session.id not in relay.facet._sessions


def test_notification_never_occupies_a_sequential_bridge(relay):
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "sequential") as peer:
        peer.call("tools/list")
        (relay.root / "hold-list").touch()
        _checkout(relay.root, "b" * 40)
        _start(relay)
        tick = time.monotonic()
        assert peer.call("ping") == {}
        assert peer.call("tools/call", name="read", arguments={"immediate": True})["content"][0]["text"] == "read from PC"
        assert peer.call("ping") == {}
        print(json.dumps({"sequential_normal_calls": 3, "elapsed_ms": round((time.monotonic() - tick) * 1000)}))


def test_restart_burst_notifies_first_and_last_only_and_isolates_other_app(relay):
    _checkout(relay.root, "a" * 40)
    relay.hub.apps.append(replace(relay.app, id="other"))
    with (_peer(relay, "active") as active, _peer(relay, "late") as late,
          _peer(relay, "other", "other") as other, active.listen() as incoming):
        for _ in range(12):
            _start(relay)
        assert active.session.events.empty() and late.session.events.empty() and incoming.empty()
        initial = _metadata(relay)
        assert (initial["tools_generation"], initial["version"]) == (0, "a" * 12)

        tick = time.monotonic()
        for number in range(12):
            _checkout(relay.root, f"{number:040x}")
            _start(relay)
        assert time.monotonic() - tick < 2
        assert incoming.get(timeout=1) == _NOTICE
        assert incoming.get(timeout=3) == _NOTICE
        assert late.session.events.qsize() == 1
        with late.listen() as delayed:
            assert delayed.get(timeout=1) == _NOTICE
            with pytest.raises(queue.Empty):
                delayed.get(timeout=.1)
            assert late.call("ping") == {}
        assert incoming.empty() and other.session.events.empty()
        assert active.call("ping") == {} and other.call("ping") == {}
        final = _metadata(relay)
        assert final["tools_generation"] == 12 and final["version"] == f"{11:040x}"[:12]
        assert relay.facet.handlers()["hub_mcp_apps"]({"app": "fixture"}) == final
        print(json.dumps({"same_commit": 0, "active": 2, "late": 1, "other": 0,
                          "generation": final["tools_generation"]}))


def test_client_list_within_window_keeps_the_trailing_notice(relay):
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "relist") as peer, peer.listen() as incoming:
        for revision in ("b" * 40, "c" * 40):
            _checkout(relay.root, revision)
            _start(relay)
        assert incoming.get(timeout=1) == _NOTICE
        assert peer.call("tools/list", cursor="previous-page")["tools"][0]["name"] == "read"
        assert incoming.get(timeout=3) == _NOTICE
        assert incoming.empty()
        print(json.dumps({"first": 1, "trailing_after_relist": 1}))


def test_first_session_records_full_checkout_before_any_start(relay):
    first = "a" * 40
    _checkout(relay.root, first)
    with _peer(relay, "already-running") as peer, peer.listen() as incoming:
        _start(relay)  # The app was already running when the session was created.
        with pytest.raises(queue.Empty):
            incoming.get(timeout=.1)
        _checkout(relay.root, first[:-1] + "b")  # Same abbreviated SHA.
        _start(relay)
        assert incoming.get(timeout=1) == _NOTICE
        state = _metadata(relay)
        assert state["tools_generation"] == 1 and state["version"] == first[:12]
        print(json.dumps({"initial_commit_restart": 0, "change_with_same_prefix": 1}))


@pytest.mark.parametrize("ready", [False, None])
def test_start_without_readiness_forces_a_trailing_notice(relay, ready):
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "not-ready") as peer, peer.listen() as incoming:
        _checkout(relay.root, "b" * 40)
        _start(relay, ready=ready)
        assert incoming.get(timeout=1) == _NOTICE
        assert peer.call("ping") == {}
        assert incoming.get(timeout=3) == _NOTICE
        assert incoming.empty()
        print(json.dumps({"generation_changes": 1, "ready": False, "notices": 2}))


def test_interrupted_sse_write_requeues_only_the_notice(relay):
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "recover-sse") as peer:
        _checkout(relay.root, "b" * 40)
        _start(relay)
        peer.call("tools/call", name="read", arguments={"immediate": True, "progress": 2})

        def disconnected(data):
            assert json.loads(data.decode().split("data: ", 1)[1]) == _NOTICE
            raise BrokenPipeError("simulated SSE disconnect after dequeue")

        handler = SimpleNamespace(send_response=lambda *_: None, send_header=lambda *_: None,
                                  end_headers=lambda: None, wfile=SimpleNamespace(write=disconnected))
        relay.facet._stream(handler, peer.session)
        assert peer.session.events.qsize() == 3
        with peer.listen() as incoming:
            messages = [incoming.get(timeout=1) for _ in range(3)]
            assert [message.get("params", {}).get("progress") for message in messages] == [0, 1, None]
            assert messages[-1] == _NOTICE and incoming.empty()
        print(json.dumps({"failed_sse_writes": 1, "recovered_notices": 1, "other_messages": [0, 1]}))


def test_slow_checkout_does_not_hold_start_event_or_other_app(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    _checkout(relay.root, "a" * 40)
    relay.hub.apps.append(replace(relay.app, id="other"))
    with _peer(relay, "slow-checkout"), _peer(relay, "unrelated-ping", "other") as other:
        entered, release, emitted, responded = (threading.Event() for _ in range(4))
        pings = []

        def held_checkout(_folder):
            entered.set()
            assert release.wait(5)
            return "b" * 40

        def emit():
            relay.hub.events.emit("hub.app.started", {"app": "fixture", "ready": True})
            emitted.set()

        def ping():
            pings.append(other.call("ping"))
            responded.set()

        monkeypatch.setattr(mcp_relay, "_checkout_version", held_checkout)
        monkeypatch.setattr(mcp_relay, "CHECKOUT_TIMEOUT", .1, raising=False)
        emitter = threading.Thread(target=emit, daemon=True)
        client = threading.Thread(target=ping, daemon=True)
        emitter.start()
        try:
            assert entered.wait(1)
            client.start()
            assert emitted.wait(.35), "Checkout blocked the start event emitter"
            assert responded.wait(.35), "Checkout blocked a different app's ping"
            deadline = time.monotonic() + 1
            while time.monotonic() < deadline:
                state = _metadata(relay)
                if state["tools_generation"] == 1:
                    break
                time.sleep(.01)
            assert state["tools_generation"] == 1 and state["version"] == "a" * 12
            assert pings == [{}]
        finally:
            release.set()
            emitter.join(timeout=2)
            if client.ident is not None:
                client.join(timeout=2)
        assert not emitter.is_alive() and not client.is_alive()
        _wait_for_checkout(relay)
        state = _metadata(relay)
        assert (state["tools_generation"], state["version"]) == (1, "b" * 12)
        print(json.dumps({"emitter_returned_before_release": True, "other_ping": 200, "retained_version": "a", "late_version": "b"}))


def test_new_generation_survives_prior_notice_in_flight(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    monkeypatch.setattr(mcp_relay, "NOTICE_WINDOW", .35)
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "notice-in-flight") as peer:
        first_written, release, second_written = (threading.Event() for _ in range(3))
        received, errors = [], []

        def write(raw):
            message = json.loads(raw.decode().split("data: ", 1)[1])
            received.append(message)
            (first_written if len(received) == 1 else second_written).set()

        def flush():
            if len(received) == 1:
                assert release.wait(5)

        handler = SimpleNamespace(send_response=lambda *_: None, send_header=lambda *_: None,
                                  end_headers=lambda: None, wfile=SimpleNamespace(write=write, flush=flush))

        def stream():
            try:
                relay.facet._stream(handler, peer.session)
            except BaseException as exc:
                errors.append(exc)

        reader = threading.Thread(target=stream, daemon=True)
        reader.start()
        try:
            _checkout(relay.root, "b" * 40)
            _start(relay)
            assert first_written.wait(1)
            peer.call("tools/list")
            _checkout(relay.root, "c" * 40)
            _start(relay)
            deadline = time.monotonic() + 2
            while peer.session._notice_deadline is not None and time.monotonic() < deadline:
                time.sleep(.01)
            assert peer.session._notice_deadline is None
            assert received == [_NOTICE] and peer.session.events.empty()
            release.set()
            assert second_written.wait(1), "The newer generation lost its notice in flight"
            assert received == [_NOTICE, _NOTICE]
            assert peer.call("ping") == {}
        finally:
            release.set()
            peer.close()
            reader.join(timeout=3)
        assert not reader.is_alive() and not errors
        print(json.dumps({"first_notice_in_flight_at_expiry": True, "notices": len(received), "ping": 200}))


def test_cold_descriptors_do_not_schedule_checkout_and_same_sha_restart_is_quiet(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    _checkout(relay.root, "a" * 40)
    entered, release = threading.Event(), threading.Event()
    reads = []
    actual = mcp_relay._checkout_version

    def held_checkout(folder):
        reads.append(threading.current_thread())
        entered.set()
        assert release.wait(5)
        return actual(folder)

    monkeypatch.setattr(mcp_relay, "_checkout_version", held_checkout)
    monkeypatch.setattr(mcp_relay, "CHECKOUT_TIMEOUT", 2)
    with ThreadPoolExecutor(max_workers=5) as pool:
        try:
            cold = list(pool.map(lambda _: _metadata(relay), range(5)))
            assert all((state["tools_generation"], state["version"]) == (0, None) for state in cold)
            assert not entered.is_set() and not reads
            relay.hub.events.emit("hub.app.started", {"app": "fixture", "ready": True})
            assert entered.wait(1)
            requests = [pool.submit(_metadata, relay) for _ in range(5)]
            _, pending = wait(requests, timeout=1)
            assert not pending, "Descriptors waited for the checkout reader"
            assert all(request.result()["version"] is None for request in requests)
            assert len(reads) == 1
        finally:
            release.set()
        _wait_for_checkout(relay)
        warm = list(pool.map(lambda _: _metadata(relay), range(5)))
    assert all((state["tools_generation"], state["version"]) == (0, "a" * 12) for state in warm)
    with _peer(relay, "cold-quiet") as peer:
        _start(relay)
        assert peer.session.ref == "a" * 40
        assert peer.session.events.empty()
        state = _metadata(relay)
        assert (state["tools_generation"], state["version"]) == (0, "a" * 12)
    assert len(reads) == 3 and reads[0] is reads[2] and reads[1] is not reads[0]


def test_bounded_initialize_does_not_block_other_apps_or_accept_a_late_reference(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    _checkout(relay.root, "a" * 40)
    relay.hub.apps.append(replace(relay.app, id="other"))
    entered, release, returning = threading.Event(), threading.Event(), threading.Event()
    real_checkout = mcp_relay._checkout_version
    calls = []

    def slow_initial(folder):
        if Path(folder) == relay.root and not calls:
            calls.append(threading.current_thread())
            entered.set()
            assert release.wait(5)
            returning.set()
        return real_checkout(folder)

    with (_peer(relay, "timeout-other", "other") as other,
          httpx.Client(trust_env=False, timeout=2) as client,
          ThreadPoolExecutor(max_workers=1) as pool):
        monkeypatch.setattr(mcp_relay, "_checkout_version", slow_initial)
        opening = pool.submit(_Peer, client, relay, "initialize-timeout", "fixture")
        peer = None
        try:
            assert entered.wait(1)
            assert not opening.done()
            assert not any(session.app_id == "fixture" for session in relay.facet._sessions.values())
            assert other.call("ping") == {}
            assert _metadata(relay)["version"] is None
            peer = opening.result(timeout=2)
            assert not release.is_set()
            assert peer.session.ref is None
            release.set()
            assert returning.wait(1)
            calls[0].join(timeout=1)
            assert not calls[0].is_alive() and peer.session.ref is None
            assert _metadata(relay)["version"] is None
            _start(relay)
            assert peer.session.events.get_nowait() == _NOTICE
            assert peer.session.ref == "a" * 40
            assert _metadata(relay)["tools_generation"] == 1
            _start(relay)
            assert peer.session.events.empty()
        finally:
            release.set()
            if peer is not None:
                peer.close()


def test_native_initialize_readers_are_bounded_and_reuse_released_slots(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    _checkout(relay.root, "a" * 40)
    limit = mcp_relay.INITIAL_CHECKOUT_LIMIT
    changed = threading.Condition()
    release = threading.Event()
    real_checkout = mcp_relay._checkout_version
    readers = []

    def held_checkout(folder):
        with changed:
            readers.append(threading.current_thread())
            changed.notify_all()
        assert release.wait(5)
        return real_checkout(folder)

    monkeypatch.setattr(mcp_relay, "_checkout_version", held_checkout)
    with ThreadPoolExecutor(max_workers=limit) as pool:
        try:
            calls = [pool.submit(relay.facet._session_reference, relay.root) for _ in range(limit)]
            with changed:
                assert changed.wait_for(lambda: len(readers) == limit, timeout=1)
            assert all(call.result(timeout=1) is None for call in calls)
            assert relay.facet._session_reference(relay.root) is None
            assert len(readers) == limit
            assert _metadata(relay)["version"] is None
        finally:
            release.set()
            for reader in list(readers):
                reader.join(timeout=1)
    assert all(not reader.is_alive() for reader in readers)
    assert relay.facet._session_reference(relay.root) == "a" * 40


def test_start_uses_each_session_reference_even_if_descriptor_already_knows_commit(relay):
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "at-a") as older:
        _checkout(relay.root, "b" * 40)
        with _peer(relay, "at-b") as newer:
            assert (older.session.ref, newer.session.ref) == ("a" * 40, "b" * 40)
            state = _metadata(relay)
            assert (state["tools_generation"], state["version"]) == (0, "b" * 12)
            _start(relay)
            assert older.session.events.get_nowait() == _NOTICE
            assert newer.session.events.empty()
            assert older.session.ref == newer.session.ref == "b" * 40
            assert _metadata(relay)["tools_generation"] == 1
            _start(relay)
            assert older.session.events.empty() and newer.session.events.empty()
            assert _metadata(relay)["tools_generation"] == 1


def test_expired_start_does_not_overwrite_newer_session_descriptor(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    _checkout(relay.root, "a" * 40)
    entered, release = threading.Event(), threading.Event()
    actual = mcp_relay._checkout_version

    def checkout(folder):
        version = actual(folder)
        if threading.current_thread().name == "mcp-checkout-read":
            entered.set()
            assert release.wait(5)
        return version

    monkeypatch.setattr(mcp_relay, "_checkout_version", checkout)
    monkeypatch.setattr(mcp_relay, "CHECKOUT_TIMEOUT", .15)
    relay.hub.events.emit("hub.app.started", {"app": "fixture", "ready": True})
    try:
        assert entered.wait(1)
        _checkout(relay.root, "b" * 40)
        with httpx.Client(trust_env=False, timeout=2) as client:
            peer = _Peer(client, relay, "newer-descriptor", "fixture")
            try:
                with relay.facet._catalog_changed:
                    assert relay.facet._catalog_changed.wait_for(
                        lambda: not relay.facet._catalog_jobs["fixture"].reading, timeout=1)
                assert peer.session.ref == "b" * 40
                assert _metadata(relay)["version"] == "b" * 12
                release.set()
                _wait_for_checkout(relay)
                assert peer.session.ref == "b" * 40
                assert _metadata(relay)["version"] == "b" * 12
            finally:
                peer.close()
    finally:
        release.set()


def test_start_sampled_before_initialize_leaves_the_new_reference_unchanged(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    _checkout(relay.root, "a" * 40)
    schema = relay.root / "test-schema.txt"
    schema.write_text("schema_a", encoding="ascii")
    sampled, release = threading.Event(), threading.Event()
    real_checkout = mcp_relay._checkout_version

    def checkout(folder):
        version = real_checkout(folder)
        if threading.current_thread().name == "mcp-checkout-read" and not sampled.is_set():
            sampled.set()
            assert release.wait(5)
        return version

    monkeypatch.setattr(mcp_relay, "_checkout_version", checkout)
    monkeypatch.setattr(mcp_relay, "CHECKOUT_TIMEOUT", 2)
    relay.hub.events.emit("hub.app.started", {"app": "fixture", "ready": True})
    try:
        assert sampled.wait(1)
        _checkout(relay.root, "b" * 40)
        schema.write_text("schema_b", encoding="ascii")
        with httpx.Client(trust_env=False, timeout=3) as client:
            peer = _Peer(client, relay, "late-old-start", "fixture")
            try:
                assert peer.session.ref == "b" * 40
                assert peer.call("tools/list")["tools"][0]["name"] == "schema_b"
                release.set()
                _wait_for_checkout(relay)
                assert peer.session.ref == "b" * 40 and peer.session.events.empty()
                assert _metadata(relay)["tools_generation"] == 0
                _checkout(relay.root, "a" * 40)
                schema.write_text("schema_a", encoding="ascii")
                _start(relay)
                assert peer.session.events.get_nowait() == _NOTICE
                assert peer.session.ref == "a" * 40
                assert _metadata(relay)["tools_generation"] == 1
                assert peer.call("tools/list")["tools"][0]["name"] == "schema_a"
            finally:
                peer.close()
    finally:
        release.set()


@pytest.mark.parametrize("starts", [("b",), ("invalid",), ("b", "a")])
def test_initialize_reconciles_completed_later_starts(relay, monkeypatch, starts):
    from hoard_link.hub import mcp_relay

    _checkout(relay.root, "a" * 40)
    schema = relay.root / "test-schema.txt"
    schema.write_text("schema_a", encoding="ascii")
    sampled, publish = threading.Event(), threading.Event()
    real_reference = relay.facet._session_reference

    def hold_reference(folder):
        ref = real_reference(folder)
        sampled.set()
        assert publish.wait(5)
        return ref

    monkeypatch.setattr(relay.facet, "_session_reference", hold_reference)
    monkeypatch.setattr(mcp_relay, "NOTICE_WINDOW", .25)
    with ThreadPoolExecutor(max_workers=1) as executor, httpx.Client(trust_env=False, timeout=5) as client:
        opening = executor.submit(_Peer, client, relay, "opening", "fixture")
        try:
            assert sampled.wait(3)
            for commit in starts:
                _checkout(relay.root, commit * 40)
                served = "b" if commit == "invalid" else commit
                schema.write_text(f"schema_{served}", encoding="ascii")
                _start(relay)
            assert not relay.facet._sessions
        finally:
            publish.set()
        peer = opening.result(4)
        try:
            expected_ref = None if starts[-1] == "invalid" else starts[-1] * 40
            assert peer.session.ref == expected_ref
            assert peer.call("tools/list")["tools"][0]["name"] == f"schema_{served}"
            with peer.listen() as incoming:
                assert incoming.get(timeout=2) == _NOTICE
                _checkout(relay.root, "c" * 40)
                schema.write_text("schema_c", encoding="ascii")
                _start(relay)
                assert incoming.get(timeout=2) == _NOTICE
                assert peer.call("tools/list")["tools"][0]["name"] == "schema_c"
        finally:
            peer.close()


def test_starting_bridge_does_not_block_another_application(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    relay.hub.apps.append(replace(relay.app, id="other"))
    with _peer(relay, "already-open", "other") as other:
        entered, release = threading.Event(), threading.Event()
        launch = mcp_relay.proc.popen

        def delayed_launch(*args, **kwargs):
            entered.set()
            assert release.wait(5)
            return launch(*args, **kwargs)

        monkeypatch.setattr(mcp_relay.proc, "popen", delayed_launch)
        with ThreadPoolExecutor(max_workers=2) as executor, httpx.Client(trust_env=False, timeout=5) as client:
            opening = executor.submit(_Peer, client, relay, "launch-held", "fixture")
            try:
                assert entered.wait(3)
                assert executor.submit(other.call, "ping").result(1) == {}
            finally:
                release.set()
                opening.result(4).close()


def test_bridge_notice_is_forwarded_while_relay_notice_is_in_flight(relay):
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "native-notice") as peer:
        _checkout(relay.root, "b" * 40)
        _start(relay)
        generated = peer.session.next_event(timeout=3)
        assert generated == _NOTICE
        peer.call("tools/call", name="read", arguments={"immediate": True, "catalog_notice": {"revision": "c"}})
        assert peer.session.next_event(timeout=3) == {**_NOTICE, "params": {"revision": "c"}}
        peer.session.finish_notice(generated, delivered=True)


def test_sse_exception_releases_the_catalog_notice_reservation(relay):
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "writer-exception") as peer:
        _checkout(relay.root, "b" * 40)
        _start(relay)

        def unavailable_writer(_data):
            raise ValueError("closed stream")

        handler = SimpleNamespace(send_response=lambda *_: None, send_header=lambda *_: None,
                                  end_headers=lambda: None, wfile=SimpleNamespace(write=unavailable_writer))
        with pytest.raises(ValueError, match="closed stream"):
            relay.facet._stream(handler, peer.session)
        assert peer.session._notice_inflight is None
        with peer.listen() as incoming:
            assert incoming.get(timeout=2) == _NOTICE


def test_overloaded_catalog_thread_start_preserves_debt_and_recovers(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    monkeypatch.setattr(mcp_relay, "NOTICE_WINDOW", .5)
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "thread-start") as peer:
        failed = set()
        start_thread = threading.Thread.start

        def start_once(thread):
            if thread.name in {"mcp-checkout-clock", "mcp-notice-fixture"} and thread.name not in failed:
                failed.add(thread.name)
                raise RuntimeError("no thread available")
            return start_thread(thread)

        monkeypatch.setattr(threading.Thread, "start", start_once)
        _checkout(relay.root, "b" * 40)
        _start(relay)
        assert failed == {"mcp-checkout-clock", "mcp-notice-fixture"}
        assert peer.session._notice_deadline is not None and not peer.session._notice_timers
        assert _metadata(relay)["tools_generation"] == 1
        with peer.listen() as incoming:
            assert incoming.get(timeout=2) == _NOTICE
            _checkout(relay.root, "c" * 40)
            _start(relay)
            assert incoming.get(timeout=2) == _NOTICE
            assert _metadata(relay)["tools_generation"] == 2
            assert peer.session.ref == "c" * 40
            assert all(worker.is_alive() for worker in relay.facet._catalog_workers)


@pytest.mark.parametrize("fail_every_timer", [False, True])
def test_unready_notice_debt_survives_timer_start_failure(relay, monkeypatch, fail_every_timer):
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "unready-timer") as peer:
        start_timer = threading.Timer.start
        attempts = 0

        def fail_timer(timer):
            nonlocal attempts
            attempts += 1
            if fail_every_timer or attempts == 1:
                raise RuntimeError("no timer thread available")
            return start_timer(timer)

        monkeypatch.setattr(threading.Timer, "start", fail_timer)
        _checkout(relay.root, "b" * 40)
        _start(relay, ready=None)
        session = peer.session
        first = session.next_event(timeout=2)
        assert first == _NOTICE
        deadline = session._notice_deadline
        relay.facet._finish_notice(session, first, delivered=True)
        assert attempts == 2
        assert session._force_notice
        assert session._notice_deadline == deadline
        assert session.next_event(timeout=4) == _NOTICE
        assert time.monotonic() >= deadline
        assert not session._force_notice


def test_event_stream_delivers_trailing_notice_when_neither_timer_nor_clock_start(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    _checkout(relay.root, "a" * 40)
    with httpx.Client(trust_env=False, timeout=30) as client:
        peer = _open(relay, client, "catalog-scheduling-outage")
        start_thread = threading.Thread.start

        def start(thread):
            if thread.name == "mcp-checkout-clock" or thread.name.startswith("mcp-notice-"):
                raise RuntimeError("no catalog clock or notice timer available")
            start_thread(thread)

        monkeypatch.setattr(threading.Thread, "start", start)
        monkeypatch.setattr(mcp_relay, "NOTICE_WINDOW", .1)
        monkeypatch.setattr(mcp_relay, "SSE_KEEPALIVE_S", 1)
        try:
            with client.stream("GET", peer.endpoint, headers=peer.headers) as response:
                response.raise_for_status()
                _checkout(relay.root, "b" * 40)
                relay.hub.events.emit("hub.app.started", {"app": "fixture", "ready": False})
                end = time.monotonic() + 8
                notices = []
                for line in response.iter_lines():
                    if line.startswith("data: "):
                        notices.append(json.loads(line[6:]))
                        if len(notices) == 2:
                            break
                    if time.monotonic() >= end:
                        break
            assert notices == [_NOTICE, _NOTICE]
            assert peer.call("ping") == {}
        finally:
            peer.close()


def test_expired_start_advances_only_sessions_older_than_that_start(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    _checkout(relay.root, "a" * 40)
    sampled, release = threading.Event(), threading.Event()
    real_checkout = mcp_relay._checkout_version

    def checkout(folder):
        version = real_checkout(folder)
        if threading.current_thread().name == "mcp-checkout-read" and not sampled.is_set():
            sampled.set()
            assert release.wait(5)
        return version

    monkeypatch.setattr(mcp_relay, "_checkout_version", checkout)
    monkeypatch.setattr(mcp_relay, "CHECKOUT_TIMEOUT", 1.5)
    with _peer(relay, "already-open-before-expiry") as older:
        original_seq = older.session.ref_seq
        relay.hub.events.emit("hub.app.started", {"app": "fixture", "ready": True})
        try:
            assert sampled.wait(1)
            _checkout(relay.root, "b" * 40)
            with httpx.Client(trust_env=False, timeout=3) as client:
                younger = _Peer(client, relay, "opened-after-start", "fixture")
                try:
                    younger_seq = younger.session.ref_seq
                    assert older.session.events.get(timeout=3) == _NOTICE
                    assert younger.session.events.empty()
                    assert original_seq < older.session.ref_seq < younger_seq
                    assert younger.session.ref_seq == younger_seq
                    assert older.session.ref == "a" * 40 and younger.session.ref == "b" * 40
                    release.set()
                    _wait_for_checkout(relay)
                    _checkout(relay.root, "a" * 40)
                    _start(relay)
                    assert younger.session.events.get_nowait() == _NOTICE
                    assert younger.session.ref == "a" * 40 and younger.session.ref_seq > younger_seq
                    assert older.session.ref_seq == younger.session.ref_seq  # a same-SHA result still advances order
                    assert older.session.events.empty()
                finally:
                    younger.close()
        finally:
            release.set()


def test_shared_read_only_uses_readiness_from_starts_newer_than_initialize(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    _checkout(relay.root, "a" * 40)
    peer_dir = relay.root / "held-peer"
    peer_dir.mkdir()
    _checkout(peer_dir, "d" * 40)
    relay.hub.apps.append(replace(relay.app, id="peer", folder=str(peer_dir)))
    entered, release = threading.Event(), threading.Event()
    real_checkout = mcp_relay._checkout_version

    def checkout(folder):
        if Path(folder) == peer_dir:
            entered.set()
            assert release.wait(5)
        return real_checkout(folder)

    monkeypatch.setattr(mcp_relay, "_checkout_version", checkout)
    monkeypatch.setattr(mcp_relay, "CHECKOUT_TIMEOUT", 2)
    with _peer(relay, "before-shared-start") as older:
        relay.hub.events.emit("hub.app.started", {"app": "peer", "ready": True})
        try:
            assert entered.wait(1)
            relay.hub.events.emit("hub.app.started", {"app": "fixture", "ready": False})
            _checkout(relay.root, "b" * 40)
            with httpx.Client(trust_env=False, timeout=3) as client:
                younger = _Peer(client, relay, "between-shared-starts", "fixture")
                try:
                    assert younger.session.ref == "b" * 40
                    _checkout(relay.root, "c" * 40)
                    relay.hub.events.emit("hub.app.started", {"app": "fixture", "ready": True})
                    release.set()
                    _wait_for_checkout(relay)
                    assert older.session.events.get_nowait() == younger.session.events.get_nowait() == _NOTICE
                    assert older.session.ref == younger.session.ref == "c" * 40
                    assert older.session.ref_seq == younger.session.ref_seq
                    assert older.session._force_notice and not younger.session._force_notice
                    state = _metadata(relay)
                    assert (state["tools_generation"], state["version"]) == (1, "c" * 12)
                finally:
                    younger.close()
        finally:
            release.set()


def test_session_keeps_schema_a_reference_while_other_checkout_blocks_start_reader(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    _checkout(relay.root, "a" * 40)
    other = relay.root / "other-app"
    other.mkdir()
    _checkout(other, "c" * 40)
    relay.hub.apps.append(replace(relay.app, id="other", folder=str(other)))
    schema = relay.root / "test-schema.txt"
    schema.write_text("schema_a", encoding="ascii")
    entered, release = threading.Event(), threading.Event()
    real_checkout = mcp_relay._checkout_version
    primary_reads = []

    def checkout(folder):
        if Path(folder) == other:
            entered.set()
            assert release.wait(5)
        version = real_checkout(folder)
        if Path(folder) == relay.root:
            primary_reads.append(version)
        return version

    monkeypatch.setattr(mcp_relay, "_checkout_version", checkout)
    monkeypatch.setattr(mcp_relay, "CHECKOUT_TIMEOUT", 1)
    relay.hub.events.emit("hub.app.started", {"app": "other", "ready": True})
    try:
        assert entered.wait(1)
        with httpx.Client(trust_env=False, timeout=2) as client:
            peer = _Peer(client, relay, "queued-reference", "fixture")
            try:
                assert peer.call("tools/list")["tools"][0]["name"] == "schema_a"
                _checkout(relay.root, "b" * 40)
                schema.write_text("schema_b", encoding="ascii")
                relay.hub.events.emit("hub.app.started", {"app": "fixture", "ready": True})
                release.set()
                _wait_for_checkout(relay)
                assert peer.call("tools/list")["tools"][0]["name"] == "schema_b"
                assert _metadata(relay)["version"] == "b" * 12
                assert not peer.session.events.empty(), (
                    "The open session served A but got no notice for B", primary_reads, _metadata(relay))
                assert peer.session.events.get_nowait() == _NOTICE
                assert primary_reads == ["a" * 40, "b" * 40]
                assert _metadata(relay)["tools_generation"] == 1
            finally:
                release.set()
                peer.close()
    finally:
        release.set()


def test_one_checkout_reader_bounds_thirty_timed_out_starts(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    _checkout(relay.root, "a" * 40)
    with _peer(relay, "checkout-pressure") as peer:
        entered, release, next_entered, next_release = (threading.Event() for _ in range(4))
        workers = []

        def held_checkout(_folder):
            workers.append(threading.current_thread())
            if len(workers) == 1:
                entered.set()
                assert release.wait(5)
                return "b" * 40
            next_entered.set()
            assert next_release.wait(5)
            return "c" * 40

        monkeypatch.setattr(mcp_relay, "_checkout_version", held_checkout)
        monkeypatch.setattr(mcp_relay, "CHECKOUT_TIMEOUT", .12)
        monkeypatch.setattr(mcp_relay, "NOTICE_WINDOW", .4)
        event = {"app": "fixture", "ready": True}
        relay.hub.events.emit("hub.app.started", event)
        try:
            assert entered.wait(1)
            for _ in range(29):
                relay.hub.events.emit("hub.app.started", event)
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                state = _metadata(relay)
                if state["tools_generation"] == 30:
                    break
                time.sleep(.01)
            assert (state["tools_generation"], state["version"]) == (30, "a" * 12)
            assert len(workers) == 1
            first = peer.session.next_event(timeout=1)
            assert first == _NOTICE
            peer.session.finish_notice(first, delivered=True)
            assert peer.call("ping") == {}
            release.set()
            assert next_entered.wait(1)
            assert workers[0] is workers[1]
            assert _metadata(relay)["version"] == "a" * 12, "An obsolete late read overwrote the registered SHA"
        finally:
            release.set()
            next_release.set()
        _wait_for_checkout(relay)
        state = _metadata(relay)
        assert (state["tools_generation"], state["version"]) == (30, "c" * 12)
        assert peer.session.events.qsize() <= 1


def test_session_and_relay_close_cancel_open_notice_windows(relay):
    _checkout(relay.root, "a" * 40)
    before = set(threading.enumerate())
    with _peer(relay, "closed-session") as peer, _peer(relay, "closed-relay") as closing:
        for revision in ("b" * 40, "c" * 40):
            _checkout(relay.root, revision)
            _start(relay)
        first_timers = tuple(peer.session._notice_timers)
        other_timers = tuple(closing.session._notice_timers)
        assert first_timers and other_timers and all(timer.is_alive() for timer in first_timers + other_timers)
        peer.close()
        assert not any(timer.is_alive() for timer in first_timers)
        relay.facet.close()
        _start(relay)  # The subscriber is gone; no work may be queued after shutdown.
        assert not any(timer.is_alive() for timer in first_timers + other_timers)
        children = [thread for thread in threading.enumerate() if thread not in before and
                    thread.name in {"mcp-relay-fixture", "mcp-stderr-fixture", "mcp-notice-fixture"}]
        for child in children:
            child.join(timeout=1)
        assert not any(child.is_alive() for child in children)
        print(json.dumps({"timers_after_close": 0, "bridge_threads_after_close": 0}))


@pytest.mark.parametrize("close_relay", [False, True])
def test_close_coincident_with_expiry_never_rearms(relay, monkeypatch, close_relay):
    from hoard_link.hub import mcp_relay

    expire = relay.facet._expire_notice
    expired, release = threading.Event(), threading.Event()

    def at_expiry(session):
        expired.set()
        assert release.wait(5)
        expire(session)

    monkeypatch.setattr(relay.facet, "_expire_notice", at_expiry)
    monkeypatch.setattr(mcp_relay, "NOTICE_WINDOW", .25)
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "expiry-race") as peer:
        session = peer.session
        for revision in ("b" * 40, "c" * 40):
            _checkout(relay.root, revision)
            _start(relay)
        receive = getattr(session, "next_event", lambda timeout: session.events.get(timeout=timeout))
        first = receive(timeout=1)
        assert first == _NOTICE
        session.finish_notice(first, delivered=True)
        timers = tuple(session._notice_timers)
        assert expired.wait(2)

        errors = []

        def close():
            try:
                (relay.facet.close if close_relay else peer.close)()
            except BaseException as exc:
                errors.append(exc)

        closer = threading.Thread(target=close, daemon=True)
        closer.start()
        try:
            assert session.events.get(timeout=2) is None  # The close flag precedes the timer join.
        finally:
            release.set()
            closer.join(timeout=3)
        assert not closer.is_alive() and not errors and not any(timer.is_alive() for timer in timers)
        assert session.events.empty() and not session._notice_timers
        print(json.dumps({"closed": "relay" if close_relay else "session", "rearm": 0, "notices_after_close": 0}))


def test_concurrent_session_closers_both_wait_for_a_running_notice(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    expired, release = threading.Event(), threading.Event()
    real_expire = relay.facet._expire_notice

    def hold_expiry(session):
        expired.set()
        assert release.wait(5)
        real_expire(session)

    monkeypatch.setattr(relay.facet, "_expire_notice", hold_expiry)
    monkeypatch.setattr(mcp_relay, "NOTICE_WINDOW", .25)
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "concurrent-close") as peer, ThreadPoolExecutor(max_workers=2) as executor:
        _checkout(relay.root, "b" * 40)
        _start(relay)
        assert expired.wait(2)
        timer, = peer.session._notice_timers
        real_join = timer.join
        waiting = threading.Barrier(3)

        def observed_join():
            waiting.wait(timeout=3)
            real_join()

        monkeypatch.setattr(timer, "join", observed_join)
        first = executor.submit(peer.session.close)
        try:
            assert peer.session.next_event(timeout=2) == _NOTICE
            assert peer.session.next_event(timeout=2) is None
            second = executor.submit(peer.session.close)
            waiting.wait(timeout=2)
            assert not first.done() and not second.done()
        finally:
            release.set()
        first.result(3)
        second.result(3)
        assert not timer.is_alive()
        assert peer.client.delete(peer.endpoint, headers=peer.headers).status_code == 404


def test_relay_close_waits_for_a_delete_already_closing_its_timer(relay, monkeypatch):
    from hoard_link.hub import mcp_relay

    expired, release = threading.Event(), threading.Event()
    real_expire = relay.facet._expire_notice

    def hold_expiry(session):
        expired.set()
        assert release.wait(5)
        real_expire(session)

    monkeypatch.setattr(relay.facet, "_expire_notice", hold_expiry)
    monkeypatch.setattr(mcp_relay, "NOTICE_WINDOW", .25)
    _checkout(relay.root, "a" * 40)
    with _peer(relay, "delete-and-close") as peer, ThreadPoolExecutor(max_workers=2) as executor:
        _checkout(relay.root, "b" * 40)
        _start(relay)
        assert expired.wait(2)
        timer, = peer.session._notice_timers
        real_join = timer.join
        delete_waiting = threading.Event()
        joined = threading.Barrier(3)

        def observed_join():
            delete_waiting.set()
            joined.wait(timeout=3)
            real_join()

        monkeypatch.setattr(timer, "join", observed_join)
        deletion = executor.submit(peer.client.delete, peer.endpoint, headers=peer.headers)
        try:
            assert delete_waiting.wait(2)
            assert peer.session.id not in relay.facet._sessions
            closure = executor.submit(relay.facet.close)
            joined.wait(timeout=2)
            assert not closure.done() and not deletion.done()
        finally:
            release.set()
        assert deletion.result(4).status_code == 200
        closure.result(3)
        assert not timer.is_alive()
        assert not relay.facet._closing_sessions


def test_each_local_start_without_git_advances_but_still_coalesces(relay):
    with _peer(relay, "unknown-version") as peer, peer.listen() as incoming:
        assert _metadata(relay)["version"] is None
        for _ in range(12):
            _start(relay)
        relay.hub.events.emit("hub.placement.changed", {"location": "sparks", "ok": True})
        state = _metadata(relay)
        assert state["tools_generation"] == 12 and state["version"] is None
        assert incoming.get(timeout=1) == _NOTICE
        assert incoming.get(timeout=3) == _NOTICE
        assert incoming.empty() and peer.call("ping") == {}
        print(json.dumps({"version": None, "generation": 12, "notices": 2}))


def test_checkout_versions_follow_linked_worktree_head_and_packed_refs(tmp_path):
    from hoard_link.hub.mcp_relay import _checkout_version

    work = tmp_path / "work"
    app = work / "nested"
    app.mkdir(parents=True)
    shared = tmp_path / "metadata"
    linked = shared / "worktrees" / "work"
    linked.mkdir(parents=True)
    (work / ".git").write_text("gitdir: ../metadata/worktrees/work\n", encoding="ascii")
    (linked / "commondir").write_text("../..\n", encoding="ascii")
    (linked / "HEAD").write_text("ref: refs/heads/main\n", encoding="ascii")
    (shared / "packed-refs").write_text("a" * 40 + " refs/heads/main\n", encoding="ascii")
    assert _checkout_version(app) == "a" * 40
    loose = shared / "refs" / "heads" / "main"
    loose.parent.mkdir(parents=True)
    loose.write_text("b" * 40 + "\n", encoding="ascii")
    assert _checkout_version(app) == "b" * 40
    (linked / "HEAD").write_text("c" * 40 + "\n", encoding="ascii")
    assert _checkout_version(app) == "c" * 40
    (linked / "HEAD").write_text("ref: refs/../../unrelated\n", encoding="ascii")
    assert _checkout_version(app) is None


# --- Bridges nobody uses are closed: idle sweep and per-app cap ---------------------------------

def _open(relay, client, label):
    return _Peer(client, relay, label, "fixture")


def _alive(sessions):
    return sum(1 for session in sessions if session.process.poll() is None)


def _wait_dead(session, timeout=10):
    session.process.wait(timeout=timeout)
    return session.process.poll() is not None


def test_idle_session_is_swept_and_its_bridge_process_ends(relay):
    from hoard_link.hub import mcp_relay
    with httpx.Client(trust_env=False, timeout=30) as client:
        idle = _open(relay, client, "swept")
        kept = _open(relay, client, "kept")
        assert idle.call("ping") == {}
        before = _alive([idle.session, kept.session])
        kept.session.begin_use()  # a request in flight is never swept
        try:
            closed = relay.facet.sweep(now=time.monotonic() + mcp_relay.IDLE_CLOSE_S + 1)
        finally:
            kept.session.end_use()
        assert closed == 1
        assert _wait_dead(idle.session)
        assert idle.session.id not in relay.facet._sessions
        assert kept.session.id in relay.facet._sessions
        assert before == 2 and _alive([idle.session, kept.session]) == 1
        assert client.post(idle.endpoint, headers=idle.headers,
                           json={"jsonrpc": "2.0", "id": 9, "method": "ping"}).status_code == 404
        assert kept.call("ping") == {}
        assert relay.facet.sweep(now=time.monotonic()) == 0


def test_open_event_stream_keeps_a_session_and_a_dropped_stream_closes_it_sooner(relay):
    from hoard_link.hub import mcp_relay
    with httpx.Client(trust_env=False, timeout=30) as client:
        peer = _open(relay, client, "streaming")
        peer.session.begin_use(stream=True)
        assert relay.facet.sweep(now=time.monotonic() + mcp_relay.IDLE_CLOSE_S + 1) == 0
        peer.session.end_use(stream=True)
        assert relay.facet.sweep(now=time.monotonic() + mcp_relay.DETACHED_CLOSE_S - 5) == 0
        assert relay.facet.sweep(now=time.monotonic() + mcp_relay.DETACHED_CLOSE_S + 1) == 1
        assert _wait_dead(peer.session)


def test_real_event_stream_end_marks_the_session_detached(relay):
    with httpx.Client(trust_env=False, timeout=30) as client:
        peer = _open(relay, client, "real-stream")
        opened = threading.Event()

        def listen():
            with httpx.stream("GET", peer.endpoint, headers=peer.headers, trust_env=False, timeout=20) as response:
                response.raise_for_status()
                opened.set()
                for _ in response.iter_lines():
                    break
        worker = threading.Thread(target=listen, daemon=True)
        worker.start()
        assert opened.wait(5)
        deadline = time.monotonic() + 3
        while peer.session.streams == 0 and time.monotonic() < deadline:
            time.sleep(.01)
        assert peer.session.streams == 1 and peer.session.had_stream
        worker.join(timeout=25)  # the client leaves after the first keepalive line
        # The server notices the gone client on its next keepalive write (every 10 s).
        deadline = time.monotonic() + 45
        while peer.session.streams and time.monotonic() < deadline:
            time.sleep(.05)
        assert peer.session.streams == 0
        assert peer.session.idle_for(time.monotonic()) is not None


def test_per_app_cap_evicts_least_recently_used_bridges(relay, monkeypatch):
    from hoard_link.hub import mcp_relay
    monkeypatch.setattr(mcp_relay, "MAX_SESSIONS_PER_APP", 3)
    with httpx.Client(trust_env=False, timeout=30) as client:
        peers = [_open(relay, client, f"cap{index}") for index in range(3)]
        time.sleep(.05)
        peers[0].call("ping")  # recently used: survives over older idle ones
        time.sleep(.05)
        peers.append(_open(relay, client, "cap3"))  # evicts cap1, the least recently used
        assert peers[1].session._closed and not peers[0].session._closed and not peers[2].session._closed
        time.sleep(.05)
        peers.append(_open(relay, client, "cap4"))  # evicts cap2
        time.sleep(.05)
        peers.append(_open(relay, client, "cap5"))  # evicts cap0
        sessions = [peer.session for peer in peers]
        assert relay.facet.session_count("fixture") == 3
        survivors = {peer.label for peer in peers if peer.session.id in relay.facet._sessions}
        assert survivors == {"cap3", "cap4", "cap5"}
        order = [peer.label for peer in peers if peer.session._closed]
        assert set(order) == {"cap0", "cap1", "cap2"}
        for session in sessions:
            if session.id not in relay.facet._sessions:
                assert _wait_dead(session)
        assert _alive(sessions) == 3
        print(json.dumps({"opened": len(sessions), "alive_bridges": _alive(sessions), "cap": 3}))


def test_cap_refuses_a_new_session_when_every_session_is_busy(relay, monkeypatch):
    from hoard_link.hub import mcp_relay
    monkeypatch.setattr(mcp_relay, "MAX_SESSIONS_PER_APP", 2)
    with httpx.Client(trust_env=False, timeout=30) as client:
        busy = [_open(relay, client, "busy0"), _open(relay, client, "busy1")]
        for peer in busy:
            peer.session.begin_use()
        try:
            reply = client.post(busy[0].endpoint, headers=_HEADERS, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "busy2", "version": "1"}}})
            assert reply.status_code == 503
            assert relay.facet.session_count("fixture") == 2
            assert all(peer.session.process.poll() is None for peer in busy)
        finally:
            for peer in busy:
                peer.session.end_use()


def test_relay_close_stops_the_sweeper(relay):
    sweeper = relay.facet._sweeper
    assert sweeper.is_alive()
    relay.facet.close()
    sweeper.join(timeout=20)
    assert not sweeper.is_alive()

def test_sessions_left_open_do_not_pile_up_bridge_processes(relay, monkeypatch):
    """Behaviour only (no new API): clients that never DELETE their session must not pile up bridges."""
    from hoard_link.hub import mcp_relay
    monkeypatch.setattr(mcp_relay, "MAX_SESSIONS_PER_APP", 2, raising=False)
    with httpx.Client(trust_env=False, timeout=30) as client:
        peers = [_open(relay, client, f"left{index}") for index in range(4)]
        sessions = [peer.session for peer in peers]
        deadline = time.monotonic() + 15
        while _alive(sessions) > 2 and time.monotonic() < deadline:
            time.sleep(.1)
        print(json.dumps({"sessions_opened_without_delete": 4, "bridges_alive": _alive(sessions)}))
        assert _alive(sessions) <= 2

FAKE_SSH = """import json, os, subprocess, sys, time
# Double of ssh: the 'remote' server runs detached and only learns that the client
# went away when this process forwards end of input (sshd closing the channel).
control, pidfile = sys.argv[1], sys.argv[2]
remote = subprocess.Popen([sys.executable, "-c",
    "import os, sys, time\\n"
    "control = sys.argv[1]\\n"
    "while not os.path.exists(control):\\n"
    "    time.sleep(.05)\\n", control],
    creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0))
open(pidfile, "w").write(str(remote.pid))
for line in sys.stdin:
    message = json.loads(line)
    if message.get("method") == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {"protocolVersion": "2024-11-05",
              "capabilities": {}, "serverInfo": {"name": "remote", "version": "1"}}}), flush=True)
    elif message.get("method") == "ping":
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {}}), flush=True)
open(control, "w").write("eof")
time.sleep(.2)
"""


def _pid_alive(pid):
    import ctypes
    handle = ctypes.windll.kernel32.OpenProcess(0x1000 | 0x00100000, False, pid) if sys.platform == "win32" else None
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def test_closing_an_ssh_bridge_ends_the_remote_server_too(tmp_path, monkeypatch):
    import os
    from hoard_link import proc
    from hoard_link.hub import mcp_relay
    # Model 'only the local ssh is stopped': no process tree, no stdin close by the stopper.
    monkeypatch.setattr(proc, "kill_tree", lambda process, **_: process.kill() or True)
    script = tmp_path / "fake_ssh.py"
    script.write_text(FAKE_SSH, encoding="utf-8")
    control, pidfile = tmp_path / "control", tmp_path / "remote.pid"
    session = mcp_relay.Session("remote-app", [sys.executable, str(script), str(control), str(pidfile)],
                                dict(os.environ), str(tmp_path), None, 0, lambda _s: None, lambda _s: None)
    remote_pid = None
    try:
        assert session.request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})["result"]
        deadline = time.monotonic() + 10
        while not pidfile.exists() and time.monotonic() < deadline:
            time.sleep(.05)
        remote_pid = int(pidfile.read_text())
        assert _pid_alive(remote_pid)
        session.close()
        deadline = time.monotonic() + 10
        while _pid_alive(remote_pid) and time.monotonic() < deadline:
            time.sleep(.05)
        print(json.dumps({"local_bridge_alive": session.process.poll() is None, "remote_alive": _pid_alive(remote_pid)}))
        assert session.process.poll() is not None
        assert not _pid_alive(remote_pid)
    finally:
        if remote_pid and _pid_alive(remote_pid):
            control.write_text("cleanup", encoding="utf-8")


def test_one_client_keeps_at_most_its_cap_per_app(relay, monkeypatch):
    from hoard_link.hub import mcp_relay
    monkeypatch.setattr(mcp_relay, "MAX_SESSIONS_PER_CLIENT", 2, raising=False)
    endpoint = f"{relay.url}/api/mcp/apps/fixture/mcp"
    with httpx.Client(trust_env=False, timeout=30) as client:
        def initialize(name):
            reply = client.post(endpoint, headers=_HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": name, "version": "1"}}}).raise_for_status()
            return relay.facet._sessions[reply.headers["Mcp-Session-Id"]]
        restarted = []
        for _ in range(4):  # a client that restarts and opens its session again each time
            restarted.append(initialize("restarting-client"))
            time.sleep(.05)
        other = initialize("other-client")
        alive = [s for s in restarted if s.id in relay.facet._sessions]
        print(json.dumps({"opened_by_one_client": 4, "kept": len(alive),
                          "bridges_alive": sum(1 for s in restarted if s.process.poll() is None)}))
        assert alive == restarted[-2:]
        assert other.id in relay.facet._sessions
        for session in restarted[:2]:
            session.process.wait(timeout=15)
