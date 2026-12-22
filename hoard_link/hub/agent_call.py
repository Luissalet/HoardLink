"""What the Hub's agent tools add to a plain call.

``hub_call_app`` starts the app when it is stopped, says what a tool expects when the call was wrong, and names the
things a write made, with their address: the next step of an errand is nearly always about them. ``hub_start_app``
answers while a slow app is still booting instead of keeping the agent waiting. ``lean`` and ``pictures`` keep the
answers small: no empty fields, and an image travels as an image, not as fifty thousand letters.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import threading
import time
from typing import Any, Optional

from .. import fam_materials as fm
from .toolbox import brief, reads_only

logger = logging.getLogger("hoard_hub.agent_call")

START_S = 60.0           # an agent waits this long for an app to boot, then is told it is on its way
_AWAY = re.compile(r"refused|not reachable|actively refused|unreachable|connection_failed|\bWinError 10061\b", re.I)
_BAD_ARGUMENTS = {"invalid_arguments", "bad_arguments", "validation_error", "invalid_request"}
_IMAGES = {"iVBORw0KGgo": "image/png", "/9j/": "image/jpeg", "UklGR": "image/webp", "R0lGOD": "image/gif"}


def lean(value: Any) -> Any:
    """The same answer without its empty fields."""
    if isinstance(value, dict):
        out = {k: lean(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v is not None and v != "" and v != [] and v != {}}
    if isinstance(value, list):
        return [lean(v) for v in value]
    return value


def start(hub: Any, app_id: str, *, wait_s: float = START_S, automatic: bool = False) -> dict[str, Any]:
    """Start an app and wait for it, up to ``wait_s``; after that the answer says it is still starting."""
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["answer"] = hub.start(app_id, wait=True, automatic=automatic)
        except Exception as exc:  # noqa: BLE001
            box["answer"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    thread = threading.Thread(target=run, name=f"start-{app_id}", daemon=True)
    thread.start()
    thread.join(max(1.0, wait_s))
    if "answer" not in box:
        return {"ok": True, "app": app_id, "ready": False, "state": "starting",
                "detail": f"Still starting after {int(wait_s)} s. It goes on by itself: hub_app_status says when it answers."}
    answer = dict(box["answer"])
    if answer.get("ok"):
        for key in ("command", "log", "health"):        # what matters when it fails
            answer.pop(key, None)
    return answer


def _away(answer: dict[str, Any]) -> bool:
    """The call never got to the app: nobody listens there."""
    if answer.get("ok") or answer.get("transport") == "timeout":
        return False
    return answer.get("code") == "app_away" or (answer.get("status") is None and bool(_AWAY.search(str(answer.get("error") or ""))))


def _made(hub: Any, app_id: str, since: float, answer: dict[str, Any]) -> None:
    """Name the things this call created or changed, when its answer does not already give their address."""
    materials = hub.facet("materials")
    if materials is None or app_id not in materials.registry().declared:
        return
    if not materials.refresh(app_id).get("ok"):
        return
    mark = fm.iso(since - 1.0)
    rows = materials.rows("SELECT uri, title, type, created FROM things WHERE app=? AND updated>=? ORDER BY updated DESC LIMIT 5", (app_id, mark))
    said = json.dumps(answer.get("result"), ensure_ascii=False, default=str)
    rows = [r for r in rows if r["uri"] not in said]
    if rows and len(rows) < 5:                          # five at once is an import or a scan, not this call
        answer["things"] = [{"uri": r["uri"], "title": r["title"], "type": r["type"], **({"new": True} if (r["created"] or "") >= mark else {})}
                            for r in rows]


def _help(hub: Any, app_id: str, tool: str, answer: dict[str, Any]) -> None:
    """A refused call says how to make it right, so nobody has to ask for the definition and try again."""
    box = hub.facet("toolbox")
    if box is None:
        return
    code, status, error = str(answer.get("code") or ""), answer.get("status"), str(answer.get("error") or "")
    spec = box.spec(app_id, tool)
    if spec is None and status is not None and (code in ("unknown_tool", "tool_not_found") or status == 404 or "unknown tool" in error.lower()):
        if box.kept(app_id) is None:
            hub.app_tools(app_id)
            spec = box.spec(app_id, tool)
        if spec is None:
            close = box.similar(app_id, tool)
            if close:
                answer["similar"] = close
            return
    if spec is None:
        return
    if code == "reason_required":
        answer["expects"] = "reason: one sentence for the history of the app, next to arguments"
    elif code == "module_disabled" or "module_disabled" in error:
        row = box.kept(app_id) or {"tools": []}
        switch = next((t for t in row["tools"] if re.search(r"set_module|module_set", t["name"])), None)
        if switch is not None:
            answer["fix"] = {"tool": switch["name"], **{"args": brief(switch, budget=600)["args"]}}
    elif code in _BAD_ARGUMENTS or status in (400, 422):
        short = brief(spec, budget=2200)
        answer["expects"] = {k: short[k] for k in ("args", "types") if k in short}


def call(hub: Any, app_id: str, tool: str, arguments: Any, **context: Any) -> dict[str, Any]:
    """``hub.call_app`` for an agent. ``context`` is what it takes: caller, timeout, reason, agent, session."""
    app = hub.get(app_id) if hasattr(hub, "get") else None
    begun = time.time()
    answer = hub.call_app(app_id, tool, arguments, **context)
    if app is None:
        return answer
    app_id = app.id
    if _away(answer):
        if not getattr(app, "launchable", False):
            reason = getattr(app, "launch_reason", "")
            answer["error"] = f"{app.name} is stopped" + (f" and cannot be started from here: {reason}" if reason else "")
            return answer
        begun = time.time()
        started = start(hub, app_id, automatic=True)
        if not started.get("ok") or started.get("ready") is False:
            starting = bool(started.get("ok"))
            return {"ok": False, "app": app_id, "tool": tool, "status": None, "code": "app_starting" if starting else "app_stopped",
                    "error": f"{app.name} is still starting: call again in a moment" if starting else
                    f"{app.name} is stopped and did not start: {started.get('error') or 'unknown reason'}"}
        stalled = hub.facet("stalled_calls")
        if stalled is not None and hasattr(stalled, "retry"):
            try:
                stalled.retry(app=app_id)
            except Exception:  # noqa: BLE001 - a held call is let through by itself later
                logger.debug("could not let %s through", app_id, exc_info=True)
        answer = hub.call_app(app_id, tool, arguments, **context)
        answer["started"] = True
    try:
        if not answer.get("ok"):
            _help(hub, app_id, tool, answer)
        else:
            box = hub.facet("toolbox")
            spec = box.spec(app_id, tool) if box is not None else None
            if spec is None and box is not None and box.kept(app_id) is None:
                hub.app_tools(app_id)                  # the first use of this app: its catalogue is kept from now on
                spec = box.spec(app_id, tool)
            if spec is not None and not reads_only(spec) and isinstance(answer.get("result"), (dict, list)):
                _made(hub, app_id, begun, answer)
    except Exception:  # noqa: BLE001 - the call itself went through
        logger.debug("could not add to the answer of %s/%s", app_id, tool, exc_info=True)
    if answer.get("ok"):
        for key in ("status", "contract", "tool", "app"):       # the agent has just written them
            answer.pop(key, None)
    return answer


def pictures(value: Any, *, most: int = 4, room: int = 3_000_000) -> tuple[Any, list[dict[str, str]]]:
    """Take the images written as base64 out of an answer: ``(answer, [{data, mimeType}])``."""
    found: list[dict[str, str]] = []
    left = [room]

    def walk(node: Any, depth: int = 0) -> Any:
        if isinstance(node, str) and len(node) > 1500:
            text, mime = node, ""
            if node.startswith("data:image/") and ";base64," in node[:60]:
                head, _, text = node.partition(";base64,")
                mime = head[5:]
            else:
                mime = next((m for sign, m in _IMAGES.items() if node.startswith(sign)), "")
            if not mime or not re.fullmatch(r"[A-Za-z0-9+/=\s]+", text[:4000]):
                return node
            size = len(text) * 3 // 4
            if mime == "image/svg+xml" or len(found) >= most or len(text) > left[0]:
                return f"({mime}, {size // 1024} KB, left out)"
            try:
                base64.b64decode(text[:64] + "=" * (-len(text[:64]) % 4))
            except ValueError:
                return node
            left[0] -= len(text)
            found.append({"data": re.sub(r"\s+", "", text), "mimeType": mime})
            return f"(image {len(found)} below, {size // 1024} KB)"
        if depth > 8:
            return node
        if isinstance(node, dict):
            return {k: walk(v, depth + 1) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v, depth + 1) for v in node]
        return node

    return walk(value), found


__all__ = ["call", "lean", "pictures", "start"]
