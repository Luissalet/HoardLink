"""Resumable errands across apps (facet ``flows``): ``hub_flow_begin``, ``hub_flow_get``, ``hub_flow_resume``.

An errand («encargo») is a list of steps, each one a tool of an app run through the Hub (the same path as
``hub_call_app``)::

    hub_flow_begin({flow_id, scope?, project?, origin?, steps: [{id, app, tool, needs?: [id], arguments}]})

A later step takes an earlier result with ``{"$result": "<step id>"}`` anywhere in its arguments: the Hub puts the
confirmed result there (its ``Ref`` ``{uri, revision, locator?}`` when the receiver answers one, else the whole
result). Each step carries a fixed ``request_id`` (``<flow_id>.<step id>``) and gets ``v: 1``, ``flow_id``,
``request_id`` (and ``scope`` / ``project`` when the errand has them) added to its arguments unless they are there,
so a receiver that follows the family delivery contract recognises a repeated delivery.

An errand may carry a ``title`` for the person. The page starts one from «Enviar a…» (:mod:`handoffs`) with ``POST
/api/flows``; ``POST /api/flows/discard`` (tool ``hub_flow_discard``) takes an errand off the list, finished or not:
what its steps already did in the apps stays done.

Every step's state is written to ``<data>/flows.json`` before and after its call, so an errand survives a restart of
the Hub, a lost answer or an app that was down:

* ``waiting`` (not sent yet), ``running`` (sent, no answer recorded), ``done`` (``result``), ``pending`` (the receiver
  answered ``{status: "pending", job_id}``), ``failed`` (``error``, ``retryable``), ``needs_confirm`` (sent once with
  no answer, and the receiver cannot say whether it got it), ``blocked`` (a step it needs is not done).
* ``hub_flow_resume`` runs what is left. Before sending a step again whose answer was lost (``running``) or that is
  ``pending``, it asks the receiver ``family_delivery_get({request_id})``: ``done`` takes that result without sending
  again, ``pending`` waits, ``missing`` sends it. A receiver without ``family_delivery_get`` is not written to twice
  on a guess: the step stops at ``needs_confirm`` until the resume lists it in ``confirm``.

A step may be run by another facet (``via``, only through :meth:`FlowsFacet.adopt`): :mod:`materials` runs the
conversions between apps that way, with the same state on disk, resume and list.

The answer of the three tools is the errand: ``{ok, flow_id, state, steps: [{id, app, tool, status, request_id,
result?, job_id?, error?}], next?, origin?, return_url?}`` where ``next`` is the first step not done and
``return_url`` the Hub page it was started from (:mod:`today_home`'s way back), when it was given one.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Any, Optional

from ..atomic import read_json, write_json_atomic
from .facets import Facet, Request, deny_unless_hub

logger = logging.getLogger("hoard_hub.flows")

FILE_NAME = "flows.json"
KEEP = 200
MAX_STEPS = 40
STEP_TIMEOUT_S = 120.0
DELIVERY_TOOL = "family_delivery_get"
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
STATES = ("waiting", "running", "done", "pending", "failed", "needs_confirm", "blocked")


def _unwrap(answer: Any) -> Any:
    try:
        from .search import _unwrap as unwrap
        return unwrap(answer)
    except Exception:  # noqa: BLE001
        return answer


def _ref_of(result: Any) -> Any:
    """The ``Ref`` of a confirmed result (``{uri, revision, locator?}``) when it has one, else the result."""
    if isinstance(result, dict):
        inner = result.get("result") if isinstance(result.get("result"), dict) else result
        if isinstance(inner.get("uri"), str) and inner["uri"].startswith("hoard://"):
            ref = {"uri": inner["uri"], "revision": str(inner.get("revision") or "")}
            if inner.get("locator"):
                ref["locator"] = str(inner["locator"])
            return ref
    return result


#: Errors that mean the request never reached the receiver (it is down, unknown, refused the connection, has no such
#: tool or refused the arguments): sending it again is safe.
NEVER_ARRIVED = ("refused", "10061", "not running", "connection_failed", "unreachable", "unknown tool", "no such tool",
                 "not found", "unknown app", "invalid", "not permitted", "is down", "no app")
#: Any answer that says the request was wrong (what it was given does not fit, is too big, clashes with what there is) comes
#: before doing it. The one that says it took too long does not.
REFUSED_STATUS = re.compile(r"\bhttp 4(?!08)\d\d\b")


def never_arrived(error: str) -> bool:
    low = str(error or "").lower()
    return bool(REFUSED_STATUS.search(low)) or any(word in low for word in NEVER_ARRIVED)


def _said(answer: dict[str, Any]) -> str:
    """Why an app did not do it, in words: its error, or the sentence beside it when the error is only a code word."""
    error = answer.get("error") or answer.get("code") or ""
    if isinstance(error, dict):
        error = error.get("message") or error.get("error") or error.get("code") or ""
    more = next((str(answer[k]) for k in ("message", "detail", "hint", "reason", "note") if isinstance(answer.get(k), str) and answer[k].strip()), "")
    if more and not re.search(r"\s", str(error).strip()) and more != error:
        return f"{error}: {more}" if error else more
    return str(error or "failed")


def substitute(value: Any, results: dict[str, Any]) -> Any:
    """``{"$result": id}`` replaced by that step's confirmed result, anywhere in ``value``."""
    if isinstance(value, dict):
        if set(value) == {"$result"} and isinstance(value["$result"], str):
            return results[value["$result"]]
        return {k: substitute(v, results) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, results) for v in value]
    return value


def _refs(value: Any) -> set[str]:
    if isinstance(value, dict):
        if set(value) == {"$result"} and isinstance(value["$result"], str):
            return {value["$result"]}
        return set().union(*(_refs(v) for v in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(_refs(v) for v in value)) if value else set()
    return set()


def validate(args: dict[str, Any]) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """``(flow, None)`` or ``(None, error)`` for a ``hub_flow_begin`` call."""
    flow_id = str(args.get("flow_id") or "").strip()
    if not ID_RE.match(flow_id):
        return None, "flow_id: letters, digits, _ . : - (up to 80)"
    raw_steps = args.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps or len(raw_steps) > MAX_STEPS:
        return None, f"steps: a list of 1 to {MAX_STEPS} steps"
    steps, seen = [], []
    for i, raw in enumerate(raw_steps):
        if not isinstance(raw, dict):
            return None, f"steps[{i}]: an object {{id, app, tool, needs?, arguments}}"
        sid = str(raw.get("id") or "").strip()
        if not ID_RE.match(sid) or sid in seen:
            return None, f"steps[{i}].id: a new id (letters, digits, _ . : -)"
        app, tool = str(raw.get("app") or "").strip(), str(raw.get("tool") or "").strip()
        if not app or not tool:
            return None, f"steps[{i}]: app and tool are required"
        arguments = raw.get("arguments") if raw.get("arguments") is not None else {}
        if not isinstance(arguments, dict):
            return None, f"steps[{i}].arguments: an object"
        needs = raw.get("needs") or []
        if not isinstance(needs, list) or not all(isinstance(n, str) for n in needs):
            return None, f"steps[{i}].needs: a list of step ids"
        needs = list(dict.fromkeys([*needs, *sorted(_refs(arguments))]))
        unknown = [n for n in needs if n not in seen]
        if unknown:
            return None, f"steps[{i}] needs {', '.join(unknown)}: only earlier steps can be needed"
        seen.append(sid)
        request_id = arguments.get("request_id", f"{flow_id}.{sid}")
        if not isinstance(request_id, str) or not request_id.strip():
            return None, f"steps[{i}].arguments.request_id: a non-empty string"
        steps.append({"id": sid, "app": app, "tool": tool, "needs": needs, "arguments": arguments,
                      "status": "waiting", "request_id": request_id, "attempts": 0})
    flow = {"flow_id": flow_id, "steps": steps, "created": time.time(), "updated": time.time()}
    title = " ".join(str(args.get("title") or "").split())[:200]
    if title:
        flow["title"] = title
    for key in ("scope", "project"):
        if args.get(key) is not None:
            flow[key] = args[key]
    origin = args.get("origin")
    if isinstance(origin, dict):
        from .today_home import clean_origin
        cleaned = clean_origin(origin)
        if cleaned:
            flow["origin"] = cleaned
    return flow, None


class FlowsFacet(Facet):
    id = "flows"
    ui_scripts = ("flows.js",)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.path = os.path.join(hub.config.data_dir, FILE_NAME)
        self.step_timeout_s = STEP_TIMEOUT_S
        self._lock = threading.RLock()
        self._running: set[str] = set()

    # -- the store ----------------------------------------------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        raw = read_json(self.path, {})
        flows = raw.get("flows") if isinstance(raw, dict) else None
        if not isinstance(flows, dict):
            return {}
        # Older stores recorded the generated id even when the caller supplied a different one.
        for flow in flows.values():
            for step in flow["steps"]:
                sent = step["arguments"].get("request_id")
                if isinstance(sent, str) and sent.strip():
                    step["request_id"] = sent
        return flows

    def _save(self, flow: dict[str, Any]) -> None:
        with self._lock:
            flows = self._load()
            flow["updated"] = time.time()
            flows[flow["flow_id"]] = flow
            if len(flows) > KEEP:
                candidates = [k for k in flows if k != flow["flow_id"] and k not in self._running]
                def priority(k):
                    return (any(s["status"] != "done" for s in flows[k]["steps"]), flows[k].get("updated") or 0)
                for old in sorted(candidates, key=priority)[: len(flows) - KEEP]:
                    flows.pop(old, None)
            write_json_atomic(self.path, {"flows": flows})

    def drop(self, flow_id: str) -> None:
        """Take an errand out of the book: what it did has been taken back and nobody has to see it again."""
        with self._lock:
            flows = self._load()
            if flows.pop(flow_id, None) is not None:
                write_json_atomic(self.path, {"flows": flows})

    def _get(self, flow_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            return self._load().get(flow_id)

    # -- the view -----------------------------------------------------------------------------------------------------
    def view(self, flow: dict[str, Any]) -> dict[str, Any]:
        steps = []
        for s in flow["steps"]:
            row = {k: s[k] for k in ("id", "app", "tool", "status", "request_id") if k in s}
            for k in ("result", "job_id", "error", "retryable", "needs", "attempts"):
                if s.get(k) not in (None, [], ""):
                    row[k] = s[k]
            steps.append(row)
        statuses = {s["status"] for s in flow["steps"]}
        state = ("done" if statuses == {"done"} else "failed" if "failed" in statuses
                 else "needs_confirm" if "needs_confirm" in statuses else "pending" if "pending" in statuses
                 else "paused")
        out: dict[str, Any] = {"ok": True, "flow_id": flow["flow_id"], "state": state, "steps": steps,
                               "updated": flow.get("updated"), "total": len(steps),
                               "apps": list(dict.fromkeys(s["app"] for s in steps))}
        if flow.get("title"):
            out["title"] = flow["title"]
        if flow["flow_id"] in self._running:
            out.update(state="running", busy=True)
        nxt = next((s["id"] for s in flow["steps"] if s["status"] != "done"), None)
        if nxt:
            out["next"] = nxt
        done = [s["id"] for s in flow["steps"] if s["status"] == "done"]
        out["completed"] = len(done)
        if done:
            out["last_done"] = done[-1]
        if flow.get("origin"):
            base = str(getattr(self.hub.config, "url", "") or "").rstrip("/")
            out["origin"] = flow["origin"]
            out["return_url"] = f"{base}/{flow['origin']['hash']}" if base else flow["origin"]["hash"]
        return out

    # -- running ------------------------------------------------------------------------------------------------------
    def _call(self, app: str, tool: str, arguments: dict[str, Any], *, timeout: Optional[float] = None,
              reason: str = "", session: str = "") -> tuple[Optional[Any], Optional[str]]:
        """``(answer, None)`` or ``(None, error)``: one tool call through the Hub. ``session`` is the name the app's
        journal keeps it under, so everything one errand wrote can be taken back together."""
        try:
            res = self.hub.call_app(app, tool, arguments, caller="hub", timeout=timeout or self.step_timeout_s,
                                    reason=reason or "resumable errand", **({"agent": "hub", "session": session} if session else {}))
        except Exception as exc:  # noqa: BLE001
            return None, f"{type(exc).__name__}: {exc}"[:300]
        if not res.get("ok"):
            status = res.get("status")
            prefix = f"HTTP {status}: " if isinstance(status, int) else ""
            if res.get("outcome_unknown") or res.get("submission_unknown"):
                return None, "delivery outcome unknown"
            if isinstance(status, int) and status >= 500:
                # A server error can describe a failure *after* a write, even "not found" or "invalid".
                return None, prefix + "delivery outcome unknown"
            return None, (prefix + _said(res))[:300]
        inner = _unwrap(res.get("result"))
        if isinstance(inner, dict) and (inner.get("outcome_unknown") or inner.get("submission_unknown")):
            return None, "delivery outcome unknown"
        if isinstance(inner, dict) and inner.get("ok") is False and inner.get("status") not in ("failed", "pending"):
            # The receiver answered and refused it ({ok: false}): nothing was done, it can be sent again.
            return None, ("refused: " + _said(inner))[:300]
        return inner, None

    def _accepts(self, app: str, tool: str, schemas: dict[str, Any]):
        """Which contract fields (``v``, ``flow_id``, ``request_id``, ``scope``, ``project``) the receiving tool takes:
        the ones its schema declares, or all when it allows other properties or its catalogue cannot be read. A tool
        that is not on the contract (a plain read) is not sent fields it would refuse."""
        if app not in schemas:
            try:
                cat = self.hub.app_tools(app)
            except Exception:  # noqa: BLE001
                cat = None
            schemas[app] = {t.get("name"): t.get("inputSchema") for t in (cat or {}).get("tools") or []
                            if isinstance(t, dict)} if isinstance(cat, dict) and cat.get("ok") is not False else None
        catalogue = schemas[app]
        schema = catalogue.get(tool) if isinstance(catalogue, dict) else None
        if not isinstance(schema, dict):
            return lambda key: True
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        open_ = schema.get("additionalProperties", True) is not False
        return lambda key: key in props or (open_ and not props)

    def properties(self, app: str, tool: str) -> dict[str, Any]:
        """The arguments the live tool declares ({} when its catalogue cannot be read)."""
        try:
            rows = (self.hub.app_tools(app) or {}).get("tools") or []
        except Exception:  # noqa: BLE001
            rows = []
        schema = next((t.get("inputSchema") for t in rows if isinstance(t, dict) and t.get("name") == tool), None)
        props = schema.get("properties") if isinstance(schema, dict) else None
        return props if isinstance(props, dict) else {}

    def _delivery(self, step: dict[str, Any]) -> tuple[str, Optional[Any]]:
        """What the receiver says about this step's request: ``("done", result)``, ``("pending", job)``,
        ``("missing", None)``, ``("failed", answer)`` or ``("unknown", None)`` when it cannot say."""
        if step.get("sent_request_id") is False:
            return "unknown", None
        answer, error = self._call(step["app"], DELIVERY_TOOL, {"request_id": step["request_id"]})
        if error is not None or not isinstance(answer, dict) or answer.get("request_id") != step["request_id"]:
            return "unknown", None
        status = answer.get("status")
        if status == "done":
            return "done", answer
        if status == "pending":
            return "pending", answer
        if status == "missing":
            # Old stores lacked the flag. Only an explicit argument proves the original tool got the key.
            if not step.get("sent_request_id", step["arguments"].get("request_id") == step["request_id"]):
                return "unknown", None
            return "missing", None
        if status == "failed":
            return "failed", answer
        return "unknown", None

    def _apply(self, step: dict[str, Any], answer: Any) -> None:
        """Record a receiver's answer on the step."""
        status = answer.get("status") if isinstance(answer, dict) else None
        for field in ("job_id", "error", "retryable"):
            step.pop(field, None)
        if status == "pending":
            step.update(status="pending", job_id=str(answer.get("job_id") or "")[:200] or None)
        elif status == "failed":
            step.update(status="failed", error=str(answer.get("code") or answer.get("error") or "failed")[:300],
                        retryable=bool(answer.get("retryable")))
        else:
            result = answer.get("result") if isinstance(answer, dict) and status == "done" else answer
            step.update(status="done", result=_ref_of(result), error=None, job_id=None)
            step.pop("retryable", None)
        step["finished"] = time.time()

    def _run_via(self, flow: dict[str, Any], step: dict[str, Any], confirm: set[str]) -> None:
        """A step another facet runs. It is only repeated on its own while its tool has not been called (``phase`` is not
        ``sent``); after that the receiver is asked first, and then the person."""
        runner = self.hub.facet(step["via"])
        if runner is None:
            step.update(status="failed", error=f"the {step['via']} part of the Hub is not available", retryable=True)
            return self._save(flow)
        results = {s["id"]: s.get("result") for s in flow["steps"] if s["status"] == "done"}

        def mark(**fields: Any) -> None:
            for key, value in fields.items():
                if value is None:
                    step.pop(key, None)
                else:
                    step[key] = value
            self._save(flow)
        out: Optional[dict[str, Any]] = None
        if step["status"] in ("running", "needs_confirm") and step.get("phase") == "sent" and step["id"] not in confirm:
            said, answer = self._delivery(step) if step.get("sent_request_id") else ("unknown", None)
            if said == "done":
                out = runner.flow_answer(flow, step, results, answer.get("result") if isinstance(answer, dict) else answer, mark)
            elif said != "missing":
                step.update(status="needs_confirm", error="the answer was lost and the receiver cannot say whether it got it; resume with "
                                                          "confirm: [this step] to send it again")
                return self._save(flow)
        if out is None:
            for field in ("error", "retryable", "finished", "asks"):
                step.pop(field, None)
            step.update(status="running", attempts=int(step.get("attempts") or 0) + 1, started=time.time())
            if step.get("phase") != "waiting":
                step["phase"] = "preparing"
            self._save(flow)
            try:
                out = runner.flow_step(flow, step, results, mark)
            except Exception as exc:  # noqa: BLE001 - the step keeps where it was
                if type(exc).__name__ == "Stopped":
                    raise
                logger.exception("step %s of %s failed", step["id"], flow["flow_id"])
                out = {"status": "lost" if step.get("phase") == "sent" else "failed", "error": f"{type(exc).__name__}: {exc}"[:300], "retryable": True}
        step["finished"] = time.time()
        if out["status"] == "lost":
            step.update(status="needs_confirm", error=out.get("error"))
        else:
            for field in ("phase", "job"):
                step.pop(field, None)
            if out["status"] == "done":
                step.update(status="done", result=out.get("result"))
            else:
                step.update(status="failed", error=out.get("error"), retryable=bool(out.get("retryable")))
        self._save(flow)

    def run(self, flow_id: str, confirm: Optional[list[str]] = None, expected_updated=None) -> dict[str, Any]:
        """Run what is left of the errand, in order; a step whose needs are not done waits (``blocked``)."""
        if confirm is not None and (not isinstance(confirm, list) or not all(isinstance(s, str) for s in confirm)):
            return {"ok": False, "status": 400, "code": "bad_confirm", "error": "confirm must list step ids"}
        with self._lock:
            if flow_id in self._running:
                flow = self._get(flow_id)
                return {**self.view(flow), "busy": True} if flow else {"ok": False, "status": 404, "code": "unknown_flow"}
            flow = self._get(flow_id)
            if flow is None:
                return {"ok": False, "status": 404, "code": "unknown_flow", "error": f"no errand {flow_id}"}
            if expected_updated is not None and expected_updated != flow.get("updated"):
                return {**self.view(flow), "changed": True}
            self._running.add(flow_id)
        confirm = set(confirm or [])
        schemas: dict[str, Any] = {}
        try:
            for step in flow["steps"]:
                if step["status"] == "done":
                    continue
                if step["status"] == "failed" and step.get("retryable") is False:
                    continue                                    # the receiver refused it: not sent again on its own
                by_id = {s["id"]: s for s in flow["steps"]}
                if any(by_id[n]["status"] != "done" for n in step.get("needs") or []):
                    step["status"] = "blocked"
                    continue
                if step.get("via"):
                    self._run_via(flow, step, confirm)
                    continue
                if step["status"] in ("running", "pending", "needs_confirm"):
                    said, answer = self._delivery(step)
                    if said == "done":
                        self._apply(step, answer)
                        self._save(flow)
                        continue
                    if said == "pending":
                        self._apply(step, answer)
                        self._save(flow)
                        continue
                    if said == "failed":
                        self._apply(step, answer)
                        self._save(flow)
                        continue
                    if said == "unknown" and step["status"] != "pending" and step["id"] not in confirm:
                        # Sent once, no answer kept, and the receiver cannot say whether it got it: never write twice
                        # on a guess.
                        step.update(status="needs_confirm",
                                    error="the answer was lost and the receiver cannot say whether it got it; resume "
                                          "with confirm: [this step] to send it again")
                        self._save(flow)
                        continue
                    if said == "unknown" and step["status"] == "pending":
                        continue                                # still working, as far as anyone can tell
                results = {s["id"]: s.get("result") for s in flow["steps"] if s["status"] == "done"}
                arguments = substitute(step["arguments"], results)
                accepts = self._accepts(step["app"], step["tool"], schemas)
                for key, value in (("v", 1), ("flow_id", flow["flow_id"]), ("request_id", step["request_id"]),
                                   ("scope", flow.get("scope")), ("project", flow.get("project"))):
                    if value is not None and accepts(key):
                        arguments.setdefault(key, value)
                for field in ("job_id", "error", "retryable", "finished"):
                    step.pop(field, None)
                step.update(status="running", attempts=int(step.get("attempts") or 0) + 1, started=time.time(),
                            sent_request_id=arguments.get("request_id") == step["request_id"])
                self._save(flow)                                 # «sent» is on disk before the call
                answer, error = self._call(step["app"], step["tool"], arguments)
                if (isinstance(answer, dict) and answer.get("status") in ("done", "failed", "pending")
                        and answer.get("request_id", step["request_id"]) != step["request_id"]):
                    error = "receipt for a different request"
                if error is not None and not never_arrived(error):
                    # Sent, but no answer came back (a timeout, a cut connection): it may have been done. The next
                    # resume asks the receiver before anything is sent again.
                    step.update(error=error, finished=time.time())
                elif error is not None:
                    step.update(status="failed", error=error, retryable=True, finished=time.time())
                else:
                    self._apply(step, answer)
                self._save(flow)
            self._save(flow)
        finally:
            with self._lock:
                self._running.discard(flow_id)
        self._finished(flow)
        return self.view(flow)

    def _finished(self, flow: dict[str, Any]) -> None:
        """Tell the facet that runs an errand's steps that a run of it has ended."""
        for name in dict.fromkeys(s["via"] for s in flow["steps"] if s.get("via")):
            hook = getattr(self.hub.facet(name), "flow_finished", None)
            if callable(hook):
                try:
                    hook(flow)
                except Exception:  # noqa: BLE001
                    logger.exception("%s could not close %s", name, flow["flow_id"])

    def adopt(self, args: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
        """Keep, without running it, an errand whose steps another facet runs (``via`` in each step). ``extra`` is kept
        with it. ``{ok, flow_id}``."""
        flow, error = validate(args)
        if flow is None:
            return {"ok": False, "status": 400, "code": "bad_flow", "error": error}
        for step, raw in zip(flow["steps"], args["steps"]):
            if raw.get("via"):
                step["via"] = str(raw["via"])
        with self._lock:
            if self._get(flow["flow_id"]) is not None:
                return {"ok": False, "status": 409, "code": "flow_mismatch", "error": "an errand with this flow_id exists"}
            self._save({**flow, **extra})
        return {"ok": True, "flow_id": flow["flow_id"]}

    def stored(self, key: str) -> list[dict[str, Any]]:
        """The errands that carry ``key``, newest first."""
        with self._lock:
            rows = [f for f in self._load().values() if f.get(key)]
        return sorted(rows, key=lambda f: f.get("created") or 0, reverse=True)

    # -- the three tools ------------------------------------------------------------------------------------------------
    def begin(self, args: dict[str, Any]) -> dict[str, Any]:
        flow, error = validate(args)
        if flow is None:
            return {"ok": False, "status": 400, "code": "bad_flow", "error": error}
        # Reserve the id atomically, but never hold the store lock across an app call.
        with self._lock:
            existing = self._get(flow["flow_id"])
            if existing is None:
                self._save(flow)
            elif self._definition(existing) != self._definition(flow):
                return {"ok": False, "status": 409, "code": "flow_mismatch",
                        "error": "an errand with this flow_id and another definition exists: use a new flow_id"}
            if not args.get("run", True):
                return self.view(existing or flow)
        return self.run(flow["flow_id"])

    @staticmethod
    def _definition(flow):
        return (flow.get("scope"), flow.get("project"),
                [(s["id"], s["app"], s["tool"], s["arguments"], set(s["needs"])) for s in flow["steps"]])

    def get_flow(self, flow_id: Any, *, unfinished: bool = False, limit: int = 20) -> dict[str, Any]:
        if not flow_id:
            with self._lock:
                flows = sorted(self._load().values(), key=lambda f: f.get("updated") or 0, reverse=True)
            if unfinished:
                flows = [f for f in flows if any(s["status"] != "done" for s in f["steps"])]
            count = max(1, min(KEEP, limit)) if type(limit) is int else 20
            return {"ok": True, "total": len(flows),
                    "flows": [{k: v for k, v in self.view(f).items() if k != "steps"} for f in flows[:count]]}
        flow = self._get(str(flow_id))
        if flow is None:
            return {"ok": False, "status": 404, "code": "unknown_flow", "error": f"no errand {flow_id}"}
        return self.view(flow)

    def discard(self, flow_id: Any) -> dict[str, Any]:
        """Take an errand off the list. Nothing is undone in the apps; one that is running now is not touched."""
        flow_id = str(flow_id or "")
        with self._lock:
            if flow_id in self._running:
                return {"ok": False, "status": 409, "code": "busy", "error": "the errand is running now"}
            flows = self._load()
            if flows.pop(flow_id, None) is None:
                return {"ok": False, "status": 404, "code": "unknown_flow", "error": f"no errand {flow_id}"}
            write_json_atomic(self.path, {"flows": flows})
        return {"ok": True, "flow_id": flow_id, "discarded": True}

    def get(self, req: Request) -> Optional[Any]:
        if req.path != "/api/flows":
            return None
        if req.caller() is None:
            return {"ok": False, "status": 401, "error": "a family bearer token (or the hub's own page) is required"}
        return self.get_flow(req.q("flow_id"), unfinished=req.q_bool("unfinished"), limit=req.q_int("limit", 20))

    def post(self, req: Request) -> Optional[Any]:
        if req.path not in ("/api/flows", "/api/flows/resume", "/api/flows/discard"):
            return None
        denied = deny_unless_hub(req)
        if denied:
            return denied
        if req.path == "/api/flows":
            return self.begin(req.body or {})
        if req.path == "/api/flows/discard":
            return self.discard((req.body or {}).get("flow_id"))
        return self.run(str(req.body.get("flow_id") or ""), req.body.get("confirm"), req.body.get("expected_updated"))

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        step = {"type": "object", "properties": {
            "id": {"type": "string"}, "app": {"type": "string"}, "tool": {"type": "string"},
            "needs": {"type": "array", "items": {"type": "string"}},
            "arguments": {"type": "object", "description": "The tool's arguments; {\"$result\": \"<step id>\"} takes "
                                                           "an earlier step's confirmed result."}},
            "required": ["id", "app", "tool"]}
        return [{
            "name": "hub_flow_begin",
            "description": "Start a resumable errand across apps / empezar un encargo reanudable.\nSteps run in order "
                           "through the Hub, each with a fixed request_id; a later step uses an earlier result with "
                           "{\"$result\": \"<step id>\"}. Every step's state is kept on disk, so an errand cut short "
                           "(an app down, the Hub restarted, a lost answer) goes on with hub_flow_resume without "
                           "writing twice. Example: {\"flow_id\": \"acta-42\", \"steps\": [{\"id\": \"minutes\", "
                           "\"app\": \"talos\", \"tool\": \"minutes_from_segments\", \"arguments\": {...}}, {\"id\": "
                           "\"deadline\", \"app\": \"kafka\", \"tool\": \"deadline_from_agreement\", \"arguments\": "
                           "{\"origin\": {\"$result\": \"minutes\"}}}]}. Keywords: encargo, flujo, pasos, reanudar.",
            "inputSchema": {"type": "object", "properties": {
                "flow_id": {"type": "string"}, "steps": {"type": "array", "items": step},
                "title": {"type": "string", "description": "What the person reads in the list of errands."},
                "scope": {"type": "object"}, "project": {"type": "object"},
                "origin": {"type": "object", "description": "The Hub page it was started from ({view, hash, label})."},
                "run": {"type": "boolean", "default": True, "description": "false: only keep it, run it later."}},
                "required": ["flow_id", "steps"], "additionalProperties": False},
        }, {
            "name": "hub_flow_get",
            "description": "An errand's steps and state (done, pending, failed, needs_confirm...), the first step left "
                           "(next) and the way back to where it started. Without flow_id, list recent errands with "
                           "apps and progress (completed/total). unfinished=true filters before limit. Read only.",
            "inputSchema": {"type": "object", "properties": {"flow_id": {"type": "string"},
                            "unfinished": {"type": "boolean"}, "limit": {"type": "integer", "minimum": 1,
                                                                         "maximum": KEEP, "default": 20}},
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }, {
            "name": "hub_flow_resume",
            "description": "Go on with an errand: asks each receiver family_delivery_get before repeating a step whose "
                           "answer was lost, sends what was never sent and waits on what is pending. confirm: [step "
                           "ids] sends again steps whose receiver cannot say whether it got them. Pass the last updated "
                           "as expected_updated to only resume that version; changed=true means refresh before retrying.",
            "inputSchema": {"type": "object", "properties": {
                "flow_id": {"type": "string"}, "confirm": {"type": "array", "items": {"type": "string"}},
                "expected_updated": {"type": "number"}},
                "required": ["flow_id"], "additionalProperties": False},
        }, {
            "name": "hub_flow_discard",
            "description": "Take an errand off the list, finished or not / quitar un encargo de la lista. What its steps "
                           "already did in the apps stays done. An errand that is running now answers busy.",
            "inputSchema": {"type": "object", "properties": {"flow_id": {"type": "string"}},
                            "required": ["flow_id"], "additionalProperties": False},
        }]

    def handlers(self) -> dict[str, Any]:
        def strip(res: dict[str, Any]) -> dict[str, Any]:
            if isinstance(res.get("status"), int):            # the HTTP status of an error: not part of a tool answer
                res.pop("status")
            return res
        return {"hub_flow_begin": lambda a: strip(self.begin(a)),
                "hub_flow_get": lambda a: strip(self.get_flow(a.get("flow_id"), unfinished=a.get("unfinished") is True,
                                                             limit=a.get("limit", 20))),
                "hub_flow_discard": lambda a: strip(self.discard(a.get("flow_id"))),
                "hub_flow_resume": lambda a: strip(self.run(str(a.get("flow_id") or ""), a.get("confirm"),
                                                           a.get("expected_updated")))}


__all__ = ["FlowsFacet", "substitute", "validate"]
