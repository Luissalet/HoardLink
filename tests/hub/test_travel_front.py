"""The door of the travelling Hub: what the phone asks reaches each app as if it came from its own page, and what the app
answers works from outside."""

from __future__ import annotations

import asyncio
import gzip
import json

import pytest

from hoard_link.hub import travel_screen
from hoard_link.hub.loopback_ports import free_loopback_ports
from hoard_link.hub.travel_front import Front, Stream, Swap

NAME = "https://spark.example.ts.net"


async def upstream(port: int, answer, seen: list):
    """An app that keeps what it is asked and writes what ``answer(head, body, writer)`` says."""
    async def one(reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        length = next((int(line.split(":")[1]) for line in head.split("\r\n") if line.lower().startswith("content-length:")), 0)
        body = await reader.readexactly(length)
        seen.append((head, body))
        await answer(reader, writer)
        writer.close()
    return await asyncio.start_server(one, "127.0.0.1", port)


async def ask(port: int, method: str, path: str, body: bytes = b"", **headers) -> tuple[int, dict, bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    lines = [f"{method} {path} HTTP/1.1", "Host: spark.example.ts.net", "Connection: close", *(f"{k.replace('_', '-')}: {v}" for k, v in headers.items())]
    writer.write("\r\n".join([*lines, *([f"Content-Length: {len(body)}"] if body else []), "", ""]).encode() + body)
    raw = await asyncio.wait_for(reader.read(), 20)
    writer.close()
    head, _, rest = raw.partition(b"\r\n\r\n")
    first, *more = head.decode().split("\r\n")
    fields = {line.split(":", 1)[0].lower(): line.split(":", 1)[1].strip() for line in more}
    if "chunked" in fields.get("transfer-encoding", ""):
        out = b""
        while rest:
            size, _, rest = rest.partition(b"\r\n")
            if not int(size, 16):
                break
            out, rest = out + rest[:int(size, 16)], rest[int(size, 16) + 2:]
        rest = out
    return int(first.split(" ")[1]), fields, gzip.decompress(rest) if fields.get("content-encoding") == "gzip" else rest


def reply(body: bytes, kind: str, *more: str):
    async def write(_reader, writer):
        writer.write("\r\n".join(["HTTP/1.1 200 OK", f"Content-Type: {kind}", f"Content-Length: {len(body)}", *more, "", ""]).encode() + body)
        await writer.drain()
    return write


@pytest.fixture
async def door(tmp_path):
    hub, hub_door, app, app_door = free_loopback_ports(4)
    (tmp_path / "token").write_text("token")
    (tmp_path / "launch").write_text("launch")
    state = {"phase": "active"}
    front = Front({"routes": [{"app": "hub", "name": "Hoard Hub", "port": hub, "listen": hub_door, "public": f"{NAME}:8810"},
                              {"app": "people", "name": "People", "port": app, "listen": app_door, "public": f"{NAME}:5182"}],
                   "also": {"http://127.0.0.1:7000": NAME}, "hub": {"port": hub, "token_file": str(tmp_path / "token"), "launch_file": str(tmp_path / "launch")}}, state=lambda: state)
    await front.open()
    front.at = {"hub": hub, "hub_door": hub_door, "app": app, "app_door": app_door, "state": state}
    yield front
    await front.close()


# ============================================================================================ addresses
def test_only_whole_addresses_are_turned():
    swap = Swap({"http://127.0.0.1:5180": f"{NAME}:5180", "http://127.0.0.1:7000": NAME})
    assert swap.whole(b'"http://127.0.0.1:5180/x" http://127.0.0.1:51801 http://127.0.0.1:7000/a') == f'"{NAME}:5180/x" http://127.0.0.1:51801 {NAME}/a'.encode()
    assert swap.whole(b"to=http%3A%2F%2F127.0.0.1%3A5180%2Fx") == b"to=https%3A%2F%2Fspark.example.ts.net%3A5180%2Fx"
    back = Swap({f"{NAME}:5180": "http://127.0.0.1:5180", NAME: "http://127.0.0.1:7000"})
    assert back.whole(f"{NAME}:5180/x {NAME}/y {NAME}.other/z {NAME}:9999/w".encode()) == f"http://127.0.0.1:5180/x http://127.0.0.1:7000/y {NAME}.other/z {NAME}:9999/w".encode()


def test_an_address_cut_anywhere_is_still_turned():
    text = b'{"url": "http://127.0.0.1:5180/a"}'
    for cut in range(1, len(text)):
        turn = Stream(Swap({"http://127.0.0.1:5180": f"{NAME}:5180"}))
        assert turn.feed(text[:cut]) + turn.feed(text[cut:]) + turn.feed(b"", True) == f'{{"url": "{NAME}:5180/a"}}'.encode()


# ============================================================================================ requests
async def test_a_page_asks_as_if_it_were_at_home(door):
    seen, at = [], door.at
    page = f'<a href="http://127.0.0.1:{at["hub"]}/x"></a><script src="/a.js"></script>'.encode()
    server = await upstream(at["app"], reply(page, "text/html; charset=utf-8", "X-Frame-Options: DENY", f"Location: http://127.0.0.1:{at['app']}/y",
                                                   "Content-Security-Policy: default-src 'self'; frame-ancestors 'none'; base-uri 'none'"), seen)
    body = json.dumps({"back": f"{NAME}:5182/z"}).encode()
    status, fields, got = await ask(at["app_door"], "POST", "/save", body, Origin=f"{NAME}:5182", Referer=f"{NAME}:5182/p", Content_Type="application/json", Accept_Encoding="gzip, br",
                                    Tailscale_User_Login="x@y")
    assert status == 200 and got == f'<a href="{NAME}:8810/x"></a><script src="/a.js"></script>'.encode()
    assert "x-frame-options" not in fields and fields["location"] == f"{NAME}:5182/y" and fields["content-encoding"] == "gzip"
    assert fields["content-security-policy"] == f"default-src 'self'; frame-ancestors 'self' {NAME}:8810; base-uri 'none'"      # the Desk shows it in its own page
    head, sent = seen[0]
    assert f"Host: 127.0.0.1:{at['app']}" in head and f"Origin: http://127.0.0.1:{at['app']}" in head and f"Referer: http://127.0.0.1:{at['app']}/p" in head
    assert "tailscale" not in head.lower() and json.loads(sent) == {"back": f"http://127.0.0.1:{at['app']}/z"}
    server.close()


async def test_somebody_elses_page_keeps_its_name(door):
    """The app's own guard has to see that the request comes from another site."""
    seen = []
    server = await upstream(door.at["app"], reply(b"{}", "application/json"), seen)
    await ask(door.at["app_door"], "POST", "/save", b"{}", Origin="https://evil.example", Content_Type="application/json", Sec_Fetch_Site="cross-site")
    assert "Origin: https://evil.example" in seen[0][0] and "Sec-Fetch-Site: cross-site" in seen[0][0]
    server.close()


async def test_a_file_passes_as_it_is(door):
    data = bytes(range(256)) * 900 + b"http://127.0.0.1:7000"
    server = await upstream(door.at["app"], reply(data, "application/pdf", "Accept-Ranges: bytes"), [])
    status, fields, got = await ask(door.at["app_door"], "GET", "/x.pdf", Accept_Encoding="gzip")
    assert status == 200 and got == data and fields["content-length"] == str(len(data)) and "content-encoding" not in fields
    server.close()


async def test_events_arrive_one_by_one(door):
    port = door.at["app"]

    async def events(_reader, writer):
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n")
        for piece in (b'data: {"n": 1}\n\n', f'data: {{"u": "http://127.0.0.1:{port}'.encode(), b'/a"}\n\n'):
            writer.write(piece)
            await writer.drain()
            await asyncio.sleep(0.15)
        await asyncio.sleep(1.0)
    server = await upstream(port, events, [])
    reader, writer = await asyncio.open_connection("127.0.0.1", door.at["app_door"])
    writer.write(b"GET /events HTTP/1.1\r\nHost: x\r\nAccept: text/event-stream\r\nAccept-Encoding: gzip\r\n\r\n")
    got = b""
    started = asyncio.get_running_loop().time()
    while b'"n": 1' not in got:
        got += await asyncio.wait_for(reader.read(4096), 5)
    assert asyncio.get_running_loop().time() - started < 0.9
    while f'{NAME}:5182/a"'.encode() not in got:
        got += await asyncio.wait_for(reader.read(4096), 5)
    writer.close()
    server.close()


async def test_a_socket_talks_both_ways(door):
    async def echo(reader, writer):
        writer.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
        writer.write(b"<" + await reader.readexactly(5) + b">")
        await writer.drain()
    seen = []
    server = await upstream(door.at["app"], echo, seen)
    reader, writer = await asyncio.open_connection("127.0.0.1", door.at["app_door"])
    writer.write(f"GET /ws HTTP/1.1\r\nHost: x\r\nOrigin: {NAME}:5182\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: k\r\n\r\n".encode())
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
    writer.write(b"hello")
    assert b"101" in head and await asyncio.wait_for(reader.readexactly(7), 5) == b"<hello>" and "Sec-WebSocket-Key: k" in seen[0][0]
    writer.close()
    server.close()


# ============================================================================================ an app that is not there
async def test_a_stopped_app_starts_when_it_is_opened(door):
    at, started = door.at, []

    async def hub(_reader, writer):
        app = await upstream(at["app"], reply(b'{"ok": true}', "application/json"), [])
        started.append(app)
        await reply(b'{"ok": true}', "application/json")(None, writer)
    seen = []
    server = await upstream(at["hub"], hub, seen)
    status, _, got = await ask(at["app_door"], "GET", "/api/health")
    assert status == 200 and json.loads(got) == {"ok": True} and "POST /api/apps/people/start" in seen[0][0] and "Authorization: Bearer token" in seen[0][0]
    server.close()
    started[0].close()


async def test_a_look_that_does_not_count_starts_nothing(door):
    seen = []
    server = await upstream(door.at["hub"], reply(b"{}", "application/json"), seen)
    status, _, got = await ask(door.at["app_door"], "GET", "/api/health", X_Hoard_Passive="1")
    assert status == 503 and json.loads(got)["ok"] is False and not seen
    server.close()


async def test_an_app_that_refuses_says_why(door):
    server = await upstream(door.at["hub"], reply('{"ok": false, "error": "Se ha quedado en el PC."}'.encode(), "application/json"), [])
    status, _, got = await ask(door.at["app_door"], "GET", "/", Accept="text/html", Accept_Language="es-ES")
    assert status == 503 and "Se ha quedado en el PC." in got.decode() and "<button" in got.decode()
    server.close()


async def test_while_everything_goes_back_nothing_starts(door):
    door.at["state"]["phase"] = "returning"
    status, fields, got = await ask(door.at["app_door"], "GET", "/", Accept="text/html", Accept_Language="es")
    assert status == 503 and "Volviendo al PC" in got.decode() and 'http-equiv="refresh"' in got.decode()
    status, fields, got = await ask(door.at["hub_door"], "POST", "/api/night/decide", b"{}", Content_Type="application/json")
    assert status == 503 and json.loads(got)["code"] == "travel_moving" and fields["retry-after"] == "3"


async def test_the_desk_can_write_from_the_phone(door):
    seen = []
    server = await upstream(door.at["hub"], reply(b"<html><head><title>x</title></head></html>", "text/html"), seen)
    _, _, page = await ask(door.at["hub_door"], "GET", "/")
    assert b"hoardHubSession" in page and page.index(b"hoardHubSession") < page.index(b"<title>")
    assert b"(window.fetch.bind(window))" in page, "asking for the session through the page's own fetch waits for ever"
    server.close()
    await asyncio.sleep(0.05)
    server = await upstream(door.at["hub"], reply(b'{"ok": true, "ticket": "t-1"}', "application/json"), seen)
    status, _, got = await ask(door.at["hub_door"], "POST", "/api/ui/ticket", b"{}")
    assert status == 200 and json.loads(got)["ticket"] == "t-1" and "Bearer launch" in seen[-1][0]
    server.close()


# ============================================================================================ a desktop app on the phone
def test_only_looking_and_touching_goes_through():
    assert travel_screen.accept("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
    touch = json.dumps({"id": 3, "method": "Input.insertText", "params": {"text": "ñ"}}).encode()
    assert json.loads(travel_screen.allowed(touch)) == {"id": 3, "method": "Input.insertText", "params": {"text": "ñ"}}
    asked = json.loads(travel_screen.allowed(b'{"id": 4, "ask": "field", "params": {"expression": "steal()"}}'))
    assert asked["method"] == "Runtime.evaluate" and asked["params"]["expression"] == travel_screen.ASKS["field"]
    assert "e.selectedIndex = 7;" in json.loads(travel_screen.allowed(b'{"id": 6, "ask": "choose", "at": 7}'))["params"]["expression"]
    for no in (b'{"id": 6, "ask": "choose", "at": "0;steal()"}', b'{"id": 6, "ask": "choose", "at": true}', b'{"id": 5, "method": "Runtime.evaluate", "params": {"expression": "1"}}', b'{"id": 5, "method": "Page.navigate"}', b'{"method": "Page.enable"}', b"[]", b"x"):
        assert travel_screen.allowed(no) is None


def test_what_was_written_counts_once_after_a_cut():
    def key(number, method="Input.insertText"):
        return json.dumps({"id": number, "method": method, "params": {}}).encode()
    assert travel_screen.again("page-one", key(4)) is None and travel_screen.again("page-one", key(5)) is None
    assert travel_screen.again("page-one", key(5)) == 5 and travel_screen.again("page-one", key(4, "Input.dispatchKeyEvent")) == 4
    assert travel_screen.again("page-two", key(4)) is None and travel_screen.again("", key(1)) is None
    assert travel_screen.again("page-one", key(2, "Input.dispatchTouchEvent")) is None


@pytest.mark.parametrize("size", [5, 200, 70000])
async def test_messages_of_any_size_are_read_as_they_were_written(size):
    data = (b"abcdefg" * (size // 7 + 1))[:size]
    for mask in (True, False):
        reader = asyncio.StreamReader()
        whole = travel_screen.frame(data, mask=mask)
        reader.feed_data(travel_screen.frame(b"!", 9, mask=mask) + whole)
        assert await travel_screen.message(reader) == (9, b"!") and await travel_screen.message(reader) == (1, data)


async def test_the_window_of_a_desktop_app_reaches_the_phone(tmp_path):
    app, listen, port = free_loopback_ports(3)
    got: list = []

    async def debugging(reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        if head.startswith("GET /json/list"):
            body = json.dumps([{"type": "worker", "url": "http://x"}, {"type": "page", "url": "http://127.0.0.1:1/", "webSocketDebuggerUrl": f"ws://127.0.0.1:{port}/devtools/page/A"}]).encode()
            writer.write(f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
            await writer.drain()
            return writer.close()
        got.append(head.split(" ")[1])
        writer.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
        while True:
            try:
                got.append(json.loads((await travel_screen.message(reader))[1]))
            except asyncio.IncompleteReadError:
                return writer.close()
            writer.write(travel_screen.frame(json.dumps({"id": got[-1]["id"], "result": {}}).encode(), mask=False))

    async def running(_reader, writer):
        writer.close()
    servers = [await asyncio.start_server(debugging, "127.0.0.1", port), await asyncio.start_server(running, "127.0.0.1", app)]
    front = Front({"routes": [{"app": "writer", "name": "Writer's Hoard", "port": app, "listen": listen, "public": f"{NAME}:8766", "screen": port}]}, state=lambda: {"phase": "active"})
    await front.open()
    try:
        status, fields, page = await ask(listen, "GET", "/", Accept="text/html")
        assert status == 200 and "Writer’s Hoard" in page.decode() and "{{" not in page.decode() and "no-store" in fields["cache-control"]
        reader, writer = await asyncio.open_connection("127.0.0.1", listen)
        writer.write(b"GET /__screen HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n")
        assert b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo=" in await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        for said in ({"id": 1, "method": "Page.enable"}, {"id": 2, "method": "Page.navigate", "params": {"url": "x"}}, {"id": 3, "method": "Input.insertText", "params": {"text": "hola"}}):
            writer.write(travel_screen.frame(json.dumps(said).encode(), mask=True))
        answers = [json.loads((await asyncio.wait_for(travel_screen.message(reader), 10))[1])["id"] for _ in range(2)]
        assert answers == [1, 3] and got[0] == "/devtools/page/A" and [m["method"] for m in got[1:]] == ["Page.enable", "Input.insertText"]
        writer.close()
    finally:
        await front.close()
        for server in servers:
            server.close()
