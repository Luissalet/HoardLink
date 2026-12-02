"""Relay lifecycle regressions derived from the auditor's HTTP and process probes."""

import io
import json

import httpx
import pytest

from hoard_link.hub import mcp_relay
from tests.hub.test_mcp_relay import _open, relay  # noqa: F401


class Handler:
    def __init__(self, command, *, session_id=None, message=None, writer=None):
        self.command = command
        self.path = mcp_relay.PREFIX + "fixture/mcp"
        self.headers = {"Mcp-Session-Id": session_id}
        self.message = message
        self.wfile = writer if writer is not None else io.BytesIO()
        self.status = self.payload = None

    def _agent_ok(self):
        return True

    def _read_body(self, limit):
        return self.message

    def _json(self, payload, status):
        self.status, self.payload = status, payload

    def send_response(self, status):
        self.status = status

    def send_header(self, key, value):
        pass

    def end_headers(self):
        pass


class BrokenWriter(io.BytesIO):
    def __init__(self, error):
        super().__init__()
        self.error = error

    def write(self, data):
        raise self.error("fixture peer disconnected")


def rpc(method, ident=1):
    return {"jsonrpc": "2.0", "id": ident, "method": method}


@pytest.mark.parametrize("error", [BrokenPipeError, ConnectionResetError])
@pytest.mark.parametrize("message", [rpc("ping", 9), {"jsonrpc": "2.0", "method": "notifications/initialized"}])
def test_broken_post_reply_keeps_session_alive(relay, error, message):
    with httpx.Client(trust_env=False) as client:
        peer = _open(relay, client, "post-disconnect")
        relay.facet.handle(Handler("POST", session_id=peer.session.id, message=message, writer=BrokenWriter(error)))
        assert relay.facet._sessions.get(peer.session.id) is peer.session
        assert peer.session.process.poll() is None
        assert peer.call("ping") == {}


def test_get_reconnect_recovers_event_rejected_by_old_socket(relay):
    with httpx.Client(trust_env=False) as client:
        peer = _open(relay, client, "sse-disconnect")
        peer.session.events.put(rpc("ping", "server-ping"))
        relay.facet.handle(Handler("GET", session_id=peer.session.id, writer=BrokenWriter(BrokenPipeError)))
        peer.session.events.put(rpc("ping", "next-event"))
        peer.session.events.put(None)
        reopened = Handler("GET", session_id=peer.session.id)
        relay.facet.handle(reopened)
        assert reopened.status == 200
        events = reopened.wfile.getvalue()
        assert b"server-ping" in events
        assert events.index(b"server-ping") < events.index(b"next-event")
        assert events.count(b"server-ping") == 1


def test_shutdown_during_spawn_does_not_leave_live_bridge(relay, monkeypatch):
    spawned = []
    real_session = mcp_relay.Session

    def complete_spawn(*args):
        session = real_session(*args)
        spawned.append(session)
        relay.facet.close()
        return session

    monkeypatch.setattr(mcp_relay, "Session", complete_spawn)
    try:
        reply = Handler("POST", message=rpc("initialize"))
        relay.facet.handle(reply)
        assert "error" in reply.payload
        assert not relay.facet._sessions
        assert len(spawned) == 1
        assert spawned[0].process.poll() is not None
    finally:
        for session in spawned:
            session.close()


def test_timeout_keeps_bridge_and_discards_late_result_over_http(relay, monkeypatch):
    with httpx.Client(trust_env=False, timeout=5) as client:
        peer = _open(relay, client, "late-result")
        blocked = relay.root / "hold-list"
        blocked.touch()
        try:
            with monkeypatch.context() as settings:
                settings.setattr(mcp_relay, "REQUEST_TIMEOUT_S", .05)
                response = client.post(peer.endpoint, headers=peer.headers, json=rpc("tools/list", 40))
            assert response.status_code == 200
            assert response.headers["Mcp-Session-Id"] == peer.session.id
            assert response.json() == {"jsonrpc": "2.0", "id": 40, "error": {
                "code": -32000, "message": "MCP bridge response timed out"}}
            assert not peer.session._pending
        finally:
            blocked.unlink()
        # The fixture handles stdin serially so the old reply precedes this ping.
        assert peer.call("ping") == {}
        assert peer.session.events.empty()
        assert peer.session.process.poll() is None
