"""One door for everything that arrives: a photo of a paper, a link, a sentence, a voice note, a file.

An entry is kept (``<data>/capture/<id>/``, ``capture.db``), read without a model (:mod:`capture_read`), sorted by its evidence
(:mod:`capture_sort`) and offered the places that installed apps declare for it (:mod:`capture_ways` over the ``materials``
facet). The person says yes with a tap; after the same yes three times in a row it goes by itself. What is not clear stays
under «Sin sitio» with one concrete question. A single paper can give several things: the paper, its expense, the object with
its warranty, the day of an appointment.

The routes and the shape of an entry are in ``docs/commons/capture.md``. Everything an entry becomes is an ordinary conversion
of ``materials`` (it shows under the errands, it can be resumed) and is taken back with the undo of the app that has it.
"""

from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import json
import logging
import mimetypes
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import quote, urlencode, urlsplit

from .. import fam_materials as fm
from .. import money
from ..fam_offline import did_at
from ..ids import new_ulid
from ..sqlkit import Database
from ..text import fold
from . import capture_sort as S
from . import capture_ways as W
from . import contract
from .capture_model import ask_model
from .capture_read import Reader, Reading, as_jpeg, one_pdf, page_mark
from .capture_show import app_label, day, does, facts_of
from .facets import Facet, Reply, Request, deny_anonymous

logger = logging.getLogger("hoard_hub.capture")

ROUTE = "/api/capture"
SHARE = "/capture/share"
PAGE = "/capture"
MAX_FILE = 200 * 1024 * 1024
MAX_BODY = MAX_FILE + 1024 * 1024
MAX_TEXT = 200_000
#: How a kind of entry came in, for a habit that is not about one shop or one site.
#: What only the person knows and an app asks (which account): the last answer and how many times in a row.
_ANSWERS = "CREATE TABLE answers (key TEXT PRIMARY KEY, value TEXT NOT NULL, label TEXT NOT NULL DEFAULT '', streak INTEGER NOT NULL DEFAULT 1, last REAL NOT NULL);"
USUAL_AFTER = 2
COMES = {"text": {"es": "por escrito", "en": "in writing"}, "url": {"es": "por enlace", "en": "as a link"}, "image": {"es": "en foto o captura", "en": "in a picture"},
         "audio": {"es": "de voz", "en": "by voice"}, "document": {"es": "en un documento", "en": "in a document"}}
#: The same place this many times in a row, and it goes by itself.
ALONE_AFTER = 3
KEEP_PLACED_S, KEEP_DISCARDED_S = 90 * 86400, 14 * 86400
SAME_S = 60 * 86400
TOGETHER_S = 180                                                          # photos taken in one go: perhaps the pages of one paper
JOINED = "paper:"
SOURCES = ("drop", "paste", "share", "shortcut", "voice", "camera", "tray", "agent", "api")
STAYS = "se queda en la app: bórralo allí si no lo quieres"
_SCHEMA = (
    "CREATE TABLE entries (id TEXT PRIMARY KEY, state TEXT NOT NULL, at REAL NOT NULL, changed REAL NOT NULL, source TEXT NOT NULL DEFAULT 'api', key TEXT UNIQUE, "
    "tray TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', text TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '', "
    "path TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '', mime TEXT NOT NULL DEFAULT '', own INTEGER NOT NULL DEFAULT 0, bytes INTEGER NOT NULL DEFAULT 0, "
    "digest TEXT NOT NULL DEFAULT '', reading TEXT NOT NULL DEFAULT '{}', guesses TEXT NOT NULL DEFAULT '[]', needs TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT '', "
    "touched INTEGER NOT NULL DEFAULT 0);"
    "CREATE INDEX entries_state ON entries(state, at DESC);"
    "CREATE INDEX entries_digest ON entries(digest);"
    "CREATE TABLE placed (id INTEGER PRIMARY KEY AUTOINCREMENT, entry TEXT NOT NULL, what TEXT NOT NULL, place TEXT NOT NULL, app TEXT NOT NULL, flow TEXT NOT NULL DEFAULT '', "
    "uri TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', state TEXT NOT NULL, auto INTEGER NOT NULL DEFAULT 0, at REAL NOT NULL, undone REAL);"
    "CREATE INDEX placed_entry ON placed(entry);"
    "CREATE TABLE habits (sig TEXT NOT NULL, place TEXT NOT NULL, streak INTEGER NOT NULL DEFAULT 0, yes INTEGER NOT NULL DEFAULT 0, no INTEGER NOT NULL DEFAULT 0, direct INTEGER, "
    "extras TEXT NOT NULL DEFAULT '[]', last REAL NOT NULL, PRIMARY KEY(sig, place));"
    "CREATE TABLE lessons (id INTEGER PRIMARY KEY AUTOINCREMENT, what TEXT NOT NULL, words TEXT NOT NULL, at REAL NOT NULL);"
)


class CaptureFacet(Facet):
    id = "capture"
    ui_scripts = ("capture_tab.js", "anywhere.js")

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.folder = Path(hub.config.data_dir) / "capture"
        self.db = Database(Path(hub.config.data_dir) / "capture.db", migrations=[_SCHEMA, _ANSWERS])
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="capture")
        self._model = ThreadPoolExecutor(max_workers=1, thread_name_prefix="capture-model")
        self._changed = threading.Condition()
        self._ways: dict[tuple[Any, ...], Any] = {}
        self._names: tuple[float, list[str]] = (0.0, [])
        self.closing = threading.Event()
        self._back = threading.Lock()
        self.lang = "en" if str(getattr(hub.config, "language", "") or "es").lower().startswith("en") else "es"
        self.reader = Reader(ocr=self._ocr, extract=self._extract, hear=self._hear, fetch=self._fetch)
        self.today = date.today                                          # a test puts its own

    # ---- life -------------------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        for row in self.db.query("SELECT id FROM entries WHERE state='reading'"):
            self._work(row["id"], self._read, row["id"])
        # What was on its way when the Hub closed: the errand goes on by itself, the entry looks again at how it ended.
        for row in self.db.query("SELECT id FROM entries WHERE state='placing'"):
            self._work(row["id"], self._catch_up, row["id"])
        self._forget()

    def close(self) -> None:
        self.closing.set()
        with self._changed:
            self._changed.notify_all()
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._model.shutdown(wait=False, cancel_futures=True)
        self.db.close()

    def _work(self, key: str, fn: Any, *args: Any) -> None:
        def run() -> None:
            try:
                fn(*args)
            except Exception as exc:  # noqa: BLE001
                if not self.closing.is_set():
                    logger.exception("capture %s", key)
                    self._set(key, state="waiting", error=f"{type(exc).__name__}: {exc}"[:300])
        if not self.closing.is_set():
            self._pool.submit(run)

    def _wait(self, ids: Iterable[str], states: tuple[str, ...], seconds: float) -> None:
        """Until none of these entries is in one of these states."""
        until, ids = time.monotonic() + max(0.0, min(110.0, seconds)), list(ids)
        ask = f"SELECT 1 FROM entries WHERE id IN ({','.join('?' * len(ids))}) AND state IN ({','.join('?' * len(states))})"
        while not self.closing.is_set() and self.db.one(ask, (*ids, *states)):
            left = until - time.monotonic()
            if left <= 0:
                return
            with self._changed:
                self._changed.wait(min(left, .25))

    def _forget(self) -> None:
        now = time.time()
        for row in self.db.query("SELECT id FROM entries WHERE (state='placed' AND changed<?) OR (state='discarded' AND changed<?)", (now - KEEP_PLACED_S, now - KEEP_DISCARDED_S)):
            shutil.rmtree(self.folder / row["id"], ignore_errors=True)
            self.db.execute("DELETE FROM entries WHERE id=?", (row["id"],))
            self.db.execute("DELETE FROM placed WHERE entry=?", (row["id"],))

    # ---- the parts that other apps do ------------------------------------------------------------------------------------------------
    def _materials(self) -> Any:
        return self.hub.facet("materials")

    def _call(self, app: str, tool: str, args: dict[str, Any], timeout: float) -> dict[str, Any]:
        facet = self._materials()
        why = facet.runner._ensure_running(app) if facet is not None else "materials are not available"
        if why:
            return {"ok": False, "error": why}
        res = self.hub.call_app(app, tool, args, caller="hub", timeout=timeout, reason="capture: read what arrived")
        if not res.get("ok"):
            return {"ok": False, "error": str(res.get("error") or res.get("code") or "failed")[:300]}
        got = facet.runner._plain(res.get("result"))
        return got if isinstance(got, dict) else {"ok": False, "error": "unexpected answer"}

    def _ocr(self, path: str) -> dict[str, Any]:
        return self._call("kafka", "ocr_image", {"path": path, "lang": "es"}, 120.0)

    def _extract(self, path: str) -> dict[str, Any]:
        got = self._call("kafka", "ocr_pdf", {"path": path, "lang": "es", "max_pages": 6}, 180.0)
        if not got.get("text") and isinstance(got.get("pages"), list):
            got["text"] = "\n".join(str(p.get("text") or "") for p in got["pages"] if isinstance(p, dict))
        return got

    def _hear(self, path: str) -> dict[str, Any]:
        """What a recording says: the family's queue of sound files, on the card or on the processor; without it, whoever turns
        sound into text here (a route of ``materials``)."""
        facet = self._materials()
        got = self._heard(path, facet)
        if got.get("ok"):
            return got
        if facet is None:
            return {"ok": False, "error": "materials are not available"}
        job = facet.runner.convert({"path": path, "to": "text/plain", "lang": "es"}, by="capture")
        if not job.get("ok") or not job.get("id"):
            return {"ok": False, "error": job.get("error") or "nobody here turns sound into text"}
        done = self._finish(job["id"], 1800.0)
        result = done.get("result") or {}
        text = result.get("text") or ""
        if not text and result.get("path"):
            text = Path(result["path"]).read_text(encoding="utf-8", errors="replace")
        return {"ok": done.get("state") == "done", "text": text, "error": done.get("error") or ""}

    def _heard(self, path: str, facet: Any) -> dict[str, Any]:
        from .talk import VOICE_APPS
        app = next((a for name in VOICE_APPS if (a := self.hub.get(name)) is not None and a.url), None)
        if app is None or facet is None or facet.runner._ensure_running(app.id):
            return {"ok": False}
        kind = {".m4a": "audio/mp4", ".mp4": "audio/mp4", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".mp3": "audio/mpeg", ".wav": "audio/wav", ".flac": "audio/flac"}.get(Path(path).suffix.lower(), "audio/webm")
        asked = {"language": self._say("es-ES", "en-GB"), "wait_s": 120, "vocabulary": ",".join(n for n in self.names() if "," not in n)[:900]}
        status, got = contract.app_request(self.hub.reachable(app), "POST", "/api/speech/file?" + urlencode({k: v for k, v in asked.items() if v}), Path(path).read_bytes(), timeout=180.0, content_type=kind)
        until = time.monotonic() + 1800
        while status == 200 and isinstance(got, dict) and got.get("status") in ("queued", "running") and time.monotonic() < until and not self.closing.is_set():
            status, got = contract.app_request(self.hub.reachable(app), "GET", f"/api/speech/file/{quote(str(got.get('job_id') or ''))}?wait_s=60", timeout=90.0)
        fine = status == 200 and isinstance(got, dict) and got.get("status") == "done"
        return {"ok": True, "text": str(got.get("text") or ""), "seconds": got.get("duration_s")} if fine else {"ok": False}

    @staticmethod
    def _fetch(url: str) -> str:
        import asyncio

        from ..web.fetch import Fetcher

        async def go() -> str:
            async with Fetcher() as fetcher:
                return str((await fetcher.fetch(url)).text or "")
        return asyncio.run(asyncio.wait_for(go(), 12.0))

    def names(self) -> list[str]:
        """The characters the person writes about, to know an idea when it names one."""
        ts, kept = self._names
        facet = self._materials()
        if time.time() - ts > 60 and facet is not None:
            try:
                kept = [r["title"] for r in facet.rows("SELECT title FROM things WHERE type='character' ORDER BY updated DESC LIMIT 400") if len(r["title"]) >= 3]
            except Exception:  # noqa: BLE001 - only a hint
                kept = []
            self._names = (time.time(), kept)
        return kept

    # ---- coming in ----------------------------------------------------------------------------------------------------------------------
    def add(self, args: dict[str, Any]) -> dict[str, Any]:
        """``{text | url | path | data | files: [{name, type, data}], title?, note?, source?, key?, at?, wait?}``."""
        source = str(args.get("source") or "api")
        source = source if source in SOURCES else "api"
        title, note = (" ".join(str(args.get(k) or "").split())[:300] for k in ("title", "note"))
        key = str(args.get("key") or "").strip()[:120]
        text, url = str(args.get("text") or "")[:MAX_TEXT].strip(), str(args.get("url") or "").strip()
        if url and urlsplit(url).scheme not in ("http", "https"):
            text, url = f"{url}\n{text}".strip(), ""
        files = [f for f in args.get("files") or [] if isinstance(f, dict) and f.get("data")]
        if isinstance(args.get("data"), str):
            try:
                files.append({"name": args.get("name"), "type": args.get("type"), "data": base64.b64decode(args["data"], validate=True)})
            except (binascii.Error, ValueError):
                return {"ok": False, "status": 400, "error": "data must be base64"}
        rows: list[dict[str, Any]] = []
        at = args["at"] if isinstance(args.get("at"), (int, float)) and 0 < args["at"] < time.time() else None
        for i, f in enumerate(files):
            if len(f["data"]) > MAX_FILE:
                return {"ok": False, "status": 413, "error": f"a file of up to {MAX_FILE // 1048576} MB"}
            one = len(files) == 1
            rows.append({"file": f, "title": title if one else "", "note": note or (text if one and len(text) < 600 else ""), "key": f"{key}#{i}" if key and i else key})
        if not files and args.get("path"):
            path = Path(str(args["path"]))
            if not path.is_absolute() or not path.is_file():
                return {"ok": False, "status": 404, "error": f"no such file: {path}"}
            rows.append({"path": path, "title": title, "note": note or text[:600], "key": key})
        if not rows and (url or text):
            rows.append({"text": text, "url": url, "title": "" if title in text else title, "note": note, "key": key})     # a phone repeats the title in the text
        if not rows:
            return {"ok": False, "status": 400, "error": "text, url, path or a file is needed"}
        ids = [self._new(source=source, at=at, **row) for row in rows]
        if args.get("wait"):
            self._wait(ids, ("reading",), min(20.0, float(args["wait"])))
        return {"ok": True, "ids": ids, "entries": [self.view(i) for i in ids]}

    def _new(self, *, source: str, key: str = "", title: str = "", note: str = "", text: str = "", url: str = "", path: Optional[Path] = None, file: Optional[dict[str, Any]] = None,
             tray: str = "", at: Optional[float] = None) -> str:
        known = self.db.one("SELECT id FROM entries WHERE key=?", (key,)) if key else None
        if known:
            return str(known["id"])
        id_, now, own, name, mime, size = new_ulid(), time.time(), 0, "", "", 0
        if file is not None:
            name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(file.get("name") or "").strip())[-150:] or "archivo"
            mime, size = str(file.get("type") or "").split(";")[0], len(file["data"])
            if not Path(name).suffix:
                name += mimetypes.guess_extension(mime) or ""
            path = self.folder / id_ / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(file["data"])
            own, digest = 1, hashlib.sha256(file["data"]).hexdigest()
        elif path is not None:
            name, size = path.name, path.stat().st_size
            with open(path, "rb") as fh:
                digest = hashlib.file_digest(fh, "sha256").hexdigest()
        else:
            digest = hashlib.sha256((url or " ".join(text.split())).encode("utf-8")).hexdigest()
        self.db.execute("INSERT INTO entries(id, state, at, changed, source, key, tray, title, note, text, url, path, name, mime, own, bytes, digest) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (id_, "reading", at or now, now, source, key or None, tray, title, note, text, url, str(path or ""), name, mime, own, size, digest))
        self._work(id_, self._read, id_)
        return id_

    def _set(self, id_: str, **fields: Any) -> None:
        fields["changed"] = time.time()
        self.db.execute(f"UPDATE entries SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?", (*fields.values(), id_))
        with self._changed:
            self._changed.notify_all()

    def _claim(self, id_: str) -> bool:
        """Take an entry to place it: one of several who ask at once gets it, and the others see it on its way."""
        got = self.db.execute("UPDATE entries SET state='placing', error='', touched=1, needs='{}', changed=? WHERE id=? AND state NOT IN ('placing','placed')", (time.time(), id_)).rowcount
        with self._changed:
            self._changed.notify_all()
        return got == 1

    def _row(self, id_: Any) -> Optional[Any]:
        return self.db.one("SELECT * FROM entries WHERE id=?", (str(id_ or ""),))

    def _emit(self, kind: str, data: dict[str, Any]) -> None:
        self.hub.events.emit(kind, data, source="hub")

    # ---- reading and sorting -----------------------------------------------------------------------------------------------------------------
    def _read(self, id_: str) -> None:
        row = self._row(id_)
        if row is None:
            return
        plain = as_jpeg(row["path"], self.folder / id_, row["name"]) if row["path"] else None
        if plain is not None:                                            # the original stays where it is
            self._set(id_, path=str(plain), name=plain.name, mime="image/jpeg", own=1, bytes=plain.stat().st_size, title="" if row["title"] == row["name"] else row["title"])
            row = self._row(id_)
        type_ = "audio/webm" if row["name"].lower().endswith(".weba") else fm.type_of_file(row["name"]) if row["name"] else ""
        if row["mime"].startswith("audio/") and not type_.startswith("audio/"):      # a voice note recorded by a browser
            type_ = "audio/" + row["mime"][6:].removeprefix("x-")
        said = " ".join(x for x in (row["note"], row["text"].replace(row["url"], "")) if x) if row["url"] else row["note"] if row["path"] else row["text"]
        reader = self.reader
        if str(row["key"] or "").startswith(JOINED):                     # its pages were read one by one
            reader = copy.copy(reader)
            reader.extract = lambda _path: {"ok": True, "text": row["text"]}
        reading = reader.read(text=said, url=row["url"], path=row["path"], name=row["name"], title=row["title"], type_=type_ if "/" in type_ else "")
        guesses = S.sort(reading, today=min(self.today(), date.fromtimestamp(row["at"])), names=self.names())
        self._remember(reading, guesses)
        title = row["title"] or (guesses[0].title if guesses else reading.title)
        if reading.form == "image" and title == row["name"]:             # a camera's own name says nothing
            taken = str(reading.facts.get("taken") or "")[:10]
            title = {"es": "Foto del ", "en": "Photo, "}[self.lang] + day(taken, self.lang) if len(taken) == 10 and not reading.facts.get("screenshot") else \
                {"es": "Captura del ", "en": "Screenshot, "}[self.lang] + day(date.fromtimestamp(row["at"]).isoformat(), self.lang)
            for g in guesses:
                g.title = title if g.title == row["name"] else g.title
        elif reading.form == "audio" and title == row["name"]:            # nothing could be heard: when it was said
            title = f"{ {'es': 'Nota de voz', 'en': 'Voice note'}[self.lang] }, {datetime.fromtimestamp(row['at']):%H:%M}".replace(", 0", ", ")
            for g in guesses:
                g.title = title if g.title == row["name"] else g.title
        title = title[:300]
        self._set(id_, reading=json.dumps(reading.as_dict(), ensure_ascii=False), guesses=_dump(guesses), title=title, error="")
        same = self.db.one("SELECT e.id FROM entries e JOIN placed p ON p.entry=e.id AND p.undone IS NULL AND p.state='done' WHERE e.digest=? AND e.id<>? AND e.at>? ORDER BY e.at DESC",
                           (row["digest"], id_, time.time() - SAME_S))
        alone = None if same or row["tray"] else self._alone(reading, guesses)
        if alone:
            self._set(id_, state="placing")
            self._place(id_, alone["choice"], alone["extras"], auto=True)
            return
        self._set(id_, state="waiting", needs=json.dumps({"same": same["id"]} if same else {}))
        if row["tray"]:
            self._emit("tray.changed", {"entry": id_})
        else:
            self._emit("capture.waiting", {"id": id_, "title": title, "what": guesses[0].what if guesses else ""})
        if not S.settled(guesses) and not self.closing.is_set():
            self._model.submit(self._refine, id_)

    def _refine(self, id_: str) -> None:
        """When the rules are not enough and a model is loaded, ask it, once. The entry was already on screen; the answer only
        changes it when nobody has touched it."""
        try:
            row, service = self._row(id_), getattr(self.hub, "link", None)
            if row is None or row["state"] != "waiting" or service is None:
                return
            reading, guesses = self._reading(row), _load(row["guesses"])
            got = ask_model(service, reading, guesses)
            row = self._row(id_)
            if not got or row is None or row["state"] != "waiting" or row["touched"]:
                return
            guess = next((g for g in guesses if g.what == got["what"]), None) or S.Guess(got["what"], 0)
            guess.score, guess.why = max(.7, guess.score), [got.get("why") or "modelo"]
            if got.get("name"):
                guess.title = guess.data["name"] = str(got["name"])[:120]
            rest = [g for g in guesses if g is not guess]
            for g in rest:
                g.score = min(g.score, .45)
            self._set(id_, guesses=_dump([guess, *rest]), title=guess.title or row["title"])
            self._emit("capture.waiting", {"id": id_, "title": guess.title or row["title"], "what": guess.what})
        except Exception:  # noqa: BLE001 - a second opinion, never a reason to stop
            if not self.closing.is_set():
                logger.info("capture %s: the model did not help", id_, exc_info=True)

    @staticmethod
    def _reading(row: Any) -> Reading:
        kept = {"form": "text", **json.loads(row["reading"] or "{}")}
        out = Reading(**{k: v for k, v in kept.items() if k in Reading.__dataclass_fields__})
        out.path = row["path"]
        return out

    # ---- what was answered before --------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _sigs(g: S.Guess, reading: Reading) -> list[str]:
        """The names a habit is kept under, the most precise first."""
        who = ""
        if reading.url:
            who = (urlsplit(reading.url).hostname or "").removeprefix("www.")
        elif g.what in ("paper", "ticket"):
            who = re.sub(r"[^a-z0-9]+", " ", fold(g.title)).strip()[:40]
        base = f"{g.what}:{g.kind or reading.form}"
        return [f"{base}:{who}", base] if who else [base]

    def _alone(self, reading: Reading, guesses: list[S.Guess]) -> Optional[dict[str, Any]]:
        """The place this goes to without asking, when it has been the answer often enough."""
        if not S.certain(guesses) or reading.form == "image" and page_mark(reading.text)[1]:     # a page alone waits for the others
            return None
        g = guesses[0]
        for i, sig in enumerate(self._sigs(g, reading)):
            row = self.db.one("SELECT * FROM habits WHERE sig=? ORDER BY streak DESC, last DESC", (sig,))
            if row is None:
                continue
            if row["direct"] == 0:
                return None
            if row["direct"] == 1 or row["streak"] >= ALONE_AFTER + (2 if i else 0):
                what, _, place = row["place"].partition(">")
                if what == g.what and self._way(g, reading, place):
                    return {"choice": row["place"], "extras": json.loads(row["extras"])}
        return None

    def _habit(self, guesses: list[S.Guess], reading: Reading) -> str:
        """The place that has been chosen for this kind of thing the last two times: first in the list from now on."""
        for sig in self._sigs(guesses[0], reading) if guesses else ():
            row = self.db.one("SELECT place FROM habits WHERE sig=? AND streak>=2 ORDER BY streak DESC, last DESC", (sig,))
            if row:
                return str(row["place"])
        return ""

    def _learn(self, id_: str, choice: str, extras: list[str]) -> None:
        row = self._row(id_)
        reading, guesses, what, now = self._reading(row), _load(row["guesses"]), choice.partition(">")[0], time.time()
        if not guesses:
            return
        picked = next((g for g in guesses if g.what == what), S.Guess(what, 0, row["title"]))
        for g in [guesses[0]] if guesses[0].what == picked.what else [guesses[0], picked]:
            for sig in self._sigs(g, reading):
                self.db.execute("UPDATE habits SET streak=0, no=no+1 WHERE sig=? AND place<>?", (sig, choice))
                self.db.execute("INSERT INTO habits(sig, place, streak, yes, extras, last) VALUES (?,?,1,1,?,?) ON CONFLICT(sig, place) DO UPDATE SET "
                                "streak=streak+1, yes=yes+1, extras=excluded.extras, last=excluded.last", (sig, choice, json.dumps(extras), now))
        if what != guesses[0].what or not S.settled(guesses):
            words = sorted(_words(reading))
            if words:
                self.db.execute("INSERT INTO lessons(what, words, at) VALUES (?,?,?)", (what, " ".join(words[:60]), now))

    def _unlearn(self, id_: str, choice: str) -> None:
        row = self._row(id_)
        for g in _load(row["guesses"])[:1]:
            for sig in self._sigs(g, self._reading(row)):
                self.db.execute("UPDATE habits SET streak=0, no=no+1 WHERE sig=? AND place=?", (sig, choice))

    def _remember(self, reading: Reading, guesses: list[S.Guess]) -> None:
        """What the person corrected in something alike weighs more than the rules."""
        words, best, like = _words(reading), "", 0.0
        if len(words) < 2:
            return
        for row in self.db.query("SELECT what, words FROM lessons ORDER BY id DESC LIMIT 400"):
            other = set(row["words"].split())
            both = len(words & other)
            share = both / max(1, min(len(words), len(other)))
            if both >= 2 and share > like:
                best, like = row["what"], share
        if like < .5 or guesses and guesses[0].what == best:
            return
        known = next((g for g in guesses if g.what == best), None)
        if known is None:
            known = S.Guess(best, 0, guesses[0].title if guesses else reading.title, data=dict(guesses[0].data) if guesses else {})
            guesses.append(known)
        known.score, known.why = max(known.score, .55 + .25 * like), ["como la otra vez"]
        for g in guesses:
            if g is not known:
                g.score = min(g.score, known.score - .15)
        guesses.sort(key=lambda g: -g.score)

    # ---- the places ---------------------------------------------------------------------------------------------------------------------------
    def _way(self, g: S.Guess, reading: Reading, wanted: str = "") -> Optional[dict[str, Any]]:
        """The first way of a kind of entry that an installed app takes: ``{way, place, to, app, app_name, route, into?}``."""
        facet = self._materials()
        if facet is None:
            return None
        reg, ways = facet.registry(), W.ways(g.what, reading, g.data)
        if wanted:                                                       # a place that is not in the table: any material that gets there
            ways = [w for w in ways if w.to == wanted] or [w for w in (W.Way(m, wanted) for m in ("file", "url", "text", "item/json", "deadline/json")) if W.usable(w, reading)]
        for way in ways:
            kind = W.MATERIAL.get(way.material, way.material) or reading.type
            if "/" not in kind:
                continue
            key = (id(reg), kind, way.to)
            if key not in self._ways:
                if len(self._ways) > 2000:
                    self._ways.clear()
                self._ways[key] = self._seek(reg, facet, kind, way.to)
            if self._ways[key]:
                return {**self._ways[key], "way": way, "place": way.to}
        return None

    @staticmethod
    def _seek(reg: Any, facet: Any, kind: str, to: str) -> Optional[dict[str, Any]]:
        start, (app, _, thing) = reg.loose(kind), to.partition("/")

        def seek(**where: Any) -> list[Any]:
            return [r for r in reg.routes(start, status=facet.status, max_steps=1, limit=3, **where) if not r.blocked and r.steps]
        if app not in reg.names and not fm.is_type(to):
            return None                                                  # that app is not installed
        found, into = seek(to=to), ""
        if not found and thing and app in reg.names:                     # it goes into something that is already there: an account, a project
            found, into = seek(into=(app, thing)), to
        if not found:
            return None
        step, end = found[0].steps[-1], found[0].end
        return {"to": end.key if end.thing else to, "app": step.app, "app_name": app_label(reg.names.get(step.app, step.app)), "route": found[0].id, **({"into": into} if into else {})}

    @staticmethod
    def _place_row(g: S.Guess, way: dict[str, Any], picked: bool) -> dict[str, Any]:
        return {"id": f"{g.what}>{way['place']}", "what": g.what, "to": way["to"], "app": way["app"], "app_name": way["app_name"], "kind": g.label(), "label": does(g.what, way["app_name"]), "picked": picked}

    def _places(self, reading: Reading, guesses: list[S.Guess]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        habit = self._habit(guesses, reading)
        if habit:
            what, _, place = habit.partition(">")
            g = next((x for x in guesses if x.what == what), None) or S.Guess(what, .5, guesses[0].title, data=dict(guesses[0].data))
            way = self._way(g, reading, place)
            if way:
                out.append(self._place_row(g, way, True))
        for g in guesses:
            if g.score < .2 or len(out) >= 4:
                break
            way = self._way(g, reading)
            if way and not any(p["id"] == f"{g.what}>{way['place']}" for p in out):
                out.append(self._place_row(g, way, not out))
        return out

    # ---- as it is seen ---------------------------------------------------------------------------------------------------------------------------
    def view(self, id_: Any, *, full: bool = True) -> dict[str, Any]:
        row = self._row(id_)
        return {} if row is None else self._view(row, full=full)

    def _view(self, row: Any, *, full: bool = True) -> dict[str, Any]:
        reading, guesses, needs = self._reading(row), _load(row["guesses"]), json.loads(row["needs"] or "{}")
        out: dict[str, Any] = {"id": row["id"], "state": row["state"], "at": row["at"], "source": row["source"], "note": row["note"],
                               "title": row["title"] or row["name"] or row["url"] or " ".join(row["text"].split())[:80],
                               "type": reading.type or ("link/url" if row["url"] else fm.type_of_file(row["name"]) if row["name"] else "text/plain")}
        if row["error"]:
            out["error"] = row["error"]
        out["placed"] = self._placed(row["id"])
        if guesses:
            top = guesses[0]
            out.update(what=top.what, label=top.label(), sure=S.certain(guesses), settled=S.settled(guesses), why=[w for w in top.why if w][:4], facts=facts_of(top))
        if row["state"] in ("waiting", "placing"):
            places = out["places"] = self._places(reading, guesses)
            main = next((g for g in guesses if places and g.what == places[0]["what"]), None)
            out["also"] = self._extras(main, reading) if main else []
            out["ask"] = needs.get("ask") or self._question(guesses, reading, places)
            if row["state"] == "waiting" and (pages := self._pages(row, reading)):
                out["pages"] = pages
            if row["key"] and row["key"].startswith(JOINED):
                out["joined"] = len(row["key"][len(JOINED):].split(","))
            if needs.get("same"):
                out["same"] = {"id": needs["same"], "placed": [p for p in self._placed(needs["same"]) if p["state"] == "done"]}
        if reading.missing:
            out["missing"] = reading.missing
        if full:
            out["preview"] = self._preview(row, reading)
        return out

    def _question(self, guesses: list[S.Guess], reading: Reading, places: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
        asked = None if places and self._habit(guesses, reading) else S.question(guesses, reading)
        if not asked:
            return None
        options = []
        for what in asked["options"]:
            g = next((x for x in guesses if x.what == what), S.Guess(what, .3, guesses[0].title))
            way = self._way(g, reading)
            if way and not any(o["to"] == way["to"] for o in options):       # two answers that end in the same place are one
                options.append({**self._place_row(g, way, False), "label": g.label(), **({"name": True} if what == "item" and reading.form == "image" and not g.data.get("name") else {})})
        return {"text": asked["text"], "options": options} if len(options) > 1 else None

    def _extras(self, g: S.Guess, reading: Reading) -> list[dict[str, Any]]:
        out = []
        for a in g.also:
            way = self._way(a, reading)
            if way:
                usual = self._extra_habit(g, a, reading)
                out.append({**self._place_row(a, way, usual if usual is not None else a.score >= .7), "title": a.title, "facts": facts_of(a)})
        return out

    def _extra_habit(self, g: S.Guess, extra: S.Guess, reading: Reading) -> Optional[bool]:
        for sig in self._sigs(g, reading):                              # of this very shop or office; of its kind, only when it is a long habit
            row = self.db.one("SELECT extras FROM habits WHERE sig=? AND streak>=? ORDER BY last DESC", (sig, 2 if sig.count(":") > 1 else 6))
            if row:
                return any(e.partition(">")[0] == extra.what for e in json.loads(row["extras"]))
        return None

    def _placed(self, id_: str) -> list[dict[str, Any]]:
        facet = self._materials()
        names = facet.registry().names if facet is not None else {}
        return [{"what": p["what"], "kind": S.WHATS.get(p["what"], S.WHATS["file"]), "app": p["app"], "app_name": app_label(names.get(p["app"], p["app"])), "uri": p["uri"], "title": p["title"],
                 "state": p["state"], "auto": bool(p["auto"]), "at": p["at"], "job": p["flow"]}
                for p in self.db.query("SELECT * FROM placed WHERE entry=? AND undone IS NULL ORDER BY id", (id_,))]

    @staticmethod
    def _preview(row: Any, reading: Reading) -> dict[str, Any]:
        kind, src, words = reading.type.partition("/")[0], f"{ROUTE}/file/{quote(row['id'])}", reading.text or row["text"]
        text = {"as": "text", "text": words[:6000], "format": "plain", "truncated": len(words) > 6000}
        if row["path"] and kind == "image":
            block: dict[str, Any] = {"as": "image", "src": src, "alt": row["title"], **{k: reading.facts[k] for k in ("width", "height") if reading.facts.get(k)}}
        elif row["path"] and kind in ("audio", "video"):
            block = {"as": kind, "src": src, "seconds": reading.facts.get("seconds") or 0}
        elif row["path"] and reading.type == "document/pdf":
            block = {"as": "document", "src": src}
        elif row["path"] and reading.type in ("mesh/stl", "mesh/glb"):
            block = {"as": "mesh", "src": src, "format": reading.type[5:]}
        elif reading.url:
            block = {"as": "link", "url": reading.url, "title": reading.title or reading.url, "site": reading.page.get("site") or "", **({"image": reading.page["image"]} if reading.page.get("image") else {})}
        elif words:
            block = text
        else:
            block = {"as": "facts", "items": [{"label": {"es": "Archivo", "en": "File"}, "value": row["name"]}]}
        blocks = [block, text] if reading.text and block["as"] in ("image", "audio", "document") else [block]
        return {"ok": True, "v": 1, "title": row["title"], "type": reading.type, "blocks": blocks}

    def list(self, args: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        args = args or {}
        state = str(args.get("state") or "waiting")
        states = {"waiting": ("reading", "waiting", "placing"), "placed": ("placed",), "discarded": ("discarded",)}.get(state, ("reading", "waiting", "placing", "placed"))
        rows = self.db.query(f"SELECT * FROM entries WHERE state IN ({','.join('?' * len(states))}) AND source<>'tray' ORDER BY {'at' if state == 'waiting' else 'changed'} DESC LIMIT ?",
                             (*states, max(1, min(200, int(args.get("limit") or 60)))))
        return {"ok": True, "entries": [self._view(r, full=bool(args.get("full", True))) for r in rows], "counts": self.count()}

    def count(self) -> dict[str, int]:
        midnight = datetime.combine(date.today(), datetime.min.time()).timestamp()
        by = {r["state"]: r["n"] for r in self.db.query("SELECT state, count(*) AS n FROM entries WHERE source<>'tray' GROUP BY state")}
        return {"waiting": by.get("waiting", 0), "reading": by.get("reading", 0) + by.get("placing", 0),
                "placed_today": self.db.one("SELECT count(*) AS n FROM entries WHERE state='placed' AND changed>=?", (midnight,))["n"]}

    # ---- taking it to its place ----------------------------------------------------------------------------------------------------------------------
    def place(self, args: dict[str, Any]) -> dict[str, Any]:
        """``{id, choice?, also?, title?, to?, into?, set?, args?, wait?}``: the proposal, one of its places, or any other (``to``)."""
        row = self._row(args.get("id"))
        if row is None:
            return {"ok": False, "status": 404, "error": "no such entry"}
        if row["state"] == "reading":
            self._wait([row["id"]], ("reading",), 60)
            row = self._row(row["id"])
        if row["state"] == "placing":
            self._wait([row["id"]], ("placing",), float(args.get("wait") or 0))
        if row["state"] in ("placing", "placed"):
            return {"ok": True, "entry": self.view(row["id"])}
        if rest := json.loads(row["needs"] or "{}").get("rest"):
            return self._answer_rest(row, rest, args)
        now, choice, to = self._view(row), str(args.get("choice") or ""), str(args.get("to") or "")
        proposed = now["places"][0]["id"] if now.get("places") else ""
        if to:
            choice = "" if ">" in to else f"{now.get('what') or 'file'}>{to}"
        elif not (choice := choice or proposed):
            return {"ok": False, "status": 409, "reason": "no_place", "error": "no installed app takes this: say where with to"}
        extras = [str(e) for e in args["also"]] if isinstance(args.get("also"), list) else [e["id"] for e in now.get("also") or [] if e["picked"]] if choice == proposed else []
        if not self._claim(row["id"]):                                   # another window said yes to it a moment ago
            self._wait([row["id"]], ("placing",), float(args.get("wait") or 0))
            return {"ok": True, "entry": self.view(row["id"])}
        try:
            self._correct(row["id"], args, choice)
        except Exception:
            self._set(row["id"], state=row["state"], needs=row["needs"])
            raise
        given, asked = args.get("args") if isinstance(args.get("args"), dict) else {}, json.loads(row["needs"] or "{}")
        job = str(asked.get("job") or "") if any(o["id"] == choice for o in (asked.get("ask") or {}).get("options") or ()) else ""
        self._work(row["id"], lambda: self._place(row["id"], choice, extras, into=str(args.get("into") or ""), route=to if ">" in to else "", given=given, job=job))
        if args.get("wait"):
            self._wait([row["id"]], ("placing",), float(args["wait"]))
        return {"ok": True, "entry": self.view(row["id"])}

    def _answer_rest(self, row: Any, rest: list[dict[str, Any]], args: dict[str, Any]) -> dict[str, Any]:
        """The paper is kept already and its expense lacks the account: this is the answer."""
        given, into = args.get("args") if isinstance(args.get("args"), dict) else {}, str(args.get("into") or "")
        if not given and not into:
            return {"ok": False, "status": 409, "reason": "needs_answer", "error": "say it with args or into", "entry": self.view(row["id"])}
        if self._claim(row["id"]):
            self._work(row["id"], lambda: self._rest(row["id"], rest, given, into))
        if args.get("wait"):
            self._wait([row["id"]], ("placing",), float(args["wait"]))
        return {"ok": True, "entry": self.view(row["id"])}

    def _rest(self, id_: str, rest: list[dict[str, Any]], given: dict[str, Any], into: str) -> None:
        row, now = self._row(id_), rest[0]
        extra = next((a for g in _load(row["guesses"]) for a in g.also if a.what == now["what"]), None) or S.Guess(now["what"], .5, row["title"])
        extra.data = {**extra.data, **({"document": now["origin"]} if now.get("origin") else {})}
        got = self._one(row, self._reading(row), extra, now["place"], given=given, into=into, origin=now.get("origin"), job=now.get("job") or "")
        if got["state"] == "done" and got.get("uri") and now.get("origin"):
            self._relate([{**now["origin"], "state": "done"}, got])
        left = rest if got["state"] != "done" else rest[1:]
        self._close(id_, left, got.get("ask") if got["state"] != "done" else left[0]["ask"] if left else None, got.get("error") or "")

    def _close(self, id_: str, rest: list[dict[str, Any]], ask: Optional[dict[str, Any]], error: str = "", auto: bool = False) -> None:
        """An entry that is kept: with nothing left it is done, and with something only the person knows it asks for it."""
        first = next((p for p in self._placed(id_) if p["state"] == "done"), {})
        if rest and ask:
            self._set(id_, state="waiting", error="", needs=json.dumps({"ask": {**ask, "rest": True}, "rest": rest}, ensure_ascii=False))
            self._emit("capture.waiting", {"id": id_, "title": first.get("title") or "", "what": rest[0]["what"]})
            return
        self._set(id_, state="placed", error=error[:300], needs="{}")
        self._emit("capture.placed", {"id": id_, "title": first.get("title") or "", "app": first.get("app") or "", "uri": first.get("uri") or "", "auto": auto,
                                      "things": sum(p["state"] == "done" for p in self._placed(id_))})

    def place_many(self, args: dict[str, Any]) -> dict[str, Any]:
        done = [self.place({"id": str(i)}) for i in (args.get("ids") or [])[:200]]
        return {"ok": all(d.get("ok") for d in done), "entries": [d.get("entry") or d for d in done], "counts": self.count()}

    def _correct(self, id_: str, args: dict[str, Any], choice: str) -> None:
        """What the person changed on the card before saying yes: the name, the amount, the day…"""
        given = {k: v for k, v in args["set"].items() if v not in (None, "")} if isinstance(args.get("set"), dict) else {}
        title, what = " ".join(str(args.get("title") or "").split())[:300], choice.partition(">")[0]
        if not given and not title:
            return
        guesses = _load(self._row(id_)["guesses"])
        for g in (g for g in guesses if g.what == what):
            for target in (g, *g.also):
                for key, value in given.items():
                    if key in ("amount", "price"):
                        got = money.parse_amount(str(value))
                        value = float(got) if got is not None else target.data.get(key)
                    if target is g or key in target.data:
                        target.data[key] = value
            if title:
                g.title = title
                if "name" in g.data:
                    g.data["name"] = title
        self._set(id_, guesses=_dump(guesses), **({"title": title} if title else {}))

    def _place(self, id_: str, choice: str, extras: list[str], *, auto: bool = False, into: str = "", route: str = "", given: Optional[dict[str, Any]] = None, job: str = "") -> None:
        row = self._row(id_)
        reading, guesses, (what, _, place) = self._reading(row), _load(row["guesses"]), choice.partition(">")
        main = next((g for g in guesses if g.what == what), None) or S.Guess(what or "file", .3, row["title"], data=dict(guesses[0].data) if guesses else {})
        main.title = row["title"] or main.title
        first = self._one(row, reading, main, place, auto=auto, into=into, route=route, given=given, job=job)
        if first["state"] != "done":
            self._set(id_, state="waiting", error=first.get("error") or "", needs=json.dumps({"ask": first["ask"], "job": first.get("job") or ""} if first.get("ask") else {}, ensure_ascii=False))
            self._emit("capture.waiting", {"id": id_, "title": row["title"], "what": what, "error": first.get("error") or ""})
            return
        origin = {"uri": first["uri"], "title": first["title"]} if first["uri"] else None
        made, wanted, rest = [first], {e.partition(">")[0]: e.partition(">")[2] for e in extras}, []
        for extra in main.also:
            if extra.what in wanted:
                extra.data = {**extra.data, **({"document": origin} if origin else {})}
                made.append(self._one(row, reading, extra, wanted[extra.what], auto=auto, origin=origin))
                if made[-1].get("ask"):
                    rest.append({"what": extra.what, "place": wanted[extra.what], "ask": made[-1]["ask"], "origin": origin, "job": made[-1].get("job") or ""})
        if first["uri"] and what == "item" and reading.form == "image":
            self._one(row, reading, S.Guess("photo", .5, main.title), "", into=first["uri"], quiet=True)
        self._relate(made)
        if not auto and not route:
            self._learn(id_, choice, [e for e in extras if e.partition(">")[0] in {a.what for a in main.also}])
        tray = self.hub.facet("tray") if row["tray"] and first["uri"] else None
        if tray is not None:
            tray.became(row["tray"], first["uri"], first["title"])
        self._close(id_, rest, rest[0]["ask"] if rest else None, "; ".join(m["error"] for m in made[1:] if m.get("error") and not m.get("ask")), auto)

    def _one(self, row: Any, reading: Reading, g: S.Guess, place: str, *, into: str = "", given: Optional[dict[str, Any]] = None, **how: Any) -> dict[str, Any]:
        """:meth:`_once`; what the app asks and the person has answered the same twice in a row is answered with that."""
        got = self._once(row, reading, g, place, into=into, given=given, **how)
        ask, key = got.get("ask") or {}, f"{g.what}>{place}"
        if got["state"] != "done" and ask.get("arg") and not into and ask["arg"] not in (given or {}):
            usual = self.db.one("SELECT value FROM answers WHERE key=? AND streak>=?", (f"{key}:{ask['arg']}", USUAL_AFTER))
            if usual and any(o["value"] == usual["value"] for o in ask["options"]):
                more = {"into": usual["value"], "given": given} if ask["arg"] == "into" else {"given": {**(given or {}), ask["arg"]: usual["value"]}}
                return self._once(row, reading, g, place, **{"into": into, **how, "job": got.get("job") or "", **more})
        elif got["state"] == "done" and place and not how.get("route") and not how.get("quiet"):
            for arg, value in [*(given or {}).items(), *([("into", into)] if into else [])]:
                self._remember_answer(f"{key}:{arg}", str(value), got.get("app") or place.partition("/")[0])
        return got

    def _remember_answer(self, key: str, value: str, app: str) -> None:
        facet, old = self._materials(), self.db.one("SELECT * FROM answers WHERE key=?", (key,))
        spots = facet.things(app=app, limit=100)["things"] if facet is not None else []
        label = next((t["title"] for t in spots if value in (t["uri"], t["uri"].rsplit("/", 1)[-1])), value)
        self.db.execute("INSERT INTO answers(key, value, label, streak, last) VALUES (?,?,?,1,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value, label=excluded.label, streak=?, last=excluded.last",
                        (key, value, label, time.time(), old["streak"] + 1 if old and old["value"] == value else 1))

    def _once(self, row: Any, reading: Reading, g: S.Guess, place: str, *, auto: bool = False, into: str = "", route: str = "", given: Optional[dict[str, Any]] = None,
              origin: Optional[dict[str, Any]] = None, quiet: bool = False, job: str = "") -> dict[str, Any]:
        """One thing to one place, as a conversion: ``{state, uri, title, app, error?, ask?}``. ``quiet``: added to ``into`` without counting as a place."""
        facet, way = self._materials(), None if route or quiet else self._way(g, reading, place)
        if way is None and not route and not quiet:
            return {"state": "failed", "error": self._say(f"Ninguna app instalada recibe esto ({S.WHATS[g.what]['es'].lower()})", f"No installed app takes this ({S.WHATS[g.what]['en'].lower()})")}
        load = W.payload(g.what, way["way"].material if way else "file" if row["path"] else "url" if reading.url else "text", reading, g.data, g.title)
        if load is None:
            return {"state": "failed", "error": self._say("No hay nada que entregar", "There is nothing to hand over")}
        ask = {**load, "args": {**W.arguments(g.what, g.data), **(given or {})}, "origin": origin}
        if route:
            ask["route"] = route
        elif quiet:
            ask["into"] = into
        elif way.get("into"):
            app, _, kind = way["into"].partition("/")
            spots = [t for t in facet.things(app=app, limit=100)["things"] if t["kind"] == kind]
            if not into and len(spots) != 1:
                return {"state": "failed", "error": "" if spots else self._say(f"Aún no hay nada en {way['app_name']} que lo reciba", f"There is nothing in {way['app_name']} to take it yet"), "ask": _choose("into", spots, f"{g.what}>{place}", None) if spots else None}
            ask["into"] = into or spots[0]["uri"]
        else:
            ask["to"] = way["to"]
        # What was asked is answered in the errand that asked: it goes on, and none is left behind as failed.
        started = facet.runner.resume({"id": job, "args": given}) if job and given else {}
        job = started if started.get("ok") else facet.runner.convert({k: v for k, v in ask.items() if v not in (None, "")}, by="capture")
        if not job.get("ok") or not job.get("id"):
            return {"state": "failed", "error": str(job.get("error") or self._say("Falta un dato", "Something is missing"))[:300], "ask": self._asked(job, way, g)}
        n = 0 if quiet else self.db.execute("INSERT INTO placed(entry, what, place, app, flow, title, state, auto, at) VALUES (?,?,?,?,?,?,?,?,?)",
                                            (row["id"], g.what, (way or {}).get("place") or route, (way or {}).get("app") or "", job["id"], g.title, "running", int(auto), time.time())).lastrowid
        out = self._ended(self._finish(job["id"], 6 * 3600.0), n, way, g)
        return {**out, "job": job["id"]} if out.get("ask") else out

    def _ended(self, done: dict[str, Any], n: int, way: Optional[dict[str, Any]], g: S.Guess) -> dict[str, Any]:
        result = done.get("result") or {}
        if done.get("state") == "needs_confirm":                         # it was sent and nobody knows whether it did it: not twice on a guess
            there = (way or {}).get("app_name") or self._say("la app", "the app")
            done = {**done, "error": self._say(f"No se sabe si ha llegado a {there}: míralo allí antes de repetirlo", f"Nobody knows whether it reached {there}: look there before doing it again")}
        if done.get("state") == "done":
            title, app = result.get("title") or g.title, result.get("app") or (way or {}).get("app") or ""
            if n:
                self.db.execute("UPDATE placed SET state='done', uri=?, title=?, app=CASE WHEN ?='' THEN app ELSE ? END WHERE id=?", (result.get("uri") or "", title, app, app, n))
            return {"state": "done", "uri": result.get("uri") or "", "title": title, "app": app}
        if n:
            self.db.execute("DELETE FROM placed WHERE id=?", (n,))
        error = re.sub(r"^(HTTP \d+: |refused: )+", "", str(done.get("error") or self._say("No se ha podido guardar", "It could not be kept")))[:300]
        said = [s for s in re.split(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¿])", error) if not re.search(r"\b[a-z]+_[a-z_]+\b", s)]      # what is for an agent to call is left out
        error, name = " ".join(said) or error, (way or {}).get("app_name") or self._say("La app", "The app")
        if error == "module_disabled":
            error = self._say(f"Esa parte de {name} está apagada: enciéndela allí", f"That part of {name} is off: turn it on there")
        elif "did not start" in error:
            error = self._say(f"{name} no arranca", f"{name} does not start")
        elif "answered, but its answer has no" in error:                   # it read it and made nothing of it
            error = self._say(f"{name} lo ha leído y no ha sacado nada de ahí", f"{name} read it and got nothing out of it")
        elif re.fullmatch(r"[a-z]+(_[a-z]+)*", error):                    # a bare code says nothing to a person
            error = self._say(f"{name} no lo ha aceptado ({error})", f"{name} did not take it ({error})")
        return {"state": "failed", "error": error, "ask": self._asked(done, way, g)}

    def _say(self, es: str, en: str) -> str:
        return en if str(self.hub.config.language or "es").startswith("en") else es

    def _asked(self, job: dict[str, Any], way: Optional[dict[str, Any]], g: S.Guess) -> Optional[dict[str, Any]]:
        """When the app needs something only the person knows (which account), the things of that app with that name are the answers."""
        facet, asks = self._materials(), job.get("asks") or []
        if not asks and way:
            try:
                asks = [a for s in facet.registry().build(way["route"]).steps for a in s.entry["asks"]]
            except (KeyError, ValueError):
                asks = []
        for a in asks if way else ():
            spots = [t for t in facet.things(app=way["app"], limit=100)["things"] if t["kind"] == a["arg"]]
            if len(spots) > 1:
                return _choose(a["arg"], spots, f"{g.what}>{way['place']}", a.get("label"))
        return None

    def _finish(self, flow_id: str, limit: float) -> dict[str, Any]:
        until, runner = time.monotonic() + limit, self._materials().runner
        while True:
            now = runner.wait(flow_id, 5.0)
            if now.get("state") not in ("running", "waiting") or time.monotonic() > until:
                return now
            if self.closing.wait(.05):
                raise RuntimeError("the Hub is closing")

    def _catch_up(self, id_: str) -> None:
        """After a restart: see how the errands of an entry ended."""
        ends = [self._ended(self._finish(p["flow"], 3600.0), p["id"], None, S.Guess(p["what"], 1, p["title"])) for p in self.db.query("SELECT * FROM placed WHERE entry=? AND state='running'", (id_,))]
        fine = self.db.one("SELECT 1 FROM placed WHERE entry=? AND state='done' AND undone IS NULL", (id_,))
        self._set(id_, state="placed" if fine else "waiting", error="" if fine else next((e["error"] for e in ends if e.get("error")), ""))

    def _relate(self, made: list[dict[str, Any]]) -> None:
        refs, kept = self.hub.facet("refs"), [m for m in made if m.get("uri")]
        for other in kept[1:]:
            try:
                refs.link(other["uri"], kept[0]["uri"], "from_paper", from_label=other["title"], to_label=kept[0]["title"])
            except Exception:  # noqa: BLE001 - the things are there; the line between them is a nicety
                logger.debug("could not relate %s", other["uri"], exc_info=True)

    # ---- back, out and again -----------------------------------------------------------------------------------------------------------------------------
    def undo(self, args: dict[str, Any]) -> dict[str, Any]:
        """Take an entry out of where it went and leave it waiting again. ``left``: what stays in its app, and why."""
        row = self._row(args.get("id"))
        if row is None:
            return {"ok": False, "status": 404, "error": "no such entry"}
        if row["state"] == "discarded":
            return self.restore(args)
        with self._back:                                                 # two windows: the second finds it taken back
            return self._undo(row)

    def _undo(self, row: Any) -> dict[str, Any]:
        shown, left = {p["job"]: p for p in self._placed(row["id"])}, []
        rows = self.db.query("SELECT * FROM placed WHERE entry=? AND state='done' AND undone IS NULL ORDER BY id DESC", (row["id"],))
        for p in rows:
            why = self._take_back(p)
            if why:
                left.append({**shown[p["flow"]], "error": why})
            self.db.execute("UPDATE placed SET undone=? WHERE id=?", (time.time(), p["id"]))
        if rows:
            self._unlearn(row["id"], f"{rows[-1]['what']}>{rows[-1]['place']}")
            self._set(row["id"], state="waiting", error="", touched=1, needs="{}")
        return {"ok": True, "entry": self.view(row["id"]), "left": left}

    def _take_back(self, p: Any) -> str:
        """Undo in the app what a placement wrote there; the reason when it stays."""
        changes, sessions = self.hub.facet("changes"), self.hub.facet("agent_sessions")
        tries = []
        if hasattr(changes, "undo"):
            tries.append(lambda: changes.undo({"session": p["flow"], "op": f"capture-{p['id']}"}))
        if sessions is not None:
            tries.append(lambda: sessions.undo({"app": p["app"], "session": p["flow"], "confirm": True, "dry_run": False, "reason": "No iba aquí"}))
        for attempt in tries:
            try:
                got = attempt()
                body = got.get("result") if isinstance(got.get("result"), dict) else got
                if got.get("ok") and body.get("undone") and not body.get("left") and not body.get("failed"):
                    return ""
            except Exception:  # noqa: BLE001 - the next way, or it stays
                logger.debug("could not undo %s in %s", p["flow"], p["app"], exc_info=True)
        trials, flows = getattr(self.hub.facet("can"), "trials", None), self.hub.facet("flows")
        if p["uri"] and trials is not None:                              # an app that cannot undo it may delete it, while nobody has touched it
            steps = ((flows._get(p["flow"]) if flows is not None else None) or {}).get("steps") or ()
            left = next((s["result"] for s in steps if isinstance(s.get("result"), dict) and s["result"].get("uri") == p["uri"]), {})
            try:
                if trials.take_away(p["uri"], p["at"], p["flow"], str(left.get("revision") or "")):
                    return ""
            except Exception:  # noqa: BLE001 - it stays, and it is said
                logger.debug("could not delete %s", p["uri"], exc_info=True)
        return STAYS

    # ---- the pages of one paper ----------------------------------------------------------------------------------------------------------------------------------
    def _pages(self, row: Any, reading: Reading) -> Optional[dict[str, Any]]:
        """The other photos with words that came with this one, in order; ``sure`` when they number themselves."""
        if reading.form != "image" or len(reading.text) < 20:
            return None
        if self.db.one("SELECT 1 FROM entries WHERE state='reading' AND path<>'' AND abs(at-?)<?", (row["at"], TOGETHER_S)):
            return None                                                  # not until the last one has been read
        found = [(r["id"], self._reading(r)) for r in self.db.query("SELECT * FROM entries WHERE state='waiting' AND path<>'' AND abs(at-?)<? ORDER BY at, id LIMIT 13", (row["at"], TOGETHER_S))]
        found = [(id_, page_mark(r.text)) for id_, r in found if r.form == "image" and len(r.text) >= 20]
        total = page_mark(reading.text)[1]
        same = [(id_, n) for id_, (n, of) in found if of == total] if total else []
        if len(same) > 1 and len({n for _, n in same}) == len(same):
            return {"ids": [id_ for id_, _ in sorted(same, key=lambda x: x[1])], "sure": len(same) == total}
        return {"ids": [id_ for id_, _ in found], "sure": False} if 1 < len(found) <= 8 else None

    def _parts(self, ids: Iterable[Any]) -> list[Any]:
        """The photos themselves: one that was already joined counts as its pages."""
        rows = []
        for id_ in ids:
            row = self._row(id_)
            for one in self._parts(row["key"][len(JOINED):].split(",")) if row is not None and str(row["key"] or "").startswith(JOINED) else [row]:
                if one is not None and all(one["id"] != r["id"] for r in rows):
                    rows.append(one)
        return rows

    def join(self, args: dict[str, Any]) -> dict[str, Any]:
        """``{ids}``: several photos are the pages of one paper, which becomes one entry; ``{id, apart: true}`` takes them apart."""
        if args.get("apart"):
            row = self._row(args.get("id"))
            if row is None or not str(row["key"] or "").startswith(JOINED) or row["state"] != "waiting":
                return {"ok": False, "status": 409, "error": self._say("No es un papel de varias fotos sin guardar", "It is not a paper of several photos still unplaced")}
            self._set(row["id"], state="discarded")
            parts = self._parts([row["id"]])
            for one in parts:
                self._set(one["id"], state="waiting")
            return {"ok": True, "entries": [self.view(one["id"]) for one in parts], "counts": self.count()}
        asked = [str(i) for i in args.get("ids") or []]
        rows = self._parts(asked)
        if len(rows) < 2 or any(self._reading(r).form != "image" or not Path(r["path"]).is_file() for r in rows) or any((self._row(i) or {"state": ""})["state"] != "waiting" for i in asked):
            return {"ok": False, "status": 409, "error": self._say("Hacen falta dos fotos o más que sigan sin sitio", "Two or more photos that are still unplaced are needed")}
        marks = [page_mark(self._reading(r).text)[0] for r in rows]
        if all(marks) and len(set(marks)) == len(marks):
            rows = [r for _, r in sorted(zip(marks, rows), key=lambda x: x[0])]
        key = JOINED + ",".join(r["id"] for r in rows)
        known = self.db.one("SELECT id FROM entries WHERE key=?", (key,))
        if known is None:
            text = "\n".join(self._reading(r).text for r in rows)[:MAX_TEXT]
            name = f"{re.sub(r'[^0-9A-Za-zÀ-ÿ ,.-]', '', rows[0]['title'])[:60].strip(' .') or 'papel'}.pdf"
            id_ = self._new(source=rows[0]["source"], at=rows[0]["at"], key=key, text=text, note=" ".join(dict.fromkeys(r["note"] for r in rows if r["note"]))[:600],
                            file={"name": name, "type": "application/pdf", "data": one_pdf([r["path"] for r in rows])})
        else:
            id_ = str(known["id"])
            self._set(id_, state="waiting")
        for one in {*asked, *(r["id"] for r in rows)} - {id_}:
            self._set(one, state="discarded")
        self._wait([id_], ("reading",), min(20.0, float(args.get("wait") or 0)))
        return {"ok": True, "id": id_, "pages": len(rows), "entry": self.view(id_), "counts": self.count()}

    def discard(self, args: dict[str, Any]) -> dict[str, Any]:
        row = self._row(args.get("id"))
        if row is None:
            return {"ok": False, "status": 404, "error": "no such entry"}
        if json.loads(row["needs"] or "{}").get("rest"):                 # it is kept: what is left out is only what was asked
            self._close(row["id"], [], None)
            return {"ok": True, "id": row["id"], "entry": self.view(row["id"]), "counts": self.count()}
        self._set(row["id"], state="discarded", touched=1)
        return {"ok": True, "id": row["id"], "counts": self.count()}

    def restore(self, args: dict[str, Any]) -> dict[str, Any]:
        row = self._row(args.get("id"))
        if row is None:
            return {"ok": False, "status": 404, "error": "no such entry"}
        if args.get("again") and row["state"] == "waiting":              # read it again: what was missing may answer now
            self._set(row["id"], state="reading", touched=0)
            self._work(row["id"], self._read, row["id"])
        elif row["state"] == "discarded":
            self._set(row["id"], state="waiting")
        return {"ok": True, "entry": self.view(row["id"]), "counts": self.count()}

    # ---- what goes by itself -----------------------------------------------------------------------------------------------------------------------------------
    def habits(self, args: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """``{}`` lists them; ``{sig, to?, direct}`` makes one go by itself or ask; ``{forget: sig, to?}`` starts it again."""
        args = args or {}
        sig, place = str(args.get("sig") or args.get("forget") or ""), str(args.get("to") or "")
        where, values = "sig=?" + (" AND place=?" if place else ""), (sig, *([place] if place else []))
        if sig.startswith("answer:"):
            if args.get("forget") or args.get("direct") is False:
                self.db.execute("DELETE FROM answers WHERE key=?", (sig[7:],))
            elif args.get("direct"):
                self.db.execute("UPDATE answers SET streak=max(streak, ?) WHERE key=?", (USUAL_AFTER, sig[7:]))
        elif args.get("forget"):
            self.db.execute(f"DELETE FROM habits WHERE {where}", values)
        elif sig and args.get("direct") is not None:
            self.db.execute(f"UPDATE habits SET direct=? WHERE {where}", (int(bool(args["direct"])), *values))
        facet, out = self._materials(), []
        names = facet.registry().names if facet is not None else {}
        for r in self.db.query("SELECT * FROM habits WHERE yes>0 ORDER BY last DESC LIMIT 200"):
            what, _, kind, who = (*r["sig"].partition(":")[:2], *(r["sig"].partition(":")[2].split(":", 1) + [""])[:2])
            needed = ALONE_AFTER + (0 if who else 2)
            if not who and self.db.one("SELECT 1 FROM habits WHERE sig LIKE ? AND place=?", (r["sig"] + ":%", r["place"])) and r["streak"] < needed and r["direct"] is None:
                continue                                                 # the precise one says it already
            app = r["place"].partition(">")[2].split("/")[0]
            out.append({"sig": r["sig"], "to": r["place"], "kind": next((l for k, _, l in S.PAPERS if k == kind), None) or S.WHATS.get(what, S.WHATS["file"]), "who": who, "how": COMES.get(kind, {"es": "", "en": ""}), "app": app,
                        "app_name": app_label(names.get(app, app)), "does": does(r["place"].partition(">")[0], app_label(names.get(app, app))), "streak": r["streak"], "yes": r["yes"], "no": r["no"],
                        "alone": bool(r["direct"]) if r["direct"] is not None else r["streak"] >= needed, "left": max(0, needed - r["streak"]), "last": r["last"]})
        for r in self.db.query("SELECT * FROM answers ORDER BY last DESC LIMIT 50"):
            what, _, place = r["key"].rpartition(":")[0].partition(">")
            name = app_label(names.get(place.partition("/")[0], place.partition("/")[0]))
            out.append({"sig": f"answer:{r['key']}", "to": "", "kind": S.WHATS.get(what, S.WHATS["file"]), "who": r["label"], "how": {"es": "", "en": ""}, "app": place.partition("/")[0], "app_name": name,
                        "does": {"es": f"Lo que {name} pregunta, respondido con esto", "en": f"What {name} asks, answered with this"}, "streak": r["streak"], "yes": r["streak"], "no": 0,
                        "alone": r["streak"] >= USUAL_AFTER, "left": max(0, USUAL_AFTER - r["streak"]), "last": r["last"]})
        return {"ok": True, "habits": out, "after": ALONE_AFTER}

    def learned(self) -> list[dict[str, Any]]:
        """What has been learnt here, for the page that shows it all together: ``[{id, text, cases, forget}]``."""
        def say(h: dict[str, Any], lang: str) -> str:
            by = h["who"] or h["how"][lang]
            who, does_ = f" ({by})" if by else "", h["does"][lang]
            return f"{h['kind'][lang]}{who}: {does_[:1].lower()}{does_[1:]}"
        return [{"id": f"{h['sig']}|{h['to']}", "cases": h["yes"], "forget": {"path": f"{ROUTE}/habits", "body": {"forget": h["sig"], "to": h["to"]}},
                 "text": {lang: say(h, lang) for lang in ("es", "en")}} for h in self.habits()["habits"]]

    # ---- the tray ------------------------------------------------------------------------------------------------------------------------------------------------
    def from_tray(self, item: dict[str, Any]) -> None:
        """A loose piece of the tray is read too, so it can say where it would go."""
        if item.get("uri") or self.db.one("SELECT 1 FROM entries WHERE tray=?", (item["id"],)):
            return
        self._new(source="tray", tray=item["id"], title="" if item.get("text") or item.get("url") else item.get("title") or "", text=item.get("text") or "", url=item.get("url") or "",
                  path=Path(item["path"]) if item.get("path") else None)

    def goes(self, tray_id: str) -> Optional[dict[str, Any]]:
        row = self.db.one("SELECT * FROM entries WHERE tray=? AND state IN ('waiting','placing')", (tray_id,))
        if row is None:
            return None
        guesses = _load(row["guesses"])
        places = self._places(self._reading(row), guesses) if S.settled(guesses) else []
        return {"entry": row["id"], "placing": row["state"] == "placing", **({k: places[0][k] for k in ("label", "app", "app_name")} if places else {})}

    # ---- files, routes and tools -----------------------------------------------------------------------------------------------------------------------------------
    def file(self, id_: str, req: Request) -> Any:
        row = self._row(id_)
        if row is None or not row["path"] or not Path(row["path"]).is_file():
            return {"ok": False, "status": 404, "error": "that file is no longer here"}
        path, width = Path(row["path"]), req.q_int("w", 0)
        kind = row["mime"] or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if width and kind.startswith("image/"):
            try:
                from ..docs.imaging import thumbnail
                return Reply(body=thumbnail(path, size=max(48, min(1200, width))), content_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})
            except Exception:  # noqa: BLE001 - without Pillow the picture goes whole
                pass
        size, headers = path.stat().st_size, {"Accept-Ranges": "bytes", "X-Content-Type-Options": "nosniff"}
        if kind in ("text/html", "image/svg+xml", "application/xhtml+xml"):
            headers["Content-Security-Policy"] = "sandbox"
        asked = re.fullmatch(r"bytes=(\d*)-(\d*)", str((req.headers or {}).get("Range") or ""))
        with open(path, "rb") as fh:
            if not asked or not any(asked.groups()):
                return Reply(body=fh.read(), content_type=kind, headers=headers)
            first = int(asked[1]) if asked[1] else max(0, size - int(asked[2]))
            last = min(size - 1, int(asked[2])) if asked[1] and asked[2] else size - 1
            if first > last:
                return Reply(status=416, body=b"", headers={"Content-Range": f"bytes */{size}"})
            fh.seek(first)
            return Reply(status=206, body=fh.read(last - first + 1), content_type=kind, headers={**headers, "Content-Range": f"bytes {first}-{last}/{size}"})

    def get(self, req: Request) -> Optional[Any]:
        if req.path == PAGE:
            return Reply(body=(Path(__file__).parent / "ui" / "capture.html").read_bytes(), content_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        rest = req.path[len(ROUTE):].strip("/")
        if refused := deny_anonymous(req):
            return refused
        if rest == "one":
            got = self.view(req.q("id"))
            return {"ok": True, "entry": got} if got else {"ok": False, "status": 404, "error": "no such entry"}
        if rest.startswith("file/"):
            return self.file(rest[5:], req)
        return self.list({"state": req.q("state"), "limit": req.q_int("limit", 60)}) if not rest else {"ok": True, **self.count()} if rest == "count" else self.habits() if rest == "habits" else None

    def post(self, req: Request) -> Optional[Any]:
        body = req.body if isinstance(req.body, dict) else {}
        if req.path == SHARE:
            got = self.add({**body, "source": "share"})
            return Reply(status=303, body=b"", headers={"Location": f"{PAGE}?id={got['ids'][0]}&n={len(got['ids'])}" if got.get("ok") else f"{PAGE}?empty=1"})
        if req.path == ROUTE + "/add":                                                     # what a phone kept without a connection: once, and with the hour it was said
            did = did_at(req.headers or {})
            body = {"key": str((req.headers or {}).get("X-Hoard-Once") or ""), "source": req.q("source"), **({"at": did.timestamp()} if did else {}), **{k: v for k, v in body.items() if v}}
        does_ = {"add": self.add, "place": self.place, "place_many": self.place_many, "undo": self.undo, "discard": self.discard, "restore": self.restore, "join": self.join, "habits": self.habits}
        run = does_.get(req.path[len(ROUTE) + 1:]) if req.path.startswith(ROUTE + "/") else None
        return None if run is None else deny_anonymous(req) or run(body)

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        from .capture_show import TOOLS
        return TOOLS

    def handlers(self) -> dict[str, Any]:
        def capture(a: dict[str, Any]) -> dict[str, Any]:
            got = self.add({**{k: a.get(k) for k in ("text", "url", "path", "title", "note")}, "source": "agent", "wait": 20})
            for i, entry in enumerate(got.get("entries") or [] if a.get("place") else []):
                if entry.get("state") == "waiting" and entry.get("settled") and not entry.get("ask"):
                    got["entries"][i] = self.place({"id": entry["id"], "wait": 60})["entry"]
            return _short(got)

        def captures(a: dict[str, Any]) -> dict[str, Any]:
            if not a.get("id"):
                return self.list({**a, "full": False, "limit": a.get("limit") or 30})
            got = self.view(a["id"])
            return {"ok": True, "entry": got} if got else {"ok": False, "error": "no such entry"}
        return {"hub_capture": capture, "hub_captures": captures, "hub_capture_place": lambda a: _short(self.place({**a, "wait": 60})),
                "hub_capture_undo": lambda a: _short(self.discard(a) if a.get("discard") else self.undo(a)), "hub_capture_join": lambda a: _short(self.join({**a, "wait": 20})), "hub_capture_habits": self.habits}


# ---- helpers ------------------------------------------------------------------------------------------------------------------------------------------------------

def _pack(g: S.Guess) -> dict[str, Any]:
    return {"what": g.what, "score": g.score, "title": g.title, "why": g.why, "data": g.data, "kind": g.kind, "also": [_pack(a) for a in g.also]}


def _unpack(d: dict[str, Any]) -> S.Guess:
    return S.Guess(d["what"], d["score"], d.get("title") or "", list(d.get("why") or []), dict(d.get("data") or {}), d.get("kind") or "", [_unpack(a) for a in d.get("also") or []])


def _dump(guesses: list[S.Guess]) -> str:
    return json.dumps([_pack(g) for g in guesses], ensure_ascii=False)


def _load(kept: str) -> list[S.Guess]:
    return [_unpack(d) for d in json.loads(kept or "[]")]


_STOP = set("para como esta este esto pero desde hasta sobre entre cuando donde porque tambien with from this that have your what when http https www com the and for una unos unas los las del que con por".split())


def _words(reading: Reading) -> set[str]:
    source = f"{reading.title} {reading.note} {reading.page.get('site') or ''} {reading.text[:1500]}"
    return {w for w in re.findall(r"[a-z]{4,}", fold(source)) if w not in _STOP}


def _choose(arg: str, things: list[dict[str, Any]], choice: str, label: Optional[dict[str, str]]) -> dict[str, Any]:
    names = label or {"es": "A dónde", "en": "Where"}
    return {"text": {"es": f"¿{names['es']}?", "en": f"{names['en']}?"}, "arg": arg,
            "options": [{"id": choice, "arg": arg, "value": t["uri"] if arg == "into" else t["uri"].rsplit("/", 1)[-1], "label": {"es": t["title"], "en": t["title"]}} for t in things[:12]]}


def _short(got: dict[str, Any]) -> dict[str, Any]:
    """An answer for an agent: without the preview of each entry."""
    rows = got.get("entries") or ([got["entry"]] if isinstance(got.get("entry"), dict) else [])
    for entry in rows:
        entry.pop("preview", None)
    return got


__all__ = ["CaptureFacet", "ROUTE", "SHARE", "PAGE", "MAX_BODY", "ALONE_AFTER"]
