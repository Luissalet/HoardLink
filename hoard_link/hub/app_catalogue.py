"""What an app offers, in the size an agent can read: names, a search inside the app, or definitions in short.
Workers with a declared app scope see only their tools."""

import json
from typing import Any

from .toolbox import brief, normal, signature

NAME = "hub_app_tools"
SCOPE_ENV = "HOARD_WORKER_APP_SCOPE"
SCOPE_HEADER = "X-Hoard-Worker-App-Scope"
_SCOPE_ARG = "_worker_app_scope"
_INSTRUCTIONS_PREVIEW_CHARS = 512
_LIST = 80            # tools listed at once; the rest is reached with ``query``
_SUMMARY = 200
_FULL_ONE = 12        # definitions in one answer


def _parse_scope(value: str) -> dict:
    try:
        scope = json.loads(value)
    except ValueError:
        return {}
    return scope if isinstance(scope, dict) else {}


def app_scope_header(scope: str, app: Any) -> str:
    declared = _parse_scope(scope)
    return json.dumps({app: declared[app]} if isinstance(app, str) and app in declared else {},
                      separators=(",", ":"))


def request_arguments(arguments: dict, scope_header: str | None) -> dict:
    """Keep runtime scope separate from model arguments."""
    args = {key: value for key, value in arguments.items() if key != _SCOPE_ARG}
    if scope_header is not None:
        args[_SCOPE_ARG] = _parse_scope(scope_header)
    return args


def _summary(spec: dict) -> dict:
    lines = str(spec.get("description") or "").strip().splitlines()
    schema = spec.get("inputSchema")
    required = schema.get("required") if isinstance(schema, dict) else None
    return {
        "name": spec["name"],
        "description": lines[0][:160].rstrip() if lines else "",
        "required": [name for name in required if isinstance(name, str)] if isinstance(required, list) else [],
    }


def _reading(hub: Any, app: str) -> dict:
    """The catalogue of an app: asked now; the one kept when it is stopped; and if there is none, the app is started."""
    catalogue = hub.app_tools(app)
    if catalogue.get("ok") or catalogue.get("transport") != "connection_failed":
        return catalogue
    facet = getattr(hub, "facet", None)
    box = facet("toolbox") if callable(facet) else None
    found = hub.get(app) if box is not None else None
    if found is None:
        return catalogue
    kept = box.kept(found.id)
    if kept is not None:
        return {"ok": True, "app": found.id, "contract": "shared", "tools": kept["tools"], "instructions": kept["instructions"], "stopped": True}
    from .agent_call import start
    if not getattr(found, "launchable", False) or not start(hub, found.id, automatic=True).get("ok"):
        return {**catalogue, "error": f"{found.name} is stopped" + (f": {found.launch_reason}" if getattr(found, "launch_reason", "") else ""),
                "fix": f"hub_start_app {found.id}"}
    return hub.app_tools(app)


def _instructions(text: Any, args: dict) -> dict:
    text = text if isinstance(text, str) else ""
    if args.get("include_instructions") is True or len(text) <= _INSTRUCTIONS_PREVIEW_CHARS:
        return {"instructions": text} if text else {}
    cut = text[:_INSTRUCTIONS_PREVIEW_CHARS]
    end = max(cut.rfind(". "), cut.rfind("\n"))
    return {"instructions": cut[:end + 1].rstrip() if end > 200 else cut, "instructions_truncated": True}


def _for_agent(hub: Any, args: dict, catalogue: dict) -> dict:
    """The answer to an agent without a scope: small unless it asks for ``full``."""
    specs = [normal(s) for s in catalogue["tools"] if isinstance(s, dict) and isinstance(s.get("name"), str)]
    by_name = {s["name"]: s for s in specs}
    head = {"ok": True, "app": catalogue["app"], **({"stopped": True} if catalogue.get("stopped") else {})}
    wanted = [args["tool"]] if args.get("tool") else [t for t in args.get("tools") or [] if isinstance(t, str)][:_FULL_ONE]
    facet = getattr(hub, "facet", None)
    box = facet("toolbox") if callable(facet) else None
    if wanted:
        missing = [t for t in wanted if t not in by_name]
        if missing:
            close = {t: box.similar(catalogue["app"], t) for t in missing} if box is not None else {}
            return {"ok": False, "code": "unknown_app_tool", "missing": missing, "similar": {k: v for k, v in close.items() if v},
                    "error": "Tool absent from the app catalogue. / La herramienta no figura en el catálogo."}
        if args.get("full") is True:
            shown = [by_name[t] for t in wanted]
        else:
            shown = [brief(by_name[t], budget=6000 if len(wanted) == 1 else 2600) for t in wanted]
        more = _instructions(catalogue.get("instructions"), args) if args.get("include_instructions") is True else {}
        return {**head, **more, **(shown[0] if len(shown) == 1 and args.get("full") is not True else {"tools": shown})}
    if args.get("query") and box is not None:
        found = box.find(str(args["query"]), app=catalogue["app"], limit=int(args.get("limit") or 12))
        return {**head, "tools": [{k: v for k, v in r.items() if k != "app"} for r in found.get("tools") or []], "total": len(specs),
                **({"note": found["note"]} if found.get("note") else {})}
    said = _instructions(catalogue.get("instructions"), args)
    skip = max(0, int(args.get("offset") or 0))
    if args.get("summary") is True:
        rows = [_summary(s) for s in specs[skip:skip + int(args.get("limit") or _SUMMARY)]]
    else:
        rows = [f"{s['name']}({signature(s, limit=5)}) · {_summary(s)['description'][:90]}" for s in specs[skip:skip + int(args.get("limit") or _LIST)]]
    left = len(specs) - skip - len(rows)
    return {**head, **said, "tools": rows, "total": len(specs),
            **({"more": left, "next": "query: a sentence, to search inside the app; offset to go on"} if left > 0 else {})}


def list_tools(hub: Any, args: dict) -> dict:
    app = str(args.get("app") or "")
    tool = args.get("tool")
    if tool is not None and (not isinstance(tool, str) or not tool.strip()):
        return {"ok": False, "code": "invalid_app_tool",
                "error": "Use an exact tool ID. / Indica un identificador exacto."}

    scoped = _SCOPE_ARG in args
    allowed = None
    if scoped:
        scope = args[_SCOPE_ARG]
        allowed = scope.get(app) if isinstance(scope, dict) else None
        if not isinstance(allowed, list) or not allowed:
            return {"ok": False, "code": "worker_app_not_allowed",
                    "error": "App outside the worker scope. / Aplicación fuera del ámbito del trabajador."}
        if tool is not None and tool not in allowed:
            return {"ok": False, "code": "worker_app_tool_not_allowed",
                    "error": "Tool outside the worker scope. / Herramienta fuera del ámbito del trabajador."}

    catalogue = hub.app_tools(app) if scoped else _reading(hub, app)
    if not catalogue.get("ok"):
        return catalogue
    if not scoped:
        if args.get("full") is True and tool is None and not args.get("tools") and not args.get("query"):
            return catalogue
        return _for_agent(hub, args, catalogue)

    specs = [
        spec for spec in catalogue["tools"]
        if isinstance(spec, dict) and isinstance(spec.get("name"), str)
        and (allowed is None or spec["name"] in allowed)
        and (tool is None or spec["name"] == tool)
    ]
    if tool is not None and not specs:
        return {"ok": False, "code": "unknown_app_tool",
                "error": "Tool absent from the app catalogue. / La herramienta no figura en el catálogo."}
    entries = [_summary(spec) for spec in specs] if tool is None else specs[:1]
    instructions = catalogue.get("instructions", "")
    result = {
        "ok": True, "app": catalogue["app"], "contract": catalogue["contract"],
        "instructions": instructions, "tools": entries,
    }
    if scoped and args.get("include_instructions") is not True:
        preview = instructions[:_INSTRUCTIONS_PREVIEW_CHARS] if isinstance(instructions, str) else ""
        result["instructions"] = preview
        if preview != instructions:
            result["instructions_truncated"] = True
    return result
