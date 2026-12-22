"""Files between the Workshop page of the Hub and Prometheus, passed on as they come: what is uploaded for a heavy job, what a job left, and
the page's own module. A video or a mesh is never held whole in the Hub's memory. ``server.py`` asks :func:`match` before reading a body."""

from __future__ import annotations

import http.client
import json
from typing import Any, Optional
from urllib.parse import urlsplit

UPLOAD, FILE = "/api/workshop/files", "/api/workshop/file"
PAGE = {"/workshop/ui.js": "/workshop/ui.js", "/workshop/ui.css": "/workshop/ui.css"}
BLOCK, LIMIT = 256 * 1024, 40 * 2**30
KEEP = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Content-Disposition", "ETag", "Last-Modified", "Cache-Control")


def match(method: str, path: str) -> bool:
    return path == UPLOAD if method == "POST" else path == FILE or path in PAGE


def _target(path: str, query: str) -> Optional[str]:
    """The address in Prometheus; for a file, only the two routes that give files."""
    if path in PAGE:
        return PAGE[path]
    if path == UPLOAD:
        return "/api/workshop/files"
    from urllib.parse import parse_qs

    wanted = (parse_qs(query).get("u") or [""])[0]
    parts = urlsplit(wanted)
    return wanted if parts.path in ("/api/files/download", "/api/files/raw") and not parts.netloc else None


def handle(handler: Any, base: str, url: Any) -> None:
    """Pass the request on to Prometheus at ``base`` and its answer back, block by block."""
    path = url.path.rstrip("/")
    target = _target(path, url.query)
    if target is None:
        return handler._json({"ok": False, "error": "not found"}, 404)
    try:
        size = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        size = -1
    if size < 0 or size > LIMIT:
        handler.close_connection = True
        return handler._json({"ok": False, "error": "too large"}, 413)
    there = urlsplit(base)
    if not there.hostname:
        handler.close_connection = size > 0
        return handler._json({"ok": False, "code": "prometheus_unavailable", "error": "Prometheus does not answer / Prometheus no contesta"}, 503)
    make = http.client.HTTPSConnection if there.scheme == "https" else http.client.HTTPConnection
    link = make(there.hostname, there.port, timeout=600)
    started = False
    try:
        link.putrequest(handler.command if handler.command != "HEAD" else "GET", target, skip_accept_encoding=True)
        link.putheader("Accept", "*/*")
        for name in ("Content-Type", "Range", "If-None-Match") if size or handler.command != "POST" else ():
            if handler.headers.get(name):
                link.putheader(name, handler.headers[name])
        if handler.command == "POST":
            link.putheader("Content-Length", str(size))
        link.endheaders()
        left = size if handler.command == "POST" else 0
        while left > 0:
            chunk = handler.rfile.read(min(left, BLOCK))
            if not chunk:
                raise ConnectionError("the page stopped sending")
            link.send(chunk)
            left -= len(chunk)
        answer = link.getresponse()
        handler.send_response(answer.status)
        started = True
        for name in KEEP:
            value = answer.getheader(name)
            if value:
                handler.send_header(name, value)
        if answer.getheader("Content-Length") is None:
            handler.send_header("Connection", "close")
            handler.close_connection = True
        handler.end_headers()
        while handler.command != "HEAD":
            chunk = answer.read(BLOCK)
            if not chunk:
                break
            handler.wfile.write(chunk)
    except (OSError, http.client.HTTPException) as exc:
        handler.close_connection = True
        if not started:
            handler._json({"ok": False, "code": "prometheus_unavailable", "error": f"Prometheus does not answer ({type(exc).__name__}) / Prometheus no contesta ({type(exc).__name__})"}, 503)
    finally:
        link.close()


def ask(base: str, tool: str, arguments: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
    """One tool of Prometheus, by the door its own page uses: ``{ok: False, code, error, …}`` when it refuses or does not answer."""
    there = urlsplit(base or "")
    if not there.hostname:
        return {"ok": False, "status": 503, "code": "prometheus_unavailable", "error": "Prometheus does not answer / Prometheus no contesta"}
    make = http.client.HTTPSConnection if there.scheme == "https" else http.client.HTTPConnection
    link = make(there.hostname, there.port, timeout=timeout)
    try:
        link.request("POST", "/api/ui/call", json.dumps({"name": tool, "arguments": arguments}, ensure_ascii=False).encode("utf-8"), {"Content-Type": "application/json"})
        answer = link.getresponse()
        data = json.loads(answer.read().decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
        if tool == "workshop_status" and "nknown tool" in str(data.get("error")):
            data = {"code": "no_workshop", "error": "This Prometheus is older than the workshop: update it / Este Prometheus es de antes del taller: actualízalo"}
        return data if answer.status < 400 and not data.get("error") else {**data, "ok": False, "status": answer.status if answer.status >= 400 else 409}
    except (OSError, ValueError, http.client.HTTPException) as exc:
        return {"ok": False, "status": 503, "code": "prometheus_unavailable", "error": f"Prometheus does not answer ({type(exc).__name__}) / Prometheus no contesta ({type(exc).__name__})"}
    finally:
        link.close()


__all__ = ["ask", "handle", "match"]
