"""What the calendar keeps in the Hub itself (``<data>/agenda.db``): appointments, imported calendars, subscriptions, how long
things take and the last answer of every app. The dates of an app stay in the app; ``today.py`` puts everything together.

* **Appointments and blocks.** A start in the clock of its place (``tz``), an end that may be on another one (a flight), a
  repetition with days taken out and single times moved. Changing one time of a series keeps the rest; changing it «from here
  on» ends the old series and begins another.
* **Imported calendars.** An address that is read again every few hours, or a file. Read only: nothing is ever sent.
* **Subscriptions.** Each has its own secret address and says what it carries.
* **The last answer of each app**, so an app that is stopped still shows what it had.

Every change returns the steps that undo it.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import threading
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .. import ics, recur, tz as zones
from ..sqlkit import Database, dumps, loads

logger = logging.getLogger("hoard_hub.agenda")

MIGRATIONS = ["""
CREATE TABLE events (id TEXT PRIMARY KEY, title TEXT NOT NULL, start TEXT NOT NULL, end TEXT, all_day INTEGER NOT NULL, tz TEXT NOT NULL DEFAULT '',
                     end_tz TEXT NOT NULL DEFAULT '', rule TEXT NOT NULL DEFAULT '', exdates TEXT NOT NULL DEFAULT '[]', kind TEXT NOT NULL DEFAULT 'appointment',
                     place TEXT NOT NULL DEFAULT '', person TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
                     alarms TEXT NOT NULL DEFAULT '[]', busy INTEGER, minutes INTEGER, sphere TEXT NOT NULL DEFAULT '', thing TEXT NOT NULL DEFAULT '',
                     thing_title TEXT NOT NULL DEFAULT '', done REAL, series TEXT NOT NULL DEFAULT '', at TEXT NOT NULL DEFAULT '',
                     sequence INTEGER NOT NULL DEFAULT 0, by TEXT NOT NULL DEFAULT 'person', created REAL NOT NULL, updated REAL NOT NULL);
CREATE INDEX events_series ON events(series);
CREATE INDEX events_thing ON events(thing);
CREATE TABLE calendars (id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL DEFAULT '', colour TEXT NOT NULL DEFAULT '', shown INTEGER NOT NULL DEFAULT 1,
                        busy INTEGER NOT NULL DEFAULT 1, sphere TEXT NOT NULL DEFAULT '', every_s REAL NOT NULL DEFAULT 21600, etag TEXT NOT NULL DEFAULT '',
                        modified TEXT NOT NULL DEFAULT '', digest TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '', checked REAL, changed REAL,
                        error TEXT NOT NULL DEFAULT '', events INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
CREATE TABLE feeds (id TEXT PRIMARY KEY, name TEXT NOT NULL, token TEXT NOT NULL UNIQUE, what TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL,
                    read REAL, reads INTEGER NOT NULL DEFAULT 0, reader TEXT NOT NULL DEFAULT '');
CREATE TABLE lasts (key TEXT PRIMARY KEY, minutes INTEGER NOT NULL, at REAL NOT NULL);
CREATE TABLE apart (a TEXT NOT NULL, b TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (a, b));
CREATE TABLE answers (app TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', first TEXT NOT NULL, last TEXT NOT NULL, items TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE undo (id TEXT PRIMARY KEY, steps TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE told (key TEXT PRIMARY KEY, at REAL NOT NULL);
"""]
FIELDS = ("title", "start", "end", "all_day", "tz", "end_tz", "rule", "exdates", "kind", "place", "person", "notes", "url", "alarms", "busy",
          "minutes", "sphere", "thing", "thing_title", "done", "series", "at")
KEEP_ANSWER = (35, 365)          # days before and after today that are asked for and kept
MAX_BODY = 20 * 1024 * 1024
UNDO_KEPT_S = 30 * 86400.0
OURS = "@hoard"


class AgendaError(ValueError):
    """Something the person asked for that cannot be. ``es`` / ``en`` go to them."""

    def __init__(self, es: str, en: str, code: str = "invalid"):
        super().__init__(en)
        self.es, self.en, self.code = es, en, code


def parse_wall(value: Any) -> Optional[datetime]:
    """A wall time (``2026-12-24T17:00``) or a day at midnight; an offset is dropped."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, date):
        return datetime.combine(value, dtime())
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _text(moment: datetime, all_day: bool) -> str:
    return moment.date().isoformat() if all_day else moment.isoformat(timespec="seconds")


class AgendaStore:
    def __init__(self, data_dir: str, *, clock: Callable[[], float] = time.time, home: Callable[[], str] = zones.local_zone,
                 fetch: Optional[Callable[..., Any]] = None):
        self.db = Database(Path(data_dir) / "agenda.db", migrations=MIGRATIONS)
        self.clock, self.home, self._fetch = clock, home, fetch
        self._parsed: dict[str, tuple[str, dict[str, Any]]] = {}
        self._lock = threading.RLock()

    def close(self) -> None:
        self.db.close()

    # -- own events ------------------------------------------------------------------------------------------------------
    def _row(self, row: Any) -> dict[str, Any]:
        out = {k: row[k] for k in row.keys()}
        out["exdates"], out["alarms"] = loads(out["exdates"], []), loads(out["alarms"], [])
        out["all_day"] = bool(out["all_day"])
        out["busy"] = None if out["busy"] is None else bool(out["busy"])
        return out

    def event(self, event_id: str) -> Optional[dict[str, Any]]:
        row = self.db.one("SELECT * FROM events WHERE id = ?", (event_id,))
        return self._row(row) if row else None

    def _write(self, event: dict[str, Any]) -> None:
        """Insert or replace a whole row."""
        row = {**event, "exdates": dumps(event.get("exdates") or []), "alarms": dumps(event.get("alarms") or []), "all_day": int(bool(event["all_day"])),
               "busy": None if event.get("busy") is None else int(bool(event["busy"])), "updated": self.clock()}
        keys = list(row)
        self.db.execute(f"INSERT OR REPLACE INTO events ({', '.join(keys)}) VALUES ({', '.join('?' * len(keys))})", [row[k] for k in keys])

    def clean(self, raw: dict[str, Any], base: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """The fields of an event, checked; what is missing keeps its value in ``base``."""
        out = {k: (base or {}).get(k) for k in FIELDS}
        for key in ("title", "kind", "place", "person", "url", "sphere", "thing", "thing_title", "series", "at"):
            if key in raw:
                out[key] = " ".join(str(raw[key] or "").split())[:300]
        out["kind"] = out["kind"] or "appointment"
        if "notes" in raw:
            out["notes"] = str(raw["notes"] or "")[:20000]
        if not out["title"]:
            raise AgendaError("Falta el nombre", "The name is missing")
        for key in ("tz", "end_tz"):
            if key in raw:
                name = zones.zone_name(raw[key]) if raw[key] else ""
                if raw[key] and not name:
                    raise AgendaError(f"No conozco la zona horaria «{raw[key]}»", f"The time zone “{raw[key]}” is unknown")
                out[key] = name or ""
        start = parse_wall(raw["start"]) if "start" in raw else parse_wall(out["start"])
        if start is None:
            raise AgendaError("Falta la fecha", "The date is missing")
        day_only = "start" in raw and len(str(raw["start"])) <= 10
        all_day = bool(raw["all_day"]) if isinstance(raw.get("all_day"), bool) else day_only if "start" in raw else bool(out["all_day"])
        all_day = all_day or day_only
        aware = "start" in raw and isinstance(raw["start"], str) and re.search(r"(?:Z|[+-][0-9]{2}:?[0-9]{2})$", raw["start"][10:])
        if aware and not all_day:                         # an instant: read it on the clock of its own zone
            start = zones.to_zone(datetime.fromisoformat(raw["start"].replace("Z", "+00:00")), out["tz"] or self.home()).replace(tzinfo=None, fold=0)
        end = parse_wall(raw["end"]) if "end" in raw else parse_wall(out["end"])
        if isinstance(raw.get("end"), str) and not all_day and re.search(r"(?:Z|[+-][0-9]{2}:?[0-9]{2})$", raw["end"][10:]):
            end = zones.to_zone(datetime.fromisoformat(raw["end"].replace("Z", "+00:00")), out["end_tz"] or out["tz"] or self.home()).replace(tzinfo=None, fold=0)
        if "start" in raw and "end" not in raw and base and base.get("end"):        # it moves whole
            before = parse_wall(base["start"])
            if before and end:
                end = start + (end - before) if bool(base["all_day"]) == all_day else None
        if end is not None and not (out["end_tz"] and out["end_tz"] != out["tz"]) and end < start:
            raise AgendaError("Acaba antes de empezar", "It ends before it begins")
        if all_day:
            start = datetime.combine(start.date(), dtime())
            end = datetime.combine(end.date(), dtime()) if end and end.date() > start.date() else None
        if "minutes" in raw:
            try:
                out["minutes"] = max(0, min(60000, int(raw["minutes"] or 0))) or None
            except (TypeError, ValueError):
                out["minutes"] = None
        if not all_day and end is None and out["minutes"] and ("start" in raw or "minutes" in raw):
            end = start + timedelta(minutes=out["minutes"])
        out.update(start=_text(start, all_day), end=_text(end, all_day) if end else None, all_day=all_day)
        if "rule" in raw:
            rule = re.sub(r"^RRULE:", "", str(raw["rule"] or "").strip(), flags=re.I)
            if rule and recur.parse_rule(rule) is None:
                raise AgendaError("No sé repetir eso", "That repetition is not supported")
            out["rule"] = rule
        if "exdates" in raw:
            out["exdates"] = [str(x) for x in raw["exdates"] or []][:2000]
        if "alarms" in raw:
            out["alarms"] = [int(x) for x in raw["alarms"] or [] if str(x).lstrip("-").isdigit()][:8]
        if "busy" in raw:
            out["busy"] = raw["busy"] if isinstance(raw["busy"], bool) else None
        if "done" in raw:
            out["done"] = float(raw["done"]) if raw["done"] else None
        for key in ("tz", "end_tz", "rule", "place", "person", "notes", "url", "sphere", "thing", "thing_title", "series", "at"):
            out[key] = out[key] or ""
        out["exdates"], out["alarms"] = out["exdates"] or [], out["alarms"] or []
        return out

    def create(self, raw: dict[str, Any], *, by: str = "person") -> tuple[dict[str, Any], list[dict[str, Any]]]:
        event = {"id": str(raw.get("id") or secrets.token_hex(8)), **self.clean(raw), "sequence": 0, "by": by, "created": self.clock()}
        if self.event(event["id"]):
            raise AgendaError("Ya existe", "It already exists", "conflict")
        self._write(event)
        return self.event(event["id"]), [{"do": "drop", "id": event["id"]}]                 # type: ignore[return-value]

    @staticmethod
    def split_id(item_id: str) -> tuple[str, str]:
        """``hub:event:<id>@<time>`` → ``(id, time)``."""
        rest = item_id.split(":", 2)[2] if item_id.startswith("hub:") else item_id
        event_id, _, at = rest.partition("@")
        return event_id, at

    def change(self, item_id: str, raw: dict[str, Any], *, scope: str = "one") -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Change an event. For one time of a series ``scope`` is ``one``, ``after`` (this and the next ones) or ``all``."""
        event_id, at = self.split_id(item_id)
        event = self.event(event_id)
        if event is None:
            raise AgendaError("Esa cita ya no existe", "That appointment is gone", "gone")
        if not event["rule"] or not at:
            if event["series"] and scope != "one":                       # a moved one speaks for its series
                return self.change(f"{event['series']}@{event['at']}", raw, scope=scope)
            new = {**event, **self.clean(raw, event), "sequence": event["sequence"] + 1}
            with self.db.tx():
                self._write(new)
            return self.event(event_id), [{"do": "put", "row": event}]                      # type: ignore[return-value]
        first, when = parse_wall(event["start"]), parse_wall(at)
        assert first is not None and when is not None
        length = (parse_wall(event["end"]) - first) if event["end"] else None              # type: ignore[operator]
        here = {**event, "start": _text(when, event["all_day"]), "end": _text(when + length, event["all_day"]) if length else None}
        if scope == "one":
            row = {**event, **self.clean({**raw, "rule": "", "exdates": [], "series": event["id"], "at": at}, {**here, "rule": "", "exdates": []}),
                   "id": secrets.token_hex(8), "sequence": event["sequence"] + 1, "created": self.clock()}
            with self.db.tx():
                self._write(row)
                self._write({**event, "exdates": sorted({*event["exdates"], at})})
            return self.event(row["id"]), [{"do": "drop", "id": row["id"]}, {"do": "put", "row": event}]        # type: ignore[return-value]
        if scope == "after" and when > first:
            left = recur.parse_rule(event["rule"])
            assert left is not None
            if left["count"]:                                            # the ones already gone do not count again
                done = len(recur.occurrences(first, event["rule"], first, when))
                left = {**left, "count": max(1, left["count"] - done)}
            made = {**event, **self.clean({**raw, "exdates": [x for x in event["exdates"] if x >= at]}, {**here, "rule": recur.write_rule(left)}),
                    "id": secrets.token_hex(8), "sequence": 0, "created": self.clock()}
            made["rule"] = self._shifted(made["rule"], when, parse_wall(made["start"]), raw)
            moved = self.db.query("SELECT * FROM events WHERE series = ? AND at >= ?", (event["id"], at))
            with self.db.tx():
                self._write({**event, "rule": recur.end_before(event["rule"], when), "sequence": event["sequence"] + 1})
                self._write(made)
                for row in moved:
                    self.db.execute("DELETE FROM events WHERE id = ?", (row["id"],))
            return self.event(made["id"]), [{"do": "drop", "id": made["id"]}, {"do": "put", "row": event},      # type: ignore[return-value]
                                            *[{"do": "put", "row": self._row(row)} for row in moved]]
        # the whole series: what was asked for this time is asked for the first one too
        want = dict(raw)
        for key in ("start", "end"):
            asked = parse_wall(raw[key]) if raw.get(key) else None
            base = when if key == "start" else when + length if length else None
            origin = first if key == "start" else first + length if length else None
            if asked is not None and base is not None and origin is not None:
                want[key] = _text(origin + (asked - base), len(str(raw[key])) <= 10)
            elif asked is not None and key == "end":
                begin = parse_wall(raw.get("start")) or when
                want[key] = _text((parse_wall(want.get("start")) or first) + (asked - begin), len(str(raw[key])) <= 10)
        new = {**event, **self.clean(want, event), "sequence": event["sequence"] + 1}
        begin = parse_wall(new["start"])
        assert begin is not None
        new["rule"] = self._shifted(new["rule"], first, begin, raw)
        delta = begin - first
        new["exdates"] = [_text(parse_wall(x) + delta, len(x) <= 10) for x in event["exdates"]] if delta else event["exdates"]            # type: ignore[operator]
        moved = [self._row(r) for r in self.db.query("SELECT * FROM events WHERE series = ?", (event["id"],))]
        with self.db.tx():
            self._write(new)
            for row in moved:
                if delta and row["at"]:
                    self._write({**row, "at": _text(parse_wall(row["at"]) + delta, len(row["at"]) <= 10)})                                 # type: ignore[operator]
        return self.event(event_id), [{"do": "put", "row": event}, *[{"do": "put", "row": row} for row in moved]]         # type: ignore[return-value]

    @staticmethod
    def _shifted(rule: str, before: Optional[datetime], after: Optional[datetime], raw: dict[str, Any]) -> str:
        """The rule of a series whose first time went to another day: a Tuesday class that becomes a Wednesday one."""
        if "rule" in raw or not rule or not before or not after or before.date() == after.date():
            return rule
        r = recur.parse_rule(rule)
        days = (after.date() - before.date()).days
        if r is None:
            return rule
        if r["freq"] == "WEEKLY" and r["byday"]:
            r["byday"] = sorted((n, (w + days) % 7) for n, w in r["byday"])
        elif r["freq"] in ("MONTHLY", "YEARLY") and r["bymonthday"]:
            r["bymonthday"] = [after.day]
        elif r["freq"] == "MONTHLY" and r["byday"]:
            r["byday"] = [(-1 if r["byday"][0][0] < 0 else (after.day - 1) // 7 + 1, after.weekday())]
        if r["until"] and days > 0:
            r["until"] += timedelta(days=days)
        return recur.write_rule(r)

    def remove(self, item_id: str, *, scope: str = "one") -> list[dict[str, Any]]:
        event_id, at = self.split_id(item_id)
        event = self.event(event_id)
        if event is None:
            raise AgendaError("Esa cita ya no existe", "That appointment is gone", "gone")
        if event["series"] and scope != "one":
            return self.remove(f"{event['series']}@{event['at']}", scope=scope)
        when, first = parse_wall(at), parse_wall(event["start"])
        if event["rule"] and when and scope == "one":
            self._write({**event, "exdates": sorted({*event["exdates"], at})})
            return [{"do": "put", "row": event}]
        moved = [self._row(r) for r in self.db.query("SELECT * FROM events WHERE series = ?", (event_id,))]
        if event["rule"] and when and scope == "after" and first and when > first:
            gone = [r for r in moved if r["at"] >= at]
            with self.db.tx():
                self._write({**event, "rule": recur.end_before(event["rule"], when), "sequence": event["sequence"] + 1})
                for row in gone:
                    self.db.execute("DELETE FROM events WHERE id = ?", (row["id"],))
            return [{"do": "put", "row": event}, *[{"do": "put", "row": r} for r in gone]]
        with self.db.tx():
            self.db.execute("DELETE FROM events WHERE id = ? OR series = ?", (event_id, event_id))
        return [{"do": "put", "row": event}, *[{"do": "put", "row": r} for r in moved]]

    # -- undo ------------------------------------------------------------------------------------------------------------
    def keep_undo(self, steps: list[dict[str, Any]]) -> str:
        token = secrets.token_hex(8)
        now = self.clock()
        self.db.execute("DELETE FROM undo WHERE at < ?", (now - UNDO_KEPT_S,))
        self.db.execute("INSERT INTO undo (id, steps, at) VALUES (?, ?, ?)", (token, dumps(steps), now))
        return token

    def undo_steps(self, token: str) -> list[dict[str, Any]]:
        row = self.db.one("SELECT steps FROM undo WHERE id = ?", (str(token or ""),))
        if row is None:
            raise AgendaError("Eso ya no se puede deshacer", "That can no longer be undone", "gone")
        return loads(row["steps"], [])

    def forget_undo(self, token: str) -> None:
        self.db.execute("DELETE FROM undo WHERE id = ?", (token,))

    def apply(self, step: dict[str, Any]) -> None:
        """One of the store's own undo steps."""
        if step["do"] == "drop":
            self.db.execute("DELETE FROM events WHERE id = ?", (step["id"],))
        elif step["do"] == "put":
            self._write({k: v for k, v in step["row"].items()})
        elif step["do"] == "calendar":
            row = step["row"]
            self.db.execute(f"INSERT OR REPLACE INTO calendars ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))

    # -- as agenda items ---------------------------------------------------------------------------------------------------
    def _item(self, e: dict[str, Any], start: datetime, end: Optional[datetime], at: str) -> dict[str, Any]:
        home = self.home()
        name = e["tz"] or home
        item: dict[str, Any] = {"id": f"hub:event:{e['id']}" + (f"@{at}" if at else ""), "app": "hub", "title": e["title"], "all_day": e["all_day"], "kind": e["kind"],
                                "priority": "normal", "url": e["url"], "detail": " ".join(e["notes"].split())[:300], "sphere": e["sphere"],
                                "can": ["move", "time", "resize", "remove", "rename", *(["done"] if e["kind"] in ("block", "task") else [])],
                                "busy": e["busy"] if e["busy"] is not None else not e["all_day"], "uri": f"hoard://hub/event/{e['id']}"}
        if e["all_day"]:
            item["start"] = start.date().isoformat()
            if end and end > start:
                item["end"] = end.date().isoformat()
        else:
            item["start"] = zones.localize(start, name).isoformat(timespec="seconds")
            if end:
                item["end"] = zones.localize(end, e["end_tz"] or name).isoformat(timespec="seconds")
            if e["tz"] and e["tz"] != home:
                item["tz"] = e["tz"]
            if e["end_tz"] and e["end_tz"] != name:
                item["end_tz"] = e["end_tz"]
        for key in ("place", "person", "minutes", "thing", "thing_title", "rule"):
            if e[key]:
                item[key] = e[key]
        if e["alarms"]:
            item["alarms"] = e["alarms"]
        if e["series"]:
            item["series"], item["moved"] = e["series"], True
        elif e["rule"]:
            item["series"] = e["id"]
        if e["done"]:
            item["done"] = True
        return item

    def events_between(self, d0: date, d1: date) -> list[dict[str, Any]]:
        lo, hi = datetime.combine(d0, dtime()) - timedelta(days=1), datetime.combine(d1, dtime()) + timedelta(days=2)
        out: list[dict[str, Any]] = []
        for row in self.db.query("SELECT * FROM events WHERE rule <> '' OR (start < ? AND coalesce(end, start) >= ?)", (hi.isoformat(), lo.date().isoformat())):
            e = self._row(row)
            start, end = parse_wall(e["start"]), parse_wall(e["end"])
            if start is None:
                continue
            if not e["rule"]:
                out.append(self._item(e, start, end, ""))
                continue
            length = end - start if end else timedelta()
            for when in recur.series(start, e["rule"], lo - length, hi, exdates=e["exdates"]):
                out.append(self._item(e, when, when + length if end else None, _text(when, e["all_day"])))
        return out

    def blocks_for(self, thing: str) -> list[dict[str, Any]]:
        return [self._row(r) for r in self.db.query("SELECT * FROM events WHERE thing = ? AND kind = 'block' ORDER BY start", (thing,))]

    # -- imported calendars --------------------------------------------------------------------------------------------------
    def calendars(self) -> list[dict[str, Any]]:
        keys = ("id", "name", "url", "colour", "shown", "busy", "sphere", "every_s", "checked", "changed", "error", "events", "created")
        out = []
        for row in self.db.query(f"SELECT {', '.join(keys)} FROM calendars ORDER BY created"):
            c = {k: row[k] for k in keys}
            c.update(shown=bool(c["shown"]), busy=bool(c["busy"]))
            out.append(c)
        return out

    def import_calendar(self, *, url: str = "", text: str = "", name: str = "", sphere: str = "") -> dict[str, Any]:
        """A calendar from an address (read again by itself) or from the text of a file."""
        url = re.sub(r"^webcals?://", "https://", str(url or "").strip(), flags=re.I)
        if not url and not text:
            raise AgendaError("Falta la dirección o el fichero", "The address or the file is missing")
        if url and not re.match(r"^https?://\S+$", url, re.I):
            raise AgendaError("La dirección tiene que empezar por https:// o webcal://", "The address has to begin with https:// or webcal://")
        row = {"id": secrets.token_hex(4), "name": " ".join(name.split())[:80], "url": url, "sphere": sphere, "created": self.clock()}
        if url:
            known = self.db.one("SELECT id FROM calendars WHERE url = ?", (url,))
            if known:
                raise AgendaError("Ese calendario ya está", "That calendar is already here", "conflict")
            body, etag, modified, error = self._get(url, "", "")
            if body is None:
                raise AgendaError(f"No se pudo leer: {error}", f"It could not be read: {error}", "unreachable")
            row.update(etag=etag, modified=modified)
            text = body
        parsed = ics.parse_calendar(text)
        if not parsed["events"] and "BEGIN:VCALENDAR" not in text.upper():
            raise AgendaError("Eso no es un calendario (.ics)", "That is not a calendar (.ics)")
        row.update(body=text, digest=hashlib.sha256(text.encode()).hexdigest(), checked=self.clock(), changed=self.clock(), events=len(parsed["events"]),
                   name=row["name"] or parsed["name"] or (url.split("/")[2] if url else "Calendario"))
        self.db.insert("calendars", row)
        return next(c for c in self.calendars() if c["id"] == row["id"])

    def edit_calendar(self, cal_id: str, raw: dict[str, Any]) -> dict[str, Any]:
        if not self.db.one("SELECT id FROM calendars WHERE id = ?", (cal_id,)):
            raise AgendaError("Ese calendario ya no está", "That calendar is gone", "gone")
        for key, clean in (("name", lambda v: " ".join(str(v).split())[:80]), ("colour", lambda v: str(v)[:40]), ("sphere", lambda v: str(v)[:40]),
                           ("shown", lambda v: int(bool(v))), ("busy", lambda v: int(bool(v))), ("every_s", lambda v: max(900.0, float(v)))):
            if key in raw and (key != "name" or str(raw[key]).strip()):
                self.db.execute(f"UPDATE calendars SET {key} = ? WHERE id = ?", (clean(raw[key]), cal_id))
        return next(c for c in self.calendars() if c["id"] == cal_id)

    def remove_calendar(self, cal_id: str) -> list[dict[str, Any]]:
        row = self.db.one("SELECT * FROM calendars WHERE id = ?", (cal_id,))
        if row is None:
            raise AgendaError("Ese calendario ya no está", "That calendar is gone", "gone")
        self.db.execute("DELETE FROM calendars WHERE id = ?", (cal_id,))
        return [{"do": "calendar", "row": {k: row[k] for k in row.keys()}}]

    def _get(self, url: str, etag: str, modified: str) -> tuple[Optional[str], str, str, str]:
        """``(text or None, etag, last-modified, error)``; text "" when nothing changed."""
        if self._fetch is None:
            from ..web import safety
            from ..web.fetch import Fetcher
            self._fetch = Fetcher(profile=safety.OPERATOR_LOCAL, browser=False, min_interval_s=0.0, max_bytes=MAX_BODY).get
        res = self._fetch(url, tier="http", accept="any", etag=etag, last_modified=modified, respect_robots=False)
        if res.not_modified:
            return "", etag, modified, ""
        if not res.ok or res.truncated:
            return None, "", "", res.error or (f"HTTP {res.status}" if res.status else "") or "too large"
        body = res.body.decode("utf-8-sig", "replace") if res.body else res.text
        return body, res.etag, res.last_modified, ""

    def refresh_calendars(self, *, force: bool = False, only: str = "") -> list[str]:
        """Read again the addresses whose time has come. Returns the ids that changed. What fails keeps what it had."""
        changed = []
        now = self.clock()
        for row in self.db.query("SELECT * FROM calendars WHERE url <> ''"):
            if (only and row["id"] != only) or (not force and row["checked"] and now - row["checked"] < row["every_s"]):
                continue
            body, etag, modified, error = self._get(row["url"], row["etag"], row["modified"])
            if body is None or (body and "BEGIN:VCALENDAR" not in body.upper()):
                # try again sooner than usual, not at once
                self.db.execute("UPDATE calendars SET error = ?, checked = ? WHERE id = ?", ((error or "not a calendar")[:200], now - row["every_s"] * 0.75, row["id"]))
                continue
            digest = hashlib.sha256(body.encode()).hexdigest() if body else row["digest"]
            if digest == row["digest"]:
                self.db.execute("UPDATE calendars SET error = '', checked = ?, etag = ?, modified = ? WHERE id = ?", (now, etag, modified, row["id"]))
                continue
            self.db.execute("UPDATE calendars SET error = '', checked = ?, changed = ?, etag = ?, modified = ?, body = ?, digest = ?, events = ? WHERE id = ?",
                            (now, now, etag, modified, body, digest, len(ics.parse_calendar(body)["events"]), row["id"]))
            changed.append(row["id"])
        return changed

    def imported_between(self, d0: date, d1: date) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for row in self.db.query("SELECT id, name, colour, busy, sphere, digest FROM calendars WHERE shown = 1"):
            with self._lock:
                hit = self._parsed.get(row["id"])
                if hit is None or hit[0] != row["digest"]:
                    body = self.db.scalar("SELECT body FROM calendars WHERE id = ?", (row["id"],), "")
                    hit = (row["digest"], ics.parse_calendar(body))
                    self._parsed[row["id"]] = hit
            try:
                out += self._expand(hit[1], row, d0, d1)
            except Exception:  # noqa: BLE001 - one odd calendar never hides the others
                logger.exception("the calendar %s could not be laid out", row["name"])
        return out

    def _expand(self, cal: dict[str, Any], row: Any, d0: date, d1: date) -> list[dict[str, Any]]:
        lo, hi = datetime.combine(d0, dtime()) - timedelta(days=1), datetime.combine(d1, dtime()) + timedelta(days=2)
        home = self.home()

        def info(name: str) -> Any:
            return cal["zones"].get(name) or zones.zone(name) or None
        moved: dict[str, dict[str, dict[str, Any]]] = {}
        for e in cal["events"]:
            if e["recurrence_id"]:
                moved.setdefault(e["uid"], {})[e["recurrence_id"]] = e
        out: list[dict[str, Any]] = []
        for e in cal["events"]:
            if e["status"] == "CANCELLED" or e["uid"].endswith(OURS):          # ours, coming back from a calendar that subscribes to us
                continue
            start, end = parse_wall(e["start"]), parse_wall(e["end"])
            if start is None:
                continue
            utc = e["start"].endswith("Z")
            here = timezone.utc if utc else info(e["tzid"]) or info(cal["tz"]) or info(home)
            there = timezone.utc if e["end"].endswith("Z") else info(e["end_tzid"]) or here
            if e["all_day"] and end is not None:
                end -= timedelta(days=1)
            whens = [start]
            if e["rrule"] or e["rdates"]:
                r = recur.parse_rule(e["rrule"])
                until = None
                base = start
                if utc and e["rrule"]:                                     # written in UTC: repeat it on the clock of the calendar
                    here = info(cal["tz"]) or info(home)
                    base = start.replace(tzinfo=timezone.utc).astimezone(here).replace(tzinfo=None)
                    if end is not None:
                        end = base + (end - start)
                    there = here
                if r and r["until"] and r["until_utc"] and here is not None:
                    until = r["until"].replace(tzinfo=timezone.utc).astimezone(here).replace(tzinfo=None)

                def wall(text: str, here: Any = here) -> str:
                    w = parse_wall(text)
                    return text if not text.endswith("Z") or w is None or here is None else w.replace(tzinfo=timezone.utc).astimezone(here).replace(tzinfo=None).isoformat()
                skip = [wall(x) for x in [*e["exdates"], *moved.get(e["uid"], {})]]
                length = (end - base) if end else timedelta()
                whens = recur.series(base, e["rrule"], lo - length, hi, exdates=skip, rdates=[wall(x) for x in e["rdates"]], until=until)
                start = base
            length2 = end - start if end else None
            for when in whens:
                stop = when + length2 if length2 is not None else None
                if when > hi or (stop or when) < lo:
                    continue
                at = _text(when, e["all_day"]) if e["rrule"] or e["rdates"] else ""
                key = hashlib.sha1(f"{e['uid']}|{e['recurrence_id']}".encode()).hexdigest()[:12]
                item: dict[str, Any] = {"id": f"cal:{row['id']}:{key}" + (f"@{at}" if at else ""), "app": f"cal:{row['id']}", "app_name": row["name"], "title": e["summary"] or "—",
                                        "all_day": e["all_day"], "kind": "appointment", "priority": "normal", "url": e["url"] if re.match(r"^https?://", e["url"]) else "",
                                        "detail": " ".join(e["description"].split())[:300], "sphere": row["sphere"],
                                        "busy": bool(row["busy"]) and e["transp"] != "TRANSPARENT" and not e["all_day"], "same": [f"uid:{e['uid']}" + (f"@{when.date()}" if at else "")],
                                        "fixed": {"es": f"Es de «{row['name']}», que solo se lee", "en": f"It belongs to “{row['name']}”, which is only read"}}
                if e["all_day"]:
                    item["start"] = when.date().isoformat()
                    if stop and stop > when:
                        item["end"] = stop.date().isoformat()
                else:
                    item["start"] = zones.localize(when, here or timezone.utc).isoformat(timespec="seconds")
                    if stop:
                        item["end"] = zones.localize(stop, there or timezone.utc).isoformat(timespec="seconds")
                    zone = zones.zone_name(e["tzid"])
                    if zone and zone != home and zone != "UTC" and zones.localize(when, zone).utcoffset() != zones.localize(when, home).utcoffset():
                        item["tz"] = zone
                if e["location"]:
                    item["place"] = " ".join(e["location"].split())[:200]
                out.append(item)
        return out

    # -- subscriptions --------------------------------------------------------------------------------------------------------
    def feeds(self) -> list[dict[str, Any]]:
        return [{**{k: r[k] for k in ("id", "name", "token", "created", "read", "reads", "reader")}, "what": loads(r["what"], {})}
                for r in self.db.query("SELECT * FROM feeds ORDER BY created")]

    def feed(self, *, token: str = "", feed_id: str = "") -> Optional[dict[str, Any]]:
        for f in self.feeds():
            if (token and secrets.compare_digest(f["token"].encode(), token.encode())) or (feed_id and f["id"] == feed_id):
                return f
        return None

    def save_feed(self, raw: dict[str, Any]) -> dict[str, Any]:
        """``{id?, name, what: {apps, kinds, spheres, detail, alarms, blocks}}``; empty lists mean everything."""
        what_raw = raw.get("what") if isinstance(raw.get("what"), dict) else {}
        what = {key: sorted({str(x) for x in what_raw.get(key) or []}) for key in ("apps", "kinds", "spheres", "not_apps", "not_kinds")}
        what = {k: v for k, v in what.items() if v}
        what["detail"] = str(what_raw.get("detail") or "full") if what_raw.get("detail") in (None, "full", "title", "busy") else "full"
        what["alarms"] = bool(what_raw.get("alarms", False))
        name = " ".join(str(raw.get("name") or "").split())[:80]
        old = self.feed(feed_id=str(raw.get("id") or "")) if raw.get("id") else None
        if raw.get("id") and old is None:
            raise AgendaError("Esa suscripción ya no existe", "That subscription is gone", "gone")
        if old:
            self.db.execute("UPDATE feeds SET name = ?, what = ? WHERE id = ?", (name or old["name"], dumps(what if raw.get("what") is not None else old["what"]), old["id"]))
            return self.feed(feed_id=old["id"])                                                          # type: ignore[return-value]
        feed_id = secrets.token_hex(4)
        self.db.insert("feeds", {"id": feed_id, "name": name or "Agenda", "token": secrets.token_urlsafe(24), "what": dumps(what), "created": self.clock()})
        return self.feed(feed_id=feed_id)                                                                # type: ignore[return-value]

    def remove_feed(self, feed_id: str) -> None:
        if self.db.execute("DELETE FROM feeds WHERE id = ?", (feed_id,)).rowcount == 0:
            raise AgendaError("Esa suscripción ya no existe", "That subscription is gone", "gone")

    def renew_feed(self, feed_id: str) -> dict[str, Any]:
        self.db.execute("UPDATE feeds SET token = ?, read = NULL, reads = 0, reader = '' WHERE id = ?", (secrets.token_urlsafe(24), feed_id))
        found = self.feed(feed_id=feed_id)
        if found is None:
            raise AgendaError("Esa suscripción ya no existe", "That subscription is gone", "gone")
        return found

    def feed_read(self, feed_id: str, reader: str = "") -> None:
        self.db.execute("UPDATE feeds SET read = ?, reads = reads + 1, reader = ? WHERE id = ?", (self.clock(), " ".join(reader.split())[:120], feed_id))

    # -- small things the person says -----------------------------------------------------------------------------------------
    def lasts(self) -> dict[str, int]:
        """How long the person said each thing takes, by its key (an item id without its day, or an address)."""
        return {r["key"]: r["minutes"] for r in self.db.query("SELECT key, minutes FROM lasts")}

    def set_lasts(self, key: str, minutes: Optional[int]) -> None:
        if not minutes:
            self.db.execute("DELETE FROM lasts WHERE key = ?", (key,))
        else:
            self.db.execute("INSERT OR REPLACE INTO lasts (key, minutes, at) VALUES (?, ?, ?)", (key, max(5, min(60000, int(minutes))), self.clock()))

    def apart(self) -> set[tuple[str, str]]:
        return {(r["a"], r["b"]) for r in self.db.query("SELECT a, b FROM apart")}

    def set_apart(self, a: str, b: str, apart: bool = True) -> None:
        a, b = sorted((a, b))
        if apart:
            self.db.execute("INSERT OR REPLACE INTO apart (a, b, at) VALUES (?, ?, ?)", (a, b, self.clock()))
        else:
            self.db.execute("DELETE FROM apart WHERE a = ? AND b = ?", (a, b))

    def once(self, key: str, *, again_after_s: float) -> bool:
        """True the first time (and again after a while): to say a thing once."""
        now = self.clock()
        row = self.db.one("SELECT at FROM told WHERE key = ?", (key,))
        if row and now - row["at"] < again_after_s:
            return False
        self.db.execute("DELETE FROM told WHERE at < ?", (now - 90 * 86400,))
        self.db.execute("INSERT OR REPLACE INTO told (key, at) VALUES (?, ?)", (key, now))
        return True

    # -- the last answer of each app -------------------------------------------------------------------------------------------
    def keep_answer(self, app: str, name: str, d0: date, d1: date, items: list[dict[str, Any]]) -> None:
        """Keep what an app said for these days. A wide answer replaces the old one; a narrow one only its own days."""
        old = self.db.one("SELECT * FROM answers WHERE app = ?", (app,))
        first, last, rows = d0.isoformat(), d1.isoformat(), list(items)
        if old and old["first"] <= last and old["last"] >= first and not (first <= old["first"] and last >= old["last"]):
            outside = [i for i in loads(old["items"], []) if not (first <= str(i.get("end") or i["start"])[:10] and str(i["start"])[:10] <= last)]
            known = {i["id"] for i in rows}
            rows += [i for i in outside if i["id"] not in known]
            first, last = min(first, old["first"]), max(last, old["last"])
        elif old and not (first <= old["first"] and last >= old["last"]):
            return                                                    # a month far away is not what a stopped app needs
        text = dumps(rows)
        if old and old["items"] == text and old["first"] == first and old["last"] == last:
            self.db.execute("UPDATE answers SET at = ? WHERE app = ?", (self.clock(), app))
            return
        self.db.execute("INSERT OR REPLACE INTO answers (app, name, first, last, items, at) VALUES (?, ?, ?, ?, ?, ?)", (app, name, first, last, text, self.clock()))

    def answer(self, app: str, d0: date, d1: date) -> Optional[tuple[list[dict[str, Any]], float]]:
        row = self.db.one("SELECT * FROM answers WHERE app = ?", (app,))
        if row is None or row["first"] > d1.isoformat() or row["last"] < d0.isoformat():
            return None
        inside = [i for i in loads(row["items"], []) if str(i["start"])[:10] <= d1.isoformat() and str(i.get("end") or i["start"])[:10] >= d0.isoformat()]
        return inside, float(row["at"])

    def forget_answer(self, app: str) -> None:
        self.db.execute("DELETE FROM answers WHERE app = ?", (app,))


def feed_accepts(what: dict[str, Any], item: dict[str, Any]) -> bool:
    """Does a subscription carry this item?"""
    sources = {item["app"], *[s["app"] for s in item.get("sources") or []]}
    if what.get("apps") and not sources & set(what["apps"]):
        return False
    if what.get("not_apps") and sources <= set(what["not_apps"]):
        return False
    if what.get("kinds") and item["kind"] not in what["kinds"]:
        return False
    if item["kind"] in (what.get("not_kinds") or ()):
        return False
    return not what.get("spheres") or not item.get("sphere") or item["sphere"] in what["spheres"]


def ics_event(item: dict[str, Any], *, detail: str = "full", alarms: bool = False, home: str = "UTC") -> dict[str, Any]:
    """An agenda item as an event of ``ics.build_ics``: wall time with its own zone, so a flight leaves on the clock of its airport."""
    out: dict[str, Any] = {"uid": re.sub(r"[^A-Za-z0-9._:-]+", "_", item["id"]) + OURS, "title": item["title"], "all_day": item["all_day"]}
    if item["all_day"]:
        out.update(start=item["start"][:10], end=item.get("end", "")[:10] or None, transp="transparent")
    else:
        for key, zone in (("start", item.get("tz")), ("end", item.get("end_tz") or item.get("tz"))):
            if not item.get(key):
                continue
            moment = datetime.fromisoformat(item[key])
            name = zone or home
            out[key] = (zones.to_zone(moment, name) if moment.tzinfo else moment).replace(tzinfo=None, fold=0).isoformat(timespec="seconds")
            out["tz" if key == "start" else "end_tz"] = name
        out["transp"] = "opaque" if item.get("busy", True) else "transparent"
    if detail == "busy":
        return {**{k: v for k, v in out.items() if k != "title"}, "title": "Ocupado" if item.get("lang") != "en" else "Busy"}
    if detail == "title":
        return out
    names = [s["app_name"] for s in item.get("sources") or []] or [item.get("app_name") or ""]
    lines = [item.get("detail") or "", *(x for x in names if x)]
    out.update(description="\n".join(x for x in lines if x), location=item.get("place") or "", categories=[item["kind"].upper()],
               url=item["url"] if re.match(r"^https?://", item.get("url") or "") else "",
               priority={"urgent": 1, "high": 3, "normal": 5, "low": 9}.get(item.get("priority", ""), 5), status="confirmed")
    if alarms:
        out["alarms"] = item.get("alarms") or ([30] if not item["all_day"] and item.get("busy", True) else [])
    return out


def answers_without_today(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """What a stopped app said and is still true: not what it only meant for that day."""
    return [i for i in items if i.get("kind") not in ("cards", "incident")]
