"""Mopple serves vectors even for clients that predate the change of provider."""

import json
from pathlib import Path

import pytest

from hoard_link.hub import mcp
from hoard_link.service_contracts import SERVICE_TOOLS
from ._hub_fakes import FakeApp, http, make_hub, serve, wait_for


@pytest.mark.parametrize("library_installed", [False, True])
def test_legacy_embedders_reach_mopple_over_http_and_mcp(tmp_path, monkeypatch, library_installed):
    space = {"model": "shared", "dim": 2}
    handlers = {
        "embed_status": lambda args: {**space, "ready": True},
        "embed_query": lambda args: {**space, "vector": [1, 0]},
        "embed_texts": lambda args: {**space, "vectors": [[1, 0] for _ in args["texts"]]},
    }
    provider = FakeApp("mopple", tools=[{"name": name} for name in (*handlers, "mopple_recall")], handlers=handlers)
    hub = make_hub(tmp_path, [provider], extra_apps=["borges"] if library_installed else [])
    monkeypatch.setattr(hub, "start", lambda *a, **k: pytest.fail("Routing must not launch an app"))
    server = serve(hub)
    base = hub.config.url + "/api/apps"
    auth = {"Authorization": "Bearer " + hub.token}
    try:
        assert wait_for(lambda: http(base + "/mopple")[1].get("state") == "running")
        assert "borges-embed" not in {row["id"] for row in http(base)[1]["apps"]}
        for legacy in ("borges", "borges-embed"):
            status, row = http(base + "/" + legacy)
            assert status == 200 and row["state"] == "running" and row["served_by"] == "mopple"
            status, result = http(base + "/" + legacy + "/call", {
                "tool": "embed_texts", "arguments": {"texts": ["hello", "world"], "kind": "query"}}, auth)
            assert status == 200 and result["app"] == result["service_owner"] == "mopple"
            assert result["result"] == {**space, "vectors": [[1, 0], [1, 0]]}
            assert provider.calls[-1]["arguments"]["kind"] == "query"
        code, catalog = http(base + "/borges-embed/tools")
        assert code == 200 and catalog["service_owner"] == "mopple"
        assert {tool["name"] for tool in catalog["tools"]} == set(handlers)
        assert http(base + "/borges-embed/call", {"tool": "mopple_recall"}, auth)[0] == 404
        assert http(base + "/borges-embed/start", {}, auth)[0] != 200
        if library_installed:
            assert http(base + "/borges/status")[1]["state"] != "running"
        monkeypatch.setenv("HOARD_HUB_URL", hub.config.url)
        monkeypatch.setenv("HOARD_HUB_TOKEN_FILE", str(Path(hub.config.data_dir) / "mcp-token"))
        monkeypatch.setenv("HOARD_HUB_AUTOSTART", "0")
        reply = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "hub_call_app", "arguments": {"app": "borges-embed", "tool": "embed_status"}}})["result"]
        assert not reply["isError"]
        result = json.loads(reply["content"][0]["text"])
        assert result["service_owner"] == "mopple" and result["result"]["model"] == "shared"
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        provider.stop()


def test_stale_manifest_cannot_select_another_vector_space(tmp_path, monkeypatch):
    hub = make_hub(tmp_path, extra_apps=["mopple", "borges", "borges-embed"])
    calls = []

    def record(app_id, tool, args, **context):
        calls.append((app_id, tool))
        return {"ok": False, "status": 503}

    monkeypatch.setattr(hub, "_call_app_direct", record)
    hub.get("borges-embed").family = {"service_fallback": "embed"}
    try:
        for app in ("borges", "borges-embed", "mopple"):
            for name in SERVICE_TOOLS["embed"]:
                result = hub.call_app(app, name, {})
                assert result["status"] == 503 and calls == [("mopple", name)]
                calls.clear()
        hub.call_app("borges", "library_search", {})
        assert calls == [("borges", "library_search")]
        assert hub.service_fallback_app("embed") is None
    finally:
        hub.close()


def test_writer_shared_token_preserves_the_library_caller(tmp_path):
    provider = FakeApp("mopple", handlers={"mopple_library_search": lambda args: {"ready": True, "hits": []}})
    hub = make_hub(tmp_path, [provider], extra_apps=["writer", "borges"])
    hub.get("borges").token_file = hub.get("writer").token_file
    server = serve(hub)
    try:
        route = hub.config.url + "/api/apps/mopple/call"
        args = {"query": "chapter", "mode": "bm25", "expected_digest": "0" * 64}
        body = {"tool": "mopple_library_search", "arguments": args, "timeout_s": 5}
        headers = {"Authorization": "Bearer token-writer", "X-Hoard-App": "borges"}
        code, result = http(route, body, headers)
        assert code == 200 and result["result"]["ready"] is True
        assert provider.calls[0]["caller"] == "borges" and provider.calls[0]["arguments"] == args
        headers["Authorization"] = "Bearer invalid"
        assert http(route, body, headers)[0] == 401
        assert len(provider.calls) == 1
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        provider.stop()
