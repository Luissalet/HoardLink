"""What the hub looks at around an agent's call to an app: that the arguments exist, and that «ok» means it was done.

Many apps ignore an argument they do not know. ``pantry_set {"item": "eggs", "quantity": 12}`` answers ok and leaves one egg,
because the argument is called ``qty``: the agent tells the person it is done and it is not. And some answer 200 with
``status: "failed"`` inside. Both are said here, once, for every app.

Only what an agent asks through ``hub_call_app`` and ``hub_call_many`` is looked at. The calls between apps, the rules and the
hub's own go straight to the app. When the catalogue of the app cannot be read, the call goes as it came.
"""

from __future__ import annotations

import difflib
import threading
import time
from typing import Any, Optional

#: The catalogue of an app is asked again after this long, and always before refusing something because of it.
KEEP_S = 300.0
#: Inside the arguments: send them as they are, unknown names too.
AS_IS = "_as_is"
#: Read by the hub or by the shared package before the app sees them.
_PASS = frozenset(("reason", "actor", "agent", "session", "space_id"))
_ALIKE = (
    {"qty", "quantity", "amount", "count", "units", "number"}, {"q", "query", "search", "text", "words", "question"},
    {"name", "title", "label", "subject"}, {"path", "file", "filename", "file_path", "paths", "source"},
    {"date", "when", "day", "due", "due_date", "deadline", "start", "at", "on"}, {"limit", "max", "max_results", "top_k", "k", "size", "count"},
    {"text", "content", "body", "markdown", "message", "note", "notes"}, {"id", "ref", "uri", "key"}, {"wait", "wait_s", "wait_seconds", "timeout_s"},
    {"category", "kind", "type", "group"}, {"place", "location", "where", "room"}, {"person", "who", "name", "contact"}, {"expires", "expiry", "expires_on", "best_before"},
)

_kept: dict[tuple[int, str], tuple[float, dict[str, dict[str, Any]]]] = {}
_lock = threading.Lock()


def _listing(hub: Any, app_id: str, *, fresh: bool = False) -> dict[str, dict[str, Any]]:
    """The tools of a running app by name; ``{}`` when they cannot be known."""
    key = (id(hub), app_id)
    with _lock:
        kept = _kept.get(key)
    if kept is not None and not fresh and time.monotonic() - kept[0] < KEEP_S:
        return kept[1]
    try:
        app = hub.get(app_id)
        if app is None or hub._listening(app) is False:          # a call must not wait for the catalogue of a stopped app
            return {}
        listing = hub.app_tools(app_id)
        rows = listing.get("tools") if isinstance(listing, dict) and listing.get("ok") else None
    except Exception:  # noqa: BLE001 - not knowing is not a reason to stop a call
        return {}
    tools = {str(t["name"]): t for t in rows or [] if isinstance(t, dict) and t.get("name")}
    if tools:
        with _lock:
            if len(_kept) > 400:
                _kept.clear()
            _kept[key] = (time.monotonic(), tools)
    return tools


def _schema(tool: dict[str, Any]) -> dict[str, Any]:
    for key in ("inputSchema", "input_schema", "parameters"):
        if isinstance(tool.get(key), dict):
            return tool[key]
    return {}


def _reads(tool: Optional[dict[str, Any]]) -> bool:
    return bool(((tool or {}).get("annotations") or {}).get("readOnlyHint"))


def _names(schema: dict[str, Any]) -> Optional[set[str]]:
    """The arguments a tool takes, or None when its schema does not close the list."""
    props = schema.get("properties")
    if not isinstance(props, dict) or not props or schema.get("additionalProperties") not in (None, False):
        return None
    if any(key in schema for key in ("patternProperties", "allOf", "anyOf", "oneOf", "$ref")):
        return None
    return {str(p) for p in props}


def nearest(name: str, known: set[str]) -> str:
    """The argument somebody meant by ``name``, or an empty string."""
    low = {k.lower(): k for k in known}
    want = name.lower()
    if want in low:
        return low[want]
    for k in low:
        if want.replace("_", "") == k.replace("_", "") or k in (f"{want}_id", f"{want}s", f"{want}_uri") or want in (f"{k}_id", f"{k}s", f"{k}_uri"):
            return low[k]
    close = difflib.get_close_matches(want, list(low), n=1, cutoff=0.75)
    if close:
        return low[close[0]]
    same = [k for group in _ALIKE if want in group for k in sorted(group & set(low))]
    return low[same[0]] if same else ""


def nearest_tools(name: str, known: Any) -> list[str]:
    """The tools somebody meant by ``name``: the ones with its words in any order, then the ones written almost the same."""
    def words(text: str) -> set[str]:
        return {w.rstrip("s") for w in text.lower().split("_") if w}
    want = words(name)
    marks = []
    for tool in known:
        has = words(tool)
        mark = len(want & has) / max(1, len(want | has)) + difflib.SequenceMatcher(None, name.lower(), tool.lower()).ratio() / 2
        if want & has and mark >= 0.5 or mark >= 0.42:
            marks.append((-mark, tool))
    return [tool for _, tool in sorted(marks)[:4]]


def before(hub: Any, app_id: str, tool: str, arguments: dict[str, Any]) -> tuple[Optional[dict[str, Any]], dict[str, Any], list[str]]:
    """``(refusal or None, arguments to send, things to say with the answer)``."""
    args = dict(arguments)
    if args.pop(AS_IS, False) or not args:
        return None, args, []

    def unknown(row: Optional[dict[str, Any]]) -> tuple[list[str], set[str]]:
        known = _names(_schema(row)) if row else None
        return ([] if known is None else [k for k in args if k not in known and k not in _PASS and not k.startswith("_")]), known or set()
    extra, known = unknown(_listing(hub, app_id).get(tool))
    row: Optional[dict[str, Any]] = None
    if extra:                                                      # the app may have learned it since we asked
        row = _listing(hub, app_id, fresh=True).get(tool)
        extra, known = unknown(row)
    if not extra or row is None:
        return None, args, []
    meant = {name: near for name in extra if (near := nearest(name, known - set(args)))}
    said = ", ".join(f"{name} ({meant[name]}?)" if name in meant else name for name in extra)
    if _reads(row):
        return None, args, [f"{tool} does not take {said}: ignored / no tiene ese argumento y no se ha usado."]
    needs = [str(k) for k in _schema(row).get("required") or [] if k not in args and k not in _PASS]
    return {"ok": False, "app": app_id, "tool": tool, "status": 400, "code": "unknown_arguments", "unknown": extra,
            **({"did_you_mean": meant} if meant else {}), **({"missing": needs} if needs else {}), "takes": sorted(known),
            "error": f"Nothing was done: {tool} does not take {said}. / No se ha hecho nada: la herramienta no tiene ese argumento.",
            "hint": f"Send it again with the right names. {AS_IS}: true inside arguments sends them as they are."}, args, []


def after(hub: Any, app_id: str, tool: str, answer: Any, notes: list[str]) -> Any:
    """The answer, with ``ok`` false when what the app did went wrong although it answered, and the near names of a tool that is not there."""
    if not isinstance(answer, dict):
        return answer
    if answer.get("ok") is False and "did_you_mean" not in answer and (tools := _listing(hub, app_id)) and tool not in tools:
        near = nearest_tools(tool, tools)
        answer = {**answer, "code": "unknown_tool", **({"did_you_mean": near} if near else {})}
    inner = answer.get("result")
    if answer.get("ok") and isinstance(inner, dict):
        wrong = inner.get("ok") is False
        if not wrong and str(inner.get("status") or "").lower() in ("failed", "error", "rejected") and (inner.get("error") or inner.get("code")):
            row = _listing(hub, app_id).get(tool)
            wrong = row is not None and not _reads(row)            # asking for a job that failed is not a failure
        if wrong:
            why = inner.get("error") or inner.get("message") or inner.get("code") or inner.get("status") or "the app could not do it"
            answer = {**answer, "ok": False, "error": str(why)[:400], **({"code": inner["code"]} if isinstance(inner.get("code"), str) else {})}
    return {**answer, "notes": notes} if notes else answer
