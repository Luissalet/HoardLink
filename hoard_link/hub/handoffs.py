"""Discover the family operations that can receive an item selection."""

from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, unquote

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


def _composer(tool, defaults):
    schema = tool["inputSchema"].get("properties", {}).get("payload")
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return None
    fields = []
    required = schema.get("required", [])
    for name, spec in schema.get("properties", {}).items():
        if name in defaults:
            continue
        kind = spec.get("type") if isinstance(spec, dict) else None
        if kind not in ("string", "integer", "number", "boolean"):
            if name in required:
                return None
            continue
        fields.append({"name": name, "required": name in required,
                       **{key: spec[key] for key in ("type", "title", "format", "enum", "default") if key in spec}})
    return {"fields": fields, "defaults": defaults}


class HandoffsFacet(Facet):
    id = "handoffs"
    ui_scripts = ("handoffs.js",)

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
                defaults = entry.get("search_payload")
                by_host.setdefault(host.id if host else "", []).append((action, defaults if isinstance(defaults, dict) else {}))
        if not by_host:
            return {"ok": True, "actions": [], "unavailable": []}

        def verify(host):
            catalog = self.hub.app_tools(host) if host else {}
            tools = {item["name"]: item for item in catalog.get("tools", []) if isinstance(item, dict) and "name" in item}
            found, unavailable = [], []
            for action, defaults in by_host[host]:
                tool = tools.get(action["tool"])
                if tool and isinstance(tool.get("inputSchema"), dict):
                    published = {**action, "title": tool.get("title") or ""}
                    composer = _composer(tool, defaults)
                    if composer is not None:
                        published["composer"] = composer
                    found.append(published)
                else:
                    unavailable.append({**action, "reason": "catalogue_unavailable" if not catalog.get("ok") else "tool_missing"})
            return found, unavailable

        actions, unavailable = [], []
        with ThreadPoolExecutor(max_workers=min(6, len(by_host))) as pool:
            for found, missing in pool.map(verify, by_host):
                actions.extend(found)
                unavailable.extend(missing)
        return {"ok": True, "actions": actions, "unavailable": unavailable}

    def projects(self, _args):
        from .search import _unwrap

        answer = self.hub.call_app("atlas", "atlas_projects", {"state": "active"}, timeout=3.0)
        body = _unwrap(answer.get("result")) if answer.get("ok") else None
        if not isinstance(body, dict) or not isinstance(body.get("projects"), list):
            return {"ok": False, "status": 503, "error": "shared projects are unavailable"}
        projects = []
        for row in body["projects"]:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            key = str(row["id"])
            ref = {"uri": f"hoard://atlas/project/{quote(key, safe='')}"}
            if row.get("revision") is not None:
                ref["revision"] = str(row["revision"])
            projects.append({"id": key, "name": row.get("name") or key, "sphere": row.get("sphere"), "ref": ref})
        return {"ok": True, "projects": projects}

    def get(self, req):
        if req.path == ROUTE:
            denied = deny_anonymous(req)
            if denied:
                return denied
            if req.q_bool("projects"):
                return self.projects({})
            return self.actions({"selection": [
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
        }, {
            "name": "hub_handoff_projects",
            "description": "List active shared projects with the family references accepted by deliveries.",
            "inputSchema": {"type": "object"},
            "annotations": {"readOnlyHint": True},
        }]

    def handlers(self):
        return {TOOL: self.actions, "hub_handoff_projects": self.projects}
