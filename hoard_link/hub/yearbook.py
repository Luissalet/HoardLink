"""The yearbook: a stretch of the person's life told with their own things (facet ``yearbook``).

A year, a month, a project, «since I began the novel». The person chooses which apps count before anything is shown, the apps
say what they remember (:mod:`yearbook_gather`), an editor chooses and writes (:mod:`yearbook_edit`), and the result is a book to
leaf through at ``/yearbook`` and to keep as a PDF (:mod:`yearbook_print`). Anything in it opens its thing, and anything can be
taken out, put back or worded otherwise. It works without a model and nothing leaves this computer.

* ``GET /api/yearbook`` the books made; ``GET /api/yearbook/sources?from=&to=`` who can count, with nothing of what they have;
  ``GET /api/yearbook/when?q=`` a stretch out of words;
* ``POST /api/yearbook/make {when | range, apps?, about?, lang?}`` makes one; ``GET /api/yearbook/<id>?lang=`` its state and the book;
* ``POST /api/yearbook/<id>/edit {out | back | text | front | add | cloth}``; ``GET …/more?chapter=`` what was left out of a month;
* ``POST /api/yearbook/<id>/pdf``, ``GET /api/yearbook/<id>/pdf``; ``POST …/again``; ``POST …/delete``; ``GET …/pic/<file>``;
* ``GET /api/milestones?from=&to=&app=&about=`` the question to the apps, on its own.

State: ``<data>/yearbooks/<id>/`` (``book.json`` with what was asked and decided, ``raw.json`` with what the apps said, ``pics``).
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any, Optional

from .. import fam_materials as fm
from .. import fam_milestones as ms
from ..atomic import write_text_atomic
from . import yearbook_when as when_
from .facets import Facet, Reply, Request, deny_anonymous
from .yearbook_edit import Editor, edit
from .yearbook_gather import REPOS, Gatherer, now_iso

logger = logging.getLogger("hoard_hub.yearbook")

ROUTE = "/api/yearbook"
ID = re.compile(r"yb-[0-9a-f]{12}")
UI = os.path.join(os.path.dirname(__file__), "ui")
MAX_PICTURES = 260
#: Types that usually have something to look at.
SEEN = ("image", "mesh", "print", "game", "recipe", "place", "design", "video", "character", "deck", "page", "item", "document")
#: «The novel», «the printer»: words for what an app holds.
WORDS = {"writer": ("novela", "libro", "manuscrito", "novel", "book"), "vulcan": ("impresora", "imprimir", "impresion", "printer", "printing"),
         "hypatia": ("curso", "carrera", "estudiar", "estudio", "course", "studying"), "gamerhoard": ("juego", "jugar", "game"), "cookhoard": ("cocinar", "cocina", "cooking"),
         "daguerre": ("fotos", "fotografia", "camara", "photos", "photography")}


class YearbookFacet(Facet):
    id = "yearbook"
    ui_scripts = ("yearbook_entry.js",)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.root = os.path.join(hub.config.data_dir, "yearbooks")
        self.gatherer = Gatherer(hub)
        self._lock = threading.RLock()
        self._work: dict[str, dict[str, Any]] = {}
        self._closing = threading.Event()

    def close(self) -> None:
        self._closing.set()

    # -- keeping ------------------------------------------------------------------------------------------------------------
    def folder(self, book_id: str) -> str:
        if not ID.fullmatch(str(book_id or "")):
            raise KeyError(book_id)
        return os.path.join(self.root, book_id)

    def _read(self, book_id: str, name: str) -> Optional[dict[str, Any]]:
        try:
            with open(os.path.join(self.folder(book_id), name + ".json"), encoding="utf-8") as fh:
                found = json.load(fh)
            return found if isinstance(found, dict) else None
        except (OSError, ValueError, KeyError):
            return None

    def _write(self, book_id: str, name: str, value: dict[str, Any]) -> None:
        os.makedirs(self.folder(book_id), exist_ok=True)
        write_text_atomic(os.path.join(self.folder(book_id), name + ".json"), json.dumps(value, ensure_ascii=False))

    def books(self) -> list[dict[str, Any]]:
        out = []
        for name in os.listdir(self.root) if os.path.isdir(self.root) else []:
            kept = self._read(name, "book") if ID.fullmatch(name) else None
            if kept:
                out.append(self._card(kept))
        return sorted(out, key=lambda b: b["made"] or "", reverse=True)

    def _card(self, kept: dict[str, Any]) -> dict[str, Any]:
        work = self._work.get(kept["id"])
        state = "working" if work and work["state"] == "working" else kept.get("state") or "failed"
        if state == "working" and not work:
            state = "cut"                                             # the Hub stopped in the middle
        title = kept.get("decided", {}).get("texts", {}).get("cover:title")
        label = kept["range"].get("label") or {}
        return {"id": kept["id"], "range": kept["range"], "title": {"es": title or label.get("es"), "en": title or label.get("en")}, "state": state, "made": kept.get("made"),
                "things": kept.get("things", 0), "apps": kept.get("apps") or [], "about": kept.get("about") or [], "cloth": kept.get("cloth"), "error": kept.get("error"),
                "pdf": os.path.isfile(self.pdf_path(kept["id"])), **({"progress": work["progress"]} if state == "working" else {})}

    def pdf_path(self, book_id: str) -> str:
        return os.path.join(self.folder(book_id), "book.pdf")

    # -- when -----------------------------------------------------------------------------------------------------------------
    def when(self, asked: Any, today: Optional[date] = None) -> dict[str, Any]:
        """The stretch asked for: ``{from, to, kind, label}`` (and ``uri`` for a project or a «since»), or ``{error}``."""
        today = today or date.today()
        if isinstance(asked, dict):
            if asked.get("project"):
                return self._project(str(asked["project"]), today)
            if asked.get("since"):
                return self._since(str(asked["since"]), today)
            if asked.get("from") and asked.get("to"):
                a, b = ms.day_of(asked["from"]), ms.day_of(asked["to"])
                if not a or not b or b < a:
                    return {"error": "from and to are dates, in order"}
                found = when_.dates(a, b)
                label = asked.get("label")
                return {**found, **({"label": label} if isinstance(label, dict) and label.get("es") and label.get("en") else {})}
            asked = asked.get("text") or asked.get("when")
        found = when_.read(asked, today)
        if found is None:
            return {"error": "say a year, a month, two dates, a project or «since I began…»"}
        if "since" in found:
            return self._since(found["since"], today)
        return self._project(found["about"], today) if "about" in found else found

    def _begun(self, app: str, today: date) -> dict[str, Any]:
        """Everything an app has gone on with, whenever it began."""
        return self.gatherer._app_rows(app, date(2000, 1, 1), today, [])

    def _find(self, said: str, today: date) -> Optional[dict[str, Any]]:
        """The thing meant: ``{uri, title, start, last}``."""
        ref = fm.parse_uri(said)
        folded = fm._fold(said)
        candidates: list[tuple[int, str, dict[str, Any]]] = []
        for app, words in WORDS.items():                              # «the novel»: what that app has gone on with longest
            if not ref and folded in words and self.hub.get(app) is not None:
                got = self._begun(app, today)
                self.gatherer.rest([got["woke"]] if got.get("woke") else [])
                threads = [t for t in got["threads"] if t.get("started")]
                arrived = next((m for m in got["milestones"] if m.get("first")), None)
                if arrived and app == "vulcan":
                    return {"uri": arrived["uri"], "title": arrived["title"], "start": arrived["at"], "last": None, "since": ("Desde que llegó la impresora", "Since the printer arrived")}
                if threads:
                    top = max(threads, key=lambda t: (t.get("total") or sum((t.get("months") or {}).values()), t["title"]))
                    return {"uri": top["uri"], "title": top["title"], "start": top["started"], "last": top.get("ended") or top.get("last")}
                if got["milestones"]:
                    top = min(got["milestones"], key=lambda m: (not m.get("first"), m["at"]))
                    return {"uri": top["uri"], "title": top["title"], "start": top["at"], "last": None}
        words = [x for x in folded.split() if len(x) > 1]
        clause, args = ("uri=?", (ref.uri,)) if ref else (" AND ".join("folded LIKE ?" for _ in words) or "0", tuple(f"%{x}%" for x in words))
        for r in self.gatherer.materials.rows(f"SELECT uri, title, created, updated FROM things WHERE {clause} ORDER BY created LIMIT 40", args):
            candidates.append((1 if fm._fold(r["title"]) != folded and not ref else 0, r["created"] or r["updated"], {"uri": r["uri"], "title": r["title"], "start": r["created"] or r["updated"], "last": r["updated"]}))
        for app in self.hub.apps:
            if self.gatherer.answers(app) and self.gatherer.materials.status(app.id)["running"] and (not ref or ref.app == app.id):
                for t in self._begun(app.id, today)["threads"]:
                    same = fm.same_thing(t["uri"], ref.uri) if ref else all(x in fm._fold(t["title"]) for x in words)
                    if same and t.get("started"):
                        candidates.append((0 if ref or fm._fold(t["title"]) == folded else 1, t["started"], {"uri": t["uri"], "title": t["title"], "start": t["started"], "last": t.get("ended") or t.get("last")}))
        if not ref:
            for r in self.gatherer.materials.rows(f"SELECT project_uri AS uri, project_title AS title, min(created) AS a, max(updated) AS b FROM things WHERE project_title<>'' AND {' AND '.join('lower(project_title) LIKE ?' for _ in words) or '0'} GROUP BY project_uri, project_title", args):
                candidates.append((0, r["a"] or r["b"], {"uri": r["uri"], "title": r["title"], "start": r["a"] or r["b"], "last": r["b"]}))
        return min(candidates, key=lambda c: (c[0], c[1] or "9"))[2] if candidates else None

    def _since(self, said: str, today: date) -> dict[str, Any]:
        found = self._find(said, today)
        start = ms.day_of(found["start"]) if found else None
        if not start:
            return {"error": f"nothing called «{said}» with a date to begin at"}
        es, en = found.get("since") or (f"Desde que empezó «{found['title']}»", f"Since “{found['title']}” began")
        return when_.span(start, today, "since", es, en, uri=found["uri"])

    def _project(self, said: str, today: date) -> dict[str, Any]:
        found = self._find(said, today)
        start = ms.day_of(found["start"]) if found else None
        if not start:
            return {"error": f"no project or thing called «{said}»"}
        last = ms.day_of(found.get("last")) or today
        return when_.span(start, min(today, max(last, start)), "project", found["title"], found["title"], uri=found["uri"])

    # -- making -----------------------------------------------------------------------------------------------------------------
    def make(self, asked: dict[str, Any]) -> dict[str, Any]:
        span = asked.get("range") if isinstance(asked.get("range"), dict) and asked["range"].get("label") and asked["range"].get("kind") else self.when(asked.get("range") or asked.get("when") or str(date.today().year))
        if span.get("error"):
            return {"ok": False, "status": 400, "error": span["error"]}
        first, last = ms.day_of(span["from"]), ms.day_of(span["to"])
        if not first or not last or last < first:
            return {"ok": False, "status": 400, "error": "from and to are dates, in order"}
        about = [x for x in asked.get("about") or [] if x in ms.ABOUT]
        offered = {s["id"]: s for s in self.gatherer.sources(first, last)}
        apps = [str(a) for a in asked["apps"]] if isinstance(asked.get("apps"), list) else [a for a, s in offered.items() if s["on"]]
        apps = [a for a in dict.fromkeys(apps) if a in offered or a == REPOS or self.hub.get(a) is not None]
        if "money" in about:
            apps += [a for a, s in offered.items() if s["private"] == "money" and a not in apps]
        if not apps:
            return {"ok": False, "status": 400, "error": "choose at least one app"}
        kept = {"id": "yb-" + secrets.token_hex(6), "range": span, "apps": apps, "about": about, "lang": "en" if asked.get("lang") == "en" else "es", "state": "working", "made": now_iso(),
                "decided": {}}
        with self._lock:
            busy = next((i for i, x in self._work.items() if x["state"] == "working"), None)
            if busy:
                return {"ok": False, "status": 409, "code": "busy", "id": busy, "error": "another yearbook is being made"}
            self._write(kept["id"], "book", kept)
            self._begin(kept)
        return {"ok": True, "id": kept["id"], "state": "working", "range": span, "apps": apps, "open": f"/yearbook#{kept['id']}"}

    def _begin(self, kept: dict[str, Any]) -> None:
        self._work[kept["id"]] = {"state": "working", "progress": {"done": 0, "total": len(kept["apps"]), "now": "", "stage": "apps"}, "stop": threading.Event()}
        threading.Thread(target=self._make_quietly, args=(kept["id"],), name="yearbook", daemon=True).start()

    def _make_quietly(self, book_id: str) -> None:
        work = self._work[book_id]
        try:
            self._make(book_id, work)
        except Exception as exc:  # noqa: BLE001 - said in the book, with what the log knows
            logger.exception("the yearbook %s could not be made", book_id)
            self._settle(book_id, state="failed", error=f"{type(exc).__name__}: {exc}"[:300])
        finally:
            work["state"] = "done"

    def _settle(self, book_id: str, **more: Any) -> dict[str, Any]:
        with self._lock:
            kept = self._read(book_id, "book") or {"id": book_id, "range": {}}
            kept.update(more)
            self._write(book_id, "book", kept)
            return kept

    def _make(self, book_id: str, work: dict[str, Any]) -> None:
        kept = self._read(book_id, "book") or {}
        first, last = ms.day_of(kept["range"]["from"]), ms.day_of(kept["range"]["to"])
        stopped = lambda: work["stop"].is_set() or self._closing.is_set()                      # noqa: E731

        def tell(name: str, done: int, total: int) -> None:
            work["progress"] = {"done": done, "total": total, "now": name, "stage": "apps"}
        found = self.gatherer.gather(first, last, kept["apps"], kept["about"], kept["lang"], tell, stopped)
        try:
            raw = {"v": 1, "made": now_iso(), "about": kept["about"], "range": kept["range"], "pictures": {}, **{k: found[k] for k in ("apps", "threads", "milestones", "edges")}}
            if kept["range"]["kind"] == "project":
                raw = self._only(raw, kept["range"])
                kept["range"] = raw["range"]
            self._pictures(book_id, raw, kept, work, stopped)
        finally:
            self.gatherer.rest(found["started"])
        if stopped():
            self._settle(book_id, state="cut")
            return
        self._write(book_id, "raw", raw)
        book = edit(raw, kept.get("decided"), kept["lang"])
        self._settle(book_id, state="ready", range=kept["range"], things=book["things"], cloth=book["cover"]["cloth"], made=raw["made"], error=None)
        self.hub.emit("hub.yearbook.ready", {"id": book_id, "title": kept["range"]["label"]["es"], "things": book["things"]})

    @staticmethod
    def _only(raw: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """Only what belongs to the project: itself, what hangs from it, and what is joined to that."""
        inside = {span["uri"]}
        named = fm._fold(span["label"]["es"])
        inside |= {r["uri"] for r in [*raw["threads"], *raw["milestones"]] if fm._fold(r["title"]) == named}
        for _ in range(4):
            before = len(inside)
            inside |= {m["uri"] for m in raw["milestones"] if m.get("of") in inside} | {m["of"] for m in raw["milestones"] if m["uri"] in inside and m.get("of")}
            for a, b, _rel in raw["edges"]:
                if a in inside or b in inside:
                    inside |= {a, b}
            if len(inside) == before:
                break
        threads, marks = [t for t in raw["threads"] if t["uri"] in inside], [m for m in raw["milestones"] if m["uri"] in inside or m.get("of") in inside]
        days = [d for d in [*(ms.day_of(m[k]) for m in marks for k in ("at", "until")), *(ms.day_of(t[k]) for t in threads for k in ("started", "last", "ended"))] if d]
        if days:
            span = {**span, "from": min(days).isoformat(), "to": max(days).isoformat()}
        return {**raw, "threads": threads, "milestones": marks, "range": span}

    def _pictures(self, book_id: str, raw: dict[str, Any], kept: dict[str, Any], work: Optional[dict[str, Any]] = None, stopped: Any = lambda: False, most: int = MAX_PICTURES,
                  seconds: float = 240.0) -> bool:
        """Bring the pictures of what is shown and of what could be, best first. True when something new came."""
        editor = Editor(raw, kept.get("decided"), kept["lang"])
        wanted: list[str] = []
        for t in editor.threads:
            wanted += [f"{t['app']}|{v['picture']}" for v in (t.get("first"), t.get("latest")) if v and v.get("picture")]
        rows = sorted((m for m in editor.rows if m.get("picture") or m["type"].split("/")[0] in SEEN), key=lambda m: -m["weight"])
        wanted += [editor.picture_key(m) for m in rows]
        wanted = [k for k in dict.fromkeys(wanted) if k not in raw["pictures"]][:most]
        folder, until, came, done = os.path.join(self.folder(book_id), "pics"), time.monotonic() + seconds, False, 0

        def one(key: str) -> tuple[str, Optional[dict[str, Any]]]:
            if stopped() or time.monotonic() > until:
                return key, None
            try:
                return key, self.gatherer.picture(key, folder)
            except Exception:  # noqa: BLE001 - a picture that fails is a picture less
                logger.exception("could not bring the picture of %s", key)
                return key, None
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="yearbook-pics") as pool:
            for key, got in pool.map(one, wanted):
                done += 1
                if work is not None:
                    work["progress"] = {"done": done, "total": len(wanted), "now": "", "stage": "pictures"}
                if got is not None:
                    raw["pictures"][key] = got
                    came = True
        return came

    def again(self, book_id: str) -> dict[str, Any]:
        """Ask the apps again; what was taken out or worded stays."""
        kept = self._read(book_id, "book")
        if kept is None:
            return {"ok": False, "status": 404, "error": "there is no such yearbook"}
        with self._lock:
            if any(x["state"] == "working" for x in self._work.values()):
                return {"ok": False, "status": 409, "code": "busy", "error": "another yearbook is being made"}
            kept = self._settle(book_id, state="working", error=None)
            self._begin(kept)
        return {"ok": True, "id": book_id, "state": "working"}

    # -- the book ----------------------------------------------------------------------------------------------------------------
    def book(self, book_id: str, lang: str = "") -> dict[str, Any]:
        kept = self._read(book_id, "book")
        if kept is None:
            return {"ok": False, "status": 404, "error": "there is no such yearbook"}
        card = self._card(kept)
        raw = self._read(book_id, "raw") if card["state"] != "working" else None
        if raw is None:
            return {"ok": True, **card}
        lang = lang if lang in ("es", "en") else kept["lang"]
        out = kept.get("decided", {}).get("out") or []
        return {"ok": True, **card, "state": "ready", "lang": lang, "book": edit(raw, kept.get("decided"), lang), "out": out,
                "sources": [{"id": a, "name": v.get("name"), "how": v.get("how"), **({"error": v["error"]} if v.get("error") else {})} for a, v in raw["apps"].items()]}

    def change(self, book_id: str, asked: dict[str, Any]) -> dict[str, Any]:
        """One decision: ``out {key, name}``, ``back key``, ``text {key, value}`` (value null: as it was), ``front {chapter, uri}``, ``add uri``,
        ``cloth colour``. Answers with the book as it is now."""
        with self._lock:
            kept, raw = self._read(book_id, "book"), self._read(book_id, "raw")
            if kept is None or raw is None:
                return {"ok": False, "status": 404, "error": "there is no such yearbook"}
            decided = kept.setdefault("decided", {})
            out = decided.setdefault("out", [])
            if isinstance(asked.get("out"), (dict, str)):
                gone = asked["out"] if isinstance(asked["out"], dict) else {"key": asked["out"]}
                key = str(gone.get("key") or "")[:600]
                if not key:
                    return {"ok": False, "status": 400, "error": "out needs a key"}
                if all(x["key"] != key for x in out):
                    out.append({"key": key, "name": str(gone.get("name") or key)[:200]})
                decided["added"] = [u for u in decided.get("added") or [] if u != key]
                decided["front"] = {c: u for c, u in (decided.get("front") or {}).items() if u != key}
            elif asked.get("back"):
                decided["out"] = [x for x in out if x["key"] != str(asked["back"]) and asked["back"] != "*"]
            elif isinstance(asked.get("text"), dict) and asked["text"].get("key"):
                texts, value = decided.setdefault("texts", {}), asked["text"].get("value")
                if value is None or not str(value).strip():
                    texts.pop(str(asked["text"]["key"]), None)
                else:
                    texts[str(asked["text"]["key"])[:700]] = " ".join(str(value).split())[:1200]
            elif isinstance(asked.get("front"), dict) and asked["front"].get("chapter"):
                front, uri = decided.setdefault("front", {}), asked["front"].get("uri")
                if uri:
                    front[str(asked["front"]["chapter"])] = str(uri)
                else:
                    front.pop(str(asked["front"]["chapter"]), None)
            elif asked.get("add"):
                decided["added"] = list(dict.fromkeys([*(decided.get("added") or []), str(asked["add"])]))
                decided["out"] = [x for x in out if x["key"] != str(asked["add"])]
            elif asked.get("cloth"):
                if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(asked["cloth"])):
                    return {"ok": False, "status": 400, "error": "cloth is a colour, #rrggbb"}
                decided.setdefault("texts", {})["cover:cloth"] = str(asked["cloth"])
            else:
                return {"ok": False, "status": 400, "error": "say one of out, back, text, front, add, cloth"}
            if self._pictures(book_id, raw, kept, most=12, seconds=6.0):
                self._write(book_id, "raw", raw)
            self._write(book_id, "book", kept)
            if os.path.isfile(self.pdf_path(book_id)):
                os.remove(self.pdf_path(book_id))                    # it is another book now
        return self.book(book_id, str(asked.get("lang") or ""))

    def more(self, book_id: str, chapter: str, lang: str = "") -> dict[str, Any]:
        kept, raw = self._read(book_id, "book"), self._read(book_id, "raw")
        if kept is None or raw is None:
            return {"ok": False, "status": 404, "error": "there is no such yearbook"}
        return {"ok": True, "chapter": chapter, "things": Editor(raw, kept.get("decided"), lang or kept["lang"]).more(chapter)}

    def pdf(self, book_id: str, lang: str = "") -> dict[str, Any]:
        from .yearbook_print import print_book
        got = self.book(book_id, lang)
        if not got.get("ok") or not got.get("book"):
            return got if not got.get("ok") else {"ok": False, "status": 409, "error": "the yearbook is not ready"}
        made = print_book(self.hub, got["book"], self.folder(book_id), self.pdf_path(book_id))
        if not made.get("ok"):
            return {"status": 502, **made}
        title = re.sub(r'[<>:|?*/\\"\x00-\x1f«»“”]+', " ", got["book"]["cover"]["title"]["text"]).strip() or "yearbook"
        name = f"{title}.pdf" if not title.isdigit() else f"{'Yearbook' if got['lang'] == 'en' else 'Anuario'} {title}.pdf"
        return {"ok": True, "id": book_id, "path": self.pdf_path(book_id), "name": name, "pages": made["pages"], "bytes": os.path.getsize(self.pdf_path(book_id)), "url": f"{ROUTE}/{book_id}/pdf"}

    def delete(self, book_id: str) -> dict[str, Any]:
        folder = self.folder(book_id)
        work = self._work.get(book_id)
        if work and work["state"] == "working":
            work["stop"].set()
            return {"ok": True, "id": book_id, "state": "stopping"}
        if not os.path.isdir(folder):
            return {"ok": False, "status": 404, "error": "there is no such yearbook"}
        shutil.rmtree(folder, ignore_errors=True)
        return {"ok": True, "id": book_id, "deleted": True}

    def milestones(self, asked: dict[str, Any]) -> dict[str, Any]:
        """The question on its own: one app, or every one that answers it and is running."""
        span = self.when({"from": asked.get("from"), "to": asked.get("to")} if asked.get("from") and asked.get("to") else asked.get("when") or "este año")
        if span.get("error"):
            return {"ok": False, "status": 400, "error": span["error"]}
        first, last = ms.day_of(span["from"]), ms.day_of(span["to"])
        about = [x for x in (asked.get("about") if isinstance(asked.get("about"), list) else str(asked.get("about") or "").split(",")) if x in ms.ABOUT]
        apps = [str(asked["app"])] if asked.get("app") else [a.id for a in self.hub.apps if self.gatherer.answers(a) and self.gatherer.materials.status(a.id)["running"]] + [REPOS]
        found = self.gatherer.gather(first, last, apps, about, "es", lambda *_: None)
        self.gatherer.rest(found["started"])
        return {"ok": True, "range": span, "apps": found["apps"], "threads": found["threads"], "milestones": sorted(found["milestones"], key=lambda m: m["at"])}

    # -- routes --------------------------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path in ("/yearbook", "/yearbook/"):
            with open(os.path.join(UI, "yearbook.html"), "rb") as fh:
                return Reply(body=fh.read(), content_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})
        if req.path == "/api/milestones":
            return deny_anonymous(req) or self.milestones({k: req.q(k) for k in ("from", "to", "when", "app", "about")})
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        if req.path == ROUTE:
            return {"ok": True, "books": self.books(), "today": date.today().isoformat()}
        part = req.path[len(ROUTE) + 1:].split("/")
        if part == ["sources"]:
            span = self.when({"from": req.q("from"), "to": req.q("to")} if req.q("from") else req.q("when") or str(date.today().year))
            if span.get("error"):
                return {"ok": False, "status": 400, "error": span["error"]}
            return {"ok": True, "range": span, "apps": self.gatherer.sources(ms.day_of(span["from"]), ms.day_of(span["to"])), "private": list(ms.ABOUT)}
        if part == ["when"]:
            span = self.when(req.q("q"))
            return {"ok": False, "status": 404, "error": span["error"]} if span.get("error") else {"ok": True, "range": span}
        if not ID.fullmatch(part[0]):
            return {"ok": False, "status": 404, "error": "there is no such yearbook"}
        if len(part) == 1:
            return self.book(part[0], str(req.q("lang") or ""))
        if part[1] == "more" and len(part) == 2:
            return self.more(part[0], str(req.q("chapter") or ""), str(req.q("lang") or ""))
        if part[1] == "pdf" and len(part) == 2:
            return self._pdf_bytes(part[0])
        if part[1] == "pic" and len(part) == 3 and re.fullmatch(r"[0-9a-f]{20}\.(?:png|jpg|webp|gif)", part[2]):
            return self._file(os.path.join(self.folder(part[0]), "pics", part[2]), {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}[part[2].rsplit(".", 1)[1]],
                              {"Cache-Control": "private, max-age=31536000, immutable"})
        return {"ok": False, "status": 404, "error": "no such page of the yearbook"}

    @staticmethod
    def _file(path: str, kind: str, headers: dict[str, str]) -> Any:
        try:
            with open(path, "rb") as fh:
                return Reply(body=fh.read(), content_type=kind, headers=headers)
        except OSError:
            return {"ok": False, "status": 404, "error": "not found"}

    def _pdf_bytes(self, book_id: str) -> Any:
        from urllib.parse import quote
        kept = self._read(book_id, "book") or {}
        name = (self._card(kept)["title"].get("es") if kept else "") or "anuario"
        name = f"Anuario {name}.pdf" if str(name).isdigit() else f"{name}.pdf"
        return self._file(self.pdf_path(book_id), "application/pdf", {"Cache-Control": "no-store", "Content-Disposition": f"inline; filename*=UTF-8''{quote(name)}"})

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        body = req.body or {}
        part = req.path[len(ROUTE) + 1:].split("/")
        if part == ["make"]:
            return self.make(body)
        if part == ["open"]:
            return self.open(str(body.get("uri") or ""))
        if len(part) != 2 or not ID.fullmatch(part[0]):
            return {"ok": False, "status": 404, "error": "no such action of the yearbook"}
        act = {"edit": lambda: self.change(part[0], body), "pdf": lambda: self.pdf(part[0], str(body.get("lang") or "")), "again": lambda: self.again(part[0]),
               "delete": lambda: self.delete(part[0]), "stop": lambda: self.delete(part[0]) if (self._work.get(part[0]) or {}).get("state") == "working" else {"ok": True, "id": part[0]}}.get(part[1])
        return act() if act else {"ok": False, "status": 404, "error": "no such action of the yearbook"}

    def open(self, uri: str) -> dict[str, Any]:
        """Any thing of the book in its app; a repository, in its folder."""
        ref = fm.parse_uri(uri)
        if ref is None:
            return {"ok": False, "status": 400, "error": "bad uri"}
        if ref.app == "hub" and ref.kind == "repo":
            return self.hub.open_repo_folder(ref.id)
        return self.hub.facet("open_uri").open(ref.uri, start=True)

    # -- tools ------------------------------------------------------------------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text = {"type": "string"}
        names = {"type": "array", "items": text}
        about = {"type": "array", "items": {"type": "string", "enum": list(ms.ABOUT)}, "description": "Private matters to let in; only when the person asked for them."}

        def tool(name: str, description: str, props: dict[str, Any], required: tuple[str, ...] = (), read: bool = False) -> dict[str, Any]:
            return {"name": name, "description": description, "inputSchema": {"type": "object", "properties": props, "required": list(required), "additionalProperties": False},
                    **({"annotations": {"readOnlyHint": True}} if read else {})}
        return [
            tool("hub_milestones", "What the person did between two dates, told by the apps: what began, was finished, printed, read, cooked, played, where they went / qué hice en marzo.\n"
                 "when: «2026», «marzo», «verano», «los últimos 90 días», «desde que empecé la novela», or from and to. app: one; without it, every running app that answers. "
                 "Threads carry their rhythm by month. Keywords: hitos, milestones, resumen, qué hice.", {"when": text, "from": text, "to": text, "app": text, "about": about}, read=True),
            tool("hub_yearbook", "The yearbooks made, or one as text: chapters, stories, first and last versions, what stays open / leer el anuario.\nWithout id, the list.",
                 {"id": text, "lang": {"type": "string", "enum": ["es", "en"]}}, read=True),
            tool("hub_yearbook_make", "Make the yearbook of a year, a month, a project or «desde que empecé la novela», with the person's own things / hacer el anuario.\n"
                 "Ask the person which apps count before calling; apps and about say it. Money, health and mail stay out unless named. Starts the apps that are stopped and stops them again. "
                 "It is shown at /yearbook. wait: seconds to wait for it (up to 240). Keywords: anuario, tu año, resumen del año, yearbook.",
                 {"when": {**text, "description": "2026, marzo, verano de 2025, del 3 al 7 de abril, a project, desde que empecé la novela"}, "apps": names, "about": about,
                  "lang": {"type": "string", "enum": ["es", "en"]}, "wait": {"type": "number"}}, ("when",)),
            tool("hub_yearbook_edit", "Change a yearbook as the person says: out (key of a thing, story or line: it goes from the whole book), back (key, or * for everything), text {key, value} "
                 "(value null: as it was), front {chapter, uri} (what opens a month), add (uri of something left out) / quitar, devolver o cambiar algo del anuario.",
                 {"id": text, "out": text, "back": text, "text": {"type": "object", "properties": {"key": text, "value": {"type": ["string", "null"]}}, "required": ["key"]},
                  "front": {"type": "object", "properties": {"chapter": text, "uri": text}, "required": ["chapter"]}, "add": text}, ("id",)),
            tool("hub_yearbook_pdf", "Save a yearbook as a PDF of 170 × 240 mm, ready to print or keep / guardar el anuario en PDF.", {"id": text, "lang": {"type": "string", "enum": ["es", "en"]}}, ("id",)),
        ]

    def handlers(self) -> dict[str, Any]:
        def read(a: dict[str, Any]) -> dict[str, Any]:
            if not a.get("id"):
                return {"ok": True, "books": self.books()}
            got = self.book(str(a["id"]), str(a.get("lang") or ""))
            if got.get("book"):
                got["text"] = as_text(got.pop("book"))
            return got

        def make(a: dict[str, Any]) -> dict[str, Any]:
            got = self.make(a)
            until = time.monotonic() + max(0.0, min(240.0, float(a.get("wait") or 0)))
            while got.get("ok") and self._work[got["id"]]["state"] == "working" and time.monotonic() < until:
                time.sleep(.3)
            return {**got, **{k: v for k, v in self.book(got["id"]).items() if k in ("state", "things", "progress", "sources", "error")}} if got.get("ok") else got

        def change(a: dict[str, Any]) -> dict[str, Any]:
            got = self.change(str(a.get("id") or ""), {k: v for k, v in a.items() if k != "id"})
            if got.get("book"):
                got["text"] = as_text(got.pop("book"))
            return got
        return {"hub_milestones": self.milestones, "hub_yearbook": read, "hub_yearbook_make": make, "hub_yearbook_edit": change,
                "hub_yearbook_pdf": lambda a: self.pdf(str(a.get("id") or ""), str(a.get("lang") or ""))}


def as_text(book: dict[str, Any]) -> str:
    """The book in Markdown, with the key of everything that can be changed."""
    out = [f"# {book['cover']['title']['text']}", book["cover"]["dates"]["text"]]

    def row(i: dict[str, Any]) -> str:
        return f"- **{i['title']}.** {i['caption']} `{i['uri']}`" + (f"\n  > {i['quote']}" if i.get("quote") else "")
    told = {s["id"] for s in book["stories"]}
    for c in book["chapters"]:
        out += [f"\n## {c['name']}", c["lead"]["text"], *([row(c["hero"])] if c.get("hero") else []), *(row(i) for i in c["items"]),
                *(f"- {a['head']}: " + ", ".join(r["title"] for r in a["rows"]) for a in c.get("also") or [])]
        for s in book["stories"]:
            if s["after"] == c["key"] and s["id"] in told:
                told.discard(s["id"])
                out += [f"\n### {s['title']['text']} `story:{s['id']}`", s["text"]["text"], *(row(i) for i in s["items"])]
    if book["pairs"]:
        out += ["\n## " + ("La primera y la última" if book["lang"] == "es" else "First and latest"), *(f"- **{p['title']}**: {p['first']['when']} / {p['last']['when']} `pair:{p['uri']}`" for p in book["pairs"])]
    if book["open"]:
        out += ["\n## " + ("Sigue abierto" if book["lang"] == "es" else "Still open"), *(f"- **{o['title']}.** {o['text']} `{o['key']}`" for o in book["open"])]
    return "\n".join(x for x in [*out, "\n" + book["colophon"]["text"]] if x)


__all__ = ["YearbookFacet", "as_text"]
