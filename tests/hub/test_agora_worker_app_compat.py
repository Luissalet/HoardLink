"""Ordinary application discovery and tool calls through the worker's Hub credential."""

import json
import secrets
from http.server import ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

from hoard_link.hub import contract, mcp
from hoard_link.hub.agora import Agora
from hoard_link.hub.agora_console import AgoraConsoleFacet
from hoard_link.hub.agora_http import AgoraHTTP
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub
from hoard_link.hub.hub_app_calls import HubAppCallsFacet
from hoard_link.hub.server import _HubHandler

from ._hub_fakes import FakeApp, http


def test_worker_catalogue_and_app_call_match_the_general_agent_contract(tmp_path, monkeypatch):
    agent, space, worker_id = "codex-fixture-worker", "estudio", "fixture-app-worker"
    master = secrets.token_urlsafe(32)
    master_path = tmp_path / "mcp-token"
    master_path.write_text(master, encoding="utf-8")
    app_tool = {"name": "fixture_echo", "description": "Fixture echo", "inputSchema": {"type": "object"}}
    fixture = FakeApp("appfixture", [app_tool], {"fixture_echo": lambda args: {"echo": args["value"]}})
    app_token_path = tmp_path / "app-token"
    app_token_path.write_text(fixture.token, encoding="utf-8")
    app = SimpleNamespace(id="appfixture", name="Fixture app", url=f"http://127.0.0.1:{fixture.port}",
                          token_file=str(app_token_path))
    config = HubConfig(port=0, data_dir=str(tmp_path), roots=[], language="es")
    agora = Agora(tmp_path / "agora.db", config=config)
    agora.space_create({"agent": "fixture-lead", "id": space, "title": space})
    facets = {"agora": SimpleNamespace(agora=agora)}
    hub = SimpleNamespace(config=config, token=master, apps=[app], app_count=1, facet=facets.get,
                          get=lambda key: app if key == app.id else None,
                          token_owner=lambda token: "hub" if token == master else None,
                          app_tools=lambda name: contract.app_tools(app),
                          _safe_emit=lambda *_args: None,
                          snapshot=lambda: {"apps": [{"id": app.id, "name": app.name, "url": app.url,
                                                     "purpose": "Fixture", "port": fixture.port, "state": "running",
                                                     "launchable": True}],
                                            "counts": {"total": 1}, "faustus": {}})
    hub.call_app = Hub.call_app.__get__(hub)
    hub.reachable = lambda app: app
    hub.guest = lambda app_id: None
    hub._service_with_fallback = Hub._service_with_fallback.__get__(hub)
    hub._call_app_direct = Hub._call_app_direct.__get__(hub)
    console = facets["agora_console"] = AgoraConsoleFacet(hub)
    hub.facets = [console, HubAppCallsFacet(hub)]
    scoped = console.for_space(space)
    token = master
    supports_worker = hasattr(scoped, "_worker_launch_env")
    if supports_worker:
        from hoard_link.hub import agora_worker_credentials

        env, digest = scoped._worker_launch_env(worker_id, agent, "codex")
        token = env["HOARD_AGORA_WORKER_TOKEN"]
        with scoped._db() as db:
            db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,created_at,updated_at) "
                       "VALUES(?,?,?,'fixture','high','Fixture','running',1,1)", (worker_id, "codex", agent))
            agora_worker_credentials.record(db, worker_id, digest)

    class Handler(_HubHandler):
        pass

    Handler.hub = hub
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.agora_work = AgoraHTTP()
    server.directory = SimpleNamespace(list=hub.snapshot)
    config.port = server.server_port
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    headers = {"Authorization": f"Bearer {token}", "X-Agent-Id": agent}
    monkeypatch.setenv("HOARD_HUB_URL", config.url)
    monkeypatch.setenv("HOARD_HUB_AUTOSTART", "0")
    monkeypatch.setenv("HOARD_AGENT_ID", agent)
    monkeypatch.setenv("AGORA_SPACE", space)
    monkeypatch.setenv("HOARD_HUB_TOKEN_FILE", str(master_path))
    if supports_worker:
        monkeypatch.setenv("HOARD_AGORA_WORKER_TOKEN", token)
    else:
        monkeypatch.delenv("HOARD_AGORA_WORKER_TOKEN", raising=False)

    def named(name, args):
        status, response = http(f"{config.url}/api/agent/tools/{name}", args, headers=headers)
        assert status == 200 and response["ok"], response
        return response["result"]

    def mcp_call(name, args):
        reply = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {"name": name, "arguments": args}})["result"]
        assert reply["isError"] is False, reply
        return json.loads(reply["content"][0]["text"])

    try:
        status, listing = http(config.url + "/api/agent/tools", headers=headers)
        assert status == 200 and {"hub_list_apps", "hub_app_tools", "hub_call_app"} <= {
            entry["name"] for entry in listing["tools"]}
        for invoke in (named, mcp_call):
            assert [row["id"] for row in invoke("hub_list_apps", {})["apps"]] == [app.id]
            assert [row["name"] for row in invoke("hub_app_tools", {"app": app.id, "summary": True})["tools"]] == ["fixture_echo"]
            answer = invoke("hub_call_app", {"app": app.id, "tool": "fixture_echo", "arguments": {"value": "fixture"}})
            assert answer["result"] == {"echo": "fixture"}
            assert fixture.calls[-1]["agent"] == agent
            if supports_worker:
                assert fixture.calls[-1]["session"] == worker_id
        status, answer = http(config.url + f"/api/apps/{app.id}/call",
                              {"tool": "fixture_echo", "arguments": {"value": "direct"}}, headers=headers)
        assert status == 200 and answer["result"] == {"echo": "direct"}
        assert fixture.calls[-1]["agent"] == agent
        status, answer = http(config.url + "/api/apps/hub/call", {"tool": "hub_list_apps"}, headers=headers)
        assert status == 200 and answer["result"]["apps"][0]["id"] == app.id
        if supports_worker:
            assert fixture.calls[-1]["session"] == worker_id
            for name, args in (
                ("hub_agora_quota_floors_set", {"floors": {"claude": 0}}),
                ("hub_agora_console_worker", {"action": "create"}),
                ("hub_agora_console_worker", {"action": "stop", "worker_id": "other-worker"}),
                ("hub_agora_usage_report", {}),
            ):
                status, _ = http(config.url + "/api/apps/hub/call", {"tool": name, "arguments": args}, headers=headers)
                assert status == 403
            # The executor's direct API requires the same operator connection as its tools.
            for name in ("hub_executors", "hub_executor_run", "hub_executor_status", "hub_executor_cancel"):
                status, _ = http(config.url + "/api/agent/tools/" + name, {}, headers=headers)
                assert status == 403
            status, _ = http(config.url + "/api/executors/runs", {}, headers=headers)
            assert status == 403
    finally:
        server.shutdown()
        server.server_close()
        server.agora_work.close()
        console.close()
        agora.close()
        fixture.stop()
