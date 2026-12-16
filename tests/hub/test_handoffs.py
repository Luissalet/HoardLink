from urllib.parse import urlencode

from hoard_link.hub import tools

from ._hub_fakes import FakeApp, http, make_hub, serve


def test_handoff_actions_check_the_host_catalogue(tmp_path):
    source = {"uri": "hoard://sample/document/demo", "locator": "page:2", "revision": "1"}
    receiver = FakeApp("receiver", [{"name": "receive_document", "title": "Receive document",
                                    "inputSchema": {"type": "object"}}])
    hub = make_hub(tmp_path, [receiver], extra_apps=["module"])
    module = hub.get("module")
    module.family.update(absorbed_by={"id": "receiver", "module": "module"}, handoffs=[
        {"tool": "receive_document", "v": 1, "accepts": ["sample/document"], "result_kind": "record"},
        {"tool": "missing", "v": 1, "accepts": ["document"], "result_kind": "record"},
        {"tool": "receive_audio", "v": 1, "accepts": ["audio"], "result_kind": "record"},
    ])
    server = serve(hub)
    auth = {"Authorization": f"Bearer {hub.token}"}
    try:
        status, result = http(hub.config.url + "/api/family/handoffs?" + urlencode({"uri": source["uri"]}), headers=auth)
        assert status == 200 and result == tools.call(hub, "hub_handoff_actions", {"selection": [source]})
        assert [(a["app"], a["host"], a["tool"]) for a in result["actions"]] == [
            ("module", "receiver", "receive_document"),
        ]
        assert [(a["tool"], a["reason"]) for a in result["unavailable"]] == [("missing", "tool_missing")]
        assert not receiver.calls
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        receiver.stop()
