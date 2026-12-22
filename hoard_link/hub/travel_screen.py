"""A desktop app on the phone: its window, drawn on the Spark without a screen, seen and touched from the door's page.

An app with a window of its own (Electron) has no page for a browser. On a trip it runs without a screen and with its
debugging port on loopback; the door serves ``travel_screen.html`` at its address and this module joins that page to the
port. The page gets the drawing as pictures, only when something changes, and sends touches and text. It is laid out for the size
of the phone, so what arrives is the app as it would look on a window that narrow.

Only what is needed to look and touch goes through (``PASSES`` and ``ASKS``); everything else the port can do stays inside.

Standard library only; runs next to ``travel_front.py`` on the Spark.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import os
import struct
from typing import Any, Optional

PATH = "/__screen"
AGAIN = "/__screen/again"          # close the app and open it so that it can be seen (only on the PC)
MESSAGE_LIMIT = 1 << 20
CONNECT_S = 5.0
PASSES = {"Page.enable", "Page.startScreencast", "Page.stopScreencast", "Page.screencastFrameAck", "Page.handleJavaScriptDialog",
          "Emulation.setDeviceMetricsOverride", "Emulation.setTouchEmulationEnabled", "Emulation.setEmulatedMedia",
          "Input.dispatchTouchEvent", "Input.dispatchMouseEvent", "Input.dispatchKeyEvent", "Input.insertText"}
#: What is written is numbered by the page and sent again after a cut of the connection: each number counts once.
WRITTEN = {"Input.dispatchKeyEvent", "Input.insertText"}
_done: dict[str, int] = {}
#: What the page may ask of the app's window. ``field``: is text being written, and what is before it (the phone's keyboard
#: needs it to suggest and to put capitals), or the choices of a list, whose own menu would open outside the picture;
#: ``chosen``: the selected text, to copy it on the phone.
ASKS = {
    "field": """(() => {
      let e = document.activeElement; while (e?.shadowRoot?.activeElement) e = e.shadowRoot.activeElement;
      if (e && e.tagName === 'SELECT' && !e.disabled) return {select: [...e.options].slice(0, 600).map(o => ({text: o.label || o.text, off: o.disabled})), at: e.selectedIndex};
      const typed = e && (e.isContentEditable || e.tagName === 'TEXTAREA' || (e.tagName === 'INPUT' && !/^(button|checkbox|radio|range|color|file|submit|reset|image)$/.test(e.type)));
      if (!typed || e.readOnly || e.disabled) return null;
      let before = '';
      if (e.isContentEditable) { const s = getSelection(), n = s && s.focusNode; if (n && n.nodeType === 3) before = n.data.slice(0, s.focusOffset); }
      else { try { before = e.value.slice(0, e.selectionStart ?? e.value.length); } catch (_) { before = ''; } }
      return {before: before.slice(-120), secret: e.type === 'password', mode: e.inputMode || (e.type === 'number' ? 'decimal' : e.type === 'search' ? 'search' : ''), many: e.tagName !== 'INPUT'};
    })()""",
    "chosen": "(() => { const e = document.activeElement; return e && 'selectionStart' in e && e.value ? e.value.slice(e.selectionStart, e.selectionEnd) : String(getSelection()); })()",
}
CHOOSE = """(() => {
  let e = document.activeElement; while (e?.shadowRoot?.activeElement) e = e.shadowRoot.activeElement;
  if (!e || e.tagName !== 'SELECT' || !e.options[%d] || e.options[%d].disabled) return false;
  e.selectedIndex = %d; e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true})); return true;
})()"""


# ============================================================================================ WebSocket by hand
def accept(key: str) -> str:
    return base64.b64encode(hashlib.sha1(key.encode() + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest()).decode()


def frame(data: bytes, op: int = 1, *, mask: bool) -> bytes:
    size = len(data)
    head = bytes([0x80 | op]) + (bytes([size | (mask and 0x80)]) if size < 126 else bytes([126 | (mask and 0x80)]) + struct.pack(">H", size)
                                 if size < 1 << 16 else bytes([127 | (mask and 0x80)]) + struct.pack(">Q", size))
    if not mask:
        return head + data
    key = os.urandom(4)
    return head + key + _mask(data, key)


def _mask(data: bytes, key: bytes) -> bytes:
    size = len(data)
    if not size:
        return b""
    return (int.from_bytes(data, "big") ^ int.from_bytes((key * (size // 4 + 1))[:size], "big")).to_bytes(size, "big")


async def message(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    """One whole message: ``(kind, data)``; pings and pongs come as they are."""
    kind, out = 0, b""
    while True:
        first, second = await reader.readexactly(2)
        op, size = first & 15, second & 127
        if size == 126:
            size = struct.unpack(">H", await reader.readexactly(2))[0]
        elif size == 127:
            size = struct.unpack(">Q", await reader.readexactly(8))[0]
        if size + len(out) > MESSAGE_LIMIT:
            raise ConnectionError("a message too long")
        key = await reader.readexactly(4) if second & 128 else b""
        data = await reader.readexactly(size)
        data = _mask(data, key) if key else data
        if op >= 8:
            return op, data
        kind, out = kind or op, out + data
        if first & 128:
            return kind, out


def allowed(data: bytes) -> Optional[bytes]:
    """What the page sent, in the words of the debugging port; None when it is not something the page may do."""
    try:
        said = json.loads(data)
        number = int(said["id"])
    except (ValueError, KeyError, TypeError):
        return None
    if said.get("ask") == "choose" and type(said.get("at")) is int and 0 <= said["at"] < 600:
        return json.dumps({"id": number, "method": "Runtime.evaluate", "params": {"expression": CHOOSE % ((said["at"],) * 3), "returnByValue": True}}).encode()
    if said.get("ask") in ASKS:
        return json.dumps({"id": number, "method": "Runtime.evaluate", "params": {"expression": ASKS[said["ask"]], "returnByValue": True}}).encode()
    if said.get("method") in PASSES and isinstance(said.get("params", {}), dict):
        return json.dumps({"id": number, "method": said["method"], "params": said.get("params", {})}).encode()
    return None


def again(session: str, data: bytes) -> Optional[int]:
    """The number of something written that already reached the app, when the page sends it once more because the answer got lost."""
    said = json.loads(data)
    if not session or said.get("method") not in WRITTEN:
        return None
    number = int(said["id"])
    if number <= _done.get(session, 0):
        return number
    if session not in _done and len(_done) >= 200:
        _done.pop(next(iter(_done)))
    _done[session] = number
    return None


# ============================================================================================ between the phone and the app
async def window(port: int) -> Optional[str]:
    """The path of the app's main window at its debugging port."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), CONNECT_S)
        try:
            writer.write(f"GET /json/list HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode())
            raw = b""
            while b"\r\n\r\n" not in raw:
                piece = await asyncio.wait_for(reader.read(65536), CONNECT_S)
                if not piece:
                    return None
                raw += piece
            head, body = raw.split(b"\r\n\r\n", 1)
            size = next((int(line.split(b":", 1)[1]) for line in head.lower().split(b"\r\n") if line.startswith(b"content-length:")), 0)
            while len(body) < size:
                piece = await asyncio.wait_for(reader.read(65536), CONNECT_S)
                if not piece:
                    break
                body += piece
        finally:
            writer.close()
        pages = [row for row in json.loads(body) if row.get("type") == "page" and str(row.get("url")).startswith(("http://", "https://", "file://", "app://"))]
        return "/" + str(pages[0]["webSocketDebuggerUrl"]).split("/", 3)[3] if pages else None
    except (OSError, ValueError, KeyError, IndexError, asyncio.TimeoutError):
        return None


async def join(port: int, key: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, session: str = "") -> bool:
    """Join the phone's page to the app's window until one of them leaves. False: there is no window to show yet. ``session``: the
    page, the same one after a cut."""
    path = await window(port)
    if path is None or not key:
        return False
    there, back = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port, limit=1 << 20), CONNECT_S)
    try:
        back.write((f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\n"
                    f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\n\r\n").encode())
        head = await asyncio.wait_for(there.readuntil(b"\r\n\r\n"), CONNECT_S)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            return False
        writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Accept: {accept(key)}\r\n\r\n").encode())
        await writer.drain()

        async def touches() -> None:
            while True:
                kind, data = await message(reader)
                if kind == 8:
                    return
                if kind == 9:
                    writer.write(frame(data, 10, mask=False))
                elif kind == 1 and (said := allowed(data)) is not None:
                    if (number := again(session, said)) is not None:
                        writer.write(frame(json.dumps({"id": number, "result": {}}).encode(), mask=False))
                        continue
                    back.write(frame(said, mask=True))
                    await back.drain()

        async def pictures() -> None:
            while data := await there.read(1 << 18):
                writer.write(data)
                await writer.drain()
        jobs = [asyncio.ensure_future(touches()), asyncio.ensure_future(pictures())]
        try:
            await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for job in jobs:
                job.cancel()
            with contextlib.suppress(Exception):
                await asyncio.gather(*jobs, return_exceptions=True)
        return True
    finally:
        with contextlib.suppress(Exception):
            back.close()


__all__: list[Any] = ["AGAIN", "PATH", "accept", "again", "allowed", "frame", "join", "message", "window"]
