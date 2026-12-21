"""Central memory status: the ``knowledge_status`` facet. Where each running app reads its knowledge from.

The family moves its knowledge reads to Mopple's Hoard (the central memory) one app at a time, with a per-app setting
``knowledge.backend``: ``local`` (only the app's own search), ``shadow`` (the local answer is returned and the same
question is also asked to the central memory, only to compare) and ``mopple`` (the central memory answers; the local
search is the fallback). Each app reports how that goes in a block of its status. This facet gathers those blocks for
every running app and adds the state of the central memory's periodic refresh (``GET /api/refresh`` on ``mopple``) and
its vector coverage (``GET /api/store/vectors``). It only reads: it never writes and never changes an app's settings.

For each running app (except ``mopple`` itself, and apps absorbed by another one, which are read with their host), all
apps in parallel and each app within a short budget:

1. the status tool the manifest names in ``x-family.status_tool``, called with ``{}`` through the agent contract;
2. every path the manifest names in ``x-family.status_path`` (a path, a list, or ``{lane: path}`` for named lanes);
3. otherwise the known status paths, ``GET /api/health`` then ``GET /api/status``, up to the first block. An app that
   hosts modules on its address (its answer lists ``modules: [{module, state}]``) is read module by module under
   ``/<module>/``, one lane per module that is on; modules that are off are named, not read.

A block is the value of ``knowledge``, ``knowledgeBackend`` or ``mopple_lanes`` (several lanes by name), at the top of
the answer or one level down. Keys are folded to snake_case (``meanOverlap`` -> ``mean_overlap``) and nested counters
(a ``read`` or ``publish`` object) are lifted into the lane. An app that answers without a block is ``no_block`` (it does
not read from the central memory), not an error; one that does not answer is ``unreachable``.

``GET /api/knowledge/status[?fresh=1]`` and the tool ``hub_knowledge_status {fresh?}`` answer the same report, cached
for a few seconds. See docs/facets/knowledge-status.md.
"""

from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from . import contract
from .facets import Facet, Request, deny_anonymous

TOOL_NAME = "hub_knowledge_status"
ROUTE = "/api/knowledge/status"
MOPPLE_APP = "mopple"
RUNNING_STATES = ("running", "foreign", "starting")
STAGES = ("local", "shadow", "mopple")
#: Status keys that hold a block, after folding to snake_case.
BLOCK_KEYS = ("knowledge", "knowledge_backend", "mopple_lanes")
LANES_KEYS = ("mopple_lanes", "lanes")
APP_BUDGET_S = 3.0          # all the attempts for one app together
REQUEST_TIMEOUT_S = 3.0     # one attempt may use what is left of the budget
#: Read when the manifest declares neither a status tool nor a status path, in this order.
KNOWN_STATUS_PATHS = ("/api/health", "/api/status")
#: Fields that mean the app reads knowledge (a lane with none of them only publishes).
READ_FIELDS = ("backend", "effective", "match", "comparisons", "mean_overlap", "mean_local_recall", "served_by_mopple",
               "fallbacks", "local_only", "dropped", "mopple_reachable", "last_fallback_reason", "last_mopple_ms")
PUBLISH_FIELDS = ("publish", "published", "pending", "refused")
MOPPLE_TIMEOUT_S = 3.0
CACHE_TTL_S = 5.0
STALE_AFTER_S = 2 * 86400.0
#: Every running app is read at the same time: with fewer workers than apps the report took one app budget per wave
#: (15 apps on 12 workers: two waves), and just after the Hub starts, when apps are slow to answer, that was enough to
#: miss the deadline of the pages that wait for it.
MAX_WORKERS = 48
#: An errors counter that has not grown for this long is history: the lane keeps the count, without the warning.
ERRORS_RECENT_S = 15 * 60.0
TEXT_LIMIT = 300

INT_FIELDS = ("comparisons", "errors", "dropped", "served_by_mopple", "fallbacks", "local_only", "published", "pending",
              "refused")
FLOAT_FIELDS = ("mean_overlap", "mean_local_recall", "last_mopple_ms")
TEXT_FIELDS = ("backend", "effective", "match", "last_error", "last_fallback_reason", "note")
BOOL_FIELDS = ("mopple_reachable",)
FIELDS = TEXT_FIELDS + INT_FIELDS + FLOAT_FIELDS + BOOL_FIELDS + ("publish",)
ALIASES = {"reachable": "mopple_reachable", "served": "served_by_mopple", "fallback_reason": "last_fallback_reason",
           "lasterror": "last_error", "effective_backend": "effective"}


def snake(key: Any) -> str:
    """``meanOverlap`` -> ``mean_overlap``, ``mopple-lanes`` -> ``mopple_lanes``."""
    text = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", str(key)).replace("-", "_").lower()
    return ALIASES.get(text, text)


def _text(value: Any) -> Optional[str]:
    if value is None or isinstance(value, (dict, list)):
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text[: TEXT_LIMIT - 1] + "\u2026" if len(text) > TEXT_LIMIT else text


def _int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, list):
        return len(value)
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return round(float(value), 4)
    except (TypeError, ValueError):
        return None


def _known(raw: dict[str, Any]) -> bool:
    return any(snake(k) in FIELDS for k in raw)

#: What a shadow comparison is worth: how many are needed to judge, and how much of the app's own answer the memory
#: has to find to be of any use (:data:`LOW_MATCH`) or to take its place (:data:`GOOD_MATCH`).
ENOUGH_COMPARISONS = 20
LOW_MATCH = 0.4
GOOD_MATCH = 0.75


def verdict(lane: dict[str, Any]) -> Optional[str]:
    """What the numbers of a reading lane mean: ``unused`` (set up and never asked), ``few`` (too early to tell),
    ``low`` (the memory finds little of what the app finds), ``partial``, ``ready`` (nearly the same: it can take over),
    or None when there is nothing to judge (a local lane, one that already reads from the memory, no figures)."""
    if lane.get("kind") != "read" or lane.get("stage") not in ("shadow", "mopple"):
        return None
    compared = lane.get("comparisons") or 0
    if not compared and not (lane.get("served_by_mopple") or 0) and not (lane.get("fallbacks") or 0):
        return "unused"
    found = [lane[name] for name in ("mean_overlap", "mean_local_recall") if lane.get(name) is not None]
    if lane["stage"] != "shadow" or not found:
        return None
    if compared < ENOUGH_COMPARISONS:
        return "few"
    return "low" if max(found) < LOW_MATCH else "partial" if max(found) < GOOD_MATCH else "ready"


def normalise_lane(raw: Any) -> dict[str, Any]:
    """One block (or one lane of ``mopple_lanes``) in the common shape: every field of :data:`FIELDS`, ``None`` when
    the app does not report it, plus ``stage`` (``local``/``shadow``/``mopple`` or ``None``), ``attention`` and
    :func:`verdict`."""
    flat: dict[str, Any] = {}
    nested: list[dict[str, Any]] = []
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, dict):
                nested.append(value)
            else:
                flat.setdefault(snake(key), value)
        for inner in nested:              # a ``read``/``shadow``/``publish`` object: its counters join the lane
            for key, value in inner.items():
                if not isinstance(value, dict):
                    flat.setdefault(snake(key), value)
    elif isinstance(raw, str):
        flat["backend"] = raw
    lane: dict[str, Any] = {}
    for name in TEXT_FIELDS:
        value = _text(flat.get(name))
        lane[name] = value.lower() if value and name in ("backend", "effective", "match") else value
    for name in INT_FIELDS:
        lane[name] = _int(flat.get(name))
    for name in FLOAT_FIELDS:
        lane[name] = _float(flat.get(name))
    reach = flat.get("mopple_reachable")
    lane["mopple_reachable"] = reach if isinstance(reach, bool) else None
    publish = flat.get("publish")
    lane["publish"] = publish if isinstance(publish, bool) else _text(publish)
    effective, backend = lane["effective"], lane["backend"]
    lane["stage"] = effective if effective in STAGES else backend if backend in STAGES else None
    reads = any(lane[name] is not None for name in READ_FIELDS)
    publishes = any(lane[name] is not None for name in PUBLISH_FIELDS)
    lane["kind"] = "read" if reads or not publishes else "publish"
    lane["unavailable"] = None
    # The errors counter is cumulative: one bad read last week keeps it above zero for ever. It only warns while the
    # current reading is not known to work; an app that says its last read went fine (reachable, and no error since
    # its last good read) keeps the count as history (``errors_past``), without the warning.
    last_ok = _parse_time(flat.get("last_ok") or flat.get("last_success") or flat.get("last_ok_at"))
    last_error_at = _parse_time(flat.get("last_error_at") or flat.get("last_error_ts"))
    recovered = (last_ok is not None and (last_error_at is None or last_ok >= last_error_at))
    lane["read_ok"] = (lane["mopple_reachable"] is True and (lane["last_error"] is None or recovered)) or (
        recovered and lane["mopple_reachable"] is not False)
    lane["errors_past"] = bool((lane["errors"] or 0) > 0 and lane["read_ok"])
    attention = []
    if (lane["errors"] or 0) > 0 and not lane["errors_past"]:
        attention.append("errors")
    if lane["mopple_reachable"] is False:
        attention.append("mopple_unreachable")
    if (lane["refused"] or 0) > 0:
        attention.append("refused")
    lane["attention"] = attention
    lane["verdict"] = verdict(lane)
    return lane


def _lanes(key: str, value: Any) -> list[dict[str, Any]]:
    """The lanes of one block: ``mopple_lanes`` holds several by name (an object or a list), the others one."""
    if key not in LANES_KEYS and isinstance(value, dict) and not _known(value):
        for k, v in value.items():        # ``knowledge: {lanes: {...}}``
            if snake(k) in LANES_KEYS and isinstance(v, (dict, list)):
                return _lanes(snake(k), v)
    if key in LANES_KEYS:
        items: list[tuple[str, Any]] = []
        if isinstance(value, dict):
            items = [(str(k), v) for k, v in value.items()]
        elif isinstance(value, list):
            for i, v in enumerate(value):
                name = (v.get("lane") or v.get("name") or v.get("id")) if isinstance(v, dict) else None
                items.append((str(name or i + 1), v))
        return [{"lane": name, **normalise_lane(v)} for name, v in items if isinstance(v, (dict, str))]
    return [{"lane": None, **normalise_lane(value)}]


def find_block(answer: Any) -> Optional[tuple[str, Any]]:
    """``(key, value)`` of the knowledge block in a status answer (top level, then one level down), or None."""
    if isinstance(answer, dict) and set(answer) <= {"ok", "tool", "result", "name"} and isinstance(answer.get("result"), dict):
        answer = answer["result"]
    if not isinstance(answer, dict):
        return None
    levels = [answer] + [v for v in answer.values() if isinstance(v, dict)]
    for level in levels:
        for want in BLOCK_KEYS:
            for key, value in level.items():
                if snake(key) == want and _looks_like_block(want, value):
                    return want, value
    return None


def _looks_like_block(key: str, value: Any) -> bool:
    """A stage name, an object with at least one known field, or lanes of such objects; another ``knowledge`` key
    (an outbox count, a list of stores) is not mistaken for one."""
    if isinstance(value, str):
        return value.strip().lower() in STAGES
    if isinstance(value, dict):
        if key not in LANES_KEYS:
            if _known(value):
                return True
            subs = [v for k, v in value.items() if snake(k) in LANES_KEYS and isinstance(v, (dict, list))]
            return any(_looks_like_block("lanes", v) for v in subs)
        return any(isinstance(v, dict) and _known(v) or isinstance(v, str) and v.strip().lower() in STAGES
                   for v in value.values())
    if isinstance(value, list):
        return key in LANES_KEYS and any(isinstance(v, dict) and _known(v) for v in value)
    return False


def _error_of(status: Optional[int], body: Any) -> str:
    if status is not None:
        return f"HTTP {status}"
    text = str(body.get("error") or body.get("transport") or "") if isinstance(body, dict) else ""
    return "timeout" if "timed out" in text.lower() or "timeout" in text.lower() else (text or "not reachable")


def _own_path(value: Any) -> Optional[str]:
    """A path on the app's own address (``/x/api/health``), never another host."""
    if not isinstance(value, str):
        return None
    path = value.strip()
    return path if path.startswith("/") and not path.startswith("//") and "://" not in path and " " not in path else None


def declared_paths(family: Any) -> list[tuple[Optional[str], str]]:
    """``x-family.status_path`` as ``[(lane name or None, path)]``: a path, a list of paths or ``{lane: path}``."""
    raw = family.get("status_path") if isinstance(family, dict) else None
    if isinstance(raw, dict):
        return [(str(name), path) for name, path in ((k, _own_path(v)) for k, v in raw.items()) if path]
    if isinstance(raw, (list, tuple)):
        paths = [p for p in (_own_path(v) for v in raw) if p]
        return [(None if len(paths) == 1 else p, p) for p in paths]
    path = _own_path(raw)
    return [(None, path)] if path else []


def host_modules(answer: Any) -> list[tuple[str, str]]:
    """``[(module, state)]`` of an app that hosts modules on its own address (``{modules: [{module, state}]}``,
    each module served under ``/<module>/``); empty for any other answer."""
    mods = answer.get("modules") if isinstance(answer, dict) else None
    if not isinstance(mods, list):
        return []
    out = []
    for m in mods:
        if isinstance(m, dict) and isinstance(m.get("module"), str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", m["module"]):
            out.append((m["module"], str(m.get("state") or "")))
    return out


def _block_of(body: Any, *, bare: bool = False) -> Optional[tuple[str, Any]]:
    found = find_block(body)
    if found is None and bare and isinstance(body, dict) and _known(body):
        return "knowledge", body            # a declared path may answer the block itself
    return found


def _named(lanes: list[dict[str, Any]], name: Optional[str]) -> list[dict[str, Any]]:
    if not name:
        return lanes
    return [{**lane, "lane": name if not lane["lane"] else f"{name} \u00b7 {lane['lane']}"} for lane in lanes]


def _unavailable(name: str, error: str) -> dict[str, Any]:
    return {"lane": name, **normalise_lane({}), "kind": "unavailable", "unavailable": error}


def probe_app(app: Any, *, budget: float = APP_BUDGET_S, timeout: float = REQUEST_TIMEOUT_S,
              call_tool: Callable[..., dict[str, Any]] = contract.call_app,
              request: Callable[..., tuple[Optional[int], Any]] = contract.app_request,
              clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """Read one app's knowledge block(s): ``{state: reading|no_block|unreachable, via, lanes, modules_off, error?}``.

    Order: the declared status tool, then every declared status path (``x-family.status_path``), then, when nothing was
    declared or found, the known status paths (:data:`KNOWN_STATUS_PATHS`), stopping at the first block. When one of
    those answers lists the modules the app hosts (``modules: [{module, state}]``), each module that is on is read the
    same way under ``/<module>/`` as a lane named after it; modules that are off are only named (``modules_off``)."""
    deadline = clock() + budget
    family = getattr(app, "family", None) or {}
    answered: list[str] = []
    errors: list[str] = []
    sources: list[str] = []                 # where the blocks came from

    def get(path: str) -> tuple[bool, Any]:
        left = deadline - clock()
        if left <= 0.05:
            errors.append("timeout")
            return False, None
        status, body = request(app, "GET", path, timeout=min(timeout, left))
        if status is not None and 200 <= status < 300:
            answered.append(f"GET {path}")
            return True, body
        errors.append(_text(_error_of(status, body)) or "not reachable")
        return False, None

    def done(lanes: list[dict[str, Any]], modules_off: list[str]) -> dict[str, Any]:
        if lanes:
            return {"state": "reading", "via": ", ".join(dict.fromkeys(sources or answered)), "lanes": lanes,
                    "modules_off": modules_off}
        if answered:
            return {"state": "no_block", "via": answered[0], "lanes": [], "modules_off": modules_off}
        return {"state": "unreachable", "via": None, "lanes": [], "modules_off": modules_off,
                "error": errors[-1] if errors else "not reachable"}

    tool = family.get("status_tool")
    if isinstance(tool, str) and tool.strip() and deadline - clock() > 0.05:
        res = call_tool(app, tool.strip(), {}, timeout=min(timeout, deadline - clock()), caller="hub")
        if res.get("ok"):
            answered.append(f"tool {tool.strip()}")
            found = _block_of(res.get("result"), bare=True)
            if found is not None:
                sources.append(f"tool {tool.strip()}")
                return done(_lanes(*found), [])
        else:
            message = str(res.get("error") or "")
            errors.append("timeout" if "timed out" in message.lower() or "timeout" in message.lower()
                          else (_text(message) or "not reachable"))

    declared = declared_paths(family)
    if declared:
        lanes: list[dict[str, Any]] = []
        for name, path in declared:
            ok, body = get(path)
            found = _block_of(body, bare=True) if ok else None
            if found is not None:
                sources.append(f"GET {path}")
                lanes += _named(_lanes(*found), name)
            elif name:
                lanes.append(_unavailable(name, "no block" if ok else errors[-1]))
        if any(lane["kind"] != "unavailable" for lane in lanes) or (lanes and answered):
            return done(lanes, [])

    for path in KNOWN_STATUS_PATHS:
        ok, body = get(path)
        if not ok:
            continue
        found = _block_of(body)
        if found is not None:
            sources.append(f"GET {path}")
            return done(_lanes(*found), [])
        modules = host_modules(body)
        if modules:
            lanes, off = [], []
            for module, state in modules:
                if state != "on":
                    off.append(module)
                    continue
                for sub in KNOWN_STATUS_PATHS:
                    sub_ok, sub_body = get(f"/{module}{sub}")
                    sub_found = _block_of(sub_body) if sub_ok else None
                    if sub_found is not None:
                        sources.append(f"GET /{module}{sub}")
                        lanes += _named(_lanes(*sub_found), module)
                        break
            return done(lanes, off)
    return done([], [])

def absorbed_host(family: Any) -> Optional[str]:
    """The id of the app that absorbed this one (``x-family.absorbed_by`` with ``standalone`` not true): such an app
    lives inside its host, answers through it, and is not read on its own. None for any other app."""
    if not isinstance(family, dict) or not isinstance(family.get("absorbed_by"), dict):
        return None
    absorbed = family["absorbed_by"]
    host = absorbed.get("id")
    if not isinstance(host, str) or not host.strip():
        return None
    return None if absorbed.get("standalone", family.get("standalone")) is True else host.strip()


# ---- the central memory ------------------------------------------------------------------------

def _parse_time(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        stamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.timestamp()


def normalise_refresh(body: Any, now: float) -> dict[str, Any]:
    """``GET /api/refresh`` of the central memory as ``{available, enabled, running, background, problems, sources,
    attention}``; each source ``{name, every_hours, due, last_run_at, last_ok, ok, status, stage, seconds, error, age_s,
    attention}``. A source is stale when its last good run is older than two days, or there is none."""
    if not isinstance(body, dict):
        return {"available": False, "sources": [], "problems": [], "attention": []}
    sources = []
    for raw in body.get("sources") or []:
        if not isinstance(raw, dict):
            continue
        run = raw.get("last_run") if isinstance(raw.get("last_run"), dict) else {}
        summary = run.get("summary") if isinstance(run.get("summary"), dict) else {}
        ok = run.get("ok") if isinstance(run.get("ok"), bool) else None
        status = (_text(summary.get("status")) or _text(run.get("status")) or "").lower()
        if not status and run:
            status = "skipped" if run.get("skipped") else "complete" if ok else "failed" if ok is False else ""
        last_ok = _text(raw.get("last_ok"))
        ok_at = _parse_time(last_ok)
        age = round(now - ok_at) if ok_at is not None else None
        attention = []
        interval = _float(raw.get("every_hours"))
        if status in ("conflict", "partial"):
            attention.append("refresh_conflict")
        elif ok is False:
            attention.append("refresh_failed")
        if age is None or age > STALE_AFTER_S:
            attention.append("refresh_stale")
        if (body.get("enabled") and raw.get("due") and ok_at is not None
                and interval and interval > 0 and now - ok_at > (interval + 2) * 3600):
            attention.append("refresh_long")
        sources.append({
            "name": _text(raw.get("name")) or "?", "every_hours": interval,
            "due": bool(raw.get("due")), "last_run_at": _text(run.get("finished") or run.get("started")),
            "last_ok": last_ok, "ok": ok, "status": status or None, "stage": _text(run.get("stage")),
            "seconds": _float(run.get("seconds")), "error": _text(run.get("error")) if ok is False else None,
            "age_s": age, "attention": attention,
        })
    background = body.get("background") if isinstance(body.get("background"), dict) else None
    problems = [p for p in body.get("problems") or [] if p] if isinstance(body.get("problems"), list) else []
    attention = []
    started = _parse_time(body.get("started_at"))
    if started is None and background and background.get("status") == "running":
        started = _parse_time(background.get("last_wake"))
    if body.get("running") and started is not None and now - started > 2 * 3600:
        attention.append("refresh_long")
    if background and str(background.get("status") or "") == "error":
        attention.append("refresh_error")
    if problems:
        attention.append("refresh_problems")
    return {
        "available": True, "enabled": bool(body.get("enabled")), "running": bool(body.get("running")),
        "background": {"status": _text(background.get("status")), "error": _text(background.get("error")),
                       "last_wake": _text(background.get("last_wake"))} if background else None,
        "problems": [_text(p.get("error") or p.get("name")) if isinstance(p, dict) else _text(p) for p in problems],
        "sources": sources, "attention": attention,
    }


def normalise_vectors(body: Any) -> dict[str, Any]:
    """``GET /api/store/vectors`` as ``{available, spaces: [{space, with_text, with_vector, percent, by_model}],
    filler, attention}``; ``with_vector`` counts the best-covered model of the space."""
    if not isinstance(body, dict):
        return {"available": False, "spaces": [], "filler": None, "attention": []}
    spaces = []
    coverage = body.get("coverage") if isinstance(body.get("coverage"), dict) else {}
    for space, raw in coverage.items():
        if not isinstance(raw, dict):
            continue
        with_text = _int(raw.get("with_text")) or 0
        models = raw.get("by_model") if isinstance(raw.get("by_model"), dict) else {}
        by_model = {str(k): _int(v) or 0 for k, v in models.items()}
        best = max(by_model.values(), default=0)
        spaces.append({"space": str(space), "with_text": with_text, "with_vector": best, "by_model": by_model,
                       "percent": round(100.0 * min(best, with_text) / with_text, 1) if with_text else None})
    raw_filler = body.get("filler") if isinstance(body.get("filler"), dict) else None
    filler = {"status": _text(raw_filler.get("status")), "embedded": _int(raw_filler.get("embedded")),
              "model": _text(raw_filler.get("model")), "error": _text(raw_filler.get("error"))} if raw_filler else None
    attention = ["vectors_error"] if filler and (filler["status"] == "error" or filler["error"]) else []
    return {"available": True, "spaces": spaces, "filler": filler, "attention": attention}

# ---- the facet ---------------------------------------------------------------------------------

class KnowledgeStatusFacet(Facet):
    id = "knowledge_status"
    ui_scripts = ("knowledge_status.js",)
    ui_deferred_tab = ("knowledge_status", "Memoria central", "Central memory", 71)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self._lock = threading.Lock()
        self._cache: Optional[tuple[float, dict[str, Any]]] = None
        self._central_lock = threading.Lock()
        self._central_cache: Optional[tuple[float, dict[str, Any]]] = None
        self.cache_ttl_s = CACHE_TTL_S
        self.app_budget_s = APP_BUDGET_S
        self.request_timeout_s = REQUEST_TIMEOUT_S
        self.mopple_timeout_s = MOPPLE_TIMEOUT_S
        self.call_tool: Callable[..., dict[str, Any]] = contract.call_app
        self.request: Callable[..., tuple[Optional[int], Any]] = contract.app_request
        self.clock: Callable[[], float] = time.time
        self.errors_recent_s = ERRORS_RECENT_S
        self._errors_seen: dict[str, tuple[int, float]] = {}     # app + lane -> (errors counted, when it last grew)
        self._errors_lock = threading.Lock()

    def _apps(self) -> tuple[list[tuple[Any, dict[str, Any]]], list[dict[str, Any]], Optional[tuple[Any, dict[str, Any]]],
                             list[dict[str, Any]]]:
        """(running apps to read, apps not running, the central memory, apps absorbed by another) from the snapshot."""
        snap = self.hub.snapshot()
        by_id = {a.get("id"): a for a in snap.get("apps", []) if isinstance(a, dict)}
        running, stopped, mopple, hosted = [], [], None, []
        for app in self.hub.apps:
            row = by_id.get(app.id) or {}
            url = row.get("url") or app.url
            target = replace(app, url=url) if url and url != app.url else app
            host = absorbed_host(app.family)
            if host:
                hosted.append({"id": app.id, "name": app.name, "host": host,
                               "state": row.get("state") or "down", "module_off": bool(row.get("hosted_off"))})
            elif app.id == MOPPLE_APP:
                mopple = (target, row)
            elif row.get("state") in RUNNING_STATES and target.url:
                running.append((target, row))
            else:
                stopped.append({"id": app.id, "name": app.name, "state": row.get("state") or "down"})
        return running, stopped, mopple, hosted

    def _app_row(self, app: Any, row: dict[str, Any]) -> dict[str, Any]:
        t0 = time.monotonic()
        try:
            res = probe_app(app, budget=self.app_budget_s, timeout=self.request_timeout_s,
                            call_tool=self.call_tool, request=self.request)
        except Exception as exc:  # noqa: BLE001
            res = {"state": "unreachable", "via": None, "lanes": [], "modules_off": [],
                   "error": _text(f"{type(exc).__name__}: {exc}")}
        attention = ["unreachable"] if res["state"] == "unreachable" else []
        for lane in res["lanes"]:
            self._judge_errors(app.id, lane)
            attention += [code for code in lane["attention"] if code not in attention]
        return {"id": app.id, "name": app.name, "url": row.get("ui_url") or row.get("url") or app.url,
                "app_state": row.get("state"), **res, "attention": attention, "ms": int((time.monotonic() - t0) * 1000)}

    def _judge_errors(self, app_id: str, lane: dict[str, Any]) -> None:
        """Tell new errors from the cumulative count. The panel remembers, per app and lane, the count it saw and when
        it last grew: a count that has not grown for :attr:`errors_recent_s` is history (``errors_past``, no warning),
        so one failure long ago does not keep the warning while reads work. ``errors_since`` is when it last grew."""
        errors = lane.get("errors") or 0
        key = f"{app_id}\x00{lane.get('lane') or ''}"
        now = self.clock()
        with self._errors_lock:                  # not self._lock: report() holds it while the apps are read
            seen = self._errors_seen.get(key)
            if errors <= 0:
                self._errors_seen.pop(key, None)
                return
            if seen is None or errors > seen[0]:
                grew_at = now
            else:
                grew_at = seen[1]
            self._errors_seen[key] = (errors, grew_at)
        lane["errors_since"] = grew_at
        if "errors" in lane["attention"] and now - grew_at >= self.errors_recent_s:
            lane["attention"] = [c for c in lane["attention"] if c != "errors"]
            lane["errors_past"] = True

    def _mopple(self, entry: Optional[tuple[Any, dict[str, Any]]], now: float) -> dict[str, Any]:
        if entry is None:
            return {"registered": False, "running": False, "refresh": None, "vectors": None, "attention": []}
        app, row = entry
        out: dict[str, Any] = {"registered": True, "id": app.id, "name": app.name,
                               "url": row.get("ui_url") or row.get("url") or app.url,
                               "running": row.get("state") in RUNNING_STATES and bool(app.url)}
        if not out["running"]:
            return {**out, "refresh": None, "vectors": None, "attention": ["mopple_down"]}
        errors: dict[str, str] = {}

        def read(path: str) -> Any:
            try:
                status, body = self.request(app, "GET", path, timeout=self.mopple_timeout_s)
            except Exception as exc:  # noqa: BLE001
                status, body = None, {"error": f"{type(exc).__name__}: {exc}"}
            if status is None or not 200 <= status < 300:
                errors[path] = _error_of(status, body)
                return None
            return body

        with ThreadPoolExecutor(max_workers=2) as pool:
            refresh_f, vectors_f = pool.submit(read, "/api/refresh"), pool.submit(read, "/api/store/vectors")
            refresh, vectors = refresh_f.result(), vectors_f.result()
        out["refresh"] = {**normalise_refresh(refresh, now), "error": errors.get("/api/refresh")}
        out["vectors"] = {**normalise_vectors(vectors), "error": errors.get("/api/store/vectors")}
        attention = ["mopple_unreachable_api"] if len(errors) == 2 else []
        out["attention"] = attention + out["refresh"]["attention"] + out["vectors"]["attention"]
        return out

    def central(self, fresh: bool = False) -> dict[str, Any]:
        """Only the central memory's own section (``mopple`` of the report: its refresh sources and vector coverage),
        without reading any other app: two requests to the memory, each within :data:`MOPPLE_TIMEOUT_S`. The front
        page reads the memory's freshness from here, so it never waits for the apps. Cached like the report."""
        with self._central_lock:
            cached = self._central_cache
            if cached and not fresh and time.monotonic() - cached[0] < self.cache_ttl_s:
                return cached[1]
            snap = self.hub.snapshot()
            row = next((a for a in snap.get("apps", []) if isinstance(a, dict) and a.get("id") == MOPPLE_APP), None)
            app = self.hub.get(MOPPLE_APP)
            entry = None
            if app is not None:
                url = (row or {}).get("url") or app.url
                entry = (replace(app, url=url) if url and url != app.url else app, row or {})
            data = self._mopple(entry, self.clock())
            self._central_cache = (time.monotonic(), data)
            return data

    def build(self) -> dict[str, Any]:
        """Read every running app and the central memory now (no cache)."""
        t0 = time.monotonic()
        now = self.clock()
        running, stopped, mopple, hosted = self._apps()
        with ThreadPoolExecutor(max_workers=max(4, min(MAX_WORKERS, len(running) + 1))) as pool:
            mopple_f = pool.submit(self._mopple, mopple, now)
            rows = list(pool.map(lambda pair: self._app_row(*pair), running))
            central = mopple_f.result()
        self._central_cache = (time.monotonic(), central)
        rows.sort(key=lambda r: (not r["attention"], str(r["name"]).lower()))
        stages = {stage: 0 for stage in STAGES}
        for r in rows:
            for stage in {lane["stage"] for lane in r["lanes"] if lane["stage"] and lane["kind"] == "read"}:
                stages[stage] += 1
        attention: list[dict[str, Any]] = []
        for r in rows:
            if r["state"] == "unreachable":
                attention.append({"app": r["id"], "name": r["name"], "code": "unreachable", "detail": r.get("error")})
            for lane in r["lanes"]:
                for code in lane["attention"]:
                    detail = lane["last_error"] if code == "errors" else None
                    attention.append({"app": r["id"], "name": r["name"], "lane": lane["lane"], "code": code,
                                      "detail": detail})
        name = central.get("name") or MOPPLE_APP
        for code in central["attention"]:
            attention.append({"app": MOPPLE_APP, "name": name, "code": code})
        for source in (central.get("refresh") or {}).get("sources") or []:
            for code in source["attention"]:
                attention.append({"app": MOPPLE_APP, "name": name, "source": source["name"], "code": code,
                                  "detail": source["error"] if code == "refresh_failed" else None})
        summary = {"running": len(rows), "stopped": len(stopped), "reading": sum(r["state"] == "reading" for r in rows),
                   "no_block": sum(r["state"] == "no_block" for r in rows),
                   "unreachable": sum(r["state"] == "unreachable" for r in rows), "stages": stages,
                   "publish_only": sum(bool(r["lanes"]) and all(x["kind"] == "publish" for x in r["lanes"]) for r in rows),
                   "hosted": len(hosted), "attention": len(attention)}
        return {"ok": True, "generated_at": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "took_ms": int((time.monotonic() - t0) * 1000), "apps": rows, "stopped": stopped, "hosted": hosted,
                "mopple": central,
                "summary": summary, "attention": attention, "stale_after_s": STALE_AFTER_S}

    def report(self, fresh: bool = False) -> dict[str, Any]:
        """The report, from a cache a few seconds old unless ``fresh``; concurrent callers share one build."""
        with self._lock:
            cached = self._cache
            if cached and not fresh and time.monotonic() - cached[0] < self.cache_ttl_s:
                return {**cached[1], "cached": True}
            data = self.build()
            self._cache = (time.monotonic(), data)
            return {**data, "cached": False}

    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE:
            return None
        return deny_anonymous(req) or self.report(fresh=req.q_bool("fresh"))

    def manifests_changed(self, app_ids: list[str]) -> None:
        """A manifest was read again (hosted apps, status paths and tools may have changed): build anew next time."""
        self._cache = None
        self._central_cache = None

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [{
            "name": TOOL_NAME,
            "description": "Central memory status: for every running app, where its knowledge searches are answered "
                           "from (local, shadow or the central memory), the shadow comparisons, the answers served by "
                           "the central memory and the falls back to local with the last reason, and errors; plus the "
                           "central memory's refresh sources and vector coverage. Read only. "
                           "Keywords: memoria central, conocimiento, sombra, refresco, vectores, mopple.",
            "inputSchema": {"type": "object", "properties": {
                "fresh": {"type": "boolean", "default": False,
                          "description": "Read the apps again instead of the report cached a few seconds ago."}},
                "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }]

    def handlers(self) -> dict[str, Any]:
        def hub_knowledge_status(args: dict[str, Any]) -> dict[str, Any]:
            fresh = args.get("fresh")
            if isinstance(fresh, str):
                fresh = fresh.strip().lower() in ("1", "true", "yes", "on")
            return self.report(fresh=bool(fresh))
        return {TOOL_NAME: hub_knowledge_status}


__all__ = ["KnowledgeStatusFacet", "absorbed_host", "declared_paths", "find_block", "host_modules", "normalise_lane", "normalise_refresh", "normalise_vectors", "probe_app",
           "snake"]
