"""Forward the Dojo's agent tools through the active installation link."""

import json
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .. import where
from .config import AGENT_ID_RE

OPERATIONS = {
    "list": ("GET", ""),
    "attempt": ("GET", "/attempts/{attempt_id}"),
    "compare": ("POST", "/compare"),
    "exam_create": ("POST", "/exams"),
    "exam_key": ("GET", "/exams/{exam_id}/key"),
    "exam_import": ("POST", "/benchmarks"),
    "launch": ("POST", "/attempts"),
    "stop": ("POST", "/attempts/{attempt_id}/stop"),
    "mark": ("POST", "/marks"),
    "attempt_import": ("POST", "/history/attempts"),
    "mark_import": ("POST", "/history/marks"),
    "round_import": ("POST", "/history/rounds"),
    "teach": ("POST", "/lessons"),
    "grade_propose": ("POST", "/proposals"),
    "undo": ("POST", "/undo"),
}

TOOL = {
    "name": "hub_dojo",
    "description": "Use Dojo as a teacher for exams, attempts, marks and lessons. Keywords: examen, nota.\n"
                   "Manage exam keys, launch and compare attempts, import rounds, and undo changes.",
    "inputSchema": {"type": "object", "properties": {
        "operation": {"type": "string", "enum": list(OPERATIONS)},
        "arguments": {"type": "object", "description": "Arguments of the matching dojo_<operation> tool."},
    }, "required": ["operation"], "additionalProperties": False},
}


READ_OPERATIONS = {
    **{name: OPERATIONS[name] for name in ("list", "attempt", "compare", "exam_key")},
    "summary": ("GET", "/summary"),
}

READ_TOOL = {
    "name": "hub_dojo_read",
    "description": "Read Dojo exams, attempts, comparisons, keys or the exam count. Keywords: Dojo, examen, notas.",
    "annotations": {"readOnlyHint": True},
    "inputSchema": {"type": "object", "properties": {
        "operation": {"type": "string", "enum": list(READ_OPERATIONS)},
        "arguments": TOOL["inputSchema"]["properties"]["arguments"],
    }, "required": ["operation"], "additionalProperties": False},
}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _url(hub):
    placement = hub.placement.state()
    if (placement.get("job") or {}).get("running"):
        return ""
    if placement.get("location") == "sparks":
        return (placement.get("urls") or {}).get("faustus", "").rstrip("/")
    return where.reachable(hub.config.faustus_urls)


def call(hub, args, agent):
    return _call(hub, args, agent, OPERATIONS)


def read(hub, args, agent, *, base=None, timeout=45):
    operation = args.get("operation")
    if not isinstance(operation, str) or operation not in READ_OPERATIONS:
        return {"ok": False, "code": "dojo_read_only",
                "error": "Select a Dojo read operation / Elige una operación de lectura del Dojo"}
    return _call(hub, args, agent, READ_OPERATIONS, base=base, timeout=timeout)


def _call(hub, args, agent, operations, *, base=None, timeout=45):
    if (not AGENT_ID_RE.fullmatch(agent) or agent in ("hub", "ui", "system", "studio", hub.config.person_profile["id"])):
        return {"ok": False, "error": "Set your own agent identity / Indica tu propio id de agente"}
    operation = str(args.get("operation") or "")
    arguments = args.get("arguments", {})
    if operation not in operations or not isinstance(arguments, dict):
        return {"ok": False, "error": "Invalid Dojo operation or arguments"}
    method, path = operations[operation]
    field = path.partition("{")[2].partition("}")[0]
    if field:
        ident = arguments.get(field)
        if not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9]{32}", ident):
            return {"ok": False, "error": f"An {field.removesuffix('_id')} id is required"}
        path = path.format(**{field: ident})
        arguments = {name: value for name, value in arguments.items() if name != field}
    base = _url(hub) if base is None else base
    address = urlsplit(base)
    if address.scheme != "https" and (address.scheme != "http" or address.hostname not in ("127.0.0.1", "localhost", "::1")):
        return {"ok": False, "error": "The active Dojo address is unavailable or needs HTTPS"}
    request = Request(base + "/api/dojo" + path, method=method, headers={
        "Authorization": "Bearer " + hub.token, "X-Agent-Id": agent,
        "Accept": "application/json", "Content-Type": "application/json",
    }, data=json.dumps(arguments).encode() if method == "POST" and arguments else None)
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as exc:
        with exc:
            try:
                detail = json.load(exc).get("detail", exc.reason)
            except (ValueError, AttributeError):
                detail = exc.reason
        return {"ok": False, "status": exc.code, "error": detail}
    except (OSError, ValueError):
        return {"ok": False, "error": "The active Dojo did not return a response"}
