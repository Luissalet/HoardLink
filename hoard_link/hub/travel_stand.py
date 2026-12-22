"""What answers on the Hub's port of the PC while the Hub is on a Spark.

It never opens the Hub's data. It says where everything is, shows how the move goes, brings everything back when the person
asks, and passes any other request on to the Hub that is in charge, so a program of this PC that calls the Hub still finds
one: the same one the phone sees.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import logging
import mimetypes
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from . import HUB_VERSION, SERVICE, travel_power, ui_session
from .loopback_ports import free_loopback_ports

log = logging.getLogger("hoard_hub.travel")
UI = Path(__file__).with_name("ui")
THEME = Path(__file__).resolve().parents[1] / "ui"
MAX_BODY = 8 << 20
HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "host", "content-length"}


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64
    allow_reuse_address = os.name != "nt"          # on Windows it would let two programs share the port

    def server_bind(self) -> None:
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class StandIn:
    def __init__(self, trip: Any):
        self.trip, self.port = trip, trip.port
        self._server: Optional[_Server] = None
        self._closed = threading.Event()
        self._closed.set()
        self._tunnel: Any = None
        self._tunnel_port, self._tunnel_lock = 0, threading.Lock()
        self._workers: list[threading.Thread] = []

    # -- life
    def open(self, seconds: float = 60.0) -> None:
        stand, end = self, time.monotonic() + seconds

        class Handler(_Handler):
            pass
        Handler.stand = stand
        Handler.sessions = ui_session.BrowserSessions(str(self.trip.data_dir), f"http://127.0.0.1:{self.port}")
        while True:
            try:
                self._server = _Server(("127.0.0.1", self.port), Handler)
                break
            except OSError:
                if time.monotonic() > end:
                    raise RuntimeError(f"Port {self.port} is taken / El puerto {self.port} está ocupado") from None
                time.sleep(0.2)
        self._closed.clear()
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.1}, name="travel-stand-in", daemon=True).start()

    def close(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.shutdown()
            server.server_close()
        with self._tunnel_lock:
            if self._tunnel is not None:
                self._tunnel.kill()
                self._tunnel = None
        self._closed.set()

    def wait(self) -> None:
        """Until the Hub is here again, and what was bringing it back has finished."""
        with contextlib.suppress(KeyboardInterrupt):
            while not self._closed.wait(3600):
                pass
            for worker in list(self._workers):
                worker.join()

    def work(self, what: Any) -> None:
        worker = threading.Thread(target=self._run, args=(what,), name="travel-work", daemon=True)
        self._workers.append(worker)
        worker.start()

    # -- the Hub in charge
    def way(self) -> int:
        """A port of this PC that is the Hub on the Spark."""
        with self._tunnel_lock:
            if self._tunnel is not None and self._tunnel.poll() is None:
                return self._tunnel_port
            self._tunnel_port = free_loopback_ports(1)[0]
            self._tunnel = self.trip.node.tunnel(self._tunnel_port, self.port)
            for _ in range(60):
                with contextlib.suppress(OSError):
                    socket.create_connection(("127.0.0.1", self._tunnel_port), timeout=0.5).close()
                    return self._tunnel_port
                if self._tunnel.poll() is not None:
                    break
                time.sleep(0.2)
            raise OSError("no way to the Spark")

    # -- what the page asks
    def view(self) -> dict[str, Any]:
        from .travel import view
        return view(self.trip.data_dir, stand_in=True)

    def act(self, what: str, body: dict[str, Any]) -> dict[str, Any]:
        trip = self.trip
        if what == "cancel":
            from .travel import cancel
            return cancel(trip.data_dir)
        if what in ("power-off", "power-cancel"):
            if trip.job.alive():
                return {"ok": False, "status": 409, "error": "Espera a que termine el traslado."}
            return travel_power.off() if what == "power-off" else travel_power.cancel()
        if trip.job.alive():
            return {"ok": False, "status": 409, "error": "Ya hay un traslado en marcha."}
        if what == "return":
            decisions = {k: v for k, v in (body.get("decisions") or {}).items() if v in ("pc", "node")}
            work = lambda: trip.back(decisions=decisions)                                     # noqa: E731
        elif what == "retry":
            work = trip.back if trip.job.data.get("kind") == "back" else trip.arrive
        elif what == "home":
            work = trip.take_home
        else:
            return {"ok": False, "status": 404, "error": "unknown"}
        trip.job.set(state="running", pid=os.getpid(), error=None)
        self.work(work)
        return {"ok": True}

    def _run(self, work: Any) -> None:
        try:
            work()
        except Exception as exc:  # noqa: BLE001 - said on the page
            log.exception("travel")
            self.trip.job.end("failed", {"es": str(exc), "en": str(exc)})


class _Handler(BaseHTTPRequestHandler):
    stand: StandIn
    sessions: ui_session.BrowserSessions
    protocol_version = "HTTP/1.1"
    server_version = f"hoard-hub/{HUB_VERSION}"

    def log_message(self, fmt: str, *args: Any) -> None:
        log.debug(fmt, *args)

    def _send(self, body: Any, status: int = 200, kind: str = "application/json; charset=utf-8", cache: str = "no-store") -> None:
        raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        with contextlib.suppress(OSError):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

    def _file(self, path: Path) -> None:
        if not path.is_file():
            return self._send({"ok": False, "error": "not found"}, 404)
        kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self._send(path.read_bytes(), kind=kind + ("; charset=utf-8" if kind.startswith("text/") or "javascript" in kind else ""), cache="no-cache")

    def _body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self.close_connection = True
            raise ValueError("too large")
        return self.rfile.read(length) if length else b""

    def _known(self) -> bool:
        """The page of this port with its session, or a program with the Hub's token."""
        bearer = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        with contextlib.suppress(OSError):
            if bearer and bearer == (self.stand.trip.data_dir / "mcp-token").read_text(encoding="utf-8").strip():
                return True
        origin = (self.headers.get("Origin") or "").rstrip("/")
        return origin in ("", f"http://127.0.0.1:{self.stand.port}") and self.sessions.accepts(self.headers.get(ui_session.SESSION_HEADER, ""))

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path.rstrip("/") or "/"
        if (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site" and self.headers.get("Sec-Fetch-Mode") != "navigate":
            return self._send({"ok": False, "error": "cross-site requests are refused"}, 403)
        if path == "/api/health":
            view = self.stand.view()
            return self._send({"ok": True, "service": SERVICE, "version": HUB_VERSION, "apps": 0, "url": f"http://127.0.0.1:{self.stand.port}",
                               "away": True, "where": view.get("node"), "at": view.get("url")})
        if path == "/api/travel":
            return self._send(self.stand.view())
        if path == "/api/travel/qr.svg":
            from .travel import qr
            return self._send(qr(self.stand.view().get("url") or ""), kind="image/svg+xml")
        if path == "/":
            return self._file(UI / "travel_away.html")
        if path == "/ui/hoard-theme.css":
            return self._file(THEME / "hoard-theme.css")
        if path.startswith("/ui/") and ".." not in path:
            return self._file(UI / path[4:])
        if path.startswith("/api/family/"):
            from .. import fam_gestures
            packed = fam_gestures.serve_file(path)
            if packed is not None:
                return self._send(packed[0], kind=packed[1], cache=packed[2])
        self._pass(b"")

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path.rstrip("/")
        try:
            raw = self._body()
        except ValueError:
            return self._send({"ok": False, "error": "too large"}, 413)
        try:
            body = json.loads(raw) if raw.strip() else {}
        except ValueError:
            body = {}
        if path == ui_session.LAUNCH_PATH:
            ticket = self.sessions.issue(self.headers.get("Authorization", ""))
            return self._send({"ok": bool(ticket), "ticket": ticket}, 200 if ticket else 403)
        if path == ui_session.SESSION_PATH:
            proof = self.sessions.exchange(body.get("ticket"))
            return self._send({"ok": bool(proof), "session": proof}, 200 if proof else 403)
        if path.startswith("/api/travel/"):
            if not self._known():
                return self._send({"ok": False, "code": "hub_ui_session_required", "error": "Cierra esta ventana y vuelve a abrir el Hub."}, 403)
            answer = self.stand.act(path.removeprefix("/api/travel/"), body if isinstance(body, dict) else {})
            return self._send(answer, int(answer.pop("status", 0) or 200))
        self._pass(raw)

    def _pass(self, raw: bytes) -> None:
        """On to the Hub in charge. The page of this port gives its session; over there the token of the Hub speaks for it."""
        if not self.path.startswith("/api/"):
            return self._send({"ok": False, "error": "not found"}, 404)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP and k.lower() != "accept-encoding"}
        if "Authorization" not in headers and self._known():
            with contextlib.suppress(OSError):
                headers["Authorization"] = "Bearer " + (self.stand.trip.data_dir / "mcp-token").read_text(encoding="utf-8").strip()
        connection = None
        try:
            connection = http.client.HTTPConnection("127.0.0.1", self.stand.way(), timeout=330)
            connection.request(self.command, self.path, body=raw or None, headers={**headers, "Host": f"127.0.0.1:{self.stand.port}"})
            answer = connection.getresponse()
        except (OSError, http.client.HTTPException):
            if connection is not None:
                connection.close()
            view = self.stand.view()
            return self._send({"ok": False, "code": "hub_away", "error": f"El Hub está en {view.get('node')} y ahora no contesta.", "at": view.get("url")}, 503)
        try:
            self.send_response(answer.status)
            for name, value in answer.getheaders():
                if name.lower() not in HOP:
                    self.send_header(name, value)
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            while piece := answer.read1(65536):
                self.wfile.write(piece)
                self.wfile.flush()
        except (OSError, http.client.HTTPException):
            pass
        finally:
            connection.close()
