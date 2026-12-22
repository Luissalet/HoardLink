"""The PC on the phone without moving anything: which ports are opened on the private network, whose they are, and what the Hub
does with what comes through the door."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from hoard_link.hub import travel_phone, travel_serve
from hoard_link.hub.loopback_ports import free_loopback_ports
from hoard_link.hub.travel_front import Front

from .test_travel_front import ask, reply, upstream

FAKE = '''#!{python}
import json, sys
path = {state!r}
now = json.load(open(path))
args = sys.argv[1:]
if args[:2] == ["status", "--json"]:
    print(json.dumps({{"BackendState": now["backend"], "Self": {{"DNSName": "pc.example.ts.net."}}, "Peer": {{"a": {{"DNSName": "phone.example.ts.net.", "OS": "android", "Online": False, "LastSeen": "2026-09-30T10:00:00Z"}}}}}}))
elif args[:3] == ["serve", "status", "--json"]:
    print(json.dumps({{"Web": {{f"pc.example.ts.net:{{p}}": {{"Handlers": {{"/": {{"Proxy": t}}}}}} for p, t in now["web"].items()}}}}))
elif args[0] == "serve":
    port = next(a.split("=")[1] for a in args if a.startswith("--https="))
    if port in now.get("refuses", []):
        print("listener already exists"); sys.exit(1)
    now["web"].pop(port, None) if args[-1] == "off" else now["web"].update({{port: args[-1]}})
    now["calls"] += 1
    json.dump(now, open(path, "w"))
'''


@pytest.fixture
def network(tmp_path, monkeypatch):
    """A machine on a private network that already publishes something of somebody else's."""
    if os.name == "nt":
        pytest.skip("the stand-in is a script")
    state = tmp_path / "network.json"
    state.write_text(json.dumps({"backend": "Running", "calls": 0, "web": {"443": "http://127.0.0.1:7000", "5190": "http://127.0.0.1:5190"}}))
    program = tmp_path / "bin/tailscale"
    program.parent.mkdir()
    program.write_text(FAKE.format(python=sys.executable, state=str(state)))
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ['PATH']}")
    return state


def route(app: str, port: int) -> dict:
    return {"app": app, "port": port, "listen": 20000 + port, "public": f"https://pc.example.ts.net:{port}"}


def test_only_our_ports_are_opened_and_closed(network, tmp_path):
    record = tmp_path / "ports.json"
    done = travel_serve.publish([route("hub", 8810), route("people", 5182), route("thing", 5190)], record)
    assert done["open"] == [8810, 5182] and done["taken"] == [{"app": "thing", "port": 5190, "by": "http://127.0.0.1:5190"}]
    now = json.loads(network.read_text())
    assert now["web"] == {"443": "http://127.0.0.1:7000", "5190": "http://127.0.0.1:5190", "8810": "http://127.0.0.1:28810", "5182": "http://127.0.0.1:25182"}
    travel_serve.publish([route("hub", 8810), route("people", 5182)], record)
    assert json.loads(network.read_text())["calls"] == now["calls"], "what is already open is not opened again"
    travel_serve.publish([route("hub", 8810)], record)                      # an app that went away
    assert "5182" not in json.loads(network.read_text())["web"]
    travel_serve.unpublish(record)
    assert json.loads(network.read_text())["web"] == {"443": "http://127.0.0.1:7000", "5190": "http://127.0.0.1:5190"} and not record.exists()


def test_a_port_that_is_refused_is_named_and_the_rest_goes_on(network, tmp_path):
    now = json.loads(network.read_text())
    network.write_text(json.dumps({**now, "refuses": ["5182"]}))
    done = travel_serve.publish([route("people", 5182), route("hub", 8810)], tmp_path / "ports.json")
    assert done["open"] == [8810] and done["taken"][0]["app"] == "people" and "already exists" in done["taken"][0]["by"]


def test_an_order_that_hangs_does_not_stop_the_others(tmp_path, monkeypatch):
    asked = []

    def ask(*args, **more):
        asked.append(args)
        if "--https=8810" in args:
            raise subprocess.TimeoutExpired("tailscale", 25)
        return subprocess.CompletedProcess(args, 0, "{}")
    monkeypatch.setattr(travel_serve, "_ask", ask)
    done = travel_serve.publish([route("hub", 8810), route("people", 5182)], tmp_path / "ports.json")
    assert done["open"] == [5182] and done["taken"][0]["app"] == "hub" and "timed out" in done["taken"][0]["by"]


def hub(tmp_path, port: int, apps: list) -> SimpleNamespace:
    (tmp_path / "mcp-token").write_text("token")
    return SimpleNamespace(config=SimpleNamespace(port=port, data_dir=str(tmp_path)), apps=apps)


def app(app_id: str, port: int, **family) -> SimpleNamespace:
    return SimpleNamespace(id=app_id, name=app_id.title(), port=port, family=family)


def test_every_app_of_the_pc_gets_its_address_once(tmp_path, monkeypatch):
    monkeypatch.delenv("HOARD_TRAVEL_PUBLIC", raising=False)
    monkeypatch.delenv("HOARD_TRAVEL_DOOR", raising=False)
    monkeypatch.setattr(travel_phone, "_free", lambda port: True)
    apps = [app("writer", 8766), app("people", 5182), app("borges", 8766, absorbed_by={"id": "writer"}), app("hermes", 5221), app("tool", 0)]
    phone = travel_phone.Phone(hub(tmp_path, 8810, apps), tmp_path / "travel", lambda: {"http://127.0.0.1:5221": "https://spark.example.ts.net:5221"})
    config = phone.config("https://pc.example.ts.net")
    assert [(r["app"], r["listen"], r["public"]) for r in config["routes"]] == [
        ("hub", 28810, "https://pc.example.ts.net:8810"), ("people", 25182, "https://pc.example.ts.net:5182"), ("writer", 28766, "https://pc.example.ts.net:8766")]
    assert config["routes"][2]["screen"] and config["home"] and "http://127.0.0.1:5221" in config["also"]


def test_a_port_that_windows_keeps_for_itself_is_not_waited_for(tmp_path, monkeypatch):
    monkeypatch.delenv("HOARD_TRAVEL_PUBLIC", raising=False)
    monkeypatch.delenv("HOARD_TRAVEL_DOOR", raising=False)
    monkeypatch.setattr(travel_phone, "_free", lambda port: not 28790 <= port < 28890)
    phone = travel_phone.Phone(hub(tmp_path, 8810, [app("writer", 8766), app("people", 5182)]), tmp_path / "travel", dict)
    rows = {r["app"]: r["listen"] for r in phone.config("https://pc.example.ts.net")["routes"]}
    assert rows == {"hub": 28947, "people": 25182, "writer": 28766}
    monkeypatch.setattr(travel_phone, "_free", lambda port: False)                 # now they are taken, by the door itself
    phone._routes = (0.0, {})
    assert {r["app"]: r["listen"] for r in phone.config("https://pc.example.ts.net")["routes"]} == rows


def test_an_address_of_the_pc_is_said_as_the_phone_reaches_it(tmp_path, monkeypatch):
    monkeypatch.delenv("HOARD_TRAVEL_PUBLIC", raising=False)
    monkeypatch.delenv("HOARD_TRAVEL_DOOR", raising=False)
    phone = travel_phone.Phone(hub(tmp_path, 8810, [app("people", 5182)]), tmp_path / "travel", dict)
    here = "http://127.0.0.1:5182/#/person/7?x=1"
    assert phone.address(here) == here                                      # closed: nobody reaches it from outside
    phone.config("https://pc.example.ts.net")
    monkeypatch.setattr(phone, "view", lambda: {"state": "open"})
    assert phone.address(here) == "https://pc.example.ts.net:5182/#/person/7?x=1"
    assert phone.address("https://spark.example.ts.net:5221/") == "https://spark.example.ts.net:5221/" and phone.address("http://127.0.0.1:9/") == "http://127.0.0.1:9/"


def test_it_opens_closes_and_stays_as_it_was_left(tmp_path, monkeypatch, network):
    port, base = free_loopback_ports(2)
    monkeypatch.delenv("HOARD_TRAVEL_PUBLIC", raising=False)
    monkeypatch.setenv("HOARD_TRAVEL_DOOR", str(base - port % 10000))
    monkeypatch.delenv(travel_phone.SWITCHES_ENV, raising=False)
    monkeypatch.setattr(travel_phone, "_reached", lambda url: True)
    monkeypatch.setattr(travel_phone.travel_serve, "OURS", __import__("re").compile(rf"^http://127\.0\.0\.1:{base}$"))
    phone = travel_phone.Phone(hub(tmp_path, port, []), tmp_path / "travel", dict)
    assert phone.view()["open"] is False
    phone.set(True)
    for _ in range(100):
        if phone.view()["state"] == "open":
            break
        time.sleep(0.1)
    seen = phone.view()
    assert seen["state"] == "open" and seen["url"] == f"https://pc.example.ts.net:{port}/" and seen["phones"][0]["name"] == "phone" and os.environ[travel_phone.SWITCHES_ENV]
    socket.create_connection(("127.0.0.1", base), 5).close()
    phone.close()                                                           # the Hub ends: the address stays, and the next one opens it again
    assert str(port) in json.loads(network.read_text())["web"] and travel_phone.SWITCHES_ENV not in os.environ
    again = travel_phone.Phone(hub(tmp_path, port, []), tmp_path / "travel", dict)
    assert again.wanted
    again.set(False)
    for _ in range(50):
        if str(port) not in json.loads(network.read_text() or "{}").get("web", {str(port): 1}):
            break
        time.sleep(0.1)
    assert str(port) not in json.loads(network.read_text())["web"]


def test_the_door_never_waits_on_the_port_of_an_app(monkeypatch):
    monkeypatch.delenv("HOARD_TRAVEL_DOOR", raising=False)
    assert travel_serve.door(8810) == 28810 and travel_serve.door(28810) == 28947 and travel_serve.door(5182, {25182, 25319}.__contains__) == 25456


def test_the_hub_can_come_back_by_itself(tmp_path, monkeypatch):
    tasks: dict = {}

    def schtasks(what, *args):
        name = args[args.index("/TN") + 1]
        if what == "/Create":
            tasks[name] = open(args[args.index("/XML") + 1], encoding="utf-16").read()
        elif what == "/Delete":
            tasks.pop(name)
        return (0 if what != "/Query" or name in tasks else 1), tasks.get(name, "")
    for module in (travel_phone.autostart, travel_phone.watchdog):
        monkeypatch.setattr(module, "_is_windows", lambda: True)
    for call in ("install", "uninstall", "status"):
        monkeypatch.setitem(getattr(travel_phone.watchdog, call).__kwdefaults__, "run", schtasks)
    monkeypatch.setattr(travel_phone.watchdog, "_user", lambda: "PC\\\\somebody")
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    phone = travel_phone.Phone(hub(tmp_path, 8810, []), tmp_path / "travel", dict)
    assert phone.view()["login"] == {"can": True, "on": False}
    done = phone.login(True)
    assert done["ok"] and done["login"]["on"] and len(tasks) == 1 and str(tmp_path) in next(iter(tasks.values()))
    name = next(iter(tasks))
    head, tail = tasks[name].split("<Settings>")
    tasks[name] = head + "<Settings>" + tail.replace("</Settings>", "<Enabled>false</Enabled></Settings>", 1).replace("<Enabled>true</Enabled>", "")
    phone._login = (0.0, {})
    assert phone.view()["login"]["on"] is False, "the task is there, switched off by the person"
    assert phone.login(False)["login"]["on"] is False and not tasks
    travel_phone.autostart.install(None)                                     # the person's own way of doing it also counts
    phone._login = (0.0, {})
    assert phone.view()["login"]["on"] is True


def test_nobody_is_there_to_open_it_again(tmp_path, monkeypatch, network):
    """Something closes the addresses, or the door itself fails: it is open again without anybody touching the PC."""
    port, base = free_loopback_ports(2)
    monkeypatch.delenv("HOARD_TRAVEL_PUBLIC", raising=False)
    monkeypatch.setenv("HOARD_TRAVEL_DOOR", str(base - port % 10000))
    monkeypatch.setattr(travel_phone, "_reached", lambda url: True)
    monkeypatch.setattr(travel_phone.travel_serve, "OURS", __import__("re").compile(rf"^http://127\\.0\\.0\\.1:{base}$"))
    monkeypatch.setattr(travel_phone, "LOOK_S", 0.3)
    monkeypatch.setattr(travel_phone, "AGAIN_S", 0.5)
    real, falls = travel_serve.publish, [1]

    def publish(*args):
        if falls:
            raise RuntimeError(f"once {falls.pop()}")
        return real(*args)
    monkeypatch.setattr(travel_serve, "publish", publish)
    phone = travel_phone.Phone(hub(tmp_path, port, []), tmp_path / "travel", dict)

    def soon(what):
        for _ in range(100):
            if what():
                return True
            time.sleep(0.1)
        return False
    published = lambda: str(port) in json.loads(network.read_text() or "{}").get("web", {})  # noqa: E731
    phone.set(True)
    try:
        assert soon(lambda: phone.view()["state"] == "open" and published()) and not falls and phone.view()["error"] is None
        now = json.loads(network.read_text())
        now["web"].pop(str(port))
        network.write_text(json.dumps(now))
        assert soon(published)
    finally:
        phone.close()


def test_a_pc_that_is_not_on_the_network_says_so(tmp_path, monkeypatch, network):
    monkeypatch.delenv("HOARD_TRAVEL_PUBLIC", raising=False)
    network.write_text(json.dumps({**json.loads(network.read_text()), "backend": "NeedsLogin"}))
    phone = travel_phone.Phone(hub(tmp_path, 8810, []), tmp_path / "travel", dict)
    assert phone._name() == "" and "Tailscale" in phone._row["error"]["es"]


async def test_the_hub_knows_what_came_through_the_door():
    port, listen, busy, own = free_loopback_ports(4)
    seen: list = []
    server = await upstream(port, reply(b"{}", "application/json"), seen)
    taken = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", busy)
    front = Front({"home": True, "hub": {"port": port}, "routes": [
        {"app": "hub", "name": "Hub", "port": port, "listen": listen, "public": "https://pc.example.ts.net:8810"},
        {"app": "people", "name": "People", "port": own, "listen": busy, "public": "https://pc.example.ts.net:5182"}]})
    await front.open()
    try:
        assert front.shut == ["people"]
        await ask(listen, "GET", "/api/apps", X_Hoard_Door="no")
        assert seen[0][0].lower().count("x-hoard-door") == 1 and "X-Hoard-Door: 1" in seen[0][0]
    finally:
        await front.close()
        server.close()
        taken.close()


async def test_a_desktop_app_without_a_view_can_be_opened_again(tmp_path):
    port, listen, writer_port, writer_listen, screen = free_loopback_ports(5)
    (tmp_path / "token").write_text("token")
    seen: list = []
    servers = [await upstream(port, reply(b'{"ok": true}', "application/json"), seen), await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", writer_port)]
    front = Front({"home": True, "hub": {"port": port, "token_file": str(tmp_path / "token")}, "routes": [
        {"app": "hub", "name": "Hub", "port": port, "listen": listen, "public": "https://pc.example.ts.net:8810"},
        {"app": "writer", "name": "Writer's Hoard", "port": writer_port, "listen": writer_listen, "public": "https://pc.example.ts.net:8766", "screen": screen}]},
        state=lambda: {"phase": "active"})
    await front.open()
    try:
        status, _, page = await ask(writer_listen, "GET", "/", Accept="text/html", Accept_Language="es")
        assert status == 200 and "está abierto en el PC" in page.decode() and "/__screen/again" in page.decode()
        status, _, body = await ask(writer_listen, "POST", "/__screen/again", b"{}")
        assert status == 200 and json.loads(body)["ok"] and seen[-1][0].startswith("POST /api/travel/window ")
    finally:
        await front.close()
        for server in servers:
            server.close()
