"""What a rule or a job *does*: a small list of actions, run in order.

Action shapes (JSON objects, ``kind`` picks one):

* ``{"kind": "tool", "app": "hypatia", "tool": "cards_suggest", "args": {...}}``
  — call a tool of an app through the family contract (``family.call_app``);
* ``{"kind": "hub", "tool": "hub_backup_run", "args": {...}}`` — one of the
  hub's own tools;
* ``{"kind": "event", "type": "digest.wanted", "data": {...}}`` — emit an event;
* ``{"kind": "start_app" | "stop_app" | "restart_app", "app": "funes"}``;
* ``{"kind": "profile_start" | "profile_stop", "name": "video"}``;
* ``{"kind": "brain", "key": ..., "entity": {...}, "note": {...}, "links": [...]}`` — create or update an entity
  or a note in Faustus's Brain and link it (``brainbus.py`` has the template and the queue).

A ``tool`` action whose app is not installed (or a ``hub`` action naming a tool this hub does not have) is
recorded as ``{ok: True, skipped: True, reason}``: a recommended rule for an app the person does not have
must not turn into an error on every event.

Any string inside ``args`` / ``data`` may carry ``${path}`` placeholders
filled from the run's context: ``${event.type}``, ``${event.source}``,
``${event.data.session_id}``, ``${now}`` (epoch seconds), ``${today}``
(``YYYY-MM-DD``), ``${rule.id}`` / ``${job.id}``. A string that is exactly
one placeholder keeps the value's type (an object stays an object); a
missing path becomes ``""``. That is the whole templating language, on
purpose: a rule is a reflex, not a program — anything smarter belongs in
the assistant, which can be the target of a rule too.
"""

from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any, Optional

from . import contract as family
from .isolation import passive_error

_PLACEHOLDER = re.compile(r"\$\{([a-zA-Z0-9_.\-]+)\}")
KINDS = ("tool", "hub", "event", "start_app", "stop_app", "restart_app", "profile_start", "profile_stop", "brain")


def _lookup(ctx: dict[str, Any], path: str) -> Any:
    cur: Any = ctx
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def render(value: Any, ctx: dict[str, Any]) -> Any:
    if isinstance(value, str):
        whole = _PLACEHOLDER.fullmatch(value.strip())
        if whole:
            found = _lookup(ctx, whole.group(1))
            return "" if found is None else found
        return _PLACEHOLDER.sub(lambda m: _to_text(_lookup(ctx, m.group(1))), value)
    if isinstance(value, dict):
        return {k: render(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, ctx) for v in value]
    return value


def _to_text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, (dict, list)):
        import json
        return json.dumps(v, ensure_ascii=False, default=str)
    return str(v)


def base_context(**extra: Any) -> dict[str, Any]:
    now = time.time()
    return {"now": int(now), "today": datetime.fromtimestamp(now).strftime("%Y-%m-%d"),
            "time": datetime.fromtimestamp(now).strftime("%H:%M"), **extra}


def validate(actions: Any) -> list[str]:
    """Problems with a list of actions (empty list = fine)."""
    problems: list[str] = []
    if not isinstance(actions, list) or not actions:
        return ["'then' must be a non-empty list of actions"]
    for i, a in enumerate(actions):
        if not isinstance(a, dict):
            problems.append(f"action {i}: not an object"); continue
        kind = str(a.get("kind") or "")
        if kind not in KINDS:
            problems.append(f"action {i}: unknown kind {kind!r} (one of {', '.join(KINDS)})"); continue
        if kind == "tool" and not (a.get("app") and a.get("tool")):
            problems.append(f"action {i}: 'tool' needs app and tool")
        if kind == "hub" and not a.get("tool"):
            problems.append(f"action {i}: 'hub' needs tool")
        if kind == "event" and not a.get("type"):
            problems.append(f"action {i}: 'event' needs type")
        if kind in ("start_app", "stop_app", "restart_app") and not a.get("app"):
            problems.append(f"action {i}: '{kind}' needs app")
        if kind in ("profile_start", "profile_stop") and not a.get("name"):
            problems.append(f"action {i}: '{kind}' needs name")
        if kind == "brain":
            from .brainbus import validate_action
            problems += [f"action {i}: {p}" for p in validate_action(a)]
        if "args" in a and not isinstance(a["args"], dict):
            problems.append(f"action {i}: args must be an object")
    return problems


def run_one(hub: Any, action: dict[str, Any], ctx: dict[str, Any], *, caller: str = "hub",
            timeout: float = 120.0) -> dict[str, Any]:
    """Run a single action. Never raises; the result says what happened."""
    if getattr(getattr(hub, "config", None), "isolated", False):
        return {"kind": action.get("kind"), **passive_error()}
    from . import tools as hub_tools  # late: tools imports core imports this module's siblings
    kind = str(action.get("kind") or "")
    t0 = time.monotonic()
    try:
        automatic = caller.startswith(("rule:", "job:"))
        if automatic and callable(getattr(hub, "automation_blocked", None)):
            target = render(action.get("app") or (action.get("args") or {}).get("app") or "", ctx)
            if kind == "hub" and action.get("tool") in ("hub_faustus_start", "hub_faustus_stop"):
                target = "faustus"
            if kind == "hub" and action.get("tool") == "hub_service_start":
                target = "service:" + str(render((action.get("args") or {}).get("id") or "", ctx))
            if target and hub.automation_blocked(str(target)):
                return {"kind": kind, "ok": True, "skipped": True, "app": target,
                        "reason": "manually stopped; waiting for an explicit start"}
            if hub._stopping_all.is_set():
                return {"kind": kind, "ok": True, "skipped": True, "reason": "stop all is in progress"}
        if kind == "tool":
            app = hub.get(str(action.get("app") or ""))
            if app is None:
                # the target app is not installed here: nothing to do, and not an error to shout about
                return {"kind": kind, "ok": True, "skipped": True, "app": action.get("app"), "tool": action.get("tool"),
                        "reason": f"app not installed: {action.get('app')}"}
            args = render(action.get("args") or {}, ctx)
            stalled = hub.facet("stalled_calls") if callable(getattr(hub, "facet", None)) else None
            where = hub.reachable(app) if stalled is not None and callable(getattr(hub, "reachable", None)) else app
            held = stalled.admit(where, str(action.get("tool")), args, caller) if stalled is not None else None
            if held is not None:
                return {"kind": kind, "ok": True, "skipped": True, "app": app.id, "tool": action.get("tool"),
                        "reason": held["error"], "retry_at": held["retry_at"]}
            res = family.call_app(where, str(action.get("tool")), args, timeout=timeout, caller=caller)
            if stalled is not None:
                stalled.record(where, str(action.get("tool")), args, caller, res)
            return {"kind": kind, "app": app.id, "tool": action.get("tool"), **{k: v for k, v in res.items() if k != "app"}}
        if kind == "hub":
            args = render(action.get("args") or {}, ctx)
            if automatic and isinstance(args, dict):
                args = {**args, "_automatic": True}
            res = hub_tools.call(hub, str(action.get("tool")), args if isinstance(args, dict) else {})
            if isinstance(res, dict) and res.get("ok") is False and str(res.get("error") or "").startswith("unknown tool:"):
                return {"kind": kind, "tool": action.get("tool"), "ok": True, "skipped": True,
                        "reason": f"tool not available: {action.get('tool')}"}
            ok = not (isinstance(res, dict) and res.get("ok") is False)
            return {"kind": kind, "tool": action.get("tool"), "ok": ok, "result": res}
        if kind == "event":
            data = render(action.get("data") or {}, ctx)
            if not isinstance(data, dict):
                data = {"value": data}
            via = ctx.get("rule", {}).get("id") if isinstance(ctx.get("rule"), dict) else None
            if via:
                data = {**data, "_via_rule": via, **({"_via": list(ctx["via"])} if ctx.get("via") else {})}
            ev = hub.events.emit(str(action.get("type")), data, source=str(action.get("source") or "hub"))
            return {"kind": kind, "ok": True, "event_id": ev["id"], "type": ev["type"]}
        if kind == "brain":
            # the facet renders the template itself (it has fallbacks and lists) and queues the write on disk
            facet = hub.facet("brain") if callable(getattr(hub, "facet", None)) else None
            if facet is None:
                return {"kind": kind, "ok": True, "skipped": True, "reason": "the brain facet is not loaded"}
            return {"kind": kind, **facet.submit(action, ctx)}
        if kind in ("start_app", "stop_app", "restart_app"):
            fn = {"start_app": hub.start, "stop_app": hub.stop, "restart_app": hub.restart}[kind]
            kwargs = {"automatic": True} if automatic and kind != "stop_app" else {}
            if kind == "stop_app":
                kwargs = {"by": "agent"}          # a rule is automation: the app stays remembered as running
            res = fn(str(render(action.get("app") or "", ctx)), **kwargs)
            return {"kind": kind, "app": action.get("app"), "ok": bool(res.get("ok")), "result": res}
        if kind in ("profile_start", "profile_stop"):
            fn = hub.profile_start if kind == "profile_start" else hub.profile_stop
            kwargs = {"automatic": True} if automatic and kind == "profile_start" else {}
            if kind == "profile_stop":
                kwargs = {"by": "agent"}
            res = fn(str(render(action.get("name") or "", ctx)), **kwargs)
            return {"kind": kind, "name": action.get("name"), "ok": bool(res.get("ok")), "result": res}
        return {"kind": kind, "ok": False, "error": f"unknown action kind: {kind}"}
    except Exception as exc:  # noqa: BLE001
        return {"kind": kind, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        pass


def run_all(hub: Any, actions: list[dict[str, Any]], ctx: dict[str, Any], *, caller: str = "hub",
            stop_on_error: bool = False, timeout: float = 120.0) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, action in enumerate(actions):
        t0 = time.monotonic()
        res = run_one(hub, action, ctx, caller=caller, timeout=timeout)
        res.setdefault("ms", int((time.monotonic() - t0) * 1000))
        res["index"] = i
        # Later actions can use earlier results: ${results.0.result.id}
        ctx.setdefault("results", []).append(res)
        out.append(res)
        if stop_on_error and not res.get("ok"):
            break
    return out


def compact_results(results: list[dict[str, Any]], max_chars: int = 400) -> list[dict[str, Any]]:
    """The results, trimmed for an event payload or a history line."""
    import json
    out = []
    for r in results:
        item = {k: r.get(k) for k in ("index", "kind", "app", "tool", "name", "type", "ok", "ms", "error", "event_id", "skipped", "reason") if k in r}
        if "result" in r:
            text = json.dumps(r["result"], ensure_ascii=False, default=str)
            item["result"] = text if len(text) <= max_chars else text[:max_chars] + "…"
        out.append(item)
    return out


def describe(action: dict[str, Any]) -> str:
    kind = action.get("kind")
    if kind == "tool":
        return f"{action.get('app')}.{action.get('tool')}"
    if kind == "hub":
        return f"hub.{action.get('tool')}"
    if kind == "event":
        return f"emit {action.get('type')}"
    if kind in ("start_app", "stop_app", "restart_app"):
        return f"{kind} {action.get('app')}"
    if kind in ("profile_start", "profile_stop"):
        return f"{kind} {action.get('name')}"
    if kind == "brain":
        target = (action.get("entity") or {}).get("name") or (action.get("note") or {}).get("title") or ""
        return f"brain {target}".strip()
    return str(kind)


def new_id(prefix: str, existing: Optional[set[str]] = None) -> str:
    import secrets
    while True:
        cand = f"{prefix}-{secrets.token_hex(3)}"
        if not existing or cand not in existing:
            return cand
