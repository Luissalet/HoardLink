"""Verify named HTTP routes for the entire Hub tool catalogue."""

import pytest

from hoard_link.hub import facets, tools

from .test_hub_and_server import _http, _observed_app, served  # noqa: F401


def test_all_catalogue_tools_have_named_routes(served, monkeypatch):
    hub, url = served
    headers = {"Authorization": f"Bearer {hub.token}"}
    status, response = _http(url + "/api/agent/tools", headers=headers)
    assert status == 200
    assert {spec["name"] for spec in response["tools"]} <= (
        tools.handlers(hub).keys() | facets.handlers(hub.facets).keys()
    )

    # Verify dispatch without running write tools, model requests or jobs.
    monkeypatch.setattr(tools, "call", lambda target, name, args, **_identity: {"name": name, "args": args, "same": target is hub})
    for spec in response["tools"]:
        name = spec["name"]
        path = url + "/api/agent/tools/" + name
        assert _http(path, headers=headers) == (200, spec)
        assert _http(path, {"probe": name}, headers) == (
            200, {"ok": True, "tool": name, "result": {"name": name, "args": {"probe": name}, "same": True}},
        )
    path = url + "/api/agent/tools/hub_does_not_exist"
    assert _http(path, headers=headers)[0] == 404
    assert _http(path, {}, headers)[0] == 404


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_named_agent_routes_require_the_hub_token(served, method):
    _, url = served
    status, _ = _http(url + "/api/agent/tools/hub_station_catalog", method=method,
                      body={} if method == "POST" else None)
    assert status == 401


def test_status_alias_keeps_legacy_app_status_shape(served):
    hub, url = served
    canonical, current = _observed_app(url, "/api/apps/fake/status")
    legacy, original = _http(url + "/api/apps/fake")
    assert canonical == legacy == 200
    assert current.keys() == original.keys()
    assert current["id"] == original["id"] == "fake"
    headers = {"Authorization": f"Bearer {hub.token}"}
    status, via_agent = _http(url + "/api/agent/tools/hub_app_status", {"app": "fake"}, headers)
    assert status == 200 and via_agent["result"]["state"] == current["state"] == original["state"]
    assert _http(url + "/api/apps/missing/status")[0] == 404


def test_app_tools_named_with_their_prefix_route_to_the_owning_app(served, monkeypatch):
    hub, url = served
    headers = {"Authorization": f"Bearer {hub.token}"}
    calls = []

    def fake_call_app(app_id, tool, arguments=None, **kw):
        calls.append((app_id, tool, arguments, kw.get("caller"), kw.get("reason")))
        return {"ok": True, "result": {"echo": arguments}}

    monkeypatch.setattr(hub, "call_app", fake_call_app)
    assert tools.owner_app(hub, "fake_search") == "fake"
    assert tools.owner_app(hub, "hub_fake_search") is None
    assert tools.owner_app(hub, "fake_") is None and tools.owner_app(hub, "nobody_search") is None

    # The named route describes it and runs it as hub_call_app would.
    status, spec = _http(url + "/api/agent/tools/fake_search", headers=headers)
    assert status == 200 and spec["app"] == "fake" and spec["routed"] == "hub_call_app"
    status, res = _http(url + "/api/agent/tools/fake_search", {"q": "x", "reason": "test the prefix route"}, headers)
    assert status == 200 and res["ok"] and res["result"]["result"] == {"echo": {"q": "x", "reason": "test the prefix route"}}
    # So does the generic call endpoint.
    status, res = _http(url + "/api/agent/call", {"tool": "fake_list", "arguments": {}}, headers)
    assert status == 200 and res["ok"]
    assert [(c[0], c[1], c[3]) for c in calls] == [("fake", "fake_search", "hub-tool"), ("fake", "fake_list", "hub-tool")]
    assert calls[0][4] == "test the prefix route"

    # Names without a known app's prefix stay unknown.
    assert _http(url + "/api/agent/tools/nobody_search", headers=headers)[0] == 404
    assert _http(url + "/api/agent/tools/nobody_search", {}, headers)[0] == 404
    assert tools.call(hub, "nobody_search", {}) == {"ok": False, "error": "unknown tool: nobody_search"}
