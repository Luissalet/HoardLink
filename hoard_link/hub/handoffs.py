"""«Enviar a…»: which apps can receive an item, and what each one needs to be told (facet ``handoffs``).

``GET /api/family/handoffs?uri=hoard://…`` answers, for the Hub's page, the receivers the apps declare in
``x-family.handoffs`` that take that kind of item (the same matching as ``hub_handoff_actions``,
:func:`open_uri.handoff_actions`), each checked against the receiver's live catalogue:

* ``actions``: ready receivers, with ``composer``: the fields of the tool's ``payload`` the person fills in
  (:func:`compose`), already filled with what the item says of itself;
* ``unavailable``: the ones that cannot take it now, with ``reason``: ``stopped`` (``launchable`` when the Hub can
  start it), ``catalogue_unavailable`` or ``tool_missing``;
* ``item``: the item's title and revision in the central memory, for the reference that is sent.

``GET /api/family/handoffs?projects=1`` (tool ``hub_handoff_projects``) lists the active shared projects a delivery can
be filed under. The delivery itself is an errand of one step (:mod:`flows`, ``POST /api/flows``), so a lost answer or a
stopped app leaves it resumable in «Encargos entre apps».
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional
from urllib.parse import quote

from .core import hosted_module
from .facets import Facet, Request, deny_anonymous
from .open_uri import RUNNING, handoff_actions, handoff_selection

ROUTE = "/api/family/handoffs"
MAX_FIELDS = 24
SCALARS = ("string", "integer", "number", "boolean")
#: What an item says of itself, by the name of the field that asks for it ($ marks are filled in by the page).
KNOWN = {"title": "$title", "caption": "$title", "name": "$title", "label": "$title", "origin_title": "$title",
         "heading": "$title", "excerpt": "$excerpt", "text": "$excerpt", "quote": "$excerpt", "url": "$url"}


def _deref(schema: Any, defs: dict[str, Any], depth: int = 0) -> dict[str, Any]:
    """The schema a ``$ref`` / nullable ``anyOf`` stands for."""
    if not isinstance(schema, dict) or depth > 8:
        return {}
    ref = schema.get("$ref")
    if isinstance(ref, str):
        found = _deref(defs.get(ref.rsplit("/", 1)[-1]), defs, depth + 1)
        return {**found, **{k: v for k, v in schema.items() if k != "$ref"}}
    for key in ("anyOf", "oneOf"):
        options = [o for o in schema.get(key) or [] if isinstance(o, dict) and o.get("type") != "null"]
        if options:
            chosen = next((o for o in options if o.get("type") in SCALARS), options[0])
            return {**_deref(chosen, defs, depth + 1), **{k: v for k, v in schema.items() if k != key}}
    return schema


def _shape(schema: dict[str, Any], defs: dict[str, Any]) -> str:
    """``ref`` ({uri, revision?, locator?}), ``quote`` ({source: ref, excerpt}), a scalar, ``list``, ``object``."""
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    if "uri" in props and set(props) <= {"uri", "revision", "locator"}:
        return "ref"
    if "source" in props and "excerpt" in props and _shape(_deref(props["source"], defs), defs) == "ref":
        return "quote"
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), None)
    if kind in SCALARS:
        return str(kind)
    return "list" if kind == "array" else "object"


def skeleton(schema: Any, defs: dict[str, Any], depth: int = 0) -> Any:
    """An example of what ``schema`` takes, with the item where a reference goes: the starting text of a field the
    page cannot draw as a simple control."""
    schema = _deref(schema, defs)
    shape = _shape(schema, defs)
    if "default" in schema and schema["default"] is not None:
        return schema["default"]
    if isinstance(schema.get("enum"), list) and schema["enum"]:
        return schema["enum"][0]
    if shape == "ref":
        return "$origin"
    if shape == "quote":
        return {"source": "$origin", "excerpt": "$excerpt"}
    if shape == "list":
        return [skeleton(schema.get("items"), defs, depth + 1)] if depth < 5 else []
    if shape == "object":
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        need = schema.get("required") or list(props)
        return {k: skeleton(v, defs, depth + 1) for k, v in props.items() if k in need} if depth < 5 else {}
    return {"string": "", "integer": 0, "number": 0, "boolean": False}[shape]


def compose(tool: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    """``{fields, defaults}`` for a receiving tool. Every field of its ``payload`` can be filled in: simple values get
    their own control, a reference or a quotation is the item itself (``ref`` / ``quote``), a list of words is a line
    of text and anything else is written as JSON from :func:`skeleton`. ``defaults`` is the manifest's
    ``search_payload`` template: what it fixes is not asked."""
    schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {}
    defs = schema.get("$defs") if isinstance(schema.get("$defs"), dict) else schema.get("definitions") or {}
    payload = _deref((schema.get("properties") or {}).get("payload"), defs)
    props = payload.get("properties") if isinstance(payload.get("properties"), dict) else {}
    required = payload.get("required") if isinstance(payload.get("required"), list) else []
    fields = []
    for name, raw in list(props.items())[:MAX_FIELDS]:
        if name in defaults:
            continue
        spec = _deref(raw, defs)
        shape = _shape(spec, defs)
        field: dict[str, Any] = {"name": name, "required": name in required, "type": shape}
        field.update({k: spec[k] for k in ("title", "description", "format", "enum", "default") if spec.get(k) is not None})
        if shape == "list":
            item = _deref(spec.get("items"), defs)
            inner = _shape(item, defs)
            if inner in ("ref", "quote"):
                field["type"] = inner + "s"
            elif inner == "string":
                field["type"] = "words"
            else:
                field.update(type="json", example=skeleton(spec, defs))
        elif shape == "object":
            field.update(type="json", example=skeleton(spec, defs))
        elif shape == "string" and "default" not in field and not spec.get("enum") and name in KNOWN:
            field["default"] = KNOWN[name]
        fields.append(field)
    return {"fields": fields, "defaults": defaults}


class HandoffsFacet(Facet):
    id = "handoffs"
    ui_scripts = ("handoffs.js",)

    def _apps(self) -> list[dict[str, Any]]:
        facet = self.hub.facet("open_uri")
        if facet is not None:
            return facet._apps()
        return [a for a in self.hub.snapshot().get("apps") or [] if isinstance(a, dict)]

    def _item(self, uri: str) -> dict[str, Any]:
        """The item's title and revision as the central memory holds them (``{}`` when it does not say)."""
        facet = self.hub.facet("open_uri")
        if facet is None:
            return {}
        try:
            _reason, card = facet._card(uri.partition("#")[0])
        except Exception:  # noqa: BLE001
            return {}
        if not isinstance(card, dict):
            return {}
        source = card.get("source") if isinstance(card.get("source"), dict) else {}
        revision = card.get("revision") if card.get("revision") is not None else source.get("revision")
        out: dict[str, Any] = {}
        if isinstance(card.get("title"), str) and card["title"].strip():
            out["title"] = card["title"].strip()[:200]
        if isinstance(revision, (str, int)) and not isinstance(revision, bool) and str(revision):
            out["revision"] = str(revision)
        return out

    def actions(self, args: dict[str, Any]) -> dict[str, Any]:
        """The receivers of a selection, each with its composer; see the module's text."""
        selection = handoff_selection(args)
        apps = self._apps()
        found = handoff_actions(selection, apps)
        if not found.get("ok"):
            return found
        by_id = {str(a.get("id")): a for a in apps}
        wanted = len(found["selection"])
        by_host: dict[str, list[dict[str, Any]]] = {}
        declared: dict[int, dict[str, Any]] = {}
        for action in found["actions"]:
            if len(action["items"]) != wanted:                       # it must take everything that was selected
                continue
            app = self.hub.get(action["app"])
            hosted = hosted_module(app) if app is not None else None
            host = hosted[0] if hosted else action["app"]
            rows = (by_id.get(action["app"], {}).get("family") or {}).get("handoffs") or []
            declared[id(action)] = next((r for r in rows if isinstance(r, dict) and r.get("tool") == action["tool"]), {})
            label = declared[id(action)].get("label")
            if isinstance(label, dict):
                action["label"] = {k: label[k] for k in ("es", "en") if isinstance(label.get(k), str)}
            if host != action["app"]:
                action["host"] = host
            by_host.setdefault(host, []).append(action)

        def verify(host: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            row = by_id.get(host, {})
            if row.get("state") not in RUNNING:
                return [], [{**a, "reason": "stopped", "launchable": bool(row.get("launchable")), "start": host,
                             "start_name": str(row.get("name") or host)} for a in by_host[host]]
            try:
                catalogue = self.hub.app_tools(host)
            except Exception:  # noqa: BLE001
                catalogue = {}
            tools = {t.get("name"): t for t in catalogue.get("tools") or [] if isinstance(t, dict)}
            ready, missing = [], []
            for action in by_host[host]:
                tool = tools.get(action["tool"])
                if tool is None:
                    missing.append({**action, "reason": "tool_missing" if catalogue.get("ok") else "catalogue_unavailable"})
                    continue
                fixed = declared[id(action)].get("search_payload")
                ready.append({**action, "title": tool.get("title") or "", "description": str(tool.get("description") or "")[:400],
                              "composer": compose(tool, fixed if isinstance(fixed, dict) else {})})
            return ready, missing

        actions: list[dict[str, Any]] = []
        unavailable: list[dict[str, Any]] = []
        if by_host:
            with ThreadPoolExecutor(max_workers=min(6, len(by_host))) as pool:
                for ready, missing in pool.map(verify, by_host):
                    actions.extend(ready)
                    unavailable.extend(missing)
        out: dict[str, Any] = {"ok": True, "selection": found["selection"], "actions": actions, "unavailable": unavailable}
        if args.get("item") and wanted == 1 and (actions or unavailable):
            out["item"] = self._item(found["selection"][0])
        return out

    def projects(self, _args: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """The active shared projects a delivery can be filed under, with the reference receivers take."""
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

    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE:
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        if req.q_bool("projects"):
            return self.projects()
        return self.actions({"selection": req.query.get("uri", []), "item": True})

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [{
            "name": "hub_handoff_projects",
            "description": "List the active shared projects a delivery between apps can be filed under, with the "
                           "reference ({uri, revision}) its receivers take as project. Read only. "
                           "Keywords: proyectos compartidos, enviar a, encargo.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }, {
            "name": "hub_handoff_form",
            "description": "What each receiving app needs to take an item / qué datos pide cada app para recibir un "
                           "elemento.\nGiven one hoard:// URI, returns the ready receivers with the fields of their "
                           "payload (composer.fields: name, type, required, example) and the ones that cannot take it "
                           "now with the reason (stopped, tool_missing). Send it with hub_flow_begin: one step "
                           "{app, tool, arguments: {origin, payload}}. Read only. Example: {\"uri\": "
                           "\"hoard://links/link/1\"}. Keywords: enviar a, formulario, destinos.",
            "inputSchema": {"type": "object", "properties": {"uri": {"type": "string"}}, "required": ["uri"],
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }]

    def handlers(self) -> dict[str, Any]:
        def form(args: dict[str, Any]) -> dict[str, Any]:
            res = self.actions({"selection": [args.get("uri")], "item": True})
            res.pop("status", None)
            return res

        def projects(args: dict[str, Any]) -> dict[str, Any]:
            res = self.projects(args)
            res.pop("status", None)
            return res
        return {"hub_handoff_projects": projects, "hub_handoff_form": form}


__all__ = ["HandoffsFacet", "compose", "skeleton"]
