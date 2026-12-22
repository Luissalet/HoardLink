"""Trying something for real and taking it back without a trace.

A trial is a conversion like any other; what it writes goes under its own session in the journal of each app. While it waits for the person nothing says it is
theirs: it is left out of the lineage and of what counts as used. **Keep** makes it a normal result. **Discard** takes away
only what the trial made: each app is asked to undo that session, then to delete the thing with the tool it declares
(``things[].discard`` in the manifest, or its ``<kind>_delete``), and then asked again whether it is gone. What was there
before the trial is never touched, also when the app answered with something it already had. What could not be taken away
is said, with its address.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
from typing import Any, Optional

from .. import fam_materials as fm
from ..ids import id_time
from .contract import app_request

logger = logging.getLogger("hoard_hub.can")

WAIT_S = 14 * 86400.0      # a trial nobody decides is kept as it is: nothing is deleted behind the person's back


#: How some apps take away what a trial leaves, until each says it in its manifest (``things[].discard``).
KNOWN = {
    ("cyrano", "reading"): ("listening_edit", {"reading_id": "$id", "action": "delete"}), ("cyrano", "transcript"): ("transcript_edit", {"transcript_id": "$id", "action": "delete"}),
    ("vulcan", "terrain"): ("gulliver_model_delete", {"model_id": "$id"}), ("links", "link"): ("delete_link", {"id": "$id"}), ("ledger", "tx"): ("delete_entry", {"id": "$id"}),
    ("gamerhoard", "game"): ("gamer_remove", {"id": "$id"}), ("talos", "recording"): ("scribe_delete", {"session_id": "$id"}),
    ("cookhoard", "recipe-draft"): ("recipe_draft_discard", {"draft_id": "$id"}),
    ("prospero", "asset"): ("studio_delete_assets", {"ids": ["$id"]}),
    **{("silver", kind): ("trash", {"kind": kind, "ids": ["$id"], "action": "trash"}) for kind in ("trainer", "gym", "league")},
}
#: And what empties it from there, for the ones that only leave it in a bin of their own.
THEN = {("silver", kind): {"action": "purge"} for kind in ("trainer", "gym", "league")}


def discard_tool(kind: str, declared: Any, tools: list[dict[str, Any]]) -> Optional[tuple[str, dict[str, Any]]]:
    """The tool that deletes a thing of ``kind``, with ``$id`` where its id goes; None when the app has no plain one."""
    if isinstance(declared, dict) and declared.get("tool") and isinstance(declared.get("args"), dict):
        return str(declared["tool"]), declared["args"]
    word = kind.replace("-", "_")
    for tool in tools:
        name, needed = str(tool.get("name") or ""), [a for a in tool.get("required") or [] if a not in ("reason", "confirm")]
        found = re.fullmatch(r"(?:[a-z0-9]+_)?([a-z0-9]+(?:_[a-z0-9]+)?)_(?:delete|remove|trash)|(?:delete|remove|trash)_([a-z0-9_]+)", name)
        named = (found.group(1) or found.group(2)) if found else ""
        if named and len(needed) == 1 and (named == word or word.startswith(named) and len(named) >= 3 or named.endswith("_" + word)):
            return name, {needed[0]: "$id"}
    return None


class Trials:
    def __init__(self, can: Any):
        self.can = can
        can._db.executescript("""
            CREATE TABLE IF NOT EXISTS trials (id TEXT PRIMARY KEY, key TEXT NOT NULL DEFAULT '', state TEXT NOT NULL, began REAL NOT NULL,
                known TEXT NOT NULL DEFAULT '[]', said TEXT NOT NULL DEFAULT '');
        """)
        self._lock = threading.Lock()

    # -- before ---------------------------------------------------------------------------------------------------------------
    def possible(self, route: Any) -> bool:
        """Whether what the route makes can be taken away again: a loose file always, a thing when its app can delete it."""
        for step in route.steps:
            if step.entry["into"] or step.entry["outside"]:
                return False
            if step.out.thing and self._tool(step.app, step.out.kind) is None:
                return False
        return bool(route.steps)

    def _tool(self, app: str, kind: str) -> Optional[tuple[str, dict[str, Any]]]:
        found = self.can.hub.get(app)
        things = ((found.family if found else {}) or {}).get("materials", {}).get("things") or []
        declared = next((t.get("discard") for t in things if isinstance(t, dict) and t.get("kind") == kind), None)
        tools = self.can.tools_of(app)
        known = KNOWN.get((app, kind))
        if not declared and known and any(t.get("name") == known[0] for t in tools):
            return known
        return discard_tool(kind, declared, tools)

    def begin(self, body: dict[str, Any], key: str) -> dict[str, Any]:
        materials = self.can.materials
        reg = materials.registry()
        apps = {p.split(":")[0] for p in str(body.get("route") or "").split(">") if ":" in p}
        for app in apps & set(reg.names):                             # what is there already, to know what is not ours
            if materials.status(app)["running"]:
                materials.refresh(app, full=True)
        known = [r["uri"] for app in apps for r in materials.rows("SELECT uri FROM things WHERE app=?", (app,))]
        begun = materials.runner.convert({**body, "trial": True})
        if begun.get("ok") and begun.get("id"):
            self.can._write("INSERT INTO trials(id, key, state, began, known) VALUES(?,?,?,?,?)", (begun["id"], key, "waiting", time.time(), json.dumps(known)))
            begun["trial"] = True
        return begun

    # -- after ----------------------------------------------------------------------------------------------------------------
    def row(self, flow_id: str) -> Optional[dict[str, Any]]:
        found = self.can._rows("SELECT id, key, state, began, known, said FROM trials WHERE id=?", (flow_id,))
        return dict(zip(("id", "key", "state", "began", "known", "said"), found[0])) if found else None

    def waiting(self) -> list[dict[str, Any]]:
        out = []
        for (flow_id, key, began) in self.can._rows("SELECT id, key, began FROM trials WHERE state='waiting' ORDER BY began DESC LIMIT 30"):
            job = self.can.materials.runner.conversion(flow_id)
            if time.time() - began > WAIT_S or not job.get("ok"):
                self._mark(flow_id, "kept")
                continue
            out.append({"id": flow_id, "key": key, "began": began, "state": job["state"], "title": job["title"], "result": job.get("result")})
        return out

    def quiet(self) -> set[str]:
        """The trials that are not told among what the agents have done: the ones that wait and the ones taken back."""
        return {i for (i,) in self.can._rows("SELECT id FROM trials WHERE state IN ('waiting','discarded')")}

    def _mark(self, flow_id: str, state: str, said: str = "") -> None:
        self.can._write("UPDATE trials SET state=?, said=? WHERE id=?", (state, said, flow_id))

    def settle(self, flow_id: str, keep: bool) -> dict[str, Any]:
        """Keep or discard the result of a trial."""
        with self._lock:
            row = self.row(flow_id)
            if row is None:
                return {"ok": False, "status": 404, "error": "that is not a trial"}
            if row["state"] != "waiting":
                return {"ok": True, "id": flow_id, "state": row["state"], "already": True}
            runner = self.can.materials.runner
            job, flow = runner.conversion(flow_id), runner.flows._get(flow_id)
            if job.get("state") in ("running", "waiting"):
                return {"ok": False, "status": 409, "error": "it has not finished yet"}
            if keep:
                if flow is not None:
                    flow["material"].pop("trial", None)
                    runner.flows._save(flow)
                    runner.flow_finished(flow)
                self._mark(flow_id, "kept")
                return {"ok": True, "id": flow_id, "state": "kept", "result": job.get("result")}
            left = self._take_away(row, flow) if flow is not None else []
            self._mark(flow_id, "left" if left else "discarded", "; ".join(x["title"] for x in left))
            if not left:
                runner.flows.drop(flow_id)
            return {"ok": not left, "id": flow_id, "state": "left" if left else "discarded", "left": left,
                    **({"error": "part of it could not be taken away"} if left else {})}

    def _take_away(self, row: dict[str, Any], flow: dict[str, Any]) -> list[dict[str, Any]]:
        materials, known, left = self.can.materials, set(json.loads(row["known"])), []
        made = [s.get("result") or {} for s in flow["steps"] if s.get("status") == "done"]
        for app in dict.fromkeys(m["app"] for m in made if m.get("uri")):
            self._undo_session(app, flow["flow_id"])
        for one in reversed(made):
            if one.get("uri") and not self._gone(one, known, row["began"], flow["flow_id"]):
                left.append({"uri": one["uri"], "title": one.get("title") or one["uri"], "app": one.get("app")})
            path = str(one.get("path") or "")
            if path and self._ours(path, flow["flow_id"], row["began"]):
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    left.append({"path": path, "title": os.path.basename(path), "error": str(exc)})
        shutil.rmtree(os.path.join(materials.folder, flow["flow_id"]), ignore_errors=True)
        return left

    def _undo_session(self, app_id: str, session: str) -> None:
        app = self.can.hub.get(app_id)
        if app is not None:
            app_request(self.can.hub.reachable(app), "POST", "/api/agent/undo", {"session": session, "confirm": True, "reason": "Prueba descartada"}, timeout=30.0)

    def take_away(self, uri: str, began: float, session: str, revision: str = "", reason: str = "No iba aquí") -> bool:
        """Delete one thing that an errand of the Hub made and the person has taken back, when the undo of its app does not reach
        it. Only if its id or its own date says it was born with the errand and it is still as the errand left it; False when it stays."""
        materials, ref = self.can.materials, fm.parse_uri(uri)
        if ref is None or not materials.status(ref.app)["running"]:
            return False
        now = materials.look(uri, fresh=True)
        if now is None:
            return True
        stamp = id_time(ref.id)
        if stamp:
            ours = stamp >= began - 5
        else:
            ours = bool(now.get("created")) and (fm.iso(now["created"]) or "") >= (fm.iso(began - 5) or "9")
        if not ours or revision and str(now.get("revision") or "") not in ("", revision):
            return False
        return self._gone({"uri": uri}, set(), began, session, reason)

    def _gone(self, one: dict[str, Any], known: set[str], began: float, session: str, reason: str = "Prueba descartada") -> bool:
        """Whether a thing the trial made is no longer there, deleting it when it is still there and it is ours."""
        materials, ref = self.can.materials, fm.parse_uri(one["uri"])
        if ref is None or any(form in known for form in ref.forms()):
            return True                                               # it was there before the trial: it stays, and nothing of ours is left
        now = materials.look(one["uri"], fresh=True)
        if now is None:
            return True
        born = fm.iso(now.get("created")) if now.get("created") else None
        if born and born < (fm.iso(began - 5) or ""):
            return True
        found = self._tool(ref.app, ref.kind)
        if found is None:
            return False
        tool, args = found
        takes = self._takes(ref.app, tool)                            # the person has just said it: what asks to be sure is told so
        sent = {**fm.fill(args, {"id": ref.id, "uri": ref.uri}), **({"confirm": True} if "confirm" in takes else {}), **({"reason": reason} if "reason" in takes else {})}
        answer = self.can.hub.call_app(ref.app, tool, sent, caller="hub", timeout=60.0, reason=reason, agent="hub", session=session)
        if not answer.get("ok"):
            logger.warning("%s could not delete %s: %s", ref.app, ref.uri, answer.get("error"))
        elif (ref.app, ref.kind) in THEN and tool == (KNOWN.get((ref.app, ref.kind)) or ("",))[0]:
            self.can.hub.call_app(ref.app, tool, {**sent, **THEN[(ref.app, ref.kind)]}, caller="hub", timeout=60.0, reason="Prueba descartada", agent="hub", session=session)
        return materials.look(one["uri"], fresh=True) is None

    def _takes(self, app: str, tool: str) -> set[str]:
        """The arguments a tool takes, asked to the app itself: what is kept of its catalogue only has the required ones."""
        try:
            now = self.can.hub.app_tools(app).get("tools") or []
        except Exception:  # noqa: BLE001
            now = []
        found = next((t for t in now if isinstance(t, dict) and t.get("name") == tool), None) or next((t for t in self.can.tools_of(app) if t.get("name") == tool), {})
        schema = found.get("inputSchema") or {}
        return {*(schema.get("properties") or {}), *(schema.get("required") or []), *(found.get("required") or [])}

    def _ours(self, path: str, flow_id: str, began: float) -> bool:
        """A file only when the trial wrote it: in its own folder, or in the data of an app and newer than the trial."""
        real = os.path.realpath(path)
        if real.startswith(os.path.realpath(os.path.join(self.can.materials.folder, flow_id)) + os.sep):
            return True
        try:
            fresh = os.stat(real).st_mtime >= began - 2
        except OSError:
            return False
        return fresh and any(real.startswith(os.path.realpath(a.data_dir) + os.sep) for a in self.can.hub.apps if a.data_dir)


__all__ = ["Trials", "discard_tool"]
