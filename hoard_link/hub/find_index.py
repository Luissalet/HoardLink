"""The one index of the family: every thing of every app by its words and by its meaning, in one SQLite file.

A thing is a row of ``docs`` (what a list shows of it), one row of the text index ``words`` (its stems) and one or more
``parts``: the first is its card (title, summary, project), the rest its content in passages of some 480 characters. Each
part may have a vector. A search takes the best of three lists (words, meaning, and type with date), scores them together
(:meth:`FindIndex.search`) and cuts the passage to show.

Meaning costs some 390 bytes a passage and a few milliseconds: vectors are kept as one byte a number and compared all of
them, or, when they are very many, those that a look at their first numbers picks. numpy is only needed for that; without
it, or without the encoder, words do all the work.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import time
import zlib
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from ..dates import find_dates
from ..text import fold
from .find_words import RELATIONS, VERSION, WORD, Asked, ear, low, near_misses, stem, stems, words

PART = 480                      # characters of a passage
MAX_PARTS = 80                  # passages of one thing that get a vector
MAX_TEXT = 120_000              # characters of one thing that are indexed
ALL, FIRST = 80_000, 6_000      # passages compared one by one; of more than that, how many a first look keeps
BASE = 0.3                      # how close an unrelated thing is, when nothing says better
SPAN = (0.4, 0.6)               # how much closer than an unrelated thing is close: at least, at most
SOURCES = {"memory": 1, "listed": 2, "things": 3}
IN_TITLE, IN_ABOUT, IN_BODY = 1.0, 0.8, 0.62
W = {"words": 0.7, "meaning": 0.5, "type": 0.15, "kind": 0.05, "app": 0.14, "when": 0.16, "recent": 0.05, "whole": 0.08, "format": 0.03, "memory": -0.04, "picked": 0.3, "latest": 0.5}
_BOUNDARY = re.compile(r"(?<=[.!?…:;»])\s+|\n+")
_SPACE = re.compile(r"[ \t\r\f\v]+")
_MARKUP = re.compile(r"<[^>\n]{1,200}>|[*_`#>|]{1,6}(?=\s|\w)|(?<=\w)[*_`]{1,3}|\[([^\]\n]{1,200})\]\([^)\n]{1,400}\)")


def plain(text: Any) -> str:
    """A text without the marks of Markdown or HTML, its line breaks kept."""
    text = _MARKUP.sub(lambda m: m.group(1) or "", str(text or "")[:MAX_TEXT])
    return re.sub(r"\n\s*\n+", "\n", _SPACE.sub(" ", text)).strip()


def passages(text: str) -> list[tuple[int, str]]:
    """``(where it starts, passage)``, cut between sentences."""
    out, start, held = [], 0, 0
    cuts = [m.end() for m in _BOUNDARY.finditer(text)] + [len(text)]
    for cut in cuts:
        while cut - start > PART * 2:                                  # a sentence without end
            space = text.rfind(" ", start, start + PART)
            stop = space + 1 if space > start else start + PART
            out.append((start, text[start:stop].strip()))
            start = held = stop
        if cut - start > PART and held > start:
            out.append((start, text[start:held].strip()))
            start = held
        held = cut
    if text[start:].strip():
        out.append((start, text[start:].strip()))
    return [p for p in out if p[1]]


def _when(value: Any) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


TABLES = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
CREATE TABLE IF NOT EXISTS docs (id INTEGER PRIMARY KEY, uri TEXT NOT NULL UNIQUE, app TEXT NOT NULL, kind TEXT NOT NULL, type TEXT NOT NULL,
    title TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '', project TEXT NOT NULL DEFAULT '', extra TEXT NOT NULL DEFAULT '', formats TEXT NOT NULL DEFAULT '',
    updated TEXT NOT NULL DEFAULT '', created TEXT NOT NULL DEFAULT '', at REAL NOT NULL DEFAULT 0, revision TEXT NOT NULL DEFAULT '', days TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'things', read_rev TEXT, tried REAL NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS docs_at ON docs(at DESC);
CREATE INDEX IF NOT EXISTS docs_type ON docs(type, at DESC);
CREATE INDEX IF NOT EXISTS docs_app ON docs(app, kind, at DESC);
CREATE INDEX IF NOT EXISTS docs_unread ON docs(at DESC) WHERE read_rev IS NULL OR read_rev<>revision;
CREATE TABLE IF NOT EXISTS parts (id INTEGER PRIMARY KEY, doc INTEGER NOT NULL, n INTEGER NOT NULL, at INTEGER NOT NULL DEFAULT 0, text TEXT NOT NULL, vec BLOB);
CREATE INDEX IF NOT EXISTS parts_doc ON parts(doc, n);
CREATE INDEX IF NOT EXISTS parts_bare ON parts(doc DESC) WHERE vec IS NULL;
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(title, about, body, tokenize="unicode61 remove_diacritics 0", prefix='3');
CREATE VIRTUAL TABLE IF NOT EXISTS vocabulary USING fts5vocab(words, 'row');
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS terms (term TEXT PRIMARY KEY) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS sounds (ear TEXT NOT NULL, term TEXT NOT NULL, PRIMARY KEY (ear, term)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS picks (q TEXT NOT NULL, uri TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 1, at REAL NOT NULL, PRIMARY KEY (q, uri)) WITHOUT ROWID;
"""
SCHEMA = zlib.crc32(TABLES.encode(), VERSION) >> 1      # another shape, or other stems, have another number by themselves
RETRY_S = 3600.0


class FindIndex:
    settle_s = 60.0                 # a thing that changes is read again when it has been still this long

    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._lock = threading.RLock()                                # writes
        self._read_lock = threading.Lock()
        self._db = self._open()
        if self._db.execute("PRAGMA user_version").fetchone()[0] not in (0, SCHEMA):
            # Everything here is made from what the apps hold: another shape is made again, only what was picked stays.
            for name in ("vocabulary", "words", "docs", "parts", "sounds", "terms", "meta"):
                self._db.execute(f"DROP TABLE IF EXISTS {name}")
        self._db.executescript(TABLES + f"PRAGMA user_version={SCHEMA};")
        self._db.commit()
        self._reader = self._open()
        self._count: tuple[float, int] = (0.0, 0)
        self._vectors: Optional[dict[str, Any]] = None                # what is in memory of the vectors
        self._fresh: list[tuple[int, int, bytes]] = []                # added since they were read
        self._usual: Optional[float] = None
        self._told: set[str] = set()                                  # terms already in their table
        self._stale: set[int] = set()                                 # docs whose vectors in memory are no longer theirs

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, check_same_thread=False, timeout=20)
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA cache_size=-16000")
        return db

    def close(self) -> None:
        with self._lock, self._read_lock:
            self._db.close()
            self._reader.close()

    # -- keeping it up to date -------------------------------------------------------------------------------------------
    def meta(self, key: str, value: Optional[str] = None) -> str:
        with self._lock:
            if value is not None:
                self._db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)", (key, value))
                self._db.commit()
                return value
            row = self._db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else ""

    def put(self, rows: Iterable[dict[str, Any]]) -> int:
        """Things as lists show them: ``{uri, app, kind, type, title, summary, project, extra, formats, updated, created, revision,
        source}``. The words are there at once; content and meaning come later (:meth:`unread`, :meth:`bare`)."""
        done = 0
        with self._lock:
            for r in rows:
                row = {"summary": "", "project": "", "extra": "", "updated": "", "created": "", "revision": "", "source": "things", **{k: v for k, v in r.items() if v is not None}}
                formats = row.get("formats") or ""
                formats = formats if isinstance(formats, str) else " ".join(formats)
                values = (row["app"], row["kind"], row["type"], str(row["title"])[:300], str(row["summary"])[:400], str(row["project"])[:200], str(row["extra"])[:600], formats,
                          row["updated"], row["created"], _when(row["updated"] or row["created"]), str(row["revision"]), row["source"])
                old = self._db.execute("SELECT id, app, kind, type, title, summary, project, extra, formats, updated, created, at, revision, source FROM docs WHERE uri=?", (row["uri"],)).fetchone()
                if old and old[1:] == values:
                    continue
                if old and SOURCES.get(old[13], 0) > SOURCES.get(row["source"], 0):
                    continue                                           # its own app knows it better than the memory does
                done += 1
                if old is None:
                    doc = self._db.execute("INSERT INTO docs(uri, app, kind, type, title, summary, project, extra, formats, updated, created, at, revision, source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                           (row["uri"], *values)).lastrowid
                    body = " "
                else:
                    doc = old[0]
                    self._db.execute("UPDATE docs SET app=?, kind=?, type=?, title=?, summary=?, project=?, extra=?, formats=?, updated=?, created=?, at=?, revision=?, source=? WHERE id=?", (*values, doc))
                    if old[12] != values[11]:                          # read again soon, not at every key somebody presses
                        self._db.execute("UPDATE docs SET tried=? WHERE id=?", (time.time() - RETRY_S + self.settle_s, doc))
                    if old[3:8] == values[2:7]:
                        continue                                       # only its date or its revision: the words are the same
                    found = self._db.execute("SELECT body FROM words WHERE rowid=?", (doc,)).fetchone()
                    body = found[0] if found else " "
                    self._db.execute("DELETE FROM words WHERE rowid=?", (doc,))
                about = stems(f"{values[4]} {values[5]} {values[6]}")
                self._db.execute("INSERT INTO words(rowid, title, about, body) VALUES(?,?,?,?)", (doc, stems(values[3]), about, body))
                self._days(doc)
                named = {w for w in stems(f"{values[3]} {values[5]}").split() if len(w) > 2 and not w.isdigit()}
                self._db.executemany("INSERT OR IGNORE INTO sounds(ear, term) VALUES(?,?)", [(ear(w), w) for w in named])
                self._terms(f"{stems(values[3])}{about}")
                self._card(doc)
            self._db.commit()
        return done

    def _card(self, doc: int) -> None:
        title, summary, project, extra = self._db.execute("SELECT title, summary, project, extra FROM docs WHERE id=?", (doc,)).fetchone()
        first = self._db.execute("SELECT text FROM parts WHERE doc=? AND n=1", (doc,)).fetchone()
        text = ". ".join(t for t in (title, summary, extra.split("\n")[0], project, first[0][:360] if first else "") if t)
        old = self._db.execute("SELECT id, text FROM parts WHERE doc=? AND n=0", (doc,)).fetchone()
        if old is None:
            self._db.execute("INSERT INTO parts(doc, n, text) VALUES(?,0,?)", (doc, text))
        elif old[1] != text:
            self._db.execute("UPDATE parts SET text=?, vec=NULL WHERE id=?", (text, old[0]))
            self._stale.add(doc)

    def _terms(self, said: str) -> None:
        """Every word there is, in a table that answers fast whether a word exists (the one of FTS5 takes its time)."""
        new = {w for w in said.split() if len(w) > 2 and not w.isdigit()} - self._told
        self._db.executemany("INSERT OR IGNORE INTO terms(term) VALUES(?)", [(w,) for w in new])
        self._told = new if len(self._told) > 200_000 else self._told | new

    def _days(self, doc: int) -> None:
        """The dates a thing says it is of: an invoice scanned today is still of November."""
        title, summary, updated = self._db.execute("SELECT title, summary, updated FROM docs WHERE id=?", (doc,)).fetchone()
        first = self._db.execute("SELECT text FROM parts WHERE doc=? AND n=1", (doc,)).fetchone()
        try:
            said = find_dates(f"{title}. {summary}. {first[0] if first else ''}", today=updated[:10] or None)
        except ValueError:
            said = []
        days = list(dict.fromkeys(hit.date.isoformat() for hit in said if 1990 < hit.date.year < 2100))[:4]
        self._db.execute("UPDATE docs SET days=? WHERE id=?", (" ".join(days), doc))

    def read(self, uri: str, revision: str, text: Any) -> bool:
        """The content of a thing at a revision (``""`` when it has none to read)."""
        with self._lock:
            found = self._db.execute("SELECT id FROM docs WHERE uri=?", (uri,)).fetchone()
            if found is None:
                return False
            doc, text = found[0], plain(text)
            cut = passages(text)
            old = {(n, t): v for n, t, v in self._db.execute("SELECT n, text, vec FROM parts WHERE doc=? AND n>0", (doc,))}
            if [t for _, t in cut[:MAX_PARTS]] != [t for (_, t) in sorted(old)]:
                kept = {t: v for (_, t), v in old.items() if v is not None}
                self._db.execute("DELETE FROM parts WHERE doc=? AND n>0", (doc,))
                self._db.executemany("INSERT INTO parts(doc, n, at, text, vec) VALUES(?,?,?,?,?)", [(doc, n + 1, at, t, kept.get(t)) for n, (at, t) in enumerate(cut[:MAX_PARTS])])
                self._stale.add(doc)
                said = stems(text)
                self._db.execute("UPDATE words SET body=? WHERE rowid=?", (said, doc))
                self._terms(said)
                self._days(doc)
                self._card(doc)
            self._db.execute("UPDATE docs SET read_rev=?, tried=? WHERE id=?", (revision, time.time(), doc))
            self._db.commit()
        return True

    def read_if_bare(self, uri: str, revision: str, text: Any) -> bool:
        """The content of a thing as somebody else keeps it: it serves until its own app is asked."""
        with self._lock:
            found = self._db.execute("SELECT source, read_rev FROM docs WHERE uri=?", (uri,)).fetchone()
        if found is None or (found[0] != "memory" and found[1] is not None):
            return False
        return self.read(uri, revision if found[0] == "memory" else "~kept", text)

    def skip(self, uri: str) -> None:
        """Its app could not be read now: others go first."""
        with self._lock:
            self._db.execute("UPDATE docs SET tried=? WHERE uri=?", (time.time(), uri))
            self._db.commit()

    def drop(self, uris: Iterable[str]) -> int:
        done = 0
        with self._lock:
            for uri in uris:
                found = self._db.execute("SELECT id FROM docs WHERE uri=?", (uri,)).fetchone()
                if found:
                    for sql in ("DELETE FROM parts WHERE doc=?", "DELETE FROM words WHERE rowid=?", "DELETE FROM docs WHERE id=?"):
                        self._db.execute(sql, found)
                    self._stale.add(found[0])
                    done += 1
            self._db.commit()
        return done

    def clear(self) -> None:
        """Forget everything but what the person picked."""
        with self._read_lock, self._lock:
            for table in ("parts", "words", "docs", "sounds", "terms", "meta"):
                self._db.execute(f"DELETE FROM {table}")
            self._db.commit()
            self._vectors, self._fresh, self._stale, self._count, self._told = None, [], set(), (0.0, 0), set()

    def picked(self, q: str, uri: str) -> None:
        """Somebody opened this thing after asking for that: next time it goes first."""
        key = stems(q).strip()
        if key and uri.startswith("hoard://"):
            with self._lock:
                self._db.execute("INSERT INTO picks(q, uri, at) VALUES(?,?,?) ON CONFLICT(q, uri) DO UPDATE SET n=n+1, at=excluded.at", (key, uri, time.time()))
                self._db.commit()

    def people(self) -> dict[str, list[str]]:
        """``{who somebody is: names}`` from the contacts: the stem of «hermana» gives «lucia» and «ferrer»."""
        out: dict[str, list[list[str]]] = {}
        with self._read_lock:
            rows = self._reader.execute("SELECT title, summary FROM docs WHERE type='contact' ORDER BY at DESC LIMIT 3000").fetchall()
        for title, summary in rows:
            names = [stem(w) for w in words(title) if len(w) > 2 and w not in ("don", "dona", "dra", "srta")][:2]
            for role in {stem(w) for w in words(summary)} & RELATIONS:
                out.setdefault(role, []).append(names)
        return {role: list(dict.fromkeys(n for names in who for n in names)) for role, who in out.items() if len(who) <= 3}

    def ready(self) -> bool:
        return self._vectors is not None

    def known(self, source: str = "things") -> dict[str, str]:
        with self._read_lock:
            return dict(self._reader.execute("SELECT uri, revision FROM docs WHERE source=?", (source,)))

    def unread(self, limit: int, apps: Iterable[str], retry_s: float = RETRY_S) -> list[dict[str, Any]]:
        """Things whose content is not the one of now, newest first, of these apps."""
        apps = list(apps)
        with self._read_lock:
            rows = self._reader.execute(f"""SELECT uri, app, kind, type, revision, formats, updated FROM docs WHERE (read_rev IS NULL OR read_rev<>revision) AND source<>'memory'
                AND tried<? AND app IN ({','.join('?' * len(apps))}) ORDER BY at DESC LIMIT ?""", (time.time() - retry_s, *apps, limit)).fetchall()
        return [dict(zip(("uri", "app", "kind", "type", "revision", "formats", "updated"), r)) for r in rows]

    def unread_by_app(self) -> dict[str, int]:
        with self._read_lock:
            return dict(self._reader.execute("SELECT app, count(*) FROM docs WHERE (read_rev IS NULL OR read_rev<>revision) AND source<>'memory' GROUP BY app").fetchall())

    def bare(self, limit: int) -> list[tuple[int, int, str]]:
        """``(part, doc, text)`` still without a vector; what entered last goes first."""
        with self._read_lock:
            return self._reader.execute("SELECT id, doc, text FROM parts WHERE vec IS NULL ORDER BY doc DESC LIMIT ?", (limit,)).fetchall()

    def set_vectors(self, parts: list[tuple[int, int, str]], vectors: Any) -> None:
        import numpy as np
        small = np.clip(np.rint(vectors * 127.0 / np.maximum(np.abs(vectors).max(1, keepdims=True), 1e-9)), -127, 127).astype(np.int8)
        with self._lock:
            for (part, doc, text), vec in zip(parts, small):
                blob = vec.tobytes()
                if self._db.execute("UPDATE parts SET vec=? WHERE id=? AND text=?", (blob, part, text)).rowcount:
                    self._fresh.append((part, doc, blob))
            self._db.commit()

    def use_model(self, model_id: str) -> None:
        """Vectors of another model are of no use: they are made again."""
        if self.meta("model") != model_id:
            with self._lock:
                self._db.execute("UPDATE parts SET vec=NULL WHERE vec IS NOT NULL")
                self._db.commit()
                self._vectors, self._fresh = None, []
            self.meta("model", model_id)

    def counts(self) -> dict[str, int]:
        with self._read_lock:
            one = lambda sql: self._reader.execute(sql).fetchone()[0]  # noqa: E731
            return {"things": one("SELECT count(*) FROM docs"), "unread": one("SELECT count(*) FROM docs WHERE (read_rev IS NULL OR read_rev<>revision) AND source<>'memory'"),
                    "passages": one("SELECT count(*) FROM parts"), "without_vector": one("SELECT count(*) FROM parts WHERE vec IS NULL")}

    # -- meaning ------------------------------------------------------------------------------------------------------------
    def warm(self) -> int:
        """Bring the vectors to memory (some 440 bytes a passage); how many there are."""
        import numpy as np
        with self._lock:
            held = self._vectors
            if held is None or len(self._fresh) > 4000 or len(self._stale) > 2000:
                self._fresh, self._stale = [], set()
                rows = self._db.execute("SELECT id, doc, vec FROM parts WHERE vec IS NOT NULL ORDER BY id").fetchall()
                width = len(rows[0][2]) if rows else 384
                rows = [r for r in rows if len(r[2]) == width]
                small = np.frombuffer(b"".join(r[2] for r in rows), dtype=np.int8).reshape(len(rows), width) if rows else np.zeros((0, width), np.int8)
                held = self._vectors = {"part": np.array([r[0] for r in rows], np.int64), "doc": np.array([r[1] for r in rows], np.int64), "small": small, **self._shapes(small)}
            elif self._fresh or self._stale:
                keep = ~np.isin(held["doc"], np.array(list(self._stale), np.int64)) if self._stale else np.ones(len(held["doc"]), bool)
                fresh, self._fresh = self._fresh, []
                again = self._db.execute(f"SELECT id, doc, vec FROM parts WHERE vec IS NOT NULL AND doc IN ({','.join(str(d) for d in self._stale)})").fetchall() if self._stale else []
                new = {r[0]: r for r in fresh if r[1] not in self._stale}
                new.update({r[0]: r for r in again})
                self._stale = set()
                added = list(new.values())
                small = np.frombuffer(b"".join(r[2] for r in added), np.int8).reshape(len(added), -1) if added else np.zeros((0, held["small"].shape[1]), np.int8)
                if added and small.shape[1] != held["small"].shape[1]:
                    self._vectors = None
                    return self.warm()
                held = self._vectors = {"part": np.concatenate([held["part"][keep], np.array([r[0] for r in added], np.int64)]),
                                        "doc": np.concatenate([held["doc"][keep], np.array([r[1] for r in added], np.int64)]),
                                        "small": (both := np.concatenate([held["small"][keep], small])), **self._shapes(both)}
            return len(held["part"])

    def _shapes(self, small: Any) -> dict[str, Any]:
        """What :meth:`near` needs beside the vectors: their lengths and, when they are many, a short copy."""
        import numpy as np
        short = np.ascontiguousarray(small[:, :128]) if len(small) > ALL else None
        return {"size": self._sizes(small), "short": short, "short_size": self._sizes(short) if short is not None else None}

    @staticmethod
    def _sizes(small: Any) -> Any:
        """The length of each stored vector."""
        import numpy as np
        out = np.empty(len(small), np.float32)
        for start in range(0, len(small), 20_000):
            some = small[start:start + 20_000].astype(np.float32)
            out[start:start + 20_000] = np.sqrt(np.einsum("ij,ij->i", some, some))
        return np.maximum(out, 1.0)

    def cool(self) -> None:
        with self._lock:
            self._vectors, self._fresh, self._stale = None, [], set()

    def near(self, vector: Any, count: int = 120, docs: Optional[Any] = None, also: Iterable[int] = ()) -> tuple[dict[int, tuple[float, int]], float]:
        """``{doc: (closeness, part)}`` of the things nearest in meaning and of those in ``also``, and the closeness of a thing that has
        nothing to do. Every passage is compared, up to :data:`ALL`; with more, their first 128 numbers (the model keeps what matters
        most there) say which ones are."""
        import numpy as np
        from .. import encoder
        self.warm()
        held = self._vectors
        if held is None or not len(held["part"]):
            return {}, 0.0
        doc, rows = held["doc"], None
        if docs is not None:
            rows = np.flatnonzero(np.isin(doc, docs))
            if not len(rows):
                return {}, 0.0
        elif len(doc) > ALL:
            rough = encoder.products(held["short"], np.asarray(vector)[:128]) / held["short_size"]
            rows = np.argpartition(-rough, FIRST)[:FIRST]
            named = np.array(sorted(also), np.int64)
            if len(named):
                rows = np.union1d(rows, np.flatnonzero(np.isin(doc, named)))
        small = held["small"] if rows is None else held["small"][rows]
        close = encoder.products(small, vector) / (held["size"] if rows is None else held["size"][rows])
        at = np.arange(len(doc)) if rows is None else rows
        # An unrelated thing is the middle of them all; of a few picked ones, what was measured over everything last.
        if rows is None:
            self._usual = base = float(np.median(close))
        else:
            base = self._usual if docs is None and self._usual is not None else min(BASE, float(np.median(close)))
        out: dict[int, tuple[float, int]] = {}
        best = np.argpartition(-close, min(len(close) - 1, count * 12))[:count * 12]
        for i in best[np.argsort(-close[best])]:
            d = int(doc[at[i]])
            if d not in out:
                out[d] = (float(close[i]), int(held["part"][at[i]]))
                if len(out) >= count:
                    break
        others = np.array([d for d in also if d not in out], np.int64)
        for i in np.flatnonzero(np.isin(doc[at], others)) if len(others) else ():
            d = int(doc[at[i]])
            if d not in out or close[i] > out[d][0]:
                out[d] = (float(close[i]), int(held["part"][at[i]]))
        return out, base

    # -- the search -----------------------------------------------------------------------------------------------------------
    def total(self) -> int:
        when, count = self._count
        if not when or time.monotonic() - when > 30:
            count = self._reader.execute("SELECT count(*) FROM docs").fetchone()[0]
            self._count = (time.monotonic(), count)
        return count

    def _known_words(self, roots: Iterable[str]) -> dict[str, int]:
        roots = list(dict.fromkeys(roots))
        out: dict[str, int] = {}
        for i in range(0, len(roots), 800):
            block = roots[i:i + 800]
            out.update(self._reader.execute(f"SELECT term, doc FROM vocabulary WHERE term IN ({','.join('?' * len(block))})", block).fetchall())
        return out

    def _existing(self, some: Iterable[str]) -> list[str]:
        some, out = list(some), []
        for i in range(0, len(some), 800):
            block = some[i:i + 800]
            out += [r[0] for r in self._reader.execute(f"SELECT term FROM terms WHERE term IN ({','.join('?' * len(block))})", block)]
        return out

    def _widen(self, asked: Asked) -> dict[str, int]:
        """Slips of the fingers and words still being typed; how many things have each word."""
        have = self._known_words(w for t in asked.terms for w in t.ways)
        for term in asked.terms:
            if term.prefix and len(term.prefix) >= 3:
                low = term.prefix
                rows = self._reader.execute("SELECT term, doc FROM vocabulary WHERE term>=? AND term<? ORDER BY doc DESC LIMIT 12", (low, low[:-1] + chr(ord(low[-1]) + 1))).fetchall()
                for other, docs in rows:
                    if other not in term.ways and len(other) - len(low) <= 6:
                        term.ways[other] = 0.75 if not have.get(term.root) else 0.5
                        have[other] = docs
            if not have.get(term.root) and len(term.root) >= 4 and not term.root.isdigit() and not any(v >= 0.7 and have.get(w) for w, v in term.ways.items()):
                close = self._known_words(self._existing(near_misses(term.root)) if len(term.word) <= 24 else ())
                close.update(self._heard(term))
                for other, docs in sorted(close.items(), key=lambda p: -p[1])[:4]:
                    if len(other) >= 3:
                        term.ways.setdefault(other, 0.8)
                        have[other] = docs
        return have

    def _heard(self, term: Any) -> dict[str, int]:
        """The words in the names of things that sound like one nobody has: somebody said it aloud, or wrote it by ear."""
        sound = ear(term.root)
        sounds = [sound, *near_misses(sound)] if 5 <= len(sound) <= 20 else [sound]
        found: list[str] = []
        for i in range(0, len(sounds), 800):
            block = sounds[i:i + 800]
            found += [r[0] for r in self._reader.execute(f"SELECT term FROM sounds WHERE ear IN ({','.join('?' * len(block))})", block)]
        return self._known_words(found) if found else {}

    def search(self, asked: Asked, vector: Any = None, *, limit: int = 12, today: Optional[date] = None, types: Iterable[str] = (), apps: Iterable[str] = (),
               since: str = "", until: str = "", people: Optional[dict[str, list[str]]] = None) -> dict[str, Any]:
        """The things for what was asked, best first. ``types``, ``apps``, ``since`` and ``until`` do filter. ``people`` gives a
        relation (the stem of «hermana») the names it may be written with."""
        with self._read_lock:
            return self._search(asked, vector, limit, today or date.today(), tuple(types), tuple(apps), since, until, people or {})

    def _search(self, asked: Asked, vector: Any, limit: int, today: date, types: tuple, apps: tuple, since: str, until: str, people: dict[str, list[str]]) -> dict[str, Any]:
        db, everything = self._reader, max(1, self.total())
        for term in asked.terms:
            for name in people.get(term.root, ()):
                term.ways.setdefault(name, 0.75)
        have = self._widen(asked)
        rarity = lambda n: math.log(1.0 + (everything - n + 0.5) / (n + 0.5))  # noqa: E731
        where, args = [], []
        if types:
            where.append("(" + " OR ".join("docs.type=? OR docs.type LIKE ?" for _ in types) + ")")
            args += [v for t in types for v in (t, t + "/%")]
        if apps:
            where.append(f"docs.app IN ({','.join('?' * len(apps))})")
            args += apps
        if since:
            where.append("docs.at>=?")
            args.append(_when(since))
        if until:
            where.append("docs.at<=?")
            args.append(_when(until if "T" in until else until + "T23:59:59Z"))
        clause = "".join(" AND " + w for w in where)
        close: dict[int, tuple[float, int]] = {}
        base = 0.0
        found: dict[int, float] = {}
        matching = [w for t in asked.terms for w in t.ways if have.get(w)]
        strong = [w for t in asked.terms if t.weight >= 0.4 or len(asked.terms) < 3 for w in t.ways if have.get(w)] or matching
        if strong:
            query = " OR ".join('"' + w.replace('"', "") + '"' for w in dict.fromkeys(strong))
            try:
                sql = f"SELECT words.rowid, bm25(words, 8.0, 4.0, 1.0) AS r FROM words{' CROSS JOIN docs ON docs.id=words.rowid' if where else ''} WHERE words MATCH ?{clause} ORDER BY r LIMIT 140"
                found = dict(db.execute(sql, (query, *args)).fetchall())
            except sqlite3.OperationalError:
                found = {}
        if vector is not None:
            only = None
            if where:
                import numpy as np
                only = np.array([r[0] for r in db.execute(f"SELECT id FROM docs WHERE 1{clause}", args)], np.int64)
            close, base = self.near(vector, 120, only, found)
        picks = {doc: n for doc, n in db.execute(f"SELECT docs.id, picks.n FROM picks JOIN docs ON docs.uri=picks.uri WHERE picks.q=?{clause}", (stems(asked.text).strip(), *args))}
        pool = dict.fromkeys([*found, *close, *picks])
        if asked.when or asked.types or asked.kinds or asked.apps or asked.latest or where or not asked.terms:
            extra, extra_args = [], []
            if asked.apps:
                extra.append(f"app IN ({','.join('?' * len(asked.apps))})")
                extra_args += list(asked.apps)
            elif asked.types:
                extra.append(f"type IN ({','.join('?' * len(asked.types))})")
                extra_args += list(asked.types)
            if asked.when:
                edge = lambda d, n: datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() + n * 86400  # noqa: E731
                months = {(asked.when.since + timedelta(days=n)).strftime("%Y-%m") for n in range(0, min(400, (asked.when.until - asked.when.since).days + 1), 15)} | {asked.when.until.strftime("%Y-%m")}
                extra.append("(at BETWEEN ? AND ?" + (" OR " + " OR ".join("days LIKE ?" for _ in months) if len(months) <= 4 else "") + ")")
                extra_args += [edge(asked.when.since, -4), edge(asked.when.until, 5), *(f"%{m}%" for m in months if len(months) <= 4)]
            sql = f"SELECT id FROM docs WHERE 1{''.join(' AND ' + e for e in extra)}{clause} ORDER BY at DESC LIMIT 60"
            pool.update(dict.fromkeys(r[0] for r in db.execute(sql, (*extra_args, *args))))
        if not pool:
            return {"hits": [], "considered": 0}
        ids = list(pool)
        marks = ",".join("?" * len(ids))
        names = ("id", "uri", "app", "kind", "type", "title", "summary", "project", "extra", "formats", "updated", "created", "at", "revision", "days", "source")
        docs = {r[0]: dict(zip(names, r)) for r in db.execute(f"SELECT {', '.join(names)} FROM docs WHERE id IN ({marks})", ids)}
        texts = {r[0]: r[1:] for r in db.execute(f"SELECT rowid, title, about, body FROM words WHERE rowid IN ({marks})", ids)}
        # how rare each word asked for is: a word nobody has says nothing about any thing
        weights = []
        for term in asked.terms:
            n = max([have.get(w, 0) for w, much in term.ways.items() if much >= 0.75] or [0]) or max([have.get(w, 0) for w in term.ways] or [0])
            weights.append(term.weight * rarity(n) if n else term.weight * rarity(0) * 0.55)
        whole = sum(weights) or 1.0
        top = max([c for c, _ in close.values()], default=0.0)
        span = max(SPAN[0], min(SPAN[1], top - base)) if close else 1.0
        now = datetime(today.year, today.month, today.day, tzinfo=timezone.utc).timestamp()
        ranked = []
        for doc, d in docs.items():
            title, about, body = texts.get(doc, (" ", " ", " "))
            got, hit, said = 0.0, [], low(d["title"] + " " + d["summary"])
            for term, weight in zip(asked.terms, weights):
                best = 0.0
                for way, much in term.ways.items():
                    if much <= best:
                        continue
                    needle = f" {way} "
                    credit = IN_TITLE if needle in title else IN_ABOUT if needle in about else IN_BODY if needle in body else 0.0
                    if credit and way == term.root and term.word not in said:
                        credit *= 0.94                                 # only another form of the word
                    best = max(best, credit * much)
                if best:
                    hit.append(term.root)
                    got += best * weight
            by_words = got / whole if asked.terms else 0.0
            meant, part = close.get(doc, (0.0, 0))
            by_meaning = max(0.0, min(1.0, (meant - base) / span)) if part else 0.0
            score = W["words"] * by_words + W["meaning"] * by_meaning if vector is not None else (W["words"] + W["meaning"]) * 0.85 * by_words
            if asked.terms and len(hit) == len(asked.terms):
                score += W["whole"]
            if d["type"] in asked.types:
                score += W["type"] * asked.types[d["type"]]
            if (d["app"], d["kind"]) in asked.kinds:
                score += W["kind"]
            if asked.formats and any(f in d["formats"] for f in asked.formats):
                score += W["format"]
            if d["app"] in asked.apps:
                score += W["app"] * asked.apps[d["app"]]
            if asked.when:
                days = [date.fromisoformat(day) for day in d["days"].split()]
                known = [datetime.fromtimestamp(t, timezone.utc).date() for t in {d["at"], _when(d["created"]) or d["at"]} if t]
                score += W["when"] * max([asked.when.fit(day) for day in days] + [asked.when.fit(day) * (0.6 if days else 1.0) for day in known] or [0.0])
            if doc in picks:
                score += W["picked"] * (1.0 - 0.5 ** picks[doc])
            if d["source"] == "memory":
                score += W["memory"]
            age = max(0.0, (now - d["at"]) / 86400.0) if d["at"] else 2000.0
            score += W["recent"] * 0.5 ** (age / 240.0)
            ranked.append((score, doc, by_words, by_meaning, part, hit))
        if asked.latest and ranked:
            # «La última factura»: among those that have what was asked, the newest.
            enough = 0.9 * max(r[2] for r in ranked)
            newest = sorted((r for r in ranked if r[2] >= enough), key=lambda r: -docs[r[1]]["at"])
            place = {r[1]: n for n, r in enumerate(newest)}
            ranked = [(r[0] + W["latest"] * 0.8 ** place[r[1]], *r[1:]) if r[1] in place else r for r in ranked]
        ranked.sort(key=lambda r: (-r[0], -docs[r[1]]["at"]))
        best = ranked[0][0]
        floor = max(0.25 if asked.terms else 0.0, best * 0.42)
        kept = [r for r in ranked[:max(limit, 1)] if r[0] >= floor]
        hits = []
        for score, doc, by_words, by_meaning, part, hit in kept:
            d = docs[doc]
            d.pop("id")
            hits.append({**d, "score": round(score, 4), "words": round(by_words, 3), "meaning": round(by_meaning, 3), "shown": self._shown(db, doc, asked, part, by_words, by_meaning)})
        return {"hits": hits, "considered": len(pool)}

    # -- the piece to show ---------------------------------------------------------------------------------------------------------
    def _shown(self, db: sqlite3.Connection, doc: int, asked: Asked, near: int, by_words: float, by_meaning: float) -> Optional[dict[str, Any]]:
        """The passage that answers, with the words found marked: ``{text, marks: [[from, to]], at, part}``."""
        ways = {w: much * t.weight for t in asked.terms for w, much in t.ways.items()}
        best, chosen = -1.0, None
        for part, n, at, text in db.execute("SELECT id, n, at, text FROM parts WHERE doc=? AND n>0 ORDER BY n", (doc,)):
            found = {stem(w) for w in WORD.findall(low(text))}
            worth = sum(ways[w] for w in found if w in ways) + (0.9 * by_meaning if part == near else 0.0) - 0.0001 * n
            if worth > best:
                best, chosen = worth, (n, at, text)
        if chosen is None:
            return None
        n, at, text = chosen
        even = low(text)
        even = even if len(even) == len(text) else fold(text)              # each letter in its place
        spots = [(m.start(), m.end(), ways[stem(m.group())]) for m in WORD.finditer(even) if stem(m.group()) in ways]
        size, start = 210, 0
        if len(text) > size:
            if spots:
                start = max((s for s, _, _ in spots), key=lambda s: sum(w for a, b, w in spots if s <= a and b <= s + size - 30))
                start = max(0, start - 30)
            cut = max((m.end() for m in _BOUNDARY.finditer(text) if m.end() <= start + 25 and start - m.end() < 60), default=None)
            start = cut if cut is not None else (text.find(" ", start) + 1 if start else 0)
        end = min(len(text), start + size)
        if end < len(text):
            space = text.rfind(" ", start + size // 2, end)
            end = space if space > 0 else end
        piece = text[start:end].replace("\n", " ")
        return {"text": piece, "marks": [[a - start, b - start] for a, b, _ in spots if a >= start and b <= end], "at": at + start, "before": start > 0 or n > 1, "after": end < len(text)}


__all__ = ["FindIndex", "passages", "plain", "W"]
