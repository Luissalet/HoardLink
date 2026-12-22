"""The family's event bus: one append-only log every app can write to and
anyone can read or follow.

An event is ``{id, ts, type, source, data}``. ``type`` is dotted and
lower-case (``links.watch.new``, ``hub.app.started``,
``agent.call``), ``source`` is the app id that emitted it (or ``hub``),
``data`` is a small JSON object — an id, a title, a path; never a whole
transcript. The log lives in ``<data>/events.db`` (SQLite, standard
library) so it survives hub restarts and can be queried by type, source,
time and id; ``follow()`` blocks until something newer than a given id
arrives, which is what the SSE stream and the rule engine use.

Only the hub writes here. Apps ``POST /api/events`` (see ``server.py``);
the rule engine (``rules.py``) reacts to what lands.
"""

from __future__ import annotations

import fnmatch
import json
import os
from queue import Empty, Full, Queue
import sqlite3
import threading
import time
from typing import Any, Callable, Iterable, Optional

from .. import trace
from .trace_catalog import TraceCatalog, canonical_app

MAX_DATA_BYTES = 16 * 1024
DEFAULT_KEEP = 20000        # non-trace rows kept after a prune
DEFAULT_KEEP_INTERNAL = 5000   # of the machinery's own rows below, kept apart so they never push out what the apps say
INTERNAL_TYPES = ("hub.call", "agent.call", "web.fetch", "web.search", "faustus.turn.completed",
                  "agora.usage.reported", "agora.agent.heartbeat", "faustus.turn.started", "faustus.turn.ended")
#: What stays of these once their rows are gone: how many there were in each minute, told apart by these fields of their data
#: (``EventLog.minutes``). Enough to see how a day went months later, for a few bytes a minute.
COUNTED: dict[str, tuple[str, ...]] = {"hub.call": ("caller", "app", "tool"), "agent.call": ("caller", "tool"), "web.fetch": ("caller",),
                                       "web.search": ("caller",), "faustus.turn.completed": ("origin", "model")}
KEEP_COUNTS_DAYS = 120
TRACE_TTL = 24 * 60 * 60
TRACE_PER_MINUTE = 120
TRACE_QUEUE_CAPACITY = 256
_TYPE_OK = set("abcdefghijklmnopqrstuvwxyz0123456789._-")


def normalize_type(raw: Any) -> str:
    t = str(raw or "").strip().lower().replace(" ", "_")
    t = "".join(ch for ch in t if ch in _TYPE_OK).strip("._")
    return t[:120]


#: Legacy event names -> the canonical job events (``<app>.job.queued|started|progress|done|failed|cancelled``).
#: ``legacy type -> (canonical type, data defaults)``; the defaults only fill keys the event does not carry.
#: Extend it with :func:`register_alias`; ``EventLog.emit`` stores the canonical type and keeps the name the app
#: used in ``data["_orig_type"]``, so rules and queries written against the old name keep working.
EVENT_ALIASES: dict[str, tuple[str, dict[str, Any]]] = {
    "pygmalion.job_queued": ("pygmalion.job.queued", {}),
    "pygmalion.job_done": ("pygmalion.job.done", {}),
    "hypatia.teacher_job.done": ("hypatia.job.done", {"kind": "teacher"}),
    "hypatia.teacher_job.no_model": ("hypatia.job.failed", {"kind": "teacher", "error": "no model available"}),
    "galton.run.done": ("galton.job.done", {"kind": "run"}),
    "lumiere.render.done": ("lumiere.job.done", {"kind": "render"}),
    "lumiere.render.failed": ("lumiere.job.failed", {"kind": "render"}),
    "lumiere.job.failed": ("lumiere.job.failed", {}),
    "links.media.done": ("links.job.done", {"kind": "download"}),
    "links.media.failed": ("links.job.failed", {"kind": "download"}),
    "midas.backtest.finished": ("midas.job.done", {"kind": "backtest"}),
    "vitruvius.render.done": ("vitruvius.job.done", {"kind": "render"}),
    "vitruvius.assay.done": ("vitruvius.job.done", {"kind": "assay"}),
}

#: Read-side aliases: the log keeps these names (the hub's own UI and rules use them), but readers that
#: follow jobs (the worktrack facet) see them as job events.
SOFT_ALIASES: dict[str, tuple[str, dict[str, Any]]] = {
    "hub.backup.done": ("hub.job.done", {"kind": "backup", "title": "backup"}),
    "hub.backup.failed": ("hub.job.failed", {"kind": "backup", "title": "backup"}),
}


def register_alias(legacy: str, canonical: str, **defaults: Any) -> None:
    """Add (or replace) an alias: events emitted as ``legacy`` are stored as ``canonical``."""
    EVENT_ALIASES[normalize_type(legacy)] = (normalize_type(canonical), dict(defaults))


def canonical_type(t: str) -> str:
    """The canonical name of event type ``t`` (itself when it has no alias)."""
    key = normalize_type(t)
    hit = EVENT_ALIASES.get(key)
    return hit[0] if hit else key


def canonicalize(etype: str, data: Optional[dict[str, Any]], *, soft: bool = False) -> tuple[str, dict[str, Any]]:
    """``(canonical type, data)`` for an event about to be stored: an aliased type is renamed, its
    defaults (``kind``...) fill what the event lacks and the original name is kept in ``_orig_type``.
    ``soft=True`` also applies :data:`SOFT_ALIASES` (for readers; the log never stores those renamed)."""
    hit = EVENT_ALIASES.get(etype) or (SOFT_ALIASES.get(etype) if soft else None)
    if not hit or hit[0] == etype:
        return etype, dict(data or {})
    out = dict(data or {})
    for k, v in hit[1].items():
        if out.get(k) in (None, ""):
            out[k] = v
    out["_orig_type"] = etype
    return hit[0], out


def event_names(event: dict[str, Any]) -> list[str]:
    """Every name an event answers to: its stored type and, when it was renamed, the one the app used."""
    names = [str(event.get("type") or "")]
    data = event.get("data")
    orig = data.get("_orig_type") if isinstance(data, dict) else None
    if orig and orig not in names:
        names.append(str(orig))
    return names


def matches(pattern: str, event_type: str) -> bool:
    """``links.*`` matches ``links.watch.new``; ``*`` matches all;
    an exact type matches itself. Several patterns may be joined by ``|``."""
    for p in str(pattern or "*").split("|"):
        p = p.strip() or "*"
        if p == "*" or fnmatch.fnmatchcase(event_type, p):
            return True
    return False


def _type_sql(pattern: str) -> tuple[str, list[Any]]:
    """A SQL condition that keeps every row ``pattern`` may match (the rows an alias renamed included: they answer
    to two names); the exact check stays in Python. Without it the row limit would cut the scan before the filter
    and "the last event of this type" would only look at the newest few rows."""
    conds, params = ["data LIKE ?"], ['%"_orig_type"%']
    for part in str(pattern or "*").split("|"):
        part = part.strip() or "*"
        if part == "*":
            return "", []
        if any(ch in part for ch in "*?["):
            conds.append("type GLOB ?"); params.append(part)
            continue
        for name in {part, canonical_type(part)}:
            conds.append("type = ?"); params.append(name)
    return "(" + " OR ".join(conds) + ")", params


def _by_minute(rows: Iterable[tuple[Any, ...]]) -> dict[tuple[int, str, str, str], list[Any]]:
    """Rows ``(ts, type, source, data)`` of :data:`COUNTED` added up: ``{(minute, type, source, fields): [n, bad, ms, tokens]}``."""
    out: dict[tuple[int, str, str, str], list[Any]] = {}
    for ts, etype, source, raw in rows:
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        fields = []
        for name in COUNTED[etype]:
            value = data.get(name)
            if isinstance(value, dict):          # who a turn was for: the app or the person, never the subject
                value = {k: value[k] for k in ("kind", "name") if value.get(k)}
            fields.append(value if isinstance(value, dict) else str(value or "")[:80])
        row = out.setdefault((int(ts // 60), etype, source, json.dumps(fields, ensure_ascii=False)), [0, 0, 0.0, 0])
        row[0] += 1
        row[1] += data.get("ok") is False or data.get("status") == "error"
        row[2] += _number(data.get("ms")) or _number(data.get("duration_s")) * 1000
        row[3] += int(_number(data.get("input_tokens")) + _number(data.get("output_tokens")))
    return out


def _number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


class EventLog:
    def __init__(self, path: Optional[str], *, keep: int = DEFAULT_KEEP, now: Callable[[], float] = time.time,
                 trace_settings: Optional[dict[str, Any]] = None,
                 trace_tools: Optional[Callable[[str], Optional[Iterable[str]]]] = None):
        self.path = path or ":memory:"
        self.keep = keep
        self._now = now
        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        if path:
            os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
            "type TEXT NOT NULL, source TEXT NOT NULL, data TEXT NOT NULL)"
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS events_ts ON events(ts)")
        self._db.execute("CREATE INDEX IF NOT EXISTS events_type ON events(type)")
        self._db.execute("CREATE INDEX IF NOT EXISTS events_trace_ts ON events(ts) WHERE type = 'trace.span'")
        self._db.execute("CREATE TABLE IF NOT EXISTS minutes (m INTEGER NOT NULL, type TEXT NOT NULL, source TEXT NOT NULL, what TEXT NOT NULL, "
                         "n INTEGER NOT NULL, bad INTEGER NOT NULL, ms REAL NOT NULL, tokens INTEGER NOT NULL, "
                         "PRIMARY KEY (m, type, source, what)) WITHOUT ROWID")
        self._db.commit()
        row = self._db.execute("SELECT seq FROM sqlite_sequence WHERE name = 'events'").fetchone()
        self.last_id = int(row[0]) if row else 0
        self._writes_since_prune = 0
        settings = trace_settings if isinstance(trace_settings, dict) else {}
        disabled = settings.get("disabled_apps")
        self._trace_disabled = {canonical_app(app) for app in disabled if trace.is_name(app)} if isinstance(disabled, list) else set()
        self._trace_catalog = TraceCatalog(settings, trace_tools)
        self._trace_queue = Queue(maxsize=TRACE_QUEUE_CAPACITY)
        self._trace_queue_lock = threading.Lock()
        self._trace_queue_stopped = threading.Event()
        self._trace_writer = None
        self._trace_dropped = 0
        rate = settings.get("sample_rate", 1.0)
        self._trace_rate = rate if type(rate) in (int, float) and 0 <= rate <= 1 else 1.0
        limit = settings.get("max_per_minute", TRACE_PER_MINUTE)
        self._trace_limit = min(max(0, limit), 6000) if type(limit) is int else TRACE_PER_MINUTE
        self._trace_on = settings.get("enabled", True) is not False and self._trace_rate > 0 and self._trace_limit > 0
        self._trace_minute = None
        self._trace_counts: dict[str, int] = {}
        self._trace_expiry = 0
        self._closed = False
        self._trace_janitor = None
        self._expire_trace_locked()

    # -- writing ------------------------------------------------------------
    def emit(self, type: str, data: Optional[dict[str, Any]] = None, *, source: str = "hub",
             ts: Optional[float] = None) -> Optional[dict[str, Any]]:
        etype = normalize_type(type)
        if not etype:
            raise ValueError("event type is required (e.g. 'links.watch.new')")
        if data is not None and not isinstance(data, dict):
            raise ValueError("event data must be an object")
        etype, data = canonicalize(etype, data)
        if etype == trace.EVENT_TYPE:
            events = self.emit_trace_spans([data], source=source)
            return events[0] if events else None
        payload = json.dumps(data, ensure_ascii=False, default=str)
        if len(payload.encode("utf-8")) > MAX_DATA_BYTES:
            raise ValueError(f"event data too large (> {MAX_DATA_BYTES} bytes): send ids, not contents")
        src = str(source or "hub").strip()[:60] or "hub"
        when = float(ts) if ts else self._now()
        return self._append([(etype, src, when, data, payload)])[0]

    def trace_enabled(self, caller: str, callee: str) -> bool:
        return (self._trace_on and canonical_app(caller) not in self._trace_disabled
                and canonical_app(callee) not in self._trace_disabled)

    def emit_trace_spans(self, spans, *, source: str) -> list[dict[str, Any]]:
        """Validate a bounded batch before any of its records reach SQLite."""
        if not isinstance(spans, list) or not 1 <= len(spans) <= trace.BATCH_LIMIT or not trace.is_name(source):
            raise ValueError("invalid trace span batch")
        entries = []
        now = self._now()
        for span in spans:
            trace.validate(span)
            origin = canonical_app(source)
            if origin != "hub" and canonical_app(span["caller"]) != origin:
                raise ValueError("trace caller must match the authenticated app")
            if self.trace_enabled(span["caller"], span["callee"]):
                sanitized = self._trace_catalog.normalize(span, hub_origin=origin == "hub")
                entries.append((trace.EVENT_TYPE, origin, now, sanitized, json.dumps(sanitized, ensure_ascii=False)))
        return self._append(entries, tracing=True)

    @property
    def trace_queue_dropped(self) -> int:
        with self._trace_queue_lock:
            return self._trace_dropped

    def enqueue_trace_span(self, span) -> bool:
        """Queue one proxy span without touching the database or subscribers."""
        with self._trace_queue_lock:
            if self._trace_queue_stopped.is_set():
                self._trace_dropped += 1
                return False
            if self._trace_writer is None:
                writer = threading.Thread(target=self._write_queued_traces, name="hub-trace-writer", daemon=True)
                try:
                    writer.start()
                except RuntimeError:
                    self._trace_dropped += 1
                    return False
                self._trace_writer = writer
            try:
                self._trace_queue.put_nowait(span)
            except Full:
                self._trace_dropped += 1
                return False
        return True

    def _write_queued_traces(self) -> None:
        queue = self._trace_queue
        while not self._trace_queue_stopped.is_set():
            try:
                batch = [queue.get(timeout=0.1)]
            except Empty:
                continue
            for _ in range(trace.BATCH_LIMIT - 1):
                try:
                    batch.append(queue.get_nowait())
                except Empty:
                    break
            try:
                if self._trace_queue_stopped.is_set():
                    with self._trace_queue_lock:
                        self._trace_dropped += len(batch)
                else:
                    self.emit_trace_spans(batch, source="hub")
            except Exception:  # noqa: BLE001 - telemetry never stops the worker
                with self._trace_queue_lock:
                    self._trace_dropped += len(batch)
            finally:
                for _ in batch:
                    queue.task_done()

    def _sample_trace_locked(self, data, when) -> bool:
        caller = data["caller"]
        if not self.trace_enabled(caller, data["callee"]):
            return False
        if int(data["trace_id"][:8], 16) >= self._trace_rate * 2**32:
            return False
        minute = int(when // 60)
        if minute != self._trace_minute:
            self._trace_minute = minute
            self._trace_counts.clear()
        key = caller.casefold()
        count = self._trace_counts.get(key, 0)
        if count >= self._trace_limit:
            return False
        self._trace_counts[key] = count + 1
        return True

    def _append(self, entries, *, tracing=False):
        events = []
        with self._cv:
            self._expire_trace_locked()
            with self._db:
                for etype, source, when, data, payload in entries:
                    if tracing and not self._sample_trace_locked(data, when):
                        continue
                    cur = self._db.execute("INSERT INTO events (ts, type, source, data) VALUES (?, ?, ?, ?)",
                                           (when, etype, source, payload))
                    events.append({"id": int(cur.lastrowid), "ts": when, "type": etype, "source": source, "data": data})
            if not events:
                return events
            self.last_id = events[-1]["id"]
            if tracing:
                self._trace_expiry = min(self._trace_expiry, events[0]["ts"] + TRACE_TTL)
            else:
                self._writes_since_prune += len(events)
                if self._writes_since_prune >= 500:
                    self._prune_locked()
            listeners = list(self._listeners)
            self._cv.notify_all()
        for event in events:
            for fn in listeners:
                try:
                    fn(event)
                except Exception:  # noqa: BLE001
                    pass
        return events

    def _expire_trace_locked(self) -> None:
        now = self._now()
        if now < self._trace_expiry:
            return
        with self._db:
            self._db.execute("DELETE FROM events WHERE type = 'trace.span' AND ts <= ?", (now - TRACE_TTL,))
            row = self._db.execute("SELECT MIN(ts) FROM events WHERE type = 'trace.span'").fetchone()
        self._trace_expiry = float("inf") if row[0] is None else row[0] + TRACE_TTL

    def start_trace_retention(self) -> None:
        """Expire traces even when the running Hub has no event readers."""
        with self._cv:
            if self._closed or self._trace_janitor is not None:
                return
            self._trace_janitor = threading.Thread(target=self._retain_trace, name="hub-trace-retention", daemon=True)
            self._trace_janitor.start()

    def _retain_trace(self) -> None:
        with self._cv:
            while not self._closed:
                try:
                    self._expire_trace_locked()
                    delay = min(60, self._trace_expiry - self._now())
                except sqlite3.Error:
                    delay = 60
                self._cv.wait(timeout=max(0, delay))

    def _prune_locked(self) -> None:
        self._writes_since_prune = 0
        self._expire_trace_locked()
        # Two allowances: the calls, page reads and usage reports of the machinery come by the thousand each day, and
        # with a single one they left the log remembering a day instead of the months of things that happened.
        marks = ", ".join("?" for _ in INTERNAL_TYPES)
        keep = max(0, int(self.keep))
        self._count_what_goes_locked(marks, min(keep, DEFAULT_KEEP_INTERNAL))
        for scope, allowance in ((f"type IN ({marks})", min(keep, DEFAULT_KEEP_INTERNAL)),
                                 (f"type != 'trace.span' AND type NOT IN ({marks})", keep)):
            self._db.execute(f"DELETE FROM events WHERE {scope} AND id <= "
                             f"(SELECT id FROM events WHERE {scope} ORDER BY id DESC LIMIT 1 OFFSET ?)",
                             (*INTERNAL_TYPES, *INTERNAL_TYPES, allowance))
        self._db.commit()

    def _count_what_goes_locked(self, marks: str, allowance: int) -> None:
        """Add the machinery's rows about to be pruned to their minutes. Same transaction as the delete: a row is counted once."""
        counted = ", ".join("?" for _ in COUNTED)
        rows = self._db.execute(f"SELECT ts, type, source, data FROM events WHERE type IN ({counted}) AND id <= "
                                f"(SELECT id FROM events WHERE type IN ({marks}) ORDER BY id DESC LIMIT 1 OFFSET ?)",
                                (*COUNTED, *INTERNAL_TYPES, allowance))
        self._db.executemany("INSERT INTO minutes VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (m, type, source, what) DO UPDATE SET "
                             "n = n + excluded.n, bad = bad + excluded.bad, ms = ms + excluded.ms, tokens = tokens + excluded.tokens",
                             [(*key, *sums) for key, sums in _by_minute(rows).items()])
        self._db.execute("DELETE FROM minutes WHERE m < ?", (int((self._now() - KEEP_COUNTS_DAYS * 86400) // 60),))

    def prune(self, keep: Optional[int] = None) -> int:
        with self._cv:
            if keep is not None:
                self.keep = int(keep)
            before = self.count()
            self._prune_locked()
            return before - self.count()

    def subscribe(self, fn: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        """Call ``fn(event)`` on every new event (from the emitting thread).
        Returns an unsubscribe function."""
        with self._lock:
            self._listeners.append(fn)

        def off() -> None:
            with self._lock:
                if fn in self._listeners:
                    self._listeners.remove(fn)
        return off

    # -- reading ------------------------------------------------------------
    def trace_window(self, seconds: int) -> tuple[float, list[dict[str, Any]]]:
        """Read trace metadata for the full interval, newest receipts first."""
        with self._lock:
            self._expire_trace_locked()
            now = self._now()
            rows = self._db.execute(
                "SELECT data FROM events WHERE type = 'trace.span' AND ts BETWEEN ? AND ? "
                "ORDER BY ts DESC, id DESC", (now - seconds, now),
            ).fetchall()
        spans = []
        for (data,) in rows:
            try:
                span = json.loads(data)
                trace.validate(span)
            except ValueError:
                continue
            spans.append(span)
        return now, spans

    @staticmethod
    def _row(r: tuple[Any, ...]) -> dict[str, Any]:
        try:
            data = json.loads(r[4])
        except ValueError:
            data = {}
        return {"id": int(r[0]), "ts": float(r[1]), "type": r[2], "source": r[3], "data": data}

    def query(self, *, since_id: int = 0, type: Optional[str] = None, source: Optional[str] = None,
              since_ts: Optional[float] = None, until_ts: Optional[float] = None, text: Optional[str] = None,
              limit: int = 100, newest_first: bool = True, exclude_types: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        where, params = ["1=1"], []
        if since_id:
            where.append("id > ?"); params.append(int(since_id))
        if source:
            where.append("source = ?"); params.append(str(source))
        if since_ts is not None:
            where.append("ts >= ?"); params.append(float(since_ts))
        if until_ts is not None:
            where.append("ts <= ?"); params.append(float(until_ts))
        if text:
            where.append("(type LIKE ? OR data LIKE ?)"); params += [f"%{text}%", f"%{text}%"]
        if type:
            cond, extra = _type_sql(type)
            if cond:
                where.append(cond); params += extra
        if exclude_types:
            where.append("type NOT IN (" + ", ".join("?" for _ in exclude_types) + ")")
            params.extend(exclude_types)
        limit = max(1, min(int(limit or 100), 2000))
        order = "DESC" if newest_first and not since_id else "ASC"
        sql = f"SELECT id, ts, type, source, data FROM events WHERE {' AND '.join(where)} ORDER BY id {order} LIMIT ?"
        with self._lock:
            self._expire_trace_locked()
            rows = self._db.execute(sql, (*params, limit * (4 if type else 1))).fetchall()   # the SQL filter also lets through rows an alias renamed
        out = [self._row(r) for r in rows]
        if type:
            out = [e for e in out if any(matches(type, n) for n in event_names(e))][:limit]
        return out

    def get(self, event_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            self._expire_trace_locked()
            r = self._db.execute("SELECT id, ts, type, source, data FROM events WHERE id = ?", (int(event_id),)).fetchone()
        return self._row(r) if r else None

    def count(self) -> int:
        with self._lock:
            self._expire_trace_locked()
            return int(self._db.execute("SELECT COUNT(*) FROM events").fetchone()[0])

    def stats(self, since_ts: Optional[float] = None) -> dict[str, Any]:
        where, params = ("WHERE ts >= ?", (float(since_ts),)) if since_ts else ("", ())
        with self._lock:
            self._expire_trace_locked()
            by_type = self._db.execute(f"SELECT type, COUNT(*) FROM events {where} GROUP BY type ORDER BY 2 DESC LIMIT 50", params).fetchall()
            by_source = self._db.execute(f"SELECT source, COUNT(*) FROM events {where} GROUP BY source ORDER BY 2 DESC", params).fetchall()
            total = self._db.execute(f"SELECT COUNT(*), MIN(ts), MAX(ts) FROM events {where}", params).fetchone()
        return {"total": int(total[0] or 0), "first_ts": total[1], "last_ts": total[2],
                "by_type": [{"type": t, "count": int(c)} for t, c in by_type],
                "by_source": [{"source": s, "count": int(c)} for s, c in by_source], "last_id": self.last_id,
                "trace_queue_dropped": self.trace_queue_dropped}

    def counts(self, since_ts: Optional[float] = None, limit: int = 2000) -> list[dict[str, Any]]:
        """Counts of events per (source, type) since ``since_ts``, most first: the whole window, never the data."""
        where, params = ("WHERE ts >= ?", (float(since_ts),)) if since_ts else ("", ())
        with self._lock:
            rows = self._db.execute(f"SELECT source, type, COUNT(*) FROM events {where} GROUP BY source, type "
                                    f"ORDER BY 3 DESC LIMIT ?", (*params, max(1, int(limit)))).fetchall()
        return [{"source": s, "type": t, "count": int(c)} for s, t, c in rows]

    def about_things(self, since_ts: float, limit: int = 200) -> list[dict[str, Any]]:
        """The newest events since ``since_ts`` that name a thing of the family by its address (``data.uri``)."""
        with self._lock:
            rows = self._db.execute("SELECT id, ts, type, source, data FROM events WHERE ts >= ? AND data LIKE '%\"uri\"%hoard://%' "
                                    "ORDER BY id DESC LIMIT ?", (float(since_ts), max(1, min(int(limit), 1000)))).fetchall()
        return [e for e in map(self._row, rows)
                if isinstance(e.get("data"), dict) and str(e["data"].get("uri") or "").startswith("hoard://")]

    def minutes(self, since_ts: float, until_ts: float, types: Optional[Iterable[str]] = None) -> list[dict[str, Any]]:
        """How much the machinery did in each minute of a stretch, also where its rows are gone: ``{ts (start of the minute), type,
        source, data (the fields of COUNTED), n, bad, ms, tokens}``, oldest first. ``types`` leaves only some of :data:`COUNTED`."""
        wanted = [t for t in COUNTED if types is None or t in set(types)]
        if not wanted:
            return []
        marks, first, last = ", ".join("?" for _ in wanted), int(since_ts // 60), int(until_ts // 60)
        with self._lock:
            held = _by_minute(self._db.execute(f"SELECT ts, type, source, data FROM events WHERE ts >= ? AND ts < ? AND type IN ({marks})",
                                               (first * 60, (last + 1) * 60, *wanted)))
            gone = self._db.execute(f"SELECT m, type, source, what, n, bad, ms, tokens FROM minutes WHERE m >= ? AND m <= ? AND type IN ({marks})",
                                    (first, last, *wanted)).fetchall()
        for m, etype, source, what, *sums in gone:       # the minute the prune stopped at is in both, with different rows
            key = (m, etype, source, what)
            held[key] = [a + b for a, b in zip(held.get(key, (0, 0, 0.0, 0)), sums)]
        return [{"ts": m * 60.0, "type": etype, "source": source, "data": dict(zip(COUNTED[etype], json.loads(what))), "n": n, "bad": bad,
                 "ms": round(ms, 1), "tokens": tokens} for (m, etype, source, what), (n, bad, ms, tokens) in sorted(held.items())]

    def first_ts(self) -> Optional[float]:
        """When this log begins, counting what it only remembers by the minute."""
        with self._lock:
            row = self._db.execute("SELECT MIN(ts) FROM events").fetchone()
            old = self._db.execute("SELECT MIN(m) FROM minutes").fetchone()
        found = [t for t in (row[0], old[0] * 60.0 if old[0] is not None else None) if t is not None]
        return min(found) if found else None

    @property
    def closed(self) -> bool:
        return self._closed

    def follow(self, after_id: int, timeout: float = 25.0) -> list[dict[str, Any]]:
        """Block up to ``timeout`` seconds for events with id > ``after_id``."""
        deadline = time.monotonic() + max(0.0, timeout)
        with self._cv:
            while not self._closed and self.last_id <= after_id:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return []
                self._cv.wait(remaining)
            if self._closed:
                return []
            return self.query(since_id=after_id, limit=500, newest_first=False)

    def close(self) -> None:
        with self._trace_queue_lock:
            self._trace_queue_stopped.set()
            while True:
                try:
                    self._trace_queue.get_nowait()
                except Empty:
                    break
                self._trace_queue.task_done()
                self._trace_dropped += 1
        with self._cv:
            self._closed = True
            self._cv.notify_all()
            try:
                self._db.close()
            except Exception:  # noqa: BLE001
                pass
        if self._trace_janitor is not None:
            self._trace_janitor.join()


def event_types_help() -> list[dict[str, str]]:
    """The conventions, for the UI and the docs (not enforced)."""
    return [
        {"type": "agent.call", "who": "every app", "data": "tool, ok, ms, caller, session — one per /api/agent/call"},
        {"type": "trace.span", "who": "hub and apps", "data": "hoard.trace/v1 metadata — retained for 24 h"},
        {"type": "agent.write", "who": "apps with the agent journal", "data": "journal_id, tool, ok, agent, session, reason, undoable, objects — one per agent write (ids only)"},
        {"type": "agent.undo", "who": "apps with the agent journal", "data": "session, agent, undone, conflicts, not_undoable, complete, reason — after a session was undone"},
        {"type": "<app>.<thing>.<verb>", "who": "the app", "data": "ids only: links.watch.new {watch, title, url}"},
        {"type": "night.ready", "who": "faustus", "data": "night, count, pieces [{id, title, kind}], questions — once, when the night turn ends with something to look at"},
        {"type": "night.piece.ready", "who": "faustus", "data": "piece, title, kind — something ordered for now is finished"},
        {"type": "hub.app.started|stopped", "who": "hub", "data": "app, pid"},
        {"type": "<app>.job.queued|started|progress|done|failed|cancelled", "who": "the app",
         "data": "job_id, title, kind, progress (0..1), gpu, eta_s, url, error — what the Work tab follows; legacy names are aliased"},
        {"type": "hub.backup.done|failed", "who": "hub", "data": "snapshot, apps, files, bytes (stored as hub.job.done|failed, kind backup)"},
        {"type": "hub.rule.ran", "who": "hub", "data": "rule, event_id, results"},
        {"type": "hub.brain.written", "who": "hub", "data": "rule, key, status (done | partial), note, entity, event_id — a rule wrote to Faustus's Brain"},
        {"type": "hub.job.ran", "who": "hub", "data": "job, results"},
        {"type": "hub.lease.granted|released", "who": "hub", "data": "lease_id, owner, gpu, vram_mb"},
        {"type": "hub.lane.acquired|released|expired", "who": "hub",
         "data": "lease_id, holder, purpose, domain, profile, reason (expired: ttl | owner process gone), waited_s, held_s — a browser lane per site"},
        {"type": "hub.calls.stopped|resumed", "who": "hub",
         "data": "id, kind (app | call), app, tool, caller, failures, error, avoided — calls held for failing the same way"},
        {"type": "hub.repos.scan", "who": "hub", "data": "repos, with_issues, unpushed_total, errors — after each full repo scan"},
        {"type": "hub.repos.issue", "who": "hub", "data": "repo, kind, text — a repository gained an error-level issue"},
        {"type": "hub.repos.fetch", "who": "hub", "data": "repo, ok, error — a git fetch the user asked for"},
    ]


def iter_since(log: EventLog, after_id: int, patterns: Iterable[str]) -> list[dict[str, Any]]:
    pats = list(patterns) or ["*"]
    return [e for e in log.query(since_id=after_id, limit=500, newest_first=False)
            if any(matches(p, n) for p in pats for n in event_names(e))]
