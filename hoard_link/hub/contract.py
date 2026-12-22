"""Talking to the apps on the family contract, from the hub.

Every app ships ``GET /api/agent/tools`` and ``POST /api/agent/call``
guarded by a bearer token in its own ``data/mcp-token``. The hub can read
every one of those files (they are next to the manifests it scans), so it
is the one place that can call *any* app on behalf of *any other* without
the caller knowing ports or tokens: ``POST /api/apps/<id>/call`` in
``server.py`` is that proxy, and ``rules.py`` / ``jobs.py`` use the same
function to run their actions.

Tokens are read at call time (a Node app writes a fresh one on every
start) with a short cache, and never leave this process: the proxy takes
the *caller's* own token to authenticate (any app's, or the hub's) and
uses the *target's* token towards the target.

The first six apps of the family (Babel, Laplace, Funes, Daguerre,
Prospero, Scheherazade) predate the shared ``/api/agent/call`` route and
expose one ``POST /api/agent/<tool>`` per tool with no token. ``call_app``
falls back to that shape when the shared route is missing, so a rule can
target them too; the audit in ``audit.py`` reports which shape each app
speaks so the gap is visible instead of silent.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

from . import procs
from .registry import App
from .._hubclient import NoRedirect

TOKEN_CACHE_S = 3.0
_token_cache: dict[str, tuple[float, str]] = {}
_lock = threading.Lock()


def read_token(path: str) -> str:
    """The token in ``path`` right now ('' when there is none)."""
    if not path:
        return ""
    now = time.monotonic()
    with _lock:
        hit = _token_cache.get(path)
        if hit and now - hit[0] < TOKEN_CACHE_S:
            return hit[1]
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            tok = fh.read().strip()
    except OSError:
        tok = ""
    with _lock:
        if tok:
            _token_cache[path] = (now, tok)
        else:
            _token_cache.pop(path, None)
    return tok


def token_owner(token: str, apps: list[App], hub_token: str, claimed: str = "") -> Optional[str]:
    """Which app (id) the bearer ``token`` belongs to; ``"hub"`` for the
    hub's own; None when nobody's.

    A host and the modules it serves share one token file. Among the apps that hold the token, the one the
    caller names (``claimed``) wins; with no name, the host does: the app that keeps the token in its own
    data folder. A name never reaches an app that does not hold the token."""
    if not token:
        return None
    if token == hub_token:
        return "hub"
    owners = [app for app in apps if read_token(app.token_file) == token]
    if not owners:
        return None
    if len(owners) > 1:
        for app in owners:
            if claimed and app.id == claimed:
                return app.id
        for app in owners:
            if app.data_dir and app.token_file and Path(app.token_file).parent == Path(app.data_dir):
                return app.id
    return owners[0].id


#: Calls the Hub makes on its own: they do not count as somebody using the app (``procs.PASSIVE_HEADER``).
PASSIVE_CALLERS = frozenset({"hub", "hub-link-check"})


def _post(url: str, body: dict[str, Any], token: str, timeout: float,
          extra_headers: Optional[dict[str, str]] = None) -> tuple[Optional[int], Any]:
    import json
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, data=json.dumps(body, default=str).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json",
                                          "User-Agent": "hoard-hub", **({"Authorization": "Bearer " + token} if token else {}),
                                          **(extra_headers or {})})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), procs._LazyHTTPSHandler(), NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw, status = resp.read(), resp.status
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        except Exception:  # noqa: BLE001
            raw = b""
        status = exc.code
    except Exception as exc:  # noqa: BLE001
        error = {"error": f"{type(exc).__name__}: {exc}"}
        cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        if isinstance(cause, TimeoutError):
            error["transport"] = "timeout"
        return None, error
    try:
        return status, json.loads(raw.decode("utf-8", "replace")) if raw else None
    except ValueError:
        return status, {"error": raw.decode("utf-8", "replace")[:500]}


def _get(url: str, token: str, timeout: float) -> tuple[Optional[int], Any]:
    import json
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "hoard-hub", procs.PASSIVE_HEADER: "1",
                                               **({"Authorization": "Bearer " + token} if token else {})})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), procs._LazyHTTPSHandler(), NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw, status = resp.read(), resp.status
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        except Exception:  # noqa: BLE001
            raw = b""
        status = exc.code
    except urllib.error.URLError as exc:
        reason = exc.reason
        return None, {"transport": "timeout" if isinstance(reason, TimeoutError) else "connection_failed"}
    except TimeoutError:
        return None, {"transport": "timeout"}
    except OSError:
        return None, {"transport": "connection_failed"}
    try:
        return status, json.loads(raw.decode("utf-8", "replace")) if raw else None
    except ValueError:
        return status, None


def app_request(app: App, method: str, path: str, body: Any = None, *, timeout: float = 5.0, content_type: str = "application/octet-stream") -> tuple[Optional[int], Any]:
    """One request to ``app`` with its own token: ``(status, json)``, or ``(None, {"error"})`` when it is not reachable. For the
    routes that are not tool calls (``GET /api/agent/journal``, ``POST /api/agent/undo``, ``/api/agent/tokens``). ``body``: an
    object, or the bytes of a file with their ``content_type``."""
    import json
    import urllib.error
    import urllib.request
    token = read_token(app.token_file)
    data = body if body is None or isinstance(body, bytes) else json.dumps(body, default=str).encode("utf-8")
    headers = {"Accept": "application/json", "User-Agent": "hoard-hub",
               **({"Content-Type": content_type if isinstance(body, bytes) else "application/json"} if data is not None else {procs.PASSIVE_HEADER: "1"}),
               **({"Authorization": "Bearer " + token} if token else {})}
    req = urllib.request.Request(app.url + path, data=data, method=method.upper(), headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), procs._LazyHTTPSHandler(), NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw, status = resp.read(), resp.status
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        except Exception:  # noqa: BLE001
            raw = b""
        status = exc.code
    except Exception as exc:  # noqa: BLE001
        return None, {"error": f"{type(exc).__name__}: {exc}"}
    try:
        return status, json.loads(raw.decode("utf-8", "replace")) if raw else None
    except ValueError:
        return status, {"error": raw.decode("utf-8", "replace")[:300]}


def app_tools(app: App, timeout: float = 5.0) -> dict[str, Any]:
    """The app's tool catalogue (``/api/agent/tools``), or why not."""
    token = read_token(app.token_file)
    status, body = _get(app.url + "/api/agent/tools", token, timeout)
    if status is None:
        transport = body.get("transport", "connection_failed") if isinstance(body, dict) else "connection_failed"
        return {"ok": False, "app": app.id, "error": "probe timed out" if transport == "timeout" else "not reachable",
                "contract": "unknown", "transport": transport}
    if status == 200 and isinstance(body, dict) and isinstance(body.get("tools"), list):
        return {"ok": True, "app": app.id, "contract": "shared", "tools": body["tools"],
                "instructions": body.get("instructions", "")}
    if status == 200 and isinstance(body, list):
        return {"ok": True, "app": app.id, "contract": "shared", "tools": body, "instructions": ""}
    if status == 200:
        return {"ok": False, "app": app.id, "contract": "unknown", "status": status,
                "error": "/api/agent/tools returned an invalid catalogue"}
    return {"ok": False, "app": app.id, "contract": "per-tool" if status == 404 else "unknown",
            "status": status, "error": f"/api/agent/tools answered {status}"}


def _identity(value: Any, limit: int) -> str:
    text = "".join(ch for ch in str(value or "") if ch.isprintable()).strip()
    return text[:limit]


def call_app(app: App, tool: str, arguments: Optional[dict[str, Any]] = None, *, timeout: float = 120.0,
             caller: str = "hub", reason: Optional[str] = None, agent: Optional[str] = None,
             session: Optional[str] = None, shared_only: bool = False) -> dict[str, Any]:
    """Run ``tool`` on ``app`` with its own token. Result:
    ``{ok, app, tool, status, result|error, contract, ms}``.

    ``reason``, ``agent`` and ``session`` are forwarded to the shared route (body fields and the ``X-Agent-Id`` /
    ``X-Agent-Session`` headers) so that an app with accountable agents (0.8.2, ``reasons=True``) can journal and undo
    a write made through the hub instead of refusing it with ``reason_required``.
    Passive checks set ``shared_only`` to exercise the catalogue's shared HTTP
    contract without retrying on a different route."""
    tool = str(tool or "").strip()
    args = arguments if isinstance(arguments, dict) else {}
    if not tool:
        return {"ok": False, "app": app.id, "error": "tool name is required"}
    token = read_token(app.token_file)
    t0 = time.monotonic()
    payload: dict[str, Any] = {"name": tool, "tool": tool, "arguments": args, "caller": caller}
    headers: dict[str, str] = {procs.PASSIVE_HEADER: "1"} if caller in PASSIVE_CALLERS else {}
    reason_text = str(reason).strip()[:300] if reason is not None else ""
    if reason_text:
        payload["reason"] = reason_text
    agent_id = _identity(agent, 80)
    if agent_id:
        payload["agent"] = agent_id
        if agent_id.isascii():
            headers["X-Agent-Id"] = agent_id
    session_id = _identity(session, 120)
    if session_id:
        payload["session"] = session_id
        if session_id.isascii():
            headers["X-Agent-Session"] = session_id
    from .. import trace
    trace_header = trace.current_header() if trace.loopback(app.url) else None
    if trace_header:
        headers[trace.HEADER] = trace_header
    from .. import modelq
    waits_for = modelq.passing()
    headers.update(waits_for)
    status, body = _post(app.url + "/api/agent/call", payload, token, timeout, headers)
    contract = "shared"
    if not shared_only and status == 404 and _missing_route(body):
        # No shared route: the per-tool shape of the first six apps.
        contract = "per-tool"
        path = app.url + f"/api/agent/{tool}"
        if trace_header:
            status, body = _post(path, args, token, timeout, {trace.HEADER: trace_header, **waits_for})
        else:
            status, body = _post(path, args, token, timeout, waits_for)
    ms = int((time.monotonic() - t0) * 1000)
    if status is None:
        failure = body if isinstance(body, dict) else {}
        result = {"ok": False, "app": app.id, "tool": tool, "status": None, "contract": contract, "ms": ms,
                  "error": failure.get("error", "not reachable")}
        if failure.get("transport") == "timeout":
            result["transport"] = "timeout"
        return result
    ok = 200 <= status < 300
    out: dict[str, Any] = {"ok": ok, "app": app.id, "tool": tool, "status": status, "contract": contract, "ms": ms}
    if ok:
        # Some apps wrap ({ok, tool, result}), most answer the tool's value directly.
        if isinstance(body, dict) and "result" in body and set(body) <= {"ok", "tool", "result", "name"}:
            out["result"] = body["result"]
            if body.get("ok") is False:
                out["ok"] = False
                out["error"] = _error_text(body["result"])
        else:
            out["result"] = body
    else:
        out.update(_error_metadata(body))
        out["error"] = _error_text(body) or f"HTTP {status}"
        said = _error_message(body, str(getattr(app, "name", "") or ""))
        if said:
            out["message"] = said
        if status == 401:
            out["error"] = "the app refused the token in " + app.token_file + " (restart the app or the hub?)"
    return out


def _error_metadata(body: Any) -> dict[str, Any]:
    """Carry a provider's structured error and receipt through the proxy."""
    if not isinstance(body, dict):
        return {}
    fields = {
        "code": str, "outcome_unknown": bool, "submission_unknown": bool,
        "job_id": str, "request_id": str, "reconcile_action": str,
    }
    details = body.get("details")
    metadata: dict[str, Any] = {}
    if isinstance(details, dict):
        metadata = {key: details[key] for key, kind in fields.items() if isinstance(details.get(key), kind)}
        context = {key: details[key] for key in ("provider", "kind", "tool") if isinstance(details.get(key), str)}
        if metadata or context:
            metadata["details"] = {**metadata, **context}
    metadata.update({key: body[key] for key, kind in fields.items() if isinstance(body.get(key), kind)})
    return metadata


def _missing_route(body: Any) -> bool:
    if body is None or body == {"detail": "Not Found"}:
        return True
    error = _error_text(body).strip().lower()
    return error == "not found" or error.startswith(("<!doctype html", "<html"))


def _error_text(body: Any) -> str:
    if isinstance(body, dict):
        for key in ("error", "message", "detail"):
            v = body.get(key)
            if isinstance(v, str) and v:
                return v
            if isinstance(v, dict):
                inner = _error_text(v)
                if inner:
                    return inner
        return ""
    if isinstance(body, str):
        return body[:500]
    return ""


def _error_message(body: Any, app: str = "") -> str:
    """The sentence that goes with an error that is only a code word (``module_disabled``), when the app gives one."""
    while isinstance(body, dict) and isinstance(body.get("detail") or body.get("error"), dict):
        body = body.get("detail") if isinstance(body.get("detail"), dict) else body["error"]
    if not isinstance(body, dict):
        return ""
    said = " ".join(dict.fromkeys(str(body[k]).strip() for k in ("message", "detail", "hint", "fix") if isinstance(body.get(k), str) and body[k].strip()))
    if body.get("error") == "module_disabled" or body.get("code") == "module_disabled":
        said = said or f"The part «{body.get('module') or '?'}» is turned off: turn it on in {app or 'the app'} and try again."
    return said[:400]


def data_dir_size(path: str, *, limit_files: int = 200000) -> dict[str, Any]:
    total, files = 0, 0
    for root, dirs, names in os.walk(path):
        dirs[:] = [d for d in dirs if d not in ("node_modules", "__pycache__")]
        for n in names:
            try:
                total += os.path.getsize(os.path.join(root, n))
            except OSError:
                continue
            files += 1
            if files >= limit_files:
                return {"bytes": total, "files": files, "truncated": True}
    return {"bytes": total, "files": files, "truncated": False}


__all__ = ["read_token", "token_owner", "app_tools", "app_request", "call_app", "data_dir_size", "procs"]
