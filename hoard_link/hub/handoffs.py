"""Discover the family operations that can receive an item selection."""

from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote

from .core import hosted_module
from .facets import Facet, deny_anonymous
from .open_uri import parse_uri

ROUTE = "/api/family/handoffs"
TOOL = "hub_handoff_actions"

REF_SCHEMA = {
    "type": "object",
    "properties": {"uri": {"type": "string"}, "locator": {"type": "string"}, "revision": {"type": "string"}},
    "required": ["uri"],
}


def _types(selection):
    kinds = []
    for ref in selection:
        app, body, _ = parse_uri(ref.get("uri") if isinstance(ref, dict) else None)
        kind = unquote(body.split("/", 2)[1]).casefold()
        kinds.append({kind, f"{app}/{kind}"})
    return kinds


class HandoffsFacet(Facet):
    id = "handoffs"

    def actions(self, args):
        selection = args.get("selection")
        if not isinstance(selection, list) or not selection:
            return {"ok": False, "status": 400, "error": "selection must contain family references"}
        try:
            kinds = _types(selection)
        except ValueError as exc:
            return {"ok": False, "status": 400, "error": str(exc)}
        by_host = {}
        for app in self.hub.apps:
            declarations = app.family.get("handoffs")
            if not isinstance(declarations, list):
                continue
            hosted = hosted_module(app)
            host = self.hub.get(hosted[0]) if hosted else app
            for entry in declarations:
                if not isinstance(entry, dict) or entry.get("v") != 1:
                    continue
                tool, accepts, result = entry.get("tool"), entry.get("accepts"), entry.get("result_kind")
                if not (isinstance(tool, str) and tool and isinstance(result, str) and result and isinstance(accepts, list)):
                    continue
                allowed = {value.casefold() for value in accepts if isinstance(value, str)}
                if not all(allowed & kind for kind in kinds):
                    continue
                action = {"app": app.id, "app_name": app.name, "tool": tool, "v": 1,
                          "accepts": accepts, "result_kind": result}
                if isinstance(entry.get("label"), dict):
                    action["label"] = {lang: entry["label"][lang] for lang in ("es", "en")
                                       if isinstance(entry["label"].get(lang), str)}
                if host and host is not app:
                    action["host"] = host.id
                by_host.setdefault(host.id if host else "", []).append(action)
        if not by_host:
            return {"ok": True, "actions": [], "unavailable": []}

        def verify(host):
            catalog = self.hub.app_tools(host) if host else {}
            tools = {item["name"]: item for item in catalog.get("tools", []) if isinstance(item, dict) and "name" in item}
            found, unavailable = [], []
            for action in by_host[host]:
                tool = tools.get(action["tool"])
                if tool and isinstance(tool.get("inputSchema"), dict):
                    found.append({**action, "title": tool.get("title") or ""})
                else:
                    unavailable.append({**action, "reason": "catalogue_unavailable" if not catalog.get("ok") else "tool_missing"})
            return found, unavailable

        actions, unavailable = [], []
        with ThreadPoolExecutor(max_workers=min(6, len(by_host))) as pool:
            for found, missing in pool.map(verify, by_host):
                actions.extend(found)
                unavailable.extend(missing)
        return {"ok": True, "actions": actions, "unavailable": unavailable}

    def get(self, req):
        if req.path == ROUTE:
            return deny_anonymous(req) or self.actions({"selection": [
                {"uri": uri} for uri in req.query.get("uri", [])
            ]})
        return None

    @classmethod
    def tools(cls):
        return [{
            "name": TOOL,
            "description": "Find the receiving apps and tools that accept every selected family reference.",
            "inputSchema": {"type": "object", "properties": {
                "selection": {"type": "array", "items": REF_SCHEMA},
                "scope": {"type": "object"}, "project": REF_SCHEMA,
            }, "required": ["selection"]},
            "annotations": {"readOnlyHint": True},
        }]

    def handlers(self):
        return {TOOL: self.actions}
