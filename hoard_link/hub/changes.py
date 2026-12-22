"""What the agents touched in the person's things, across every app, and undoing any of it (facet ``changes``).

No register of its own: it reads the write journal and the kept proposals each app already has in its data folder (so a
stopped app counts too; one on another machine is asked in the background and its last answer is kept), joins them, and
sends every undo to the app that owns the data (:mod:`hoard_link.fam_undo`), which is started if it is stopped.

What this facet does keep, in ``<data>/undo.db``, is the undos asked here: what was asked, how far each app got and what
came of it. An undo that is cut (an app or this Hub went down) is found again: each app finishes the same ``op`` without
repeating what it had done. The contract is ``docs/commons/undo.md``.

``GET /api/changes[/groups|/one|/count|/last|/op]`` · ``POST /api/changes/plan|undo|op``
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional
from urllib.parse import quote, urlencode

from .. import agent_journal
from ..atomic import write_text_atomic
from ..fam_proposals import STORE_FILE
from ..fam_undo import matches, public_line, read_folder, whole_steps
from ..sqlkit import Database, dumps, loads
from . import contract
from .changes_remote import Remotes, record_folder
from .facets import Facet, Request, calling, deny_anonymous, deny_unless_hub

logger = logging.getLogger("hoard_hub.changes")

ROUTE = "/api/changes"
REMOTE_EVERY_S = 60.0
PLAN_S = 6 * 3600.0                # a preview is good for this long
APPLY_S = 180.0
RESUME_WITHIN_S = 900.0            # an undo cut by a restart goes on by itself only if it is this recent
SPAN_GAP_S = 20 * 60.0             # quiet for this long starts another stretch
MIGRATIONS = ["""
CREATE TABLE ops (id TEXT PRIMARY KEY, at REAL NOT NULL, by TEXT NOT NULL DEFAULT 'person', agent TEXT NOT NULL DEFAULT '', what TEXT NOT NULL DEFAULT '{}',
                  title TEXT NOT NULL DEFAULT '', choices TEXT NOT NULL DEFAULT '{}', state TEXT NOT NULL, ended REAL, redoes TEXT);
CREATE TABLE parts (op TEXT NOT NULL REFERENCES ops(id) ON DELETE CASCADE, app TEXT NOT NULL, n INTEGER NOT NULL, chosen TEXT NOT NULL, digest TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL DEFAULT 'waiting', result TEXT, PRIMARY KEY(op, app));
CREATE INDEX ops_at ON ops(at);
"""]

NAMELESS = re.compile(r"['’]s Hoard$| Hoard$")


def when(value: Any, now: Optional[float] = None) -> Optional[float]:
    """A moment in seconds from what a person or a page writes: ``1797890000``, an ISO date, ``18:00`` (the last one that has
    passed), ``ayer 18:00`` / ``yesterday 18:00``, ``2h``, ``45m``, ``3d``, ``hoy``. None when there is nothing."""
    if value in (None, "", 0):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text, now = str(value).strip().lower(), time.time() if now is None else now
    if re.fullmatch(r"\d{9,12}(\.\d+)?", text):
        return float(text)
    found = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(m|min|h|d|s|sem|w)", text)
    if found:
        return now - float(found[1].replace(",", ".")) * {"s": 1, "m": 60, "min": 60, "h": 3600, "d": 86400, "sem": 604800, "w": 604800}[found[2]]
    today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    found = re.fullmatch(r"(?:(hoy|today|ayer|yesterday|anteayer|\d{4}-\d{2}-\d{2})[ t]*)?(?:a las )?(?:(\d{1,2})[:.](\d{2})(?::\d{2})?)?", text)
    if found and (found[1] or found[2]):
        word = found[1]
        day = today if word in (None, "hoy", "today") else today - timedelta(days=1) if word in ("ayer", "yesterday") else \
            today - timedelta(days=2) if word == "anteayer" else datetime.strptime(word, "%Y-%m-%d")
        if found[2] and (int(found[2]) > 23 or int(found[3]) > 59):
            raise ValueError(f"«{value}» no es una hora / is not a time")
        if word in ("hoy", "today") and not found[2] and datetime.fromtimestamp(now).hour < 5:
            day -= timedelta(days=1)                               # past midnight it is still the same day for who has not slept
        moment = day.replace(hour=int(found[2] or 0), minute=int(found[3] or 0))
        if word is None and moment.timestamp() > now:
            moment -= timedelta(days=1)
        return moment.timestamp()
    try:
        return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        raise ValueError(f"«{value}» no es una hora / is not a time") from None


def _no(es: str, en: str, status: int = 400, code: str = "invalid", **more: Any) -> dict[str, Any]:
    return {"ok": False, "status": status, "code": code, "error": {"es": es, "en": en}, **more}


class _Tail:
    """The rows of one journal, reading again only what was added."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.files: dict[str, tuple[int, int, int, list[dict[str, Any]]]] = {}
        self.store: Any = None
        self.lines: list[dict[str, Any]] = []
        self.shown: tuple[Any, list[dict[str, Any]]] = (None, [])

    @staticmethod
    def _rows(data: bytes) -> list[dict[str, Any]]:
        out = []
        for raw in data.splitlines():
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            if isinstance(row, dict):
                out.append(row)
        return out

    def read(self, app: str) -> list[dict[str, Any]]:
        files, fresh = agent_journal.Journal(self.folder).files(), False
        rows: list[dict[str, Any]] = []
        kept: dict[str, tuple[int, int, int, list[dict[str, Any]]]] = {}
        for path in files:
            stat = path.stat()
            known = self.files.get(path.name)
            if known is not None and (known[0], known[1]) == (stat.st_size, stat.st_mtime_ns):
                kept[path.name] = known
            else:
                fresh, start, old = True, 0, []
                if known is not None and path.name == agent_journal.JOURNAL_FILE and stat.st_size > known[2] > 0 and known[3]:
                    with open(path, "rb") as fh:                    # it only grows; when it was rotated its first line is another
                        if self._rows(fh.readline())[:1] == known[3][:1]:
                            start, old = known[2], known[3]
                with open(path, "rb") as fh:
                    fh.seek(start)
                    data = fh.read()
                whole = data.rfind(b"\n") + 1                       # a line that is being written is read next time
                kept[path.name] = (stat.st_size, stat.st_mtime_ns, start + whole, [*old, *self._rows(data[:whole])])
            rows += kept[path.name][3]
        store = self.folder / STORE_FILE
        mark = (store.stat().st_size, store.stat().st_mtime_ns) if store.is_file() else None
        if fresh or mark != self.store or len(files) != len(self.files):
            self.lines = read_folder(self.folder, app, rows)
            self.files, self.store = kept, mark
        return self.lines


_READS = frozenset("known find search query list get read look show check ask recall status count preview".split())
_WRITES = frozenset("add create new make import capture remember note move place assign update edit set save write patch rename delete remove discard trash send start run render generate export convert build apply restore undo".split())


def only_asks(row: Mapping[str, Any]) -> bool:
    """A question an app wrote down as if it were a change: a tool that reads, with nothing it says it touched. A tool that
    writes stays even when its app did not note what changed."""
    if row["what"] != "write" or row["things"] or row.get("steps") or row["undo"] != "no" or row.get("why") == "sent":
        return False
    words = set(re.split(r"[^a-z]+", str(row.get("tool") or "").lower()))
    return bool(words & _READS) and not words & _WRITES


class ChangesFacet(Facet):
    id = "changes"
    ui_scripts = ("changes.js",)

    def __init__(self, hub: Any) -> None:
        super().__init__(hub)
        self.data = Path(hub.config.data_dir)
        self._lock = threading.RLock()
        self._tails: dict[str, _Tail] = {}
        self._kept = self.data / "changes-remote.json"
        self._remote: dict[str, dict[str, Any]] = {}
        self._asking: set[str] = set()
        self._remotes = Remotes()
        self._plans: dict[str, dict[str, Any]] = {}
        self._db: Optional[Database] = None
        self._running: set[str] = set()
        self._errands: dict[str, dict[str, dict[str, str]]] = {}          # what each errand of the Hub wrote, by tool
        try:
            saved = json.loads(self._kept.read_text(encoding="utf-8"))
            self._remote = {str(k): v for k, v in saved.items() if isinstance(v, dict)} if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            pass

    @property
    def db(self) -> Database:
        with self._lock:
            if self._db is None:
                self._db = Database(self.data / "undo.db", migrations=MIGRATIONS)
            return self._db

    # ------------------------------------------------------------------ life
    def start(self) -> None:
        if (self.data / "undo.db").is_file():
            threading.Thread(target=self._pick_up, name="hub-undo-pick-up", daemon=True).start()

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def _pick_up(self) -> None:
        """Undos that were under way when the Hub stopped: a recent one goes on, an old one waits for the person."""
        for row in self.db.query("SELECT * FROM ops WHERE state = 'running'"):
            if row["id"] in self._running:
                continue
            self.db.execute("UPDATE ops SET state = 'cut' WHERE id = ?", (row["id"],))
            if time.time() - row["at"] < RESUME_WITHIN_S:
                self.carry_on(row["id"])
            else:
                self.hub.events.emit("changes.cut", {"op": row["id"], "title": row["title"]}, source="hub")

    # ------------------------------------------------------------------ reading every app
    def _away(self, app: Any) -> bool:
        try:
            return self.hub._on_spark(app) is not None
        except Exception:  # noqa: BLE001 - the placement state is advisory here
            return False

    def _ask(self, app: Any) -> None:
        """Ask an app on another machine, in the background; its last answer serves meanwhile."""
        with self._lock:
            known = self._remote.get(app.id)
            if app.id in self._asking or known is not None and time.time() - float(known.get("asked") or 0) < REMOTE_EVERY_S:
                return
            self._asking.add(app.id)

        def work() -> None:
            try:
                status, body = contract.app_request(self.hub.reachable(app), "GET", "/api/agent/changes?limit=1000", timeout=20.0)
                with self._lock:
                    entry = {**self._remote.get(app.id, {}), "asked": time.time()}
                    if status == 200 and isinstance(body, dict) and isinstance(body.get("changes"), list):
                        entry.update(changes=body["changes"], seen=time.time())
                    self._remote[app.id] = entry
                    text = json.dumps(self._remote, ensure_ascii=False)
                write_text_atomic(self._kept, text)
            except Exception:  # noqa: BLE001 - asked again later
                logger.debug("the changes of %s were not read", app.id, exc_info=True)
            finally:
                with self._lock:
                    self._asking.discard(app.id)

        threading.Thread(target=work, name=f"changes-{app.id}", daemon=True).start()

    def _name(self, app: Any, fallback: str = "") -> str:
        return NAMELESS.sub("", str(getattr(app, "name", "") or fallback))


    def lines(self) -> list[dict[str, Any]]:
        """Every line of every app, oldest first, as the page shows them (``_line`` keeps the whole one)."""
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for app in self.hub.apps:
            if self._away(app):
                self._ask(app)
                with self._lock:
                    far = list((self._remote.get(app.id) or {}).get("changes") or [])
                out += [self._shown(app, {**row, "id": str(row.get("id"))}, None) for row in far]
                continue
            folder = record_folder(app)
            if folder is None:
                continue
            key = str(folder.resolve())
            if key in seen:                                        # modules that live in one host share its folder
                continue
            seen.add(key)
            try:
                with self._lock:
                    tail = self._tails.setdefault(key, _Tail(folder))
                    found = tail.read(app.id)
                    if tail.shown[0] is not found:
                        tail.shown = (found, [self._shown(app, public_line(line), line) for line in found])
                    out += tail.shown[1]
            except OSError:
                logger.warning("the journal of %s could not be read", app.id, exc_info=True)
        can = self.hub.facet("can")
        quiet = can.trials.quiet() if can is not None else ()
        out = [r for r in out if r["session"] not in quiet] if quiet else out      # trying something is not a change until it is kept
        self._from_errands(out)
        out = [r for r in out if not only_asks(r)]
        out.sort(key=lambda r: (r["at"], r["id"]))
        return self._addressed(out)

    def _from_errands(self, rows: list[dict[str, Any]]) -> None:
        """Name the thing in a line whose app only noted that a tool of its was called, when the call was a step of an errand of the
        Hub: the errand kept what came out of it. The rows are the ones held between two reads, so each is named once."""
        bare = [r for r in rows if r["session"].startswith("mat-") and r["what"] == "write" and not any(t.get("title") for t in r["things"])]
        store = self.hub.facet("flows") if bare else None
        if store is None:
            return
        flows = None
        for row in bare:
            made = self._errands.get(row["session"])
            if made is None:
                flows = store._load() if flows is None else flows
                steps = (flows.get(row["session"]) or {}).get("steps") or ()
                made = {s["tool"]: {"uri": s["result"]["uri"], "title": str(s["result"].get("title") or "")}
                        for s in steps if isinstance(s.get("result"), dict) and str(s["result"].get("uri") or "").startswith("hoard://")}
                if all(s.get("status") == "done" for s in steps):         # one still going is looked at again
                    self._errands[row["session"]] = made
            if row["tool"] in made:
                self._name_row(row, made[row["tool"]])

    def _name_row(self, row: dict[str, Any], thing: dict[str, str]) -> None:
        app = self.hub.get(thing["uri"].split("/")[2])
        row["things"] = [dict(thing)]
        if app is not None:
            row.update(app=app.id, app_name=self._name(app, app.id))

    def _shown(self, host: Any, row: dict[str, Any], line: Optional[dict[str, Any]]) -> dict[str, Any]:
        named = str((line or {}).get("app") or "")
        uris = [t.get("uri") or "" for t in row.get("things") or ()]
        own = next((u.split("/")[2] for u in uris if u.startswith("hoard://")), "") or named or host.id
        app = self.hub.get(own) or host
        return {**row, "id": f"{host.id}:{row['id']}", "app": app.id, "app_name": self._name(app, own), "_host": host.id, "_line": line}

    def _addressed(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """A write that keeps no steps only knows its things by the parameter that named them (``gameId`` → ``game/<id>``):
        where that is no address of the family and the app lists one thing with that id, it is that one."""
        known: Optional[dict[str, str]] = None
        ids: dict[tuple[str, str], str] = {}
        out = []
        for row in rows:
            bare = [t for t in row["things"] if not t["title"] and t["uri"].count("/") >= 4 and len(t["uri"].rsplit("/", 1)[1]) >= 8 and not t["uri"].rsplit("/", 1)[1].isdigit()]
            if bare and known is None:
                known = self._titles()
                for uri in known:
                    key = (uri.split("/")[2], uri.rsplit("/", 1)[1])
                    ids[key] = "" if key in ids else uri
            placed = {t["uri"]: uri for t in bare if t["uri"] not in (known or {}) and (uri := ids.get((t["uri"].split("/")[2], t["uri"].rsplit("/", 1)[1])))}
            out.append({**row, "things": [{**t, "uri": placed.get(t["uri"], t["uri"])} for t in row["things"]]} if placed else row)
        return out

    def _titles(self) -> dict[str, str]:
        things = self.hub.facet("materials")
        try:
            return {r["uri"]: r.get("title") or "" for r in things.all_rows()} if things is not None and hasattr(things, "all_rows") else {}
        except Exception:  # noqa: BLE001 - a title is a courtesy
            return {}

    # ------------------------------------------------------------------ choosing
    def _project(self, project: str) -> set[str]:
        """The addresses of the things of a project of the desk (its id, or the name an app gives it)."""
        desk, things = self.hub.facet("desk"), self.hub.facet("materials")
        rows = things.all_rows() if things is not None and hasattr(things, "all_rows") else []
        wanted = project.removeprefix("p:")
        names, placed, mine = {self._fold(wanted)}, {}, None
        if desk is not None:
            mine = desk.db.one("SELECT * FROM projects WHERE id = ?", (wanted,))
            if mine is not None:
                names = {self._fold(mine["title"]), *(self._fold(a) for a in loads(mine["aliases"], []))}
            placed = {r["uri"]: r["project"] for r in desk.db.query("SELECT uri, project FROM placements")}
        out = {uri for uri, where in placed.items() if mine is not None and where == mine["id"]}
        for row in rows:
            own = row.get("project") or {}
            if row["uri"] not in placed and (self._fold(own.get("title")) in names or own.get("uri") and own["uri"] in (wanted, mine["uri"] if mine is not None else None)):
                out.add(row["uri"])
        return out

    @staticmethod
    def _fold(value: Any) -> str:
        from .desk import fold
        return fold(value)

    def _select(self, args: Mapping[str, Any]) -> tuple[dict[str, Any], Callable[[dict[str, Any]], bool]]:
        """The filters of a request, checked, and the test they mean for a line."""
        chosen = {k: args.get(k) for k in ("app", "uri", "project", "agent", "session", "q", "state") if args.get(k) not in (None, "")}
        for key in ("since", "until", "to"):
            moment = when(args.get(key))
            if moment is not None:
                chosen[key] = moment
        ids = args.get("ids") or ([args["id"]] if args.get("id") else [])
        if isinstance(ids, str):
            ids = [i for i in ids.split(",") if i]
        if ids:
            chosen["ids"] = [str(i) for i in ids]
        uris = self._project(str(chosen["project"])) if chosen.get("project") else None
        words = [w for w in self._fold(chosen.get("q")).split() if w]
        states = {s for s in str(chosen.get("state") or "").split(",") if s}
        bare = {i.partition("#")[0] for i in chosen.get("ids") or ()}
        limits = {k: chosen[k] for k in ("agent", "session", "since", "until", "to", "uri") if k in chosen}

        def test(row: dict[str, Any]) -> bool:
            here = [t["uri"] for t in row["things"]]
            if bare and row["id"] not in bare or chosen.get("app") and chosen["app"] not in (row["app"], row["_host"]):
                return False
            if uris is not None and not uris & set(here) or states and row["state"] not in states:
                return False
            if limits and not matches({"ts": row["at"], "agent": row["agent"], "session": row["session"], "uris": here, "op": row.get("op")}, limits):
                return False
            if words:
                text = self._fold(" ".join([row["agent"], row["reason"], row["tool"], row["app_name"], *(t["title"] for t in row["things"]),
                                            *(f"{s['label']} {s['before'] or ''} {s['after'] or ''}" for s in row["steps"])]))
                return all(w in text for w in words)
            return True

        return chosen, test

    def _clean(self, row: dict[str, Any], titles: Mapping[str, str]) -> dict[str, Any]:
        out = {k: v for k, v in row.items() if not k.startswith("_")}
        out["things"] = [{"uri": t["uri"], "title": t["title"] or titles.get(t["uri"]) or ""} for t in row["things"]]
        return out

    # ------------------------------------------------------------------ answers
    def list(self, args: Mapping[str, Any]) -> dict[str, Any]:
        chosen, test = self._select(args)
        rows = [r for r in self.lines() if test(r)]
        before = args.get("before")
        if before:
            at = next((i for i, r in enumerate(rows) if r["id"] == before), len(rows))
            rows = rows[:at]
        limit = self._int(args.get("limit"), 100, 1000)
        titles = self._titles()
        cut = rows[-limit:]
        return {"ok": True, "changes": [self._clean(r, titles) for r in reversed(cut)], "total": len(rows), "more": len(rows) > len(cut), "select": self._said(chosen),
                "cut": self._cut_ops(), "totals": self._totals(rows)}

    @staticmethod
    def _said(chosen: Mapping[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in chosen.items() if k != "ids"}

    @staticmethod
    def _int(value: Any, default: int, most: int) -> int:
        try:
            return max(1, min(int(value), most))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _totals(rows: Iterable[dict[str, Any]]) -> dict[str, int]:
        rows = [r for r in rows if r["what"] != "undo"]
        return {"changes": len(rows), "things": len({t["uri"] for r in rows for t in r["things"]}), "agents": len({r["agent"] for r in rows}),
                "undoable": sum(1 for r in rows if r["undo"] != "no" and r["state"] != "undone"), "fixed": sum(1 for r in rows if r["undo"] == "no"),
                "undone": sum(1 for r in rows if r["state"] == "undone")}

    def one(self, ident: str) -> dict[str, Any]:
        row = next((r for r in self.lines() if r["id"] == ident), None)
        if row is None:
            return _no("Ese cambio no está en el diario de su app", "That change is not in its app's journal", 404, "not_found")
        line = row["_line"]
        if line is None:
            app = self.hub.get(row["_host"])
            status, body = contract.app_request(self.hub.reachable(app), "GET", "/api/agent/changes?id=" + quote(ident.partition(":")[2], safe=""), timeout=15.0)
            whole = body["change"] if status == 200 and isinstance(body, dict) and isinstance(body.get("change"), dict) else {k: v for k, v in row.items() if k != "id"}
            row = {**row, **whole, "id": ident}
        else:
            app = self.hub.get(row["_host"])
            folder = record_folder(app) or Path(app.data_dir)
            row = {**row, **public_line({**line, "steps": whole_steps(folder, line)}, limit=None, steps=4000), "id": ident}
        return {"ok": True, "change": self._clean(row, self._titles())}

    def count(self, args: Mapping[str, Any]) -> dict[str, Any]:
        _chosen, test = self._select({"since": args.get("since") or "hoy", **{k: v for k, v in args.items() if k != "since"}})
        return {"ok": True, **self._totals(r for r in self.lines() if test(r))}

    def groups(self, args: Mapping[str, Any]) -> dict[str, Any]:
        """The same lines, gathered by thing, by job (the agent's session), by agent or by stretch of time."""
        by = str(args.get("by") or "thing")
        if by not in ("thing", "job", "agent", "time"):
            return _no("Agrupa por thing, job, agent o time", "Group by thing, job, agent or time")
        chosen, test = self._select(args)
        rows = [r for r in self.lines() if test(r) and r["what"] != "undo"]
        titles, scope = self._titles(), {k: chosen[k] for k in ("app", "project", "agent", "session", "since", "until") if k in chosen}
        found: dict[str, dict[str, Any]] = {}

        def put(key: str, row: dict[str, Any], select: dict[str, Any], **facts: Any) -> None:
            group = found.setdefault(key, {"key": key, "first": row["at"], "agents": [], "apps": [], "things": [], "rows": [], "select": {**scope, **select}, **facts})
            group["last"] = row["at"]
            group["rows"].append(row)
            for name, value in (("agents", row["agent"]), ("apps", row["app"])):
                if value and value not in group[name]:
                    group[name].append(value)
            for thing in row["things"]:
                if all(t["uri"] != thing["uri"] for t in group["things"]):
                    group["things"].append({"uri": thing["uri"], "title": thing["title"] or titles.get(thing["uri"]) or ""})

        stretch, last = 0, 0.0
        for row in rows:
            if by == "thing":
                for thing in row["things"] or [{"uri": "", "title": ""}]:
                    put(thing["uri"] or f"app:{row['app']}", row, {"uri": thing["uri"]} if thing["uri"] else {"app": row["app"]},
                        title=thing["title"] or titles.get(thing["uri"]) or "", uri=thing["uri"] or None)
            elif by == "agent":
                put(row["agent"], row, {"agent": row["agent"]}, title=row["agent"])
            elif by == "job" and row["session"]:
                put(row["session"], row, {"session": row["session"]}, title="", session=row["session"])
            else:                                                  # by time, or a job without a session: what one did in one go
                if row["at"] - last > SPAN_GAP_S:
                    stretch += 1
                last = row["at"]
                put(f"{stretch}:{row['agent'] if by == 'job' else ''}", row, {}, title="")
        out = []
        for group in found.values():
            mine = group.pop("rows")
            if not (group.get("uri") or group.get("session") or by == "agent"):
                group["select"] = {**group["select"], "ids": [r["id"] for r in mine]}
            if by == "job":
                group["title"] = self._job_title(mine)
            out.append({**self._totals(mine), **group, "app": mine[-1]["app"], "app_name": mine[-1]["app_name"], "tools": sorted({r["tool"] for r in mine if r["tool"]})[:8],
                        "reasons": list(dict.fromkeys(r["reason"] for r in reversed(mine) if r["reason"]))[:3], "sent": sum(1 for r in mine if r["why"] == "sent")})
        out.sort(key=lambda g: g["last"], reverse=True)
        limit = self._int(args.get("limit"), 60, 500)
        return {"ok": True, "by": by, "groups": out[:limit], "more": len(out) > limit, "totals": self._totals(rows), "select": self._said(chosen), "cut": self._cut_ops()}

    @staticmethod
    def _job_title(rows: list[dict[str, Any]]) -> str:
        asked = next((r["reason"] for r in rows if r["what"] == "kept" and r["reason"]), "")
        return asked or next((r["reason"] for r in rows if r["reason"]), "")

    def last(self, args: Mapping[str, Any]) -> dict[str, Any]:
        """What Ctrl Z would undo now: the newest thing an agent did that still stands. What came after it and cannot be taken
        back is said."""
        _chosen, test = self._select(args)
        titles, passed = self._titles(), []
        for row in reversed(self.lines()):
            if row["what"] == "undo" or row["state"] == "undone" or not test(row):
                continue
            if row["undo"] == "no":
                passed.append(self._clean(row, titles))
                continue
            job = [r for r in self.lines() if row["session"] and r["session"] == row["session"] and r["what"] != "undo" and r["state"] != "undone" and r["undo"] != "no"]
            return {"ok": True, "change": self._clean(row, titles), "job": len(job), "passed": passed[:5]}
        return {"ok": True, "change": None, "job": 0, "passed": passed[:5]}

    # ------------------------------------------------------------------ the preview
    def _parts(self, chosen: Mapping[str, Any], test: Callable[[dict[str, Any]], bool]) -> dict[str, dict[str, Any]]:
        """What to ask each app: the lines themselves, or the hour to go back to and the things it is about."""
        rows, out = [r for r in self.lines() if test(r)], {}
        steps: dict[str, list[str]] = {}
        for one in chosen.get("ids") or ():
            line, _, n = one.partition("#")
            if n:
                steps.setdefault(line, []).append(one.partition(":")[2])
        for row in rows:
            host = row["_host"]
            if chosen.get("to"):
                part = out.setdefault(host, {"to": chosen["to"], "uris": []})
                part["uris"] = list(dict.fromkeys([*part["uris"], *(t["uri"] for t in row["things"])]))
            elif row["state"] != "undone" and (row["what"] != "undo" or chosen.get("ids")):
                out.setdefault(host, {"ids": []})["ids"] += steps.get(row["id"]) or [row["id"].partition(":")[2]]
        if chosen.get("to"):
            narrow = chosen.get("project") or chosen.get("uri")
            for part in out.values():
                if not narrow or not part["uris"]:
                    part.pop("uris")
                for key in ("agent", "session"):
                    if chosen.get(key):
                        part[key] = chosen[key]
        return out

    def _awake(self, app: Any) -> Optional[str]:
        """Start the app if it is stopped; why it could not be, or None."""
        if self._away(app) or self.hub._listening(app) is not False:
            return None
        started = self.hub.start(app.id, wait=True)
        return None if started.get("ok") else str(started.get("error") or "")[:200] or "down"

    def _send(self, app_id: str, verb: str, body: dict[str, Any], timeout: float) -> tuple[Optional[int], Any]:
        app = self.hub.get(app_id)
        if app is None:
            return 404, {"code": "gone", "error": app_id}
        failed = self._awake(app)
        if failed is not None:
            return None, {"error": failed}
        if not self._away(app):
            said = self._remotes.answer(app, verb, body, timeout)
            if said is not None:
                return said
        return contract.app_request(self.hub.reachable(app), "POST", f"/api/agent/changes/{verb}", body, timeout=timeout)

    def plan(self, args: Mapping[str, Any]) -> dict[str, Any]:
        """What undoing would do, app by app. Nothing changes; the apps it needs are started."""
        old = self._plans.get(str(args.get("plan") or ""))
        if args.get("plan") and old is None:
            return _no("Esa vista previa ha caducado", "That preview has expired", 404, "expired")
        choices = {str(k): str(v) for k, v in (args.get("choices") or {}).items()} if isinstance(args.get("choices"), Mapping) else dict((old or {}).get("choices") or {})
        chosen, test = self._select(old["asked"] if old else args)
        if not any(chosen.get(k) for k in ("ids", "uri", "app", "project", "agent", "session", "since", "to")):
            return _no("Di qué deshacer", "Say what to undo")
        if chosen.get("to") and not any(chosen.get(k) for k in ("app", "project", "uri", "agent", "session")):
            return _no("Di qué app o qué proyecto quieres dejar como estaba", "Say which app or project to leave as it was")
        parts = self._parts(chosen, test)
        self._check_ids(chosen, parts)
        rows = {r["id"]: r for r in self.lines()}
        with ThreadPoolExecutor(max_workers=max(1, min(6, len(parts)))) as pool:
            answers = dict(zip(parts, pool.map(lambda host: self._send(host, "plan", {"select": parts[host], "choices": self._mine(choices, host)}, 90.0), parts)))
        out: dict[str, Any] = {"things": [], "cannot": [], "counts": {"things": 0, "changes": 0, "back": 0, "conflicts": 0, "cannot": 0, "already": 0}}
        titles, digests = self._titles(), {}
        for host, (status, body) in answers.items():
            app = self.hub.get(host)
            if status != 200 or not isinstance(body, dict) or not body.get("ok"):
                lines = [r for r in rows.values() if r["_host"] == host and test(r) and r["state"] != "undone" and r["what"] != "undo"]
                why = "old_app" if status == 404 and (body or {}).get("code") != "journal_unavailable" else "app_down" if status is None else "failed"
                out["cannot"] += [self._cannot(r, why, titles, str((body or {}).get("error") or "") if isinstance(body, dict) else "") for r in lines]
                out["counts"]["cannot"] += len(lines)
                continue
            digests[host] = body.get("digest") or ""
            for key, value in (body.get("counts") or {}).items():
                out["counts"][key] = out["counts"].get(key, 0) + int(value)
            for thing in body.get("things") or ():
                out["things"].append(self._thing(host, app, thing, titles))
            for one in body.get("cannot") or ():
                row = rows.get(f"{host}:{str(one.get('id')).partition('#')[0]}")
                out["cannot"].append({**one, "id": f"{host}:{one.get('id')}", "app": row["app"] if row else host, "app_name": row["app_name"] if row else self._name(app, host),
                                      "things": [{**t, "title": t.get("title") or titles.get(t.get("uri")) or ""} for t in one.get("things") or ()]})
        out["things"].sort(key=lambda t: (not (t["conflicts"] or t["settled"]), t["app"], t["title"]))
        key = str(args.get("plan") or "") or secrets.token_hex(8)
        asked = {k: v for k, v in (old["asked"] if old else {**args, **{k: chosen[k] for k in ("since", "until", "to") if k in chosen}}).items()
                 if k in ("ids", "id", "uri", "app", "project", "agent", "session", "since", "until", "to", "q")}
        with self._lock:
            for one in [k for k, p in self._plans.items() if time.time() - p["at"] > PLAN_S]:
                self._plans.pop(one)
            self._plans[key] = {"at": time.time(), "asked": asked, "parts": parts, "digests": digests, "choices": choices, "title": self._plan_title(chosen, out)}
        out = {"ok": True, "plan": key, **out, "choices": choices, "select": self._said(chosen), "open": f"#hub/changes?plan={key}"}
        if chosen.get("to"):
            out["to"] = chosen["to"]
            out["yours"] = self._yours(chosen, {t["uri"] for t in out["things"] if not t["conflicts"]})
        return out

    @staticmethod
    def _mine(choices: Mapping[str, str], host: str) -> dict[str, str]:
        return {k.partition(":")[2]: v for k, v in choices.items() if k.partition(":")[0] == host}

    def _check_ids(self, chosen: Mapping[str, Any], parts: dict[str, dict[str, Any]]) -> None:
        """A line named by its id that this Hub has not read yet still goes to its app, which knows."""
        known = {f"{host}:{i.partition('#')[0]}" for host, part in parts.items() for i in part.get("ids") or ()}
        listed = {r["id"] for r in self.lines()} if chosen.get("ids") else set()
        for one in chosen.get("ids") or ():
            host, _, rest = one.partition(":")
            if rest and one.partition("#")[0] not in known | listed and self.hub.get(host) is not None:
                parts.setdefault(host, {"ids": []})["ids"].append(rest)

    def _cannot(self, row: dict[str, Any], why: str, titles: Mapping[str, str], detail: str = "") -> dict[str, Any]:
        clean = self._clean(row, titles)
        return {"id": row["id"], "why": why, "tool": row["tool"], "reason": row["reason"], "agent": row["agent"], "at": row["at"], "app": row["app"], "app_name": row["app_name"],
                "things": clean["things"], **({"detail": detail[:200]} if detail else {})}

    def _thing(self, host: str, app: Any, thing: dict[str, Any], titles: Mapping[str, str]) -> dict[str, Any]:
        own = self.hub.get(thing["uri"].split("/")[2]) if str(thing.get("uri")).startswith("hoard://") else None
        own = own or app
        return {**thing, "app": own.id, "app_name": self._name(own), "title": thing.get("title") or titles.get(thing.get("uri")) or "",
                "lines": [f"{host}:{i}" for i in thing.get("lines") or ()],
                **{part: [{**c, "id": f"{host}:{c['id']}", "by": {**c["by"], **({"id": f"{host}:{c['by']['id']}"} if c["by"].get("id") else {})}} for c in thing.get(part) or ()]
                   for part in ("conflicts", "settled")},
                "gone": [{**g, "id": f"{host}:{g['id']}"} for g in thing.get("gone") or ()]}

    def _plan_title(self, chosen: Mapping[str, Any], out: Mapping[str, Any]) -> str:
        names = [t["title"] for t in out["things"] if t["title"]]
        if chosen.get("to") and chosen.get("app"):
            return self._name(self.hub.get(str(chosen["app"])), str(chosen["app"]))
        return ", ".join(names[:3]) + (f" +{len(names) - 3}" if len(names) > 3 else "")

    def _yours(self, chosen: Mapping[str, Any], done: set[str]) -> list[dict[str, Any]]:
        """What changed since that hour and no agent's line explains: it stays. With a backup from before, the desk can bring it back."""
        things = self.hub.facet("materials")
        if things is None or not hasattr(things, "all_rows"):
            return []
        from .desk import seconds
        uris = self._project(str(chosen["project"])) if chosen.get("project") else None
        try:
            copies = [(s["ts"], set(s["usable_apps"])) for s in self.hub.backups.list_snapshots() if s["ts"] <= float(chosen["to"])]
        except Exception:  # noqa: BLE001 - no backups is an answer
            copies = []
        agents: dict[str, float] = {}
        for row in self.lines():
            for t in row["things"]:
                agents[t["uri"]] = max(agents.get(t["uri"], 0.0), row["at"] + 5)
        out = []
        for row in things.all_rows():
            at = seconds(row.get("updated"))
            if at <= float(chosen["to"]) or row["uri"] in done or uris is not None and row["uri"] not in uris:
                continue
            if chosen.get("app") and row["app"] != chosen["app"] or chosen.get("uri") and row["uri"] != chosen["uri"] or at <= agents.get(row["uri"], 0.0):
                continue
            copy = next((ts for ts, apps in reversed(copies) if row["app"] in apps), None)
            out.append({"uri": row["uri"], "title": row.get("title") or "", "app": row["app"], "app_name": self._name(self.hub.get(row["app"]), row["app"]), "at": at,
                        "copy": {"at": copy, "day": datetime.fromtimestamp(copy).strftime("%Y-%m-%d")} if copy else None})
        return sorted(out, key=lambda r: r["at"], reverse=True)[:100]

    # ------------------------------------------------------------------ doing it
    def undo(self, args: Mapping[str, Any], by: str = "person", agent: str = "", *, wait_s: float = 25.0) -> dict[str, Any]:
        """Undo a preview (or a selection, previewed on the spot). The same ``op`` is never done twice."""
        op = re.sub(r"[^\w.-]", "", str(args.get("op") or ""))[:60] or secrets.token_hex(8)
        if self.db.one("SELECT 1 FROM ops WHERE id = ?", (op,)):
            return self._wait(op, wait_s)
        key = str(args.get("plan") or "")
        plan = self._plans.get(key)
        if plan is None:
            made = self.plan({k: v for k, v in args.items() if k not in ("op", "wait_s", "reason") and (k != "plan" or v)})
            if not made.get("ok"):
                return made
            key = made["plan"]
            plan = self._plans[key]
        choices = {str(k): str(v) for k, v in args["choices"].items()} if isinstance(args.get("choices"), Mapping) else plan["choices"]
        if not plan["digests"]:
            return _no("No hay nada que se pueda deshacer", "There is nothing that can be undone", 409, "nothing", plan=self.plan({"plan": key}))
        # everything is looked at again before anything is touched: with several apps, none of them goes first alone
        with ThreadPoolExecutor(max_workers=max(1, min(6, len(plan["digests"])))) as pool:
            again = dict(zip(plan["digests"], pool.map(lambda host: self._send(host, "plan", {"select": plan["parts"][host], "choices": self._mine(choices, host)}, 90.0), plan["digests"])))
        for host, (status, body) in again.items():
            if status is None:
                name = self._name(self.hub.get(host), host)
                return _no(f"{name} no responde, así que no se ha tocado nada", f"{name} does not answer, so nothing was touched", 503, "app_down")
            if status != 200 or (body or {}).get("digest") != plan["digests"][host]:
                return _no("Algo ha cambiado desde la vista previa, así que no se ha tocado nada", "Something changed since the preview, so nothing was touched", 409, "changed",
                           plan=self.plan({"plan": key, "choices": choices}))
        with self.db.tx():
            if self.db.one("SELECT 1 FROM ops WHERE id = ?", (op,)) is None:
                self.db.insert("ops", {"id": op, "at": time.time(), "by": by, "agent": agent, "what": dumps(self._said(self._select(plan["asked"])[0])), "title": plan["title"],
                                       "choices": dumps(choices), "state": "running", "redoes": str(args.get("_redoes") or "") or None})
                for n, (host, digest) in enumerate(plan["digests"].items()):
                    self.db.insert("parts", {"op": op, "app": host, "n": n, "chosen": dumps(plan["parts"][host]), "digest": digest})
        self._go(op)
        return self._wait(op, wait_s)

    def _go(self, op: str) -> None:
        with self._lock:
            if op in self._running:
                return
            self._running.add(op)
        threading.Thread(target=self._run, args=(op,), name=f"hub-undo-{op[:8]}", daemon=True).start()

    def _run(self, op: str) -> None:
        """Each app in turn. An app that stops answering leaves the undo cut, to go on with later."""
        state = "cut"
        try:
            row = self.db.one("SELECT * FROM ops WHERE id = ?", (op,))
            choices, first = loads(row["choices"], {}), True
            for part in self.db.query("SELECT * FROM parts WHERE op = ? AND state != 'done' ORDER BY n", (op,)):
                fresh = part["state"] == "waiting" and first
                self.db.execute("UPDATE parts SET state = 'running' WHERE op = ? AND app = ?", (op, part["app"]))
                body = {"op": op, "select": loads(part["chosen"], {}), "choices": self._mine(choices, part["app"]), "digest": part["digest"] if fresh else "",
                        "by": row["by"], "agent": row["agent"], "reason": row["title"]}
                status, answer = self._send(part["app"], "apply", body, APPLY_S)
                if status is None or status >= 500:                # it may have done it: the same op tells, asked again
                    time.sleep(0.5)
                    status, answer = self._send(part["app"], "apply", {**body, "digest": ""}, APPLY_S)
                if status is None or status >= 500:
                    self.db.execute("UPDATE parts SET state = 'cut', result = ? WHERE op = ? AND app = ?", (dumps({"error": str((answer or {}).get("error") or status)[:300]}), op, part["app"]))
                    return
                first = False
                if status != 200:
                    answer = {"undone": [], "left": [{"id": i, "why": (answer or {}).get("code") or "failed", "state": "conflict"} for i in body["select"].get("ids") or ["*"]],
                              "failed": [], "complete": False, "redo": False, "error": (answer or {}).get("error")}
                self.db.execute("UPDATE parts SET state = 'done', result = ? WHERE op = ? AND app = ?", (dumps(answer), op, part["app"]))
            state = "done"
        except Exception:  # noqa: BLE001 - it stays cut, and can go on
            logger.exception("the undo %s stopped", op)
        finally:
            with self._lock:
                self._running.discard(op)
                known = self._db is not None
                for tail in self._remote.values():
                    tail["asked"] = 0
            if known:
                self._ended(op, state)

    def _ended(self, op: str, state: str) -> None:
        if state == "done":
            parts = [loads(p["result"], {}) for p in self.db.query("SELECT result FROM parts WHERE op = ?", (op,))]
            state = "done" if all(p.get("complete") for p in parts) else "partly"
        self.db.execute("UPDATE ops SET state = ?, ended = ? WHERE id = ?", (state, time.time(), op))
        told = self.op(op)
        if state == "cut":
            self.hub.events.emit("changes.cut", {"op": op, "title": told["title"]}, source="hub")
        else:
            uris = list(dict.fromkeys(u["uri"] for u in told["undone"] if u.get("uri")))
            self.hub.events.emit("changes.undone", {"op": op, "title": told["title"], "things": uris[:50], "undone": len(told["undone"]), "left": len(told["left"]) + len(told["failed"])},
                                 source="hub")
            things = self.hub.facet("materials")
            for app in {p["app"] for p in told["apps"]}:           # the pages that show those things look again
                try:
                    things.refresh(app) if things is not None and hasattr(things, "refresh") else None
                except Exception:  # noqa: BLE001
                    logger.debug("%s was not read again", app, exc_info=True)

    def _wait(self, op: str, wait_s: float) -> dict[str, Any]:
        end = time.monotonic() + max(0.0, min(float(wait_s), 120.0))
        while time.monotonic() < end:
            row = self.db.one("SELECT state FROM ops WHERE id = ?", (op,))
            if row is None or row["state"] != "running":
                break
            time.sleep(0.03)
        return self.op(op)

    def op(self, op: str) -> dict[str, Any]:
        row = self.db.one("SELECT * FROM ops WHERE id = ?", (str(op),))
        if row is None:
            return _no("Ese deshacer no existe", "There is no such undo", 404, "not_found")
        parts = self.db.query("SELECT * FROM parts WHERE op = ? ORDER BY n", (row["id"],))
        out: dict[str, Any] = {"ok": True, "op": row["id"], "state": row["state"], "at": row["at"], "ended": row["ended"], "by": row["by"], "agent": row["agent"], "title": row["title"],
                               "select": loads(row["what"], {}), "redoes": row["redoes"], "undone": [], "left": [], "failed": [], "nothing": [], "redo": False, "apps": []}
        for part in parts:
            result = loads(part["result"], {}) or {}
            out["apps"].append({"app": part["app"], "state": part["state"], **({"error": result["error"]} if result.get("error") else {})})
            for key in ("undone", "left", "failed", "nothing"):
                out[key] += [{**one, "id": f"{part['app']}:{one.get('id')}"} for one in result.get(key) or ()]
            out["redo"] = out["redo"] or bool(result.get("redo"))
        undone_by = self.db.one("SELECT id FROM ops WHERE redoes = ? AND state IN ('done', 'partly', 'running') ORDER BY at DESC LIMIT 1", (row["id"],))
        if undone_by is not None:
            out["redo"], out["redone_by"] = False, undone_by["id"]
        return out

    def ops(self, limit: int = 20) -> dict[str, Any]:
        return {"ok": True, "ops": [self.op(r["id"]) for r in self.db.query("SELECT id FROM ops ORDER BY at DESC LIMIT ?", (limit,))]}

    def _cut_ops(self) -> list[dict[str, Any]]:
        """Undos that stopped half way and wait for a decision."""
        if not (self.data / "undo.db").is_file():
            return []
        return [{"op": r["id"], "at": r["at"], "title": r["title"]} for r in self.db.query("SELECT * FROM ops WHERE state = 'cut' ORDER BY at DESC LIMIT 5")]

    def carry_on(self, op: str, *, wait_s: float = 25.0) -> dict[str, Any]:
        row = self.db.one("SELECT state FROM ops WHERE id = ?", (op,))
        if row is None:
            return self.op(op)
        if row["state"] == "cut":
            self.db.execute("UPDATE ops SET state = 'running' WHERE id = ?", (op,))
            self._go(op)
        return self._wait(op, wait_s)

    def act(self, args: Mapping[str, Any], by: str = "person", agent: str = "") -> dict[str, Any]:
        """Go on with an undo that was cut, leave it as it was left, or redo what it undid."""
        op, action = str(args.get("id") or args.get("op") or ""), str(args.get("action") or "")
        found = self.op(op)
        if not found["ok"] or action in ("", "status"):
            return found
        if action == "resume":
            return self.carry_on(op)
        if action == "leave":
            if found["state"] == "cut":
                self.db.execute("UPDATE ops SET state = 'partly', ended = ? WHERE id = ?", (time.time(), op))
            return self.op(op)
        if action != "redo":
            return _no("La acción es resume, leave o redo", "The action is resume, leave or redo")
        if not found["redo"]:
            return _no("Esto no se puede rehacer", "This cannot be redone", 409, "cannot_redo")
        lines = [r["id"] for r in self.lines() if r["what"] == "undo" and r.get("op") == op and r["state"] != "undone"]
        if not lines:
            return _no("Ya se había rehecho", "It was already redone", 409, "nothing")
        return self.undo({"ids": lines, "op": args.get("new_op"), "_redoes": op}, by, agent)

    # ------------------------------------------------------------------ routes
    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        args = {k: v[0] for k, v in req.query.items() if v}
        verb = req.path[len(ROUTE):].strip("/")
        try:
            if verb == "":
                return self.list(args)
            if verb == "groups":
                return self.groups(args)
            if verb == "one":
                return self.one(str(args.get("id") or ""))
            if verb == "count":
                return self.count(args)
            if verb == "last":
                return self.last(args)
            if verb == "op":
                return self.op(str(args["id"])) if args.get("id") else self.ops(self._int(args.get("limit"), 20, 200))
        except ValueError as error:
            es, _, en = str(error).partition(" / ")
            return _no(es, en or es)
        return None

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req) if req.path == ROUTE + "/plan" else deny_unless_hub(req)
        if denied:
            return denied
        body, verb = req.body if isinstance(req.body, dict) else {}, req.path[len(ROUTE):].strip("/")
        who = req.caller()
        by, agent = ("person", "") if who == "ui" else (str(who), str(body.get("agent_id") or ""))
        try:
            if verb == "plan":
                return self.plan(body)
            if verb == "undo":
                return self.undo({k: v for k, v in body.items() if not k.startswith("_")}, by, agent, wait_s=float(body.get("wait_s") or 25))
            if verb == "op":
                return self.act(body, by, agent)
        except ValueError as error:
            es, _, en = str(error).partition(" / ")
            return _no(es, en or es)
        return None

    # ------------------------------------------------------------------ tools
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text = {"type": "string"}
        moment = {"type": "string", "description": "18:00, ayer 18:00, 2h, 3d or an ISO date."}
        which = {"ids": {"type": "array", "items": text, "description": "Changes, as hub_changes gives them; <id>#<n> is only one place of it."},
                 "app": text, "uri": {"type": "string", "description": "hoard://<app>/<type>/<id>"}, "project": {"type": "string", "description": "A project of the desk: its id or its name."},
                 "agent": text, "session": text, "since": moment, "until": moment}
        choices = {"type": "object", "additionalProperties": {"type": "string", "enum": ["leave", "merge", "force", "also"]},
                   "description": "What to do with each clash of the preview, by its id: leave (default), merge (only what the agent did goes), force (as before, losing what came later), "
                                  "also (undo the later change of the other agent too)."}
        rows = [
            ("hub_changes", "What agents did to the person's things in every app, also in stopped ones: what changed place by place, with its before and after, who, why, and whether it can be undone.\n"
             "Qué han tocado los agentes, con su antes y su después.",
             {**which, "q": text, "by": {"type": "string", "enum": ["thing", "job", "agent", "time"], "description": "Gather them instead of listing them."},
              "id": {"type": "string", "description": "One change, with its whole texts."}, "limit": {"type": "integer", "minimum": 1, "maximum": 1000}}, [], True),
            ("hub_undo_plan", "Preview of undoing changes, a thing, a job (session), an agent or a stretch of time; with to, of leaving an app or a project as it was at an hour. Nothing changes. "
             "Shows what goes back, what clashes with later edits and what cannot be undone.\nVista previa de deshacer.",
             {**which, "to": {**moment, "description": "Leave the app, project or thing as it was then (18:00, ayer 18:00, an ISO date)."}, "choices": choices}, [], True),
            ("hub_undo", "Undo a preview made with hub_undo_plan. An agent undoes what it did itself; what others did is left ready and the answer gives where the person confirms it.\n"
             "Deshacer una vista previa.", {"plan": text, "choices": choices, "op": {"type": "string", "description": "A name for this undo: repeated with the same one, it is not done twice."}}, ["plan"], False),
            ("hub_undo_status", "How an undo went, or the last ones. action: resume one that was cut, leave it, or redo what it undid.\nCómo quedó un deshacer; seguir, dejarlo o rehacer.",
             {"id": text, "action": {"type": "string", "enum": ["status", "resume", "leave", "redo"]}}, [], False),
        ]
        return [{"name": name, "description": words, "inputSchema": {"type": "object", "properties": props, "required": need, "additionalProperties": False},
                 "annotations": {"readOnlyHint": read, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}} for name, words, props, need, read in rows]

    def handlers(self) -> dict[str, Any]:
        def guard(work: Callable[[dict[str, Any]], Any]) -> Callable[[dict[str, Any]], Any]:
            def run(args: dict[str, Any]) -> Any:
                try:
                    return work(dict(args or {}))
                except ValueError as error:
                    es, _, en = str(error).partition(" / ")
                    return _no(es, en or es)
            return run

        def changes(a: dict[str, Any]) -> dict[str, Any]:
            if a.get("id"):
                return self.one(str(a["id"]))
            return self.groups(a) if a.get("by") else self.list({"limit": 40, **a})

        def own(lines: Iterable[str]) -> bool:
            """Whether everything was done by who is calling: same agent, and same session when it has one."""
            agent, session = calling.get()
            rows = {r["id"]: r for r in self.lines()}
            mine = [rows.get(i.partition("#")[0]) for i in lines]
            return bool(agent) and all(r is not None and r["agent"] == agent and (not session or r["session"] == session) for r in mine)

        def undo(a: dict[str, Any]) -> dict[str, Any]:
            plan = self._plans.get(str(a.get("plan") or ""))
            if plan is None and not self.db.one("SELECT 1 FROM ops WHERE id = ?", (str(a.get("op") or ""),)):
                return _no("Esa vista previa ha caducado: pide otra con hub_undo_plan", "That preview has expired: ask for another with hub_undo_plan", 404, "expired")
            if plan is not None:
                hosts = plan["parts"]
                lines = [f"{h}:{i}" for h, p in hosts.items() for i in p.get("ids") or ()]
                if any("to" in p for p in hosts.values()) or not own(lines) or "also" in {**plan["choices"], **(a.get("choices") or {})}.values():
                    if a.get("choices"):
                        plan["choices"] = {str(k): str(v) for k, v in a["choices"].items()}
                    return _no("Lo que han hecho otros lo deshace la persona. Está preparado: solo tiene que confirmarlo en el Hub.",
                               "What others did is undone by the person. It is ready: they only have to confirm it in the Hub.", 409, "person_confirms",
                               plan=a.get("plan"), open=self._address(str(a.get("plan"))))
            return self.undo(a, "agent", calling.get()[0])

        def status(a: dict[str, Any]) -> dict[str, Any]:
            if not a.get("id"):
                return self.ops(10)
            if a.get("action") == "redo":
                found = self.op(str(a["id"]))
                if found.get("ok") and (found["by"] != "agent" or found["agent"] != calling.get()[0]):
                    return _no("Ese lo rehace la persona en el Hub", "The person redoes that one in the Hub", 409, "person_confirms", open=self._address("", op=str(a["id"])))
            return self.act(a, "agent", calling.get()[0])

        return {"hub_changes": guard(changes), "hub_undo_plan": guard(self.plan), "hub_undo": guard(undo), "hub_undo_status": guard(status)}

    def _address(self, plan: str, **more: str) -> str:
        return f"http://127.0.0.1:{self.hub.config.port}/#hub/changes?" + urlencode({**({"plan": plan} if plan else {}), **more})


__all__ = ["ChangesFacet", "when"]
