"""Named HTTP entry points for the Hub's existing agent tool contract."""

from . import agora_worker_credentials, tools
from .link_check import TOOL_NAME as LINK_CHECK_TOOL
from .order_receipts import CALL, CONTEXT

PREFIX = "/api/agent/tools/"

# These order conflicts are part of the agent HTTP contract.
_ORDER_CONFLICTS = (
    "kept_reference_comparison",
    "piece_title_in_open_gate",
    "piece_title_locked",
    "piece_undisclosed_reference_defect",
    "reference_defect_closed",
    "reference_defect_missing",
    "reference_defect_required",
    "reference_defect_wrong_piece",
    "reference_replaced",
)


def describe(path, hub=None):
    """The catalogue entry for the named route; with ``hub``, an app tool named with its app's prefix
    (``darwin_find``) answers too, as a short entry that says which app runs it."""
    name = path.removeprefix(PREFIX)
    tool = next((tool for tool in tools.all_tools() if tool["name"] == name), None)
    if tool is None and hub is not None and (owner := tools.owner_app(hub, name)):
        tool = {"name": name, "app": owner, "routed": "hub_call_app",
                "description": f"Tool of the {owner} app; the hub sends it there as hub_call_app would. "
                               f"hub_app_tools with app={owner} shows its schema."}
    return tool


def capture(hub, context, app, tool, arguments, invoke):
    facet = hub.facet("order_receipts") if context is not None else None
    if facet is None:
        return invoke(), {}
    try:
        scope = facet.context(context, app)
    except ValueError as exc:
        return {"ok": False, "status": 400, "error": str(exc)}, {}
    return facet.capture(scope, app, tool, arguments, invoke)


def invoke(hub, name, arguments, *, worker=None, **identity):
    if worker is None:
        return _invoke(hub, name, arguments, worker=None, **identity)
    scope = agora_worker_credentials.current_worker.set(worker)
    try:
        return _invoke(hub, name, arguments, worker=worker, **identity)
    finally:
        agora_worker_credentials.current_worker.reset(scope)


def _invoke(hub, name, arguments, *, worker, **identity):
    context = arguments.get(CONTEXT)
    if worker is not None:
        try:
            context = worker.bind_context(context)
        except agora_worker_credentials.ScopeError as exc:
            return {"ok": False, "tool": name, "result": {"ok": False, "status": 403, "error": str(exc)}}, 403
    meta = {}
    if context is not None and name not in (CALL, LINK_CHECK_TOOL):
        arguments = {key: value for key, value in arguments.items() if key != CONTEXT}
        native = name == "hub_call_app" and isinstance(arguments.get("arguments", {}), dict)
        app = str(arguments.get("app") or "") if native else ""
        tool = str(arguments.get("tool") or "") if native else name
        saved = arguments.get("arguments", {}) if native else arguments
        result, meta = capture(hub, context, app, tool, saved, lambda: tools.call(hub, name, arguments, **identity))
    else:
        result = tools.call(hub, name, {key: value for key, value in arguments.items() if key != CONTEXT}, **identity)
    ok = not (isinstance(result, dict) and result.get("ok") is False)
    if ok:
        status = 200
    elif name == "hub_lifecycle" and result.get("status") in (403, 409):
        status = result["status"]
    elif worker is not None and result.get("status") == 403:
        status = 403
    elif result.get("code") == "worker_name_in_use" or (
        result.get("status") == 409 and (result.get("error_code") or result.get("code")) in _ORDER_CONFLICTS
    ):
        status = 409
    else:
        status = 400
    return {"ok": ok, "tool": name, "result": result, **meta}, status
