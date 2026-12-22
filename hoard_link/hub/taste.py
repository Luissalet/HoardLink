"""What the person keeps and discards, learned and told (facet ``taste``).

Every time a proposed change is kept, discarded, taken back or corrected (``docs/commons/proposals.md``) it becomes a
*case*: what the change did, where, and what the person made of it. From the cases :mod:`taste_learn` finds *preferences*
(«do not add -mente adverbs: 18 of 20 discarded») about the work, never about the person. Then:

* an agent gets the few that apply when it opens a proposal, and is told which of its changes go against them while it can
  still change them (``hoard_link.fam_taste``, used by the shared proposals code);
* one proposal in five goes without them for a while, so that whether they help is measured and not supposed;
* the person sees each one with its cases and corrects it, pauses it, makes it last or deletes it. A deleted one is not
  learned again. One the cases only hint at is shown to say yes or no, and no agent hears of it until then.

The store is ``<hub data>/taste.db``. The cases of an app on this computer are read from its ``proposals.db`` (also when it is
stopped), those of an app on another machine through the app, and anything else that puts changes before the person can send
its own with ``POST /api/taste/cases``. The contract is ``docs/commons/taste.md``.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence
from urllib.parse import unquote

from .. import fam_proposals as fp
from ..ids import new_ulid
from ..sqlkit import Database, dumps, loads
from . import taste_learn as learner
from . import taste_traits as reader
from .facets import Facet, Request, deny_anonymous
from .proposals import _connect

logger = logging.getLogger("hoard_hub.taste")

ROUTE = "/api/taste"
SETTLE_S = 8.0                   # after a decision, in case more follow
SWEEP_S = 20 * 60.0
MOST_TOLD = 7
EXCERPT = 1200
ONE_WITHOUT_IN = 5               # one proposal in five goes without them, to compare
ENOUGH_WITHOUT = 25              # until this many are decided
KEPT, DISCARDED, UNDONE, CORRECTED = "kept", "discarded", "undone", "corrected"
ACTIVE, MAYBE, PAUSED, DELETED = "active", "maybe", "paused", "deleted"
#: Who decides when nobody else says so; an agent that decides on its own says nothing about what the person likes.
PERSON = ("person", "ui", "hub-tool", "")
SETTINGS = {"learn": True, "tell": True, "compare": True}

MIGRATIONS = ["""
CREATE TABLE cases (
  id TEXT PRIMARY KEY, app TEXT NOT NULL, kind TEXT NOT NULL, field TEXT NOT NULL, label TEXT NOT NULL DEFAULT '', uri TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '', op TEXT NOT NULL DEFAULT 'set', before TEXT, after TEXT, final TEXT, verdict TEXT NOT NULL,
  traits TEXT NOT NULL DEFAULT '[]', against TEXT NOT NULL DEFAULT '[]', own TEXT NOT NULL DEFAULT '[]', reason TEXT NOT NULL DEFAULT '',
  why TEXT NOT NULL DEFAULT '', agent TEXT NOT NULL DEFAULT '', proposal TEXT NOT NULL, ts REAL NOT NULL
);
CREATE INDEX cases_place ON cases(app, kind, ts);
CREATE INDEX cases_proposal ON cases(proposal);
CREATE TABLE preferences (
  id TEXT PRIMARY KEY, key TEXT UNIQUE, origin TEXT NOT NULL, app TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '', field TEXT NOT NULL DEFAULT '',
  trait TEXT NOT NULL DEFAULT '', lean TEXT NOT NULL DEFAULT '', state TEXT NOT NULL, text TEXT NOT NULL DEFAULT '', pinned INTEGER NOT NULL DEFAULT 0,
  stats TEXT NOT NULL DEFAULT '{}', support TEXT NOT NULL DEFAULT '[]', certainty REAL NOT NULL DEFAULT 1, last_ts REAL, expires REAL,
  created_ts REAL NOT NULL, updated_ts REAL NOT NULL
);
CREATE TABLE told (
  proposal TEXT PRIMARY KEY, app TEXT NOT NULL, kind TEXT NOT NULL, ts REAL NOT NULL, preferences TEXT NOT NULL DEFAULT '[]', held INTEGER NOT NULL DEFAULT 0,
  warned INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE sources (app TEXT PRIMARY KEY, mark TEXT NOT NULL DEFAULT '', seen REAL NOT NULL DEFAULT 0);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""]

_KIND_ES = {"chapter": "capítulo", "deck": "presentación", "document": "documento", "page": "página", "account": "cuenta", "recipe": "receta", "person": "persona",
            "project": "proyecto", "note": "nota", "scene": "escena", "character": "personaje", "chat": "conversación", "reply": "respuesta", "trip": "viaje",
            "item": "objeto", "book": "libro", "task": "tarea", "image": "imagen", "design": "diseño", "report": "informe", "course": "curso", "topic": "tema"}
_FIELD_ES = {"title": "título", "text": "texto", "notes": "notas", "note": "nota", "body": "cuerpo", "summary": "resumen", "amount": "importe", "category": "categoría",
             "tags": "etiquetas", "date": "fecha", "due": "plazo", "name": "nombre", "description": "descripción", "html": "página", "slides": "diapositivas",
             "entries": "movimientos", "ingredients": "ingredientes", "steps": "pasos", "chapters": "capítulos", "status": "estado", "color": "color", "content": "contenido",
             "price": "precio", "subject": "asunto", "items": "elementos", "sections": "apartados", "quantity": "cantidad", "address": "dirección", "phone": "teléfono"}


def _short(value: Any) -> Any:
    """A value as it is kept for the person to recognise the case."""
    if isinstance(value, str):
        return value if len(value) <= EXCERPT else value[:EXCERPT] + "…"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = reader.flat_text(value) or json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= EXCERPT else text[:EXCERPT] + "…"


def case_of(change: Mapping[str, Any], *, app: str, proposal: str, title: str = "", agent: str = "", verdict: str = "", ts: float = 0.0,
            ident: str = "", why: str = "") -> dict[str, Any]:
    """The row of a decided change (a change of ``proposal_get``, or the same fields sent by anyone)."""
    op, path = str(change.get("op") or "set"), str(change.get("path") or "")
    traits = reader.traits(change)
    against: Sequence[str] = []
    own: Sequence[str] = []
    final = change.get("corrected")
    if verdict in (DISCARDED, UNDONE):
        traits, against = [], traits
    elif verdict == CORRECTED:
        left = set(reader.traits({**change, "after": final})) if final is not None else set()
        traits, against = [t for t in traits if t in left], [t for t in traits if t not in left]
        own = [t for t in reader.traits({**change, "before": change.get("after"), "after": final}) if t not in ("overwrites", "fills")]
    uri = str(change.get("uri") or "")
    return {"id": ident or str(change.get("id") or new_ulid()), "app": app, "kind": reader.kind_of(uri) or str(change.get("kind") or ""),
            "field": reader.field_of(path, op), "label": str(change.get("label") or "")[:200], "uri": uri, "title": str(title or "")[:200], "op": op,
            "before": dumps(_short(change.get("before"))), "after": dumps(_short(change.get("after"))), "final": dumps(_short(final)) if final is not None else None,
            "verdict": verdict, "traits": dumps(list(traits)), "against": dumps(list(against)), "own": dumps(list(own)), "reason": str(change.get("reason") or "")[:300],
            "why": str(why or "")[:400], "agent": str(agent or "")[:80], "proposal": proposal, "ts": ts or time.time()}


def read_cases(path: Path, app: str, since: float) -> tuple[list[str], list[dict[str, Any]], float]:
    """``(proposals touched since then, their cases, when the last one was)`` of a ``proposals.db``, without its app."""
    conn = _connect(path)
    try:
        rows = conn.execute("SELECT * FROM proposals WHERE updated_ts >= ? ORDER BY updated_ts", (since,)).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            changes = conn.execute("SELECT * FROM changes WHERE proposal_id = ? ORDER BY n", (row["id"],)).fetchall()
            decisions = conn.execute("SELECT * FROM decisions WHERE proposal_id = ? ORDER BY id", (row["id"],)).fetchall()
            out += _cases_of(row, [_raw(c) for c in changes], decisions, app)
        return [r["id"] for r in rows], out, rows[-1]["updated_ts"] if rows else 0.0
    finally:
        conn.close()


def _raw(row: sqlite3.Row) -> dict[str, Any]:
    change = fp.Proposals._change(row)
    keys = row.keys()
    change["decided_ts"] = row["decided_ts"]
    if "corrected" in keys and row["corrected"] is not None:
        change["corrected"] = loads(row["corrected"])
    return change


def _cases_of(row: Mapping[str, Any], changes: list[dict[str, Any]], decisions: Sequence[Mapping[str, Any]], app: str) -> list[dict[str, Any]]:
    taken_back: dict[str, float] = {}                                     # kept once and waiting again
    whys: dict[str, str] = {}
    for d in decisions:
        kept, dropped = loads(d["kept"], []), loads(d["discarded"], [])
        if d["by"] in PERSON:
            taken_back.update(dict.fromkeys(kept, d["ts"]))
        for ident in dropped:
            taken_back.pop(ident, None)
        if "why" in d.keys():
            whys.update(dict.fromkeys(dropped or kept, d["why"]))
    refused = {c["id"] for c in changes if c["status"] == fp.DISCARDED}
    out = []
    for c in changes:
        verdict, ts = "", float(c.get("decided_ts") or 0)
        if c["status"] in (fp.KEPT, fp.DISCARDED):
            if str(c.get("decided_by") or "") not in PERSON:
                continue
            if c["status"] == fp.DISCARDED and refused & set(c["depends_on"]):
                continue                                                  # it fell with the one it hung from
            verdict = CORRECTED if c.get("corrected") is not None else KEPT if c["status"] == fp.KEPT else DISCARDED
        elif c["id"] in taken_back:
            verdict, ts = UNDONE, taken_back[c["id"]]
        if verdict:
            out.append(case_of(c, app=str(c["uri"]).split("/")[2] if str(c["uri"]).startswith("hoard://") else app, proposal=row["id"], title=row["title"],
                               agent=row["agent"], verdict=verdict, ts=ts, why=c.get("why") or whys.get(c["id"], "")))
    return out


class TasteFacet(Facet):
    id = "taste"
    ui_scripts = ("taste.js",)
    ui_deferred_tab = ("taste", "Lo que conservas", "What you keep", 34)

    def __init__(self, hub: Any) -> None:
        super().__init__(hub)
        self._lock = threading.RLock()
        self._db: Optional[Database] = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._off: Any = None
        self._asked: dict[tuple[str, str], float] = {}
        self._names: tuple[float, dict[tuple[str, str, str], str]] = (0.0, {})

    # ------------------------------------------------------------------ life
    @property
    def db(self) -> Database:
        with self._lock:
            if self._db is None or self._db.closed:
                self._db = Database(Path(self.hub.config.data_dir) / "taste.db", migrations=MIGRATIONS)
            return self._db

    def start(self) -> None:
        self._off = self.hub.events.subscribe(self._heard)
        self._thread = threading.Thread(target=self._run, name="taste", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._wake.set()
        if callable(self._off):
            self._off()
        if self._thread is not None:
            self._thread.join(timeout=5)
        if self._db is not None:
            self._db.close()

    def _heard(self, event: Mapping[str, Any]) -> None:
        if event.get("type") != "proposal.changed":
            return
        pid = str((event.get("data") or {}).get("proposal") or "")
        source = str(event.get("source") or "")
        if pid and source:
            with self._lock:
                self._asked[(source, pid)] = time.time()
            self._wake.set()

    def _run(self) -> None:
        self._stop.wait(20)
        last = 0.0
        while not self._stop.is_set():
            try:
                changed = self.gather(sweep=time.time() - last > SWEEP_S)
                if time.time() - last > SWEEP_S:
                    last = time.time()
                    changed = True
                if changed:
                    self.learn()
            except Exception:  # noqa: BLE001 - tried again later
                logger.exception("preferences were not brought up to date")
            self._wake.wait(SWEEP_S)
            self._wake.clear()
            self._stop.wait(SETTLE_S)

    # ------------------------------------------------------------------ settings
    def settings(self) -> dict[str, bool]:
        found = {r["key"]: loads(r["value"]) for r in self.db.query("SELECT * FROM settings")}
        return {k: bool(found.get(k, default)) for k, default in SETTINGS.items()}

    def set_settings(self, body: Mapping[str, Any]) -> dict[str, Any]:
        for key in SETTINGS:
            if isinstance(body.get(key), bool):
                self.db.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, dumps(body[key])))
        return {"ok": True, "settings": self.settings()}

    # ------------------------------------------------------------------ gathering the cases
    def gather(self, *, sweep: bool = True) -> int:
        """Bring the cases up to date; how many proposals were read."""
        if not self.settings()["learn"]:
            return 0
        with self._lock:
            asked, self._asked = self._asked, {}
        proposals = self.hub.facet("proposals")
        if proposals is None:
            return 0
        read, done = 0, set()
        named = {source for source, _pid in asked}
        for app in self.hub.apps:
            if not sweep and app.id not in named:
                continue
            if proposals._away(app):
                continue
            path = proposals._store(app)
            if path is None or str(path) in done:
                continue
            done.add(str(path))
            try:
                read += self._read_store(app.id, path)
            except (OSError, sqlite3.Error):
                logger.debug("the decisions of %s were not read", app.id, exc_info=True)
        for (source, pid), _at in asked.items():
            app = self.hub.get(source)
            if app is not None and proposals._away(app):
                read += self._read_away(proposals, source, pid)
        if sweep:
            for app in self.hub.apps:
                if proposals._away(app):
                    read += self._sweep_away(proposals, app.id)
        return read

    def _read_store(self, app: str, path: Path) -> int:
        stat = path.stat()
        mark = f"{stat.st_mtime_ns}:{stat.st_size}"
        known = self.db.one("SELECT * FROM sources WHERE app = ?", (app,))
        if known is not None and known["mark"] == mark:
            return 0
        touched, cases, latest = read_cases(path, app, (known["seen"] - 60) if known is not None else 0.0)
        self._replace(touched, cases)
        self.db.execute("INSERT INTO sources(app, mark, seen) VALUES(?, ?, ?) ON CONFLICT(app) DO UPDATE SET mark = excluded.mark, seen = excluded.seen", (app, mark, latest or (known["seen"] if known is not None else 0.0)))
        return len(touched)

    def _read_away(self, proposals: Any, app: str, pid: str) -> int:
        found = proposals.one(app, pid)
        if not found.get("ok"):
            return 0
        changes = [{**c, "decided_ts": _stamp(c.get("decided_at"))} for c in found.get("changes") or []]
        was = {r["id"]: r for r in self.db.query("SELECT id, verdict, ts FROM cases WHERE proposal = ?", (pid,))}
        cases = _cases_of(found, changes, [], app)
        here = {c["id"] for c in cases}
        for c in changes:                                                  # the app does not say what was taken back: it was kept before
            before = was.get(c["id"])
            if c["id"] not in here and before is not None and c["status"] == fp.PENDING and before["verdict"] in (KEPT, UNDONE):
                cases.append(case_of(c, app=app, proposal=pid, title=found.get("title") or "", agent=found.get("agent") or "", verdict=UNDONE, ts=before["ts"]))
        self._replace([pid], cases)
        return 1

    def _sweep_away(self, proposals: Any, app: str) -> int:
        proposals._ask(app)
        with proposals._lock:
            rows = list((proposals._remote.get(app) or {}).get("proposals") or [])
        known = self.db.one("SELECT seen FROM sources WHERE app = ?", (app,))
        since, read, latest = known["seen"] if known is not None else 0.0, 0, 0.0
        for row in sorted(rows, key=lambda r: str(r.get("updated_at") or ""))[-200:]:
            at, counts = _stamp(row.get("updated_at")), row.get("counts") or {}
            if at >= since and counts.get("kept", 0) + counts.get("discarded", 0):
                read += self._read_away(proposals, app, str(row["id"]))
            latest = max(latest, at)
        if latest:
            self.db.execute("INSERT INTO sources(app, mark, seen) VALUES(?, '', ?) ON CONFLICT(app) DO UPDATE SET seen = excluded.seen", (app, latest))
        return read

    def _replace(self, proposals: Iterable[str], cases: Iterable[Mapping[str, Any]]) -> None:
        with self.db.tx():
            for pid in proposals:
                self.db.execute("DELETE FROM cases WHERE proposal = ?", (pid,))
            for case in cases:
                self.db.execute(f"INSERT OR REPLACE INTO cases({', '.join(case)}) VALUES({', '.join('?' for _ in case)})", tuple(case.values()))

    def add_cases(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Decisions taken outside the proposals of an app: ``{"proposal", "app", "title", "agent", "cases": [{"id", "uri", "path", "op", "before",
        "after", "corrected", "verdict", "why", "at"}]}``. Sending a proposal again replaces its cases; an empty list takes them out."""
        app, group = str(body.get("app") or "").strip().lower(), str(body.get("proposal") or "").strip()
        items = body.get("cases")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", app) or not group or not isinstance(items, list) or len(items) > 500:
            return {"ok": False, "status": 400, "error": "app, proposal and cases (a list) are needed"}
        group = f"{app}:{group}"
        rows = []
        for i, item in enumerate(items):
            if not isinstance(item, Mapping) or item.get("verdict") not in (KEPT, DISCARDED, UNDONE, CORRECTED):
                return {"ok": False, "status": 400, "error": f"case {i + 1}: verdict is kept, discarded, undone or corrected"}
            rows.append(case_of(item, app=app, proposal=group, title=str(body.get("title") or ""), agent=str(body.get("agent") or ""), verdict=str(item["verdict"]),
                                ts=float(item.get("at") or time.time()), ident=f"{group}:{item.get('id') or i}", why=str(item.get("why") or "")))
        self._replace([group], rows)
        self._wake.set()
        return {"ok": True, "cases": len(rows)}

    # ------------------------------------------------------------------ learning
    def _cases(self) -> list[learner.Case]:
        out = []
        for r in self.db.query("SELECT * FROM cases WHERE ts >= ?", (time.time() - learner.WINDOW,)):
            kept = r["verdict"] in (KEPT, CORRECTED)
            out.append(learner.Case(r["id"], r["app"], r["kind"], r["field"], r["proposal"], r["ts"], kept, frozenset(loads(r["traits"], [])), frozenset(loads(r["against"], []))))
            own = loads(r["own"], [])
            if own:                                                        # what the person did to it by hand
                out.append(learner.Case(r["id"] + "#own", r["app"], r["kind"], r["field"], r["proposal"], r["ts"], True, frozenset(own)))
        return out

    def learn(self, now: Optional[float] = None) -> dict[str, Any]:
        """Look for preferences in all the cases and bring the list up to date."""
        now = now or time.time()
        cases = self._cases()
        found = {f"{f.key}|{f.lean}": f for f in learner.learn(cases, now=now, maybe=learner.MAYBE_SHARE)}
        fresh = []
        with self._lock, self.db.tx():
            rows = {r["key"]: r for r in self.db.query("SELECT * FROM preferences WHERE origin = 'learned'")}
            for key, row in rows.items():
                if key not in found and row["state"] == ACTIVE:           # it was sure: one more thing looked at does not take it away
                    again = learner.still(cases, tuple(p for p in (row["app"], row["kind"], row["field"]) if p) or (learner.ANY,), row["trait"], row["lean"], now=now)
                    if again is not None:
                        found[key] = again
            for key, f in found.items():
                e, row = f.evidence, rows.get(key)
                stats = {"kept": e.kept, "total": e.total, "rest_kept": e.rest_kept, "rest_total": e.rest_total, "proposals": e.proposals}
                values = {"stats": dumps(stats), "support": dumps(list(f.support[:200])), "certainty": f.p, "last_ts": f.last_ts, "expires": f.expires}
                if row is None:
                    place = () if f.scope == (learner.ANY,) else f.scope
                    app, kind, where = (*place, "", "", "")[:3]
                    ident = new_ulid()
                    self.db.insert("preferences", {"id": ident, "key": key, "origin": "learned", "app": app, "kind": kind, "field": where, "trait": f.trait, "lean": f.lean,
                                                   "state": ACTIVE if f.sure else MAYBE, "created_ts": now, "updated_ts": now, **values})
                    if f.sure:
                        fresh.append(ident)
                    continue
                if f.sure and row["state"] == MAYBE:
                    values["state"] = ACTIVE
                    fresh.append(row["id"])
                if any(row[k] != v for k, v in values.items()):
                    self._update(row["id"], **values)
            for key, row in rows.items():                                 # no longer true: gone, unless the person made it theirs
                if key not in found and row["state"] in (ACTIVE, MAYBE) and not row["pinned"] and not row["text"]:
                    self.db.execute("DELETE FROM preferences WHERE id = ?", (row["id"],))
        for ident in fresh:
            one = self.preference(ident, cases=False)
            self.hub.emit("taste.learned", {"preference": ident, "app": one.get("app") or "", "text": one["say"]["es"], "say": one["say"]})
        return {"ok": True, "cases": len(cases), "found": len(found), "new": len(fresh)}

    def _update(self, ident: str, **values: Any) -> None:
        values = {"updated_ts": time.time(), **values}
        self.db.execute(f"UPDATE preferences SET {', '.join(k + ' = ?' for k in values)} WHERE id = ?", (*values.values(), ident))

    # ------------------------------------------------------------------ names
    def _app_name(self, app: str) -> str:
        name = str(getattr(self.hub.get(app), "name", "") or app.capitalize())
        for tail in ("'s Hoard", "’s Hoard", " Hoard"):
            name = name.removesuffix(tail)
        return name

    def _kind_name(self, app: str, kind: str) -> dict[str, str]:
        try:
            label = (self.hub.facet("materials").registry().kinds.get((app, kind)) or {}).get("label")
        except Exception:  # noqa: BLE001 - a name is not worth an error
            label = None
        plain = str(label or kind.replace("_", " "))
        label = label if isinstance(label, Mapping) else {"es": _KIND_ES.get(plain.lower(), plain), "en": plain}
        return {lang: _lower(str(label.get(lang) or label.get("en") or kind)) for lang in ("es", "en")}

    def _field_name(self, app: str, kind: str, field: str) -> dict[str, str]:
        """How the app calls a place, from the labels of its changes («Diapositiva 3 · notas» is «diapositiva, notas»)."""
        at, names = self._names
        if time.time() - at > 60:
            names = {}
            pieces: dict[tuple[str, str, str], list[list[str]]] = defaultdict(list)
            for r in self.db.query("SELECT app, kind, field, label FROM cases WHERE label <> '' ORDER BY ts DESC LIMIT 4000"):
                cut = [re.sub(r"[\d«»\"“”#]+", " ", p).strip(" .,:") for p in re.split(r"\s+[·›>|-]\s+|[:,]\s+", r["label"])]
                pieces[(r["app"], r["kind"], r["field"])].append(list(dict.fromkeys(" ".join(p.split()) for p in cut if p)))
            for place, rows in pieces.items():
                times = Counter(p for row in rows for p in row)
                common = [p for p in max(rows, key=len) if times[p] >= 0.6 * len(rows)]
                if common and len(rows) > 1:
                    names[place] = _lower(", ".join(common))
            self._names = (time.time(), names)
        said = names.get((app, kind, field), "")
        words = [w for w in re.split(r"[/_\s,]+", said or field) if w and w != "*"]
        if said and said not in (", ".join(words), " ".join(words)) or any(w.lower() not in _FIELD_ES for w in words):
            return {"es": said or ", ".join(words), "en": said or ", ".join(words)}
        return {"es": ", ".join(_FIELD_ES[w.lower()] for w in words), "en": ", ".join(words)}

    def _place(self, app: str, kind: str, field: str) -> dict[str, str]:
        if not app:
            return {"es": "Todas las apps", "en": "Every app"}
        parts = [{"es": self._app_name(app), "en": self._app_name(app)}]
        if kind:
            parts.append(self._kind_name(app, kind))
        if field:
            name = self._field_name(app, kind, field)
            if name["es"].lower() != parts[-1]["es"].lower():
                parts.append(name)
        return {lang: ", ".join(p[lang] for p in parts) for lang in ("es", "en")}

    # ------------------------------------------------------------------ showing
    def _view(self, row: Mapping[str, Any]) -> dict[str, Any]:
        stats, trait = loads(row["stats"], {}), row["trait"]
        out = {"id": row["id"], "origin": row["origin"], "state": row["state"], "app": row["app"], "kind": row["kind"], "field": row["field"], "trait": trait, "lean": row["lean"],
               "app_name": self._app_name(row["app"]) if row["app"] else "", "place": self._place(row["app"], row["kind"], row["field"]), "text": row["text"], "pinned": bool(row["pinned"]),
               "stats": stats, "last_at": row["last_ts"], "expires_at": None if row["pinned"] or row["origin"] == "written" else row["expires"],
               "created_at": row["created_ts"], "updated_at": row["updated_ts"]}
        if row["text"]:
            out["say"] = {"es": row["text"], "en": row["text"]}
            out["do"] = dict(out["say"])
        else:
            name = self._field_name(row["app"], row["kind"], trait[3:]) if trait.startswith("at:") else {"es": "", "en": ""}
            es, en = reader.words(trait, name["es"])["es"], reader.words(trait, name["en"])["en"]
            keep = row["lean"] == learner.KEEP
            out["say"] = {"es": _upper(es["is"] if keep else es["not"]), "en": _upper(en["is"] if keep else en["not"])}
            out["do"] = {"es": _upper(es["do"] if keep else es["dont"]), "en": _upper(en["do"] if keep else en["dont"])}
        return out

    def list(self, app: str = "") -> dict[str, Any]:
        """Everything for the page: what is told, what is only hinted at, what is paused and what was deleted."""
        now = time.time()
        rows = self.db.query("SELECT * FROM preferences ORDER BY origin, certainty, created_ts DESC")
        views = [self._view(r) for r in rows if not app or r["app"] in ("", app)]
        for v in views:
            if v["state"] == ACTIVE and v["expires_at"] and v["expires_at"] <= now:
                v["state"] = "expired"
        effect = self._effect()
        for v in views:
            if v["id"] in effect:
                v["effect"] = effect[v["id"]]
        cases = self.db.one("SELECT COUNT(*) AS n, COUNT(DISTINCT proposal) AS p, MAX(ts) AS last, SUM(verdict IN ('kept', 'corrected')) AS kept FROM cases")
        return {"ok": True, "preferences": views, "counts": dict(Counter(v["state"] for v in views)), "measure": self.measure(), "settings": self.settings(),
                "cases": {"total": cases["n"], "proposals": cases["p"], "kept": cases["kept"] or 0, "last_at": cases["last"]},
                "places": self._places()}

    def _places(self) -> list[dict[str, Any]]:
        """Where a preference can be written by hand: every place with decided changes."""
        rows = self.db.query("SELECT app, kind, COUNT(*) AS n FROM cases GROUP BY app, kind ORDER BY app, n DESC")
        return [{"app": r["app"], "kind": r["kind"], "app_name": self._app_name(r["app"]), "kind_name": self._kind_name(r["app"], r["kind"]), "cases": r["n"]} for r in rows]

    def preference(self, ident: str, *, cases: bool = True, limit: int = 60) -> dict[str, Any]:
        row = self.db.one("SELECT * FROM preferences WHERE id = ?", (ident,))
        if row is None:
            return {"ok": False, "status": 404, "code": "not_found", "error": f"There is no preference {ident}."}
        out = {"ok": True, **self._view(row)}
        if not cases:
            return out
        ids = list(dict.fromkeys(str(i).removesuffix("#own") for i in loads(row["support"], [])))[:limit]
        found = {r["id"]: r for r in self.db.query(f"SELECT * FROM cases WHERE id IN ({','.join('?' for _ in ids)})", ids)} if ids else {}
        out["cases"] = [self._case(found[i], row["trait"]) for i in ids if i in found]
        out["effect"] = self._effect().get(ident)
        return out

    @staticmethod
    def _case(r: Mapping[str, Any], trait: str) -> dict[str, Any]:
        accepted = trait in loads(r["traits"], []) or trait.startswith("at:") and r["verdict"] in (KEPT, CORRECTED)
        return {"id": r["id"], "app": r["app"], "uri": r["uri"], "title": r["title"], "label": r["label"], "op": r["op"], "before": loads(r["before"]), "after": loads(r["after"]),
                "final": loads(r["final"]), "verdict": r["verdict"], "accepted": accepted, "reason": r["reason"], "why": r["why"], "at": r["ts"],
                "open": f"{r['uri']}#proposal:{r['proposal']}" if r["uri"] and ":" not in r["proposal"] else r["uri"]}

    # ------------------------------------------------------------------ the person's hand
    def write(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """A preference in the person's own words. ``uri`` or ``app`` and ``kind`` say where; nothing is everywhere."""
        text = " ".join(str(body.get("text") or "").split())[:300]
        app, kind, _field = self._where(body)
        if not text:
            return {"ok": False, "status": 400, "error": "text is needed", "code": "invalid_arguments"}
        twin = self.db.one("SELECT id FROM preferences WHERE origin = 'written' AND text = ? AND app = ? AND kind = ?", (text, app, kind))
        if twin is not None:
            self._update(twin["id"], state=ACTIVE)
            return self.preference(twin["id"])
        now, ident = time.time(), new_ulid()
        self.db.insert("preferences", {"id": ident, "key": None, "origin": "written", "app": app, "kind": kind, "state": ACTIVE, "text": text, "pinned": 1, "certainty": 0,
                                       "created_ts": now, "updated_ts": now})
        return self.preference(ident)

    def edit(self, ident: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """Correct its text, pause it, make it last, delete it or bring it back."""
        row = self.db.one("SELECT * FROM preferences WHERE id = ?", (ident,))
        if row is None:
            return self.preference(ident)
        values: dict[str, Any] = {}
        if isinstance(body.get("text"), str):
            values["text"] = " ".join(body["text"].split())[:300]
            if not values["text"] and row["origin"] == "written":
                return {"ok": False, "status": 400, "error": "text is needed", "code": "invalid_arguments"}
        if isinstance(body.get("pinned"), bool):
            values["pinned"] = int(body["pinned"] or row["origin"] == "written")
        state = body.get("state")
        if state is not None:
            if state not in (ACTIVE, PAUSED, DELETED):
                return {"ok": False, "status": 400, "error": f"state is {ACTIVE}, {PAUSED} or {DELETED}", "code": "invalid_arguments"}
            values["state"] = state
            if state == ACTIVE and row["state"] == MAYBE:
                values["pinned"] = 1                                       # the person said yes: no more cases are needed
        if values:
            self._update(ident, **values)
        return self.preference(ident)

    def _where(self, a: Mapping[str, Any]) -> tuple[str, str, str]:
        match = re.match(r"^hoard://([a-z0-9][a-z0-9_-]*)(?:/([^/#]+))?", str(a.get("uri") or ""))
        if match:
            return match.group(1), unquote(match.group(2) or ""), ""
        return str(a.get("app") or "").strip().lower()[:64], str(a.get("kind") or "").strip()[:64], ""

    # ------------------------------------------------------------------ telling an agent
    def _applying(self, app: str, kind: str) -> list[sqlite3.Row]:
        rows = self.db.query("SELECT * FROM preferences WHERE state = ? AND (app = '' OR app = ? AND (kind = '' OR kind = ?)) AND (pinned = 1 OR expires IS NULL OR expires > ?) "
                             "ORDER BY origin DESC, pinned DESC, certainty", (ACTIVE, app, kind, time.time()))
        return list(rows)

    def _without(self, proposal: str) -> bool:
        """Whether this proposal is one of those that go without preferences, to compare."""
        if not self.settings()["compare"]:
            return False
        done = self.db.scalar("SELECT COUNT(*) FROM told WHERE held = 1 AND proposal IN (SELECT proposal FROM cases)", (), 0)
        return done < ENOUGH_WITHOUT and int(hashlib.sha256(proposal.encode()).hexdigest()[:8], 16) % ONE_WITHOUT_IN == 0

    def brief(self, a: Mapping[str, Any]) -> dict[str, Any]:
        """What an agent should know before it changes something: ``{"text", "preferences"}``, few lines and only those of that place.
        With ``proposal`` it is written down, so that what comes of it can be measured."""
        app, kind, _field = self._where(a)
        lang = "en" if str(a.get("lang") or "").lower().startswith("en") else "es"
        proposal = str(a.get("proposal") or "")
        rows = self._applying(app, kind) if self.settings()["tell"] else []
        learned = [r for r in rows if r["origin"] == "learned" and not r["pinned"]]
        held = bool(proposal and learned and self._without(proposal))
        if held:
            rows = [r for r in rows if r not in learned]
        rows = rows[:MOST_TOLD * 2]
        lines, said = self._lines(rows, app, kind, lang, words=not held)
        if proposal and (said or held):
            self.db.execute("INSERT INTO told(proposal, app, kind, ts, preferences, held) VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT(proposal) DO UPDATE SET "
                            "preferences = excluded.preferences, held = excluded.held", (proposal, app, kind, time.time(), dumps(said), int(held)))
        head = ("What the person keeps and discards here, from earlier decisions. The request wins if it says otherwise."
                if lang == "en" else "Lo que la persona conserva y descarta aquí, por lo que ha decidido antes. Si el encargo dice otra cosa, manda el encargo.")
        return {"ok": True, "app": app, "kind": kind, "text": "\n".join([head, *lines]) if lines else "", "preferences": said}

    def _lines(self, rows: Sequence[Mapping[str, Any]], app: str, kind: str, lang: str, *, words: bool = True) -> tuple[list[str], list[str]]:
        lines, said = [], []
        fields = {r["field"] for r in self.db.query("SELECT DISTINCT field FROM cases WHERE app = ? AND kind = ? LIMIT 3", (app, kind))}
        singles: dict[tuple[str, str, str], list[Mapping[str, Any]]] = defaultdict(list)
        for r in rows:                                                     # single words of one place go in one line
            if r["trait"].startswith(("word+:", "word-:")):
                singles[(r["field"], r["trait"][:6], r["lean"])].append(r)
        for r in rows:
            if len(lines) >= MOST_TOLD:
                break
            if r["id"] in said:
                continue
            view, group = self._view(r), singles.get((r["field"], r["trait"][:6], r["lean"]), []) if r["trait"].startswith("word") and not r["text"] else []
            text, stats = view["do"][lang], view["stats"]
            if len(group) > 1:
                group = [g for g in group if not g["text"]]
                named = ", ".join(f"«{g['trait'][6:]}»" for g in group[:8])
                text = re.sub(r"[«“].*[»”]", named, text).replace("la palabra", "las palabras").replace("the word", "the words")
                stats = {k: sum(loads(g["stats"], {}).get(k, 0) for g in group) for k in ("kept", "total")}
            if r["field"] and len(fields) > 1 and not r["trait"].startswith("at:"):
                where = self._field_name(r["app"], r["kind"], r["field"])[lang]
                text = f"{_upper(where)}: {_lower(text)}"
            if stats.get("total"):
                n, total = (stats["kept"], stats["total"]) if r["lean"] == learner.KEEP else (stats["total"] - stats["kept"], stats["total"])
                text += (f" ({'kept' if r['lean'] == learner.KEEP else 'discarded'} {n} of {total})" if lang == "en"
                         else f" ({'conservó' if r['lean'] == learner.KEEP else 'descartó'} {n} de {total})")
            lines.append("- " + text)
            said += [g["id"] for g in group] if len(group) > 1 else [r["id"]]
        why = self.db.query("SELECT DISTINCT why FROM cases WHERE app = ? AND kind = ? AND why <> '' AND verdict IN ('discarded', 'undone') AND ts > ? ORDER BY ts DESC LIMIT 3",
                            (app, kind, time.time() - 120 * learner.DAY)) if words else []
        if why:                                                            # the person's own words on a refusal
            lines.append(("- On discarding it said: " if lang == "en" else "- Al descartar dijo: ") + "; ".join(f"«{w['why'][:160]}»" for w in why))
        return lines, said

    def look(self, a: Mapping[str, Any]) -> dict[str, Any]:
        """Which of the changes an agent has just proposed go against what the person usually keeps, while it can still change them."""
        app, kind, _field = self._where(a)
        lang = "en" if str(a.get("lang") or "").lower().startswith("en") else "es"
        proposal, changes = str(a.get("proposal") or ""), [c for c in a.get("changes") or [] if isinstance(c, Mapping)][:400]
        if not changes or not self.settings()["tell"]:
            return {"ok": True, "notes": []}
        told = self.db.one("SELECT held FROM told WHERE proposal = ?", (proposal,)) if proposal else None
        if told is not None and told["held"]:
            return {"ok": True, "notes": []}
        notes = []
        read: dict[int, tuple[str, str, set[str]]] = {}
        for i, c in enumerate(changes):
            place = self._where({"uri": c.get("uri") or a.get("uri"), "app": app, "kind": kind})
            field = reader.field_of(str(c.get("path") or ""), str(c.get("op") or "set"))
            read[i] = (place[1], field, set(reader.traits(c)) | {"at:" + field})
        for r in self.db.query("SELECT * FROM preferences WHERE state = ? AND app IN ('', ?) AND lean = ? AND trait <> '' AND (pinned = 1 OR expires > ?) ORDER BY certainty",
                               (ACTIVE, app, learner.DISCARD, time.time())):
            hit = [changes[i].get("n") or i + 1 for i, (k, f, traits) in read.items()
                   if r["trait"] in traits and (not r["kind"] or r["kind"] == k) and (not r["field"] or reader.same_place(r["field"], f))]
            if hit:
                notes.append(self._note(r, hit, lang))
            if len(notes) >= 4:
                break
        if notes and proposal:
            self.db.execute("UPDATE told SET warned = warned + ? WHERE proposal = ?", (len({n for note in notes for n in note["changes"]}), proposal))
        return {"ok": True, "notes": notes}

    def _note(self, r: Mapping[str, Any], hit: list[int], lang: str) -> dict[str, Any]:
        view, stats = self._view(r), loads(r["stats"], {})
        name = self._field_name(r["app"], r["kind"], r["trait"][3:])[lang] if r["trait"].startswith("at:") else ""
        that = reader.words(r["trait"], name)[lang]["that"]
        which = ", ".join(str(n) for n in hit[:12]) + ("…" if len(hit) > 12 else "")
        gone, total = stats.get("total", 0) - stats.get("kept", 0), stats.get("total", 0)
        if lang == "en":
            text = f"Changes {which}: the person discarded {gone} of {total} changes {that}. Redo or drop them unless the request asks for it."
        else:
            text = f"Cambios {which}: la persona descartó {gone} de {total} cambios {that}. Rehazlos o quítalos, salvo que el encargo lo pida."
        return {"changes": hit, "preference": r["id"], "say": view["say"][lang], "text": text}

    # ------------------------------------------------------------------ does it help?
    def measure(self) -> dict[str, Any]:
        """Share kept in the proposals that were told, in those that went without (the fair comparison) and in the earlier ones of the
        same places."""
        told = {r["proposal"]: r for r in self.db.query("SELECT * FROM told")}
        if not told:
            return {"told": None, "without": None, "before": None, "better": None}
        first: dict[tuple[str, str], float] = {}
        for r in told.values():
            place = (r["app"], r["kind"])
            first[place] = min(first.get(place, r["ts"]), r["ts"])
        groups: dict[str, dict[str, list[int]]] = {"told": {}, "without": {}, "before": {}}
        apps: dict[str, str] = {}
        for c in self.db.query("SELECT app, kind, proposal, verdict, ts FROM cases"):
            row = told.get(c["proposal"])
            if row is not None:
                name = "without" if row["held"] else "told"
            elif c["ts"] < first.get((c["app"], c["kind"]), 0):
                name = "before"
            else:
                continue
            unit = groups[name].setdefault(c["proposal"], [0, 0])
            unit[0] += 1
            unit[1] += c["verdict"] in (KEPT, CORRECTED)
            apps[c["proposal"]] = c["app"]
        out: dict[str, Any] = {}
        for name, units in groups.items():
            total, kept = sum(n for n, _k in units.values()), sum(k for _n, k in units.values())
            out[name] = {"proposals": len(units), "changes": total, "kept": kept, "share": round(kept / total, 3) if total else None} if units else None
        out["better"] = self._better(groups["told"], groups["without"] or groups["before"], apps)
        out["against"] = "without" if groups["without"] else "before" if groups["before"] else None
        return out

    def _better(self, one: Mapping[str, list[int]], other: Mapping[str, list[int]], apps: Mapping[str, str]) -> Optional[bool]:
        """True or False when the difference is more than luck, None while it cannot be told."""
        if len(one) < 5 or len(other) < 5:
            return None
        alike, sums = learner.likeness(self._cases()), []
        for units in (one, other):
            worth = kept = 0.0
            for pid, (n, k) in units.items():
                w = n / (1 + (n - 1) * alike.get(apps.get(pid, ""), learner.ALIKE))
                worth, kept = worth + w, kept + w * k / n
            sums.append((round(worth), min(round(worth), round(kept))))
        (m, a), (rest, b) = sums
        z = learner.certainty([(m + rest, a + b, m, a)])
        return True if z > 1.96 else False if z < -1.96 else None

    def _effect(self) -> dict[str, dict[str, Any]]:
        """For each preference, how often agents still propose what it says, before and after telling them."""
        told: dict[str, list[tuple[str, float]]] = defaultdict(list)
        for r in self.db.query("SELECT * FROM told WHERE held = 0"):
            for ident in loads(r["preferences"], []):
                told[ident].append((r["proposal"], r["ts"]))
        if not told:
            return {}
        rows = {r["id"]: r for r in self.db.query("SELECT * FROM preferences WHERE trait <> ''")}
        cases = self.db.query("SELECT app, kind, field, proposal, ts, traits, against, verdict FROM cases")
        out = {}
        for ident, proposals in told.items():
            row = rows.get(ident)
            if row is None:
                continue
            ids, since = {p for p, _t in proposals}, min(t for _p, t in proposals)
            after, before = [0, 0], [0, 0]
            for c in cases:
                if row["app"] and c["app"] != row["app"] or row["kind"] and c["kind"] != row["kind"] or row["field"] and not reader.same_place(row["field"], c["field"]):
                    continue
                cell = after if c["proposal"] in ids else before if c["ts"] < since else None
                if cell is not None:
                    cell[0] += 1
                    cell[1] += row["trait"] in loads(c["traits"], []) or row["trait"] in loads(c["against"], [])
            if after[0]:
                out[ident] = {"proposals": len(ids), "changes": after[0], "with_it": after[1], "before_changes": before[0], "before_with_it": before[1]}
        return out

    # ------------------------------------------------------------------ routes
    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        rest = unquote(req.path[len(ROUTE):]).strip("/")
        if not rest:
            return self.list(str(req.q("app") or ""))
        if rest == "brief":
            return self.brief({k: req.q(k) for k in ("uri", "app", "kind", "lang")})
        return self.preference(rest)

    def post(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        rest, body = unquote(req.path[len(ROUTE):]).strip("/"), req.body if isinstance(req.body, dict) else {}
        named = {"": self.write, "brief": self.brief, "look": self.look, "cases": self.add_cases, "settings": self.set_settings}.get(rest)
        if named is not None:
            return named(body)
        if rest == "learn":
            self.gather()
            return self.learn()
        return self.edit(rest, body)

    # ------------------------------------------------------------------ tools
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text = {"type": "string"}
        return [{
            "name": "hub_taste",
            "description": "What the person usually keeps and discards when agents change their work, learned from their decisions / qué suele conservar y "
                           "descartar.\nRead it before proposing changes to a thing of any app: uri (or app and kind) gives a few lines for that place. "
                           "Without them, the whole list with its numbers; id gives one with its cases. Keywords: preferencias, gusto, preferences.",
            "inputSchema": {"type": "object", "properties": {"uri": {**text, "description": "hoard://<app>/<type>/<id>"}, "app": text, "kind": text, "id": text,
                                                             "lang": {"type": "string", "enum": ["es", "en"]}}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        }, {
            "name": "hub_taste_edit",
            "description": "Write down, correct, pause or delete what the person prefers, when they say so / apuntar, corregir o borrar una preferencia.\n"
                           "Without id, text is a new one («una idea por diapositiva») for uri, or app and kind, or everywhere. With id: text corrects it, "
                           "state is active, paused or deleted, pinned makes it last. Only about the work, never about the person.",
            "inputSchema": {"type": "object", "properties": {"id": text, "text": {**text, "maxLength": 300}, "uri": text, "app": text, "kind": text,
                                                             "state": {"type": "string", "enum": [ACTIVE, PAUSED, DELETED]}, "pinned": {"type": "boolean"}}, "additionalProperties": False},
            "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        }]

    def handlers(self) -> dict[str, Any]:
        def read(a: dict[str, Any]) -> dict[str, Any]:
            if a.get("id"):
                return self.preference(str(a["id"]), limit=12)
            if a.get("uri") or a.get("kind"):
                return self.brief({**a, "proposal": ""})
            found = self.list(str(a.get("app") or ""))
            slim = [{k: v[k] for k in ("id", "state", "place", "do", "stats", "pinned", "origin")} for v in found["preferences"] if v["state"] != DELETED]
            return {**found, "preferences": slim, "places": None}

        return {"hub_taste": read, "hub_taste_edit": lambda a: self.edit(str(a["id"]), a) if a.get("id") else self.write(a)}


def _stamp(value: Any) -> float:
    try:
        return float(calendar.timegm(time.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ")))
    except ValueError:
        return 0.0


def _upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def _lower(text: str) -> str:
    return text if text[1:2].isupper() else text[:1].lower() + text[1:]


__all__ = ["TasteFacet", "case_of", "read_cases", "ROUTE"]
