"""Things, routes and conversions across the family (facet ``materials``).

Every app says in its manifest what it holds, takes and gives (``x-family.materials``, contract in
``docs/commons/materials.md``). This facet

* keeps a list of the **things** of every app (``GET /api/things``): asked to each running app (``GET
  /api/family/things``) in the background and when the app says something on the bus, and kept on disk, so the list
  answers at once and holds the things of the apps that are stopped;
* relays their **previews** and files with the app's token, and keeps the last preview for when the app is stopped;
* works out the **routes** from a thing, or a loose material, to a type, an app or another thing
  (:mod:`materials_graph`);
* **converts**: a route is an errand of :mod:`flows` whose steps :mod:`materials_run` runs. An errand cut short goes on
  from the step it was at, also by itself when the Hub starts again;
* remembers what each result was **made from**, and at which revision: ``GET /api/materials/stale`` lists the results
  whose origin has changed since, and ``POST /api/materials/redo`` makes them again along the same route.

State: ``<data>/materials.db`` and the files under ``<data>/materials/``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Callable, Mapping, Optional
from urllib.parse import parse_qs, quote, urlsplit

from .. import fam_materials as fm
from .. import fam_world as fw
from ..web.urls import normalize_url
from . import own_things
from . import touched as tw
from .contract import app_request, read_token
from .core import hosted_module
from .facets import Facet, Reply, Request, deny_anonymous
from .materials_graph import Holder, Registry
from .materials_run import Runner, clean_name, file_revision

logger = logging.getLogger("hoard_hub.materials")

REFRESH_S = 60.0          # how often a running app is asked what changed
FULL_S = 900.0            # and asked for everything
MIN_GAP_S = 4.0           # never more often than this, whatever the bus says
PORTS_S = 5.0
TICK_S = 1.0
ASSET_KEEP_BYTES = 2_000_000
ASSET_KEEP_FILES = 3000
FILE_KEEP_BYTES = 16_000_000          # a solid, a sound or a PDF somebody looked at: its earlier version can be compared later
KEPT_BYTES = 2_000_000_000            # what each of the two folders of kept files may take
KEPT_KINDS = ("model/", "audio/", "video/", "application/pdf", "application/sla", "application/octet-stream", "application/vnd.", "application/rtf", "application/epub", "text/plain", "text/markdown")
RANGE_BYTES = 8 * 1024 * 1024
KEEP_VERSIONS = 30        # earlier views of each thing
RESUME_DELAY_S = 12.0
_COLUMNS = "uri, app, kind, type, title, summary, updated, created, revision, project_uri, project_title, formats, seen"


MAX_LIST = 20000


#: What a web address is to a thing when its app does not say it.
_WEB_HOW = {"page": "saved", "link": "saved", "video": "saved", "quote": "highlight", "contact": "about", "product": "watched", "recipe": "saved"}
WEB_HOWS = ("saved", "highlight", "cites", "about", "watched", "made")


def address_key(url: Any) -> str:
    """A web address as it is compared: no scheme, ``www.``, tracking, fragment or mobile host."""
    text = str(url or "").strip()
    host = re.match(r"(?i)^https?://(?:[^/?#@]*@)?([^/?#:]+)", text)
    if host and host[1].count(".") > 1:
        parts = host[1].split(".")
        text = text[:host.start(1)] + ".".join(p for i, p in enumerate(parts) if p.lower() not in ("m", "mobile", "amp") or i >= len(parts) - 2) + text[host.end(1):]
    return normalize_url(text, strip_www=True).partition("://")[2].rstrip("/")


def site_keys(url: Any) -> list[str]:
    """The keys of the whole site a page is in: the home page of a person is about them on every page of it."""
    host = address_key(url).split("/", 1)[0].split("?", 1)[0]
    return [f"site:{host}"] if host else []


def web_pages(web: Any, type_: str = "") -> list[tuple[str, str]]:
    """``(key, how)`` of what an app says in ``web``: an address, ``{url, how}`` or a list of them."""
    out: list[tuple[str, str]] = []
    for item in (web if isinstance(web, list) else [web])[:200]:
        row = item if isinstance(item, dict) else {"url": item}
        how = str(row.get("how") or "") if row.get("how") in WEB_HOWS else _WEB_HOW.get(fm.split_type(type_)[0], "cites")
        key = address_key(row.get("url")) if isinstance(row.get("url"), str) else ""
        if not key:
            continue
        out.append((key, how))
        if how == "about" and "/" not in key and "?" not in key:
            out.append((f"site:{key}", how))
    return list(dict.fromkeys(out))


# What an app answers with a code and no words, said to the person.
_WHY_NOT = {"no_format": "no sale en ese formato / it does not come out in that format", "not_found": "ya no está en su app / it is no longer in its app"}


class MaterialsFacet(Facet):
    id = "materials"

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.folder = os.path.join(hub.config.data_dir, "materials")
        os.makedirs(self.folder, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(os.path.join(hub.config.data_dir, "materials.db"), check_same_thread=False)
        self._db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS things (uri TEXT PRIMARY KEY, app TEXT NOT NULL, kind TEXT NOT NULL, type TEXT NOT NULL, title TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '', updated TEXT NOT NULL DEFAULT '', created TEXT NOT NULL DEFAULT '', revision TEXT NOT NULL DEFAULT '',
                project_uri TEXT NOT NULL DEFAULT '', project_title TEXT NOT NULL DEFAULT '', formats TEXT NOT NULL DEFAULT '[]', seen TEXT NOT NULL,
                folded TEXT NOT NULL DEFAULT '');
            CREATE INDEX IF NOT EXISTS things_updated ON things(updated DESC);
            CREATE INDEX IF NOT EXISTS things_app ON things(app, updated DESC);
            CREATE TABLE IF NOT EXISTS asked (app TEXT PRIMARY KEY, seen REAL NOT NULL, full REAL NOT NULL, error TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS previews (uri TEXT PRIMARY KEY, revision TEXT NOT NULL, body TEXT NOT NULL, ts REAL NOT NULL, aspect REAL);
            CREATE TABLE IF NOT EXISTS versions (uri TEXT NOT NULL, revision TEXT NOT NULL, body TEXT NOT NULL, ts REAL NOT NULL, until REAL NOT NULL, PRIMARY KEY (uri, revision));
            CREATE TABLE IF NOT EXISTS steps (step TEXT PRIMARY KEY, ok INTEGER NOT NULL DEFAULT 0, fail INTEGER NOT NULL DEFAULT 0, ms REAL NOT NULL DEFAULT 0,
                error TEXT NOT NULL DEFAULT '', ts REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS made (id INTEGER PRIMARY KEY AUTOINCREMENT, flow_id TEXT NOT NULL, result_uri TEXT NOT NULL DEFAULT '',
                result_path TEXT NOT NULL DEFAULT '', result_type TEXT NOT NULL, result_title TEXT NOT NULL DEFAULT '', result_rev TEXT NOT NULL DEFAULT '',
                app TEXT NOT NULL DEFAULT '', source_uri TEXT NOT NULL DEFAULT '', source_path TEXT NOT NULL DEFAULT '', source_title TEXT NOT NULL DEFAULT '',
                source_rev TEXT NOT NULL DEFAULT '', route TEXT NOT NULL, options TEXT NOT NULL DEFAULT '{}', whole INTEGER NOT NULL DEFAULT 1,
                into_uri TEXT NOT NULL DEFAULT '', replaced_by INTEGER, told_rev TEXT NOT NULL DEFAULT '', ts REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS made_source ON made(source_uri);
            CREATE INDEX IF NOT EXISTS made_result ON made(result_uri);
            CREATE TABLE IF NOT EXISTS receivers (app TEXT PRIMARY KEY, fields TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS webs (key TEXT NOT NULL, uri TEXT NOT NULL, how TEXT NOT NULL, own INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(key, uri, how));
            CREATE INDEX IF NOT EXISTS webs_uri ON webs(uri);
        """)
        # What the facet ``world`` keeps: the traits of a thing by moment, and of each result the moment and the traits it was made with.
        for table, column in (("things", "touched TEXT NOT NULL DEFAULT ''"), ("things", "traits TEXT NOT NULL DEFAULT ''"), ("made", "source_at TEXT NOT NULL DEFAULT ''"), ("made", "reads TEXT NOT NULL DEFAULT ''"),
                              ("made", "used TEXT NOT NULL DEFAULT ''"), ("made", "offer TEXT NOT NULL DEFAULT ''"), ("made", "offers INTEGER")):
            if column.split()[0] not in {r[1] for r in self._db.execute(f"PRAGMA table_info({table})")}:
                self._db.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
        self._db.commit()
        self._registry: Optional[Registry] = None
        self._fields: dict[tuple[str, str], list[dict[str, Any]]] = {
            (r["app"], tool): fields for r in self.rows("SELECT * FROM receivers") for tool, fields in json.loads(r["fields"]).items()}
        self._read: dict[str, float] = {}
        self._ports: tuple[float, set[int]] = (0.0, set())
        self._mute: dict[str, float] = {}                          # apps that did not answer a preview, and until when they are not asked again
        self._dirty: dict[str, float] = {}
        self._busy: set[str] = set()
        self.closing = threading.Event()
        self._wake = threading.Event()
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="materials")
        self._off = None
        self._listeners: list[Any] = []
        self.runner = Runner(self)

    # -- life ---------------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        self._off = self.hub.events.subscribe(self._heard)
        threading.Thread(target=self._loop, name="materials", daemon=True).start()
        timer = threading.Timer(RESUME_DELAY_S, self.runner.go_on)
        timer.daemon = True
        timer.start()

    def close(self) -> None:
        self.closing.set()
        self._wake.set()
        if self._off:
            self._off()
        self._pool.shutdown(wait=False, cancel_futures=True)
        self.runner.join()
        with self._lock:
            try:
                self._db.close()
            except Exception:  # noqa: BLE001
                pass

    def manifests_changed(self, _app_ids: list[str]) -> None:
        self._registry = None

    def registry(self) -> Registry:
        found = self._registry
        if found is None:
            guests = [f.guest for f in getattr(self.hub, "facets", None) or [] if f.guest]
            found = Registry([{"id": a.id, "name": a.name, "family": a.family} for a in self.hub.apps]
                             + [{"id": g["id"], "name": g["name"], "family": {"materials": g["materials"]}} for g in guests])
            for g in guests:                                     # it takes things; most have no list of their own to be asked for
                if not g.get("lists"):
                    found.declared.pop(g["id"], None)
            found.fields = self._fields
            self._registry = found
        return found

    # -- the store -----------------------------------------------------------------------------------------------------------
    def rows(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            cursor = self._db.execute(sql, args)
            names = [c[0] for c in cursor.description]
            return [dict(zip(names, row)) for row in cursor.fetchall()]

    def write(self, sql: str, args: tuple = ()) -> int:
        with self._lock:
            cursor = self._db.execute(sql, args)
            self._db.commit()
            return int(cursor.lastrowid or 0)

    # -- who wants to know what changes ------------------------------------------------------------------------------------------
    def on_change(self, fn: Any) -> Any:
        """Call ``fn(rows)`` when a refresh finds something new, changed or gone: ``[{uri, app, kind, type, title, summary,
        project, updated, revision, gone}]``. It runs in the refreshing thread. Returns a function that stops it."""
        self._listeners.append(fn)

        def off() -> None:
            if fn in self._listeners:
                self._listeners.remove(fn)
        return off

    @staticmethod
    def _plain_row(r: dict[str, Any], gone: bool = False) -> dict[str, Any]:
        return {**{k: r[k] for k in ("uri", "app", "kind", "type", "title", "summary", "updated", "revision")},
                "project": {"uri": r["project_uri"], "title": r["project_title"]} if r["project_uri"] or r["project_title"] else None, "gone": gone}

    def all_rows(self) -> list[dict[str, Any]]:
        """Every kept thing, in the shape :meth:`on_change` gives, with ``apart`` (own_things) when it is not the person's work."""
        apart = self.apart()
        return [{**self._plain_row(r), "touched": r["touched"] or r["updated"], "apart": apart(r)} for r in self.rows(f"SELECT {_COLUMNS}, touched FROM things ORDER BY updated DESC, uri")]

    def _without_view(self) -> dict[str, str]:
        """The tables and pages whose view, already seen, has nothing in it, with the revision it was seen in. Each view is read once."""
        seen: dict[tuple[str, str, float], bool] = getattr(self, "_bare", {})
        now = {(r["uri"], r["revision"], r["ts"]) for r in self.rows("SELECT p.uri, p.revision, p.ts FROM previews p JOIN things t ON t.uri=p.uri "
                                                                    "WHERE t.type='table' OR t.type LIKE 'table/%' OR t.type='page' OR t.type LIKE 'page/%'")}
        out = {k: v for k, v in seen.items() if k in now}
        for uri, revision, ts in now - set(out):
            row = next(iter(self.rows("SELECT body FROM previews WHERE uri=?", (uri,))), None)
            try:
                body = json.loads(row["body"]) if row else {}
            except ValueError:
                body = {}
            out[(uri, revision, ts)] = own_things.is_bare(body.get("blocks") if isinstance(body, dict) else body)
        self._bare = out
        return {uri: revision for (uri, revision, _ts), empty in out.items() if empty}

    def apart(self) -> Callable[[Mapping[str, Any]], str]:
        """What tells ``found`` (a robot gathered it) and ``log`` (a machine wrote it down) from what is somebody's: '' ."""
        kinds, whole = self.registry().kinds, {}
        for r in self.rows("SELECT app, kind, max(type) AS type, count(*) AS n, count(DISTINCT title) AS names, "
                           "sum(title LIKE 'http://%' OR title LIKE 'https://%' OR title LIKE 'www.%') AS addresses FROM things GROUP BY app, kind"):
            whole[(r["app"], r["kind"])] = own_things.kind_apart(r["n"], r["names"], r["addresses"] or 0, type_=r["type"], key=(r["app"], r["kind"]),
                                                                 gathered=bool((kinds.get((r["app"], r["kind"])) or {}).get("gathered")))
        return lambda r: whole.get((r["app"], r["kind"])) or ("found" if own_things.is_address(r["title"]) else "")

    def _changed(self, rows: list[dict[str, Any]]) -> None:
        for fn in list(self._listeners) if rows else ():
            try:
                fn(rows)
            except Exception:  # noqa: BLE001 - a listener never stops the refresh
                logger.exception("a listener of the things failed")

    # -- which apps answer now -------------------------------------------------------------------------------------------------
    def _listening(self) -> set[int]:
        """The ports somebody listens on, at most a few seconds old; read again behind the answer, never in front of it
        (reading them is slow on Windows)."""
        when, ports = self._ports
        if not when:
            return self.read_ports()
        if time.monotonic() - when > PORTS_S and "ports" not in self._busy:
            self._busy.add("ports")
            try:
                self._pool.submit(self.read_ports, fresh=False)
            except RuntimeError:
                self._busy.discard("ports")
        return ports

    def read_ports(self, *, fresh: bool = True) -> set[int]:
        """The ports somebody listens on. ``fresh`` looks at the machine now (an app just started or stopped); otherwise a
        look another part of the Hub took a moment ago will do."""
        from . import procs
        try:
            if fresh:
                procs.forget_listeners()
            ports = set(procs.listening_pids())
        except Exception:  # noqa: BLE001
            ports = self._ports[1]
        self._ports = (time.monotonic(), ports)
        self._busy.discard("ports")
        return ports

    def host(self, app_id: str) -> Any:
        app = self.hub.get(app_id)
        hosted = hosted_module(app) if app is not None else None
        return self.hub.get(hosted[0]) if hosted else app

    def elsewhere(self, app: Any) -> Optional[dict[str, Any]]:
        try:
            return self.hub._on_spark(app)
        except Exception:  # noqa: BLE001
            return None

    def status(self, app_id: str) -> dict[str, Any]:
        """``{running, can_start, reason, remote?}`` without asking the app anything."""
        guest = self.hub.guest(app_id)
        if guest is not None:
            return guest.guest_status()
        app = self.host(app_id)
        if app is None:
            return {"running": False, "can_start": False, "reason": "not_installed"}
        remote = self.elsewhere(app)
        if remote is not None:
            up = remote.get("state") == "running"
            return {"running": up, "can_start": False, "reason": "" if up else "stopped_elsewhere", "remote": True}
        return {"running": app.port in self._listening(), "can_start": bool(app.launchable), "reason": app.launch_reason or "cannot_start"}

    # -- asking the apps ---------------------------------------------------------------------------------------------------------
    def _heard(self, event: dict[str, Any]) -> None:
        """An app said something on the bus, or a tool of it was called through the Hub: look at it again soon."""
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        kind, app = str(event.get("type") or ""), str(event.get("source") or "")
        if kind == "hub.call" or kind.startswith("hub.app."):
            app = str(data.get("app") or "")
        if app and app in self.registry().declared:
            self._dirty[app] = time.monotonic()
            self._wake.set()

    def _loop(self) -> None:
        try:                                            # what was kept before there was ``touched``, also of the apps that are closed
            for r in self.rows("SELECT DISTINCT app FROM things WHERE touched=''"):
                self._touch(r["app"], {})
        except Exception:  # noqa: BLE001 - each app says it again when it is read
            logger.exception("the days of the things could not be worked out")
        while not self.closing.is_set():
            self._wake.wait(TICK_S if self._dirty else 5.0)
            self._wake.clear()
            if self.closing.is_set():
                return
            try:
                for app in self._due():
                    self._submit(app)
                for app in self._unread():
                    self._pool.submit(self.read_fields, app)
            except Exception:  # noqa: BLE001 - the list goes on with what it has
                logger.exception("the refresh of things failed")
            self.closing.wait(TICK_S)

    def _due(self) -> list[str]:
        asked = {r["app"]: r for r in self.rows("SELECT * FROM asked")}
        now, out = time.time(), []
        for app in self.registry().declared:
            if app in self._busy or not self.status(app)["running"]:
                continue
            seen = (asked.get(app) or {}).get("seen", 0.0)
            heard = self._dirty.get(app)
            if now - seen > REFRESH_S or (heard is not None and time.monotonic() - heard > 0.8 and now - seen > MIN_GAP_S):
                out.append(app)
        return out

    def _unread(self) -> list[str]:
        """The running apps with receivers (``handoffs``) whose fields have not been read, or not for a while."""
        now = time.monotonic()
        return [a for a in {a for a, e in self.registry().accepts if e.get("handoff")}
                if now - self._read.get(a, -FULL_S) >= FULL_S and self.status(a)["running"]]

    def read_fields(self, app: str) -> None:
        """Keep what the receivers of an app ask for, so a route says it before it is taken."""
        from .handoffs import compose
        self._read[app] = time.monotonic()
        try:
            tools = {t.get("name"): t for t in self.hub.app_tools(app).get("tools") or [] if isinstance(t, dict)}
            for owner, entry in self.registry().accepts:
                if owner == app and entry.get("handoff") and entry["tool"] in tools:
                    self._fields[(app, entry["tool"])] = compose(tools[entry["tool"]], entry["args"].get("payload") or {})["fields"]
            if tools:                                                    # it is known too while the app is stopped
                self.write("INSERT OR REPLACE INTO receivers(app, fields) VALUES(?,?)",
                           (app, json.dumps({tool: fields for (owner, tool), fields in self._fields.items() if owner == app}, ensure_ascii=False)))
        except Exception:  # noqa: BLE001 - the step itself asks for what is missing
            if not self.closing.is_set():
                logger.exception("could not read the receivers of %s", app)

    def _submit(self, app: str) -> None:
        with self._lock:
            if app in self._busy:
                return
            self._busy.add(app)
        try:
            self._pool.submit(self._refresh_quietly, app)
        except RuntimeError:
            self._busy.discard(app)

    def _refresh_quietly(self, app: str) -> None:
        try:
            self.refresh(app)
        except Exception:  # noqa: BLE001
            if not self.closing.is_set():
                logger.exception("could not read the things of %s", app)
        finally:
            self._busy.discard(app)

    def ask(self, app_id: str, path: str, timeout: float = 8.0) -> tuple[Optional[int], Any]:
        guest = self.hub.guest(app_id)
        if guest is not None:
            return guest.guest_ask(path, timeout)
        app = self.hub.get(app_id)
        if app is None:
            return None, {"error": f"unknown app: {app_id}"}
        return app_request(self.hub.reachable(app), "GET", path, timeout=timeout)

    def refresh(self, app: str, *, full: bool = False) -> dict[str, Any]:
        """Ask one app for its things and keep them. Everything now and then (what is gone goes), else what changed."""
        self._dirty.pop(app, None)
        last = next(iter(self.rows("SELECT * FROM asked WHERE app=?", (app,))), None)
        now = time.time()
        full = full or last is None or bool(last["error"]) or now - last["full"] > FULL_S
        query = f"{fm.THINGS_PATH}?limit={fm.MAX_THINGS}"
        if not full:
            newest = self.rows("SELECT max(updated) AS u FROM things WHERE app=?", (app,))[0]["u"]
            if newest:
                query += "&since=" + quote(newest, safe="")
        status, body = self.ask(app, query)
        if status != 200 or not isinstance(body, dict) or not isinstance(body.get("things"), list):
            error = f"answered {status}" if status else str((body or {}).get("error") if isinstance(body, dict) else "") or "not reachable"
            self.write("INSERT INTO asked(app, seen, full, error) VALUES(?,?,0,?) ON CONFLICT(app) DO UPDATE SET seen=excluded.seen, error=excluded.error",
                       (app, now, error[:200]))
            return {"ok": False, "app": app, "error": error}
        rows = [r for r in body["things"] if isinstance(r, dict) and fm.parse_uri(r.get("uri")) and fm.is_type(r.get("type"))]
        changed = self._keep(app, rows)
        if full:
            listed = {r["uri"] for r in rows}
            oldest = min((fm.iso(r.get("updated")) or "" for r in rows), default="") if body.get("more") else ""
            for r in self.rows("SELECT uri, updated FROM things WHERE app=?", (app,)):
                if r["uri"] not in listed and r["updated"] >= oldest:
                    self._forget(r["uri"])
        self.write("INSERT INTO asked(app, seen, full, error) VALUES(?,?,?,'') ON CONFLICT(app) DO UPDATE SET seen=excluded.seen, error='', "
                   "full=CASE WHEN excluded.full>0 THEN excluded.full ELSE asked.full END", (app, now, now if full else 0.0))
        for uri in changed:
            self._tell_stale(uri)
        return {"ok": True, "app": app, "things": len(rows), "changed": len(changed), "full": full}

    def _forget(self, uri: str) -> None:
        old = self.rows(f"SELECT {_COLUMNS} FROM things WHERE uri=?", (uri,))
        self.write("DELETE FROM things WHERE uri=?", (uri,))
        self.write("DELETE FROM previews WHERE uri=?", (uri,))
        self.write("DELETE FROM webs WHERE uri=?", (uri,))
        self._changed([self._plain_row(r, gone=True) for r in old])

    # -- the web page a thing is, or speaks of -------------------------------------------------------------------------------------
    def on_web(self, uri: str, web: Any, *, type_: str = "", keep: bool = False) -> None:
        """Keep the web addresses of a thing: ``web`` as its app sends it (an address, or ``{url, how}``, or a list). Those of
        a conversion (``keep``) stay when the app sends its own."""
        found = web_pages(web, type_)
        with self._lock:
            if not keep:
                self._db.execute("DELETE FROM webs WHERE uri=? AND own=0", (uri,))
            self._db.executemany("INSERT OR IGNORE INTO webs(key, uri, how, own) VALUES(?,?,?,?)", [(key, uri, how, int(keep)) for key, how in found])
            self._db.commit()

    def at_web(self, url: str) -> list[dict[str, Any]]:
        """The things that are at a web address or speak of it: kept rows with ``how``."""
        keys = [address_key(url), *site_keys(url)]
        if not keys[0]:
            return []
        rows = self.rows(f"SELECT w.how, w.key, {', '.join('t.' + c for c in _COLUMNS.split(', '))} FROM webs w JOIN things t ON t.uri=w.uri "
                         f"WHERE w.key IN ({','.join('?' * len(keys))}) ORDER BY t.updated DESC LIMIT 200", tuple(keys))
        return [{**self._plain_row(r), "how": r["how"]} for r in rows]

    def _keep(self, app: str, rows: list[dict[str, Any]]) -> list[str]:
        """Store the rows; the addresses whose revision is another than the one known."""
        seen, changed, told, was = fm.iso(time.time()), [], [], {}
        names = _COLUMNS.split(", ")
        with self._lock:
            for r in rows:
                old = self._db.execute(f"SELECT {_COLUMNS}, touched FROM things WHERE uri=?", (r["uri"],)).fetchone()
                before = self._plain_row(dict(zip(names, old))) if old else None
                project = r.get("project") if isinstance(r.get("project"), dict) else {}
                title, summary = str(r.get("title") or "")[:300], str(r.get("summary") or "")[:160]
                values = (r["uri"], app, str(r.get("kind") or ""), str(r["type"]), title, summary, fm.iso(r.get("updated")) or "", fm.iso(r.get("created")) or "",
                          str(r.get("revision") or ""), str(project.get("uri") or ""), str(project.get("title") or ""),
                          json.dumps([f for f in r.get("formats") or [] if fm.is_type(f)]), seen)
                now = self._plain_row(dict(zip(names, values)))
                if before != now:
                    told.append(now)
                    if before is not None and before["revision"] != now["revision"]:
                        changed.append(r["uri"])
                if old:
                    was[r["uri"]] = {**dict(zip(names, old)), "touched": old[-1]}
                touched = fm.iso(r.get("touched")) or (old[-1] if old and before["updated"] == now["updated"] else "")
                self._db.execute(f"INSERT OR REPLACE INTO things({_COLUMNS}, folded, touched) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                 (*values, fm._fold(f"{title} {summary} {project.get('title') or ''}"), touched))
                stages = fw.clean_stages(r.get("traits"))
                if stages:
                    self._db.execute("UPDATE things SET traits=? WHERE uri=?", (json.dumps({"stages": stages}, ensure_ascii=False), r["uri"]))
                if r.get("web") or before is not None:
                    self.on_web(r["uri"], r.get("web"), type_=str(r["type"]))
            self._db.commit()
        self._touch(app, was)
        self._changed(told)
        return changed

    def _touch(self, app: str, was: Mapping[str, Mapping[str, Any]]) -> None:
        """Say when something was last done with what was just written (:mod:`touched`). ``was``: the rows as they were."""
        if not self.rows("SELECT 1 FROM things WHERE app=? AND touched='' LIMIT 1", (app,)):
            return
        rows = self.rows("SELECT uri, title, summary, project_title, revision, updated, created, touched FROM things WHERE app=?", (app,))
        many = tw.crowd(tw.old_when_written(r) for r in rows)
        back, events = self.hub.facet("coming_back"), self.hub.events
        visits = back.visits(0.0) if back is not None else []

        def somebody(uri: str, at: float) -> bool:
            if not visits or at < visits[0][0] or any(a - tw.HERE_S <= at <= b + tw.HERE_S for a, b in visits):
                return True
            return bool(events.query(type="agent.write|materials.converted", since_ts=at - tw.NEAR_S, until_ts=at + tw.NEAR_S, limit=1, text=uri.rsplit("/", 1)[-1]))
        first = [r for r in rows if not r["touched"] and r["uri"] not in was and tw.automatic(r["revision"])]
        desk = self.hub.facet("desk") if first else None
        past = tw.last_told(desk.db.query("SELECT uri, ts, title, summary FROM history WHERE app=? AND gone=0 ORDER BY uri, ts, id", (app,))) if desk is not None else {}
        said = []
        for r in rows:
            if not r["touched"]:
                told = past.get(r["uri"]) if r["uri"] not in was else None
                said.append((min(told or r["created"] or r["updated"], r["updated"]) if told is not None and tw.old_when_written(r) else tw.when(r, was.get(r["uri"]), many, somebody), r["uri"]))
            elif r["touched"] == r["updated"] and r["created"] and many(tw.old_when_written(r)):              # the rest of them came later
                said.append((tw.when(r, None, many, somebody), r["uri"]))
        with self._lock:
            self._db.executemany("UPDATE things SET touched=? WHERE uri=?", said)
            self._db.commit()

    def _kept(self, ref: fm.Ref) -> Optional[dict[str, Any]]:
        """The kept row of a thing, however its address was written (an id with bars may come encoded or not)."""
        forms = ref.forms()
        return next(iter(self.rows(f"SELECT {_COLUMNS}, touched, traits FROM things WHERE uri IN ({','.join('?' * len(forms))})", tuple(forms))), None)

    def look(self, uri: Any, *, fresh: bool = False) -> Optional[dict[str, Any]]:
        """One thing: what is kept, or what its app says now (``fresh``, or when it is not kept)."""
        ref = fm.parse_uri(uri)
        if ref is None:
            return None
        row = self._kept(ref)
        if (row is None or fresh) and ref.app in self.registry().declared and self.status(ref.app)["running"]:
            status, body = self.ask(ref.app, f"{fm.THINGS_PATH}?uri={quote(ref.uri, safe='')}")
            things = body.get("things") if status == 200 and isinstance(body, dict) else None
            if things:
                for changed in self._keep(ref.app, [t for t in things if isinstance(t, dict) and fm.same_thing(t.get("uri"), ref.uri) and fm.is_type(t.get("type"))]):
                    self._tell_stale(changed)
                row = self._kept(ref) or row
            elif status == 404 and row is not None and isinstance(body, dict) and body.get("reason") == "not_found":
                self._forget(row["uri"])
                row = None
        return row

    # -- the list ----------------------------------------------------------------------------------------------------------------
    def _shown(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        made = self.rows("SELECT m.*, s.revision AS now_rev, s.traits AS now_traits FROM made m LEFT JOIN things s ON s.uri=m.source_uri WHERE m.whole=1 "
                         "AND m.replaced_by IS NULL AND m.offer IN ('', 'kept') ORDER BY m.id") if rows else []
        remade = self._remade() if made else set()
        aspects = {r["uri"]: r["aspect"] for r in self.rows("SELECT uri, aspect FROM previews WHERE aspect IS NOT NULL")} if rows else {}
        states = {app: self.status(app) for app in {r["app"] for r in rows}}
        bare = self._without_view() if rows else {}
        origin, behind = {}, {}
        for m in made:
            late = self._late(m)
            if m["result_uri"]:
                origin[m["result_uri"]] = {"uri": m["source_uri"] or None, "path": m["source_path"] or None, "title": m["source_title"], "outdated": late}
            if late and m["id"] not in remade:
                behind[m["source_uri"]] = behind.get(m["source_uri"], 0) + 1
        reg, out, apart = self.registry(), [], self.apart() if rows else None
        for r in rows:
            state, aside = states[r["app"]], apart(r)
            out.append({
                **({"apart": aside} if aside else {}), **({"bare": True} if r["uri"] in bare and (bare[r["uri"]] == r["revision"] or not r["summary"]) else {}),
                "uri": r["uri"], "app": r["app"], "app_name": reg.names.get(r["app"], r["app"]), "kind": r["kind"], "type": r["type"],
                "type_label": (reg.kinds.get((r["app"], r["kind"])) or {}).get("label") or fm.label_of(r["type"]),
                "title": own_things.title_of(r["title"], r["summary"]), "summary": r["summary"], "updated": r["updated"] or None, "created": r["created"] or None, "revision": r["revision"],
                **({"touched": r["touched"]} if r.get("touched") and r["touched"] != r["updated"] else {}),
                "project": {"uri": r["project_uri"], "title": r["project_title"]} if r["project_uri"] or r["project_title"] else None,
                "formats": json.loads(r["formats"]), "running": state["running"], "can_start": state["can_start"], "seen": r["seen"],
                "aspect": aspects.get(r["uri"]), "stale": behind.get(r["uri"], 0), "made_from": origin.get(r["uri"])})
        return out

    def things(self, *, type_: str = "", app: str = "", q: str = "", since: str = "", project: str = "", limit: int = 60, offset: int = 0) -> dict[str, Any]:
        started = time.perf_counter()
        reg = self.registry()
        known = list(reg.names) or [""]
        base, base_args = [f"app IN ({','.join('?' * len(known))})"], list(known)
        for word in fm._fold(q).split()[:8]:
            base.append("folded LIKE ? ESCAPE '\\'")
            base_args.append("%" + re.sub(r"([%_\\])", r"\\\1", word) + "%")
        where, args = list(base), list(base_args)
        types = [t for t in str(type_ or "").split(",") if t]
        if types:
            where.append("(" + " OR ".join("type=? OR type LIKE ?" for _ in types) + ")")
            args += [v for t in types for v in (t, t + "/%")]
        apps = [a for a in str(app or "").split(",") if a]
        if apps:
            where.append(f"app IN ({','.join('?' * len(apps))})")
            args += apps
        if fm.iso(since):
            where.append("updated>=?")
            args.append(fm.iso(since))
        if project:
            where.append("(project_uri=? OR project_title=?)")
            args += [project, project]
        limit, offset = max(1, min(MAX_LIST, int(limit or 60))), max(0, int(offset or 0))
        clause = " AND ".join(where)
        total = self.rows(f"SELECT count(*) AS n FROM things WHERE {clause}", tuple(args))[0]["n"]
        rows = self.rows(f"SELECT {_COLUMNS}, touched FROM things WHERE {clause} ORDER BY updated DESC, uri LIMIT ? OFFSET ?", (*args, limit, offset))
        by_app: dict[str, int] = {}
        by_type: dict[str, int] = {}
        for c in self.rows(f"SELECT app, type, count(*) AS n FROM things WHERE {' AND '.join(base)} GROUP BY app, type", tuple(base_args)):
            by_app[c["app"]] = by_app.get(c["app"], 0) + c["n"]
            kind = c["type"].split("/")[0]
            by_type[kind] = by_type.get(kind, 0) + c["n"]
        asked = {r["app"]: r for r in self.rows("SELECT * FROM asked")}
        listed = []
        for app_id in sorted(set(reg.declared) | set(by_app), key=lambda a: reg.names.get(a, a).casefold()):
            state, last = self.status(app_id), asked.get(app_id)
            if self.hub.guest(app_id) is not None and not state["running"] and not by_app.get(app_id):
                continue                                                     # not there, and it has never been
            listed.append({"app": app_id, "name": reg.names.get(app_id, app_id), "running": state["running"], "can_start": state["can_start"],
                           "seen": fm.iso(last["seen"]) if last else None, "things": by_app.get(app_id, 0),
                           **({"error": last["error"]} if last and last["error"] else {})})
            if state["running"] and app_id in reg.declared and (last is None or time.time() - last["seen"] > 15):
                self._submit(app_id)
        shown = {"total": total, "things": self._shown(rows), "apps": listed,
                 "types": [{"type": t, "label": fm.label_of(t), "things": n} for t, n in sorted(by_type.items(), key=lambda p: -p[1])]}
        # The version is of what is seen: when an app was last asked is not a change.
        body = {**shown, **{part: [{k: v for k, v in r.items() if k != "seen"} for r in shown[part]] for part in ("things", "apps")}}
        version = hashlib.sha1(json.dumps(body, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
        return {"ok": True, "version": version, **shown, "took_ms": round((time.perf_counter() - started) * 1000, 1)}

    def one(self, uri: Any) -> dict[str, Any]:
        row = self.look(uri, fresh=True)
        if row is None:
            return {"ok": False, "status": 404, "error": "no app has that thing", "reason": "not_found"}
        out = self._shown([row])[0]
        out["made"] = [self.made_row(m) for m in self.made("m.source_uri=? AND m.whole=1 AND m.replaced_by IS NULL", (row["uri"],))]
        embeds = self.hub.facet("embeds")
        if embeds is not None:                                           # the documents that show it, and what it shows
            around = embeds.around(row["uri"])
            out["embedded_in"], out["embeds"] = around["in"], around["holds"]
        return {"ok": True, "thing": out}

    # -- previews and files --------------------------------------------------------------------------------------------------------
    def _relayed(self, app: str, node: Any) -> Any:
        """A preview with the addresses of the app's own origin as addresses of the Hub's page."""
        if isinstance(node, list):
            return [self._relayed(app, v) for v in node]
        if not isinstance(node, dict):
            return node
        out = {}
        for k, v in node.items():
            if k in ("src", "poster", "image") and isinstance(v, str) and v.startswith("/") and not v.startswith("//"):
                out[k] = f"/api/things/asset?app={quote(app, safe='')}&src={quote(v, safe='')}"
            else:
                out[k] = self._relayed(app, v) if k in ("blocks", "images") else v
        return out

    def preview(self, uri: Any, revision: str = "", at: str = "", full: bool = False) -> dict[str, Any]:
        """The app's own view of a thing, or the last one kept when the app does not answer (``saved: true``). ``revision`` or
        ``at`` (a date): an earlier version, from the app or from what the Hub kept. ``full``: texts and tables whole."""
        ref = fm.parse_uri(uri)
        if ref is None:
            return {"ok": False, "status": 400, "reason": "bad_uri", "error": "uri must be hoard://<app>/<kind>/<id>"}
        row = self._kept(ref)
        key, name, reason = row["uri"] if row else ref.uri, self.registry().names.get(ref.app, ref.app), "stopped"
        if revision or at:
            return self._version(ref, key, name, str(revision), str(at), full)
        if self.status(ref.app)["running"] and (full or time.monotonic() >= self._mute.get(ref.app, 0.0)):
            status, body = self.ask(ref.app, f"{fm.PREVIEW_PATH}?uri={quote(ref.uri, safe='')}{'&full=1' if full else ''}", timeout=20.0)
            if status is None:                                    # it is up and does not answer: its other things are shown as they were kept, without waiting for each
                self._mute[ref.app] = time.monotonic() + 20.0
            if status == 200 and isinstance(body, dict) and isinstance(body.get("blocks"), list):
                shown = {**self._relayed(ref.app, body), "app": ref.app, "app_name": name, "saved": False}
                if full:
                    return shown
                self._archive(key, str(body.get("revision") or ""))
                self.write("INSERT INTO previews(uri, revision, body, ts, aspect) VALUES(?,?,?,?,?) ON CONFLICT(uri) DO UPDATE SET revision=excluded.revision, "
                           "body=excluded.body, ts=excluded.ts, aspect=coalesce(excluded.aspect, previews.aspect)",
                           (key, str(body.get("revision") or ""), json.dumps(shown, ensure_ascii=False), time.time(), self._aspect(shown)))
                return shown
            if status == 404 and isinstance(body, dict) and body.get("reason") == "not_found":
                return {"ok": False, "status": 404, "reason": "not_found", "error": "that thing is no longer there"}
            reason = f"answered {status}" if status else "not reachable"
        kept = next(iter(self.rows("SELECT body, ts FROM previews WHERE uri=?", (key,))), None)
        if kept:
            return {**json.loads(kept["body"]), "saved": True, "saved_at": fm.iso(kept["ts"])}
        row = row or self.look(ref.uri)
        if row is None:
            return {"ok": False, "status": 404, "reason": "not_found", "error": "no app has that thing"}
        blocks = [{"as": "text", "text": row["summary"], "format": "plain", "truncated": False}] if row["summary"] else []
        return {"ok": True, "v": fm.VERSION, "uri": key, "app": ref.app, "app_name": name, "title": row["title"], "type": row["type"], "revision": row["revision"],
                "summary": row["summary"], "updated": row["updated"], "blocks": blocks, "saved": True, "reason": reason}

    # -- earlier versions ------------------------------------------------------------------------------------------------------------
    def _archive(self, uri: str, revision: str) -> None:
        """The view kept of a thing goes to its earlier versions when another revision takes its place, with its pictures."""
        old = next(iter(self.rows("SELECT revision, body, ts FROM previews WHERE uri=?", (uri,))), None)
        if not old or not old["revision"] or old["revision"] == revision:
            return

        def keep(node: Any) -> Any:
            if isinstance(node, list):
                return [keep(v) for v in node]
            if not isinstance(node, dict):
                return node
            out = {}
            for k, v in node.items():
                if k in ("src", "poster", "image") and isinstance(v, str) and v.startswith("/api/things/asset?app="):
                    query = parse_qs(urlsplit(v).query)
                    kept = self._archive_asset(query["app"][0], query["src"][0])
                    out[k] = kept or v
                    if not kept and k == "src" and "/asset?uri=" in query["src"][0]:      # that address gives today's file
                        out["lost"] = True
                else:
                    out[k] = keep(v) if k in ("blocks", "images") else v
            return out

        try:
            body = json.dumps(keep(json.loads(old["body"])), ensure_ascii=False)
        except (ValueError, KeyError, OSError):
            return
        self.write("INSERT INTO versions(uri, revision, body, ts, until) VALUES(?,?,?,?,?) ON CONFLICT(uri, revision) DO UPDATE SET body=excluded.body, until=excluded.until",
                   (uri, old["revision"], body, old["ts"], time.time()))
        self.write("DELETE FROM versions WHERE uri=? AND revision NOT IN (SELECT revision FROM versions WHERE uri=? ORDER BY until DESC LIMIT ?)", (uri, uri, KEEP_VERSIONS))

    def _archive_asset(self, app: str, src: str) -> Optional[str]:
        """The address of a copy that no longer changes of a picture the Hub kept, or None when it has none."""
        kept = os.path.join(self.folder, "assets", hashlib.sha1(f"{app} {src}".encode()).hexdigest())
        if not os.path.isfile(kept) or not os.path.isfile(kept + ".type"):
            return None
        with open(kept, "rb") as fh:
            body = fh.read()
        with open(kept + ".type", encoding="utf-8") as fh:
            kind = fh.read()
        name = hashlib.sha256(body).hexdigest()
        target = os.path.join(self.folder, "versions", name)
        if not os.path.isfile(target):
            os.makedirs(os.path.dirname(target), exist_ok=True)
            for path, data in ((target + ".type", kind.encode("utf-8")), (target, body)):
                with open(path, "wb") as fh:
                    fh.write(data)
            self._prune(os.path.dirname(target))
        return f"/api/things/asset?kept={name}"

    @staticmethod
    def _saved(body: bytes, kind: str, range_: str, **headers: str) -> Reply:
        """A kept file, whole or the piece asked for: without pieces a sound or a video cannot be moved about in."""
        headers = {"Accept-Ranges": "bytes", **headers}
        match = re.fullmatch(r"bytes=(\d+)-(\d*)", range_ or "")
        first = int(match.group(1)) if match else 0
        if not match or first >= len(body):
            return Reply(body=body, content_type=kind, headers=headers)
        last = min(len(body) - 1, int(match.group(2)) if match.group(2) else first + RANGE_BYTES - 1)
        return Reply(status=206, body=body[first:last + 1], content_type=kind, headers={**headers, "Content-Range": f"bytes {first}-{last}/{len(body)}"})

    def kept_asset(self, name: str, range_: str = "") -> Any:
        path = os.path.join(self.folder, "versions", name)
        if not re.fullmatch(r"[0-9a-f]{64}", name) or not os.path.isfile(path):
            return {"ok": False, "status": 404, "error": "not found"}
        with open(path, "rb") as fh, open(path + ".type", encoding="utf-8") as kind:
            return self._saved(fh.read(), kind.read(), range_, **{"Cache-Control": "private, max-age=31536000, immutable"})

    def _version(self, ref: fm.Ref, key: str, name: str, revision: str, at: str, full: bool) -> dict[str, Any]:
        missing = {"ok": False, "status": 404, "reason": "no_version", "error": "that version is no longer kept"}
        when = fm.iso(at) if at else ""
        if at and not when:
            return {"ok": False, "status": 400, "reason": "bad_date", "error": "at must be a date"}
        if self.status(ref.app)["running"]:
            asked = f"&revision={quote(revision, safe='')}" if revision else f"&at={quote(when or '', safe='')}"
            status, body = self.ask(ref.app, f"{fm.PREVIEW_PATH}?uri={quote(ref.uri, safe='')}{asked}{'&full=1' if full else ''}", timeout=20.0)
            # an app copied before this existed answers with the one of now: it only counts when that is the one asked for
            if status == 200 and isinstance(body, dict) and isinstance(body.get("blocks"), list) and (body.get("asked") or (revision and str(body.get("revision") or "") == revision)):
                return {**self._relayed(ref.app, body), "app": ref.app, "app_name": name, "saved": False, "asked": revision or when}
        now = next(iter(self.rows("SELECT revision, body, ts FROM previews WHERE uri=?", (key,))), None)
        if revision:
            found = now if now and now["revision"] == revision else next(iter(self.rows("SELECT body, ts FROM versions WHERE uri=? AND revision=?", (key, revision))), None)
        else:
            stamp = datetime.fromisoformat(str(when).replace("Z", "+00:00")).timestamp()
            found = now if now and now["ts"] <= stamp else next(iter(self.rows("SELECT body, ts FROM versions WHERE uri=? AND ts<=? ORDER BY ts DESC LIMIT 1", (key, stamp))), None)
        return {**json.loads(found["body"]), "saved": True, "saved_at": fm.iso(found["ts"]), "asked": revision or when} if found else missing

    def versions(self, uri: Any) -> dict[str, Any]:
        """The versions of a thing the Hub can show, the one of now first."""
        ref = fm.parse_uri(uri)
        if ref is None:
            return {"ok": False, "status": 400, "reason": "bad_uri", "error": "bad uri"}
        row = self._kept(ref)
        key = row["uri"] if row else ref.uri
        now = self.rows("SELECT revision, body, ts, 0 AS until FROM previews WHERE uri=?", (key,))
        old = self.rows("SELECT revision, body, ts, until FROM versions WHERE uri=? ORDER BY until DESC", (key,))
        seen, out = set(), []
        for r in [*now, *old]:
            if r["revision"] in seen:
                continue
            seen.add(r["revision"])
            view = json.loads(r["body"])
            out.append({"revision": r["revision"], "title": view.get("title") or "", "summary": view.get("summary") or "", "since": view.get("updated") or fm.iso(r["ts"]),
                        "until": fm.iso(r["until"]) if r["until"] else None, "now": not out and bool(now)})
        return {"ok": True, "uri": key, "versions": out}

    def fetch(self, app_id: str, src: str, headers: Optional[dict[str, str]] = None, timeout: float = 60.0) -> tuple[Optional[int], dict[str, str], bytes]:
        """Bytes from an app, with its token."""
        guest = self.hub.guest(app_id)
        if guest is not None:
            return guest.guest_fetch(src, headers, timeout)
        app = self.hub.get(app_id)
        if app is None or not src.startswith("/") or src.startswith("//"):
            return None, {}, b""
        app = self.hub.reachable(app)
        parts = urlsplit(app.url)
        # A module inside another app keeps its own path before the routes it serves itself.
        address = f"{parts.scheme}://{parts.netloc}{src}" if parts.path.strip("/") and src.startswith(parts.path) else app.url.rstrip("/") + src
        token = read_token(app.token_file)
        try:
            request = urllib.request.Request(address, headers={"User-Agent": "hoard-hub", **({"Authorization": "Bearer " + token} if token else {}), **(headers or {})})
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as answer:
                return answer.status, {k.lower(): v for k, v in answer.headers.items()}, answer.read()
        except urllib.error.HTTPError as exc:
            return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()
        except (OSError, ValueError):
            return None, {}, b""

    def asset(self, app: str, src: str, range_: str = "") -> Any:
        """A file of a preview. Pictures are kept, so a stopped app still shows what it had."""
        kept = os.path.join(self.folder, "assets", hashlib.sha1(f"{app} {src}".encode()).hexdigest())
        if self.status(app)["running"]:
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", range_ or "")
            wanted = {}
            if match:                                                    # sound and video jump: a piece at a time
                first = int(match.group(1))
                last = int(match.group(2)) if match.group(2) else first + RANGE_BYTES - 1
                wanted = {"Range": f"bytes={first}-{min(last, first + RANGE_BYTES - 1)}"}
            status, headers, body = self.fetch(app, src, wanted)
            if status in (200, 206):
                kind = headers.get("content-type") or "application/octet-stream"
                extra = {k: headers[n] for k, n in (("Content-Range", "content-range"), ("Accept-Ranges", "accept-ranges")) if headers.get(n)}
                whole = status == 200 or headers.get("content-range") == f"bytes 0-{len(body) - 1}/{len(body)}"
                if whole and len(body) <= (ASSET_KEEP_BYTES if kind.startswith("image/") else FILE_KEEP_BYTES if kind.startswith(KEPT_KINDS) else 0):
                    self._keep_asset(kept, kind, body)
                return Reply(status=status, body=body, content_type=kind, headers=extra)
            if status is not None and status != 404:
                return {"ok": False, "status": 502, "error": f"the app answered {status}"}
        if os.path.isfile(kept) and os.path.isfile(kept + ".type"):
            with open(kept, "rb") as fh, open(kept + ".type", encoding="utf-8") as kind_fh:
                return self._saved(fh.read(), kind_fh.read(), range_)
        return {"ok": False, "status": 404, "error": "not found"}

    @staticmethod
    def _once(req: Any, got: Any) -> Any:
        """A picture that has not changed does not travel again: the photo of a receipt weighs more than the whole Desk of a phone."""
        if not isinstance(got, Reply) or got.status != 200 or not got.body or not got.content_type.startswith("image/"):
            return got
        tag = f'"{hashlib.sha1(got.body).hexdigest()[:20]}"'
        got.headers.update({"ETag": tag, "Cache-Control": "private, no-cache"})
        return Reply(status=304, body=b"", headers=dict(got.headers)) if str((req.headers or {}).get("If-None-Match") or "") == tag else got

    @staticmethod
    def _keep_asset(path: str, kind: str, body: bytes) -> None:
        try:
            folder = os.path.dirname(path)
            os.makedirs(folder, exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(body)
            with open(path + ".type", "w", encoding="utf-8") as fh:
                fh.write(kind)
            if secrets.randbelow(100 if len(body) < ASSET_KEEP_BYTES else 5) == 0:
                MaterialsFacet._prune(folder)
        except OSError:
            pass

    @staticmethod
    def _prune(folder: str) -> None:
        """The oldest files go when there are too many or they take too much."""
        try:
            files = sorted(((e.stat().st_mtime, e.stat().st_size, e.path) for e in os.scandir(folder) if not e.name.endswith(".type")), reverse=True)
            total = 0
            for n, (_when, size, path) in enumerate(files):
                total += size
                if n >= ASSET_KEEP_FILES or total > KEPT_BYTES:
                    os.remove(path)
                    if os.path.exists(path + ".type"):
                        os.remove(path + ".type")
        except OSError:
            pass

    @staticmethod
    def _aspect(view: dict[str, Any]) -> Optional[float]:
        """Width over height of the first picture, when the preview says it."""
        first = next(iter(view.get("blocks") or []), {})
        first = (first.get("images") or [{}])[0] if first.get("as") == "gallery" else first
        wide, high = first.get("width"), first.get("height")
        return round(wide / high, 4) if isinstance(wide, (int, float)) and isinstance(high, (int, float)) and wide > 0 and high > 0 else None

    @staticmethod
    def picture_of(view: dict[str, Any]) -> Optional[str]:
        """The first picture of a preview, for a card."""
        for block in view.get("blocks") or []:
            shown = block.get("src") if block.get("as") == "image" else block.get("image") if isinstance(block.get("image"), str) else block.get("poster")
            if not shown and block.get("as") == "gallery" and block.get("images"):
                shown = block["images"][0].get("src")
            if shown:
                return shown
        return None

    def thumb(self, uri: Any) -> Any:
        ref = fm.parse_uri(uri)
        if ref is None:
            return {"ok": False, "status": 400, "reason": "bad_uri", "error": "bad uri"}
        row = self._kept(ref)
        kept = next(iter(self.rows("SELECT body, revision FROM previews WHERE uri=?", (row["uri"] if row else ref.uri,))), None)
        view = json.loads(kept["body"]) if kept and (row is None or row["revision"] == kept["revision"]) else self.preview(ref.uri)
        shown = self.picture_of(view)
        if not shown or not shown.startswith("/api/things/asset?"):
            return {"ok": False, "status": 404, "reason": "no_picture", "error": "the preview has no picture"}
        query = parse_qs(urlsplit(shown).query)
        got = self.asset(query["app"][0], query["src"][0])
        if isinstance(got, Reply) and got.body and self._aspect(view) is None:
            try:                                                         # the picture itself says its shape
                from io import BytesIO
                from PIL import Image
                with Image.open(BytesIO(got.body)) as picture:
                    self.write("UPDATE previews SET aspect=? WHERE uri=?", (round(picture.width / picture.height, 4), row["uri"] if row else ref.uri))
            except Exception:  # noqa: BLE001 - no Pillow, or a drawing: the card finds out when it paints it
                pass
        return got

    def take(self, uri: str, wanted: str) -> dict[str, Any]:
        """``GET /api/family/material`` of the owner, with a file this Hub can read (fetched when the app is on another
        machine). ``{ok: False, error}`` when it cannot."""
        ref = fm.parse_uri(uri)
        if ref is None:
            return {"ok": False, "status": 400, "error": "bad uri", "reason": "bad_uri"}
        whole = ref.uri + (f"#{ref.locator}" if ref.locator else "")       # a character at a moment of the story
        status, body = self.ask(ref.app, f"{fm.MATERIAL_PATH}?uri={quote(whole, safe='')}&type={quote(wanted, safe=',/')}", timeout=180.0)
        if status != 200 or not isinstance(body, dict) or not body.get("ok"):
            said = body if isinstance(body, dict) else {}
            return {"ok": False, "status": status or 502, "reason": said.get("reason") or "unreachable", "formats": said.get("formats"),
                    "error": str(said.get("error") or _WHY_NOT.get(said.get("reason")) or said.get("reason") or f"answered {status}")}
        if body.get("path") and not os.path.isfile(body["path"]):
            code, _, raw = self.fetch(ref.app, str(body.get("src") or ""), timeout=300.0)
            if code != 200:
                return {"ok": False, "status": 502, "reason": "no_file", "error": f"the file could not be fetched ({code})"}
            body["path"] = self.save("fetched", body.get("name") or "material", raw)
        return body

    def room(self, name: str) -> str:
        """The folder of a conversion, made if it was not there."""
        where = os.path.join(self.folder, "files", name)
        os.makedirs(where, exist_ok=True)
        return where

    def save(self, folder: str, name: str, body: bytes) -> str:
        where = self.room(folder)
        stem, ext = os.path.splitext(clean_name(name))
        path, n = os.path.join(where, stem + ext), 2
        while os.path.exists(path):
            path, n = os.path.join(where, f"{stem} ({n}){ext}"), n + 1
        with open(path, "wb") as fh:
            fh.write(body)
        return path

    # -- routes ---------------------------------------------------------------------------------------------------------------------------
    def trust(self) -> Any:
        """How often each step has worked (0.9 for one never tried)."""
        rows = {r["step"]: r for r in self.rows("SELECT step, ok, fail FROM steps")}

        def of(step: str) -> float:
            r = rows.get(step)
            return (r["ok"] + 9.0) / (r["ok"] + r["fail"] + 10.0) if r else 0.9
        return of

    def record(self, step: str, ok: bool, ms: float, error: str = "") -> None:
        self.write("INSERT INTO steps(step, ok, fail, ms, error, ts) VALUES(?,?,?,?,?,?) ON CONFLICT(step) DO UPDATE SET ok=ok+excluded.ok, "
                   "fail=fail+excluded.fail, ms=CASE WHEN excluded.ok=1 THEN excluded.ms ELSE steps.ms END, error=excluded.error, ts=excluded.ts",
                   (step, int(ok), int(not ok), ms, error[:300], time.time()))

    def holder(self, uri: str) -> tuple[Optional[Holder], Optional[dict[str, Any]]]:
        ref = fm.parse_uri(uri)
        if ref is None or ref.app not in self.registry().names:
            return None, None
        row = self.look(ref.uri)
        return self.registry().holder(ref.app, ref.kind, type_=row["type"] if row else "", formats=json.loads(row["formats"]) if row else None), row

    def routes(self, *, uri: str = "", from_: str = "", to: str = "", into: str = "", limit: int = 0, outside: bool = False) -> dict[str, Any]:
        """What can be done with a thing (or a loose material), nearest first; only the ways to ``to`` when it is given."""
        reg = self.registry()
        target = None
        if into:
            ref = fm.parse_uri(into)
            if ref is None or (ref.app, ref.kind) not in reg.kinds:
                return {"ok": False, "status": 400, "error": "into must be the address of a thing that takes others", "reason": "bad_into"}
            target = (ref.app, ref.kind)
        if to and not (fm.is_type(to) or to in reg.names or tuple(to.split("/", 1)) in reg.kinds):
            return {"ok": False, "status": 400, "reason": "bad_type", "error": f"{to!r} is not a type, an app or app/kind", "types": list(fm.TYPES)}
        row = None
        if uri:
            start, row = self.holder(uri)
            if start is None:
                return {"ok": False, "status": 404, "reason": "unknown_app", "error": "no installed app owns that address"}
        elif from_:
            if not fm.is_type(from_):
                return {"ok": False, "status": 400, "reason": "bad_type", "error": f"{from_!r} is not a type", "types": list(fm.TYPES)}
            start = reg.loose("/".join(p for p in fm.split_type(from_) if p))
        elif target:
            entries = [e for a, e in reg.accepts if a == target[0] and e["into"] == target[1]]
            return {"ok": True, "into": into, "takes": [{"types": e["types"], "kinds": e["kinds"], "tool": e["tool"], "does": e["does"], "time": e["time"]} for e in entries]}
        else:
            return {"ok": False, "status": 400, "error": "uri, from or into is required", "reason": "bad_request"}
        found = reg.routes(start, to, into=target, status=self.status, trust=self.trust(), limit=limit or (6 if to or into else 60), outside=outside)
        shown = [reg.describe(r, self.status) for r in found]
        return {"ok": True, "from": {"uri": uri or None, "type": start.type, "title": row["title"] if row else None, "formats": list(start.formats)},
                **({"to": to} if to else {}), **({"into": into} if into else {}),
                "routes": [r for r in shown if "blocked" not in r], "unavailable": [r for r in shown if "blocked" in r],
                **({} if into or (to and to not in reg.names) else {"adds": reg.receivers(start, to)})}

    def places(self, *, uri: str = "", from_: str = "", q: str = "", limit: int = 8) -> dict[str, Any]:
        """The things that can take a material inside («add it to…»), the ones touched last first, each with the way there."""
        reg = self.registry()
        start = self.holder(uri)[0] if uri else reg.loose("/".join(p for p in fm.split_type(from_) if p)) if fm.is_type(from_) else None
        if start is None:
            return {"ok": False, "status": 400, "reason": "bad_request", "error": "uri or from is required"}
        ways: dict[tuple[str, str], Any] = {}
        for app, entry in reg.accepts:
            spot = (app, entry["into"])
            if entry["into"] and spot not in ways:
                ways[spot] = next(iter(reg.routes(start, "", into=spot, status=self.status, trust=self.trust(), limit=1, outside=False)), None)
        ways = {spot: route for spot, route in ways.items() if route is not None and not route.blocked}
        if not ways:
            return {"ok": True, "places": []}
        words = [w for w in fm._fold(q).split() if w][:6]
        where = " OR ".join("(app=? AND kind=?)" for _ in ways)
        rows = self.rows(f"SELECT {_COLUMNS} FROM things WHERE ({where}) {' '.join('AND folded LIKE ?' for _ in words)} ORDER BY updated DESC LIMIT 200",
                         (*(part for spot in ways for part in spot), *(f"%{w}%" for w in words)))
        out, each = [], {}
        for r in rows:
            if r["uri"] == uri or (each.get((r["app"], r["kind"]), 0) >= 3 and not words):
                continue
            each[(r["app"], r["kind"])] = each.get((r["app"], r["kind"]), 0) + 1
            out.append({"uri": r["uri"], "title": r["title"], "type": r["type"], "app": r["app"], "app_name": reg.names.get(r["app"], r["app"]), "kind": r["kind"],
                        "updated": r["updated"], "route": reg.describe(ways[(r["app"], r["kind"])], self.status)})
            if len(out) >= max(1, min(40, limit)):
                break
        return {"ok": True, "places": out}

    # -- what flows asks of this facet ------------------------------------------------------------------------------------------------------
    def flow_step(self, *args: Any) -> dict[str, Any]:
        return self.runner.flow_step(*args)

    def flow_answer(self, *args: Any) -> dict[str, Any]:
        return self.runner.flow_answer(*args)

    def flow_finished(self, flow: dict[str, Any]) -> None:
        self.runner.flow_finished(flow)

    # -- where things came from --------------------------------------------------------------------------------------------------------------------
    def made(self, where: str, args: tuple = ()) -> list[dict[str, Any]]:
        return self.rows("SELECT m.*, s.revision AS now_rev, s.traits AS now_traits, s.title AS now_title, r.revision AS result_now, r.title AS result_now_title FROM made m "
                         f"LEFT JOIN things s ON s.uri=m.source_uri LEFT JOIN things r ON r.uri=m.result_uri WHERE {where} ORDER BY m.id DESC", args)

    @staticmethod
    def _late(m: dict[str, Any]) -> bool:
        """Whether the origin is another than the one it was made from."""
        if m["source_uri"]:
            changed = bool(m["source_rev"] and m["now_rev"] and m["now_rev"] != m["source_rev"])
            if changed and m.get("used") and m.get("now_traits"):          # only what it shows of its origin leaves it behind
                try:
                    return fw.judge(fw.clean_stages(json.loads(m["now_traits"])), json.loads(m["used"]), json.loads(m["reads"] or "[]") or fw.PARTS,
                                    json.loads(m["source_at"]) if m["source_at"] else None)["state"] == "old"
                except ValueError:
                    return True
            return changed
        return bool(m["source_path"]) and file_revision(m["source_path"]) not in ("", m["source_rev"])

    def made_row(self, m: dict[str, Any]) -> dict[str, Any]:
        names = self.registry().names
        gone = bool(m["result_uri"]) and m["result_now"] is None and m["app"] in self.registry().declared
        return {"id": m["id"], "result": {"uri": m["result_uri"] or None, "path": m["result_path"] or None, "type": m["result_type"], "app": m["app"],
                                          "app_name": names.get(m["app"], m["app"]), "title": m["result_now_title"] or m["result_title"], "gone": gone},
                "source": {"uri": m["source_uri"] or None, "path": m["source_path"] or None, "title": m["now_title"] or m["source_title"]},
                "made_with": m["source_rev"], "now": (m["now_rev"] or m["source_rev"]) if m["source_uri"] else file_revision(m["source_path"]) or m["source_rev"],
                "outdated": self._late(m), "edited": bool(m["result_rev"] and m["result_now"] and m["result_now"] != m["result_rev"]), "route": m["route"],
                "into": m["into_uri"] or None, **({"embed": {k: v for k, v in json.loads(m["options"] or "{}").items() if k in ("part", "mode")}} if m["route"] == "embed" else {}),
                "can_redo": bool(m["route"]) and not m["into_uri"] and bool(m["source_uri"] or m["source_path"]), "made_at": fm.iso(m["ts"]),
                **({"offer": True} if m["offer"] == "pending" else {})}

    def _remade(self) -> set[int]:
        """The results that have a newer one beside them, to be decided."""
        return {r["offers"] for r in self.rows("SELECT offers FROM made WHERE offer='pending'") if r["offers"]}

    def stale(self, *, uri: str = "") -> dict[str, Any]:
        """The results whose origin has changed since they were made. One made again already waits for a decision, not for this."""
        rows = self.made("m.whole=1 AND m.replaced_by IS NULL AND m.offer IN ('', 'kept') AND m.source_rev<>'' AND (m.source_uri='' OR s.revision<>m.source_rev)"
                         + (" AND (m.source_uri=? OR m.result_uri=?)" if uri else ""), (uri, uri) if uri else ())
        remade = self._remade()
        items = [r for r in (self.made_row(m) for m in rows if m["id"] not in remade and self._late(m)) if not r["result"]["gone"]]
        return {"ok": True, "total": len(items), "items": items[:200]}

    def redo(self, args: dict[str, Any], by: str = "hub") -> dict[str, Any]:
        """Make a result again, along the same route, from what its origin is now: an offer beside the one there is, and
        ``POST /api/world/decide`` keeps one of them."""
        found = None
        if args.get("id"):
            found = next(iter(self.made("m.id=? AND m.whole=1", (int(args["id"]),))), None)
        elif args.get("uri") or args.get("path"):
            key = "result_uri" if args.get("uri") else "result_path"
            found = next(iter(self.made(f"m.{key}=? AND m.whole=1", (str(args.get("uri") or args["path"]),))), None)
        if found is None:
            return {"ok": False, "status": 404, "reason": "unknown", "error": "nothing here made that"}
        if found["into_uri"]:
            return {"ok": False, "status": 409, "reason": "added", "error": "it was added to a thing: add it again there to keep both"}
        world = self.hub.facet("world")
        if found["used"] and world is not None:                          # its origin is measured by traits and moments
            return world.redo({**args, "id": found["id"]}, by=by)
        waiting = next(iter(self.made("m.offers=? AND m.offer='pending'", (found["id"],))), None)
        if waiting and not args.get("again"):
            return {"ok": True, "state": "waiting_decision", "offer": waiting["id"], "result": self.made_row(waiting)["result"]}
        options = json.loads(found["options"] or "{}")
        body = {**options, "route": found["route"], **({"uri": found["source_uri"]} if found["source_uri"] else {"path": found["source_path"]})}
        answer = self.runner.convert(body, offers=found["id"], by=by)
        if answer.get("reason") == "route_gone" and options.get("to"):   # the app changed its tools: the best way there is now
            answer = self.runner.convert({k: v for k, v in body.items() if k != "route"}, offers=found["id"], by=by)
        return answer

    def lineage(self, uri: str) -> dict[str, Any]:
        """What a thing was made from, all the way up, and what was made from it."""
        row = self.look(uri)
        ref = fm.parse_uri(row["uri"] if row else uri)
        if ref is None:
            return {"ok": False, "status": 400, "reason": "bad_uri", "error": "bad uri"}

        def walk(at: str, up: bool, depth: int, seen: set[str]) -> list[dict[str, Any]]:
            here, there, name = ("result", "source", "from") if up else ("source", "result", "made")
            out = []
            for m in self.made(f"m.{here}_uri=? AND m.replaced_by IS NULL", (at,)):
                key = m[f"{there}_uri"] or m[f"{there}_path"]
                if not key or key in seen:
                    continue
                seen.add(key)
                out.append({**self.made_row(m), name: walk(m[f"{there}_uri"], up, depth + 1, seen) if m[f"{there}_uri"] and depth < 6 else []})
            return out
        return {"ok": True, "uri": ref.uri, "title": row["title"] if row else ref.id, "from": walk(ref.uri, True, 0, {ref.uri}), "made": walk(ref.uri, False, 0, {ref.uri})}

    def _tell_stale(self, uri: str) -> None:
        """Say once per revision that what was made from ``uri`` has been left behind."""
        rows = [m for m in self.made("m.source_uri=? AND m.whole=1 AND m.replaced_by IS NULL AND m.offer IN ('', 'kept')", (uri,))
                if self._late(m) and m["told_rev"] != m["now_rev"] and not self.made_row(m)["result"]["gone"]]
        if not rows:
            return
        for m in rows:
            self.write("UPDATE made SET told_rev=? WHERE id=?", (m["now_rev"], m["id"]))
        self.hub.events.emit("materials.stale", {"source": uri, "title": rows[0]["now_title"] or rows[0]["source_title"],
                                                 "results": [m["result_uri"] or m["result_path"] for m in rows][:20]})

    # -- HTTP ------------------------------------------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        path = req.path
        if path not in ("/api/things", "/api/materials") and not path.startswith(("/api/things/", "/api/materials/")):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        if path == "/api/things":
            found = self.things(type_=req.q("type") or "", app=req.q("app") or "", q=req.q("q") or "", since=req.q("since") or "", project=req.q("project") or "",
                                limit=req.q_int("limit", 60), offset=req.q_int("offset", 0))
            tag = f'"{found["version"]}"'
            if str((req.headers or {}).get("If-None-Match") or "") == tag:
                return Reply(status=304, body=b"", headers={"ETag": tag})
            return Reply(body=json.dumps(found, ensure_ascii=False).encode("utf-8"), headers={"ETag": tag})
        if path == "/api/things/one":
            return self.one(req.q("uri"))
        if path == "/api/things/preview":
            return self.preview(req.q("uri"), req.q("revision") or "", req.q("at") or "", req.q_bool("full"))
        if path == "/api/things/versions":
            return self.versions(req.q("uri"))
        if path == "/api/things/thumb":
            return self._once(req, self.thumb(req.q("uri")))
        if path == "/api/things/asset":
            if req.q("kept"):
                return self.kept_asset(str(req.q("kept")), str((req.headers or {}).get("Range") or ""))
            return self._once(req, self.asset(req.q("app") or "", req.q("src") or "", str((req.headers or {}).get("Range") or "")))
        if path == "/api/things/material":
            got = self.take(req.q("uri") or "", req.q("type") or "")
            if got.get("ok") and req.q_bool("raw"):
                return self._bytes(got)
            if got.get("ok"):
                got["src"] = f"/api/things/material?uri={quote(got['uri'], safe='')}&type={quote(got['type'], safe='')}&raw=1"
            return got
        if path == "/api/materials":
            return {"ok": True, "v": fm.VERSION, **self.registry().overview()}
        if path == "/api/materials/routes":
            return self.routes(uri=req.q("uri") or "", from_=req.q("from") or "", to=req.q("to") or "", into=req.q("into") or "", limit=req.q_int("limit", 0),
                               outside=req.q_bool("outside"))
        if path == "/api/materials/places":
            return self.places(uri=req.q("uri") or "", from_=req.q("from") or "", q=req.q("q") or "", limit=req.q_int("limit", 8))
        if path == "/api/materials/convert":
            return self.runner.conversion(req.q("id")) if req.q("id") else self.runner.conversions(req.q_int("limit", 20))
        if path == "/api/materials/convert/file":
            result = self.runner.conversion(req.q("id")).get("result") or {}
            if not result.get("path") or not os.path.isfile(result["path"]):
                return {"ok": False, "status": 404, "error": "that conversion left no file"}
            return self._bytes(result)
        if path == "/api/materials/stale":
            return self.stale(uri=req.q("uri") or "")
        if path == "/api/materials/lineage":
            return self.lineage(req.q("uri") or "")
        return None

    @staticmethod
    def _bytes(got: dict[str, Any]) -> Reply:
        if got.get("path"):
            with open(got["path"], "rb") as fh:
                body = fh.read()
        else:
            body = fm.raw_bytes(got)
        return Reply(body=body, content_type=fm.mime_of(got["type"]), headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(got.get('name') or 'material')}"})

    def post(self, req: Request) -> Optional[Any]:
        if req.path not in ("/api/things/refresh", "/api/materials/convert", "/api/materials/convert/resume", "/api/materials/redo"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        body = req.body if isinstance(req.body, dict) else {}
        who = str(req.caller() or "hub")
        if req.path == "/api/things/refresh":
            return self.refresh_all(str(body.get("app") or ""))
        if req.path == "/api/materials/convert":
            return self.runner.convert(body, by=who)
        if req.path == "/api/materials/convert/resume":
            return self.runner.resume(body)
        return self.redo(body, by=who)

    def refresh_all(self, app: str = "") -> dict[str, Any]:
        self.read_ports()
        apps = [a for a in ([app] if app else self.registry().declared) if self.status(a)["running"]]
        with ThreadPoolExecutor(max_workers=6) as pool:
            return {"ok": True, "apps": list(pool.map(lambda a: self.refresh(a, full=True), apps))}

    # -- tools ------------------------------------------------------------------------------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        def tool(name: str, description: str, props: dict[str, Any], required: tuple[str, ...] = (), read: bool = True) -> dict[str, Any]:
            return {"name": name, "description": description, "inputSchema": {"type": "object", "properties": props, "additionalProperties": False,
                                                                              **({"required": list(required)} if required else {})},
                    **({"annotations": {"readOnlyHint": True}} if read else {})}
        text, uri = {"type": "string"}, {"type": "string", "description": "hoard://<app>/<kind>/<id>"}
        kind = {"type": "string", "description": "A type (deck, audio, mesh...), type/format (document/pdf), an app id or app/kind."}
        start = {"uri": uri, "path": {"type": "string", "description": "A local file, instead of uri."}, "text": {"type": "string", "description": "A text, instead of uri."},
                 "url": {"type": "string", "description": "A web address, instead of uri."}}
        wait = {"type": "number", "minimum": 0, "maximum": 100, "default": 25}
        full = {"type": "boolean", "description": "Every field, in both languages."}
        lang = {"type": "string", "enum": ["es", "en"]}
        return [
            tool("hub_things", "The person's recent things across every app / las cosas de todas las apps.\nPresentations, chapters, models, invoices, recordings... newest first, also of "
                 "stopped apps, with address, type, date, project, summary and whether what was made from them is outdated. Filter by type, app, words (q), since (ISO) or project. "
                 "Keywords: cosas recientes, qué tengo, últimos documentos.",
                 {"type": text, "app": text, "q": text, "since": text, "project": text, "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 25},
                  "offset": {"type": "integer", "minimum": 0}, "full": full}),
            tool("hub_thing_preview", "Look at a thing without opening its app / ver una cosa sin abrir su app.\nThe content in blocks: text, table rows, pictures, sound, model size, "
                 "facts. With the app stopped, the last view kept (saved: true).", {"uri": uri}, ("uri",)),
            tool("hub_thing_versions", "The earlier versions of a thing that can still be looked at / las versiones de antes de una cosa.\nNewest first, with revision and date. Read one with "
                 "hub_compare: {\"before\": \"<uri>?revision=<revision>\", \"after\": \"<uri>\"}.", {"uri": uri}, ("uri",)),
            tool("hub_routes", "What can be done with a thing or a file, and through which apps / en qué se puede convertir.\nWithout to: everything, nearest first. With to: the ways to "
                 "that type, format, app or app/kind, best first. from=audio/wav starts from a loose material; into=<uri> asks what can be added to a thing. When there is no way, it "
                 "says what the thing can become and which tools come close. No need to ask before hub_convert, which picks the best one. Keywords: convertir, camino, enviar a, transformar.",
                 {"uri": uri, "from": {"type": "string", "description": "A type, instead of uri."}, "to": kind, "into": uri, "limit": {"type": "integer", "minimum": 1, "maximum": 60},
                  "outside": {"type": "boolean", "description": "Also what publishes or sends something out."}, "lang": lang, "full": full}),
            tool("hub_convert", "Turn a thing, a file, a text or an address into something else, across apps / convertir.\nPicks the best route to `to`, or runs `route` (an id of "
                 "hub_routes); `into` adds it to a thing. Starts the apps it needs, keeps where the result came from and can be resumed. Waits wait_s (25) and answers its state; ask "
                 "hub_convert_status for the rest. Several at once: `to` as a list makes several results of one thing; `uris` puts several things in one result, or adds them all with `into`. "
                 "Examples: {\"uri\": \"hoard://links/link/12\", \"to\": \"deck\"}, {\"text\": \"# Informe…\", \"to\": \"document/pdf\"}, {\"uris\": [\"hoard://links/link/12\", "
                 "\"hoard://links/link/13\"], \"to\": \"deck\"}. Keywords: convertir, pasar a, hacer una presentación de.",
                 {**start, "uris": {"type": "array", "items": uri, "maxItems": 24, "description": "Several things, instead of uri."},
                  "to": {"anyOf": [kind, {"type": "array", "items": kind, "maxItems": 8}], "description": kind["description"] + " Or a list of them."},
                  "route": text, "into": uri, "title": text, "type": {"type": "string", "description": "The material of path or text, when its name does not say it."},
                  "args": {"type": "object", "description": "Answers to the route's asks, by arg."}, "lang": lang, "wait_s": wait, "full": full}, read=False),
            tool("hub_convert_status", "How a conversion is going, its result and where to open it; without id, the latest ones / cómo va una conversión.",
                 {"id": text, "limit": {"type": "integer", "minimum": 1, "maximum": 100}, "wait_s": {**wait, "default": 0}, "full": full}),
            tool("hub_convert_resume", "Go on with a conversion that stopped / seguir con una conversión.\nargs answers what it asked for (asks); confirm=true calls again a tool whose answer "
                 "was lost.", {"id": text, "args": {"type": "object"}, "confirm": {"type": "boolean"}, "wait_s": wait}, ("id",), read=False),
            tool("hub_stale", "Results made from something that has changed since / lo que se ha quedado viejo.\nEach with its origin, the revision it was made with, the one of now, whether the "
                 "person edited the result, and whether hub_redo can make it again.", {"uri": {"type": "string", "description": "Only those of this origin or result."}}),
            tool("hub_redo", "Make an outdated result again from its origin as it is now, along the same route / rehacer.\nThe new one arrives beside the old one and the person keeps one (hub_world_decide, hub_waiting). uri (or path) of the result, or id of hub_stale.",
                 {"uri": uri, "path": text, "id": {"type": "integer"}, "wait_s": wait}, read=False),
            tool("hub_lineage", "What a thing was made from and what was made from it, all the way / de dónde salió y qué salió de ella.", {"uri": uri, "full": full}, ("uri",)),
            tool("hub_materials", "What each app holds, takes and gives, and the vocabulary of types / qué acepta y entrega cada app.\napp narrows it to one.", {"app": text}),
        ]

    def handlers(self) -> dict[str, Any]:
        from . import materials_tools as short
        from .agent_call import lean

        def seconds(a: dict[str, Any], default: float) -> float:
            value = a.get("wait_s", default)
            return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default

        def then(answer: dict[str, Any], a: dict[str, Any]) -> dict[str, Any]:
            return self.runner.wait(answer["id"], seconds(a, 25.0)) if answer.get("ok") and answer.get("id") else answer

        def clean(answer: dict[str, Any]) -> dict[str, Any]:
            answer.pop("status", None)
            return answer

        def materials(a: dict[str, Any]) -> dict[str, Any]:
            seen = self.registry().overview()
            if a.get("app"):
                seen["apps"] = [r for r in seen["apps"] if r["app"] == a["app"]]
            return {"ok": True, **seen}

        def preview(a: dict[str, Any]) -> dict[str, Any]:
            uri, wrong = short.address(self, a.get("uri"))
            return wrong or lean(clean(self.preview(uri)))
        return {
            "hub_things": lambda a: short.things(self, a),
            "hub_thing_preview": preview,
            "hub_thing_versions": lambda a: clean(self.versions(short.address(self, a.get("uri"))[0])),
            "hub_routes": lambda a: short.routes(self, a),
            "hub_convert": lambda a: short.convert(self, a),
            "hub_convert_status": lambda a: short.status(self, self.runner.wait(a["id"], seconds(a, 0.0)) if a.get("id") else self.runner.conversions(a.get("limit") or 20), a),
            "hub_convert_resume": lambda a: short.status(self, then(self.runner.resume(a), a), a),
            "hub_stale": lambda a: lean(self.stale(uri=a.get("uri") or "")),
            "hub_redo": lambda a: short.status(self, then(self.redo(a, by="hub-tool"), a), a),
            "hub_lineage": lambda a: short.lineage(self, a),
            "hub_materials": materials,
        }


__all__ = ["MaterialsFacet", "clean_name", "file_revision"]
