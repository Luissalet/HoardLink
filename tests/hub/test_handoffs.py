from urllib.parse import urlencode

from hoard_link.hub import tools
from hoard_link.hub.handoffs import compose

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
        assert status == 200 and result == tools.call(hub, "hub_handoff_form", {"uri": source["uri"]})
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


def test_a_receivers_schema_becomes_a_form():
    ref = {"type": "object", "properties": {"uri": {"type": "string"}, "revision": {"type": "string"}}}
    tool = {"inputSchema": {"$defs": {
        "Ref": ref,
        "Asset": {"type": "object", "properties": {"file": {"$ref": "#/$defs/Ref"}, "mime": {"type": "string"}}, "required": ["file", "mime"]},
        "Payload": {"type": "object", "required": ["asset", "channel", "evidence"], "properties": {
            "asset": {"$ref": "#/$defs/Asset"}, "channel": {"type": "string", "enum": ["web", "mail"]},
            "evidence": {"type": "array", "items": {"type": "object", "properties": {"source": {"$ref": "#/$defs/Ref"}, "excerpt": {"type": "string"}}}},
            "title": {"anyOf": [{"type": "string"}, {"type": "null"}]}, "fixed": {"type": "string"}}}},
        "properties": {"payload": {"$ref": "#/$defs/Payload"}}}}
    fields = {f["name"]: f for f in compose(tool, {"fixed": "x"})["fields"]}
    assert set(fields) == {"asset", "channel", "evidence", "title"}
    assert fields["asset"]["type"] == "json" and fields["asset"]["example"] == {"file": "$origin", "mime": ""}
    assert fields["channel"]["enum"] == ["web", "mail"] and fields["channel"]["required"]
    assert fields["evidence"]["type"] == "quotes"
    assert fields["title"] == {"name": "title", "required": False, "type": "string", "default": "$title"}


def test_a_stopped_receiver_says_so(tmp_path):
    hub = make_hub(tmp_path, [], extra_apps=["receiver"])
    hub.get("receiver").family["handoffs"] = [{"tool": "take", "v": 1, "accepts": ["document"], "result_kind": "record"}]
    try:
        result = tools.call(hub, "hub_handoff_form", {"uri": "hoard://sample/document/1"})
        assert result["actions"] == [] and result["unavailable"][0]["reason"] == "stopped"
        assert tools.call(hub, "hub_handoff_form", {"uri": "nope"})["ok"] is False
    finally:
        hub.close()
