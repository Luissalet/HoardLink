"""Orders: a sentence and a few things in front become pieces of several apps, made on their own and decided one by one.

``POST /api/orders/plan`` says in milliseconds what would come out, of what, with which app, in how long and what is left to
decide (:mod:`order_words`, :mod:`order_plan`); nothing starts. ``POST /api/orders`` starts it: :mod:`order_run` makes every
piece as soon as what it comes from is there, looks at it (:mod:`order_checks`), does it again when it is weak, and leaves it to
the person, who keeps it, discards it or says «not like that: older». That goes to the piece that can listen, and only what
came from it is made again.

The Agora's production orders (``agora_orders``, docs/ORDERS.md) are worked by agents who claim jobs; these run by themselves.
Both live in the Orders page. Contract: ``docs/commons/orders.md``. State: ``<data>/orders.db``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
import zlib
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import quote

from .. import fam_materials as fm
from ..sqlkit import Database, dumps, loads
from .facets import Facet, Reply, Request, deny_anonymous
from .materials_graph import Holder
from .order_kinds import KINDS
from .order_plan import Planner, chosen, value_for, words_arg
from .order_run import Changed, Crew
from .order_words import MODEL_SCHEMA, NOUNS, Noun, Reading, Want, details_in, fold, merge, own_nouns, read

logger = logging.getLogger("hoard_hub.orders")

ROUTE = "/api/orders"
MIGRATIONS = ["""
CREATE TABLE orders (id TEXT PRIMARY KEY, title TEXT NOT NULL, words TEXT NOT NULL, lang TEXT NOT NULL, kind TEXT NOT NULL DEFAULT '', things TEXT NOT NULL,
    params TEXT NOT NULL DEFAULT '{}', details TEXT NOT NULL DEFAULT '[]', answers TEXT NOT NULL DEFAULT '{}', missing TEXT NOT NULL DEFAULT '[]', project TEXT,
    by TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'open', told REAL, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE pieces (order_id TEXT NOT NULL, id TEXT NOT NULL, position INTEGER NOT NULL, spec TEXT NOT NULL, state TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
    result TEXT, checks TEXT, notes TEXT NOT NULL DEFAULT '[]', error TEXT, asks TEXT, work TEXT NOT NULL DEFAULT '{}', made_from TEXT NOT NULL DEFAULT '{}', behind TEXT,
    started REAL, finished REAL, decided REAL, PRIMARY KEY (order_id, id));
CREATE TABLE versions (id INTEGER PRIMARY KEY, order_id TEXT NOT NULL, piece TEXT NOT NULL, version INTEGER NOT NULL, result TEXT NOT NULL, checks TEXT, note TEXT NOT NULL DEFAULT '',
    weak INTEGER NOT NULL DEFAULT 0, ts REAL NOT NULL);
CREATE INDEX versions_piece ON versions(order_id, piece, id);
CREATE TABLE undo (id TEXT PRIMARY KEY, order_id TEXT NOT NULL, rows TEXT NOT NULL, order_row TEXT NOT NULL, ts REAL NOT NULL);
CREATE TABLE answers (key TEXT PRIMARY KEY, value TEXT NOT NULL, ts REAL NOT NULL);
CREATE TABLE lessons (step TEXT NOT NULL, about TEXT NOT NULL, tell TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0, worked INTEGER NOT NULL DEFAULT 0, ts REAL NOT NULL,
    PRIMARY KEY (step, about));
"""]
#: States of a piece: ``waiting`` (for what it comes from), ``making``, ``ready`` (out, to be decided), ``kept``, ``discarded``, ``stopped`` (says why).
OPEN_STATES = ("waiting", "making")
#: Of these any maker will do when one fails; a text, a deck or a table has to be the one that was asked for.
SHOWN = frozenset({"image", "video", "mesh", "audio", "voice", "design", "print"})
_JSON = {"orders": ("things", "params", "details", "answers", "missing", "project"), "pieces": ("spec", "result", "checks", "notes", "error", "asks", "work", "made_from", "behind")}


def _no(es: str, en: str, status: int = 400, **more: Any) -> dict[str, Any]:
    return {"ok": False, "status": status, "error": {"es": es, "en": en}, **more}


#: Words that are to be written on what comes out.
_WRITES = re.compile(r"\b(?:diga|dice|decir|ponga|pone|lea|says?|saying|reads?|with the (?:text|title|words)|con el (?:texto|t[ií]tulo|lema)|titulad[oa]s?|titled|called)\s*:?\s*[«“\"][^«»“”\"]{1,120}[»”\"]", re.I)
#: What goes before something that is not there yet.
_ONE = frozenset("un una unos unas otro otra otros otras dos tres cuatro cinco an another some two three four five".split())


class OrdersFacet(Facet):
    id = "orders"
    ui_scripts = ()

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.db = Database(Path(hub.config.data_dir) / "orders.db", migrations=MIGRATIONS)
        self.closing = threading.Event()
        self._lock = threading.RLock()
        self._memo: tuple[Any, dict[Any, Any], list[Noun]] = (None, {}, [])
        self._warming = False
        self._properties: dict[tuple[str, str], tuple[float, tuple[str, ...]]] = {}
        self.crew = Crew(self)

    # -- life -------------------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        # What was being made when the Hub closed goes on: its conversions are on disk.
        self.crew.start()
        timer = threading.Timer(3.0, self.crew.wake)
        timer.daemon = True
        timer.start()

    def close(self) -> None:
        self.closing.set()
        self.crew.wake()
        self.db.close()

    @property
    def materials(self) -> Any:
        return self.hub.facet("materials")

    def lang(self, asked: Any = "") -> str:
        lang = str(asked or getattr(self.hub.config, "language", "") or "").lower()[:2]
        if lang not in ("es", "en"):
            from .config import system_language
            lang = system_language()
        return lang if lang in ("es", "en") else "es"

    # -- what is in front --------------------------------------------------------------------------------------------------------------
    def _thing(self, raw: Any) -> Optional[dict[str, Any]]:
        """One row of what is in front: a thing of an app, a file, a text or an address, with what the planner needs."""
        raw = {"uri": raw} if isinstance(raw, str) and raw.startswith("hoard://") else {"url": raw} if isinstance(raw, str) and re.match(r"https?://", raw) else \
            {"path": raw} if isinstance(raw, str) else raw
        if not isinstance(raw, dict):
            return None
        if raw.get("uri"):
            holder, row = self.materials.holder(str(raw["uri"]))
            ref = fm.parse_uri((row or {}).get("uri") or raw["uri"])
            if holder is None or ref is None:
                return None
            project = {"uri": row["project_uri"], "title": row["project_title"]} if row and (row.get("project_uri") or row.get("project_title")) else None
            return {"uri": (row or {}).get("uri") or ref.uri, "app": ref.app, "app_name": self.materials.registry().names.get(ref.app, ref.app), "kind": ref.kind, "type": holder.type,
                    "title": (row or {}).get("title") or raw.get("title") or ref.id, "revision": (row or {}).get("revision") or "", "project": project, "holder": holder}
        start, problem = self.materials.runner._loose(raw)
        if start is None:
            return None
        return {**{k: start[k] for k in ("path", "text", "url", "type", "title", "revision") if start.get(k)}, "holder": self.materials.registry().loose(start["type"])}

    def _named(self, words: str, have: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Things called by their title in the sentence («el retrato de Odila Brenn»)."""
        words = _WRITES.sub(" ", words)                                      # what a poster has to say is no thing of anybody's
        plain, taken, out = f" {' '.join(re.findall(r'[a-z0-9ñ]+', fold(words)))} ", {t.get("uri") for t in have}, []
        rows = self.materials.rows("SELECT uri, title, type, updated FROM things WHERE length(title) BETWEEN 4 AND 80 ORDER BY length(title) DESC, updated DESC LIMIT 20000")
        order = {t: i for i, t in enumerate(("character", "place", "text", "mesh", "image", "audio", "video", "deck", "table", "document"))}
        found: dict[str, dict[str, Any]] = {}
        made = self._made()

        def rank(row: dict[str, Any]) -> tuple[bool, int]:
            return row["uri"] in made, order.get(row["type"].split("/")[0], 99)
        for row in rows:
            title = " ".join(re.findall(r"[a-z0-9ñ]+", fold(row["title"])))
            if len(title) < 4 or f" {title} " not in plain or row["uri"] in taken or self._is_new(plain, title):
                continue
            best = found.get(title)
            if best is None or rank(row) < rank(best):
                found[title] = row
        for title, row in sorted(found.items(), key=lambda p: -len(p[0])):
            if f" {title} " in plain:
                plain = plain.replace(f" {title} ", "  ")                    # «Puerto Nereida» is not also «Nereida»
                thing = self._thing(row["uri"])
                if thing:
                    out.append({**thing, "named": True})
        return out[:6]

    @staticmethod
    def _is_new(plain: str, title: str) -> bool:
        """«Un gancho para la puerta» asks for one that is not there yet, though something is already called that."""
        before = plain[:plain.index(f" {title} ") + 1].split()
        one = _ONE | {"a"} if re.search(r" (?:the|of|for|with|and|make|from) ", plain) else _ONE         # «dibuja a Odila Brenn» is about her
        return title.split()[0] in one or bool(before) and before[-1] in one or f" {title} " == plain

    def _candidates(self, types: Iterable[str], have: list[dict[str, Any]], words: str) -> list[dict[str, Any]]:
        """What the person may mean by «this character» when none is in front, the likeliest first."""
        near = {(t.get("project") or {}).get("title") for t in have} - {None}
        rows = self.materials.things(type_=",".join(types), limit=40)["things"]
        rows = [r for r in rows if r["uri"] not in {t.get("uri") for t in have}]
        made = self._made()
        rows.sort(key=lambda r: (r["uri"] in made, (r.get("project") or {}).get("title") not in near, r["title"].startswith("_")))
        return rows[:6]

    def _made(self) -> set[str]:
        """What came out of a conversion: the copy of a character in another app is a worse answer than the character."""
        return {r["result_uri"] for r in self.materials.rows("SELECT DISTINCT result_uri FROM made WHERE result_uri<>''")}

    # -- the plan -------------------------------------------------------------------------------------------------------------------------
    def _registry(self) -> tuple[Any, dict[Any, Any], list[Noun]]:
        """The registry with the ways already worked out and the words of the apps. What takes what lasts as long as the
        manifests; what each way costs, until an app comes or goes, or ten minutes."""
        reg = self.materials.registry()
        up = frozenset(a for a in reg.names if (s := self.materials.status(a)).get("running") or s.get("can_start"))
        with self._lock:
            old, memo, nouns = self._memo
            if old is None or old[0] is not reg:
                self._memo = ((reg, up, time.monotonic()), {}, own_nouns(self.hub.apps))
            elif old[1] != up or time.monotonic() - old[2] > 600:
                self._memo = ((reg, up, time.monotonic()), {k: v for k, v in memo.items() if k[0] in ("steps", "keeps")}, nouns)
            return reg, self._memo[1], self._memo[2]

    def warm(self) -> None:
        """Work out the ways of the usual orders before anybody asks, so the first plan is as quick as the rest."""
        with self._lock:
            if self._warming:
                return
            self._warming = True

        def work() -> None:
            try:
                for kind in KINDS:
                    if self.closing.is_set():
                        return
                    rows = self.materials.things(type_=",".join(kind["of"]), limit=1)["things"]
                    self.plan({"words": kind["words"]["es"], "things": [r["uri"] for r in rows]})
            except Exception:  # noqa: BLE001 - it only saves time
                if not self.closing.is_set():
                    logger.debug("the usual orders could not be worked out beforehand", exc_info=True)
            finally:
                self._warming = False
        threading.Thread(target=work, name="hub-orders-warm", daemon=True).start()

    def properties(self, app: str, tool: str) -> tuple[str, ...]:
        """The arguments of a live tool, to know whether it takes words. Kept a while; asked behind the plan, never in front."""
        known = self._properties.get((app, tool))
        if known and time.monotonic() - known[0] < 600:
            return known[1]
        flows = self.hub.facet("flows")
        found = tuple(flows.properties(app, tool)) if flows is not None and self.materials.status(app).get("running") else ()
        self._properties[(app, tool)] = (time.monotonic() if found else time.monotonic() - 570, found)
        return found

    def timing(self, step: str) -> Optional[float]:
        row = next(iter(self.materials.rows("SELECT ms FROM steps WHERE step=? AND ok>0", (step,))), None)
        return row["ms"] if row and row["ms"] else None

    def place(self, app_id: str, entry: dict[str, Any]) -> dict[str, str]:
        """The machine where a step works."""
        app = self.materials.host(app_id)
        remote = self.materials.elsewhere(app) if app is not None else None
        name = str(remote.get("where")) if remote and remote.get("where") else "PC" if os.name == "nt" else (os.uname().nodename if hasattr(os, "uname") else "PC")
        name = re.sub(r"^(spark)[-_ ]?(\d+).*$", lambda m: f"Spark {m.group(2)}", name, flags=re.I)
        return {"es": name, "en": name}

    def reading(self, words: str, things: list[dict[str, Any]], lang: str, think: bool = False) -> Reading:
        found = read(words, things, nouns=self._registry()[2], lang=lang)
        if not think:
            return found
        types = ", ".join(f"{t} ({v[1]})" for t, v in fm.TYPES.items())
        front = "; ".join(f"{t['type']}: {t.get('title') or ''}" for t in things) or "nothing"
        code, said = self.hub.link.chat("hoard-hub", {"timeout_s": 60, "max_tokens": 1200, "temperature": 0, "effort": "low", "json": MODEL_SCHEMA, "messages": [
            {"role": "system", "content": "You split what a person orders into the pieces that have to come out, each once, in the order they are made. type is one of: " + types +
             ". name is short, in the person's language. about repeats what the person says of that piece, in their words. from_pieces are the indexes of the pieces it is made from, "
             "only when the person says so or it cannot be otherwise (a render comes from a 3D model). keep lists the details nothing may lose. Do not add pieces nobody asked for."},
            {"role": "user", "content": f"In front: {front}\nOrder: {words}"}]})
        return merge(found, said.get("json")) if code == 200 and said.get("ok") else found

    def _prepare(self, args: dict[str, Any], think: bool = False) -> dict[str, Any]:
        words = " ".join(str(args.get("words") or "").split())[:4000]
        answers = args.get("answers") if isinstance(args.get("answers"), dict) else {}
        things = [t for t in (self._thing(r) for r in (args.get("things") or [])[:60]) if t]
        lang = self.lang(args.get("lang")) if args.get("lang") else ""
        without = {str(u) for u in args.get("without") or []}                  # named in the sentence, and taken away by the person
        for t in self._named(words, things) if words else ():
            if t["uri"] not in without:
                things.append(t)
        found = self.reading(words, things, lang)
        questions = []
        for ref in [r for w in found.wants for r in w.refs if "types" in r] + found.refs:
            if not (ref.get("this") or ref.get("strong") or ref.get("soft") or ref.get("source")):
                continue
            key = "thing:" + (ref.get("kind") or "|".join(ref["types"]))
            if any(q["id"] == key for q in questions) or any(t["type"].split("/")[0] in ref["types"] for t in things):
                continue
            rows, chosen = self._candidates(ref["types"], things, words), answers.get(key)
            value = chosen if chosen is not None else rows[0]["uri"] if rows else ""
            questions.append({"id": key, "kind": "thing", "label": {"es": f"¿Qué {ref['noun']['es'].lower()}?", "en": f"Which {ref['noun']['en'].lower()}?"}, "types": ref["types"],
                              "value": value, "sure": chosen is not None, "pieces": [],
                              "options": [{k: r.get(k) for k in ("uri", "title", "app_name", "type", "updated", "summary")} for r in rows]})
            row = self._thing(value) if value else None
            if row:
                things.append({**row, "guessed": chosen is None, "answers": key})
        if questions or think:
            found = self.reading(words, things, lang, think)
        for i, t in enumerate(things):
            t["id"] = f"t{i}"
        return {"words": words, "things": things, "reading": found, "questions": questions, "answers": answers}

    def _planner(self, reading: Reading, things: list[dict[str, Any]], answers: dict[str, Any]) -> Planner:
        reg, memo, _ = self._registry()
        learned = {r["key"]: loads(r["value"]) for r in self.db.query("SELECT key, value FROM answers")}
        return Planner(reg, reading, things, status=self.materials.status, trust=self.materials.trust(), timing=self.timing, place=self.place, properties=self.properties,
                       answers=answers, learned=learned, memo=memo)

    def plan(self, args: dict[str, Any]) -> dict[str, Any]:
        """What an order would give, without starting anything."""
        started = time.perf_counter()
        ready = self._prepare(args, think=args.get("think") is True)
        found = ready["reading"]
        if not ready["words"]:
            return {"ok": True, "words": "", "pieces": [], "questions": [], "missing": [], "things": self._shown_things(ready["things"]), "seconds": 0, "time": "seconds", "details": []}
        if not found.wants:
            single = self._can(ready)
            if single is not None:
                found = single
        made = self._planner(found, ready["things"], ready["answers"]).build()
        kept = [p for p in args.get("drop") or [] if isinstance(p, str)]
        if kept:
            made["pieces"] = self._without(made["pieces"], set(kept))
        for q in ready["questions"]:
            key = next((t["id"] for t in made["things"] if t.get("answers") == q["id"]), None)
            q["pieces"] = [p["id"] for p in made["pieces"] if p["from"].get("thing") == key or any(a["from"].get("thing") == key for a in p["adds"])] if key else []
        questions = [q for q in ready["questions"] if q["pieces"] or not q["value"]] + made["questions"]
        out = {"ok": True, **made, "words": ready["words"], "lang": found.lang, "title": self._title(found, ready["things"], made["pieces"]), "questions": questions,
               "things": self._shown_things(made["things"]), "unclear": not found.wants, "took_ms": round((time.perf_counter() - started) * 1000, 1)}
        return out

    def _can(self, ready: dict[str, Any]) -> Optional[Reading]:
        """A sentence with no piece in it that the Hub's own understanding of a single wish knows («pásalo a PDF»)."""
        can = self.hub.facet("can")
        if can is None:
            return None
        try:
            said = can.can(q=ready["words"], uri=next((t["uri"] for t in ready["things"] if t.get("uri")), ""), limit=1)
            top = next(iter(said.get("plans") or []), None)
            if not top or top.get("act") != "convert" or not fm.is_type(top.get("gives")):
                return None
        except Exception:  # noqa: BLE001 - it is another part of the Hub: without it, the sentence stays unclear
            return None
        label = top.get("gives_label") or fm.label_of(top["gives"])
        want = Want(Noun((), fm.split_type(top["gives"])[0], label["es"], label["en"]), ready["words"])
        return Reading(ready["words"], [want], [], ready["reading"].params, ready["reading"].details, ready["reading"].lang, by="can")

    @staticmethod
    def _without(pieces: list[dict[str, Any]], drop: set[str]) -> list[dict[str, Any]]:
        """The plan without some pieces, nor the ones made only from them, nor what was only on the way to them."""
        gone = set(drop)
        while True:
            more = {p["id"] for p in pieces if p["id"] not in gone and p["from"].get("piece") in gone}
            used = {a for p in pieces if p["id"] not in gone | more for a in p["after"]}
            more |= {p["id"] for p in pieces if p["implicit"] and p["id"] not in gone and p["id"] not in used}
            if not more:
                break
            gone |= more
        out = []
        for p in pieces:
            if p["id"] not in gone:
                out.append({**p, "adds": [a for a in p["adds"] if a["from"].get("piece") not in gone], "after": [a for a in p["after"] if a not in gone]})
        return out

    @staticmethod
    def _shown_things(things: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{**{k: v for k, v in t.items() if k not in ("holder", "text", "unused")}, **({"text": t["text"][:200]} if t.get("text") else {})} for t in things]

    def _title(self, found: Reading, things: list[dict[str, Any]], pieces: list[dict[str, Any]]) -> str:
        es = found.lang == "es"
        named = [p["name"] for p in sorted(pieces, key=lambda p: p["want"]) if not p["implicit"]] or [{"es": w.noun.es, "en": w.noun.en} for w in found.wants]
        names = list(dict.fromkeys(n["es" if es else "en"] for n in named))
        used = [t for t in things if not t.get("guessed")] or things
        subject = used[0].get("title") if len(used) == 1 else (used[0].get("project") or {}).get("title") if used else ""
        subject = subject or (f"{len(used)} cosas" if es else f"{len(used)} things") if used else ""
        if not subject and len(names) == 1 and (alone := next((p["title"] for p in pieces if not p["implicit"]), "")):
            return re.sub(r" 1$", "", alone)[:160]
        listed = [n[:1].lower() + n[1:] if i or subject else n for i, n in enumerate(names)]
        joined = ", ".join(listed[:-1]) + ((" y " if es else " and ") + listed[-1] if len(listed) > 1 else listed[-1] if listed else "")
        return (f"{subject}: {joined}" if subject and joined else joined or found.text)[:160]

    # -- starting -------------------------------------------------------------------------------------------------------------------------------
    def begin(self, args: dict[str, Any], by: str = "person") -> dict[str, Any]:
        """Start an order: the same arguments as :meth:`plan`, with the answers the person gave."""
        made = self.plan(args)
        if not made.get("words"):
            return _no("Di qué quieres que salga", "Say what should come out")
        if not made["pieces"]:
            why = made["missing"][0]["why"] if made["missing"] else {"es": "No sé qué tiene que salir. Nómbralo: un retrato, un modelo 3D, una presentación…",
                                                                     "en": "It is not clear what should come out. Name it: a portrait, a 3D model, a presentation…"}
            return _no(why["es"], why["en"], 409, plan=made)
        blank = [q for q in made["questions"] if q.get("value") in (None, "") and q["pieces"]]
        if blank:
            return _no("Falta contestar: " + blank[0]["label"]["es"], "Still to answer: " + blank[0]["label"]["en"], 409, reason="needs_answer", questions=blank, plan=made)
        now, key = time.time(), f"o{time.strftime('%y%m%d')}-{secrets.token_hex(3)}"
        answers = {q["id"]: q["value"] for q in made["questions"]}
        project = args.get("project") or next((t["project"] for t in made["things"] if t.get("project")), None)
        details = [d for d in made["details"]] + [{"text": " ".join(str(d).split())[:120]} for d in args.get("details") or [] if str(d).strip()]
        params = read(made["words"]).params
        full = {t["id"]: t for t in made["things"]}
        for t in args.get("things") or []:                                    # a loose text travels whole, not as it is shown
            if isinstance(t, dict) and t.get("text"):
                row = next((x for x in full.values() if x.get("text") and str(t["text"]).startswith(x["text"][:150])), None)
                if row:
                    row["text"] = str(t["text"])
        with self.db.tx():
            self.db.insert("orders", {"id": key, "title": str(args.get("title") or made["title"])[:200], "words": made["words"], "lang": made["lang"], "kind": str(args.get("kind") or "")[:40],
                                      "things": dumps(made["things"]), "params": dumps(params), "details": dumps(details), "answers": dumps(answers), "missing": dumps(made["missing"]),
                                      "project": dumps(project) if project else None, "by": by[:60], "created": now, "updated": now})
            for i, p in enumerate(made["pieces"]):
                self.db.insert("pieces", {"order_id": key, "id": p["id"], "position": i, "spec": dumps(p), "state": "waiting"})
            for q in made["questions"]:
                if q["kind"] == "value" and q.get("value") not in (None, ""):
                    self.db.execute("INSERT OR REPLACE INTO answers(key, value, ts) VALUES (?,?,?)", (q["id"], dumps(q["value"]), now))
        self.hub.events.emit("order.started", {"order": key, "title": made["title"], "pieces": len(made["pieces"])})
        self.crew.wake()
        return self.view(key)

    # -- the store ------------------------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _read(table: str, row: Any) -> dict[str, Any]:
        out = dict(row)
        for key in _JSON[table]:
            out[key] = loads(out[key])
        return out

    def order(self, key: str) -> Optional[dict[str, Any]]:
        row = self.db.one("SELECT * FROM orders WHERE id=?", (str(key or ""),))
        if row is None:
            return None
        out = self._read("orders", row)
        out["pieces"] = [self._piece(p) for p in self.db.query("SELECT * FROM pieces WHERE order_id=? ORDER BY position", (row["id"],))]
        return out

    def _piece(self, row: Any) -> dict[str, Any]:
        held = self._read("pieces", row)
        return {**held.pop("spec"), "order": held.pop("order_id"), **{k: v for k, v in held.items() if k != "position"}}

    def live(self) -> list[dict[str, Any]]:
        """The orders with something to make now."""
        rows = self.db.query("SELECT DISTINCT o.id FROM orders o JOIN pieces p ON p.order_id=o.id WHERE o.state='open' AND p.state IN ('waiting','making') ORDER BY o.created")
        return [o for o in (self.order(r["id"]) for r in rows) if o]

    def set_piece(self, order_id: str, piece_id: str, version: Optional[int] = None, **fields: Any) -> None:
        """Write fields of a piece; :class:`Changed` when that version is no longer the one wanted."""
        with self._lock:
            row = self.db.one("SELECT version FROM pieces WHERE order_id=? AND id=?", (order_id, piece_id))
            if row is None or (version is not None and row["version"] != version):
                raise Changed()
            values = {k: dumps(v) if k in _JSON["pieces"] and v is not None else v for k, v in fields.items()}
            self.db.execute(f"UPDATE pieces SET {', '.join(f'{k}=?' for k in values)} WHERE order_id=? AND id=?", (*values.values(), order_id, piece_id))
            self.db.execute("UPDATE orders SET updated=? WHERE id=?", (time.time(), order_id))

    # -- what the crew says ---------------------------------------------------------------------------------------------------------------------------------
    def piece_ready(self, order_id: str, piece_id: str, version: int, result: dict[str, Any], checks: dict[str, Any], work: dict[str, Any]) -> None:
        self.set_piece(order_id, piece_id, version, state="ready", result=result, checks=checks, work=work, finished=time.time(), error=None, asks=None)
        order = self.order(order_id)
        piece = next(p for p in order["pieces"] if p["id"] == piece_id)
        self._place(order, result)
        self.hub.events.emit("order.piece.ready", {"order": order_id, "piece": piece_id, "title": piece["title"], "type": piece["type"], "uri": result.get("uri"), "version": version,
                                                   "ok": checks.get("ok")})
        self._settle(order)

    def piece_stopped(self, order_id: str, piece_id: str, version: int, error: dict[str, str], *, asks: Any = None, detail: str = "") -> None:
        try:
            self.set_piece(order_id, piece_id, version, state="stopped", error={**error, **({"detail": detail[:600]} if detail else {})}, asks=asks, finished=time.time())
        except Changed:
            return
        order = self.order(order_id)
        piece = next(p for p in order["pieces"] if p["id"] == piece_id)
        self.hub.events.emit("order.piece.stopped", {"order": order_id, "piece": piece_id, "title": piece["title"], "error": error.get("es"), "asks": bool(asks)})
        self._settle(order)

    def weak(self, order_id: str, piece: dict[str, Any], result: dict[str, Any], checks: dict[str, Any], tried: int) -> None:
        """A try that is not shown: it stays with the versions, with what was wrong with it."""
        why = "; ".join(n["es" if self.order(order_id)["lang"] == "es" else "en"] for n in checks["notes"] if n["ok"] is False)
        self.db.insert("versions", {"order_id": order_id, "piece": piece["id"], "version": piece["version"], "result": dumps(result), "checks": dumps(checks), "note": why[:300], "weak": 1, "ts": time.time()})

    def _settle(self, order: dict[str, Any]) -> None:
        """Say it once when nothing is left to make: how many are waiting for the person and which one stopped."""
        states = [p["state"] for p in order["pieces"]]
        by_id = {p["id"]: p for p in order["pieces"]}
        left = [p for p in order["pieces"] if p["state"] in OPEN_STATES and not self._stuck(p, by_id)]
        if left or not any(s in ("ready", "stopped") for s in states):
            return
        ready, stopped = states.count("ready"), states.count("stopped")
        self.hub.events.emit("order.done", {"order": order["id"], "title": order["title"], "ready": ready, "stopped": stopped})
        notify, es = self.hub.facet("notify"), order["lang"] == "es"
        if notify is None or time.time() - order["created"] < 60:
            return
        parts = [(f"{ready} piezas para mirar" if ready != 1 else "1 pieza para mirar") if es else (f"{ready} pieces to look at" if ready != 1 else "1 piece to look at")] if ready else []
        if stopped:
            parts.append((f"{stopped} paradas" if stopped != 1 else "1 parada") if es else (f"{stopped} stopped" if stopped != 1 else "1 stopped"))
        try:
            notify.send(order["title"], ", ".join(parts), app="hub", url=f"{str(getattr(self.hub.config, 'url', '') or '').rstrip('/')}/#orders/{order['id']}", group="orders",
                        dedupe_key=f"order:{order['id']}:{ready}:{stopped}", action={"es": "Ver la orden", "en": "See the order"}, thing=f"order:{order['id']}")
        except Exception:  # noqa: BLE001 - the pieces are there anyway
            logger.exception("could not tell that %s is ready", order["id"])

    @staticmethod
    def _stuck(piece: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> bool:
        """Whether a piece waits for one that is not going to come."""
        return any(a not in by_id or by_id[a]["state"] in ("stopped", "discarded") or OrdersFacet._stuck(by_id[a], by_id) for a in piece["after"])

    def _place(self, order: dict[str, Any], result: dict[str, Any]) -> None:
        """A piece goes to the project of what it was ordered from, on the person's desk."""
        desk = self.hub.facet("desk")
        if desk is None or not result.get("uri"):
            return
        try:
            placed = desk.desk().get("placements", {})
            home = next((placed[t["uri"]] for t in order["things"] if t.get("uri") and placed.get(t["uri"])), None)
            title = next(((t.get("project") or {}).get("title") for t in order["things"] if t.get("project")), None)
            if (home or title) and result["uri"] not in placed:
                desk.place({"uris": [result["uri"]], **({"project": home} if home else {"title": title})})
        except Exception:  # noqa: BLE001 - it is still on the desk, without a project
            logger.debug("the piece could not be placed", exc_info=True)

    # -- what is learnt ----------------------------------------------------------------------------------------------------------------------------------------------
    def noticed(self, step: str, about: str, tell: str) -> None:
        self.db.execute("INSERT INTO lessons(step, about, tell, seen, ts) VALUES (?,?,?,1,?) ON CONFLICT(step, about) DO UPDATE SET seen=seen+1, tell=excluded.tell, ts=excluded.ts",
                        (step, about, tell[:200], time.time()))

    def learnt(self, step: str, tells: list[str]) -> None:
        for tell in tells:
            self.db.execute("UPDATE lessons SET worked=worked+1, ts=? WHERE step=? AND tell=?", (time.time(), step, tell[:200]))

    def lessons(self, piece: dict[str, Any]) -> list[str]:
        """What a tool has to be told from the start, because it failed at it more than once."""
        steps = [s["step"] for s in piece["steps"]]
        if not steps:
            return []
        rows = self.db.query(f"SELECT tell FROM lessons WHERE step IN ({','.join('?' * len(steps))}) AND seen>=2 AND about<>'size' ORDER BY worked DESC, seen DESC LIMIT 3", steps)
        return [r["tell"] for r in rows]

    def learned(self) -> list[dict[str, Any]]:
        """For the page where what the house has learnt is seen and forgotten."""
        out = [{"id": f"order-answer:{r['key']}", "text": {"es": f"En las órdenes, «{r['key'].split('|')[-1]}» suele ser {loads(r['value'])}", "en": f"In orders, “{r['key'].split('|')[-1]}” is usually {loads(r['value'])}"},
                "cases": 1} for r in self.db.query("SELECT key, value FROM answers ORDER BY ts DESC LIMIT 60")]
        return out + [{"id": f"order-lesson:{r['step']}|{r['about']}", "text": {"es": f"A {r['step'].split(':')[0]} hay que decirle: {r['tell']}", "en": f"{r['step'].split(':')[0]} has to be told: {r['tell']}"},
                       "cases": r["seen"]} for r in self.db.query("SELECT * FROM lessons WHERE seen>=2 ORDER BY ts DESC LIMIT 60")]

    def forget(self, key: str) -> bool:
        what, _, rest = str(key).partition(":")
        if what == "order-answer":
            return self.db.execute("DELETE FROM answers WHERE key=?", (rest,)).rowcount > 0
        step, _, about = rest.rpartition("|")
        return what == "order-lesson" and self.db.execute("DELETE FROM lessons WHERE step=? AND about=?", (step, about)).rowcount > 0

    # -- another way -----------------------------------------------------------------------------------------------------------------------------------------------------
    def _nouns(self) -> tuple[Noun, ...]:
        return (*NOUNS, *(self._memo[2] if self._memo else ()))

    def another_route(self, order: dict[str, Any], piece: dict[str, Any], avoid: list[str]) -> Optional[str]:
        """The next best way to the same piece that does not use what is in ``avoid`` (route ids and step ids)."""
        source = self.crew._source(order, piece["from"])
        row = self._thing(source) if source else None
        if row is None:
            return None
        kind = fm.split_type(piece["type"])[0]
        noun = next((n for n in self._nouns() if n.type == kind and n.es == piece["name"]["es"]), None) or Noun((), kind, piece["name"]["es"], piece["name"]["en"], printable=piece.get("printable", False))
        want = Want(noun, piece.get("words") or "", printable=piece.get("printable", False), format=piece["export"] or "")
        planner = self._planner(Reading(order["words"], [want], [], order["params"], order["details"], order["lang"]), [{**row, "id": "t0"}], {})
        origin, rows = planner.origins["t0"], []
        for route in planner.ways(origin.holder, want.to):
            cost = planner.score(origin, want, route)
            if cost is None or not route.steps or route.id in avoid or any(s.id in avoid for s in route.steps) or cost > 4.5 or any(a["required"] for s in route.steps for a in s.entry["asks"]
                                                                                                                             if a["arg"] != words_arg(s.entry)):
                continue
            if kind not in SHOWN and noun.say and not planner.named(want, *route.steps[-1].entry["does"].values()):
                continue                                                       # any picture is a picture; not every text is the minutes
            rows.append((cost, route.id))
        return min(rows)[1] if rows else None

    # -- deciding ------------------------------------------------------------------------------------------------------------------------------------------------------------
    def _below(self, order: dict[str, Any], roots: Iterable[str]) -> list[str]:
        """The pieces that come from ``roots``, directly or not."""
        out, wave = [], set(roots)
        while wave:
            wave = {p["id"] for p in order["pieces"] if p["id"] not in out and p["id"] not in roots and set(p["after"]) & (wave | set(out))}
            out += sorted(wave)
        return out

    def _remember(self, order: dict[str, Any], piece_ids: Iterable[str]) -> str:
        """What a decision is about to change, so it can be undone."""
        ids = list(dict.fromkeys(piece_ids))
        rows = [dict(r) for r in self.db.query(f"SELECT * FROM pieces WHERE order_id=? AND id IN ({','.join('?' * len(ids))})", (order["id"], *ids))]
        row = dict(self.db.one("SELECT * FROM orders WHERE id=?", (order["id"],)))
        token = secrets.token_hex(6)
        self.db.insert("undo", {"id": token, "order_id": order["id"], "rows": dumps(rows), "order_row": dumps(row), "ts": time.time()})
        self.db.execute("DELETE FROM undo WHERE ts<?", (time.time() - 30 * 86400,))
        return token

    @staticmethod
    def _with_args(piece: dict[str, Any]) -> str:
        return dumps({**(piece.get("checks") or {}), "args": piece.get("args") or {}})

    def _again(self, order: dict[str, Any], piece_ids: Iterable[str], note: str = "") -> None:
        """Make some pieces again; what they were stays as an earlier version."""
        by_id = {p["id"]: p for p in order["pieces"]}
        for key in piece_ids:
            piece = by_id[key]
            if piece.get("result"):
                self.db.insert("versions", {"order_id": order["id"], "piece": key, "version": piece["version"], "result": dumps(piece["result"]), "checks": self._with_args(piece),
                                            "note": note[:300], "ts": time.time()})
            self.db.execute("UPDATE pieces SET state='waiting', version=version+1, result=NULL, checks=NULL, error=NULL, asks=NULL, work='{}', behind=NULL, started=NULL, finished=NULL, decided=NULL "
                            "WHERE order_id=? AND id=?", (order["id"], key))

    def _changed(self, order_id: str, what: str, **more: Any) -> None:
        self.db.execute("UPDATE orders SET updated=? WHERE id=?", (time.time(), order_id))
        self.hub.events.emit("order.changed", {"order": order_id, "what": what, **more})
        self.crew.wake()

    def _pick(self, order: dict[str, Any], asked: Any) -> list[dict[str, Any]]:
        ids = [asked] if isinstance(asked, str) else asked if isinstance(asked, list) else []
        return [p for p in order["pieces"] if p["id"] in ids or ("all" in ids and p["state"] == "ready")]

    def listener(self, order: dict[str, Any], piece: dict[str, Any]) -> Optional[dict[str, Any]]:
        """The piece that hears what is said of this one: itself, or the nearest it came from whose tool takes words."""
        by_id = {p["id"]: p for p in order["pieces"]}
        while piece is not None:
            if piece["says"]:
                return piece
            piece = by_id.get(piece["from"].get("piece") or "")
        return None

    def _spec(self, order_id: str, piece_id: str, args: dict[str, Any]) -> dict[str, Any]:
        """What a piece is made with, with other values."""
        spec = loads(self.db.scalar("SELECT spec FROM pieces WHERE order_id=? AND id=?", (order_id, piece_id)), {})
        return {**spec, "args": {**(spec.get("args") or {}), **args}}

    @staticmethod
    def _picked(piece: dict[str, Any], values: dict[str, Any]) -> tuple[dict[str, Any], str]:
        """The values a person chose among what a piece's tools ask for, those that change something, and how that reads."""
        new, said = {}, []
        for offer in piece.get("offers") or []:
            if offer["arg"] not in values:
                continue
            value, options = values[offer["arg"]], {str(o.get("value", o.get("id")) if isinstance(o, dict) else o): o for o in offer.get("options") or []}
            if value in (None, "") or options and str(value) not in options:
                continue
            option = options.get(str(value))
            value = option.get("value", option.get("id")) if isinstance(option, dict) else option if options else value
            if value != (piece.get("args") or {}).get(offer["arg"], offer.get("default")):
                new[offer["arg"]] = value
                said.append((offer["label"], option.get("label") if isinstance(option, dict) else str(value)))
        read_ = lambda x, lang: str(x.get(lang) or x.get("es") if isinstance(x, dict) else x)  # noqa: E731
        lang = piece.get("lang") or "es"
        return new, ", ".join(f"{read_(label, lang)}: {read_(value, lang)}" for label, value in said)

    @staticmethod
    def measured(order: dict[str, Any], piece: dict[str, Any], note: str) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
        """A measure or a choice said of a piece («de 12 cm», «of 20 seconds», «from behind») goes to the nearest step that asks for it: ``(piece, values)``."""
        given = read(note).params
        by_id = {p["id"]: p for p in order["pieces"]}
        while piece is not None:
            old, choices = piece.get("args") or {}, piece.get("choices") or {}
            new = {arg: v for arg in {**old, **choices} if (v := chosen(choices.get(arg), note) if arg in choices else value_for(arg, given)) is not None and v != old.get(arg)}
            if new:
                return piece, new
            piece = by_id.get(piece["from"].get("piece") or "")
        return None

    def decide(self, args: dict[str, Any], by: str = "person") -> dict[str, Any]:
        """``{id, pieces, decision: keep | discard | change | again, note?, values?}``. ``change`` says what has to be otherwise, in words or among a piece's ``offers``."""
        order, decision = self.order(args.get("id") or args.get("order")), str(args.get("decision") or "")
        if order is None:
            return _no("Esa orden no existe", "That order does not exist", 404)
        pieces = self._pick(order, args.get("pieces") or args.get("piece"))
        if not pieces:
            return _no("Di qué pieza", "Say which piece")
        settled = {"keep": "kept", "discard": "discarded"}.get(decision)
        if settled and all(p["state"] == settled for p in pieces):       # said twice: undoing once has to be enough
            last = self.db.scalar("SELECT id FROM undo WHERE order_id=? ORDER BY ts DESC LIMIT 1", (order["id"],))
            return {**self.view(order["id"]), "undo": last, "did": decision, "on": [p["id"] for p in pieces], "also": []}
        note, ids, also = " ".join(str(args.get("note") or "").split())[:600], [p["id"] for p in pieces], []
        with self._lock, self.db.tx():
            if decision == "keep":
                late = [p for p in pieces if p["state"] != "ready" and p["state"] != "kept"]
                if late:
                    return _no(f"«{late[0]['title']}» aún no ha salido", f"“{late[0]['title']}” is not out yet", 409)
                token = self._remember(order, ids)
                for key in ids:
                    self.db.execute("UPDATE pieces SET state='kept', decided=? WHERE order_id=? AND id=?", (time.time(), order["id"], key))
            elif decision == "discard":
                also = [k for k in self._below(order, ids) if next(p for p in order["pieces"] if p["id"] == k)["state"] not in ("kept", "discarded")
                        and next(p for p in order["pieces"] if p["id"] == k)["from"].get("piece") in {*ids, *also}]
                token = self._remember(order, [*ids, *also])
                for key in [*ids, *also]:
                    self.db.execute("UPDATE pieces SET state='discarded', version=version+1, decided=? WHERE order_id=? AND id=?", (time.time(), order["id"], key))
            elif decision in ("change", "again"):
                piece = pieces[0]
                target, exact, said = piece, None, note
                values, picked = self._picked({**piece, "lang": order["lang"]}, args["values"]) if decision == "change" and isinstance(args.get("values"), dict) else ({}, "")
                if decision == "change" and not note and not values:
                    return _no("Di qué cambia", "Say what changes")
                if decision == "change" and note:
                    exact, said = self.measured(order, piece, note), ". ".join(x for x in (note, picked) if x)
                    target = exact[0] if exact and not details_in(note) and len(note.split()) <= 6 else self.listener(order, piece) or (exact[0] if exact else piece if values else None)
                    if target is None:
                        origin = next((t for t in order["things"] if t["id"] == piece["from"].get("thing")), None)
                        name = (origin or {}).get("title") or ""
                        return _no(f"Quien lo hace no admite indicaciones. Cambia «{name}» y vuelve a hacerla" if name else "Quien lo hace no admite indicaciones",
                                   f"What makes it takes no directions. Change “{name}” and make it again" if name else "What makes it takes no directions", 409, reason="nobody_listens",
                                   **({"origin": {k: origin[k] for k in ("uri", "title") if origin.get(k)}} if origin else {}))
                elif values:
                    said = picked
                if exact and exact[0]["id"] not in (target["id"], *self._below(order, [target["id"]])):
                    target = exact[0]
                also = [k for k in self._below(order, [target["id"]]) if next(p for p in order["pieces"] if p["id"] == k)["state"] != "discarded"]
                token = self._remember(order, [target["id"], *also, *(p["id"] for p in order["pieces"])])
                for changed, new in (*((exact,) if exact else ()), *(((piece, values),) if values else ())):
                    self.db.execute("UPDATE pieces SET spec=? WHERE order_id=? AND id=?", (dumps(self._spec(order["id"], changed["id"], new)), order["id"], changed["id"]))
                if note:
                    self._note(order, target, piece, note)
                    for other in order["pieces"] if not exact or target is not exact[0] else ():                              # the rest of the same subject does not carry it: said, not done
                        if other["id"] not in (target["id"], *also) and other["state"] in ("ready", "kept") and other["says"] and self._subject(order, other) == self._subject(order, target):
                            self.db.execute("UPDATE pieces SET behind=? WHERE order_id=? AND id=?", (dumps({"note": note}), order["id"], other["id"]))
                self._again(order, [target["id"], *also], said)
                ids = [target["id"]]
            else:
                return _no("La decisión es conservar, descartar o cambiar", "The decision is keep, discard or change")
        self._changed(order["id"], decision, pieces=[*ids, *also], by=by)
        return {**self.view(order["id"]), "undo": token, "did": decision, "on": ids, "also": also}

    def _subject(self, order: dict[str, Any], piece: dict[str, Any]) -> str:
        by_id = {p["id"]: p for p in order["pieces"]}
        while piece["from"].get("piece") in by_id:
            piece = by_id[piece["from"]["piece"]]
        return piece["from"].get("thing") or "words"

    def _note(self, order: dict[str, Any], target: dict[str, Any], said_of: dict[str, Any], note: str) -> None:
        """Write what the person said where it will be read, and take from it what nothing may lose from now on."""
        notes = [*(target.get("notes") or []), {"text": note, "at": time.time(), "of": said_of["id"]}]
        self.db.execute("UPDATE pieces SET notes=? WHERE order_id=? AND id=?", (dumps(notes), order["id"], target["id"]))
        details = list(order["details"])
        for new in details_in(note):
            new.pop("at", None)
            same = next((i for i, d in enumerate(details) if (d.get("of") and d.get("of") == new.get("of")) or fold(d["text"]) == fold(new["text"])), None)
            if same is not None:                                               # the dress is blue now, no longer red
                old = details[same]
                details[same] = {**new, "was": [*(old.get("was") or []), *([old["text"]] if fold(old["text"]) != fold(new["text"]) else [])]}
            else:
                details.append(new)
        self.db.execute("UPDATE orders SET details=? WHERE id=?", (dumps(details[:16]), order["id"]))

    def restore(self, args: dict[str, Any]) -> dict[str, Any]:
        """Take an earlier version of a piece back. What came from the other is made again from this one."""
        order = self.order(args.get("id") or args.get("order"))
        row = self.db.one("SELECT * FROM versions WHERE id=? AND order_id=?", (args.get("version"), order["id"])) if order else None
        if row is None:
            return _no("Esa versión ya no está", "That version is no longer there", 404)
        piece = next(p for p in order["pieces"] if p["id"] == row["piece"])
        with self._lock, self.db.tx():
            below = [k for k in self._below(order, [piece["id"]]) if next(p for p in order["pieces"] if p["id"] == k)["state"] != "discarded"]
            token = self._remember(order, [piece["id"], *below])
            if piece.get("result"):
                self.db.insert("versions", {"order_id": order["id"], "piece": piece["id"], "version": piece["version"], "result": dumps(piece["result"]), "checks": self._with_args(piece), "ts": time.time()})
            checks, spec = loads(row["checks"], {}), self._spec(order["id"], piece["id"], {})
            spec["args"] = checks.pop("args", spec["args"])                      # it comes back with the view or the height it was made with
            self.db.execute("UPDATE pieces SET state='ready', version=version+1, spec=?, result=?, checks=?, error=NULL, asks=NULL, behind=NULL, started=NULL, finished=?, decided=NULL WHERE order_id=? AND id=?",
                            (dumps(spec), row["result"], dumps(checks), time.time(), order["id"], piece["id"]))
            self._again(order, below)
        self._changed(order["id"], "restore", pieces=[piece["id"], *below])
        return {**self.view(order["id"]), "undo": token}

    def undo(self, args: dict[str, Any]) -> dict[str, Any]:
        """Put back what the last decision changed. What was made meanwhile is dropped, not deleted from its app."""
        token = str(args.get("undo") or "")
        row = self.db.one("SELECT * FROM undo WHERE id=?", (token,)) if token else self.db.one("SELECT * FROM undo WHERE order_id=? ORDER BY ts DESC LIMIT 1", (str(args.get("id") or ""),))
        if row is None:
            return _no("Ya no se puede deshacer", "It can no longer be undone", 404)
        with self._lock, self.db.tx():
            for old in loads(row["rows"], []):
                now = self.db.scalar("SELECT version FROM pieces WHERE order_id=? AND id=?", (old["order_id"], old["id"])) or 0
                keep = {k: v for k, v in old.items() if k not in ("order_id", "id", "version")}
                keep["state"] = "waiting" if old["state"] == "making" else old["state"]
                version = now + 1 if now != old["version"] or old["state"] == "making" else old["version"]      # whatever was being made for the other one no longer counts
                self.db.execute(f"UPDATE pieces SET {', '.join(f'{k}=?' for k in keep)}, version=? WHERE order_id=? AND id=?", (*keep.values(), version, old["order_id"], old["id"]))
                if old.get("result"):                                       # it is the current one again, not an earlier one
                    self.db.execute("DELETE FROM versions WHERE order_id=? AND piece=? AND ts>=? AND result=?", (old["order_id"], old["id"], row["ts"], old["result"]))
            before = loads(row["order_row"])
            self.db.execute("UPDATE orders SET details=?, state=?, title=? WHERE id=?", (before["details"], before["state"], before["title"], row["order_id"]))
            self.db.execute("DELETE FROM undo WHERE id=?", (row["id"],))
        self._changed(row["order_id"], "undo")
        return self.view(row["order_id"])

    def answer(self, args: dict[str, Any]) -> dict[str, Any]:
        """Give a stopped piece what it asked for: ``{id, piece, args}``."""
        order = self.order(args.get("id") or args.get("order"))
        piece = next((p for p in (order or {}).get("pieces", ()) if p["id"] == args.get("piece")), None)
        given = args.get("args")
        if piece is None or not isinstance(given, dict):
            return _no("Di qué pieza y qué dato", "Say which piece and which detail")
        with self._lock, self.db.tx():
            spec = loads(self.db.scalar("SELECT spec FROM pieces WHERE order_id=? AND id=?", (order["id"], piece["id"])))
            spec["args"] = {**(spec.get("args") or {}), **given}
            self.db.execute("UPDATE pieces SET spec=? WHERE order_id=? AND id=?", (dumps(spec), order["id"], piece["id"]))
            for key, value in given.items():
                step = next((s["step"] for s in spec["steps"]), "")
                self.db.execute("INSERT OR REPLACE INTO answers(key, value, ts) VALUES (?,?,?)", (f"{step}|{key}", dumps(value), time.time()))
            self._again(order, [piece["id"]])
        self._changed(order["id"], "answer", pieces=[piece["id"]])
        return self.view(order["id"])

    def pause(self, args: dict[str, Any]) -> dict[str, Any]:
        order = self.order(args.get("id") or args.get("order"))
        if order is None:
            return _no("Esa orden no existe", "That order does not exist", 404)
        state = "paused" if args.get("paused", True) else "open"
        self.db.execute("UPDATE orders SET state=? WHERE id=?", (state, order["id"]))
        self._changed(order["id"], state)
        return self.view(order["id"])

    def edit(self, args: dict[str, Any]) -> dict[str, Any]:
        """Its title, or put it away (``archived``): the pieces stay where they are."""
        order = self.order(args.get("id") or args.get("order"))
        if order is None:
            return _no("Esa orden no existe", "That order does not exist", 404)
        token = self._remember(order, [])
        if str(args.get("title") or "").strip():
            self.db.execute("UPDATE orders SET title=? WHERE id=?", (" ".join(str(args["title"]).split())[:200], order["id"]))
        if isinstance(args.get("archived"), bool):
            self.db.execute("UPDATE orders SET state=? WHERE id=?", ("archived" if args["archived"] else "open", order["id"]))
        self._changed(order["id"], "edit")
        return {**self.view(order["id"]), "undo": token}

    # -- looking ------------------------------------------------------------------------------------------------------------------------------------------------------------------
    def _open(self, result: dict[str, Any]) -> Optional[str]:
        if result.get("uri"):
            opener = self.hub.facet("open_uri")
            try:
                return ((opener.resolve(result["uri"], lookup_memory=False) if opener else {}) or {}).get("url")
            except Exception:  # noqa: BLE001
                return None
        return result.get("url")

    def _result(self, order_id: str, piece: dict[str, Any], result: Optional[dict[str, Any]], version: Optional[int] = None) -> Optional[dict[str, Any]]:
        if not result:
            return None
        out = {k: result[k] for k in ("uri", "type", "title", "app", "kind", "revision", "name", "url") if result.get(k)}
        out["open"] = self._open(result)
        spot = f"order={quote(order_id)}&piece={quote(piece['id'])}" + (f"&version={version}" if version else "") + self._stamp(result)
        out["preview"] = f"{ROUTE}/preview?{spot}"
        if not result.get("uri") and result.get("path"):
            out["file"] = f"{ROUTE}/file?{spot}"
        elif result.get("uri"):
            row = self.materials._kept(fm.parse_uri(result["uri"])) if fm.parse_uri(result["uri"]) else None
            out["title"] = (row or {}).get("title") or out.get("title")
            out["formats"] = json.loads(row["formats"]) if row and row.get("formats") else []
        return out

    @staticmethod
    def _stamp(result: dict[str, Any]) -> str:
        """What tells an address from that of another version of the same piece, which a window may have kept."""
        return f"&t={zlib.crc32(dumps(result).encode()):08x}"

    def _progress(self, piece: dict[str, Any]) -> Optional[dict[str, Any]]:
        if piece["state"] != "making":
            return None
        work = piece.get("work") or {}
        job = (work.get("jobs") or {}).get(work.get("stage") or "main")
        shown = self.crew.runner.conversion(job) if job else {}
        now = next((s for s in shown.get("steps") or [] if s["state"] not in ("done",)), None)
        spent = time.time() - (piece.get("started") or time.time())
        stage = {"check": {"es": "La mira antes de enseñarla", "en": "Looks at it before showing it"}}.get(work.get("stage"))
        return {"step": stage or (now or {}).get("does") or {"es": "Empieza", "en": "Starting"}, "app_name": (now or {}).get("app_name"), "spent_s": round(spent), "try": work.get("try", 1),
                "part": 0.97 if stage else round(min(0.95, spent / max(1.0, piece["seconds"] * work.get("try", 1))), 3)}

    def view(self, key: str) -> dict[str, Any]:
        order = self.order(key)
        if order is None:
            return _no("Esa orden no existe", "That order does not exist", 404)
        by_id = {p["id"]: p for p in order["pieces"]}
        now = {t["id"]: (self.materials._kept(fm.parse_uri(t["uri"])) or {}) for t in order["things"] if t.get("uri") and fm.parse_uri(t["uri"])}
        versions: dict[str, list[dict[str, Any]]] = {}
        for v in self.db.query("SELECT * FROM versions WHERE order_id=? ORDER BY id DESC", (order["id"],)):
            versions.setdefault(v["piece"], []).append({"id": v["id"], "version": v["version"], "note": v["note"], "weak": bool(v["weak"]), "at": v["ts"],
                                                        "result": self._result(order["id"], by_id.get(v["piece"], {"id": v["piece"]}), loads(v["result"]), v["id"])})
        pieces = []
        for p in order["pieces"]:
            hears = self.listener(order, p)
            old = [t["title"] for t in order["things"] if t["id"] in (p.get("made_from") or {}) and now.get(t["id"], {}).get("revision") and p["made_from"][t["id"]] and
                   now[t["id"]]["revision"] != p["made_from"][t["id"]]] if p["state"] in ("ready", "kept") else []
            held = (p.get("work") or {}).get("hold") if p["state"] == "waiting" else None
            pieces.append({"held": held["why"] if held else None, **{k: p.get(k) for k in ("id", "name", "title", "type", "of", "implicit", "from", "adds", "after", "level", "words", "app", "app_name", "does", "machine", "seconds", "time",
                                                    "state", "version", "started", "finished", "error", "asks", "behind", "printable", "args")},
                           "steps": [{k: s[k] for k in ("app", "app_name", "tool", "does", "time")} for s in p["steps"]], "checks": {k: v for k, v in (p.get("checks") or {}).items() if k != "measures"} or None,
                           "notes": p.get("notes") or [], "result": self._result(order["id"], p, p.get("result")), "progress": self._progress(p), "versions": versions.get(p["id"], []),
                           "hears": {"piece": hears["id"], "title": hears["title"]} if hears else None, "outdated": old, "stuck": p["state"] == "waiting" and self._stuck(p, by_id),
                           "offers": [{**o, "value": (p.get("args") or {}).get(o["arg"], o.get("default"))} for o in p.get("offers") or []],
                           "left_out": [w["n"] for w in (p.get("work") or {}).get("left_out") or []]})
        last = self.db.one("SELECT id FROM undo WHERE order_id=? ORDER BY ts DESC LIMIT 1", (order["id"],))
        return {"ok": True, "order": {**{k: order[k] for k in ("id", "title", "words", "lang", "kind", "details", "missing", "project", "by", "created", "updated")},
                                      "state": self._state(order), "pieces": pieces,
                                      "things": [{**t, **({"preview": f"{ROUTE}/preview?order={order['id']}&piece={t['id']}"} if t.get("path") and not t.get("uri") else {})} for t in self._shown_things(order["things"])],
                                      "left_s": self._left(order), "undo": last["id"] if last else None,
                                      **self._counts(order)}}

    def _counts(self, order: dict[str, Any]) -> dict[str, Any]:
        states = [p["state"] for p in order["pieces"]]
        return {"total": sum(1 for s in states if s != "discarded"), "made": sum(1 for s in states if s in ("ready", "kept")), "ready": states.count("ready"), "kept": states.count("kept"),
                "making": states.count("making"), "stopped": states.count("stopped")}

    def _state(self, order: dict[str, Any]) -> str:
        """``working``, ``deciding`` (all is made, the person has to look), ``stopped``, ``paused``, ``done`` or ``archived``."""
        if order["state"] != "open":
            return order["state"]
        by_id = {p["id"]: p for p in order["pieces"]}
        states = {p["state"] for p in order["pieces"]}
        if any(p["state"] in OPEN_STATES and not self._stuck(p, by_id) for p in order["pieces"]):
            return "working"
        return "deciding" if "ready" in states else "stopped" if "stopped" in states else "done"

    def _left(self, order: dict[str, Any]) -> float:
        """How long the longest chain still has."""
        done, by_id = {}, {p["id"]: p for p in order["pieces"]}
        for p in sorted(order["pieces"], key=lambda p: p["level"]):
            spent = time.time() - p["started"] if p["state"] == "making" and p.get("started") else 0.0
            own = 0.0 if p["state"] not in OPEN_STATES or self._stuck(p, by_id) else max(2.0, p["seconds"] - spent)
            done[p["id"]] = own + max((done.get(a, 0.0) for a in p["after"]), default=0.0)
        return round(max(done.values(), default=0.0), 1)

    def orders(self, *, archived: bool = False, limit: int = 60) -> dict[str, Any]:
        rows = self.db.query("SELECT id FROM orders WHERE (state='archived')=? ORDER BY updated DESC LIMIT ?", (int(archived), max(1, min(300, limit))))
        out = []
        for r in rows:
            order = self.order(r["id"])
            shown = [p for p in order["pieces"] if p.get("result") and p["state"] in ("ready", "kept")]
            out.append({**{k: order[k] for k in ("id", "title", "words", "kind", "created", "updated")}, "state": self._state(order), "left_s": self._left(order), **self._counts(order),
                        "shows": [{"piece": p["id"], "title": p["title"], "type": p["type"], "uri": p["result"].get("uri"), "preview": f"{ROUTE}/preview?order={r['id']}&piece={p['id']}{self._stamp(p['result'])}"} for p in shown[:6]]
                        or [{"title": t["title"], "type": t["type"], "uri": t["uri"], "preview": f"/api/things/preview?uri={quote(t['uri'], safe='')}"} for t in order["things"] if t.get("uri")][:1]})
        body = json.dumps(out, ensure_ascii=False)
        return {"ok": True, "orders": out, "ready": sum(o["ready"] for o in out), "making": sum(o["making"] for o in out), "stopped": sum(o["stopped"] for o in out),
                "version": hashlib.sha1(body.encode()).hexdigest()[:16]}

    def waiting(self) -> list[dict[str, Any]]:
        """What waits for the person, one row per piece: for the desk and for whoever joins what needs a decision."""
        out = []
        for r in self.db.query("SELECT DISTINCT o.id FROM orders o JOIN pieces p ON p.order_id=o.id WHERE o.state<>'archived' AND p.state IN ('ready','stopped') ORDER BY o.updated DESC LIMIT 60"):
            order = self.order(r["id"])
            for p in order["pieces"]:
                if p["state"] not in ("ready", "stopped") or (p["implicit"] and p["state"] == "ready"):
                    continue
                stopped = p["state"] == "stopped"
                text = p["error"] if stopped and p.get("error") else {"es": f"{p['name']['es']}, de «{order['title']}»", "en": f"{p['name']['en']}, from “{order['title']}”"}
                out.append({"id": f"order:{order['id']}:{p['id']}", "kind": "question" if p.get("asks") else "piece", "app": "hub", "uri": (p.get("result") or {}).get("uri"), "title": p["title"],
                            "text": {k: text.get(k, "") for k in ("es", "en")}, "at": p.get("finished") or order["updated"], "expires": None, "type": p["type"], "stopped": stopped,
                            "actions": ["answer"] if p.get("asks") else ["again"] if stopped else ["keep", "discard", "change"],
                            "ref": {"order": order["id"], "piece": p["id"], "title": order["title"], "url": f"/#orders/{order['id']}", "preview": f"{ROUTE}/preview?order={order['id']}&piece={p['id']}" + (self._stamp(p["result"]) if p.get("result") else "")}})
        return out

    # -- previews of what is no app's --------------------------------------------------------------------------------------------------------------------------------------
    def _held(self, order_id: str, piece_id: str, version: Any = None) -> Optional[dict[str, Any]]:
        if version:
            raw = self.db.scalar("SELECT result FROM versions WHERE id=? AND order_id=?", (version, order_id))
        else:
            raw = self.db.scalar("SELECT result FROM pieces WHERE order_id=? AND id=?", (order_id, piece_id))
            if raw is None:                                                  # what it is made from: a file or a text that is no app's thing
                return next((t for t in loads(self.db.scalar("SELECT things FROM orders WHERE id=?", (order_id,)), []) if t["id"] == piece_id), None)
        return loads(raw)

    def _blocks(self, result: dict[str, Any]) -> list[dict[str, Any]]:
        path, base = result.get("path"), fm.split_type(result.get("type") or "data")[0]
        if result.get("url"):
            return [fm.link(result["url"], result.get("title") or "")]
        if not path or not os.path.isfile(path):
            return [fm.text(result.get("text") or "")] if result.get("text") else []
        make = {"image": fm.image, "audio": fm.audio, "video": fm.video, "mesh": fm.mesh, "document": fm.document, "table": fm.table_file}.get(base)
        if base == "document" and not path.lower().endswith(".pdf"):
            make = None
        if make and not (base == "table" and not path.lower().endswith((".csv", ".tsv"))):
            return [make(path)]
        if fm.is_textual(result.get("type") or ""):
            return [fm.text(Path(path).read_text(encoding="utf-8-sig", errors="replace"), format="markdown" if result["type"].endswith("markdown") else "plain")]
        return [fm.facts([({"es": "Archivo", "en": "File"}, os.path.basename(path)), ({"es": "Tamaño", "en": "Size"}, f"{os.path.getsize(path) / 1e6:.1f} MB")])]

    def preview(self, order_id: str, piece_id: str, version: Any = None) -> dict[str, Any]:
        result = self._held(order_id, piece_id, version)
        if not result:
            return _no("Aún no ha salido", "It is not out yet", 404)
        if result.get("uri"):
            return self.materials.preview(result["uri"])
        blocks = self._blocks(result)
        spot = f"order={quote(order_id)}&piece={quote(piece_id)}" + (f"&version={version}" if version else "") + self._stamp(result)
        return {"ok": True, "v": fm.VERSION, "title": result.get("title") or "", "type": result.get("type") or "data", "revision": result.get("revision") or "",
                "blocks": [self._served(b, spot, str(i)) for i, b in enumerate(blocks)]}

    @staticmethod
    def _served(block: dict[str, Any], spot: str, at: str) -> dict[str, Any]:
        """A block with the files it names as addresses of this facet."""
        out = {}
        for key, value in block.items():
            if key == "file":
                out["src"] = f"{ROUTE}/asset?{spot}&n={at}"
            elif isinstance(value, dict) and value.get("file"):
                out[key] = f"{ROUTE}/asset?{spot}&n={at}.{key}"
            else:
                out[key] = value
        return out

    def asset(self, order_id: str, piece_id: str, version: Any, at: str, range_: str) -> Any:
        result = self._held(order_id, piece_id, version)
        blocks = self._blocks(result) if result else []
        index, _, inner = at.partition(".")
        if not index.isdigit() or int(index) >= len(blocks):
            return _no("No está", "Not found", 404)
        block = blocks[int(index)]
        path = (block.get(inner) or {}).get("file") if inner else block.get("file")
        return self._bytes(path, None, range_)

    def file(self, order_id: str, piece_id: str, version: Any = None) -> Any:
        result = self._held(order_id, piece_id, version)
        return self._bytes((result or {}).get("path"), (result or {}).get("name") or os.path.basename((result or {}).get("path") or "x"), "")

    @staticmethod
    def _bytes(path: Optional[str], name: Optional[str], range_: str) -> Any:
        if not path or not os.path.isfile(path):
            return _no("No está", "Not found", 404)
        size, kind = os.path.getsize(path), fm.mime_of(fm.type_of_file(path)) if "/" in fm.type_of_file(path) else "application/octet-stream"
        headers = {"Accept-Ranges": "bytes", **({"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"} if name else {})}
        match = re.fullmatch(r"bytes=(\d+)-(\d*)", range_ or "")
        with open(path, "rb") as fh:
            if not match:
                return Reply(body=fh.read(), content_type=kind, headers=headers)
            first = int(match.group(1))
            last = min(size - 1, int(match.group(2)) if match.group(2) else first + 8 * 1024 * 1024 - 1)
            if first > last:
                return Reply(status=416, body=b"", headers={"Content-Range": f"bytes */{size}"})
            fh.seek(first)
            return Reply(status=206, body=fh.read(last - first + 1), content_type=kind, headers={**headers, "Content-Range": f"bytes {first}-{last}/{size}"})

    # -- orders that are usually given --------------------------------------------------------------------------------------------------------------------------------------------
    def kinds(self) -> dict[str, Any]:
        """The usual orders, each with things of the person that fit."""
        out, made = [], self._made()
        for kind in KINDS:
            rows = self.materials.things(type_=",".join(kind["of"]), app=kind.get("app", ""), limit=30)["things"]
            fits = sorted((r for r in rows if not kind.get("kinds") or r["kind"] in kind["kinds"]), key=lambda r: r["uri"] in made)
            chosen = [r["uri"] for r in fits[:kind.get("many", 1)]]
            out.append({"id": kind["id"], "name": kind["name"], "words": kind["words"], "of": kind["of"], "many": kind.get("many", 1), "things": chosen,
                        "with": [{k: r[k] for k in ("uri", "title", "app_name", "type")} for r in fits[:6]]})
        return {"ok": True, "kinds": out}

    # -- HTTP ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        path = req.path[len(ROUTE):]
        if path == "":
            return self.orders(archived=req.q_bool("archived"), limit=req.q_int("limit", 60))
        if path == "/one":
            return self.view(req.q("id") or "")
        if path == "/waiting":
            rows = self.waiting()
            return {"ok": True, "waiting": rows, "count": len(rows)}
        if path == "/kinds":
            self.warm()
            return self.kinds()
        if path == "/preview":
            return self.preview(req.q("order") or "", req.q("piece") or "", req.q("version"))
        if path == "/asset":
            return self.asset(req.q("order") or "", req.q("piece") or "", req.q("version"), req.q("n") or "0", str((req.headers or {}).get("Range") or ""))
        if path == "/file":
            return self.file(req.q("order") or "", req.q("piece") or "", req.q("version"))
        return None

    def post(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        body, who = req.body if isinstance(req.body, dict) else {}, str(req.caller() or "hub")
        who = "person" if who == "ui" else who
        actions = {"": lambda: self.begin(body, by=who), "/plan": lambda: self.plan(body), "/decide": lambda: self.decide(body, by=who), "/answer": lambda: self.answer(body),
                   "/pause": lambda: self.pause(body), "/restore": lambda: self.restore(body), "/undo": lambda: self.undo(body), "/edit": lambda: self.edit(body)}
        run = actions.get(req.path[len(ROUTE):])
        return run() if run else None

    # -- tools --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        def tool(name: str, description: str, props: dict[str, Any], required: tuple[str, ...] = (), read_only: bool = True) -> dict[str, Any]:
            return {"name": name, "description": description, "inputSchema": {"type": "object", "properties": props, "additionalProperties": False, **({"required": list(required)} if required else {})},
                    **({"annotations": {"readOnlyHint": True}} if read_only else {})}
        text = {"type": "string"}
        order = {"id": {"type": "string", "description": "The order, as hub_orders gives it."}}
        ask = {"words": {"type": "string", "description": "What should come out, in the person's own words, whole."},
               "things": {"type": "array", "items": {"anyOf": [text, {"type": "object"}]}, "description": "What is in front: hoard:// addresses, file paths, web addresses or {text}."},
               "answers": {"type": "object", "description": "Answers to the plan's questions, by id."}, "drop": {"type": "array", "items": text, "description": "Pieces of the plan to leave out."},
               "lang": {"type": "string", "enum": ["es", "en"]}}
        return [
            tool("hub_order_start", "Order several pieces at once and have them made: art, video, 3D models, renders, figures to print, presentations, books / encargar en grande.\n"
                 "Give the person's sentence as it is and what is in front; the Hub splits it into pieces, works out which app makes each and out of what, and runs them in parallel, "
                 "checking each one. Nothing needs approval first: every piece is new and is kept or discarded later. A person or place called by its name is found. Example: "
                 "{\"words\": \"haz el retrato de Odila Brenn, su modelo 3D y una figura para imprimir a partir del modelo\"}. Keywords: haced, encargo, producción, tráiler, figura, maqueta, "
                 "arte de este personaje, a partir de.", {**ask, "title": text}, ("words",), read_only=False),
            tool("hub_order_plan", "What an order would give, without starting it: pieces, what each comes from, which app, how long, on which machine, what is left to decide / plan de una orden.\n"
                 "think=true also asks the language model when the sentence is not clear.", {**ask, "think": {"type": "boolean"}}, ("words",)),
            tool("hub_orders", "The orders under way and the finished ones, with how many pieces are out and how many wait for the person / cómo van los encargos.", {"archived": {"type": "boolean"}, "limit": {"type": "integer", "minimum": 1, "maximum": 100}}),
            tool("hub_order", "One order: every piece with its state, what it was made from, its checks, its address, earlier versions and why it stopped / ver una orden.", order, ("id",)),
            tool("hub_order_decide", "Keep or discard pieces, or say what has to change / conservar, descartar o «así no».\nchange needs note («older», «the dress red»): it goes to the piece that can hear it "
                 "and only what comes from it is made again; the earlier version stays. values picks among the piece's offers ({\"view\": \"top\"}) instead of words. again repeats a piece as it was "
                 "asked. Answers undo.",
                 {**order, "pieces": {"type": "array", "items": text, "description": "Piece ids, or [\"all\"] for everything ready."}, "decision": {"type": "string", "enum": ["keep", "discard", "change", "again"]}, "note": text, "values": {"type": "object"}},
                 ("id", "pieces", "decision"), read_only=False),
            tool("hub_order_undo", "Undo the last decision on an order / deshacer.", {**order, "undo": text}, read_only=False),
            tool("hub_order_answer", "Give a stopped piece the detail it asked for (asks) / contestar lo que falta.", {**order, "piece": text, "args": {"type": "object"}}, ("id", "piece", "args"), read_only=False),
            tool("hub_order_pause", "Stop an order after what is being made now, or go on with it (paused=false) / pausar o seguir otro día.", {**order, "paused": {"type": "boolean", "default": True}}, ("id",), read_only=False),
        ]

    def handlers(self) -> dict[str, Any]:
        def clean(answer: dict[str, Any]) -> dict[str, Any]:
            answer.pop("status", None)
            return answer
        return {
            "hub_order_start": lambda a: clean(self.begin(a, by="agent")), "hub_order_plan": lambda a: clean(self.plan(a)),
            "hub_orders": lambda a: self.orders(archived=a.get("archived") is True, limit=a.get("limit") or 30), "hub_order": lambda a: clean(self.view(a.get("id") or "")),
            "hub_order_decide": lambda a: clean(self.decide(a, by="agent")), "hub_order_undo": lambda a: clean(self.undo(a)), "hub_order_answer": lambda a: clean(self.answer(a)),
            "hub_order_pause": lambda a: clean(self.pause(a)),
        }


__all__ = ["OrdersFacet"]
