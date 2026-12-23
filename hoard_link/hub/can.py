"""What can I do? From an intention, from a thing, and what is new (facet ``can``).

* ``GET /api/can?q=quiero imprimir el mapa de mi novela`` the ways to do it, best first, with the person's own things
  already in them (:mod:`can_plans`); ``&uri=`` fixes the thing;
* ``GET /api/can?uri=hoard://…`` everything that can be done with that thing, grouped by what one gets;
* ``POST /api/can/start {id, uri?, into?, args?, text?, trial?}`` starts one; with ``trial`` its result waits for
  ``POST /api/can/settle {id, keep}`` and discarding it leaves nothing behind (:mod:`can_trial`);
* ``POST /api/can/say {text, selected?, rows?}`` what a sentence said out loud asks for, step by step (:mod:`can_say`);
* ``GET /api/can/news``, ``POST /api/can/news/seen {ids}`` what can be done today and could not yesterday (:mod:`can_news`);
* ``GET /api/can/all?goal=&q=`` everything there is, to look through.

It all comes from what is declared: the materials every app takes and gives, the tools of its catalogue (kept on disk, so
an app that is stopped still counts), the modes of the Hub, the procedures Faustus has compiled, and whatever another
facet offers through ``can_do() -> [{id, does, words?, act?, …}]`` and ``can_start(id, args)``. No model is called.

State: ``<data>/can.db``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from typing import Any, Iterable, Optional
from urllib.parse import quote, urlencode

from .. import fam_materials as fm
from . import desktop, dojo, order_words, ui_session
from .can_plans import GOAL_NAMES, GOALS, Ability, Asked, Catalogue, Plan, add_words, goal_of, is_a, read, roots_of, tells_itself, through_a_picture
from .can_meaning import Meaning
from .can_news import News, as_abilities
from .can_say import DECISIONS, Around, Waits, understand
from .can_things import rank
from .can_trial import Trials
from .core import hosted_module
from .facets import Facet, Request, deny_anonymous
from .find_words import low
from .say_words import Item, Names

logger = logging.getLogger("hoard_hub.can")

TOOLS_S = 1800.0          # how often the catalogue of a running app is read again
STATE_S = 20.0            # how long the ways out of a thing hold before looking at which apps run
WHOLE = 4000              # up to here every thing is weighed; beyond, only those that share a word
START_S = 8.0
MAX_Q = 600
MODE_WORDS = "modo mode ponerme concentrarme empezar trabajar rato start focus work"


def _short(name: Any) -> str:
    return re.sub(r"['’]s Hoard$|\s+Hoard$", "", str(name or ""))


CHOSEN = 0.12               # what is chosen goes before what a sentence might name


class CanFacet(Facet):
    id = "can"
    ui_scripts = ("page_tabs.js",)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(os.path.join(hub.config.data_dir, "can.db"), check_same_thread=False)
        self._db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS tools (app TEXT PRIMARY KEY, body TEXT NOT NULL, seen REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS kept (key TEXT PRIMARY KEY, body TEXT NOT NULL, seen REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS after_saying (words TEXT NOT NULL, about TEXT NOT NULL, key TEXT NOT NULL, at REAL NOT NULL, said TEXT NOT NULL, times INTEGER NOT NULL, PRIMARY KEY(words, about));
        """)
        self._db.commit()
        self._built: tuple[Any, ...] = ()
        self._cat: Optional[Catalogue] = None
        self._state: tuple[float, frozenset[str]] = (0.0, frozenset())
        self._tools_rev = 0
        self._names: tuple[Any, Optional[Names]] = (None, None)
        self._closing = threading.Event()
        self.trials, self.news = Trials(self), News(self)
        self.meaning = Meaning(self._rows, self._write, self._closing, self._embed)

    # -- life ---------------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        threading.Thread(target=self._loop, name="can", daemon=True).start()

    def close(self) -> None:
        self._closing.set()
        with self._lock:
            try:
                self._db.close()
            except sqlite3.Error:
                pass

    def _rows(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _write(self, sql: str, args: tuple = ()) -> None:
        with self._lock:
            self._db.execute(sql, args)
            self._db.commit()

    def _loop(self) -> None:
        if self._closing.wait(START_S):
            return
        while True:
            try:
                self.read_tools()
                self.read_procedures()
                self.news.compare(self.catalogue())
                self.meaning.fill(self.catalogue().order)
            except Exception:  # noqa: BLE001 - what is kept goes on answering
                if not self._closing.is_set():
                    logger.exception("could not read what the apps can do")
            if self._closing.wait(120.0):
                return

    def _embed(self, texts: list[str], kind: str) -> dict[str, Any]:
        find = self.hub.facet("find")
        return find.embed(texts, kind) if find is not None else {"ok": False}

    @property
    def materials(self) -> Any:
        return self.hub.facet("materials")

    # -- what the apps say ---------------------------------------------------------------------------------------------------
    def read_tools(self, *, now: bool = False) -> list[str]:
        """Keep the catalogue of every running app that has not been read lately. Nothing is started for it."""
        seen, out = {app: when for app, when in self._rows("SELECT app, seen FROM tools")}, []
        for app in list(self.hub.apps):
            if self._closing.is_set():
                break
            if not app.agent_contract or (not now and time.time() - seen.get(app.id, 0.0) < TOOLS_S) or not self.materials.status(app.id)["running"]:
                continue
            try:
                answer = self.hub.app_tools(app.id)
            except Exception:  # noqa: BLE001
                continue
            rows = [{"name": t["name"], "description": str(t.get("description") or "")[:900], "annotations": {"readOnlyHint": (t.get("annotations") or {}).get("readOnlyHint") is True},
                     "required": [a for a in (t.get("inputSchema") or {}).get("required") or [] if isinstance(a, str)][:12]}
                    for t in answer.get("tools") or [] if isinstance(t, dict) and t.get("name") and not t.get("x-common")] if answer.get("ok") else []
            if rows:
                self.keep_tools(app.id, rows)
                out.append(app.id)
        return out

    def keep_tools(self, app: str, rows: list[dict[str, Any]]) -> None:
        body = json.dumps(rows, ensure_ascii=False, sort_keys=True)
        old = self._rows("SELECT body FROM tools WHERE app=?", (app,))
        self._write("INSERT OR REPLACE INTO tools(app, body, seen) VALUES(?,?,?)", (app, body, time.time()))
        if not old or old[0][0] != body:
            self._tools_rev += 1

    def tools_of(self, app: str) -> list[dict[str, Any]]:
        """The kept catalogue of an app, running or not; read now when it runs and there is none."""
        rows = self._rows("SELECT body FROM tools WHERE app=?", (app,))
        if not rows and self.materials.status(app)["running"]:
            answer = self.hub.app_tools(app)
            return [{**t, "required": (t.get("inputSchema") or {}).get("required") or []} for t in answer.get("tools") or [] if isinstance(t, dict)] if answer.get("ok") else []
        return json.loads(rows[0][0]) if rows else []

    def read_procedures(self) -> None:
        """The procedures Faustus runs without a model, kept for when it is off."""
        rows = self._faustus("GET", "/api/procedures", timeout=6).get("procedures")
        if isinstance(rows, list):
            self._keep("procedures", [{k: p.get(k) for k in ("id", "name", "intent", "phrases", "params")} for p in rows if isinstance(p, dict) and p.get("status") in (None, "active")])

    def _faustus(self, method: str, path: str, body: Any = None, timeout: float = 30.0) -> dict[str, Any]:
        """One request to Faustus with the Hub's token."""
        base = dojo._url(self.hub)
        if not base:
            return {"ok": False, "status": 503, "code": "faustus_unavailable", "error": "Faustus no contesta ahora / Faustus does not answer now"}
        request = urllib.request.Request(base + path, method=method, data=json.dumps(body or {}).encode() if method == "POST" else None, headers={
            "Authorization": "Bearer " + self.hub.token, "Accept": "application/json", "Content-Type": "application/json"})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({}), dojo._NoRedirect()).open(request, timeout=timeout) as answer:
                data = json.loads(answer.read() or b"{}")
            return data if isinstance(data, dict) else {"ok": True, "procedures": data}
        except urllib.error.HTTPError as exc:
            with exc:
                return {"ok": False, "status": exc.code, "error": f"HTTP {exc.code}"}
        except (OSError, ValueError):
            return {"ok": False, "status": 503, "code": "faustus_unavailable", "error": "Faustus no contesta ahora / Faustus does not answer now"}

    def _keep(self, key: str, value: Any) -> None:
        body = json.dumps(value, ensure_ascii=False, sort_keys=True)
        if self._kept_body(key) != body:
            self._write("INSERT OR REPLACE INTO kept(key, body, seen) VALUES(?,?,?)", (key, body, time.time()))
            self._tools_rev += 1

    def _kept_body(self, key: str) -> str:
        rows = self._rows("SELECT body FROM kept WHERE key=?", (key,))
        return rows[0][0] if rows else ""

    def _more(self) -> list[Ability]:
        """What can be done besides materials and tools: modes, procedures and what other facets offer."""
        out: list[Ability] = []

        def put(key: str, app: str, source: str, does: dict[str, str], words: str, **extra: Any) -> None:
            bag: dict[str, float] = {}
            add_words(bag, words, 0.8)
            add_words(bag, " ".join(does.values()), 1.0)
            out.append(Ability(key, app, does, source, extra.pop("goal", "") or goal_of(does.get("es", ""), ""), words=bag, extra=extra))
        modes = self.hub.facet("modes")
        for mode in (modes.list() if modes is not None and hasattr(modes, "list") else []):
            name = mode.get("name") if isinstance(mode.get("name"), dict) else {"es": str(mode.get("name") or mode.get("id")), "en": str(mode.get("name") or mode.get("id"))}
            put(f"mode:{mode['id']}", "hub", "mode", {"es": f"Entra en el modo {name.get('es')}", "en": f"Goes into {name.get('en')} mode"}, MODE_WORDS, mode=mode["id"], goal="write")
        for p in json.loads(self._kept_body("procedures") or "[]"):
            name = str(p.get("name") or p.get("id"))
            put(f"procedure:{p.get('id')}", "faustus", "procedure", {"es": name, "en": name}, " ".join([str(p.get("intent") or ""), *map(str, p.get("phrases") or [])]), procedure=p)
        for facet in list(getattr(self.hub, "facets", None) or []):
            offered = getattr(facet, "can_do", None)
            if facet is self or not callable(offered):
                continue
            try:
                for row in offered() or []:
                    put(f"{facet.id}:{row['id']}", str(row.get("app") or "hub"), "facet", dict(row["does"]), str(row.get("words") or ""), facet=facet.id, row=row, goal=str(row.get("goal") or ""))
            except Exception:  # noqa: BLE001 - one that fails does not take the rest with it
                logger.exception("could not read what %s offers", facet.id)
        return out + as_abilities(self.news._notes(), self.materials.registry().names)

    def catalogue(self) -> Catalogue:
        """The catalogue of now, built again only when something it comes from has changed."""
        reg, more = self.materials.registry(), self._more()
        built = (reg, self._tools_rev, tuple((a.key, a.does.get("es")) for a in more))
        with self._lock:
            if self._cat is None or self._built != built:
                old = {a.id for a in self.hub.apps if "compatibility" in os.path.normpath(str(a.folder or "")).split(os.sep)}      # the names an app had before answer with its own tools
                tools = {app: json.loads(body) for app, body in self._db.execute("SELECT app, body FROM tools").fetchall() if app in reg.names and app not in old}
                self._cat = Catalogue(reg, tools, more, {a.id: " ".join([a.purpose, *a.capabilities]) for a in self.hub.apps})
                self._built = built
            now = time.monotonic()
            if now - self._state[0] > STATE_S:
                up = frozenset(a for a in reg.names if self.materials.status(a)["running"])
                if up != self._state[1]:
                    self._cat.forget_routes()
                self._state = (now, up)
            return self._cat

    # -- the person's things ---------------------------------------------------------------------------------------------------
    @staticmethod
    def _slim(row: dict[str, Any]) -> dict[str, Any]:
        return {**{k: row[k] for k in ("uri", "app", "kind", "type", "title", "summary", "updated")}, "formats": json.loads(row["formats"]),
                "project": {"uri": row["project_uri"], "title": row["project_title"]} if row["project_title"] else None}

    _SELECT = "SELECT uri, app, kind, type, title, summary, updated, formats, project_uri, project_title FROM things"

    def named(self, cat: Catalogue, asked: Asked) -> list[dict[str, Any]]:
        """The things the text may be about, best first: what the search of the family finds, and what shares a word."""
        known = list(cat.reg.names) or [""]
        among = f"app IN ({','.join('?' * len(known))})"
        total = self.materials.rows(f"SELECT count(*) AS n FROM things WHERE {among}", tuple(known))[0]["n"]
        if total <= WHOLE:
            rows = self.materials.rows(f"{self._SELECT} WHERE {among} ORDER BY updated DESC", tuple(known))
        else:
            found: dict[str, dict[str, Any]] = {}
            for _, many in asked.terms[:8]:
                for root in sorted(many, key=lambda r: -many[r])[:4]:
                    if len(root) > 2:
                        for row in self.materials.rows(f"{self._SELECT} WHERE {among} AND folded LIKE ? ORDER BY updated DESC LIMIT 80", (*known, f"%{root}%")):
                            found[row["uri"]] = row
            for (app, kind), thing in cat.reg.kinds.items():
                bag: dict[str, float] = {}
                add_words(bag, " ".join(thing["label"].values()), 1.0)
                if any(root in bag for _, many in asked.terms for root in many):
                    for row in self.materials.rows(f"{self._SELECT} WHERE app=? AND kind=? ORDER BY updated DESC LIMIT 12", (app, kind)):
                        found[row["uri"]] = row
            rows = sorted(found.values(), key=lambda r: r["updated"], reverse=True)
        listed = [self._slim(r) for r in rows]
        find = self.hub.facet("find")
        if find is not None:
            have = {r["uri"] for r in listed}
            try:
                hits = find.find(asked.text, limit=12).get("things") or []
            except Exception:  # noqa: BLE001 - the words still find what shares them
                hits = []
            listed += [{**{k: h.get(k) for k in ("uri", "app", "kind", "type", "title", "summary", "updated", "project")}, "formats": h.get("formats") or []} for h in hits
                       if h.get("uri") not in have and h.get("app") in cat.reg.names]
        return rank(cat, asked, listed)

    def latest(self, wants: Iterable[str], limit: int) -> list[dict[str, Any]]:
        where, args = [], []
        for want in dict.fromkeys(wants):
            app, slash, kind = want.partition("/")
            if slash:
                where.append("(app=? AND kind=?)")
                args += [app, kind]
            else:
                where.append("(type=? OR type LIKE ?)")
                args += [want, want + "/%"]
        if not where:
            return []
        return [self._slim(r) for r in self.materials.rows(f"{self._SELECT} WHERE {' OR '.join(where)} ORDER BY updated DESC LIMIT ?", (*args, limit))]

    def used(self, cat: Catalogue) -> dict[str, int]:
        """How many times each thing has been done, from what the conversions left written."""
        out: dict[str, int] = {}
        for row in self.materials.rows("SELECT route, into_uri, count(*) AS n FROM made WHERE whole=1 AND route<>'' GROUP BY route, into_uri<>''"):
            parts = [p for p in row["route"].split(">") if ":" in p]
            if parts:
                spot = fm.parse_uri(row["into_uri"]) if row["into_uri"] else None
                key = re.sub(r"#\d+$", "", parts[-1]) + (f"@{spot.kind}" if spot else "")
                out[key] = out.get(key, 0) + int(row["n"])
        return out

    # -- answers -------------------------------------------------------------------------------------------------------------------
    def card(self, cat: Catalogue, row: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        return {"uri": row["uri"], "title": row["title"], "type": row["type"], "kind": row["kind"], "app": row["app"], "app_name": cat.reg.names.get(row["app"], row["app"]),
                "summary": row.get("summary") or "", "updated": row.get("updated") or None}

    def shown(self, cat: Catalogue, plan: Plan, text: str = "", used: Optional[dict[str, int]] = None) -> dict[str, Any]:
        """A plan as the answers show it."""
        ability = plan.ability
        out: dict[str, Any] = {
            "id": ability.key, "key": ability.key, "does": ability.does, "goal": ability.goal, "with": self.card(cat, plan.thing), "others": [self.card(cat, t) for t in plan.others],
            "into": self.card(cat, plan.into), "guessed": plan.guessed, "apps": [], "gives": None, "gives_label": None, "time": "seconds", "needs": [], "starts": [], "asks": [],
            "safety": "safe", "sure": plan.sure, "missed": list(plan.missed), "used": (used or {}).get(re.sub(r"~\d+$", "", ability.key), 0), "score": round(max(0.0, min(1.0, plan.score)), 2)}
        if plan.route is not None:
            seen = cat.reg.describe(plan.route, self.materials.status)
            out.update(id="route:" + plan.route.id, act="convert", gives=seen["to"], gives_label=seen["to_label"], time=seen["time"], needs=seen["needs"], starts=seen["starts"], asks=seen["asks"],
                       apps=[{"id": a, "name": cat.reg.names.get(a, a)} for a in dict.fromkeys(s["app"] for s in seen["steps"])], steps=[s["does"] for s in seen["steps"]],
                       trial=self.trials.possible(plan.route))
            if plan.loose:
                out["loose"] = plan.loose
            if out["asks"] and any(a["required"] for a in out["asks"]):
                out["safety"] = "asks"
            if any(s.entry["outside"] for s in plan.route.steps):
                out["safety"] = "outside"
            if seen.get("blocked"):
                out["blocked"] = seen["blocked"]
        elif ability.source == "mode":
            out.update(act="mode", mode=ability.extra["mode"], apps=[{"id": "hub", "name": "Hub"}])
        elif ability.source == "procedure":
            p = ability.extra["procedure"]
            out.update(act="procedure", apps=[{"id": "faustus", "name": "Faustus"}], time="seconds",
                       asks=[{"arg": q["name"], "label": {"es": q.get("description") or q["name"], "en": q.get("description") or q["name"]}, "required": bool(q.get("required")), "app": "faustus"}
                             for q in p.get("params") or [] if isinstance(q, dict) and q.get("name")])
        elif ability.source == "facet":
            out.update(act=str(ability.extra["row"].get("act") or "facet"), apps=[{"id": ability.app, "name": cat.reg.names.get(ability.app, "Hub")}],
                       **{k: v for k, v in ability.extra["row"].items() if k in ("url", "asks", "time", "text", "safety")})
        elif ability.source == "place":
            lead = self.news.leads(cat, ability.extra["note"], [t for t in (plan.thing, *plan.others) if t], text) or {"act": "ask", "text": ability.does}
            out.update({k: v for k, v in lead.items() if k != "key"}, apps=[{"id": ability.app, "name": cat.reg.names.get(ability.app, ability.app.title())}])
            if out["act"] == "ask":
                out.update(text=text or out["text"], needs=["model"])
        else:                                                         # a tool of an app: Faustus does it, or the person in the app
            if text and ability.does["es"] == ability.does["en"]:     # written for a model: what he said says it better
                out["does"] = {"es": text[:1].upper() + text[1:], "en": text[:1].upper() + text[1:]}
            out.update(act="ask", tool=ability.tool, text=text or ability.does["es"], apps=[{"id": ability.app, "name": cat.reg.names.get(ability.app, ability.app)}],
                       safety="safe" if ability.reads else "asks", needs=["model"])
            if ability.source == "material":                          # known how, with nothing of his to do it with
                entry = ability.entry or {}
                out["wants"] = [fm.label_of(t) for t in dict.fromkeys(fm.split_type(t)[0] for t in entry.get("types") or [])]
        return out

    def plans(self, text: str, *, uri: str = "", limit: int = 6, near: Optional[dict[str, float]] = None) -> dict[str, Any]:
        """The ways to do what ``text`` says. For the routes, the palette, the voice, and any facet that has a sentence."""
        started = time.perf_counter()
        cat, asked = self.catalogue(), read(str(text or "")[:MAX_Q], date.today())
        things, fixed = [], False
        if uri:
            row = self.materials.look(uri)
            if row is None:
                return {"ok": False, "status": 404, "error": "that thing is not known"}
            things, fixed = [self._slim(row)], True
        elif asked.terms:
            things = self.named(cat, asked)
        used, chosen = self.used(cat), self._chosen(asked, things)
        search = lambda hint: cat.plan(asked, things, status=self.materials.status, trust=self.materials.trust(), used=used, near=hint, chosen=chosen, latest=self.latest, limit=max(1, min(30, limit)), fixed=fixed)    # noqa: E731
        found = search(near)
        if near is None and not (found and found[0].sure) and (hint := self.meaning.near(asked.text)):
            found = search(hint)                                      # its words were not enough: what it means
        if uri and asked.terms:                                       # something is chosen, and the sentence may name another: «haz unas diapositivas con el capítulo 1» in front of an invoice
            named = [t for t in self.named(cat, asked) if t["uri"] != uri]
            free = cat.plan(asked, named, status=self.materials.status, trust=self.materials.trust(), used=used, chosen=self._chosen(asked, named), latest=self.latest, limit=limit) if named else []
            both: dict[str, tuple[float, Plan]] = {}
            for much, plan in [(p.score + CHOSEN, p) for p in found] + [(p.score, p) for p in free if p.sure and p.thing and not p.guessed]:
                if plan.ability.key not in both or much > both[plan.ability.key][0]:
                    both[plan.ability.key] = (much, plan)
            found = [p for _, p in sorted(both.values(), key=lambda b: -b[0])]
            things = things + named[:4]
        shown = [self.shown(cat, p, asked.text, used) for p in found]
        first = [p for p in (self._several(cat, asked.text, uri),) if p] or self._heard(cat, asked.text, uri, used)
        shown = [p for p in shown if p["key"] not in {f["key"] for f in first} and not (cat.abilities[p["key"]].extra.get("row") or {}).get("heard")]
        return {"ok": True, "q": asked.text, "plans": first + shown[:max(0, limit - len(first))], "named": [self.card(cat, t) for t in things[:5]],
                "took_ms": round((time.perf_counter() - started) * 1000, 1)}

    def _heard(self, cat: Catalogue, text: str, uri: str, used: dict[str, int]) -> list[dict[str, Any]]:
        """What a facet understands by itself in a sentence (``can_hear(text) -> {id: args}``): nothing is left to ask, so it goes first.
        With ``uri`` in the args, it is about that thing."""
        out = []
        for facet in list(getattr(self.hub, "facets", None) or []):
            hear = getattr(facet, "can_hear", None)
            if facet is self or not callable(hear):
                continue
            for id_, args in (hear(text) or {}).items():
                ability = cat.abilities.get(f"{facet.id}:{id_}")
                if ability is None:
                    continue
                plan = self.shown(cat, Plan(ability, 1.0, 1.0), text, used)
                about = str(args.get("uri") or uri or "")
                row, args = self.materials.look(about) if about else None, {k: v for k, v in args.items() if k != "uri"}
                out.append({**plan, "with": self.card(cat, self._slim(row)) if row else None, "args": args, "asks": [a for a in plan["asks"] if a.get("arg") not in args], "sure": True})
        return out

    @staticmethod
    def _asked_for(asked: Any, things: list[dict[str, Any]]) -> tuple[list[str], str]:
        """What a sentence asks for without the thing it names, and what kind of thing that is: «imprime la bisagra» and
        «imprime el soporte» are the same."""
        thing = things[0] if things else None
        title = roots_of(thing["title"]) if thing else frozenset()
        return sorted({next(iter(many)) for _, many in asked.terms} - title), f"{thing['app']}/{thing['kind']}" if thing else ""

    def chose(self, text: str, key: str) -> dict[str, Any]:
        """What was started after saying something: the next time it is said, that goes first."""
        cat, asked = self.catalogue(), read(str(text or "")[:MAX_Q], date.today())
        words, about = self._asked_for(asked, self.named(cat, asked) if asked.terms else [])
        if key not in cat.abilities or not words:
            return {"ok": True, "kept": False}
        self._write("INSERT INTO after_saying(words, about, key, at, said, times) VALUES(?,?,?,?,?,1) ON CONFLICT(words, about) DO UPDATE SET "
                    "times=CASE WHEN key=excluded.key THEN times+1 ELSE 1 END, key=excluded.key, at=excluded.at, said=excluded.said", (" ".join(words), about, key, time.time(), asked.text[:200]))
        self._write("DELETE FROM after_saying WHERE at < (SELECT min(at) FROM (SELECT at FROM after_saying ORDER BY at DESC LIMIT 500))")
        return {"ok": True, "kept": True}

    def learned(self) -> list[dict[str, Any]]:
        """What has been learnt here, for the page that shows it all together: ``[{id, text, cases, forget}]``."""
        cat = self.catalogue()
        rows = self._rows("SELECT rowid, key, said, times FROM after_saying ORDER BY at DESC LIMIT 60")
        return [{"id": f"said:{n}", "cases": times, "forget": {"path": "/api/can/chose", "body": {"forget": n}},
                 "text": {"es": f"«{said}»: {does['es'][:1].lower()}{does['es'][1:]}", "en": f"“{said}”: {does['en'][:1].lower()}{does['en'][1:]}"}}
                for n, key, said, times in rows if (does := getattr(cat.abilities.get(key), "does", None))]

    def _chosen(self, asked: Any, things: list[dict[str, Any]]) -> dict[str, float]:
        """What was started the other times something like this was said, with how much alike it was."""
        words, about = self._asked_for(asked, things)
        out: dict[str, float] = {}
        for said, kind, key in self._rows("SELECT words, about, key FROM after_saying ORDER BY at DESC LIMIT 500") if words else ():
            before = set(said.split())
            alike = len(before & set(words)) / len(before | set(words)) * (1.0 if kind == about else 0.8)
            if alike >= 0.6 and key not in out and alike > 0.85 * max(out.values(), default=0.0):
                out[key] = alike
        return out

    def _several(self, cat: Catalogue, text: str, uri: str) -> Optional[dict[str, Any]]:
        """«El arte de Inés, su modelo 3D y una figura» are several pieces: an order (facet ``orders``), which is shown whole in
        its page before anything starts."""
        orders = self.hub.facet("orders")
        if orders is None or not re.search(r",|\b(?:y|e|and)\b", low(text)):
            return None
        if len({w.noun.es for w in order_words.read(text, nouns=order_words.own_nouns(self.hub.apps)).wants}) < 2:
            return None
        try:
            made = orders.plan({"words": text, "things": [uri] if uri else []})
        except Exception:  # noqa: BLE001 - what one thing alone can be done is still answered
            logger.exception("could not plan an order from a sentence")
            return None
        pieces = [p for p in made.get("pieces") or [] if not p.get("implicit")]
        if len(pieces) < 2 or made.get("unclear"):
            return None
        names = {lang: [(lambda n: n[:1].lower() + n[1:])(str((p.get("name") or {}).get(lang) or p.get("title") or "")) for p in pieces] for lang in ("es", "en")}
        thing = next((t for t in made.get("things") or [] if t.get("used") and t.get("uri")), None)
        row = self.materials.look(thing["uri"]) if thing else None
        return {"id": "order", "key": "order", "act": "open", "app": "hub", "path": "#orders/new?" + urlencode([("words", text), *([("u", uri)] if uri else [])]),
                "does": {"es": f"Encarga {len(pieces)} piezas: {', '.join(names['es'][:-1])} y {names['es'][-1]}", "en": f"Orders {len(pieces)} pieces: {', '.join(names['en'][:-1])} and {names['en'][-1]}"},
                "goal": "draw", "with": self.card(cat, row), "others": [], "into": None, "guessed": False, "gives": pieces[-1].get("type"), "gives_label": pieces[-1].get("name"),
                "apps": [{"id": a, "name": cat.reg.names.get(a, a)} for a in dict.fromkeys(str(p.get("app")) for p in pieces)], "steps": [p.get("does") or {} for p in pieces], "time": made.get("time") or "minutes",
                "needs": [], "starts": [], "asks": [], "safety": "safe", "sure": True, "missed": [], "used": 0, "score": 1.0}

    def with_thing(self, uri: str, *, limit: int = 60) -> dict[str, Any]:
        """Everything that can be done with one thing, grouped by what one gets: what is used first, what has never been
        tried behind it, in sight."""
        started = time.perf_counter()
        cat, row = self.catalogue(), self.materials.look(uri)
        if row is None:
            return {"ok": False, "status": 404, "error": "that thing is not known"}
        thing = self._slim(row) if isinstance(row.get("formats"), str) else row
        holder, used, groups = cat.holder(thing), self.used(cat), {}
        plans = [Plan(cat.ability_of(r.steps[-1]), r.score, 0.0, thing, route=r) for r in cat.reach(holder, self.materials.status, self.materials.trust()).values()
                 if not r.blocked and not cat.ability_of(r.steps[-1]).entry["into"] and not (through_a_picture(r) and (len(r.steps) > 1 or r.steps[-1].app != r.start.app))]
        places = [Plan(a, 1.5, 0.0, thing) for a in cat.order if a.source == "place" and is_a(a.extra["with"], thing)]
        far = {p.ability.key for p in plans if len(p.route.steps) > 1}
        near_types = {fm.split_type(str(p.ability.extra.get("gives") or ""))[0] for p in plans if p.ability.key not in far}
        # Two apps in a row is only worth showing for what one alone does not give.
        plans = [p for p in plans if p.ability.key not in far or fm.split_type(str(p.ability.extra.get("gives") or ""))[0] not in near_types or used.get(p.ability.key)]
        for ability in cat.order:
            if ability.entry is not None and ability.entry["into"] and not ability.entry["outside"]:
                route = cat.way_into(holder, ability, self.materials.status, self.materials.trust())
                spots = [t for t in self.latest([f"{ability.app}/{ability.entry['into']}"], 7) if t["uri"] != thing["uri"]] if route is not None and not route.blocked else []
                if spots:
                    plans.append(Plan(ability, route.score - 0.05, 0.0, thing, spots[0], route, others=spots[1:6]))
        seen = set()
        for plan in sorted(plans + places, key=lambda p: (-used.get(re.sub(r"~\d+$", "", p.ability.key), 0), bool(p.ability.extra.get("far")), -p.score, p.ability.key))[:limit]:
            same = (plan.ability.app, plan.ability.does["es"])
            if same in seen:
                continue
            seen.add(same)
            doubt = plan.route is not None and not plan.into and not used.get(re.sub(r"~\d+$", "", plan.ability.key)) and holder.base in ("text", "page", "document", "quote") and plan.ability.goal != "keep" and not tells_itself(plan.ability)
            groups.setdefault("other" if doubt else plan.ability.goal, []).append(self.shown(cat, plan, used=used))      # a ticket read out of a chapter: possible, and the last thing to offer
        order = [*(g[0] for g in GOALS), "other"]
        rows = [{"id": g, "name": GOAL_NAMES.get(g) or {"es": "Otras", "en": "Other"}, "plans": plans_} for g, plans_ in groups.items()]
        rows.sort(key=lambda g: (g["id"] == "other", -max(p["used"] for p in g["plans"]), order.index(g["id"])))
        for g in rows:
            for p in g["plans"]:
                if p["into"]:
                    p["targets"], p["others"] = [p["into"], *p["others"]], []
        return {"ok": True, "from": self.card(cat, thing), "groups": rows, "total": sum(len(g["plans"]) for g in rows), "took_ms": round((time.perf_counter() - started) * 1000, 1)}

    def example(self, cat: Catalogue, ability: Ability, args: dict[str, Any], wanted: str = "", used: Iterable[str] = ()) -> Optional[dict[str, Any]]:
        """An ability with the last of his things that fits already in it, to be tried where it is told; one that is not
        ``used`` in another line, when there is."""
        entry = ability.entry or {}
        accepts = ability.extra.get("side") == "accepts"
        wants = [wanted] if wanted else [*(fm.split_type(t)[0] for t in entry.get("types") or []), *(entry.get("kinds") or [])] if accepts else [f"{ability.app}/{k}" for k in entry.get("from") or []]
        fits: list[tuple[dict[str, Any], Any]] = []
        for row in self.latest(wants, 40):
            route = cat.way_into(cat.holder(row), ability, self.materials.status, self.materials.trust()) if entry.get("into") else \
                cat.reach(cat.holder(row), self.materials.status, self.materials.trust()).get(id(ability))
            if route is not None and len(route.steps) == 1 and not route.blocked:
                fits.append((row, route))
                if len(fits) >= 6:
                    break
        if not fits:
            return None
        fits.sort(key=lambda f: f[0]["uri"] in used)
        into = next(iter(self.latest([f"{ability.app}/{entry['into']}"], 1)), None) if entry.get("into") else None
        if entry.get("into") and into is None:
            return None
        shown = self.shown(cat, Plan(ability, 1.0, 1.0, fits[0][0], into, fits[0][1], others=[r for r, _ in fits[1:]]))
        shown["args"] = args
        return shown

    def everything(self, *, goal: str = "", q: str = "", limit: int = 400) -> dict[str, Any]:
        """All that can be done with things, by what one gets, with how many times it has been done."""
        cat, used = self.catalogue(), self.used(self.catalogue())
        rows, count = [], {}
        asked = read(q) if q else None
        for ability in cat.order:
            if ability.source == "tool":
                continue
            if asked is not None and sum(cat.answers(ability.words, asked)) < 0.6 * max(1, len(asked.terms)):
                continue
            count[ability.goal] = count.get(ability.goal, 0) + 1
            if goal and ability.goal != goal:
                continue
            entry = ability.entry or {}
            takes = [fm.label_of(t) for t in dict.fromkeys(fm.split_type(t)[0] for t in entry.get("types") or [])] or \
                [cat.reg.kinds[(ability.app, k)]["label"] for k in entry.get("from") or [] if (ability.app, k) in cat.reg.kinds] or \
                [cat.reg.kinds[pair]["label"] for pair in [tuple(str(ability.extra.get("with") or "").split("/", 1))] if pair in cat.reg.kinds]
            rows.append({"id": ability.key, "app": ability.app, "app_name": cat.reg.names.get(ability.app, "Hub"), "does": ability.does, "goal": ability.goal, "source": ability.source,
                         "takes": takes[:6], "used": used.get(re.sub(r"~\d+$", "", ability.key), 0)})
        seen: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:
            same = seen.setdefault((row["app"], row["does"]["es"]), row)
            if same is not row:
                same["takes"] += [t for t in row["takes"] if t not in same["takes"]]
        out = sorted(seen.values(), key=lambda r: (-r["used"], r["source"] == "place", r["app_name"], r["does"]["es"]))
        return {"ok": True, "goals": [{"id": g[0], "name": g[1], "count": count[g[0]]} for g in GOALS if g[0] in count], "rows": out[:limit], "total": len(out)}

    def one(self, key: str) -> dict[str, Any]:
        """An ability of the list with his last thing that fits in it."""
        cat = self.catalogue()
        ability = cat.abilities.get(key)
        if ability is None:
            return {"ok": False, "status": 404, "error": "that can no longer be done"}
        his = self.latest([ability.extra["with"]], 6) if ability.source == "place" and ability.extra["with"] else []
        found = self.example(cat, ability, {}) if ability.entry is not None else self.shown(cat, Plan(ability, 1.0, 1.0, his[0] if his else None, others=his[1:]))
        if found is None:
            found = self.shown(cat, Plan(ability, 1.0, 1.0))
        return {"ok": True, "plan": found}

    def rank(self, text: str, options: list[dict[str, Any]]) -> list[float]:
        """How well each option answers a text, 0 to 1, with the same words as the plans. ``options`` are ``{title?, does?,
        type?, app?}``: for whoever has its own list of what can be done at a point."""
        asked = read(str(text or "")[:MAX_Q])
        out = []
        for option in options:
            bag: dict[str, float] = {}
            for field, worth in (("does", 1.0), ("title", 0.95), ("words", 0.85)):
                value = option.get(field)
                add_words(bag, " ".join(map(str, value.values())) if isinstance(value, dict) else value, worth)
            add_words(bag, " ".join(fm.label_of(fm.split_type(option["type"])[0]).values()) if fm.is_type(option.get("type")) else "", 0.8)
            add_words(bag, self.materials.registry().names.get(str(option.get("app") or ""), option.get("app")), 0.6)
            answers = Catalogue.answers(bag, asked)
            whole = sum(asked.lean) or 1.0
            out.append(round(min(1.0, sum(w * a for w, a in zip(asked.lean, answers)) / whole), 3))
        return out

    # -- a sentence said out loud ----------------------------------------------------------------------------------------------------
    def _called(self, cat: Catalogue) -> Names:
        """Every thing by what it is called, built again when they change."""
        row = self.materials.rows("SELECT count(*) AS n, max(updated) AS last, max(rowid) AS top FROM things")[0]
        key = (row["n"], row["last"], row["top"], cat)
        if self._names[0] != key:
            items = []
            for r in self.materials.rows("SELECT uri, app, kind, type, title, updated FROM things ORDER BY updated DESC LIMIT ?", (WHOLE,)):
                label = (cat.reg.kinds.get((r["app"], r["kind"])) or {}).get("label") or {}
                items.append(Item(key=r["uri"], uri=r["uri"], title=r["title"], group="thing", app=r["app"], app_name=_short(cat.reg.names.get(r["app"], r["app"])), type=r["type"], kind=r["kind"],
                                  also=(*label.values(), *fm.label_of(fm.split_type(r["type"])[0]).values())))
            self._names = (key, Names(items))
        return self._names[1]

    def _waiting(self, cat: Catalogue) -> list[Waits]:
        """What waits for a decision, with the route that takes each answer (facet ``waiting``)."""
        facet, out = self.hub.facet("waiting"), []
        for r in facet.rows() if facet is not None else []:
            ways = {a["id"]: (a["path"], dict(a.get("body") or {})) for a in r.get("actions") or [] if a.get("id") in DECISIONS and not a.get("ask")}
            if not ways or r.get("kind") == "gate":
                continue
            spot = fm.parse_uri(r["uri"]) if r.get("uri") else None
            label = (cat.reg.kinds.get((spot.app, spot.kind)) or {}).get("label") or {} if spot else {}
            type_ = str(r.get("type") or (cat.reg.kinds.get((spot.app, spot.kind)) or {}).get("type") or "" if spot else r.get("type") or "")
            words = [*label.values(), *(fm.label_of(fm.split_type(type_)[0]).values() if fm.is_type(type_) else ())]
            out.append(Waits(r["id"], r["kind"], str(r.get("title") or ""), r.get("app") or "", _short(r.get("app_name") or r.get("app") or ""), r.get("uri") or "", type_, " ".join(words),
                             int(r.get("n") or 0) if r["kind"] == "proposal" else 0, float(r.get("at") or 0.0), ways))
        return out

    def _apps(self) -> list[dict[str, Any]]:
        inside: dict[str, list[str]] = {}
        for app in list(self.hub.apps):
            if host := hosted_module(app):
                inside.setdefault(host[0], []).append(re.split(r"['’]s Hoard|\s·", app.name)[0])
        return [{"id": a.id, "name": a.name, "also": inside.get(a.id, [])} for a in list(self.hub.apps) if not hosted_module(a)]

    def say(self, text: str, selected: Iterable[Any] = (), rows: Iterable[dict[str, Any]] = (), now: Optional[datetime] = None) -> dict[str, Any]:
        """What a sentence asks for, in steps and in its order. It only understands: each step carries the route and the body
        that do it. ``selected`` are addresses (or things with their address) and ``rows`` what the page in front offers.
        ``now``: when it was said, for what was said without a connection («mañana», said yesterday, is today)."""
        started = time.perf_counter()
        cat, chosen = self.catalogue(), []
        for one in list(selected or [])[:30]:
            given = one if isinstance(one, dict) else {"uri": str(one)}
            row = self.materials.look(given.get("uri")) if given.get("uri") else None
            chosen.append(self.card(cat, row) if row is not None else {"title": given.get("uri") or "", "app": "", "type": "", **given})
        modes = self.hub.facet("modes")
        modes = [{"id": m["id"], "names": tuple(m["name"].values()) if isinstance(m.get("name"), dict) else (str(m.get("name")),)} for m in (modes.list() if modes is not None else [])]
        around = Around((now or datetime.now()).astimezone(), self._waiting(cat), chosen, self._apps(), modes, self._called(cat), lambda said, uri: self.plans(said, uri=uri, limit=6).get("plans") or [],
                        [r for r in list(rows or [])[:60] if isinstance(r, dict)], self.rank, cat.place)
        steps = understand(str(text or "")[:MAX_Q], around)
        return {"ok": True, "text": " ".join(str(text or "").split()), "steps": steps, "sure": bool(steps) and all(s["sure"] for s in steps), "took_ms": round((time.perf_counter() - started) * 1000, 1)}

    # -- doing it ------------------------------------------------------------------------------------------------------------------
    def begin(self, args: dict[str, Any], by: str = "hub") -> dict[str, Any]:
        """Start a plan by its ``id``. Conversions answer as ``/api/materials/convert``; the rest say what was done or what
        the page has to open."""
        wanted = str(args.get("id") or "").strip()
        given = args.get("args") if isinstance(args.get("args"), dict) else {}
        if wanted.startswith("route:"):
            body = {k: args[k] for k in ("uri", "url", "text", "path", "into", "title", "lang", "project") if args.get(k)}
            body.update(route=wanted[6:], args=given)
            return self.trials.begin(body, wanted) if args.get("trial") is True else self.materials.runner.convert(body, by=by)
        if wanted == "open":
            return self.open_place(str(args.get("app") or ""), str(args.get("path") or ""), str(args.get("uri") or ""), "page" if args.get("mode") == "page" else "window")
        ability = self.catalogue().abilities.get(wanted)
        if ability is None:
            return {"ok": False, "status": 404, "error": "that can no longer be done: ask again"}
        if ability.source == "mode":
            return self.hub.facet("modes").set(ability.extra["mode"], by="agent" if by == "agent" else "person")
        if ability.source == "procedure":
            return self._faustus("POST", f"/api/procedures/{quote(str(ability.extra['procedure']['id']), safe='')}/run", {"inputs": given}, timeout=120)
        if ability.source == "facet":
            facet = self.hub.facet(ability.extra["facet"])
            return facet.can_start(ability.extra["row"]["id"], {**given, **{k: args[k] for k in ("uri", "into", "text") if args.get(k)}})
        return {"ok": True, "state": "open", "act": "ask", "app": ability.app, "tool": ability.tool, "text": str(args.get("text") or ability.does["es"]), "uri": args.get("uri")}

    def open_place(self, app_id: str, path: str, uri: str = "", mode: str = "window") -> dict[str, Any]:
        """An app at one of its own pages, started when it is not running: where something new is. ``mode: "url"`` when the
        page that asks has to go there itself."""
        opener = self.hub.facet("open_uri")
        if uri:
            return opener.open(uri, start=True, mode=mode)
        here = mode == "page" or getattr(self.hub.config, "isolated", False) or opener._elsewhere()       # the page that asks goes
        if app_id in ("hub", "hoardhub") and path.startswith(("#", "/")):        # a page of the Hub, asked from the window of an app
            cfg = self.hub.config
            url = str(cfg.url).rstrip("/") + "/" + path.lstrip("/")
            shown = {"ok": False} if here else desktop.open_window(
                url, desktop.HUB_WINDOW_ID, cfg.profiles_dir, name="Hoard Hub", browser=cfg.browser, size=(int(cfg.window_size[0]), int(cfg.window_size[1])), engine=cfg.window_engine,
                home=str(cfg.url), icon=os.path.join(os.path.dirname(desktop.SHELL_DIR), "app-icon.png"), browser_url=lambda: ui_session.launch_url(url, cfg.data_dir))
            return {"ok": True, "app": "hub", "url": url, "opened": bool(shown.get("ok")), "mode": (shown.get("mode") or "window") if shown.get("ok") else "url"}
        app = self.hub.get(app_id)
        if app is None or path and not path.startswith("/"):
            return {"ok": False, "status": 404, "error": "that page is not known"}
        if app.kind == "window-app" or not path:
            return self.hub.open(app.id, mode)
        remote = self.hub._on_spark(app)
        if remote is None and not self.materials.status(app.id)["running"] and not getattr(self.hub.config, "isolated", False):
            started = self.hub.start(app.id, wait=True)
            if not started.get("ok"):
                return {"ok": False, "status": 409, "error": str(started.get("error") or "the app did not start")}
        url = str((remote or {}).get("url") or self.hub.reachable(app).url).rstrip("/") + path
        shown = {"ok": False} if here else opener._show(url, app.id, app.name, "window")
        return {"ok": True, "app": app.id, "url": url, "opened": True, "mode": shown.get("mode") or "window"} if shown.get("ok") else {"ok": True, "app": app.id, "url": url, "opened": False, "mode": "url"}

    # -- routes ------------------------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path not in ("/api/can", "/api/can/news", "/api/can/all", "/api/can/one", "/api/can/trials"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        text, uri = str(req.q("q") or "").strip(), str(req.q("uri") or "").strip()
        if req.path == "/api/can/news":
            return self.news.rows(q=text, all_=req.q_bool("all"), stay=req.q_bool("stay"), limit=max(1, min(200, req.q_int("limit", 200 if text or req.q_bool("all") else 6))))
        if req.path == "/api/can/all":
            return self.everything(goal=str(req.q("goal") or ""), q=text)
        if req.path == "/api/can/one":
            return self.one(str(req.q("id") or ""))
        if req.path == "/api/can/trials":
            return {"ok": True, "trials": self.trials.waiting()}
        if not text and not uri:
            return {"ok": False, "status": 400, "error": "q or uri is required"}
        return self.plans(text, uri=uri, limit=req.q_int("limit", 6)) if text else self.with_thing(uri, limit=req.q_int("limit", 60))

    def post(self, req: Request) -> Optional[Any]:
        if req.path not in ("/api/can", "/api/can/chose", "/api/can/start", "/api/can/settle", "/api/can/say", "/api/can/news", "/api/can/news/seen"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        if req.path == "/api/can":                                    # the same question, without the words in the address
            text, uri = str(req.body.get("q") or "").strip(), str(req.body.get("uri") or "").strip()
            if not text and not uri:
                return {"ok": False, "status": 400, "error": "q or uri is required"}
            return self.plans(text, uri=uri, limit=int(req.body.get("limit") or 6)) if text else self.with_thing(uri)
        if req.path == "/api/can/chose":
            if isinstance(req.body.get("forget"), int):
                self._write("DELETE FROM after_saying WHERE rowid=?", (req.body["forget"],))
                return {"ok": True}
            return self.chose(str(req.body.get("q") or ""), str(req.body.get("key") or ""))
        if req.path == "/api/can/say":
            if not str(req.body.get("text") or "").strip():
                return {"ok": False, "status": 400, "error": "text is required"}
            return self.say(req.body["text"], req.body.get("selected") or [], req.body.get("rows") or [])
        if req.path == "/api/can/settle":
            return self.trials.settle(str(req.body.get("id") or ""), req.body.get("keep") is True)
        if req.path == "/api/can/news/seen":
            return self.news.mark(req.body.get("ids") or [])
        if req.path == "/api/can/news":
            return self.news.add(req.body)
        return self.begin(req.body, by="agent" if req.agent() else "person")

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [
            {"name": "hub_can", "description": "What can be done, from a sentence or from a thing, with every installed app and the person's own things already in it. ¿Qué puedo hacer con esto?, ¿cómo hago…? "
             "q is said as people talk («imprimir el mapa de mi novela»); uri alone gives everything that can be done with that thing, grouped by what one gets. Each plan has the id hub_can_start takes. "
             "Uses no model and starts nothing. Sinónimos: qué puedo hacer, cómo se hace, con qué app, para qué sirve, imprimir, convertir, enseñar, escuchar.",
             "inputSchema": {"type": "object", "properties": {"q": {"type": "string", "maxLength": MAX_Q}, "uri": {"type": "string", "description": "hoard://app/kind/id"}, "limit": {"type": "integer", "minimum": 1, "maximum": 60}},
                             "additionalProperties": False}, "annotations": {"readOnlyHint": True}},
            {"name": "hub_can_start", "description": "Start one of the plans of hub_can by its id. Empezar lo que propone hub_can. Pass uri (its «with»), into (when it adds to another thing), args (its «asks»). "
             "A conversion goes on by itself: follow it with hub_convert_status. trial=true keeps the result apart until hub_can_settle. Sinónimos: hazlo, empieza, adelante, pruébalo.",
             "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "uri": {"type": "string"}, "into": {"type": "string"}, "url": {"type": "string"}, "text": {"type": "string"},
                                                              "args": {"type": "object"}, "title": {"type": "string"}, "trial": {"type": "boolean"}}, "required": ["id"], "additionalProperties": False}},
            {"name": "hub_can_settle", "description": "Keep or discard the result of a trial. Conservar o descartar una prueba. Discarding deletes only what the trial made and says what could not be taken away. "
             "Sinónimos: me lo quedo, quítalo, no me vale.",
             "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "keep": {"type": "boolean"}}, "required": ["id", "keep"], "additionalProperties": False}},
            {"name": "hub_can_say", "description": "What a sentence said out loud asks for, step by step, without doing anything: keep or discard what waits by its name, convert, leave for tonight, open, change mode, "
             "answer, note, remind, shop. Entender una frase con uno o varios encargos. Each step says if it is sure and carries the route and body that do it. selected are the addresses of what «this» is. "
             "Sinónimos: interpreta esta orden, qué me está pidiendo, dictado.",
             "inputSchema": {"type": "object", "properties": {"text": {"type": "string", "maxLength": MAX_Q}, "selected": {"type": "array", "items": {"type": "string"}, "maxItems": 30}}, "required": ["text"],
                             "additionalProperties": False}, "annotations": {"readOnlyHint": True}},
            {"name": "hub_news", "description": "What the house can do today that it could not do before, what touches the person first, with one of his things to try it. Qué hay de nuevo. "
             "Sinónimos: novedades, qué sabe hacer ahora, qué ha cambiado.",
             "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}, "all": {"type": "boolean"}, "limit": {"type": "integer", "minimum": 1, "maximum": 200}}, "additionalProperties": False},
             "annotations": {"readOnlyHint": True}},
            {"name": "hub_news_add", "description": "Tell something new the house can do, in a person's words. Contar una novedad. says {es, en}: what can be done today, up to 120 characters, without technical names; "
             "try {tool, app?, with?, args?} | {open: path} | {ask: {es, en}}: how it is tried. Sinónimos: añadir novedad.",
             "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "app": {"type": "string"}, "says": {"type": "object"}, "try": {"type": "object"}, "words": {"type": "string"},
                                                              "since": {"type": "string"}}, "required": ["says"], "additionalProperties": False}},
        ]

    def handlers(self) -> dict[str, Any]:
        def can(a: dict[str, Any]) -> dict[str, Any]:
            text, uri = str(a.get("q") or "").strip(), str(a.get("uri") or "").strip()
            if not text and not uri:
                return {"ok": False, "error": "q or uri is required"}
            return self.plans(text, uri=uri, limit=int(a.get("limit") or 6)) if text else self.with_thing(uri, limit=int(a.get("limit") or 60))
        return {"hub_can": can, "hub_can_say": lambda a: self.say(a.get("text") or "", a.get("selected") or []), "hub_can_start": lambda a: self.begin(a, by="agent"), "hub_can_settle": lambda a: self.trials.settle(str(a.get("id") or ""), a.get("keep") is True),
                "hub_news": lambda a: self.news.rows(q=str(a.get("q") or "").strip(), all_=a.get("all") is True, limit=int(a.get("limit") or 6)), "hub_news_add": self.news.add}
