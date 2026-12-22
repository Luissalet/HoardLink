"""Coming back to things (facet ``coming_back``): what one is busy with, where each thing was left, and what happened
while away.

Three questions with one memory behind them, ``<data>/coming-back.db``:

* **Matters** (``/api/matters``): the four or five things the person is in the middle of, worked out from what they
  touch together (:mod:`matter_groups`). Nobody declares them; naming, joining, correcting and closing them is by hand and
  always wins. A project of the Desk gives its matter the name.
* **Places** (``/api/places``): an app says where a thing was left with a few lines of the shared code (``fam_place``,
  ``place.js``); this adds what the app cannot know: what was open beside it, the conversation, what others changed since,
  what is still to be decided.
* **While you were away** (``/api/comeback``, :mod:`since_left`): when the person comes back after a while, what waits for
  them and expires first, what arrived, what was done by itself, what failed and is fixed already, by matter. Each line is
  settled in the app that owns it.

What was done to each thing is not written down again here: changes come from the Desk's history, what agents did from
``agent.write`` on the bus, conversions from the bus too. This keeps only what nobody else does: where the person left each
thing, for how long they were on it, and when they have been here. Who did a change follows from it: the write of an agent is
signed, a change while nobody was at the computer came by itself, a dozen at once is an import, and the rest is the person.
«At the computer» is what the Hub sees already (its page used, a thing opened or left) plus, on Windows, the last key.

Everything answers without a language model; with one, the sentence of each matter reads better.
"""

from __future__ import annotations

import logging
import math
import os
import re
import secrets
import sys
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Callable, Iterable, Optional

from .. import fam_materials as fm
from ..since import resolve_since
from ..sqlkit import Database, dumps, loads
from . import matter_groups as mg
from . import own_things
from .desk_ideas import stem, with_article
from .facets import Facet, Request, deny_anonymous
from .since_left import SinceLeft, ready

logger = logging.getLogger("hoard_hub.coming_back")

DAY = 86400.0
AWAY_S = 2 * 3600.0              # a shorter gap is not being away
SAME_VISIT_S = 20 * 60.0         # signs of life closer than this are one visit
SITTING_GAP_S = 40 * 60.0
GLANCE_S = 120.0                 # less than this on a thing says nothing about what goes with it
ROWS_S = 120.0                   # the things in memory are read again after this long, changed or not
MEMORY_S = 75 * DAY              # what counts to know what one is busy with
KEEP_S = 200 * DAY
ALIVE_DAYS = 18                  # a matter not touched in more days of being here is not live any more
LIVE = 5
BULK = 12                        # as many changes of one app in two minutes are an import
REGROUP_S = 90.0
SAME_WRITE_S = 180.0
MAX_VIEW = 8192
WRITES = frozenset({"agent.write", "agent.undo", "materials.converted"})

MIGRATIONS = ["""
CREATE TABLE visits (id INTEGER PRIMARY KEY, start REAL NOT NULL, end REAL NOT NULL, sure INTEGER NOT NULL DEFAULT 1);
CREATE INDEX visits_end ON visits(end);
CREATE TABLE places (uri TEXT PRIMARY KEY, app TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', at REAL NOT NULL, body TEXT NOT NULL DEFAULT '{}');
CREATE TABLE stays (id INTEGER PRIMARY KEY, uri TEXT NOT NULL, app TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', start REAL NOT NULL, end REAL NOT NULL,
                    spent REAL NOT NULL DEFAULT 0, did INTEGER NOT NULL DEFAULT 0, UNIQUE(uri, start));
CREATE INDEX stays_end ON stays(end);
CREATE TABLE matters (id TEXT PRIMARY KEY, name TEXT NOT NULL, named INTEGER NOT NULL DEFAULT 0, pinned INTEGER NOT NULL DEFAULT 0, closed REAL,
                      created REAL NOT NULL, heat REAL NOT NULL DEFAULT 0, last REAL NOT NULL DEFAULT 0, members TEXT NOT NULL DEFAULT '{}',
                      added TEXT NOT NULL DEFAULT '[]', removed TEXT NOT NULL DEFAULT '[]', words TEXT NOT NULL DEFAULT '{}');
CREATE TABLE away (id INTEGER PRIMARY KEY, left_at REAL NOT NULL, back_at REAL NOT NULL, closed REAL, said INTEGER NOT NULL DEFAULT 0);
CREATE TABLE settled (key TEXT PRIMARY KEY, at REAL NOT NULL, action TEXT NOT NULL, away INTEGER, item TEXT NOT NULL DEFAULT '{}');
CREATE TABLE undo (id TEXT PRIMARY KEY, rows TEXT NOT NULL, at REAL NOT NULL);
"""]


def _no(es: str, en: str, status: int = 400) -> dict[str, Any]:
    return {"ok": False, "status": status, "error": {"es": es, "en": en}}


def both(es: str, en: str) -> dict[str, str]:
    return {"es": es, "en": en}


def clip(value: Any, n: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def seconds_of(value: Any, now: float) -> float:
    """An epoch in seconds or milliseconds, or an ISO date; never later than ``now``."""
    try:
        ts = float(value)
        ts = ts / 1000.0 if ts > 1e11 else ts
    except (TypeError, ValueError):
        ts = fm_seconds(value)
    return min(ts, now) if ts > 0 else now


ISO = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?(Z|[+-]\d\d:\d\d)")


def fm_seconds(value: Any) -> float:
    if isinstance(value, str) and ISO.fullmatch(value):                       # as nearly all are kept: there may be a hundred thousand
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    text = fm.iso(value)
    if not text:
        return 0.0
    try:
        return resolve_since(text) or 0.0
    except ValueError:
        return 0.0


def last_input_ago() -> Optional[float]:
    """Seconds since the last key or pointer move on this Windows session; None elsewhere."""
    if sys.platform != "win32":
        return None
    import ctypes

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    info = Info(ctypes.sizeof(Info), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return None
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


class ComingBackFacet(Facet):
    id = "coming_back"

    def __init__(self, hub: Any, *, clock: Callable[[], float] = time.time):
        super().__init__(hub)
        self.clock = clock
        self.db = Database(os.path.join(hub.config.data_dir, "coming-back.db"), migrations=MIGRATIONS)
        self._lock = threading.RLock()
        self._closing = threading.Event()
        self._wake = threading.Event()
        self._offs: list[Callable[[], None]] = []
        self._thread: Optional[threading.Thread] = None
        self._dirty = True
        self._grouped = 0.0
        self._rows: tuple[float, dict[str, dict[str, Any]]] = (0.0, {})
        self._live: Optional[tuple[int, float, dict[str, Any]]] = None
        self._edited: Optional[dict[str, set[int]]] = None                     # worked out with the matters
        self.since = SinceLeft(self)

    # -- life ----------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        things = self.hub.facet("materials")
        if things is not None:
            self._offs.append(things.on_change(self._noted))
        self._offs.append(self.hub.events.subscribe(self._heard))
        self._thread = threading.Thread(target=self._loop, name="coming-back", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._closing.set()
        self._wake.set()
        for off in self._offs:
            off()
        self.since.close()
        if self._thread is not None:
            self._thread.join(3)
        with self._lock:
            self.db.close()

    def _loop(self) -> None:
        self._closing.wait(6.0)
        first = True
        while not self._closing.is_set():
            try:
                if first:
                    self.seed()
                    first = False
                idle = last_input_ago()
                if idle is not None and idle < 60:
                    self.present(self.clock() - idle, sure=False)
                if self._dirty and time.monotonic() - self._grouped > REGROUP_S:
                    self.regroup()
                self.since.tick()
            except Exception:  # noqa: BLE001 - tried again on the next round
                if self._closing.is_set():
                    return
                logger.exception("the matters could not be worked out")
            self._wake.wait(30.0)
            self._wake.clear()

    def facet(self, name: str) -> Any:
        try:
            return self.hub.facet(name)
        except Exception:  # noqa: BLE001
            return None

    # -- the things there are --------------------------------------------------------------------------------------------
    def things(self) -> dict[str, dict[str, Any]]:
        """Every kept thing by address, with the project the person or its app gave it."""
        when, rows = self._rows
        if rows and time.monotonic() - when < ROWS_S:                          # forgotten as soon as something changes (_noted, _heard)
            return rows
        materials = self.facet("materials")
        rows = {r["uri"]: dict(r) for r in materials.all_rows()} if materials is not None else {}
        desk = self.facet("desk")
        if desk is not None:
            try:
                state = desk.desk()
                titles = {p["id"]: p["title"] for p in state["projects"] if not p.get("archived")}
                for uri, project in state["placements"].items():
                    if uri in rows:
                        rows[uri]["project"] = {"uri": "", "title": titles[project]} if project in titles else None
            except Exception:  # noqa: BLE001 - the apps' own projects are left
                logger.debug("the desk did not answer", exc_info=True)
        self._rows = (time.monotonic(), rows)
        return rows

    def app_name(self, app: str) -> str:
        found = self.hub.get(app)
        name = str(getattr(found, "name", "") or app)
        for tail in ("'s Hoard", "’s Hoard", " Hoard"):
            name = name.removesuffix(tail)
        return "Faustus" if app == "faustus" else name

    def thing(self, uri: str) -> dict[str, Any]:
        """One kept thing: from memory when they are there, else only that one."""
        if self._rows[1]:
            return self._rows[1].get(uri) or {}
        materials = self.facet("materials")
        found = materials.rows("SELECT uri, app, kind, type, title, summary FROM things WHERE uri=?", (uri,)) if materials is not None else []
        return dict(found[0]) if found else {}

    def title_of(self, uri: str) -> str:
        row = self.thing(uri)
        if row:
            return row["title"]
        kept = self.db.one("SELECT title FROM places WHERE uri=?", (uri,))
        return kept["title"] if kept else ""

    def card(self, uri: str) -> dict[str, Any]:
        row, ref = self.thing(uri), fm.parse_uri(uri)
        app = row.get("app") or (ref.app if ref else "")
        return {"uri": uri, "title": row.get("title") or self.title_of(uri) or (ref.id if ref else uri), "app": app, "app_name": self.app_name(app),
                "type": row.get("type") or "data", "kind": row.get("kind") or (ref.kind if ref else ""), "summary": row.get("summary") or ""}

    # -- who did what, and when -------------------------------------------------------------------------------------------
    def _noted(self, _rows: list[dict[str, Any]]) -> None:
        """The refresh of the things found something new, changed or gone."""
        self._rows = (0.0, {})
        self._dirty = True

    def _heard(self, event: dict[str, Any]) -> None:
        kind = str(event.get("type") or "")
        if kind in WRITES or kind == "desk.changed":
            self._dirty = True
        if kind == "desk.changed":
            self._rows = (0.0, {})
        if kind in WRITES or kind.startswith("proposal.") or kind in ("night.ready", "night.piece.ready", "desk.changed", "hub.summary.changed"):
            self.since.stale()
            self._live = None

    def _touches(self, since: float, until: float, uri: str = "") -> list[dict[str, Any]]:
        """What is known to have been done to the things in a stretch, each from where it is kept."""
        out: list[dict[str, Any]] = []

        def add(uri_: str, what: str, ts: float, who: str = "", name: str = "", session: str = "", note: str = "", spent: float = 0.0, ref: str = "") -> None:
            if since <= ts <= until and (not uri or uri_ == uri):
                out.append({"uri": uri_, "app": uri_.split("/")[2], "ts": ts, "what": what, "who": who, "name": name, "session": session, "note": note, "spent": spent, "ref": ref})

        materials, desk = self.facet("materials"), self.facet("desk")
        born: dict[str, float] = {}
        if materials is not None:
            # The dates are kept as text: what is outside the stretch by a day or more is not even read.
            first, final = (datetime.fromtimestamp(t).strftime("%Y-%m-%d") for t in (max(DAY, since - DAY), until + 2 * DAY))
            dated = "(created>=? AND created<?)" + (" OR (updated>=? AND updated<?)" if desk is None else "")
            for r in materials.rows(f"SELECT uri, created, updated FROM things WHERE ({dated} OR typeof(created)<>'text')" + (" AND uri=?" if uri else ""),
                                    (first, final, *((first, final) if desk is None else ()), *((uri,) if uri else ()))):
                made, last = fm_seconds(r["created"]), fm_seconds(r["updated"])
                if made:
                    born[r["uri"]] = made
                    add(r["uri"], "made", made)
                if desk is None and last and abs(last - made) > 60:
                    add(r["uri"], "edit", last)
        if desk is not None:
            began = float(desk.db.get_setting("since") or 0)
            for r in desk.db.query("SELECT h.uri, h.ts, h.id=(SELECT MIN(f.id) FROM history f WHERE f.uri=h.uri) AS first FROM history h WHERE h.gone=0 AND h.ts>=? AND h.ts<=?" + (" AND h.uri=?" if uri else ""),
                                   (since, until, *((uri,) if uri else ()))):
                if r["uri"] in born and abs(r["ts"] - born[r["uri"]]) <= 60:
                    continue                                                # the same moment, said twice
                add(r["uri"], "made" if r["first"] and r["uri"] not in born and began and r["ts"] > began + DAY else "edit", r["ts"])
        undone = {(e["source"], str(e["data"].get("session"))) for e in self.hub.events.query(type="agent.undo", since_ts=since, limit=500)}
        for e in self.hub.events.query(type="agent.write|materials.converted", since_ts=since, until_ts=until, limit=2000, text=uri.rsplit("/", 1)[-1] if uri else None):
            data = e["data"]
            if e["type"] == "materials.converted":
                if str(data.get("result") or "").startswith("hoard://"):
                    add(data["result"], "made", e["ts"], "flow", str(data.get("title") or ""), ref=str(data.get("id") or ""))
                continue
            session = str(data.get("session") or "")
            if data.get("ok") is False or (e["source"], session) in undone and session:
                continue
            for top in list(dict.fromkeys(str(o).split("/")[0] for o in data.get("objects") or [] if ":" in str(o)))[:6]:
                kind, _, ident = top.partition(":")
                add(fm.uri_of(e["source"], kind, ident), "edit", e["ts"], "agent", str(data.get("agent") or ""), session, clip(data.get("reason"), 300),
                    ref=str(data.get("journal_id") or "") if data.get("undoable") else "")
        for r in self.db.query("SELECT * FROM stays WHERE end>=? AND start<=?" + (" AND uri=?" if uri else ""), (since, until, *((uri,) if uri else ()))):
            add(r["uri"], "open", r["start"], "me", spent=r["spent"])
            if r["did"]:
                add(r["uri"], "edit", r["end"], "me")
        for uri_, ts in self._opened():
            add(uri_, "open", ts, "me")
        return sorted(out, key=lambda t: (t["ts"], t["uri"], t["what"]))

    def _opened(self) -> list[tuple[str, float]]:
        """What was opened from the Hub (its small record of the last things opened)."""
        home = self.facet("today_home")
        if home is None:
            return []
        with home._lock:
            return [(e["uri"], float(e["ts"])) for e in home._store["opened"] if e.get("ts")]

    def seed(self) -> None:
        """Once per start: when the person was last here, as far as anything says, and the old rows out."""
        for _uri, ts in self._opened():
            self.present(ts)
        if self.db.one("SELECT 1 FROM visits WHERE sure=1") is None:
            self.present(self.clock())
        old = self.clock() - KEEP_S
        for sql in ("DELETE FROM stays WHERE end<?", "DELETE FROM visits WHERE end<?", "DELETE FROM settled WHERE at<?"):
            self.db.execute(sql, (old,))
        self.db.execute("DELETE FROM undo WHERE at<?", (self.clock() - 30 * DAY,))

    # -- presence -----------------------------------------------------------------------------------------------------------
    def present(self, ts: Optional[float] = None, *, sure: bool = True) -> None:
        """A sign of the person. ``sure``: they used the Hub or a thing of the family (what counts as having come back);
        otherwise only that somebody is at the computer (what tells their own changes from those that came by themselves)."""
        now = self.clock()
        ts = min(float(ts or now), now)
        with self._lock:
            last = self.db.one("SELECT * FROM visits WHERE sure=? AND start<=? ORDER BY end DESC LIMIT 1", (int(sure), ts + SAME_VISIT_S))
            if last is not None and ts <= last["end"]:
                return
            gap = ts - last["end"] if last is not None else 0.0
            if last is not None and gap <= SAME_VISIT_S:
                if gap > 5:
                    self.db.execute("UPDATE visits SET end=? WHERE id=?", (ts, last["id"]))
                return
            self.db.execute("INSERT INTO visits(start, end, sure) VALUES (?,?,?)", (ts, ts, int(sure)))
            if sure and last is not None and gap >= AWAY_S and now - ts < SAME_VISIT_S:
                self.since.back(last["end"], ts)
                self._wake.set()

    def visits(self, since: float) -> list[tuple[float, float]]:
        return [(r["start"], r["end"]) for r in self.db.query("SELECT start, end FROM visits WHERE end>=? ORDER BY start", (since,))]

    def attributed(self, since: float, until: Optional[float] = None, uri: str = "") -> list[dict[str, Any]]:
        """What was done in a stretch with who did it: ``me``, ``agent``, ``flow`` (asked for by somebody) or ``auto``."""
        rows = self._touches(since, until or self.clock() + 60, uri)
        written: dict[str, list[float]] = defaultdict(list)
        for r in rows:
            if r["who"] in ("agent", "flow"):
                written[r["uri"]].append(r["ts"])
        many = Counter((r["app"], int(r["ts"] // 120)) for r in rows if not r["who"])
        visits = self.visits(since - DAY)
        start = visits[0][0] if visits else float("inf")
        out, at = [], 0
        for r in rows:
            if not r["who"]:
                if any(abs(r["ts"] - t) <= SAME_WRITE_S for t in written[r["uri"]]):
                    continue
                while at < len(visits) - 1 and visits[at][1] + SAME_VISIT_S < r["ts"]:
                    at += 1
                here = r["ts"] < start or bool(visits) and any(a - SAME_VISIT_S <= r["ts"] <= b + SAME_VISIT_S for a, b in visits[max(0, at - 1):at + 2])
                r["who"] = "auto" if many[(r["app"], int(r["ts"] // 120))] > BULK or not here else "me"
            out.append(r)
        return out

    # -- matters ---------------------------------------------------------------------------------------------------------------
    def regroup(self) -> list[dict[str, Any]]:
        """Work the matters out again and keep them. Returns the live ones."""
        now = self.clock()
        self._dirty, self._grouped = False, time.monotonic()
        rows, touches = self.things(), self.attributed(now - MEMORY_S)
        heat: dict[str, float] = defaultdict(float)
        days: dict[str, set[int]] = defaultdict(set)
        last: dict[str, float] = {}
        per_day: dict[tuple[str, int], float] = defaultdict(float)
        sittings: list[list[str]] = []
        end = 0.0
        for t in touches:
            day = int(t["ts"] // DAY)
            if t["who"] == "me":
                worth = {"open": .5 + min(1.5, t["spent"] / 1800)}.get(t["what"], 1.0)
                per_day[(t["uri"], day)] = min(3.0, per_day[(t["uri"], day)] + worth)
                days[t["uri"]].add(day)
                last[t["uri"]] = max(last.get(t["uri"], 0.0), t["ts"])
                if t["ts"] - end > SITTING_GAP_S:
                    sittings.append([])
                if t["what"] != "open" or t["spent"] >= GLANCE_S or not t["spent"]:
                    sittings[-1].append(t["uri"])
                end = max(end, t["ts"] + t["spent"] if t["what"] == "open" else t["ts"])
            elif t["who"] in ("agent", "flow"):
                per_day[(t["uri"], day)] = max(per_day[(t["uri"], day)], .3)
        age = self._ages(now)
        for (uri, day), worth in per_day.items():
            heat[uri] += worth * math.exp(-age(day) / 9)
        fresh = {t["uri"] for t in touches if t["who"] == "auto" and t["what"] == "made" and now - t["ts"] < 14 * DAY}
        known = [self._known(r) for r in self.db.query("SELECT * FROM matters")]
        self._edited = self._edits(touches)
        by_hand = {u for k in known for u in k.added}
        wanted = (set(heat) | fresh | {u for k in known for u in k.added}) & (set(rows) | {r["uri"] for r in self.db.query("SELECT uri FROM places")})
        wanted = {u for u in wanted if u in by_hand or not (rows.get(u) or {}).get("apart")}                 # what a robot gathers or a machine logs is no matter of his
        if len(wanted) > 1500:
            wanted = set(sorted(wanted, key=lambda u: -heat.get(u, 0.0))[:1500])
        nodes = {}
        for u in wanted:
            r = rows.get(u) or {}
            nodes[u] = mg.Thing(u, r.get("title") or self.title_of(u), r.get("app") or "", r.get("kind") or "", r.get("type") or "", r.get("summary") or "",
                                (r.get("project") or {}).get("title") or "", heat.get(u, 0.0), frozenset(days.get(u, ())), last.get(u, 0.0))
        links, reasons = mg.pairs_of_sittings(sittings), {}
        for a, b, weight, why in self._ties(now):
            pair = (min(a, b), max(a, b))
            links[pair] = links.get(pair, 0.0) + weight
            reasons[pair] = why
        silent = own_things.issuers(rows.values()) | self._app_names()
        groups = mg.group(nodes, links, known, reasons, sittings, avoid=lambda name: own_things.names_nothing(name, silent))
        self._keep(groups, now)
        self._live = None
        live = self.matters()["matters"]
        said = [(m["id"], m["name"], m["things"]) for m in live]
        if said != getattr(self, "_said", None):
            self._said = said
            self.hub.events.emit("matters.changed", {"matters": [{"id": m["id"], "name": m["name"]} for m in live]}, source="hub")
        return live

    @staticmethod
    def _edits(touches: Iterable[dict[str, Any]]) -> dict[str, set[int]]:
        """On which days the person changed each thing. Opening it is not changing it."""
        out: dict[str, set[int]] = defaultdict(set)
        for t in touches:
            if t["who"] == "me" and t["what"] != "open":
                out[t["uri"]].add(int(t["ts"] // DAY))
        return out

    def _app_names(self) -> set[str]:
        """An app is where something is, never what it is about."""
        return {own_things.plain(a.name) for a in self.hub.apps if getattr(a, "name", "")}

    def _worth(self, r: Any, rows: dict[str, dict[str, Any]], billed: set[str]) -> bool:
        """Whether it is something being worked on: a name that says what, and things of two apps or one gone back to on
        different days. What the person named, pinned or filled by hand always is."""
        if r["named"] or r["pinned"] or loads(r["added"], []):
            return True
        if own_things.names_nothing(r["name"], billed | self._app_names()):
            return False
        words = [w for w in own_things.plain(r["name"]).split() if len(w) > 2]
        if len(words) == 1 and not any((t.get("project") or {}).get("title") == r["name"] for t in rows.values()):      # a word alone names something when it is said inside a sentence: «the …», «a trip to …»
            titles = [str(rows[u].get("title") or "") for u in loads(r["members"], {}) if u in rows]
            if sum(with_article(t, stem(words[0]), own_things.SMALL) for t in titles) < .25 * len(titles):
                return False
        mine = [rows[u] for u in loads(r["members"], {}) if u in rows and not rows[u].get("apart")]
        works = [t for t in mine if own_things.is_work(t, billed)]
        if not works:
            return False
        if self._edited is None:
            self._edited = self._edits(self.attributed(self.clock() - MEMORY_S))
        return len({t["app"] for t in mine if not own_things.is_billed(t, billed)}) >= 2 or any(len(self._edited.get(t["uri"], ())) >= 2 for t in works)

    def _ages(self, now: float) -> Callable[[int], float]:
        """How long ago a day is for the person: the days they were here since, and little of the ones they were not. Two
        weeks away do not cool what they left warm."""
        here = sorted({d for a, b in self.visits(now - MEMORY_S) for d in range(int(a // DAY), int(b // DAY) + 1)})
        today = int(now // DAY)
        return lambda day: sum(1 for d in here if d > day) + .1 * max(0, today - day)

    def _ties(self, now: float) -> Iterable[tuple[str, str, float, str]]:
        """Pairs that go together for a reason of their own: made from each other, linked by hand, open side by side."""
        materials, refs = self.facet("materials"), self.facet("refs")
        if materials is not None:
            for m in materials.rows("SELECT DISTINCT source_uri, result_uri FROM made WHERE source_uri<>'' AND result_uri<>''"):
                yield m["source_uri"], m["result_uri"], 2.2, "made"
        if refs is not None:
            try:
                for e in refs.recent(500):
                    if e.get("rel") != "made_into":
                        yield str(e.get("from_uri") or e.get("from")), str(e.get("to_uri") or e.get("to")), 1.8, "made"
            except Exception:  # noqa: BLE001
                logger.debug("the references did not answer", exc_info=True)
        stays = self.db.query("SELECT uri, start, end FROM stays WHERE end>=? ORDER BY start", (now - MEMORY_S,))
        both_open: dict[tuple[str, str], float] = defaultdict(float)
        running: list[Any] = []
        for s in stays:
            running = [r for r in running if r["end"] > s["start"] + 60][-12:]
            for r in running:
                if r["uri"] != s["uri"] and min(r["end"], s["end"]) - s["start"] > 60:
                    pair = (min(r["uri"], s["uri"]), max(r["uri"], s["uri"]))
                    both_open[pair] = min(1.2, both_open[pair] + .25)
            running.append(s)
        for (a, b), weight in both_open.items():
            yield a, b, weight, "beside"

    @staticmethod
    def _known(r: Any) -> mg.Known:
        return mg.Known(r["id"], r["name"], bool(r["named"]), bool(r["pinned"]), r["closed"] is not None, {u: v[0] for u, v in loads(r["members"], {}).items()},
                        frozenset(loads(r["added"], [])), frozenset(loads(r["removed"], [])))

    def _keep(self, groups: list[mg.Group], now: float) -> None:
        seen = set()
        with self.db.tx():
            for g in groups:
                members = {u: [w, g.why.get(u, "together")] for u, w in list(g.things.items())[:400]}
                if g.id:
                    seen.add(g.id)
                    self.db.execute("UPDATE matters SET name=?, heat=?, last=max(last, ?), members=?, words=? WHERE id=?",
                                    (g.name, g.heat, g.last, dumps(members), dumps(g.words), g.id))
                elif g.heat >= .6 and len(g.things) >= 3 or g.heat >= 3 and len(g.things) >= 2:
                    key = secrets.token_hex(4)
                    seen.add(key)
                    self.db.execute("INSERT INTO matters(id, name, created, heat, last, members, words) VALUES (?,?,?,?,?,?,?)",
                                    (key, g.name, now, g.heat, g.last, dumps(members), dumps(g.words)))
            for r in self.db.query("SELECT id, named, pinned, closed, last FROM matters"):
                if r["id"] not in seen:
                    self.db.execute("UPDATE matters SET heat=0 WHERE id=?", (r["id"],))
                    if not r["named"] and not r["pinned"] and r["closed"] is None and now - r["last"] > 60 * DAY:
                        self.db.execute("DELETE FROM matters WHERE id=?", (r["id"],))

    def _shown(self, r: Any, rows: dict[str, dict[str, Any]], waiting: dict[str, int], top: int = 6) -> dict[str, Any]:
        members = [u for u in loads(r["members"], {}) if u in rows]
        apps = Counter(rows[u]["app"] for u in members)
        due = self.since.due_of(r["id"])
        return {"id": r["id"], "name": r["name"], "named": bool(r["named"]), "pinned": bool(r["pinned"]), "closed": r["closed"], "things": len(members), "last": r["last"] or None,
                "heat": round(r["heat"], 2), "waiting": sum(waiting.get(u, 0) for u in members), "due": due,
                "apps": [{"app": a, "app_name": self.app_name(a), "things": n} for a, n in apps.most_common(8)],
                "top": [self.card(u) for u in members[:top]], "uris": members}

    def _waiting(self) -> dict[str, int]:
        proposals = self.facet("proposals")
        try:
            rows = ready(proposals)
        except Exception:  # noqa: BLE001
            rows = []
        out: dict[str, int] = defaultdict(int)
        for p in rows:
            out[p["uri"]] += int((p.get("counts") or {}).get("pending") or 0)
        return out

    def matters(self, limit: int = LIVE) -> dict[str, Any]:
        """The live matters, warmest first, and the ones closed by hand."""
        kept = self._live
        if kept is not None and kept[0] == limit and time.monotonic() - kept[1] < 10:
            return kept[2]
        out = self._matters(limit)
        self._live = (limit, time.monotonic(), out)
        return out

    def _matters(self, limit: int) -> dict[str, Any]:
        now, rows, waiting = self.clock(), self.things(), self._waiting()
        found = self.db.query("SELECT * FROM matters ORDER BY pinned DESC, heat DESC, last DESC")
        age = self._ages(now)
        live = [r for r in found if r["closed"] is None and (r["pinned"] or age(int(r["last"] // DAY)) < (2 if r["named"] else 1) * ALIVE_DAYS and (r["named"] or r["heat"] >= .4))]
        billed = own_things.issuers(rows.values())
        live = [r for r in live if self._worth(r, rows, billed)]
        return {"ok": True, "matters": [self._shown(r, rows, waiting) for r in live[:max(1, limit)]],
                "more": [{"id": r["id"], "name": r["name"], "last": r["last"]} for r in live[max(1, limit):]],
                "closed": [{"id": r["id"], "name": r["name"], "closed": r["closed"]} for r in found if r["closed"] is not None]}

    def matter(self, key: str) -> dict[str, Any]:
        r = self._matter_row(key)
        if r is None:
            return _no("Ese asunto no existe", "There is no such matter", 404)
        rows, members, added = self.things(), loads(r["members"], {}), set(loads(r["added"], []))
        out = self._shown(r, rows, self._waiting())
        words = {"hand": both("lo pusiste tú", "you put it there"), "project": both("mismo proyecto", "same project"), "together": both("los usas a la vez", "you use them together"),
                 "beside": both("abiertas a la vez", "open side by side"), "made": both("una sale de la otra", "one comes from the other"), "words": both("hablan de lo mismo", "about the same")}
        out["all"] = [{**self.card(u), "updated": rows[u]["updated"], "why": words.get("hand" if u in added else v[1], words["together"])} for u, v in members.items() if u in rows]
        return {"ok": True, "matter": out}

    def _matter_row(self, key: Any) -> Any:
        """A matter by id or by name."""
        text = str(key or "").strip()
        row = self.db.one("SELECT * FROM matters WHERE id=?", (text,))
        if row is None and text:
            row = next((r for r in self.db.query("SELECT * FROM matters ORDER BY closed IS NOT NULL, heat DESC") if mg.fold(r["name"]) == mg.fold(text)), None)
        return row

    def matter_index(self) -> dict[str, str]:
        """Address of a thing -> its matter, live or not (closed ones too: they are still about something)."""
        best: dict[str, tuple[float, str]] = {}
        for r in self.db.query("SELECT id, members FROM matters"):
            for u, v in loads(r["members"], {}).items():
                if u not in best or v[0] > best[u][0]:
                    best[u] = (v[0], r["id"])
        return {u: m for u, (_w, m) in best.items()}

    def vocabulary(self) -> list[tuple[str, dict[str, float]]]:
        out = []
        for r in self.db.query("SELECT id, name, words FROM matters WHERE closed IS NULL"):
            words = loads(r["words"], {})
            for w in mg.terms(r["name"]):
                words[w] = max(1.0, float(words.get(w, 0)))
            out.append((r["id"], words))
        return out

    def of(self, uris: list[str]) -> dict[str, Any]:
        index, names = self.matter_index(), {r["id"]: r["name"] for r in self.db.query("SELECT id, name FROM matters")}
        return {"ok": True, "of": {u: {"id": index[u], "name": names.get(index[u], "")} if u in index else None for u in uris[:500]}}

    def edit(self, args: dict[str, Any]) -> dict[str, Any]:
        """Name, correct, join, pin, close or reopen a matter, or make one (``name`` and ``add`` without ``id``)."""
        now = self.clock()
        add = [u for u in ([args["add"]] if isinstance(args.get("add"), str) else args.get("add") or []) if fm.parse_uri(u)][:500]
        out = [u for u in ([args["remove"]] if isinstance(args.get("remove"), str) else args.get("remove") or []) if fm.parse_uri(u)][:500]
        name = clip(args.get("name"), 80)
        with self._lock:
            before = [dict(r) for r in self.db.query("SELECT * FROM matters")]
            row = self._matter_row(args.get("id")) if args.get("id") else None
            if args.get("id") and row is None:
                return _no("Ese asunto no existe", "There is no such matter", 404)
            if row is None:
                if not name or not add:
                    return _no("Di un nombre y al menos una cosa", "Give a name and at least one thing")
                key = secrets.token_hex(4)
                self.db.execute("INSERT INTO matters(id, name, named, created, heat, last) VALUES (?,?,1,?,1,?)", (key, name, now, now))
                row = self.db.one("SELECT * FROM matters WHERE id=?", (key,))
            key = row["id"]
            if name:
                self.db.execute("UPDATE matters SET name=?, named=1 WHERE id=?", (name, key))
            if args.get("merge"):
                other = self._matter_row(args["merge"])
                if other is None or other["id"] == key:
                    return _no("Di con qué otro asunto se junta", "Say which other matter it joins")
                add += [u for u, v in loads(other["members"], {}).items() if v[0] >= .2 or u in loads(other["added"], [])]
                self.db.execute("DELETE FROM matters WHERE id=?", (other["id"],))
            for uri in add:
                for r in self.db.query("SELECT * FROM matters"):
                    mine = r["id"] == key
                    members, added, removed = loads(r["members"], {}), loads(r["added"], []), loads(r["removed"], [])
                    if mine:
                        members[uri] = [1.0, "hand"]
                        added, removed = [*[u for u in added if u != uri], uri], [u for u in removed if u != uri]
                    elif uri in members or uri in added:
                        members.pop(uri, None)
                        added, removed = [u for u in added if u != uri], [*[u for u in removed if u != uri], uri]
                    else:
                        continue
                    self.db.execute("UPDATE matters SET members=?, added=?, removed=? WHERE id=?", (dumps(members), dumps(added), dumps(removed), r["id"]))
            if out:
                r = self.db.one("SELECT * FROM matters WHERE id=?", (key,))
                members = {u: v for u, v in loads(r["members"], {}).items() if u not in out}
                self.db.execute("UPDATE matters SET members=?, added=?, removed=? WHERE id=?",
                                (dumps(members), dumps([u for u in loads(r["added"], []) if u not in out]), dumps(list(dict.fromkeys([*loads(r["removed"], []), *out]))), key))
            if args.get("close") is not None:
                self.db.execute("UPDATE matters SET closed=? WHERE id=?", (now if args["close"] else None, key))
                if not args["close"]:
                    self.db.execute("UPDATE matters SET last=max(last, ?), heat=max(heat, 1) WHERE id=?", (now, key))
            if args.get("pin") is not None:
                self.db.execute("UPDATE matters SET pinned=? WHERE id=?", (int(bool(args["pin"])), key))
            undo = secrets.token_hex(6)
            self.db.execute("INSERT INTO undo(id, rows, at) VALUES (?,?,?)", (undo, dumps(before), now))
        self._dirty = True
        self._told()
        self._wake.set()
        return {"ok": True, "id": key, "undo": undo, **{k: v for k, v in self.matters().items() if k != "ok"}}

    def undo(self, args: dict[str, Any]) -> dict[str, Any]:
        row = self.db.one("SELECT rows FROM undo WHERE id=?", (str(args.get("undo") or ""),))
        if row is None:
            return _no("Ya no se puede deshacer", "It can no longer be undone", 404)
        with self.db.tx():
            self.db.execute("DELETE FROM matters")
            for r in loads(row["rows"], []):
                self.db.insert("matters", r)
            self.db.execute("DELETE FROM undo WHERE id=?", (args["undo"],))
        self._dirty = True
        self._told()
        return self.matters()

    def _told(self) -> None:
        self._live = None
        self.since.stale()
        self.hub.events.emit("matters.changed", {}, source="hub")

    # -- places --------------------------------------------------------------------------------------------------------------------
    def left(self, body: dict[str, Any], app: str = "") -> dict[str, Any]:
        """An app says that the person left a thing (or is still on it), and how."""
        ref, now = fm.parse_uri(body.get("uri")), self.clock()
        if ref is None:
            return _no("Falta la dirección hoard://", "The hoard:// address is missing")
        uri = ref.uri
        end = seconds_of(body.get("end") or body.get("at"), now)
        start = min(seconds_of(body.get("start") or end, now), end)
        spent = max(0.0, min(float(body.get("spent_s") or 0), end - start + 60, 12 * 3600))
        view = body.get("view")
        if view is not None and len(dumps(view)) > MAX_VIEW:
            view = None
        did = body.get("did") if isinstance(body.get("did"), dict) else {"text": clip(body["did"], 300)} if body.get("did") else {}
        kept = self.db.one("SELECT * FROM places WHERE uri=?", (uri,))
        old = loads(kept["body"], {}) if kept else {}
        title = clip(body.get("title"), 200) or (kept["title"] if kept else "") or self.title_of(uri)
        new = {"view": view if view is not None else old.get("view"), "start": start, "spent": spent, "did": did or {},
               "left": [clip(x.get("text") if isinstance(x, dict) else x, 160) for x in (body.get("left") or [])[:8] if x], "line": clip(body.get("line"), 120)}
        if not did and old.get("did") and old.get("start") == start:                    # the same stay, told again
            new["did"] = old["did"]
        elif not did and old.get("did"):
            new["before"] = {"did": old["did"], "at": kept["at"]}                         # only looked at it: the last work is still the news
        elif not did and old.get("before"):
            new["before"] = old["before"]
        if kept is None or end >= kept["at"]:
            self.db.execute("INSERT INTO places(uri, app, title, at, body) VALUES (?,?,?,?,?) ON CONFLICT(uri) DO UPDATE SET app=excluded.app, title=excluded.title, "
                            "at=excluded.at, body=excluded.body", (uri, app or ref.app, title, end, dumps(new)))
        self.db.execute("INSERT INTO stays(uri, app, title, start, end, spent, did) VALUES (?,?,?,?,?,?,?) ON CONFLICT(uri, start) DO UPDATE SET end=max(end, excluded.end), "
                        "spent=max(spent, excluded.spent), title=excluded.title, did=max(did, excluded.did)", (uri, app or ref.app, title, start, end, spent, int(bool(did))))
        self._dirty = True
        self.present(start)
        self.present(end)
        return {"ok": True, "uri": uri}

    def place(self, uri: Any) -> dict[str, Any]:
        """Where a thing was left: the last thing done, what was still to do, what changed since and what was beside it."""
        ref, now = fm.parse_uri(uri), self.clock()
        if ref is None:
            return _no("Falta la dirección hoard://", "The hoard:// address is missing")
        uri = ref.uri
        kept = self.db.one("SELECT * FROM places WHERE uri=?", (uri,))
        body = loads(kept["body"], {}) if kept else {}
        touches = self.attributed(now - MEMORY_S, uri=uri)
        mine = [t for t in touches if t["who"] == "me"]
        at = max([kept["at"] if kept else 0.0, *(t["ts"] + (t["spent"] if t["what"] == "open" else 0) for t in mine)])
        card, index = self.card(uri), self.matter_index()
        out: dict[str, Any] = {"ok": True, **card, "last": None, "left": [], "since": [], "place": None, "beside": [], "chat": None, "window": None, "matter": None, "days": None}
        if uri in index:
            name = self.db.scalar("SELECT name FROM matters WHERE id=?", (index[uri],))
            out["matter"] = {"id": index[uri], "name": name}
        if at:
            out["days"] = round((now - at) / DAY, 2)
            out["last"] = {"at": at, "by": "me", **self._did(body, mine, at)}
            out["place"] = {"view": body.get("view"), "line": body.get("line") or ""} if body.get("view") is not None or body.get("line") else None
            out["since"] = self._since(touches, at)
            out["beside"], out["chat"] = self._beside(uri, body.get("start") or at, at)
        for p in self._pending(uri):
            out["left"].append(p)
        out["left"] += [{"text": both(x, x), "kind": "own"} for x in body.get("left") or []]
        due = self.since.due_for(uri, card["title"])
        if due:
            out["left"].insert(0, due)
        screens = self.facet("screens")
        if screens is not None and callable(getattr(screens, "window_of", None)):
            try:
                out["window"] = screens.window_of(uri)
            except Exception:  # noqa: BLE001
                logger.debug("the screens did not answer", exc_info=True)
        return out

    @staticmethod
    def _did(body: dict[str, Any], mine: list[dict[str, Any]], at: float) -> dict[str, Any]:
        did, when, idle = body.get("did") or {}, None, False
        if not did and body.get("before"):
            did, when = body["before"]["did"], body["before"]["at"]
        where = clip(did.get("where"), 80)
        inside = both(f" en «{where}»", f" in “{where}”") if where else both("", "")
        quote = clip(did.get("quote"), 220)
        if did.get("text"):
            text = did["text"] if isinstance(did["text"], dict) else both(clip(did["text"], 300), clip(did["text"], 300))
        elif isinstance(did.get("words"), (int, float)) and abs(did["words"]) >= 1:
            n = int(abs(did["words"]))
            text = both(f"Escribiste {n} {'palabra' if n == 1 else 'palabras'}{inside['es']}", f"You wrote {n} {'word' if n == 1 else 'words'}{inside['en']}") if did["words"] > 0 else \
                both(f"Quitaste {n} {'palabra' if n == 1 else 'palabras'}{inside['es']}", f"You took out {n} {'word' if n == 1 else 'words'}{inside['en']}")
        elif did:
            text = both(f"Retocaste el texto{inside['es']}", f"You touched up the text{inside['en']}")
        else:
            edits = [t for t in mine if t["what"] != "open"]
            if edits and at - edits[-1]["ts"] < DAY:
                text = both("La creaste", "You made it") if edits[-1]["what"] == "made" else both("La cambiaste", "You changed it")
            else:
                idle = True                                                    # only looked at: whoever says it can say just when
                spent = next((t["spent"] for t in reversed(mine) if t["what"] == "open"), 0)
                text = both(f"La tuviste abierta {max(1, round(spent / 60))} min", f"You had it open {max(1, round(spent / 60))} min") if spent >= 60 else both("La abriste", "You opened it")
        return {"text": text, "quote": quote, **({"worked_at": when} if when else {}), **({"idle": True} if idle else {})}

    def _since(self, touches: list[dict[str, Any]], at: float) -> list[dict[str, Any]]:
        runs: dict[Any, dict[str, Any]] = {}
        for t in touches:
            if t["who"] == "me" or t["ts"] <= at + 1:
                continue
            key = t["session"] or t["name"] or t["who"]
            run = runs.setdefault(key, {"at": t["ts"], "by": agent_name(t["name"]) if t["who"] == "agent" else "", "n": 0, "notes": []})
            run["at"], run["n"] = t["ts"], run["n"] + 1
            if t["note"] and t["note"] not in run["notes"]:
                run["notes"].append(t["note"])
        out = []
        for r in sorted(runs.values(), key=lambda r: -r["at"])[:5]:
            times = both(f"{r['n']} cambios" if r["n"] > 1 else "1 cambio", f"{r['n']} changes" if r["n"] > 1 else "1 change")
            why = clip("; ".join(r["notes"][:2]), 200)
            out.append({"at": r["at"], "by": r["by"], "text": {k: v + (f": {why}" if why else "") for k, v in times.items()}})
        return out

    def _beside(self, uri: str, start: float, end: float) -> tuple[list[dict[str, Any]], Optional[dict[str, Any]]]:
        """What was open or used at the same time as the last stay on ``uri``, and the conversation of that moment."""
        near: dict[str, float] = defaultdict(float)
        for s in self.db.query("SELECT * FROM stays WHERE uri<>? AND end>=? AND start<=?", (uri, start - 1800, end + 1800)):
            together = min(s["end"], end) - max(s["start"], start)
            near[s["uri"]] += 1 + max(0.0, together) / 60 + min(20.0, s["spent"] / 60)
        for t in self.attributed(start - 1800, end + 1800):
            if t["who"] == "me" and t["uri"] != uri and t["what"] != "open":
                near[t["uri"]] += 1.5
        chat, beside = None, []
        for u in sorted(near, key=lambda u: -near[u]):
            ref = fm.parse_uri(u)
            if ref and ref.app == "faustus" and ref.kind in ("chat", "session", "conversation"):
                chat = chat or {"uri": u, "id": ref.id, "title": self.title_of(u), "at": self.db.scalar("SELECT max(end) FROM stays WHERE uri=?", (u,))}
            elif len(beside) < 3 and (self.thing(u) or self.db.one("SELECT 1 FROM places WHERE uri=?", (u,))):
                beside.append(self.card(u))
        return beside, chat

    def _pending(self, uri: str) -> list[dict[str, Any]]:
        n, out = self._waiting().get(uri, 0), []
        if n:
            out.append({"text": both(f"{n} cambios propuestos por decidir" if n > 1 else "1 cambio propuesto por decidir",
                                     f"{n} proposed changes to decide" if n > 1 else "1 proposed change to decide"), "kind": "proposal", "uri": uri})
        return out

    def recent(self, limit: int = 12) -> dict[str, Any]:
        """The last things left, each with a sentence."""
        out, materials = [], self.facet("materials")
        listed = {r["app"] for r in materials.rows("SELECT DISTINCT app FROM things")} if materials is not None else set()
        for r in self.db.query("SELECT * FROM places ORDER BY at DESC LIMIT 60"):
            ref = fm.parse_uri(r["uri"])
            if ref is None or ref.app == "faustus" and ref.kind != "document" or ref.app in listed and not self.thing(r["uri"]):       # a thing that is gone
                continue
            body = loads(r["body"], {})
            out.append({**self.card(r["uri"]), "at": r["at"], "last": self._did(body, [], r["at"]) if body.get("did") or body.get("before") else None, "left": body.get("left") or []})
            if len(out) >= max(1, min(50, int(limit or 12))):
                break
        return {"ok": True, "places": out}

    def open(self, args: dict[str, Any]) -> dict[str, Any]:
        """Open a thing as it was left: what was beside it and its conversation too, the thing itself on top."""
        found = self.place(args.get("uri"))
        if not found.get("ok"):
            return found
        opener, screens = self.facet("open_uri"), self.facet("screens")
        if opener is None:
            return _no("El Hub no puede abrir cosas ahora", "The Hub cannot open things now", 503)
        wanted = [*(b["uri"] for b in found["beside"] if args.get("beside", True)), *([found["chat"]["uri"]] if found["chat"] and args.get("chat", True) else []), found["uri"]]
        if args.get("only"):
            wanted = [u for u in wanted if u in args["only"]]
        mode = args["mode"] if args.get("mode") in ("browser", "page") else "window"
        if mode == "page":                                       # one page to go to: the thing itself, or the last of what was asked
            wanted = wanted[-1:]
        done, res = [], {}
        for uri in wanted:
            res = opener.open(uri, start=True, mode=mode)
            if res.get("ok") and screens is not None and callable(getattr(screens, "restore_window", None)):
                try:
                    screens.restore_window(uri)
                except Exception:  # noqa: BLE001
                    logger.debug("a window stayed where its app put it", exc_info=True)
            done.append({"uri": uri, "ok": bool(res.get("ok")), "url": res.get("url"), **({} if res.get("ok") else {"error": res.get("note") or res.get("error") or res.get("reason")})})
        self.present()
        goes = {"mode": "url", **{k: res.get(k) for k in ("url", "app", "app_name")}} if res.get("ok") and res.get("mode") in ("page", "url") else {}
        return {"ok": done[-1]["ok"] if done else False, "opened": done, **goes}

    # -- routes ----------------------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        root = next((r for r in ("/api/matters", "/api/places", "/api/comeback") if req.path == r or req.path.startswith(r + "/")), None)
        if root is None:
            return None
        if denied := deny_anonymous(req):
            return denied
        rest = req.path[len(root):]
        if root == "/api/matters":
            return {"": lambda: self.matters(req.q_int("limit", LIVE)), "/one": lambda: self.matter(str(req.q("id") or "")),
                    "/of": lambda: self.of(list(req.query.get("uri") or []))}.get(rest, lambda: None)()
        if root == "/api/places":
            return self.recent(req.q_int("limit", 12)) if rest == "/recent" else self.place(req.q("uri")) if rest == "" else None
        if rest == "":
            return self.since.view(req.q("since"), fresh=req.q_bool("fresh"))
        return None

    def post(self, req: Request) -> Optional[Any]:
        handler = {"/api/matters/edit": self.edit, "/api/matters/undo": self.undo, "/api/places/open": self.open, "/api/comeback/settle": self.since.settle,
                   "/api/comeback/close": self.since.finish, "/api/comeback/here": self._here}.get(req.path)
        if handler is None and req.path != "/api/places":
            return None
        if denied := deny_anonymous(req):
            return denied
        if req.path == "/api/places":
            caller = str(req.caller() or "")
            return self.left(req.body or {}, "" if caller in ("ui", "hub") else caller)
        return handler(req.body or {})

    def _here(self, _body: dict[str, Any]) -> dict[str, Any]:
        self.present()
        return {"ok": True, "away": self.since.open_away() is not None}

    # -- tools -----------------------------------------------------------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text, flag, uris = {"type": "string"}, {"type": "boolean"}, {"type": "array", "items": {"type": "string"}}

        def tool(name: str, description: str, props: dict[str, Any], required: tuple[str, ...] = (), read: bool = False) -> dict[str, Any]:
            return {"name": name, "description": description, "inputSchema": {"type": "object", "properties": props, "required": list(required), "additionalProperties": False},
                    "annotations": {"readOnlyHint": read}}
        return [
            tool("hub_comeback", "What happened since the person left, by matter / desde que te fuiste, ponme al día.\nWhat waits for a decision and expires first, what arrived, what was done by "
                 "itself, what failed and is fixed. since: epoch, ISO, «3d», «ayer», «el viernes»; without it, since they were last here. format=text for something to read out. Settle lines with "
                 "hub_comeback_settle. Keywords: ponme al día, qué ha pasado, novedades, catch up, vuelta de vacaciones.",
                 {"since": text, "format": {"type": "string", "enum": ["json", "text"]}, "lang": {"type": "string", "enum": ["es", "en"]}}, read=True),
            tool("hub_comeback_settle", "Settle lines of hub_comeback where they live / resolver.\naction: keep or discard (proposals, night pieces, what an agent did), done, snooze (until: evening, "
                 "tomorrow, week, +3h), seen, retry, undo. ids: the lines' ids; or matter with seen for all that only informs. close=true ends the catching up.",
                 {"ids": uris, "matter": text, "action": {"type": "string", "enum": ["keep", "discard", "done", "snooze", "seen", "retry", "undo"]}, "until": text, "close": flag}),
            tool("hub_matters", "What the person is busy with now: four or five matters worked out from what they use together, with their things from every app / en qué anda, asuntos vivos.\n"
                 "id or name for one with all its things and why each is there; uris to know which matter each thing belongs to. Keywords: asunto, proyecto, en qué estoy, working on.",
                 {"id": text, "uris": uris}, read=True),
            tool("hub_matter_edit", "Correct a matter: name it, add or remove things, merge another into it, pin, close or reopen (close=false); without id, make one with name and add. "
                 "Answers with undo / corregir, juntar, nombrar o cerrar un asunto.", {"id": text, "name": text, "add": uris, "remove": uris, "merge": text, "close": flag, "pin": flag, "undo": text}),
            tool("hub_resume", "Where the person left a thing: the last thing they did, what was still to do, what others changed since, what was open beside it and the conversation / por dónde iba con.\n"
                 "Without uri, the last things left. Keywords: por dónde iba, retomar, seguir, where was I.", {"uri": text, "limit": {"type": "integer"}}, read=True),
            tool("hub_resume_open", "Open a thing as it was left, with what was beside it and its conversation / abrirlo todo como estaba.", {"uri": text, "beside": flag, "chat": flag}, ("uri",)),
        ]

    def handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        def matters(a: dict[str, Any]) -> Any:
            if a.get("uris"):
                return self.of(a["uris"])
            if a.get("id"):
                found = self.matter(a["id"])
                if found.get("ok"):
                    found["matter"].pop("uris", None)
                return found
            res = self.matters()
            return {**res, "matters": [{k: v for k, v in m.items() if k != "uris"} for m in res["matters"]]}

        def settle(a: dict[str, Any]) -> Any:
            out = self.since.settle(a) if a.get("action") else {"ok": True}
            return {**out, "closed": self.since.finish({}).get("ok")} if a.get("close") and out.get("ok") else out
        return {"hub_comeback": lambda a: self.since.tool(a), "hub_comeback_settle": settle, "hub_matters": matters,
                "hub_matter_edit": lambda a: self.undo(a) if a.get("undo") else self.edit(a),
                "hub_resume": lambda a: self.place(a["uri"]) if a.get("uri") else self.recent(a.get("limit") or 12), "hub_resume_open": self.open}


def agent_name(name: Any) -> str:
    text = str(name or "").strip()
    return {"faustus": "Faustus", "hub": "Hub", "claude": "Claude", "codex": "Codex", "": ""}.get(text.lower(), text[:1].upper() + text[1:])
