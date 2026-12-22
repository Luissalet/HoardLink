"""One Hub per port, also when the running one is too busy to accept connections."""

import socket
from types import SimpleNamespace

import pytest

from hoard_link.hub import server as hub_server
from hoard_link.hub import watchdog


@pytest.fixture
def quiet_server(monkeypatch):
    idle = SimpleNamespace(start=lambda: None, close=lambda: None)
    monkeypatch.setattr(hub_server, "AppDirectory", lambda hub: idle)
    monkeypatch.setattr(hub_server, "AgoraHTTP", lambda: idle)


def test_a_second_hub_cannot_take_the_same_port(quiet_server, tmp_path):
    hub = SimpleNamespace(config=SimpleNamespace(data_dir=str(tmp_path)))
    first = hub_server._HubServer(("127.0.0.1", 0), hub_server._HubHandler, hub)
    try:
        with pytest.raises(OSError):
            hub_server._HubServer(first.server_address, hub_server._HubHandler, hub)
    finally:
        first.server_close()
    again = hub_server._HubServer(first.server_address, hub_server._HubHandler, hub)
    again.server_close()


def test_a_refused_connection_on_a_held_port_is_not_a_fallen_hub(monkeypatch):
    def refused(*args, **kwargs):
        raise ConnectionRefusedError

    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen(1)
        port = holder.getsockname()[1]
        monkeypatch.setattr(watchdog.socket, "create_connection", refused)
        assert watchdog._listening(port)
    assert not watchdog._listening(port)


def test_the_watchdog_leaves_a_saturated_hub_alone(tmp_path):
    cfg = SimpleNamespace(data_dir=str(tmp_path), logs_dir=str(tmp_path), url="http://127.0.0.1:1", port=1)
    started = []
    result = watchdog.check(cfg, answers=lambda url: False, listening=lambda port: True, spawn=started.append)
    assert result["state"] == "busy" and not started
