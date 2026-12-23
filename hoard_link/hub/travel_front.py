"""The door of the travelling Hub: the phone reaches the Hub and every app at one name, each app on its own port.

The apps answer on loopback and only trust pages of their own address. This process stands between them and the private
network (``tailscale serve`` hands it the requests): it tells each app that the request comes from its own page, and turns
every ``http://127.0.0.1:<port>`` an app writes in a page, a list or a stream into the address that works from outside, and
back in what the phone sends. No app has to know that it is away. Streams and WebSockets pass as they come.

A request for an app that is not running starts it through the Hub and waits for it. While the Hub itself is moving, a
short page says so and comes back by itself.

``front.json`` (written when the trip is set up)::

    {"routes": [{"app": "hub", "name": "Hoard Hub", "port": 8810, "listen": 28810, "public": "https://spark3.….ts.net:8810"}, …],
     "also": {"http://127.0.0.1:7000": "https://spark3.….ts.net"},
     "hub": {"port": 8810, "token_file": "…/mcp-token", "launch_file": "…/hub-ui-launch-token"}}

Standard library only.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import json
import logging
import re
import time
import zlib
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from urllib.parse import quote

try:
    from . import travel_screen
except ImportError:                 # on the Spark the files stand side by side
    import travel_screen  # type: ignore[no-redef]

log = logging.getLogger("hoard_travel.front")

HEAD_LIMIT = 256 * 1024
BODY_LIMIT = 4 << 20                 # a JSON body up to here is read whole to turn its addresses
START_WAIT_S = 110.0                 # the app host may try three ways to load an app
CONNECT_S = 5.0
IDLE_S = 90.0
TEXT = ("text/html", "application/json", "application/javascript", "text/javascript", "text/event-stream", "text/css",
        "application/manifest+json", "image/svg+xml", "text/plain", "text/markdown", "application/x-ndjson")
HOP = {"connection", "keep-alive", "proxy-connection", "transfer-encoding", "te", "trailer", "upgrade"}
#: What the private network adds about the person: the apps have no use for it. And what only this door may say.
DOOR_HEADER = "X-Hoard-Door"
NOT_PASSED = ("tailscale-", "x-forwarded-", DOOR_HEADER.lower())
Headers = list[tuple[str, str]]


# ============================================================================================ addresses
class Swap:
    """Replace whole addresses in bytes that may arrive cut at any point."""

    def __init__(self, table: dict[str, str]):
        pairs: dict[bytes, bytes] = {}
        for old, new in table.items():
            pairs[old.encode()] = new.encode()
            pairs[quote(old, safe="").encode()] = quote(new, safe="").encode()
        self.pairs = pairs
        self.longest = max(map(len, pairs), default=0)
        ported = [re.escape(k) for k in sorted(pairs, key=len, reverse=True) if re.search(rb"(?::|%3A)\d+$", k)]
        plain = [re.escape(k) for k in sorted(pairs, key=len, reverse=True) if not re.search(rb"(?::|%3A)\d+$", k)]
        parts = ([b"(?:" + b"|".join(ported) + rb")(?!\d)"] if ported else []) + (
            [b"(?:" + b"|".join(plain) + rb")(?![:\w.-]|%3A)"] if plain else [])
        self.regex = re.compile(b"|".join(parts)) if parts else None
        self.starts = sorted({k[:n] for k in pairs for n in range(1, len(k) + 1)}, key=len) if pairs else []
        self._starts = set(self.starts)

    def whole(self, data: bytes) -> bytes:
        return self.regex.sub(lambda m: self.pairs[m[0]], data) if self.regex else data

    def text(self, value: str) -> str:
        return self.whole(value.encode("latin-1", "replace")).decode("latin-1")

    def held(self, data: bytes) -> int:
        """How many bytes at the end may be the beginning of an address that goes on in the next piece."""
        for i in range(max(0, len(data) - self.longest), len(data)):
            if data[i:] in self._starts:
                return len(data) - i
        return 0


class Stream:
    """A :class:`Swap` over a body that comes in pieces."""

    def __init__(self, swap: Swap):
        self.swap, self.rest = swap, b""

    def feed(self, data: bytes, last: bool = False) -> bytes:
        data = self.rest + data
        keep = 0 if last else self.swap.held(data)
        self.rest = data[len(data) - keep:] if keep else b""
        return self.swap.whole(data[:len(data) - keep] if keep else data)


# ============================================================================================ HTTP by hand
def _get(headers: Headers, name: str, default: str = "") -> str:
    return next((v for k, v in headers if k.lower() == name), default)


def _drop(headers: Headers, *names: str) -> Headers:
    return [(k, v) for k, v in headers if k.lower() not in names]


async def _head(reader: asyncio.StreamReader) -> Optional[tuple[str, Headers]]:
    try:
        raw = await reader.readuntil(b"\r\n\r\n")
    except asyncio.IncompleteReadError as exc:
        if not exc.partial.strip():
            return None
        raise ValueError("incomplete request") from exc
    first, *lines = raw.decode("latin-1").split("\r\n")
    headers = []
    for line in lines:
        name, sep, value = line.partition(":")
        if sep:
            headers.append((name.strip(), value.strip()))
    return first, headers


async def _pieces(reader: asyncio.StreamReader, headers: Headers, *, to_end: bool) -> Any:
    """The body, however it is measured, in pieces."""
    if "chunked" in _get(headers, "transfer-encoding").lower():
        while True:
            line = await reader.readline()
            left = int(line.split(b";")[0].strip() or b"0", 16)
            if not left:
                while (await reader.readline()).strip():
                    pass
                return
            while left:
                piece = await reader.read(min(left, 65536))
                if not piece:
                    raise ConnectionError("cut")
                left -= len(piece)
                yield piece
            await reader.readexactly(2)
    length = _get(headers, "content-length")
    if length:
        left = int(length)
        while left:
            piece = await reader.read(min(left, 65536))
            if not piece:
                raise ConnectionError("cut")
            left -= len(piece)
            yield piece
    elif to_end:
        while piece := await reader.read(65536):
            yield piece


def _lines(first: str, headers: Headers) -> bytes:
    return "\r\n".join([first, *(f"{k}: {v}" for k, v in headers), "", ""]).encode("latin-1", "replace")


# ============================================================================================ the door
class Route:
    def __init__(self, row: dict[str, Any]):
        self.app, self.name, self.port = str(row["app"]), str(row.get("name") or row["app"]), int(row["port"])
        self.listen, self.public = int(row["listen"]), str(row["public"]).rstrip("/")
        self.screen = int(row.get("screen") or 0)           # a desktop app: the port its window can be seen through


class Front:
    """``state`` answers ``{phase, …}`` of the trip; ``extra`` answers a path the door itself serves."""

    def __init__(self, config: dict[str, Any], *, state: Callable[[], dict[str, Any]] = lambda: {}):
        self.state = state
        self.routes = [Route(row) for row in config.get("routes") or []]
        self.hub = dict(config.get("hub") or {})
        self.home = bool(config.get("home"))                # on the PC: a port somebody else has does not close the others
        self.shut: list[str] = []
        outward: dict[str, str] = {}
        for route in self.routes:
            for host in ("127.0.0.1", "localhost"):
                outward[f"http://{host}:{route.port}"] = route.public
                outward[f"ws://{host}:{route.port}"] = re.sub("^http", "ws", route.public)
        for local, public in (config.get("also") or {}).items():
            outward[local] = str(public).rstrip("/")
            outward[local.replace("127.0.0.1", "localhost")] = str(public).rstrip("/")
        inward = {route.public: f"http://127.0.0.1:{route.port}" for route in self.routes}
        inward.update({str(public).rstrip("/"): local for local, public in (config.get("also") or {}).items()})
        self.outward, self.inward = Swap(outward), Swap(inward)
        self._starting: dict[str, asyncio.Task] = {}
        self._servers: list[asyncio.AbstractServer] = []

    # -- life
    async def open(self) -> None:
        for route in self.routes:
            try:
                self._servers.append(await asyncio.start_server(
                    lambda r, w, route=route: self._client(route, r, w), "127.0.0.1", route.listen, limit=HEAD_LIMIT))
            except OSError as exc:
                if not self.home or route.app == "hub":
                    raise
                self.shut.append(route.app)
                log.warning("the door of %s could not take port %s: %s", route.app, route.listen, exc)

    async def close(self) -> None:
        for server in self._servers:
            server.close()
        self._servers.clear()

    async def _client(self, route: Route, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                try:
                    head = await asyncio.wait_for(_head(reader), IDLE_S)
                except (asyncio.TimeoutError, asyncio.LimitOverrunError, ValueError):
                    break
                if head is None or not await self._one(route, head, reader, writer):
                    break
        except (ConnectionError, asyncio.IncompleteReadError, OSError):
            pass
        except Exception:  # noqa: BLE001 - one request never ends the door
            log.exception("request to %s failed", route.app)
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    # -- one request; True when the connection can take another
    async def _one(self, route: Route, head: tuple[str, Headers], reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> bool:
        first, headers = head
        try:
            method, target, version = first.split(" ", 2)
        except ValueError:
            return False
        keep = version != "HTTP/1.0" and "close" not in _get(headers, "connection").lower()
        socket = "websocket" in _get(headers, "upgrade").lower()
        path = target.split("?", 1)[0]
        if route.app == "hub" and path == "/api/ui/ticket" and method == "POST":
            async for _ in _pieces(reader, headers, to_end=False):
                pass
            ticket = await self._ticket()
            await self._answer(writer, 200 if ticket else 503, {"ok": bool(ticket), "ticket": ticket}, keep=keep)
            return keep
        if route.screen and path == travel_screen.AGAIN and method == "POST":
            async for _ in _pieces(reader, headers, to_end=False):
                pass
            answer = await self._hub_post("/api/travel/window", START_WAIT_S + 60)
            await self._answer(writer, 200 if answer.get("ok") else 503, answer, keep=keep)
            return keep
        up_reader, up_writer = await self._reach(route, path, method, headers)
        if up_writer is None:
            async for _ in _pieces(reader, headers, to_end=False):
                pass
            await self._away(route, method, headers, writer, keep=keep, why=str(up_reader or ""))
            return keep
        if route.screen and (path == travel_screen.PATH if socket else method == "GET" and path == "/"):
            up_writer.close()
            if not socket and self.home and await travel_screen.window(route.screen) is None:
                await self._unseen(route, headers, writer, keep=keep)
                return keep
            if not socket:
                page = Path(travel_screen.__file__).with_suffix(".html").read_text(encoding="utf-8")
                await self._answer(writer, 200, page.replace("{{NAME}}", html.escape(route.name.replace("’", "'").replace("'", "’"))), keep=keep, kind="text/html")
                return keep
            session = re.search(r"[?&]s=([\w-]{8,64})", target)
            if not await travel_screen.join(route.screen, _get(headers, "sec-websocket-key"), reader, writer, session[1] if session else ""):
                await self._answer(writer, 503, {"ok": False, "code": "app_starting", "error": f"{route.name}: no window yet / aún sin ventana"}, keep=False)
            return False
        try:
            sent: Headers = [("Host", f"127.0.0.1:{route.port}")]
            for name, value in headers:
                low = name.lower()
                if low in ("host", "accept-encoding") or low in HOP or low.startswith(NOT_PASSED):
                    continue
                sent.append((name, self.inward.text(value) if low in ("origin", "referer", "destination") else value))
            if route.app == "hub":
                sent.append((DOOR_HEADER, "1"))
            if socket:
                sent += [("Connection", "Upgrade"), ("Upgrade", "websocket")]
            else:
                sent.append(("Connection", "close"))
            kind, length = _get(headers, "content-type").split(";")[0].strip().lower(), _get(headers, "content-length")
            chunked = "chunked" in _get(headers, "transfer-encoding").lower()
            body: Optional[bytes] = None
            if kind in ("application/json", "application/x-www-form-urlencoded") and not chunked and length and int(length) <= BODY_LIMIT:
                body = self.inward.whole(await reader.readexactly(int(length)))
                sent = [*_drop(sent, "content-length"), ("Content-Length", str(len(body)))]
            elif chunked:
                sent.append(("Transfer-Encoding", "chunked"))
            up_writer.write(_lines(f"{method} {self.inward.text(target)} HTTP/1.1", sent))
            if body is not None:
                up_writer.write(body)
            elif not socket:
                async for piece in _pieces(reader, headers, to_end=False):
                    up_writer.write(b"%x\r\n%s\r\n" % (len(piece), piece) if chunked else piece)
                    await up_writer.drain()
                if chunked:
                    up_writer.write(b"0\r\n\r\n")
            await up_writer.drain()
            answer = await self._first_answer(up_reader, reader, writer)
            if answer is None:
                return False
            if socket and answer[0].split(" ")[1:2] == ["101"]:
                writer.write(_lines(answer[0], answer[1]))
                await writer.drain()
                await self._tunnel(reader, writer, up_reader, up_writer)
                return False
            return await self._back(route, method, headers, answer, up_reader, writer, keep)
        finally:
            with contextlib.suppress(Exception):
                up_writer.close()

    @staticmethod
    async def _first_answer(up_reader: asyncio.StreamReader, reader: asyncio.StreamReader,
                            writer: asyncio.StreamWriter) -> Optional[tuple[str, Headers]]:
        """The head of the answer, however long the app thinks; None when the phone leaves first."""
        waiting = asyncio.ensure_future(_head(up_reader))
        while True:
            done, _ = await asyncio.wait({waiting}, timeout=2.0)
            if done:
                answer = waiting.result()
                if answer is None:
                    raise ConnectionError("the app closed")
                if answer[0].split(" ")[1:2] == ["100"]:
                    waiting = asyncio.ensure_future(_head(up_reader))
                    continue
                return answer
            if reader.at_eof() or writer.transport.is_closing():
                waiting.cancel()
                return None

    async def _back(self, route: Route, method: str, asked: Headers, answer: tuple[str, Headers], up_reader: asyncio.StreamReader,
                    writer: asyncio.StreamWriter, keep: bool) -> bool:
        first, headers = answer
        status = int(first.split(" ")[1])
        kind = _get(headers, "content-type").split(";")[0].strip().lower()
        empty = method == "HEAD" or status in (204, 304) or 100 <= status < 200
        out: Headers = []
        for name, value in headers:
            low = name.lower()
            if low in HOP or low == "x-frame-options":            # the Desk shows the apps in its own page
                continue
            if low == "content-security-policy":
                value = self._framed(value)
            out.append((name, self.outward.text(value) if low in ("location", "content-security-policy", "link", "refresh",
                                                                  "access-control-allow-origin", "content-location") else value))
        change = kind in TEXT and status != 206 and not _get(headers, "content-encoding") and not empty
        stream = kind == "text/event-stream"
        start = f"HTTP/1.1 {first.split(' ', 1)[1]}"
        if not change:
            length = _get(headers, "content-length")
            if not length and not empty:
                out.append(("Transfer-Encoding", "chunked"))
            out.append(("Connection", "keep-alive" if keep else "close"))
            writer.write(_lines(start, out))
            if not empty:
                async for piece in _pieces(up_reader, headers, to_end=True):
                    writer.write(piece if length else b"%x\r\n%s\r\n" % (len(piece), piece))
                    await writer.drain()
                if not length:
                    writer.write(b"0\r\n\r\n")
            await writer.drain()
            return keep
        pack = None if stream or "gzip" not in _get(asked, "accept-encoding").lower() else zlib.compressobj(5, zlib.DEFLATED, 31)
        out = [*_drop(out, "content-length", "accept-ranges"), ("Transfer-Encoding", "chunked"), ("Connection", "keep-alive" if keep else "close")]
        if pack is not None:
            out += [("Content-Encoding", "gzip"), ("Vary", "Accept-Encoding")]
        if stream:
            out.append(("X-Accel-Buffering", "no"))
        writer.write(_lines(start, out))
        turn, page = Stream(self.outward), kind == "text/html" and route.app == "hub"

        def chunk(data: bytes, last: bool = False) -> bytes:
            if pack is not None:
                data = pack.compress(data) + (pack.flush() if last else b"")
            return (b"%x\r\n%s\r\n" % (len(data), data) if data else b"") + (b"0\r\n\r\n" if last else b"")
        async for piece in _pieces(up_reader, headers, to_end=True):
            piece = turn.feed(piece)
            if page and b"<head>" in piece:
                piece, page = piece.replace(b"<head>", b"<head>" + SESSION, 1), False
            writer.write(chunk(piece))
            await writer.drain()
        writer.write(chunk(turn.feed(b"", True), True))
        await writer.drain()
        return keep

    def _framed(self, policy: str) -> str:
        """The Desk also shows the apps that say who may frame them, and what they frame themselves: a slide, a page."""
        desk = next((route.public for route in self.routes if route.app == "hub"), "")
        return re.sub(r"(?i)\bframe-ancestors([^;]*)", lambda m: " ".join(["frame-ancestors", "'self'", *(
            w for w in m[1].split() if w.lower() not in ("'none'", "'self'")), *([desk] if desk else [])]), policy)

    @staticmethod
    async def _tunnel(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, up_reader: asyncio.StreamReader,
                      up_writer: asyncio.StreamWriter) -> None:
        async def pump(source: asyncio.StreamReader, target: asyncio.StreamWriter) -> None:
            with contextlib.suppress(ConnectionError, OSError):
                while data := await source.read(65536):
                    target.write(data)
                    await target.drain()
            with contextlib.suppress(Exception):
                target.close()
        await asyncio.gather(pump(reader, up_writer), pump(up_reader, writer))

    # -- an app that is not there
    async def _reach(self, route: Route, path: str, method: str, headers: Headers) -> tuple[Any, Optional[asyncio.StreamWriter]]:
        """A connection to the app, starting it when nobody answers; ``(why, None)`` when it cannot be."""
        try:
            return await asyncio.wait_for(asyncio.open_connection("127.0.0.1", route.port, limit=HEAD_LIMIT), CONNECT_S)
        except (OSError, asyncio.TimeoutError):
            pass
        if route.app == "hub" or self.state().get("phase") not in (None, "active") or _get(headers, "x-hoard-passive"):
            return "", None
        task = self._starting.get(route.app)
        if task is None or task.done():
            task = self._starting[route.app] = asyncio.ensure_future(self._hub_post(f"/api/apps/{route.app}/start", START_WAIT_S))
        if "text/html" in _get(headers, "accept") and method == "GET":
            done, _ = await asyncio.wait({task}, timeout=2.5)     # a page says it is starting and looks again
            if not done:
                return "starting", None
        answer = await asyncio.shield(task)
        if not answer.get("ok"):
            return str(answer.get("error") or "")[:300], None
        for _ in range(40):
            try:
                return await asyncio.open_connection("127.0.0.1", route.port, limit=HEAD_LIMIT)
            except OSError:
                await asyncio.sleep(0.25)
        return "", None

    async def _hub_post(self, path: str, timeout: float, *, bearer: str = "") -> dict[str, Any]:
        port = int(self.hub.get("port") or 8810)
        try:
            token = bearer or Path(self.hub["token_file"]).read_text(encoding="utf-8").strip()
            reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port, limit=HEAD_LIMIT), CONNECT_S)
            try:
                writer.write(_lines(f"POST {path} HTTP/1.1", [("Host", f"127.0.0.1:{port}"), ("Authorization", "Bearer " + token),
                                                              ("Content-Type", "application/json"), ("Content-Length", "2"), ("Connection", "close")]) + b"{}")
                await writer.drain()

                async def read() -> dict[str, Any]:
                    head = await _head(reader)
                    body = b"".join([piece async for piece in _pieces(reader, head[1] if head else [], to_end=True)])
                    data = json.loads(body or b"{}")
                    return data if isinstance(data, dict) else {}
                return await asyncio.wait_for(read(), timeout)
            finally:
                writer.close()
        except (OSError, ValueError, KeyError, asyncio.TimeoutError, asyncio.IncompleteReadError) as exc:
            return {"ok": False, "error": str(exc) or type(exc).__name__}

    async def _ticket(self) -> str:
        """The Hub's page needs a session to write. Whoever got here is on the person's own network: here is one."""
        try:
            key = Path(self.hub["launch_file"]).read_text(encoding="utf-8").strip()
        except (OSError, KeyError):
            return ""
        return str((await self._hub_post("/api/ui/launch", 10.0, bearer=key)).get("ticket") or "")

    async def _answer(self, writer: asyncio.StreamWriter, status: int, body: Any, *, keep: bool, kind: str = "application/json",
                      extra: Iterable[tuple[str, str]] = ()) -> None:
        raw = body.encode("utf-8") if isinstance(body, str) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        writer.write(_lines(f"HTTP/1.1 {status} {'OK' if status < 400 else 'Unavailable'}", [
            ("Content-Type", kind + "; charset=utf-8"), ("Content-Length", str(len(raw))), ("Cache-Control", "no-store"), *extra,
            ("Connection", "keep-alive" if keep else "close")]) + raw)
        await writer.drain()

    async def _away(self, route: Route, method: str, headers: Headers, writer: asyncio.StreamWriter, *, keep: bool, why: str) -> None:
        phase, spanish = self.state().get("phase") or "", not _get(headers, "accept-language").lower().startswith("en")
        moving, starting = phase in ("returning", "arriving"), why == "starting" or route.app == "hub"
        if moving:
            title = "Volviendo al PC" if spanish else "Going back to the PC"
            text = ("Tus datos se están copiando. Dentro de unos minutos estará todo en el PC." if spanish
                    else "Your data is being copied. In a few minutes everything will be on the PC.") if phase == "returning" else (
                    "Tus datos están llegando a la Spark." if spanish else "Your data is arriving at the Spark.")
        elif phase == "home":
            title = "Todo está en el PC" if spanish else "Everything is on the PC"
            text = "El viaje ha terminado." if spanish else "The trip is over."
        elif starting:
            title, text = (f"{route.name} está arrancando" if spanish else f"{route.name} is starting"), ""
        else:
            title, text = (f"{route.name} no ha arrancado" if spanish else f"{route.name} did not start"), why
        if "text/html" not in _get(headers, "accept"):
            code = "travel_moving" if moving else "travel_home" if phase == "home" else "app_starting" if starting else "app_stopped"
            await self._answer(writer, 503, {"ok": False, "code": code, "error": title + (". " + text if text else "")}, keep=keep,
                               extra=[("Retry-After", "3")])
            return
        again = moving or starting
        button = "" if again or phase == "home" else f'<p><button onclick="location.reload()">{"Reintentar" if spanish else "Try again"}</button></p>'
        await self._answer(writer, 503, PAGE.format(lang="es" if spanish else "en", title=html.escape(title), text=html.escape(text), button=button,
                                                    again='<meta http-equiv="refresh" content="3">' if again else ""), keep=keep, kind="text/html")


    async def _unseen(self, route: Route, headers: Headers, writer: asyncio.StreamWriter, *, keep: bool) -> None:
        """A desktop app that was already open on the PC, started without the port through which its window can be seen."""
        spanish = not _get(headers, "accept-language").lower().startswith("en")
        title = f"{route.name} está abierto en el PC" if spanish else f"{route.name} is open on the PC"
        text = ("Para verlo aquí hay que cerrarlo y volver a abrirlo. Guarda lo que tenga antes de cerrarse." if spanish
                else "To see it here it has to be closed and opened again. It saves its work before closing.")
        label, wait, bad = (("Volver a abrirlo", "Abriendo…", "No se ha podido") if spanish else ("Open it again", "Opening…", "It could not be done"))
        button = (f'<p><button onclick="this.disabled=true;this.textContent=\'{wait}\';fetch(\'{travel_screen.AGAIN}\',{{method:\'POST\'}}).then(r=>r.json()).then(d=>{{'
                  f'if(d.ok)location.reload();else{{this.disabled=false;this.textContent=\'{label}\';document.querySelector(\'p\').textContent=\'{bad}. \'+(d.error||\'\')}}}})">{label}</button></p>')
        await self._answer(writer, 200, PAGE.format(lang="es" if spanish else "en", title=html.escape(title), text=html.escape(text), button=button, again=""), keep=keep,
                           kind="text/html")


#: The Hub's page asks its desktop window for a session; here the door plays that part. It keeps the plain `fetch`: the
#: page's own waits for the session before it sends anything, so asking through it would wait for itself for ever.
SESSION = (b"<script>(send=>{window.hoardHubSession={requestTicket:()=>send('/api/ui/ticket',{method:'POST'}).then(r=>r.json())"
           b".then(r=>r.ticket||''),onRefresh(){}};window.hoardAway=true})(window.fetch.bind(window))</script>")
PAGE = """<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#1c1a14">{again}<title>{title}</title><style>body{{margin:0;padding:24px;background:#1c1a14;color:#ece9e1;
font:400 16px/1.5 "Source Sans 3",system-ui,sans-serif}}h1{{font-size:20px;line-height:1.25;font-weight:650;margin:0 0 6px}}p{{margin:0 0 14px;color:#bebbb4}}
button{{height:44px;padding:0 16px;border:0;border-radius:8px;background:#e2b24c;color:#1b1813;font:inherit;font-weight:600}}
@media (prefers-color-scheme:light){{body{{background:#f6f3ec;color:#24211a}}p{{color:#595346}}button{{background:#8c600c;color:#fffdf8}}}}</style></head>
<body><h1>{title}</h1><p>{text}</p>{button}</body></html>"""


async def run(read_config: Callable[[], dict[str, Any]], state: Callable[[], dict[str, Any]], stop: asyncio.Event) -> None:
    """Keep the door open, and open it again when its settings change."""
    front, seen = None, None
    try:
        while not stop.is_set():
            config = read_config()
            text = json.dumps(config, sort_keys=True)
            if text != seen:
                if front is not None:
                    await front.close()
                front, seen = Front(config, state=state), text
                for _ in range(20):
                    try:
                        await front.open()
                        break
                    except OSError as exc:
                        log.warning("the door could not take a port: %s", exc)
                        await front.close()
                        await asyncio.sleep(1.0)
                else:
                    seen = None                                             # every port was taken: once more from the start
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), 2.0)
    finally:
        if front is not None:
            await front.close()


__all__ = ["Front", "Swap", "Stream", "run", "time"]
