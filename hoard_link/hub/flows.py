"""Persist and resume a sequence of family handoffs by delivery receipt."""

import json
import threading
import time
import uuid
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from ..sqlkit import Database
from .core import hosted_module
from .facets import Facet, deny_anonymous
from .handoffs import REF_SCHEMA
from .open_uri import parse_uri
from .search import _unwrap

ROUTE = "/api/family/flows"
RECEIPT_TOOL = "family_delivery_get"
FLOW_ID = {"type": "string"}
STEP_SCHEMA = {
    "type": "object",
    "properties": {"id": {"type": "string"}, "app": {"type": "string"}, "tool": {"type": "string"},
                   "needs": {"type": "array", "items": {"type": "string"}}, "arguments": {"type": "object"}},
    "required": ["id", "app", "tool", "arguments"],
}


def _references(value, get):
    if isinstance(value, dict):
        if value.keys() == {"$result"}:
            return get(value["$result"])
        return {key: _references(item, get) for key, item in value.items()}
    if isinstance(value, list):
        return [_references(item, get) for item in value]
    return value


def _steps(raw):
    if not isinstance(raw, list) or not raw or not all(isinstance(step, dict) for step in raw):
        raise ValueError("steps must contain at least one operation")
    by_id = {}
    for step in raw:
        step_id = step.get("id")
        if not all(isinstance(step.get(key), str) and step[key].strip() for key in ("id", "app", "tool")):
            raise ValueError("each step needs an id, app and tool")
        if step_id in by_id:
            raise ValueError("step ids must be unique")
        args, needs = step.get("arguments"), step.get("needs", [])
        if not isinstance(args, dict) or not isinstance(needs, list) or not all(isinstance(n, str) for n in needs):
            raise ValueError("step arguments must be an object and needs must contain step ids")
        dependencies = set(needs)

        def dependency(value):
            if not isinstance(value, str) or not value:
                raise ValueError("$result must name a step")
            dependencies.add(value)

        _references(args, dependency)
        by_id[step_id] = {"id": step_id, "app": step["app"], "tool": step["tool"],
                          "arguments": args, "needs": sorted(dependencies)}
    for step in by_id.values():
        if any(need not in by_id for need in step["needs"]):
            raise ValueError("a step depends on an unknown step")
    try:
        order = list(TopologicalSorter({key: step["needs"] for key, step in by_id.items()}).static_order())
    except CycleError as exc:
        raise ValueError("step dependencies contain a cycle") from exc
    return [by_id[key] for key in order]


def _error(message, status=400):
    return {"ok": False, "status": status, "error": message}


class FlowsFacet(Facet):
    id = "flows"
    ui_scripts = ("flows.js",)

    def __init__(self, hub):
        super().__init__(hub)
        self.db = Database(Path(hub.config.data_dir) / "family-flows.db", migrations=[
            "CREATE TABLE flows (id TEXT PRIMARY KEY, updated REAL NOT NULL, data TEXT NOT NULL);",
        ])
        self._lock = threading.Lock()
        self._running = set()

    def close(self):
        self.db.close()

    def _read(self, flow_id):
        if not isinstance(flow_id, str) or not flow_id:
            return None
        row = self.db.one("SELECT data FROM flows WHERE id=?", (flow_id,))
        return json.loads(row["data"]) if row else None

    def _save(self, flow):
        self.db.execute(
            "INSERT INTO flows(id, updated, data) VALUES (?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET updated=excluded.updated, data=excluded.data",
            (flow["flow_id"], time.time(), json.dumps(flow, ensure_ascii=False)),
        )

    @staticmethod
    def _view(flow):
        steps = [{key: value for key, value in step.items() if key != "arguments"} for step in flow["steps"]]
        return {"ok": True, **flow, "steps": steps}

    def flow_get(self, args):
        flow = self._read(args.get("flow_id"))
        return self._view(flow) if flow else _error("flow not found", 404)

    def flow_list(self, _args):
        rows = self.db.query("SELECT data FROM flows ORDER BY updated DESC, id LIMIT 50")
        return {"ok": True, "flows": [self._view(json.loads(row["data"])) for row in rows]}

    def shortcuts(self):
        """Return open deliveries first, then recently completed ones, for the home page."""
        deliveries = []
        for flow in self.flow_list({})["flows"]:
            steps = flow["steps"]
            done = [step for step in steps if step["status"] == "done"]
            failed = any(step["status"] == "failed" and not step.get("retryable") for step in steps)
            status = "done" if len(done) == len(steps) else "failed" if failed else "pending"
            deliveries.append({"id": flow["flow_id"], "title": flow["context"].get("title") or flow["flow_id"],
                               "status": status, "completed": len(done), "total": len(steps),
                               "result": done[-1].get("result") if done else None})
        return sorted(deliveries, key=lambda flow: flow["status"] == "done")[:4]

    def begin(self, args):
        flow_id, scope, project = args.get("flow_id"), args.get("scope"), args.get("project")
        if not isinstance(flow_id, str) or not flow_id.strip() or not isinstance(scope, dict) or not isinstance(project, dict):
            return _error("flow_id, scope and project are required")
        try:
            parse_uri(project.get("uri"))
            steps = _steps(args.get("steps"))
        except ValueError as exc:
            return _error(str(exc))
        origin = args.get("context")
        if origin is not None and not isinstance(origin, dict):
            return _error("context must be an object")
        flow = {"flow_id": flow_id, "scope": scope, "project": project, "context": origin or {},
                "steps": [{**step, "status": "waiting", "request_id": uuid.uuid4().hex} for step in steps]}
        with self._lock:
            existing = self._read(flow_id)
            if existing:
                original = [{key: step[key] for key in ("id", "app", "tool", "needs", "arguments")}
                            for step in existing["steps"]]
                if original != steps or any(existing[key] != flow[key] for key in ("scope", "project", "context")):
                    return _error("flow_id already names a different flow", 409)
                return self._view(existing)
            self._save(flow)
        return self.resume({"flow_id": flow_id})

    def _call(self, owner, tool, args):
        reply = self.hub.call_app(owner, tool, args, timeout=5.0)
        result = _unwrap(reply.get("result")) if reply.get("ok") else None
        if not isinstance(result, dict) or result.get("request_id") != args["request_id"]:
            return {"status": "uncertain", "code": reply.get("code") or "receipt_unavailable"}
        state = result.get("status")
        if state == "done" and isinstance(result.get("result"), dict):
            try:
                parse_uri(result["result"].get("uri"))
            except ValueError:
                return {"status": "uncertain", "code": "invalid_result_reference"}
            return {"status": "done", "result": result["result"]}
        if state == "pending" and result.get("job_id"):
            return {"status": "pending", "job_id": result["job_id"]}
        if state == "failed":
            return {"status": "failed", "code": result.get("code"), "retryable": result.get("retryable") is True}
        if state == "missing" and tool == RECEIPT_TOOL:
            return {"status": "missing"}
        return {"status": "uncertain", "code": "invalid_receipt"}

    def resume(self, args):
        flow_id = args.get("flow_id")
        with self._lock:
            flow = self._read(flow_id)
            if flow is None:
                return _error("flow not found", 404)
            if flow_id in self._running:
                return {**self._view(flow), "running": True}
            self._running.add(flow_id)
        try:
            by_id = {step["id"]: step for step in flow["steps"]}
            for step in flow["steps"]:
                state = step["status"]
                if state == "done" or (state == "failed" and not step.get("retryable")):
                    continue
                if any(by_id[need]["status"] != "done" for need in step["needs"]):
                    continue
                owner = step.get("receiver")
                if owner is None:
                    app = self.hub.get(step["app"])
                    if app is None:
                        step["code"] = "app_missing"
                        self._save(flow)
                        continue
                    hosted = hosted_module(app)
                    owner = hosted[0] if hosted else app.id
                identity = {"request_id": step["request_id"]}
                outcome = (self._call(owner, RECEIPT_TOOL, identity) if state != "waiting"
                           else {"status": "missing"})
                if outcome["status"] == "missing":
                    step["status"] = "sending"
                    step["receiver"] = owner
                    self._save(flow)
                    inputs = _references(step["arguments"], lambda key: by_id[key]["result"])
                    envelope = {**inputs, **identity, "v": 1, "flow_id": flow_id,
                                "scope": flow["scope"], "project": flow["project"]}
                    envelope.setdefault("origin", flow["project"])
                    outcome = self._call(owner, step["tool"], envelope)
                for key in ("code", "retryable", "job_id"):
                    step.pop(key, None)
                step.update(outcome)
                self._save(flow)
            return self._view(flow)
        finally:
            with self._lock:
                self._running.remove(flow_id)

    def get(self, req):
        if req.path == ROUTE:
            return deny_anonymous(req) or (
                self.flow_get({"flow_id": req.q("flow_id")}) if req.q("flow_id") else self.flow_list({})
            )
        return None

    def post(self, req):
        if req.path == ROUTE:
            return deny_anonymous(req) or self.begin(req.body)
        if req.path == ROUTE + "/resume":
            return deny_anonymous(req) or self.resume(req.body)
        return None

    @classmethod
    def tools(cls):
        return [
            {"name": name, "description": description,
             "inputSchema": {"type": "object", "properties": properties, "required": required},
             "annotations": {"readOnlyHint": read_only}}
            for name, description, properties, required, read_only in [
                ("hub_flow_begin", "Save and run a sequence of family deliveries.", {
                    "flow_id": FLOW_ID, "scope": {"type": "object"}, "project": REF_SCHEMA,
                    "context": {"type": "object"}, "steps": {"type": "array", "items": STEP_SCHEMA},
                }, ["flow_id", "scope", "project", "steps"], False),
                ("hub_flow_get", "Read the saved steps, receipts and results of a family delivery.",
                 {"flow_id": FLOW_ID}, ["flow_id"], True),
                ("hub_flow_list", "List recent family deliveries and their progress.", {}, [], True),
                ("hub_flow_resume", "Resume a family delivery, checking the receiver for each prior attempt.",
                 {"flow_id": FLOW_ID}, ["flow_id"], False),
            ]
        ]

    def handlers(self):
        return {"hub_flow_begin": self.begin, "hub_flow_get": self.flow_get,
                "hub_flow_list": self.flow_list, "hub_flow_resume": self.resume}
