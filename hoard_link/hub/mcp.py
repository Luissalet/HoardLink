"""``python -m hoard_link.hub.mcp`` — a stdio MCP server for the hub.

Hand-written JSON-RPC over stdio (no SDK, standard library only), the
same shape the rest of the family uses: it never touches the hub's state
itself, every tool call is proxied to ``POST /api/agent/call`` with the
bearer token from ``<data>/mcp-token``. When no hub is listening it
starts one headless (``--no-window``) unless ``HOARD_HUB_AUTOSTART=0``.

Environment: ``HOARD_HUB_URL`` (default ``http://127.0.0.1:8810``),
``HOARD_HUB_TOKEN_FILE``, ``HOARD_HUB_DATA_DIR``, ``HOARD_HUB_AUTOSTART``.
Console workers use ``HOARD_AGORA_WORKER_TOKEN``.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from typing import Any, Optional

from .._hubclient import NoRedirect
from ..bridge import agent_headers, called_by
from . import DEFAULT_PORT, HUB_VERSION, SERVICE, app_catalogue, call_many
from .agora_orders import ORDER_TOOL, WORKER_ORDER_TASK_ENV, WORKER_ORDER_TASK_HEADER
from .agora_worker_credentials import TOKEN_ENV as WORKER_TOKEN_ENV, worker_token
from .knowledge import TIMEOUT_S as KNOWLEDGE_SCAN_TIMEOUT, TOOL_NAME as KNOWLEDGE_SCAN_TOOL
from .link_check import TOOL_NAME as LINK_CHECK_TOOL
from .link_probes import EXCLUDED_PORTS
from .order_receipts import CALL, CONTEXT, request_context
from .tools import all_tools as catalogue

PROTOCOL = "2024-11-05"


def _data_dir() -> str:
    from .config import HubConfig
    return HubConfig.load().data_dir


def _url() -> str:
    return (os.environ.get("HOARD_HUB_URL") or f"http://127.0.0.1:{DEFAULT_PORT}").rstrip("/")


def _token() -> str:
    scoped_token = worker_token()
    if scoped_token is not None:
        return scoped_token
    path = os.environ.get("HOARD_HUB_TOKEN_FILE") or os.path.join(_data_dir(), "mcp-token")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def _request(method: str, path: str, body: Optional[dict[str, Any]] = None, timeout: float = 90.0, *,
             passive: bool = False) -> tuple[Optional[int], Any]:
    base = _url()
    if passive:
        try:
            parsed = urlsplit(base)
            if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.port in EXCLUDED_PORTS
                    or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment):
                return None, None
        except ValueError:
            return None, None
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + _token()}
    if body is not None:
        headers.update(agent_headers())
        scope = os.environ.get(app_catalogue.SCOPE_ENV)
        if body.get("tool") == app_catalogue.NAME and scope is not None:
            app = (body.get("arguments") or {}).get("app")
            headers[app_catalogue.SCOPE_HEADER] = app_catalogue.app_scope_header(scope, app)
        if body.get("tool") == ORDER_TOOL and (task_scope := os.environ.get(WORKER_ORDER_TASK_ENV)) is not None:
            headers[WORKER_ORDER_TASK_HEADER] = task_scope
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    handlers = [urllib.request.ProxyHandler({})]
    if passive or WORKER_TOKEN_ENV in os.environ:
        handlers.append(NoRedirect())
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8") or "null")
        except Exception:  # noqa: BLE001
            return exc.code, None
    except Exception:  # noqa: BLE001
        return None, None


def _hub_up() -> bool:
    status, body = _request("GET", "/api/health", timeout=1.5, passive=True)
    return status == 200 and isinstance(body, dict) and body.get("service") == SERVICE


def _ensure_hub() -> bool:
    # The same headless auto-start the lease client uses (HOARD_HUB_AUTOSTART=0 turns it off).
    from hoard_link._hubclient import ensure_hub
    return ensure_hub(_url())


INSTRUCTIONS = """The Hub joins a family of local apps (writing, 3D printing, presentations, sources, design, video, voice, money, papers, home, \
travel, games, study…) and lets you use all of them from here. To do an errand:
1. hub_tool_find {q: "a plain sentence"} says which tools do it, in any app, also stopped ones, with their arguments.
2. What the person has are things with an address, hoard://<app>/<kind>/<id>: hub_things lists them, hub_thing_preview shows one.
3. hub_convert turns a thing, a file, a text or a web address into something else (a page into a presentation, a text into a PDF or an audio, a \
picture into a mesh), across apps, and keeps where it came from. `to` may be a list and `uris` several things. hub_routes says what is possible.
4. hub_call_app runs any tool and starts its app. A write needs `reason`; its answer names the things it made.
5. To change something the person already has, call with mode="propose": they keep or discard each change.
6. A text for the person: ask hub_voice how they write, pass what you write over hub_prose_check, correct it and pass it again, twice at most.
Give the person the address or the `open` link of what you made, and check it with hub_thing_preview before saying it is done.
Also here: hub_night_queue (leave it for tonight), hub_tray_add, hub_changes, hub_events and rules, backups, GPU leases, repositories (read only), \
and hub_agora_*, where the coding agents and the person coordinate."""


def _text(payload: Any) -> dict[str, Any]:
    # No indentation: it was a quarter of every answer. Images go as images, not as letters.
    from .agent_call import pictures
    payload, images = pictures(payload)
    return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)},
                        *({"type": "image", **image} for image in images)]}


def _discoverable_tools() -> list[dict[str, Any]]:
    # Some clients split underscores in MCP names before searching descriptions.
    return [
        {**tool, "description": f"{tool['description']}\nID: {tool['name']}"}
        for tool in catalogue()
    ]


def handle(msg: dict[str, Any]) -> Optional[dict[str, Any]]:
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {
            "protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
            "serverInfo": {"name": "hoard-hub", "version": HUB_VERSION},
            "instructions": INSTRUCTIONS,
        }}
    if method == "notifications/initialized" or method == "initialized":
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": _discoverable_tools()}}
    if method == "tools/call":
        try:
            scoped_token = worker_token()
        except ValueError as exc:
            return {"jsonrpc": "2.0", "id": msg_id, "result": {**_text({"ok": False, "error": str(exc)}), "isError": True}}
        name = str(params.get("name") or "")
        args = dict(params.get("arguments") or {})
        lifecycle = name == "hub_lifecycle"
        if scoped_token is not None and name in ("hub_lifecycle", "hub_watchdog"):
            return {"jsonrpc": "2.0", "id": msg_id, "result": {
                **_text({"ok": False, "status": 403, "error": "Hub operator required"}), "isError": True}}
        action = args.get("action", "status")
        if lifecycle and action == "status":
            status, state = _request("GET", "/api/hub-lifecycle", timeout=2, passive=True)
            if status is None:
                state = {"ok": True, "state": "unreachable", "available": False}
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {**_text(state), "isError": bool(status and status >= 400)}}
        if lifecycle and not _hub_up():
            if action != "start":
                result = {"ok": False, "state": "unreachable", "available": False, "error": "Hub unreachable"}
                return {"jsonrpc": "2.0", "id": msg_id,
                        "result": {**_text(result), "isError": True}}
            from hoard_link._hubclient import ensure_hub
            if not ensure_hub(_url(), explicit=True):
                return {"jsonrpc": "2.0", "id": msg_id, "result": {
                    **_text({"ok": False, "error": "Hub could not start"}), "isError": True}}
        passive = name in (LINK_CHECK_TOOL, KNOWLEDGE_SCAN_TOOL)
        context = None if passive else request_context()
        if context is not None:
            args.setdefault(CONTEXT, context)
        default_space = os.environ.get('AGORA_SPACE')
        if default_space and 'space_id' not in args:
            spec = next((tool for tool in catalogue() if tool['name'] == name), {})
            if 'space_id' in spec.get('inputSchema', {}).get('properties', {}):
                args['space_id'] = default_space
        if passive and not _hub_up():
            if name == KNOWLEDGE_SCAN_TOOL:
                error = "The knowledge scan requires a running Hub / El escáner requiere un Hub en marcha"
            else:
                error = "The link checker requires a running Hub / El comprobador requiere un Hub en marcha"
            return {"jsonrpc": "2.0", "id": msg_id, "result": {
                **_text({"ok": False, "error": error}), "isError": True}}
        if not lifecycle and not passive and not _ensure_hub():
            return {"jsonrpc": "2.0", "id": msg_id, "result": {**_text({"ok": False, "error": f"hub not reachable at {_url()} and could not be started"}), "isError": True}}
        wait = 90.0
        if name == "hub_link_chat":   # a model call may legitimately take minutes
            try:
                wait = min(1830.0, max(90.0, float((args or {}).get("timeout_s") or 300.0) + 15.0))
            except (TypeError, ValueError):
                wait = 315.0
        elif name in ("hub_call_app", "hub_print_slice") or (name == CALL and args.get("app")):
            # Match the app-call contract's existing 1..900s budget, plus
            # transport grace; losing observation must not cause a re-POST.
            try:
                budget = max(1.0, min(float(args.get("timeout_s") or 120.0), 900.0))
                wait = max(90.0, budget + 80.0)          # the app may have to start first
            except (TypeError, ValueError, OverflowError):
                wait = 200.0
        elif name == call_many.NAME:
            wait = max(90.0, call_many.budget(args) + 20.0)
        elif name in ("hub_convert", "hub_convert_status", "hub_convert_resume", "hub_app_tools"):
            wait = 200.0
        elif name == KNOWLEDGE_SCAN_TOOL:
            wait = KNOWLEDGE_SCAN_TIMEOUT
        elif name.startswith("hub_blender"):                     # it waits for what Blender is doing
            try:
                wait = min(1860.0, max(240.0, float(args.get("timeout_s") or 0) + 45.0))
            except (TypeError, ValueError):
                wait = 345.0
        elif name == "hub_agora_console_worker" and args.get("leader_id") == "faustus":
            # An explicit PC worker may first start its own headless runtime.
            wait = 180.0
        options = {"passive": True} if passive else {}
        status, body = _request("POST", "/api/agent/call", {"tool": name, "arguments": args}, timeout=wait, **options)
        if status is None:
            return {"jsonrpc": "2.0", "id": msg_id, "result": {**_text({"ok": False, "error": "hub did not answer"}), "isError": True}}
        result = body.get("result") if isinstance(body, dict) else body
        if isinstance(body, dict) and any(key in body for key in ("receipt_id", "receipt_error")):
            result = {"reply": result, **{key: body[key] for key in ("receipt_id", "receipt_undo", "receipt_error")
                                         if key in body}}
        is_error = status >= 400 or (passive and status >= 300)
        if status == 401:
            if scoped_token is not None:
                error = "The Hub refused the worker credential. / El Hub ha rechazado la credencial del trabajador."
            else:
                error = "hub refused the token: check HOARD_HUB_TOKEN_FILE / data/mcp-token"
            result = {"ok": False, "error": error}
        images = result.pop("_images", None) if isinstance(result, dict) else None
        content = _text(result)
        for image in images or []:                               # a picture goes as one, not as a page of letters
            content["content"].append({"type": "image", "data": image["data"], "mimeType": image["mimeType"]})
        return {"jsonrpc": "2.0", "id": msg_id, "result": {**content, "isError": is_error}}
    if msg_id is None:
        return None
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"method not found: {method}"}}


def serve_stdio() -> None:
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    for raw in stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except ValueError:
            continue
        try:
            with called_by((msg.get("params") or {}).get("_meta")):
                reply = handle(msg)
        except Exception as exc:  # noqa: BLE001
            reply = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32000, "message": str(exc)}}
        if reply is not None:
            stdout.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
            stdout.flush()


if __name__ == "__main__":
    serve_stdio()
