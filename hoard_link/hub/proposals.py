"""The proposals of every app in one list (facet ``proposals``): what agents want to change and waits for the person.

``GET /api/proposals`` and the tool ``hub_proposals`` join them. An app on this computer is read from its own store
(``<data>/proposals.db``, read only), so a stopped app counts too; an app that runs on another machine is asked in the
background and its last answer is kept. Deciding goes through the app (``proposal_decide``), which is started if it is
stopped: only the app writes its data. The contract is ``docs/commons/proposals.md``.

:func:`relay_mode` and :func:`check_call` carry the «as a proposal» mode through the Hub's proxy: an app that does not
keep proposals must refuse such a write, and one with an older copy of the shared code would apply it, so the Hub looks
at its catalogue first.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional
from urllib.parse import unquote

from ..atomic import write_text_atomic
from ..fam_proposals import BLOBS, CLOSED, IDLE_READY_S, OPEN, PENDING, READY, STORE_FILE, WITHDRAWN, Proposals, _iso, _mime, _public
from .changes_remote import record_folders
from .facets import Facet, Reply, Request, deny_anonymous

logger = logging.getLogger("hoard_hub.proposals")

ROUTE = "/api/proposals"
#: What a person does to a proposal from the Hub's pages, by the tool of the app that does it. ``changes`` puts what they chose in place of a change.
VERBS = {"decide": "proposal_decide", "why": "proposal_decide", "undo": "proposal_undo", "changes": "proposal_add"}
REMOTE_EVERY_S = 60.0
CATALOGUE_S = 120.0
STATUSES = (OPEN, READY, CLOSED, WITHDRAWN)


# ---------------------------------------------------------------------------------------------------------------------
# reading a store without its app
# ---------------------------------------------------------------------------------------------------------------------

def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=3.0)
    conn.row_factory = sqlite3.Row
    return conn


def _summary(row: sqlite3.Row, counts: dict[str, int], now: float) -> dict[str, Any]:
    status = row["status"]
    if status == OPEN and counts[PENDING] and row["updated_ts"] < now - IDLE_READY_S:
        status = READY                                    # its agent stopped without saying so
    return {"id": row["id"], "app": row["uri"].split("/")[2], "uri": row["uri"], "title": row["title"], "revision": row["revision"],
            "request": row["request"], "summary": row["summary"], "agent": row["agent"], "session": row["session"], "status": status,
            "counts": counts, "created_at": _iso(row["created_ts"]), "updated_at": _iso(row["updated_ts"]),
            "ready_at": _iso(row["ready_ts"] or (row["updated_ts"] if status == READY else None)), "url": row["url"]}


def _counts(conn: sqlite3.Connection, where: str = "", values: Iterable[Any] = ()) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for row in conn.execute(f"SELECT proposal_id, status, COUNT(*) AS c FROM changes {where} GROUP BY proposal_id, status", tuple(values)):
        entry = out.setdefault(row["proposal_id"], {"total": 0, "pending": 0, "kept": 0, "discarded": 0, "stale": 0})
        entry[row["status"]] = int(row["c"])
        entry["total"] += int(row["c"])
    return out


_NONE = {"total": 0, "pending": 0, "kept": 0, "discarded": 0, "stale": 0}


def read_store(path: Path, *, limit: int = 500) -> list[dict[str, Any]]:
    """The latest proposals of one store, without their changes."""
    conn = _connect(path)
    try:
        counts, now = _counts(conn), time.time()
        return [_summary(r, counts.get(r["id"], dict(_NONE)), now)
                for r in conn.execute("SELECT * FROM proposals ORDER BY COALESCE(ready_ts, updated_ts) DESC LIMIT ?", (limit,))]
    finally:
        conn.close()


def read_one(path: Path, pid: str) -> Optional[dict[str, Any]]:
    """One proposal of a store with its changes, as its app last left them."""
    conn = _connect(path)
    try:
        row = conn.execute("SELECT * FROM proposals WHERE id = ?", (pid,)).fetchone()
        if row is None:
            return None
        counts = _counts(conn, "WHERE proposal_id = ?", (pid,)).get(pid, dict(_NONE))
        changes = [_public(Proposals._change(r)) for r in conn.execute("SELECT * FROM changes WHERE proposal_id = ? ORDER BY n", (pid,))]
        return {"ok": True, **_summary(row, counts, time.time()), "changes": changes}
    finally:
        conn.close()


# ---------------------------------------------------------------------------------------------------------------------
# «as a proposal» through the proxy
# ---------------------------------------------------------------------------------------------------------------------

def relay_mode(arguments: Any, body: Optional[Mapping[str, Any]] = None, headers: Any = None) -> dict[str, Any]:
    """``arguments`` with the mode of the call (its body or ``X-Hoard-Mode`` / ``X-Hoard-Proposal``) as the reserved
    arguments every relay leaves alone."""
    args = dict(arguments) if isinstance(arguments, Mapping) else {}
    for key, header, argument in (("mode", "X-Hoard-Mode", "_mode"), ("proposal", "X-Hoard-Proposal", "_proposal")):
        value = (body or {}).get(key) or (headers.get(header) if headers is not None else None)
        if isinstance(value, str) and value.strip() and not args.get(argument):
            args[argument] = value.strip()[:80]
    return args


_catalogues: dict[str, tuple[float, bool, frozenset[str]]] = {}


def check_call(hub: Any, app: Any, tool: str, args: dict[str, Any]) -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
    """``(refusal or None, arguments to send)`` for a call that may ask to be a proposal."""
    if args.get("_mode") != "propose" and not args.get("_proposal"):
        return None, args
    known = _catalogues.get(app.id)
    if known is None or known[0] < time.monotonic() - CATALOGUE_S:
        listing = hub.app_tools(app.id)
        rows = [t for t in listing.get("tools") or [] if isinstance(t, dict)] if listing.get("ok") else []
        if not rows:
            return {"ok": False, "app": app.id, "tool": tool, "status": 409, "code": "proposals_unknown",
                    "error": f"The catalogue of {app.name} could not be read, so {tool} was not run as a proposal."}, args
        known = (time.monotonic(), any(t.get("name") == "proposal_open" for t in rows),
                 frozenset(str(t.get("name")) for t in rows if (t.get("annotations") or {}).get("readOnlyHint")))
        _catalogues[app.id] = known
    if known[1]:
        return None, args
    if tool in known[2]:
        return None, {k: v for k, v in args.items() if k not in ("_mode", "_proposal")}
    return {"ok": False, "app": app.id, "tool": tool, "status": 409, "code": "proposals_unsupported",
            "error": f"{app.name} does not keep proposals yet, so {tool} was not run.",
            "hint": "Tell the person what you would change, or repeat it without the proposal if they agree."}, args


# ---------------------------------------------------------------------------------------------------------------------
# the facet
# ---------------------------------------------------------------------------------------------------------------------

class ProposalsFacet(Facet):
    id = "proposals"

    def __init__(self, hub: Any) -> None:
        super().__init__(hub)
        self._lock = threading.Lock()
        self._read: dict[str, tuple[Any, float, list[dict[str, Any]]]] = {}
        self._kept = Path(hub.config.data_dir) / "proposals-remote.json"
        self._remote: dict[str, dict[str, Any]] = {}
        self._asking: set[str] = set()
        try:
            saved = json.loads(self._kept.read_text(encoding="utf-8"))
            self._remote = {str(k): v for k, v in saved.items() if isinstance(v, dict)} if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            pass

    # ------------------------------------------------------------------ where each app's proposals are
    def _away(self, app: Any) -> bool:
        """The app runs on another machine now, with its data there."""
        try:
            return self.hub._on_spark(app) is not None
        except Exception:  # noqa: BLE001 - the placement state is advisory here
            return False

    def _store(self, app: Any) -> Optional[Path]:
        return next((folder / STORE_FILE for folder in record_folders(app) if (folder / STORE_FILE).is_file()), None)

    def _local(self, path: Path) -> list[dict[str, Any]]:
        stat = path.stat()
        mark, now = (stat.st_mtime_ns, stat.st_size), time.time()
        with self._lock:
            known = self._read.get(str(path))
        if known is not None and known[0] == mark and now - known[1] < 30:
            return known[2]
        rows = read_store(path)
        with self._lock:
            self._read[str(path)] = (mark, now, rows)
        return rows

    def _has_them(self, app_id: str) -> bool:
        """Whether the app has proposals at all. Not knowing it, it is asked."""
        listed = self.hub.app_tools(app_id)
        rows = listed.get("tools") if listed.get("ok") else None
        return not isinstance(rows, list) or not rows or any(isinstance(t, dict) and t.get("name") == "proposal_list" for t in rows)

    def _ask(self, app_id: str) -> None:
        """Ask an app on another machine, in the background; its last answer serves meanwhile."""
        with self._lock:
            known = self._remote.get(app_id)
            if app_id in self._asking or known is not None and time.time() - float(known.get("asked") or 0) < REMOTE_EVERY_S:
                return
            self._asking.add(app_id)

        def work() -> None:
            try:
                if not self._has_them(app_id):
                    with self._lock:
                        self._remote[app_id] = {**self._remote.get(app_id, {}), "asked": time.time()}
                    return
                res = self.hub.call_app(app_id, "proposal_list", {"status": ",".join(STATUSES), "limit": 200}, timeout=20.0)
                found = (res.get("result") or {}).get("proposals") if res.get("ok") else None
                with self._lock:
                    entry = {**self._remote.get(app_id, {}), "asked": time.time()}
                    if isinstance(found, list):
                        entry.update(proposals=found, seen=time.time())
                    self._remote[app_id] = entry
                    text = json.dumps(self._remote, ensure_ascii=False)
                write_text_atomic(self._kept, text)
            except Exception:  # noqa: BLE001 - asked again later
                logger.debug("proposals of %s not read", app_id, exc_info=True)
            finally:
                with self._lock:
                    self._asking.discard(app_id)

        threading.Thread(target=work, name=f"proposals-{app_id}", daemon=True).start()

    def _everything(self) -> tuple[list[dict[str, Any]], dict[str, str]]:
        found: dict[str, dict[str, Any]] = {}
        errors: dict[str, str] = {}
        seen: set[str] = set()
        for app in self.hub.apps:
            rows: list[dict[str, Any]] = []
            away = self._away(app)
            if away:
                self._ask(app.id)
                with self._lock:
                    rows = list((self._remote.get(app.id) or {}).get("proposals") or [])
            path = None if away else self._store(app)
            if path is not None and str(path) not in seen:
                seen.add(str(path))
                try:
                    rows = self._local(path)
                except (OSError, sqlite3.Error) as error:
                    errors[app.id] = str(error)[:200]
            for row in rows:
                found.setdefault(str(row.get("id")), {**row, "app": row.get("app") or app.id, "_host": app.id, "_away": away})
        return list(found.values()), errors

    # ------------------------------------------------------------------ answers
    def list(self, args: Mapping[str, Any]) -> dict[str, Any]:
        status = args.get("status") or ""
        wanted = {s.strip() for s in (status.split(",") if isinstance(status, str) else status) if str(s).strip()} or {READY}
        app_id, uri = str(args.get("app") or ""), str(args.get("uri") or "")
        try:
            limit = max(1, min(int(args.get("limit") or 50), 500))
        except (TypeError, ValueError):
            limit = 50
        rows, errors = self._everything()
        rows = [r for r in rows if r["status"] in wanted and (not app_id or app_id in (r["app"], r["_host"])) and (not uri or r["uri"] == uri)]
        rows.sort(key=lambda r: str(r.get("ready_at") or r.get("updated_at") or ""), reverse=True)
        apps: dict[str, dict[str, int]] = {}
        for r in rows:
            entry = apps.setdefault(r["app"], {"proposals": 0, "pending": 0})
            entry["proposals"] += 1
            entry["pending"] += int((r.get("counts") or {}).get("pending") or 0)
        out = {"ok": True, "counts": {"proposals": len(rows), "pending": sum(a["pending"] for a in apps.values())}, "apps": apps,
               "proposals": [self._shown(r) for r in rows[:limit]]}
        if errors:
            out["errors"] = errors
        return out

    def _shown(self, row: dict[str, Any]) -> dict[str, Any]:
        app = self.hub.get(row["app"]) or self.hub.get(row["_host"])
        state = "remote" if row["_away"] else "running" if app is not None and self.hub._listening(app) else "stopped"
        name = str(getattr(app, "name", "") or row["app"])
        for tail in ("'s Hoard", "’s Hoard", " Hoard"):
            name = name.removesuffix(tail)
        return {**{k: v for k, v in row.items() if not k.startswith("_")}, "app_name": name, "app_state": state,
                "open": f"{row['uri']}#proposal:{row['id']}"}

    def count(self) -> dict[str, Any]:
        rows, _errors = self._everything()
        rows = [r for r in rows if r["status"] == READY]
        by_app: dict[str, int] = {}
        for r in rows:
            by_app[r["app"]] = by_app.get(r["app"], 0) + 1
        return {"ok": True, "proposals": len(rows), "pending": sum(int(r["counts"]["pending"]) for r in rows), "by_app": by_app}

    def _find(self, app_id: str, pid: str) -> tuple[Any, Optional[dict[str, Any]]]:
        """The app that answers for a proposal: the one named, the one its address says or the one that hosts it."""
        rows, _errors = self._everything()
        row = next((r for r in rows if r["id"] == pid and (not app_id or app_id in (r["app"], r["_host"]))), None)
        app = self.hub.get(row["_host"]) if row is not None else self.hub.get(app_id) if app_id else None
        return app, row

    def one(self, app_id: str, pid: str) -> dict[str, Any]:
        """A proposal with its changes: checked by its app when it runs, as it was left when it does not."""
        app, row = self._find(app_id, pid)
        if app is None:
            return {"ok": False, "status": 404, "code": "not_found", "error": f"There is no proposal {pid}."}
        if self._away(app) or self.hub._listening(app):
            res = self._relay(app, "proposal_get", {"proposal": pid})
            if res.get("ok") or res.get("code") == "not_found":
                return res
        path = self._store(app)
        try:
            found = read_one(path, pid) if path is not None else None
        except sqlite3.Error as error:
            return {"ok": False, "status": 503, "code": "unavailable", "error": f"The proposals of {app.name} could not be read: {error}"}
        if found is None:
            return {"ok": False, "status": 404, "code": "not_found", "error": f"There is no proposal {pid}."}
        return {**found, "checked": False}

    def _relay(self, app: Any, tool: str, args: dict[str, Any], who: str = "hub") -> dict[str, Any]:
        res = self.hub.call_app(app.id, tool, args, caller="hub", agent=who, timeout=120.0)
        result = res.get("result")
        if res.get("ok") and isinstance(result, dict):
            return {"ok": True, **result}
        return {"ok": False, "status": int(res.get("status") or 502), "code": res.get("code") or "app_error",
                "error": res.get("error") or f"{app.name} did not answer."}

    def act(self, tool: str, app_id: str, pid: str, args: dict[str, Any], who: str) -> dict[str, Any]:
        """Decide or undo in the app that owns the data, starting it when it is stopped."""
        app, _row = self._find(app_id, pid)
        if app is None:
            return {"ok": False, "status": 404, "code": "not_found", "error": f"There is no proposal {pid}."}
        if not self._away(app) and self.hub._listening(app) is False:
            started = self.hub.start(app.id, wait=True)
            if not started.get("ok"):
                return {"ok": False, "status": 503, "code": "app_down",
                        "error": f"{app.name} could not be started, so nothing was changed. {started.get('error') or ''}".strip()}
        out = self._relay(app, tool, {"proposal": pid, **{k: v for k, v in args.items() if v not in (None, "", [])}}, who)
        with self._lock:
            self._read.clear()
            if app.id in self._remote:
                self._remote[app.id]["asked"] = 0
        return out

    # ------------------------------------------------------------------ routes
    def get(self, req: Request) -> Optional[Any]:
        if req.path == ROUTE + ".js":
            from ..proposals_element import PROPOSALS_JS
            return Reply(body=PROPOSALS_JS.encode("utf-8"), content_type="application/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        parts = [unquote(p) for p in req.path[len(ROUTE):].split("/") if p]
        if not parts:
            return self.list({k: req.q(k) for k in ("status", "app", "uri", "limit")})
        if parts == ["count"]:
            return self.count()
        if len(parts) == 1:                      # an app's own list, so that <hoard-proposal endpoint="/api/proposals/cicero"> works here
            return self.list({"app": parts[0], "uri": req.q("uri"), "status": req.q("status") or f"{OPEN},{READY}", "limit": req.q("limit")})
        if len(parts) == 3 and parts[1] == "blob":
            return self.blob(parts[0], parts[2], req.q("mime"))
        return self.one(parts[0], parts[1]) if len(parts) == 2 else None

    def blob(self, app_id: str, sha: str, mime: Any = "") -> Any:
        """A proposed file, from the app's own folder: also when the app is stopped."""
        app = self.hub.get(app_id) if re.fullmatch(r"[0-9a-f]{64}", sha) else None
        file = next((folder / BLOBS / sha for folder in record_folders(app) if (folder / BLOBS / sha).is_file()), None)
        if file is None:
            return {"ok": False, "status": 404, "code": "not_found", "error": "That file is no longer kept."}
        return Reply(body=file.read_bytes(), content_type=_mime(mime), headers={"Cache-Control": "private, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff",
                                                                                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        parts = [unquote(p) for p in req.path[len(ROUTE):].split("/") if p]
        body = req.body if isinstance(req.body, dict) else {}
        if len(parts) != 3 or parts[2] not in VERBS:
            return {"ok": False, "status": 404, "error": "Not found."}
        who = req.caller()
        fields = {"decide": ("keep", "discard", "why"), "why": ("why", "changes")}.get(parts[2], ("changes",))
        return self.act(VERBS[parts[2]], parts[0], parts[1], {k: body.get(k) for k in fields}, "person" if who == "ui" or body.get("by") == "person" else str(who))

    # ------------------------------------------------------------------ tools
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        ids = {"description": "Change ids or numbers, or \"all\".",
               "anyOf": [{"type": "array", "items": {"anyOf": [{"type": "string"}, {"type": "integer"}]}}, {"type": "string", "enum": ["all"]}]}
        app = {"type": "string", "description": "The app's id; it can be left out."}
        pid = {"type": "string", "description": "The proposal's id."}
        rows = [
            ("hub_proposals", "List what agents propose to change in every app and waits for the person, also in stopped apps.\n"
             "Propuestas pendientes de todas las apps, con cuántos cambios quedan.",
             {"app": app, "uri": {"type": "string"}, "status": {"type": "string", "description": "ready (default), open, closed, withdrawn; several with commas."},
              "limit": {"type": "integer", "minimum": 1, "maximum": 500}}, [], True),
            ("hub_proposal_get", "Read one proposal with its changes.\nLeer una propuesta de cualquier app.", {"app": app, "proposal": pid}, ["proposal"], True),
            ("hub_proposal_decide", "Keep or discard changes of a proposal when the person says which ones; a stopped app is started.\n"
             "Conservar o descartar cambios.", {"app": app, "proposal": pid, "keep": ids, "discard": ids,
                                                "why": {"type": "string", "maxLength": 400, "description": "The reason they gave, in their words."}}, ["proposal"], False),
            ("hub_proposal_undo", "Take back the last decision of a proposal, or that of the given changes.\nDeshacer una decisión.",
             {"app": app, "proposal": pid, "changes": ids}, ["proposal"], False),
        ]
        return [{"name": name, "description": text, "inputSchema": {"type": "object", "properties": props, "required": need, "additionalProperties": False},
                 "annotations": {"readOnlyHint": read, "destructiveHint": False, "idempotentHint": read, "openWorldHint": False}}
                for name, text, props, need, read in rows]

    def handlers(self) -> dict[str, Any]:
        def text(a: Mapping[str, Any], key: str) -> str:
            return str(a.get(key) or "")

        return {"hub_proposals": self.list,
                "hub_proposal_get": lambda a: self.one(text(a, "app"), text(a, "proposal")),
                "hub_proposal_decide": lambda a: self.act("proposal_decide", text(a, "app"), text(a, "proposal"),
                                                          {"keep": a.get("keep"), "discard": a.get("discard"), "why": a.get("why")}, "hub-tool"),
                "hub_proposal_undo": lambda a: self.act("proposal_undo", text(a, "app"), text(a, "proposal"), {"changes": a.get("changes")}, "hub-tool")}
