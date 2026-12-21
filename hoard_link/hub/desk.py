"""The Desk: how a person arranges their things on the Hub's front page, and how that page looked on another day.

The things themselves belong to the apps and are kept by the ``materials`` facet. This facet keeps only what the person
decides about them (projects, what goes in each, what stays off the page) and a line every time a thing changes, so the
page can be shown as it was on any day. Both live in ``<data>/desk.db`` and answer with every app stopped.

**Projects.** An app may say which project a thing belongs to; the page joins those by name. Moving a thing here wins over
what its app says. A project made here has no app behind it; ``uri`` links it to one that does.

**Earlier days.** Each row of ``history`` is one state of one thing, valid from ``ts`` until the next one. The first time a
thing is seen its row carries the thing's own date, so days before this file existed show what was already there.

**Bringing something back** never writes over what the person has now. The nightly backup that holds that state is unpacked
in a folder of its own, a second copy of the app is opened on it (without a window and without a way to reach this Hub), the
thing is exported and saved apart, or proposed as changes on the live thing to keep one by one.

``GET /api/desk`` · ``POST /api/desk/place|project|order|hide|undo|title`` · ``GET /api/desk/timeline?days=&until=`` ·
``GET /api/desk/at?day=`` · ``GET /api/desk/versions?uri=`` · ``POST /api/desk/recover {uri, day, as}`` ·
``GET /api/desk/recover?id=`` · ``POST /api/desk/recover/open {id}``
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from ..sqlkit import Database, dumps, loads
from . import contract, desktop, isolated_apps, procs
from .facets import Facet, Request, deny_anonymous, deny_unless_hub
from .loopback_ports import free_loopback_ports

logger = logging.getLogger("hoard_hub.desk")

MIGRATIONS = ["""
CREATE TABLE projects (id TEXT PRIMARY KEY, title TEXT NOT NULL, uri TEXT, position REAL, archived INTEGER NOT NULL DEFAULT 0,
                       aliases TEXT NOT NULL DEFAULT '[]', created REAL NOT NULL);
CREATE TABLE placements (uri TEXT PRIMARY KEY, project TEXT, at REAL NOT NULL);
CREATE TABLE hidden (key TEXT PRIMARY KEY, what TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE history (id INTEGER PRIMARY KEY, uri TEXT NOT NULL, app TEXT NOT NULL, kind TEXT NOT NULL, type TEXT NOT NULL,
                      title TEXT NOT NULL, summary TEXT, project TEXT, revision TEXT, updated REAL, ts REAL NOT NULL, gone INTEGER NOT NULL DEFAULT 0);
CREATE INDEX history_uri ON history(uri, ts);
CREATE INDEX history_ts ON history(ts);
CREATE TABLE undo (id TEXT PRIMARY KEY, steps TEXT NOT NULL, at REAL NOT NULL);
"""]
#: Saves of the same thing closer than this are one state: a chapter saves itself every few seconds.
SAME_STATE_S = 1800
#: A second copy of an app stays open this long after its last use: several things of one day come back in one go.
IDLE_COPY_S = 180
START_COPY_S = 90
MAX_DAYS = 400
EXTENSIONS = {"text/markdown": "md", "text/plain": "txt", "text/html": "html", "document/docx": "docx", "document/pdf": "pdf"}


def fold(text: Any) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(text or "")) if not unicodedata.combining(c)).lower().strip()


def seconds(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def day_end(day: str) -> float:
    """The first instant of the next day, in this computer's time."""
    return (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).timestamp()


def _no(error: str, status: int = 400) -> dict[str, Any]:
    es, _, en = error.partition(" / ")
    return {"ok": False, "status": status, "error": {"es": es, "en": en or es}}


class DeskFacet(Facet):
    id = "desk"

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.dir = Path(hub.config.data_dir) / "desk"
        self.db = Database(Path(hub.config.data_dir) / "desk.db", migrations=MIGRATIONS)
        self._jobs: dict[str, dict[str, Any]] = {}
        self._copies: dict[tuple[str, str], dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._closed = threading.Event()
        self._off: Any = None

    # -- life ----------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        things = self.hub.facet("materials")
        if things is None or not hasattr(things, "on_change"):
            return
        self._off = things.on_change(self.note)
        threading.Thread(target=self._first, args=(things,), name="hub-desk-first", daemon=True).start()

    def close(self) -> None:
        self._closed.set()
        if self._off:
            self._off()
        for key in list(self._copies):
            self._shut(key)
        self.db.close()

    def _first(self, things: Any) -> None:
        shutil.rmtree(self.dir / "copies", ignore_errors=True)
        try:
            self.note(things.all_rows())
        except Exception:  # noqa: BLE001 - the page works without its past
            if not self._closed.is_set():
                logger.exception("the history of the things could not be read")
        while not self._closed.wait(30):
            for key, copy in list(self._copies.items()):
                if copy.get("url") and time.time() - copy["used"] > IDLE_COPY_S:
                    self._shut(key)

    # -- the past --------------------------------------------------------------------------------------------------------
    def note(self, rows: list[dict[str, Any]]) -> None:
        """One line per new state. Called by the refresh with what changed, and once at start with everything."""
        now, known = time.time(), {}
        uris = [str(r.get("uri")) for r in rows]
        for i in range(0, len(uris), 400):
            part = uris[i:i + 400]
            for row in self.db.query("SELECT h.* FROM history h JOIN (SELECT uri, MAX(id) AS last FROM history WHERE uri IN "
                                     f"({','.join('?' * len(part))}) GROUP BY uri) l ON l.last=h.id", part):
                known[row["uri"]] = row
        added = False
        with self.db.tx():
            for r in rows:
                last, gone = known.get(r["uri"]), bool(r.get("gone"))
                project = dumps(r["project"]) if r.get("project") else None
                values = (str(r.get("title") or ""), str(r.get("summary") or ""), project, str(r.get("revision") or ""))
                if last is not None and bool(last["gone"]) == gone and (last["title"], last["summary"] or "", last["project"], last["revision"] or "") == values:
                    continue
                if last is None and gone:
                    continue
                dated = seconds(r.get("updated"))
                ts = now if gone or not 0 < dated <= now else dated
                if last is not None:
                    ts = max(ts, last["ts"] + 0.001)
                added = True
                if last is not None and not gone and not last["gone"] and ts - last["ts"] < SAME_STATE_S and now - last["ts"] < SAME_STATE_S:
                    self.db.execute("UPDATE history SET title=?, summary=?, project=?, revision=?, updated=? WHERE id=?", (*values, dated, last["id"]))
                    continue
                self.db.execute("INSERT INTO history(uri, app, kind, type, title, summary, project, revision, updated, ts, gone) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                (r["uri"], r["app"], r["kind"], r.get("type") or "data", *values, dated or ts, ts, int(gone)))
        if added:
            self.hub.events.emit("things.changed", {"things": len(rows)}, source="hub")

    def _snapshots(self) -> list[dict[str, Any]]:
        try:
            return self.hub.backups.list_snapshots()
        except Exception:  # noqa: BLE001 - no backups is an answer
            return []

    @staticmethod
    def _copy_of(snapshots: list[dict[str, Any]], app: str, since: float, until: float, day: float) -> Optional[dict[str, Any]]:
        """The backup that holds a state valid from ``since`` until ``until``: one taken in between has it exactly; failing
        that, the last one of that day or before, which may hold an earlier state."""
        usable = [s for s in snapshots if app in s["usable_apps"]]
        inside = [s for s in usable if since <= s["ts"] < until]
        if inside:
            return {"id": inside[0]["id"], "ts": inside[0]["ts"], "exact": True}
        before = [s for s in usable if s["ts"] < day]
        return {"id": before[-1]["id"], "ts": before[-1]["ts"], "exact": False} if before else None

    def _now(self) -> dict[str, dict[str, Any]]:
        things = self.hub.facet("materials")
        return {r["uri"]: r for r in things.all_rows()} if things is not None and hasattr(things, "all_rows") else {}

    def at(self, day: str) -> dict[str, Any]:
        """Every thing as it was at the end of ``day`` (YYYY-MM-DD)."""
        try:
            end = day_end(str(day or ""))
        except ValueError:
            return _no("El día va como 2026-12-18 / The day goes as 2026-12-18")
        rows = self.db.query("SELECT h.*, (SELECT MIN(n.ts) FROM history n WHERE n.uri=h.uri AND n.ts>=?) AS next FROM history h JOIN "
                             "(SELECT uri, MAX(ts) AS last FROM history WHERE ts<? GROUP BY uri) l ON l.uri=h.uri AND l.last=h.ts ORDER BY h.updated DESC", (end, end))
        now, snapshots, out, seen = self._now(), self._snapshots(), [], set()
        for r in rows:
            if r["gone"] or r["uri"] in seen:
                continue
            seen.add(r["uri"])
            current = now.get(r["uri"])
            state = "gone" if current is None else "same" if (current.get("revision") or "") == (r["revision"] or "") and r["next"] is None else "changed"
            out.append({"uri": r["uri"], "app": r["app"], "kind": r["kind"], "type": r["type"], "title": r["title"], "summary": r["summary"],
                        "project": loads(r["project"]) if r["project"] else None, "updated": iso(r["updated"] or r["ts"]), "revision": r["revision"], "now": state,
                        "copy": None if state == "same" else self._copy_of(snapshots, r["app"], r["ts"], r["next"] or float("inf"), end)})
        return {"ok": True, "day": day, "things": out, "since": self._since()}

    def _since(self) -> Optional[str]:
        """The day this record began. Before it, days are drawn from the dates the apps give."""
        ts = self.db.get_setting("since")
        if ts is None:
            ts = time.time()
            self.db.set_setting("since", ts)
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d")

    def timeline(self, days: int = 21, until: str = "") -> dict[str, Any]:
        """What changed each day, by hour, and which days have a backup."""
        days = max(1, min(MAX_DAYS, int(days or 21)))
        try:
            end = day_end(until) if until else day_end(datetime.now().strftime("%Y-%m-%d"))
        except ValueError:
            return _no("El día va como 2026-12-18 / The day goes as 2026-12-18")
        first = datetime.fromtimestamp(end) - timedelta(days=days)
        table = {}
        for i in range(days):
            day = (first + timedelta(days=i)).strftime("%Y-%m-%d")
            table[day] = {"day": day, "n": 0, "hours": [0] * 24, "copy": False}
        hidden = {r["key"] for r in self.db.query("SELECT key FROM hidden WHERE what='kind'")}
        for r in self.db.query("SELECT ts, app, kind FROM history WHERE ts>=? AND ts<?", (first.timestamp(), end)):
            if f"{r['app']}/{r['kind']}" in hidden:
                continue
            when = datetime.fromtimestamp(r["ts"])
            row = table.get(when.strftime("%Y-%m-%d"))
            if row:
                row["n"] += 1
                row["hours"][when.hour] += 1
        for s in self._snapshots():
            row = table.get(datetime.fromtimestamp(s["ts"] or 0).strftime("%Y-%m-%d"))
            if row and s["usable_apps"]:
                row["copy"] = True
        return {"ok": True, "since": self._since(), "days": list(table.values())}

    def versions(self, uri: str) -> dict[str, Any]:
        rows = self.db.query("SELECT * FROM history WHERE uri=? ORDER BY ts DESC LIMIT 60", (uri,))
        snapshots, out, until = self._snapshots(), [], float("inf")
        for i, r in enumerate(rows):
            out.append({"day": datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d"), "ts": r["ts"], "title": r["title"], "summary": r["summary"], "revision": r["revision"],
                        "gone": bool(r["gone"]), "current": i == 0 and not r["gone"], "copy": self._copy_of(snapshots, r["app"], r["ts"], until, r["ts"] + 86400)})
            until = r["ts"]
        return {"ok": True, "uri": uri, "versions": out, **self._can(uri)}

    def _can(self, uri: str) -> dict[str, bool]:
        """What its app lets the desk do with the thing: propose changes and give it another title. Asked while the app runs and
        kept by kind, so a stopped app is not started to know it."""
        found = re.match(r"hoard://([\w-]+)/([\w-]+)/", uri)
        app = self.hub.get(found[1]) if found else None
        if app is None:
            return {"can_propose": False, "can_title": False}
        key = f"can:{found[1]}/{found[2]}"
        if self.hub.app_status(app).get("state") == "running":
            status, got = contract.app_request(app, "GET", "/api/family/proposals/document?whole=1&uri=" + quote(uri, safe=""), timeout=4)
            if status is not None:
                doc = got.get("document") if status == 200 and isinstance(got, dict) and got.get("ok") else None
                can = {"can_propose": doc is not None, "can_title": isinstance(doc, dict) and isinstance(doc.get("title"), str)}
                if self.db.get_setting(key) != can:
                    self.db.set_setting(key, can)
                return can
        return self.db.get_setting(key) or {"can_propose": False, "can_title": False}

    # -- arranging ---------------------------------------------------------------------------------------------------------
    def desk(self) -> dict[str, Any]:
        projects = [{"id": r["id"], "title": r["title"], "uri": r["uri"], "position": r["position"], "archived": bool(r["archived"]), "aliases": loads(r["aliases"], [])}
                    for r in self.db.query("SELECT * FROM projects ORDER BY position IS NULL, position, created")]
        hidden = self.db.query("SELECT key, what FROM hidden ORDER BY at DESC")
        return {"ok": True, "projects": projects, "placements": {r["uri"]: r["project"] for r in self.db.query("SELECT uri, project FROM placements")},
                "hidden": [r["key"] for r in hidden if r["what"] == "uri"], "quiet": [r["key"] for r in hidden if r["what"] == "kind"]}

    def _done(self, steps: list[list[Any]], **extra: Any) -> dict[str, Any]:
        """Remember how to undo it, tell the open pages, and answer with the desk as it is now."""
        key = secrets.token_hex(6)
        self.db.execute("INSERT INTO undo(id, steps, at) VALUES (?,?,?)", (key, dumps(steps), time.time()))
        self.db.execute("DELETE FROM undo WHERE at<?", (time.time() - 86400 * 30,))
        self.hub.events.emit("desk.changed", {}, source="hub")
        return {"ok": True, "undo": key, "desk": self.desk(), **extra}

    def _project_row(self, project: Any, title: Any = "", uri: Any = None) -> Optional[str]:
        """The id of a project: one of ours, or a new row for one that only an app had."""
        if project:
            row = self.db.one("SELECT id FROM projects WHERE id=?", (str(project),))
            if row:
                return row["id"]
        name = " ".join(str(title or "").split())[:160]
        if not name:
            return None
        for r in self.db.query("SELECT id, title, aliases FROM projects WHERE archived=0"):
            if fold(name) in {fold(r["title"]), *map(fold, loads(r["aliases"], []))}:
                return r["id"]
        key = secrets.token_hex(5)
        self.db.execute("INSERT INTO projects(id, title, uri, created) VALUES (?,?,?,?)", (key, name, uri or None, time.time()))
        return key

    @staticmethod
    def _uris(value: Any) -> list[str]:
        value = [value] if isinstance(value, str) else value if isinstance(value, list) else []
        return [u for u in dict.fromkeys(value) if isinstance(u, str) and u.startswith("hoard://")][:5000]

    def _place(self, uris: list[str], project: Optional[str]) -> list[list[Any]]:
        steps = []
        for uri in uris:
            old = self.db.one("SELECT project FROM placements WHERE uri=?", (uri,))
            steps.append(["place", uri, old["project"] if old else None, old is not None])
            self.db.execute("INSERT INTO placements(uri, project, at) VALUES (?,?,?) ON CONFLICT(uri) DO UPDATE SET project=excluded.project, at=excluded.at", (uri, project, time.time()))
        return steps

    def place(self, args: dict[str, Any]) -> dict[str, Any]:
        """Put things in a project (by id, or by name: it is created if it is new), or in none."""
        uris = self._uris(args.get("uris") or args.get("uri"))
        if not uris:
            return _no("Di qué cosas / Say which things")
        with self.db.tx():
            wanted = args.get("project")
            before = {r["id"] for r in self.db.query("SELECT id FROM projects")}
            project = self._project_row(wanted, args.get("title"), args.get("uri_of_project") or args.get("uri")) if wanted or args.get("title") else None
            if (wanted or args.get("title")) and not project:
                return _no("Ese proyecto no existe / That project does not exist", 404)
            steps = ([["project", project, None]] if project and project not in before else []) + self._place(uris, project)
        return self._done(steps, project=project)

    def project(self, args: dict[str, Any]) -> dict[str, Any]:
        """Create, rename, link or dissolve a project. ``from`` names one that only the apps have: it gets a row here."""
        with self.db.tx():
            known = args.get("id") and self.db.one("SELECT id FROM projects WHERE id=?", (str(args["id"]),))
            if args.get("id") and not known:
                return _no("Ese proyecto no existe / That project does not exist", 404)
            if not known and args.get("remove") and not args.get("from"):
                return _no("Di qué proyecto / Say which project")
            before = {r["id"] for r in self.db.query("SELECT id FROM projects")}
            key = known["id"] if known else self._project_row(None, args.get("from") or args.get("title"), args.get("uri"))
            if not key:
                return _no("Ponle nombre / Give it a name")
            row = self.db.one("SELECT * FROM projects WHERE id=?", (key,))
            steps: list[list[Any]] = [["project", key, None if key not in before else dict(row)]]
            title = " ".join(str(args.get("title") or "").split())[:160]
            if title and title != row["title"]:
                aliases = list(dict.fromkeys([*loads(row["aliases"], []), row["title"]]))
                self.db.execute("UPDATE projects SET title=?, aliases=? WHERE id=?", (title, dumps(aliases), key))
            if args.get("uri"):
                self.db.execute("UPDATE projects SET uri=? WHERE id=?", (str(args["uri"]), key))
            if args.get("remove"):
                self.db.execute("UPDATE projects SET archived=1 WHERE id=?", (key,))
                for r in self.db.query("SELECT uri FROM placements WHERE project=?", (key,)):
                    steps += self._place([r["uri"]], None)
            steps = self._place(self._uris(args.get("uris")), key) + steps
        return self._done(steps, project=key)

    def order(self, args: dict[str, Any]) -> dict[str, Any]:
        steps = []
        with self.db.tx():
            for i, p in enumerate(args.get("projects") or []):
                p = p if isinstance(p, dict) else {"id": p}
                key = self._project_row(p.get("id"), p.get("title"), p.get("uri"))
                if key:
                    steps.append(["position", key, self.db.scalar("SELECT position FROM projects WHERE id=?", (key,))])
                    self.db.execute("UPDATE projects SET position=? WHERE id=?", (i, key))
        return self._done(steps)

    def hide(self, args: dict[str, Any]) -> dict[str, Any]:
        """Take things (``uris``) or whole kinds (``kinds``: ``app/kind``) off the page, or put them back. Nothing changes in the apps."""
        off = args.get("hidden", True) is not False
        keys = [(u, "uri") for u in self._uris(args.get("uris"))] + [(k, "kind") for k in args.get("kinds") or [] if isinstance(k, str) and re.fullmatch(r"\w[\w.-]*/\w[\w.-]*", k)]
        if not keys:
            return _no("Di qué quitar / Say what to take off")
        with self.db.tx():
            steps = [["hidden", key, what, self.db.one("SELECT 1 FROM hidden WHERE key=?", (key,)) is not None] for key, what in keys]
            for key, what in keys:
                if off:
                    self.db.execute("INSERT OR REPLACE INTO hidden(key, what, at) VALUES (?,?,?)", (key, what, time.time()))
                else:
                    self.db.execute("DELETE FROM hidden WHERE key=?", (key,))
        return self._done(steps)

    def undo(self, args: dict[str, Any]) -> dict[str, Any]:
        row = self.db.one("SELECT steps FROM undo WHERE id=?", (str(args.get("undo") or ""),))
        if row is None:
            return _no("Ya no se puede deshacer / It can no longer be undone", 404)
        with self.db.tx():
            for step in reversed(loads(row["steps"], [])):
                if step[0] == "place":
                    if step[3]:
                        self.db.execute("INSERT OR REPLACE INTO placements(uri, project, at) VALUES (?,?,?)", (step[1], step[2], time.time()))
                    else:
                        self.db.execute("DELETE FROM placements WHERE uri=?", (step[1],))
                elif step[0] == "project" and step[2] is None:
                    self.db.execute("DELETE FROM projects WHERE id=?", (step[1],))
                elif step[0] == "project":
                    old = step[2]
                    self.db.execute("UPDATE projects SET title=?, uri=?, position=?, archived=?, aliases=? WHERE id=?",
                                    (old["title"], old["uri"], old["position"], old["archived"], old["aliases"], step[1]))
                elif step[0] == "position":
                    self.db.execute("UPDATE projects SET position=? WHERE id=?", (step[2], step[1]))
                elif step[0] == "hidden":
                    if step[3]:
                        self.db.execute("INSERT OR REPLACE INTO hidden(key, what, at) VALUES (?,?,?)", (step[1], step[2], time.time()))
                    else:
                        self.db.execute("DELETE FROM hidden WHERE key=?", (step[1],))
            self.db.execute("DELETE FROM undo WHERE id=?", (str(args["undo"]),))
        self.hub.events.emit("desk.changed", {}, source="hub")
        return {"ok": True, "desk": self.desk()}

    # -- titles: through the app's own proposals, so its rules and its history hold -------------------------------------------
    def title(self, args: dict[str, Any]) -> dict[str, Any]:
        uri, title = str(args.get("uri") or ""), " ".join(str(args.get("title") or "").split())
        found = re.match(r"hoard://([\w-]+)/", uri)
        app = self.hub.get(found[1]) if found else None
        if app is None or not title:
            return _no("Di qué cosa y su título / Say which thing and its title")
        refused = _no("Su app no deja cambiar el título desde aquí / Its app does not allow changing the title from here", 409)
        started = self.hub.start(app.id, wait=True) if self.hub.app_status(app).get("state") != "running" else {"ok": True}
        if not started.get("ok"):
            return refused
        status, made = contract.app_request(app, "POST", "/api/family/proposals", {"uri": uri, "request": "Cambiar el título", "title": title, "agent": "desk", "changes": [{"path": "title", "after": title}]}, timeout=15)
        made = made if status and status < 300 and isinstance(made, dict) and made.get("id") else None
        if made is None:
            return refused
        base = f"/api/family/proposals/{quote(str(made['id']))}"
        status, kept = contract.app_request(app, "POST", base + "/decide", {"keep": "all"}, timeout=15)
        if status is None or status >= 300 or not (kept or {}).get("kept"):
            contract.app_request(app, "POST", base + "/withdraw", {}, timeout=5)
            return refused
        self._look_again(app.id)
        return {"ok": True, "uri": uri, "title": title, "proposal": made["id"]}

    def _look_again(self, app: str) -> None:
        things = self.hub.facet("materials")
        if things is not None and hasattr(things, "refresh"):
            try:
                things.refresh(app)
            except Exception:  # noqa: BLE001 - the next round picks it up
                pass

    # -- bringing something back -------------------------------------------------------------------------------------------------
    def recover(self, args: dict[str, Any]) -> dict[str, Any]:
        uri, how = str(args.get("uri") or ""), "proposal" if args.get("as") == "proposal" else "copy"
        try:
            end = day_end(str(args.get("day") or ""))
        except ValueError:
            return _no("El día va como 2026-12-18 / The day goes as 2026-12-18")
        row = self.db.one("SELECT h.*, (SELECT MIN(n.ts) FROM history n WHERE n.uri=h.uri AND n.ts>=?) AS next FROM history h WHERE uri=? AND ts<? ORDER BY ts DESC LIMIT 1", (end, uri, end))
        if row is None or row["gone"]:
            return _no("Ese día no estaba / It was not there that day", 404)
        copy = self._copy_of(self._snapshots(), row["app"], row["ts"], row["next"] or float("inf"), end)
        if copy is None:
            return _no("No hay copia de su app de ese día / There is no backup of its app from that day", 404)
        app = self.hub.get(row["app"])
        kind = isolated_apps._headless_launcher(app) if app else None
        if not kind:
            return _no("Su app no sabe abrir una copia aparte / Its app cannot open a separate copy", 409)
        job = {"id": secrets.token_hex(6), "state": "running", "uri": uri, "title": row["title"], "as": how, "copy": copy, "step": {"es": "Sacando la copia…", "en": "Unpacking the backup…"}, "result": None, "error": None}
        self._jobs[job["id"]] = job
        for old in list(self._jobs)[:-40]:
            self._jobs.pop(old, None)
        threading.Thread(target=self._recover, args=(job, app, kind, dict(row), copy), name="hub-desk-recover", daemon=True).start()
        return {"ok": True, **job}

    def _recover(self, job: dict[str, Any], app: Any, kind: str, row: dict[str, Any], copy: dict[str, Any]) -> None:
        try:
            old = self._open_copy(app, kind, copy["id"], job)
            job["step"] = {"es": "Leyendo la cosa…", "en": "Reading the thing…"}
            job["result"] = self._propose_back(old, app, row, copy) if job["as"] == "proposal" else self._save_apart(old, row, copy)
            job["state"] = "done"
        except RuntimeError as exc:
            es, _, en = str(exc).partition(" / ")
            job.update(state="failed", error={"es": es, "en": en or es})
        except Exception as exc:  # noqa: BLE001 - told in the job, with its reason in the log
            logger.exception("bringing %s back failed", row["uri"])
            job.update(state="failed", error={"es": f"No se ha podido recuperar: {exc}", "en": f"It could not be brought back: {exc}"})

    def _open_copy(self, app: Any, kind: str, snapshot: str, job: dict[str, Any]) -> Any:
        """The app of that backup, running on its own folder. The same one serves several things until it has been idle a while."""
        key = (snapshot, app.id)
        with self._lock:
            copy = self._copies.setdefault(key, {"lock": threading.Lock(), "used": time.time()})
        with copy["lock"]:
            copy["used"] = time.time()
            if copy.get("url") and copy["process"].poll() is None:
                return copy["app"]
            folder = self.dir / "copies" / f"{app.id}-{secrets.token_hex(4)}"
            port = free_loopback_ports(3 if kind == "writer" else 1, exclude=(self.hub.config.port,))
            folder.mkdir(parents=True)
            second = isolated_apps._headless_app(app, folder, port, self.hub.config, kind)
            entry = ((self.hub.backups.load_snapshot(snapshot) or {}).get("apps") or {}).get(app.id) or {}
            size = sum(int(f.get("bytes") or f.get("size") or 0) for f in entry.get("files") or [])
            if size > shutil.disk_usage(folder).free * 0.8:
                raise RuntimeError("No cabe la copia en el disco / The backup does not fit on the disk")
            shutil.rmtree(second.data_dir, ignore_errors=True)
            got = self.hub.backups.restore(snapshot, app.id, dest=second.data_dir)
            if not got.get("files"):
                raise RuntimeError("La copia está incompleta / The backup is incomplete")
            Path(second.token_file).unlink(missing_ok=True)
            # On its own: it cannot tell this Hub anything, so an old copy never sends a notice or an event.
            env = {**second.launch.env, "HOARD_HUB_URL": "http://127.0.0.1:9", "WRITER_HUB_URL": "http://127.0.0.1:9", "HOARD_OLD_COPY": "1"}
            job["step"] = {"es": f"Abriendo {app.name} de ese día…", "en": f"Opening {app.name} from that day…"}
            log = open(folder / "process.log", "ab")  # noqa: SIM115 - the process keeps it
            from .. import proc
            process = proc.popen([second.launch.executable, *second.launch.argv], cwd=second.launch.cwd, env=proc.build_env(**env), stdout=log, stderr=log)
            log.close()
            copy.update(app=second, process=process, folder=folder)
            deadline = time.monotonic() + START_COPY_S
            while time.monotonic() < deadline and not self._closed.is_set():
                if process.poll() is not None:
                    raise RuntimeError(f"{app.name} no ha podido abrir la copia / {app.name} could not open the backup")
                if procs.fetch_json(second.url + second.health_path, timeout=1.5)[0] == 200:
                    copy.update(url=second.url, used=time.time())
                    return second
                time.sleep(0.4)
            self._shut(key)
            raise RuntimeError(f"{app.name} ha tardado demasiado / {app.name} took too long")

    def _shut(self, key: tuple[str, str]) -> None:
        with self._lock:
            copy = self._copies.pop(key, None)
        process = (copy or {}).get("process")
        if process is None:
            return
        try:
            process.terminate()
            try:
                process.wait(8)
            except Exception:  # noqa: BLE001
                process.kill()
                process.wait(4)
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(copy["folder"], ignore_errors=True)

    def _save_apart(self, old: Any, row: dict[str, Any], copy: dict[str, Any]) -> dict[str, Any]:
        """Export the thing from the copy and save the file in a folder of its own; if its app can take that file back in, it also
        becomes a new thing there."""
        status, got = contract.app_request(old, "GET", "/api/family/material?uri=" + quote(row["uri"], safe=""), timeout=60)
        if status == 404 or not isinstance(got, dict) or not got.get("ok"):
            raise RuntimeError("En esa copia no está, o su app no sabe exportarla / It is not in that backup, or its app cannot export it")
        day = datetime.fromtimestamp(copy["ts"]).strftime("%Y-%m-%d")
        folder = self.dir / "recovered" / day
        folder.mkdir(parents=True, exist_ok=True)
        kind = str(got.get("type") or "")
        name = str(got.get("name") or "") or f"{row['title']}.{EXTENSIONS.get(kind, 'txt')}"
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name).strip(" .")[:150] or "recuperado"
        stem, dot, ext = name.rpartition(".")
        target, n = folder / name, 2
        while target.exists():
            target, n = folder / (f"{stem} ({n}).{ext}" if dot else f"{name} ({n})"), n + 1
        if got.get("path"):
            shutil.copyfile(got["path"], target)
        elif got.get("text") is not None:
            target.write_text(str(got["text"]), encoding="utf-8")
        elif got.get("json") is not None:
            target = target.with_suffix(".json")
            target.write_text(dumps(got["json"]), encoding="utf-8")
        elif got.get("url"):
            target = target.with_suffix(".url")
            target.write_text(f"[InternetShortcut]\nURL={got['url']}\n", encoding="utf-8")
        else:
            raise RuntimeError("La copia no trae contenido / The backup has no content")
        return {"path": str(target), "name": target.name, "folder": str(folder), "folder_name": f"recovered/{day}", "type": kind, "exact": copy["exact"]}

    def _propose_back(self, old: Any, app: Any, row: dict[str, Any], copy: dict[str, Any]) -> dict[str, Any]:
        """Compare the thing in the copy with the live one and propose the differences there."""
        path = "/api/family/proposals/document"
        was = contract.app_request(old, "GET", path + "?whole=1&uri=" + quote(row["uri"], safe=""), timeout=60)[1]
        if not isinstance(was, dict) or was.get("document") is None:
            raise RuntimeError("Su app aún no sabe proponer cambios / Its app cannot propose changes yet")
        if self.hub.app_status(app).get("state") != "running":
            self.hub.start(app.id, wait=True)
        day = datetime.fromtimestamp(copy["ts"]).strftime("%d/%m")
        status, made = contract.app_request(app, "POST", path, {"uri": row["uri"], "request": f"Volver a como estaba el {day}", "agent": "desk", "document": was["document"]}, timeout=60)
        proposal = made.get("proposal") if isinstance(made, dict) else None
        if isinstance(made, dict) and made.get("empty"):
            raise RuntimeError("Está igual que ese día / It is the same as that day")
        if not isinstance(proposal, dict) or not proposal.get("id"):
            raise RuntimeError("Su app no ha podido proponerlo / Its app could not propose it")
        return {"proposal": proposal["id"], "app": app.id, "changes": (proposal.get("counts") or {}).get("total")}

    # -- routes and tools ------------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if not req.path.startswith("/api/desk"):
            return None
        if denied := deny_anonymous(req):
            return denied
        if req.path == "/api/desk":
            return self.desk()
        if req.path == "/api/desk/timeline":
            return self.timeline(req.q_int("days", 21), str(req.q("until", "") or ""))
        if req.path == "/api/desk/at":
            return self.at(str(req.q("day", "") or ""))
        if req.path == "/api/desk/versions":
            return self.versions(str(req.q("uri", "") or ""))
        if req.path == "/api/desk/recover":
            job = self._jobs.get(str(req.q("id", "") or ""))
            return {"ok": True, **job} if job else _no("Eso ya no está / That is gone", 404)
        return None

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith("/api/desk/"):
            return None
        if denied := deny_unless_hub(req):
            return denied
        action = req.path[len("/api/desk/"):]
        if action == "recover/open":
            job = self._jobs.get(str(req.body.get("id") or "")) or {}
            return desktop.open_folder(job["result"]["folder"]) if (job.get("result") or {}).get("folder") else _no("Eso ya no está / That is gone", 404)
        handler = {"place": self.place, "project": self.project, "order": self.order, "hide": self.hide, "undo": self.undo, "title": self.title, "recover": self.recover}.get(action)
        return handler(req.body) if handler else None

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text, uris = {"type": "string"}, {"type": "array", "items": {"type": "string"}}
        day = {"type": "string", "description": "YYYY-MM-DD"}

        def tool(name: str, description: str, props: dict[str, Any], required: tuple[str, ...] = (), read: bool = False) -> dict[str, Any]:
            return {"name": name, "description": description, "inputSchema": {"type": "object", "properties": props, "required": list(required)}, "annotations": {"readOnlyHint": read}}
        return [
            tool("hub_desk", "The person's desk: projects, which things go in each and what they took off the page. Pass day to see every thing as it was at the end of that day.", {"day": day}, read=True),
            tool("hub_desk_place", "Put things (hoard:// addresses) in a project, by id or by name (created when new). Without project or title, in none. Answers with undo.", {"uris": uris, "project": text, "title": text}, ("uris",)),
            tool("hub_desk_project", "Create, rename or dissolve a project of the desk. remove leaves its things where they are, in no project.", {"id": text, "from": {"type": "string", "description": "Name of a project that only the apps have, to rename or dissolve it"}, "title": text, "uris": uris, "remove": {"type": "boolean"}}),
            tool("hub_desk_hide", "Take things or whole kinds (app/kind) off the desk, or put them back with hidden=false. Nothing changes in the apps.", {"uris": uris, "kinds": uris, "hidden": {"type": "boolean"}}),
            tool("hub_desk_undo", "Undo a change of the desk with the undo it answered.", {"undo": text}, ("undo",)),
            tool("hub_desk_versions", "The earlier states of a thing, with the backup that holds each.", {"uri": text}, ("uri",), read=True),
            tool("hub_desk_recover", "Bring a thing back as it was on a day, from the nightly backup of its app. as=copy saves it apart; as=proposal proposes going back on the live thing. Never writes over it. Waits up to wait_s seconds.",
                 {"uri": text, "day": day, "as": {"type": "string", "enum": ["copy", "proposal"]}, "wait_s": {"type": "number"}}, ("uri", "day")),
            tool("hub_desk_title", "Change the title of a thing in its own app, when the app allows it.", {"uri": text, "title": text}, ("uri", "title")),
        ]

    def handlers(self) -> dict[str, Any]:
        def recover(a: dict[str, Any]) -> dict[str, Any]:
            job = self.recover(a)
            end = time.monotonic() + max(0.0, min(110.0, float(a.get("wait_s") or 60)))
            while job.get("ok") and self._jobs[job["id"]]["state"] == "running" and time.monotonic() < end:
                time.sleep(0.3)
            return {"ok": True, **self._jobs[job["id"]]} if job.get("ok") else job
        return {"hub_desk": lambda a: self.at(a["day"]) if a.get("day") else self.desk(), "hub_desk_place": self.place, "hub_desk_project": self.project, "hub_desk_hide": self.hide,
                "hub_desk_undo": self.undo, "hub_desk_versions": lambda a: self.versions(str(a.get("uri") or "")), "hub_desk_recover": recover, "hub_desk_title": self.title}
