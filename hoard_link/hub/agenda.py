"""The calendar of the whole family, used and not only looked at (facet ``agenda``).

``today.py`` gathers the dates of every app; this facet lays them out, changes them where they live, understands «dentista el
jueves a las 5», finds time for a task and serves the calendar to a phone.

* ``GET /api/agenda?from=&to=&sphere=&clock=&refresh=`` the dates between two days, each with its place on the clock that is
  shown (``wall``), what it overlaps (``clash``) and its sources; the zones of a trip day by day; what will not be done in time.
* ``POST /api/agenda/parse {text}`` what a phrase means and where it would go; ``/add {text | title, start…, where?}`` creates it there.
* ``POST /api/agenda/change {id, action, start?, end?, scope?…}`` ``move``, ``done``, ``reopen``, ``remove``, ``rename``, ``edit``: in
  the app that owns the date, started if it was stopped. ``/undo {undo}`` puts it back.
* ``POST /api/agenda/when {id | title, minutes, due}`` where it fits; ``/place {id, start, minutes | pieces}`` reserves it.
  ``GET /api/agenda/plan`` what does not fit before its date. ``/lasts``, ``/apart``, ``GET|POST /api/agenda/settings``.
* ``GET /api/agenda/calendars``, ``POST …/import|edit|remove|refresh``: calendars from outside, only read.
* ``GET /api/agenda/feeds``, ``POST …/save|remove|renew|reach``: subscriptions, each at ``/calendar/<secret>.ics``.

Tools: ``hub_agenda_add``, ``hub_agenda_change``, ``hub_agenda_when``, ``hub_agenda_undo``, ``hub_calendars``, ``hub_calendar_feeds``.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Callable, Iterable, Optional

from .. import bizdays, codes, fam_agenda, fam_offline, ics, phone, recur, tz as zones
from ..dates import parse_when
from ..text import fold
from . import agenda_time as timing
from .agenda_store import AgendaError, feed_accepts, ics_event
from .contract import _post, read_token
from .facets import Facet, Reply, Request, deny_anonymous, deny_unless_hub

logger = logging.getLogger("hoard_hub.agenda")

ROUTE = "/api/agenda"
FEED = re.compile(r"^/calendar/([A-Za-z0-9_-]{16,64})(?:\.ics)?$")
CHANGE_TIMEOUT_S = 20.0
FEED_PAST_DAYS, FEED_FUTURE_DAYS = 30, 365
FEED_FRESH_S = 600.0
PLAN_EVERY_S = 1800.0
PLAN_DAYS = 30
HOME_PORT = 8791
#: Kinds that are work to be done before a date, not something that happens at an hour.
WORK_KINDS = ("deadline", "task", "renewal", "maintenance", "followup", "review", "exam", "publish", "other")
#: What the person sees as somewhere to be.
AWAY_KINDS = ("trip",)


def _clip(value: Any, n: int = 300) -> str:
    return " ".join(str(value if value is not None else "").split())[:n]


def key_of(item: dict[str, Any]) -> str:
    """The thing behind an item, the same on any day it shows up."""
    return str(item.get("uri") or item["id"].split("@")[0])


def human_minutes(minutes: int, lang: str) -> str:
    h, m = divmod(int(minutes), 60)
    return " ".join(x for x in (f"{h} h" if h else "", f"{m} min" if m or not h else "") if x)


class Clock:
    """Which zone's clock counts at each moment: home's, and the one of a trip while it lasts. ``turns`` are
    ``(from this moment, zone, place)``."""

    def __init__(self, home: str, turns: Iterable[tuple[datetime, str, str]] = ()):
        self.home = home
        self.turns = sorted(turns, key=lambda turn: turn[0])

    @classmethod
    def of(cls, items: Iterable[dict[str, Any]], home: str) -> "Clock":
        """From the journeys in the agenda: one that lands on another clock makes it count until the next one lands. A trip
        with a zone and no journeys counts from its first to its last day; one that never comes back ends with its trip, unless the
        next journey leaves from where the last one landed: whoever keeps the bookings may have cut one trip in several."""
        def midnight(day: str, zone: str, after: int = 0) -> datetime:
            return zones.localize(datetime.combine(date.fromisoformat(day[:10]) + timedelta(days=after), dtime()), zone)
        landed, trips, leaves = [], [], []
        for item in items:
            try:
                if item["kind"] == "travel" and not item["all_day"] and item.get("tz") and datetime.fromisoformat(item["start"]).tzinfo:
                    leaves.append((datetime.fromisoformat(item["start"]), item["tz"]))
                if item["kind"] == "travel" and item.get("end") and not item["all_day"]:
                    moment = datetime.fromisoformat(item["end"])
                    if moment.tzinfo:
                        landed.append((moment, item.get("end_tz") or item.get("tz") or home, item.get("to") or ""))
                elif item["kind"] == "trip" and item["all_day"]:
                    zone = item.get("tz") or home
                    trips.append((midnight(item["start"], home), midnight(str(item.get("end") or item["start"]), zone, 1), zone, item.get("place") or item["title"]))
            except (ValueError, KeyError, TypeError):
                continue
        landed.sort(key=lambda turn: turn[0])
        leaves.sort(key=lambda leave: leave[0])
        turns = list(landed)
        for begin, end, zone, place in trips:
            inside = [turn for turn in landed if begin <= turn[0] <= end + timedelta(days=1)]
            if not inside and zone != home:
                turns += [(begin, zone, place), (end, home, "")]
            elif inside and inside[-1][1] != home and next((tz for when, tz in leaves if when > inside[-1][0]), "") != inside[-1][1]:
                turns.append((max(end, inside[-1][0] + timedelta(hours=1)), home, ""))
        return cls(home, turns)

    def at(self, moment: datetime) -> tuple[str, str]:
        zone, place = self.home, ""
        for when, name, where in self.turns:
            if moment < when:
                break
            zone, place = name, where
        return zone, place

    def wall(self, moment: datetime) -> datetime:
        return zones.to_zone(moment, self.at(moment)[0]).replace(tzinfo=None, fold=0)

    def days(self, d0: date, d1: date) -> list[dict[str, Any]]:
        """The stretches of days on another clock, by the hour it is at noon."""
        out: list[dict[str, Any]] = []
        for k in range((d1 - d0).days + 1):
            day = d0 + timedelta(days=k)
            noon = zones.localize(datetime.combine(day, dtime(12)), self.home)
            zone, place = self.at(noon)
            if zone == self.home:
                continue
            if out and out[-1]["tz"] == zone and out[-1]["to"] == (day - timedelta(days=1)).isoformat():
                out[-1]["to"] = day.isoformat()
                continue
            there = zones.to_zone(noon, zone)
            ahead = int(((there.utcoffset() or timedelta()) - (noon.utcoffset() or timedelta())).total_seconds() // 60)
            out.append({"from": day.isoformat(), "to": day.isoformat(), "tz": zone, "place": place or zone.rsplit("/", 1)[-1].replace("_", " "), "ahead": ahead})
        return out


class AgendaFacet(Facet):
    id = "agenda"
    ui_scripts = ()

    def __init__(self, hub: Any, *, run: Optional[phone.Runner] = None, background: bool = True):
        super().__init__(hub)
        self._run = run
        self._background = background
        self._stop = threading.Event()
        self._feeds: dict[str, tuple[float, bytes, str]] = {}
        self._building: set[str] = set()
        self._lock = threading.RLock()

    # -- what it stands on ---------------------------------------------------------------------------------------------------
    @property
    def today(self) -> Any:
        facet = self.hub.facet("today")
        if facet is None:
            raise AgendaError("La agenda no está disponible", "The agenda is not available", "unavailable")
        return facet

    @property
    def book(self) -> Any:
        return self.today.book

    @property
    def home(self) -> str:
        return self.today.home_zone()

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self.today.clock(), timezone.utc)

    def _wall_now(self) -> datetime:
        return zones.to_zone(self._now(), self.home).replace(tzinfo=None, fold=0)

    def _say(self, what: str, **data: Any) -> None:
        with self._lock:
            self._feeds.clear()
        try:
            self.hub.events.emit("hub.agenda.changed", {"what": what, **data}, source="hub")
        except Exception:  # noqa: BLE001
            pass

    # -- laying it out ---------------------------------------------------------------------------------------------------------
    def _moment(self, item: dict[str, Any], key: str) -> Optional[datetime]:
        try:
            value = datetime.fromisoformat(item[key])
        except (KeyError, ValueError, TypeError):
            return None
        return value if value.tzinfo else zones.localize(value, item.get("tz") or self.home)

    def view(self, d0: date, d1: date, *, sphere: Any = None, clock: str = "auto", refresh: bool = False) -> dict[str, Any]:
        today = self.today
        res = today.agenda(d0 - timedelta(days=1), d1 + timedelta(days=1), sphere, refresh=refresh)
        items = res["items"]
        dial = Clock(self.home) if clock == "home" else self._dial(d0, d1, items)
        for item in items:
            item["wall"] = self._wall(item, dial)
            if item["all_day"] is False and item.get("end"):
                a, b = self._moment(item, "start"), self._moment(item, "end")
                if a and b:
                    item["lasts"] = int((b - a).total_seconds() // 60)
        first, last = d0.isoformat(), d1.isoformat()
        items = [i for i in items if i["wall"]["start"][:10] <= last and self._last_day(i) >= first]
        self._clashes(items)
        now = self._now()
        apps = {a["app"]: a for a in res["apps"]}
        sources = []
        names = {a.id: a.name for a in self.hub.apps} | {"faustus": "Faustus", "hub": today._own_name()}
        count: dict[str, int] = {}
        for item in items:
            for app_id in {s["app"] for s in item["sources"]}:
                count[app_id] = count.get(app_id, 0) + 1
        for app_id in dict.fromkeys(["hub", *apps, *count]):
            row = apps.get(app_id, {})
            if app_id.startswith("cal:") or (row.get("skipped") and not row.get("saved_at") and not count.get(app_id)):
                continue
            sources.append({"id": app_id, "name": names.get(app_id, app_id), "kind": "app", "items": count.get(app_id, 0),
                            **{k: row[k] for k in ("saved_at", "error") if row.get(k)}})
        for cal in self.book.calendars():
            sources.append({"id": f"cal:{cal['id']}", "name": cal["name"], "kind": "calendar", "items": count.get(f"cal:{cal['id']}", 0),
                            **{k: cal[k] for k in ("error", "colour", "shown", "checked") if cal.get(k) not in (None, "")}})
        days = [d0 + timedelta(days=k) for k in range((d1 - d0).days + 1)]
        return {"ok": True, "from": first, "to": last, "today": dial.wall(now).date().isoformat(), "now": dial.wall(now).isoformat(timespec="minutes"),
                "home": self.home, "lang": today.lang(), "items": items, "sources": sources, "zones": self._named(dial.days(d0, d1), items), "errors": res["errors"],
                "holidays": {d.isoformat(): name for d in days if (name := self._holiday(d))}, "modes": [
                    {"id": m.id, "name": m.name, "start": m.start.isoformat(timespec="minutes"), "end": m.end.isoformat(timespec="minutes")} for m in self._modes(d0, d1)]}

    def _zone_at(self, wall: Any) -> str:
        """The zone in which an hour written on the page is read: the one of the place where the person is then; "" at home."""
        text = str(wall or "")
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return ""
        if len(text) <= 10 or moment.tzinfo:
            return ""
        a, b = moment.date() - timedelta(days=1), moment.date() + timedelta(days=1)
        dial = self._dial(a, b, self.today.agenda(a, b, None, near=True)["items"])
        for zone in dict.fromkeys([*(turn[1] for turn in reversed(dial.turns)), self.home]):
            if dial.at(zones.localize(moment, zone))[0] == zone:
                return "" if zone == self.home else zone
        return ""

    @staticmethod
    def _named(days: list[dict[str, Any]], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The place of each clock as the trip calls it, and as its zone does when no trip says it."""
        for row in days:
            trip = next((i for i in items if i["kind"] == "trip" and i.get("tz") == row["tz"] and i["start"][:10] <= row["to"] and str(i.get("end") or i["start"])[:10] >= row["from"]), None)
            if trip:
                row["place"] = trip.get("place") or trip["title"]
        return days

    def _dial(self, d0: date, d1: date, items: list[dict[str, Any]]) -> Clock:
        """The clock of these days. A trip that began before them still counts, so the days around are asked too."""
        if not any(i["kind"] in ("travel", "trip") for i in items):
            return Clock(self.home)
        wide = self.today.agenda(d0 - timedelta(days=45), d1 + timedelta(days=45), None, near=True)["items"]
        return Clock.of(wide, self.home)

    def _wall(self, item: dict[str, Any], dial: Clock) -> dict[str, str]:
        if item["all_day"]:
            return {"start": item["start"][:10], "end": str(item.get("end") or item["start"])[:10]}
        start, end = self._moment(item, "start"), self._moment(item, "end")
        assert start is not None
        out = {"start": dial.wall(start).isoformat(timespec="minutes"), "end": dial.wall(end).isoformat(timespec="minutes") if end else ""}
        if end and out["end"] < out["start"]:              # it lands «before» it left: keep its length on the page
            out["end"] = (dial.wall(start) + (end - start)).isoformat(timespec="minutes")
        for key, moment, zone in (("start", start, item.get("tz")), ("end", end, item.get("end_tz") or item.get("tz"))):
            shown = dial.at(moment)[0] if moment else ""
            if moment and zone and zone != shown:
                there = zones.to_zone(moment, zone)
                if there.utcoffset() != zones.to_zone(moment, shown).utcoffset():
                    out[key + "_there"] = there.replace(tzinfo=None).isoformat(timespec="minutes")
                    out[key + "_place"] = zone.rsplit("/", 1)[-1].replace("_", " ")
        return out

    @staticmethod
    def _last_day(item: dict[str, Any]) -> str:
        end = item["wall"]["end"] or item["wall"]["start"]
        if not item["all_day"] and end[11:] == "00:00" and end > item["wall"]["start"]:
            return (date.fromisoformat(end[:10]) - timedelta(days=1)).isoformat()
        return end[:10]

    @staticmethod
    def _clashes(items: list[dict[str, Any]]) -> None:
        """Two things that take the person's time at once."""
        timed = sorted((i for i in items if not i["all_day"] and i.get("busy", True) and i["kind"] not in ("incident", "print", "release", "delivery") and not i.get("done")),
                       key=lambda i: i["wall"]["start"])
        for n, a in enumerate(timed):
            end = a["wall"]["end"] or a["wall"]["start"]
            for b in timed[n + 1:]:
                if b["wall"]["start"] >= max(end, a["wall"]["start"] + "~" if not a["wall"]["end"] else end):
                    break
                if b["wall"]["start"] < end or b["wall"]["start"] == a["wall"]["start"]:
                    a.setdefault("clash", []).append(b["id"])
                    b.setdefault("clash", []).append(a["id"])

    # -- the days --------------------------------------------------------------------------------------------------------------
    def _holiday(self, day: date) -> str:
        region = str(self.book.db.get_setting("region", "ES") or "ES")
        if region == "none":
            return ""
        with self._lock:
            table = self.__dict__.setdefault("_holidays", {})
            if (region, day.year) not in table:
                try:
                    table[(region, day.year)] = bizdays.holidays(day.year, region)
                except Exception:  # noqa: BLE001
                    table[(region, day.year)] = {}
            return str(table[(region, day.year)].get(day, ""))

    def hours(self) -> dict[str, list[dict[str, str]]]:
        """When the person does things, by sphere. Until they say it, it follows from their spheres."""
        saved = self.book.db.get_setting("hours", {}) or {}
        out = {k: timing.read_hours(v) for k, v in saved.items()} if isinstance(saved, dict) else {}
        out = {k: v for k, v in out.items() if v}
        spheres = self.today._spheres()
        ids = [str(s["id"]) for s in spheres] or ["personal"]
        works = "work" in ids
        for sphere_id in ids:
            if sphere_id in out:
                continue
            quiet = next((s.get("quiet_hours") or {} for s in spheres if str(s["id"]) == sphere_id), {})
            night = str(quiet.get("start") or "22:30")
            night = night if "12:00" < night <= "23:59" else "22:30"
            if sphere_id == "work":
                out[sphere_id] = [{"days": "weekdays", "start": "09:00", "end": "18:00"}]
            elif works:
                out[sphere_id] = [{"days": "weekdays", "start": "18:30", "end": max(night, "19:30")}, {"days": "weekends", "start": "10:00", "end": night}]
            else:
                out[sphere_id] = [{"days": "daily", "start": "10:00", "end": night}]
        return out

    def _modes(self, d0: date, d1: date) -> list[timing.ModeTime]:
        facet = self.hub.facet("modes")
        out: list[timing.ModeTime] = []
        try:
            modes = facet.list() if facet else []
        except Exception:  # noqa: BLE001
            return out
        for mode in modes:
            home, apps = mode.get("home") or {}, mode.get("apps") or {}
            own = frozenset(x for x in [home.get("focus"), *(apps.get("open") or []), *(apps.get("prepare") or [])] if x)
            for row in (mode.get("enter") or {}).get("hours") or []:
                try:
                    spans = [s for k in range((d1 - d0).days + 1) for s in timing.on_day([row], d0 + timedelta(days=k))]
                except (KeyError, ValueError):
                    continue
                out += [timing.ModeTime(a, b, mode["id"], mode.get("name"), own, (mode.get("interrupt") or {}).get("who") != "all") for a, b in spans]
        return out

    def ground(self, d1: date, *, without: str = "") -> timing.Ground:
        """What is taken between now and ``d1``. ``without``: blocks of this thing do not count (they are being placed again)."""
        now = self._wall_now()
        items = self.today.agenda(now.date() - timedelta(days=1), d1 + timedelta(days=1), None, near=True)["items"]
        dial = self._dial(now.date(), d1, items)
        due = {key_of(i): self._due(i) for i in items if i["kind"] in WORK_KINDS and i["all_day"]}
        busy = []
        for item in items:
            if item["all_day"] or not item.get("busy", True) or item.get("done") or item["kind"] in ("incident", "print", "release", "delivery"):
                continue
            start, end = self._moment(item, "start"), self._moment(item, "end")
            if start is None or (without and item.get("thing") == without):
                continue
            a = zones.to_zone(start, self.home).replace(tzinfo=None, fold=0)
            b = zones.to_zone(end, self.home).replace(tzinfo=None, fold=0) if end else a + timedelta(minutes=30)
            busy.append((a, max(b, a + timedelta(minutes=5)), {"id": item["id"], "title": item["title"], "kind": item["kind"], "sphere": item.get("sphere", ""),
                                                               "limit": due.get(item.get("thing") or "")}))
        trips = [(i["start"][:10], str(i.get("end") or i["start"])[:10], i.get("place") or i["title"]) for i in items if i["kind"] in AWAY_KINDS and i["all_day"]]
        table = self.hours()

        def hours(day: date, sphere: str) -> list[timing.Span]:
            rows = table.get(sphere) or table.get("personal") or next(iter(table.values()))
            if self._holiday(day):
                if sphere == "work":
                    return []
                sunday = day + timedelta(days=6 - day.weekday())
                spans = [(a - (sunday - day), b - (sunday - day)) for a, b in timing.on_day(rows, sunday)]
            else:
                spans = timing.on_day(rows, day)
            zone = dial.at(zones.localize(datetime.combine(day, dtime(12)), self.home))[0]
            if zone != self.home:
                spans = [tuple(zones.to_zone(zones.localize(x, zone), self.home).replace(tzinfo=None, fold=0) for x in span) for span in spans]      # type: ignore[misc]
            return spans

        def away(day: date) -> str:
            text = day.isoformat()
            return next((place for a, b, place in trips if a <= text <= b), "")
        return timing.Ground(now, sorted(busy, key=lambda b: (b[0], b[1])), hours, self._modes(now.date(), d1), away,
                             lambda day: 30 if (day.month, day.day) in ((12, 24), (12, 31)) else 15 if self._holiday(day) else 0)

    # -- understanding a phrase --------------------------------------------------------------------------------------------------
    def places(self) -> list[dict[str, Any]]:
        """Where a new date can be written: the calendar, and every app that says it takes some (``x-family.agenda_add``)."""
        lang_name = {"es": "Calendario", "en": "Calendar"}
        out = [{"id": "calendar", "app": "hub", "kind": "appointment", "label": lang_name}]
        for app in self.hub.apps:
            for row in app.family.get("agenda_add") or [] if isinstance(app.family.get("agenda_add"), list) else []:
                if isinstance(row, dict) and row.get("kind") and isinstance(row.get("label"), dict):
                    out.append({"id": f"{app.id}:{row['kind']}", "app": app.id, "kind": str(row["kind"]), "label": row["label"], "app_name": app.name,
                                "words": [str(w) for w in row.get("words") or []], "limit": bool(row.get("limit"))})
        return out

    def _route(self, title: str, when: dict[str, Any], places: list[dict[str, Any]]) -> str:
        """The place a new date belongs in, by the words it uses. An hour or a guest makes it an appointment unless an app
        knows the words; a limit (``antes del viernes``) goes to the app that keeps limits."""
        text = fold(title)
        best = ("calendar", 0)
        for place in places[1:]:
            for word in place["words"]:
                m = re.search(r"(?<![a-z0-9])(?:" + word + r")(?![a-z0-9])", text)
                if m:
                    score = len(m.group(0)) + (20 if m.start() == 0 else 0)
                    if score > best[1]:
                        best = (place["id"], score)
        if best[1] == 0 and when["due"]:
            return next((p["id"] for p in places[1:] if p["limit"]), "calendar")
        return best[0]

    def parse(self, text: str, *, said: Optional[datetime] = None) -> dict[str, Any]:
        """``dentista el jueves a las 5 en la calle Mayor`` → what, when, where, with whom and in which app it would go.
        ``said``: when it was written, for a phrase that waited in a phone; its «tomorrow» counts from then."""
        text = " ".join(str(text or "").split())[:400]
        if not text:
            raise AgendaError("Escribe qué y cuándo", "Write what and when")
        when = parse_when(text, now=(said or self._now()).astimezone(zones.zone(self.home) or timezone.utc), tz=self.home)
        rest = when["rest"] if when else text
        place = person = ""
        m = re.search(r"\s@\s*(\S.*)$", rest) or re.search(
            r"\s(?:en|at|in)\s+((?:el|la|los|las|the)?\s*(?:[A-ZÁÉÍÓÚÑ0-9]|casa\b|oficina\b|hospital\b|clinica\b|clínica\b|restaurante\b|bar\b|colegio\b|estacion\b|estación\b|aeropuerto\b|centro\b|calle\b|office\b|home\b).*)$", rest)
        if m and m.start() > 0:
            place, rest = m.group(1).strip(" ,."), rest[:m.start()].strip(" ,")
        m = re.search(r"\b(?:con|with|llamar a|call|escribir a|felicitar a|cumpleaños de|cumple de|birthday of)\s+((?:mi|my)\s+\w+|[A-ZÁÉÍÓÚÑ][\wáéíóúñ]+(?:\s+(?:de\s+la\s+|de\s+|del\s+)?[A-ZÁÉÍÓÚÑ][\wáéíóúñ]+)*)", rest)
        if m:
            person = m.group(1)
        title = rest[:1].upper() + rest[1:]
        places = self.places()
        when = when or {"at": None, "all_day": True, "end": None, "minutes": None, "rule": "", "due": False, "part": "", "span": "", "guess": None, "tz": None, "spans": []}
        out: dict[str, Any] = {"ok": True, "text": text, "title": title, "start": when["at"], "end": when["end"], "all_day": when["all_day"], "minutes": when["minutes"],
                               "rule": when["rule"], "due": when["due"], "place": place, "person": person, "tz": when["tz"] or "", "guess": when["guess"],
                               "vague": when["part"] or when["span"], "spans": when["spans"],
                               "where": self._route(title or text, when, places), "places": [{k: p[k] for k in ("id", "app", "label", "app_name") if k in p} for p in places]}
        if when["rule"]:
            out["repeats"] = {lang: recur.describe(when["rule"], lang=lang, start=when["at"]) for lang in ("es", "en")}
        if when["at"] and not when["all_day"]:
            there = "" if when["tz"] else self._zone_at(when["at"])
            out["clash"] = self._taken(when["at"], when["end"], when["tz"] or there)
            if there:
                out["clock"] = there                           # on a trip, five in the afternoon is five there
        return out

    def _taken(self, start: str, end: Optional[str], tz: Any = "", but: str = "") -> list[dict[str, Any]]:
        """What is already there at that time."""
        a = zones.to_zone(zones.localize(datetime.fromisoformat(start), tz or self.home), self.home).replace(tzinfo=None, fold=0)
        b = zones.to_zone(zones.localize(datetime.fromisoformat(end), tz or self.home), self.home).replace(tzinfo=None, fold=0) if end else a + timedelta(minutes=60)
        ground = self.ground(max(b.date(), a.date()))
        def there(w: datetime) -> str:
            return zones.to_zone(zones.localize(w, self.home), tz or self.home).replace(tzinfo=None, fold=0).isoformat(timespec="minutes")
        return [{"id": x["id"], "title": x["title"], "start": there(lo), "end": there(hi)}
                for lo, hi, x in ground.busy if lo < b and hi > a and x["id"] != but][:5]

    # -- writing -------------------------------------------------------------------------------------------------------------------
    def _ask(self, app_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """One change in the app that owns the date; the app is started when it was stopped."""
        if app_id == "faustus":
            from .dojo import _url
            base, token, name = _url(self.hub), self.hub.token, "Faustus"
            if not base:
                raise AgendaError("Faustus no contesta ahora", "Faustus does not answer now", "unavailable")
        else:
            app = self.hub.get(app_id)
            if app is None:
                raise AgendaError("Esa app ya no está instalada", "That app is no longer installed", "gone")
            name = app.name
            app, alive = self.today.where(app)
            if not alive:
                started = self.hub.start(app.id, wait=True)
                if not started.get("ok"):
                    raise AgendaError(f"{app.name} no arranca, así que no se ha cambiado nada", f"{app.name} does not start, so nothing was changed", "unavailable")
            base, token = app.url, read_token(app.token_file)
        status, answer = _post(base + fam_agenda.CHANGE_PATH, body, token, CHANGE_TIMEOUT_S)
        answer = answer if isinstance(answer, dict) else {}
        if status == 200 and answer.get("ok"):
            return answer
        words = answer.get("error")
        if isinstance(words, dict) and words.get("es"):
            raise AgendaError(words["es"], words.get("en") or words["es"], str(answer.get("code") or "error"))
        if status is None:
            raise AgendaError(f"{name} no contesta; mira si el cambio llegó a hacerse", f"{name} does not answer; check whether the change was made", "unavailable")
        if status in (404, 405):
            raise AgendaError(f"{name} aún no deja cambiar sus fechas desde aquí", f"{name} does not let its dates be changed from here yet", "fixed")
        raise AgendaError(f"{name} no lo ha aceptado", f"{name} did not accept it", "error")

    def _undo_token(self, steps: list[dict[str, Any]]) -> str:
        return self.book.keep_undo(steps) if steps else ""

    def add(self, raw: dict[str, Any], *, by: str = "person", said: Optional[datetime] = None) -> dict[str, Any]:
        """Create a date from a phrase, from its fields, or from a phrase with some fields corrected by hand."""
        fields = dict(raw)
        if raw.get("text"):
            read = self.parse(raw["text"], said=said)
            fields = {**{k: read[k] for k in ("title", "start", "end", "all_day", "minutes", "rule", "place", "person", "tz", "due", "where")},
                      **{k: v for k, v in raw.items() if k != "text" and v is not None}}
            if raw.get("start") and "end" not in raw:
                fields["end"] = None
        title = _clip(fields.get("title"), 200)
        if not title:
            raise AgendaError("Falta decir qué es", "What it is is missing")
        if not fields.get("start"):
            raise AgendaError("Falta decir cuándo", "When it is is missing")
        if not fields.get("tz") and not fields.get("all_day") and raw.get("clock") != "home":
            fields["tz"] = self._zone_at(fields["start"])
        where = str(fields.get("where") or "calendar")
        known = {p["id"]: p for p in self.places()}
        if where not in known:
            raise AgendaError("Esa app no guarda fechas nuevas", "That app does not take new dates")
        fields["title"] = title
        if where == "calendar":
            done = self._add_here(fields, by)
        else:
            place = known[where]
            body = {"action": "add", "kind": place["kind"], "title": title, **{k: fields[k] for k in ("start", "end", "all_day", "minutes", "rule", "place", "person", "notes") if fields.get(k) not in (None, "")}}
            if fields.get("tz") and not fields.get("all_day"):
                body["start"] = zones.localize(datetime.fromisoformat(fields["start"]), fields["tz"]).isoformat()
            answer = self._ask(place["app"], body)
            steps = [{"do": "ask", "app": place["app"], "body": answer["undo"]}] if answer.get("undo") else []
            self.today.forget(place["app"])
            done = {"id": answer.get("id") or "", "app": place["app"], "undo": self._undo_token(steps)}
        if fields.get("minutes") and (fields.get("due") or fields.get("all_day")) and done["id"]:
            self.book.set_lasts(done["id"].split("@")[0], int(fields["minutes"]))
        self._say("added", id=done["id"])
        return {"ok": True, **done, "title": title, "start": fields["start"], "where": where, "label": known[where]["label"]}

    def _add_here(self, fields: dict[str, Any], by: str) -> dict[str, Any]:
        """In the calendar: the one of Faustus when it takes appointments, and otherwise the Hub's own."""
        plain = not fields.get("tz") and not fields.get("thing")
        if plain and self.today.faustus_writes():
            body = {"action": "add", "kind": "appointment", **{k: fields[k] for k in ("title", "start", "end", "all_day", "minutes", "rule", "place", "person", "notes") if fields.get(k) not in (None, "")}}
            try:
                answer = self._ask("faustus", body)
                self.today.forget("faustus")
                return {"id": answer.get("id") or "", "app": "faustus", "undo": self._undo_token([{"do": "ask", "app": "faustus", "body": answer["undo"]}] if answer.get("undo") else [])}
            except AgendaError as exc:
                if exc.code != "unavailable":
                    raise
        event, steps = self.book.create({"kind": "task" if fields.get("due") else "appointment", **{k: fields[k] for k in (
            "title", "start", "end", "all_day", "minutes", "rule", "place", "person", "notes", "tz", "end_tz", "alarms", "busy", "sphere", "kind", "url", "thing", "thing_title")
            if fields.get(k) not in (None, "")}}, by=by)
        at = f"@{event['start']}" if event["rule"] else ""
        return {"id": f"hub:event:{event['id']}{at}", "app": "hub", "undo": self._undo_token(steps)}

    def _find(self, item_id: str, near: Any = None) -> dict[str, Any]:
        """The item as the agenda tells it, with its sources."""
        today = self.today.today_date()
        spans = [(today - timedelta(days=30), today + timedelta(days=60)), (today - timedelta(days=35), today + timedelta(days=365))]
        try:
            day = date.fromisoformat(str(near or "")[:10])
            spans.insert(0, (day - timedelta(days=3), day + timedelta(days=3)))
        except ValueError:
            pass
        for a, b in spans:
            for item in self.today.agenda(a, b, None)["items"]:
                if item["id"] == item_id or any(s["id"] == item_id for s in item["sources"]):
                    return item
        raise AgendaError("Eso ya no está en la agenda", "That is no longer in the agenda", "gone")

    def change(self, raw: dict[str, Any], *, by: str = "person") -> dict[str, Any]:
        """Change a date where it lives. ``action``: ``move`` (``start``, ``end?``, ``all_day?``), ``done``, ``reopen``, ``remove``,
        ``rename`` (``title``), ``edit`` (any field, only for what is written here). ``scope`` for a repetition."""
        action = str(raw.get("action") or "")
        item_id = str(raw.get("id") or "")
        if action not in ("move", "done", "reopen", "remove", "rename", "edit") or not item_id:
            raise AgendaError("No entiendo ese cambio", "That change is not understood")
        if action == "move" and not raw.get("start"):
            raise AgendaError("Falta la fecha", "The date is missing")
        if action == "move" and not raw.get("all_day") and not raw.get("tz") and raw.get("clock") != "home":
            there = self._zone_at(raw["start"])
            raw = {**raw, "tz": there} if there else raw
        scope = str(raw.get("scope") or "one")
        steps: list[dict[str, Any]] = []
        moved: list[str] = []
        if item_id.startswith("hub:event:"):
            steps, new_id = self._change_here(item_id, action, raw, scope)
            self._say("changed", id=new_id)
            return {"ok": True, "id": new_id, "apps": ["hub"], "undo": self._undo_token(steps)}
        item = self._find(item_id, raw.get("near") or raw.get("start"))
        need = {"reopen": "done", "edit": "rename"}.get(action, action)
        able = [s for s in item["sources"] if need in s["can"]]
        if not able:
            fixed = item.get("fixed") if isinstance(item.get("fixed"), dict) else {}
            raise AgendaError(fixed.get("es") or f"{item['app_name']} no deja cambiar esa fecha", fixed.get("en") or f"{item['app_name']} does not let that date be changed", "fixed")
        body = {"action": action, **{k: raw[k] for k in ("start", "end", "all_day", "title", "scope") if raw.get(k) is not None}}
        if action == "move" and not raw.get("all_day") and len(str(raw["start"])) > 10:
            if item["all_day"] and "time" not in item.get("can", ()):
                raise AgendaError(f"En {item['app_name']} es un día entero", f"In {item['app_name']} it is a whole day", "fixed")
            for key in ("start", "end"):                       # the page speaks wall time; the app gets the instant
                if body.get(key) and len(str(body[key])) > 10:
                    moment = datetime.fromisoformat(str(body[key]))
                    body[key] = (moment if moment.tzinfo else zones.localize(moment, raw.get("tz") or self.home)).isoformat(timespec="seconds")
        for source in able:                                    # the owner first; a copy that did not follow is told too
            if moved and self._followed(source, action, raw):
                continue
            answer = self._ask(source["app"], {**body, "id": source["id"], **({"uri": source["uri"]} if source.get("uri") else {})})
            moved.append(source["app"])
            if answer.get("undo"):
                steps.append({"do": "ask", "app": source["app"], "body": {**answer["undo"], "id": answer["undo"].get("id") or source["id"]}})
            self.today.forget(source["app"])
        if action in ("done", "remove"):                       # the time kept for it is free again
            now = self._wall_now().isoformat()
            for block in self.book.blocks_for(key_of(item)):
                if block["start"] > now and not block["done"]:
                    steps += self.book.remove(block["id"])
        self._say("changed", id=item_id)
        return {"ok": True, "id": item_id, "apps": moved, "undo": self._undo_token(steps)}

    def _followed(self, source: dict[str, Any], action: str, raw: dict[str, Any]) -> bool:
        """Did this copy already take the change its owner made?"""
        app_id = source["app"]
        self.today.forget(app_id)
        app = self.hub.get(app_id)
        if app is not None and not self.today._alive(app):
            return True                                        # it asks its owner when it opens
        day = date.fromisoformat(str(source["start"])[:10])
        target = date.fromisoformat(str(raw["start"])[:10]) if raw.get("start") else day
        rows = self.today.agenda(min(day, target) - timedelta(days=1), max(day, target) + timedelta(days=1), None)["items"]
        for item in rows:
            for s in item["sources"]:
                if s["id"] == source["id"]:
                    return action not in ("done", "remove") and (action != "move" or str(s["start"])[:10] == target.isoformat())
        return action in ("done", "remove")

    def _change_here(self, item_id: str, action: str, raw: dict[str, Any], scope: str) -> tuple[list[dict[str, Any]], str]:
        if action == "remove":
            return self.book.remove(item_id, scope=scope), item_id
        if action in ("done", "reopen"):
            fields: dict[str, Any] = {"done": self.today.clock() if action == "done" else None}
        elif action == "rename":
            fields = {"title": raw.get("title")}
        else:
            fields = {k: raw[k] for k in ("title", "start", "end", "all_day", "tz", "end_tz", "rule", "place", "person", "notes", "url", "alarms", "busy", "minutes", "sphere", "kind") if k in raw}
            if action == "move" and fields.get("tz") is None:
                event = self.book.event(self.book.split_id(item_id)[0]) or {}
                if event.get("tz") and event["tz"] != self.home and not fields.get("all_day"):
                    for key in ("start", "end"):               # moved on the page's clock, kept on its own
                        if fields.get(key) and len(str(fields[key])) > 10 and not re.search(r"(?:Z|[+-]\d\d:?\d\d)$", str(fields[key])[10:]):
                            fields[key] = zones.localize(datetime.fromisoformat(fields[key]), self.home).isoformat()
                fields.pop("tz", None)
        event, steps = self.book.change(item_id, fields, scope=scope)
        return steps, f"hub:event:{event['id']}" + (f"@{event['start']}" if event["rule"] else "")

    def undo(self, token: str) -> dict[str, Any]:
        steps = self.book.undo_steps(token)
        for step in reversed(steps) if any(s["do"] == "ask" for s in steps) else steps:
            if step["do"] == "ask":
                self._ask(step["app"], step["body"])
                self.today.forget(step["app"])
            elif step["do"] == "lasts":
                self.book.set_lasts(step["key"], step["minutes"])
            else:
                self.book.apply(step)
        self.book.forget_undo(token)
        self._say("undone")
        return {"ok": True}

    # -- when ----------------------------------------------------------------------------------------------------------------------
    def _due(self, item: dict[str, Any]) -> Optional[datetime]:
        """The moment by which it has to be done: the end of its day, or its hour."""
        if item["all_day"]:
            return datetime.combine(date.fromisoformat((item.get("due") or item["start"])[:10]) + timedelta(days=1), dtime())
        moment = self._moment(item, "start")
        return zones.to_zone(moment, self.home).replace(tzinfo=None, fold=0) if moment else None

    def _app_of(self, item: dict[str, Any]) -> str:
        m = re.match(r"hoard://([^/]+)/", str(item.get("uri") or ""))
        return m.group(1) if m else item["app"]

    def when(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Where a piece of work fits before its date."""
        item = self._find(str(raw["id"]), raw.get("near")) if raw.get("id") else None
        read = self.parse(raw["text"]) if raw.get("text") and not item else None
        title = item["title"] if item else _clip(raw.get("title") or (read or {}).get("title"), 200)
        minutes = raw.get("minutes") or (item or {}).get("minutes") or (read or {}).get("minutes")
        try:
            minutes = int(minutes or 0)
        except (TypeError, ValueError):
            minutes = 0
        due: Optional[datetime] = None
        limit = raw.get("due") or ((read or {}).get("start") if read else None)
        if limit:
            due = datetime.fromisoformat(str(limit)) if len(str(limit)) > 10 else datetime.combine(date.fromisoformat(str(limit)) + timedelta(days=1), dtime())
        elif item:
            due = self._due(item)
        now = self._wall_now()
        out: dict[str, Any] = {"ok": True, "title": title, "minutes": minutes, "due": due.isoformat(timespec="minutes") if due else None}
        if item:
            out.update(id=item["id"], key=key_of(item))
        if minutes <= 0:
            return {**out, "asks": "minutes"}
        if item:
            placed = [b for b in self.book.blocks_for(key_of(item)) if b["end"]]
            out["placed"] = [{"id": f"hub:event:{b['id']}", "start": b["start"], "end": b["end"], "done": bool(b["done"])} for b in placed]
            if not raw.get("again"):
                kept = sum(int((datetime.fromisoformat(b["end"]) - datetime.fromisoformat(b["start"])).total_seconds() // 60) for b in placed if b["done"] or b["end"] > now.isoformat())
                out["left"] = max(0, minutes - kept)
                if out["left"] == 0:
                    return {**out, "slots": [], "pieces": [], "short": 0}
                minutes = out["left"]
        late = due is not None and due <= now
        far = (now + timedelta(days=14)) if due is None or late else min(due, now + timedelta(days=timing.LOOK_AHEAD_DAYS))
        ground = self.ground(far.date() + timedelta(days=21 if due else 0), without=key_of(item) if item and raw.get("again") else "")
        found = timing.find(ground, minutes, due=None if due is None or late else far, sphere=(item or {}).get("sphere") or str(raw.get("sphere") or ""),
                            app=self._app_of(item) if item else str(raw.get("app") or ""), limit=int(raw.get("limit") or 6))
        self._on_page(found, far)
        return {**out, **{k: v for k, v in found.items() if k not in ("minutes", "due")}, "late": late}

    def _on_page(self, found: dict[str, Any], far: datetime) -> None:
        """The hours found are of home; on a trip the page draws them on the clock of the place."""
        dial = self._dial(self._wall_now().date(), far.date(), self.today.agenda(self._wall_now().date(), far.date(), None, near=True)["items"])
        for slot in [*(found.get("slots") or ()), *(found.get("pieces") or ()), *([found["after"]] if found.get("after") else ())]:
            walls = [dial.wall(zones.localize(datetime.fromisoformat(slot[k]), self.home)).isoformat(timespec="minutes") for k in ("start", "end")]
            if walls != [slot["start"][:16], slot["end"][:16]]:
                slot["wall"] = {"start": walls[0], "end": walls[1]}

    def place(self, raw: dict[str, Any], *, by: str = "person") -> dict[str, Any]:
        """Reserve one or several stretches for a thing. ``again`` frees the ones it had."""
        item = self._find(str(raw["id"]), raw.get("near")) if raw.get("id") else None
        pieces = raw.get("pieces") if isinstance(raw.get("pieces"), list) else [raw]
        title = item["title"] if item else _clip(raw.get("title"), 200)
        if not title:
            raise AgendaError("Falta decir para qué", "What it is for is missing")
        steps: list[dict[str, Any]] = []
        if item and raw.get("again"):
            now = self._wall_now().isoformat()
            for block in self.book.blocks_for(key_of(item)):
                if block["start"] > now and not block["done"]:
                    steps += self.book.remove(block["id"])
        ids, kept = [], 0
        for piece in pieces[:20]:
            start = datetime.fromisoformat(str(piece.get("start")))
            tz = raw.get("tz") or (self._zone_at(piece.get("start")) if raw.get("clock") == "auto" else "")
            if start.tzinfo or tz:                             # dropped on a day of a trip: kept in the hours of home
                start = zones.to_zone(start if start.tzinfo else zones.localize(start, tz), self.home).replace(tzinfo=None, fold=0)
            minutes = int(piece.get("minutes") or raw.get("minutes") or 60)
            event, more = self.book.create({"title": title, "start": start.isoformat(timespec="seconds"), "minutes": minutes, "kind": "block", "busy": True,
                                            "thing": key_of(item) if item else str(raw.get("thing") or ""), "thing_title": title, "sphere": (item or {}).get("sphere", ""),
                                            "url": str((item or {}).get("uri") or (item or {}).get("url") or "")}, by=by)
            ids.append(f"hub:event:{event['id']}")
            steps += more
            kept += minutes
        if item and not item.get("minutes"):
            key = key_of(item)
            steps.append({"do": "lasts", "key": key, "minutes": None})
            self.book.set_lasts(key, kept)
        self._say("placed", ids=ids)
        return {"ok": True, "ids": ids, "undo": self._undo_token(steps)}

    def plan(self, *, days: int = PLAN_DAYS) -> dict[str, Any]:
        """What will not be done by its date with the time there is. Only what has a duration counts."""
        now = self._wall_now()
        items = self.today.agenda(now.date(), now.date() + timedelta(days=days), None)["items"]
        ground = self.ground(now.date() + timedelta(days=days))
        tasks = []
        for item in items:
            if item["kind"] not in WORK_KINDS or not item["all_day"] or not item.get("minutes") or item.get("done"):
                continue
            due = self._due(item)
            if due is None or due <= now:
                continue
            kept = sum(int((datetime.fromisoformat(b["end"]) - datetime.fromisoformat(b["start"])).total_seconds() // 60)
                       for b in self.book.blocks_for(key_of(item)) if b["end"] and (b["done"] or b["end"] > now.isoformat()) and b["start"] < due.isoformat())
            left = item["minutes"] - kept
            if left > 0:
                tasks.append({"key": key_of(item), "id": item["id"], "title": item["title"], "minutes": left, "due": due, "sphere": item.get("sphere", ""),
                              "app": self._app_of(item), "app_name": item["app_name"], "start": item["start"]})
        late = timing.fits(ground, tasks)
        return {"ok": True, "tasks": len(tasks), "late": [{**{k: t[k] for k in ("id", "key", "title", "minutes", "short", "free", "app_name", "start")},
                                                           "due": t["due"].isoformat(timespec="minutes")} for t in late]}

    def warn(self) -> int:
        """Say once, with time to do something, what does not fit before its date."""
        notify = self.hub.facet("notify")
        if notify is None:
            return 0
        said = 0
        for t in self.plan()["late"]:
            due = datetime.fromisoformat(t["due"])
            if not self.book.once(f"short:{t['key']}:{t['start'][:10]}", again_after_s=3 * 86400.0):
                continue
            es = self.today.lang() == "es"
            day = self.today._fmt_date(date.fromisoformat(t["start"][:10]), "es" if es else "en")
            left = human_minutes(t["short"], "es")
            notify.send(f"No cabe a tiempo: {t['title']}" if es else f"It does not fit in time: {t['title']}",
                        f"Hasta el {day} faltan {left} libres." if es else f"{left} are missing until {day}.", app="hub", priority="normal", group="agenda",
                        url=self.hub.config.url.rstrip("/") + "/#hub/today", dedupe_key=f"agenda:short:{t['key']}:{t['start'][:10]}", expires=due.timestamp(),
                        topic="deadline", thing=t["key"])
            said += 1
        return said

    # -- subscriptions ----------------------------------------------------------------------------------------------------------------
    def feed_text(self, feed: dict[str, Any]) -> bytes:
        today = self.today
        day = today.today_date()
        items = today.agenda(day - timedelta(days=FEED_PAST_DAYS), day + timedelta(days=FEED_FUTURE_DAYS), None)["items"]
        what, home, lang = feed["what"], self.home, today.lang()
        stamp = self._now().replace(microsecond=0).isoformat()
        rows = []
        for item in items:
            if item["kind"] in ("incident", "cards") or item.get("done") or not feed_accepts(what, item):
                continue
            row = ics_event({**item, "lang": lang}, detail=what.get("detail", "full"), alarms=bool(what.get("alarms")), home=home)
            if re.match(r"^https?://(?:127\.|localhost|\[::1\])", row.get("url") or ""):
                row["url"] = ""                               # an address of this computer opens nothing on a phone
            rows.append(row)
        return ics.build_ics(rows, name=feed["name"], tz=home, now=stamp, zones=True, refresh_minutes=60, prodid="-//Hoard Hub//Agenda//ES").encode("utf-8")

    def feed_reply(self, token: str, headers: Any = None) -> Reply:
        """A subscription, answered at once with what was laid out last and laid out again behind when it is old."""
        feed = self.book.feed(token=token)
        if feed is None:
            return Reply(payload={"ok": False, "error": "there is no such calendar"}, status=404)
        now = time.monotonic()
        with self._lock:
            hit = self._feeds.get(feed["id"])
        if hit is None:
            hit = self._build(feed)
        elif now - hit[0] > FEED_FRESH_S and feed["id"] not in self._building:
            self._building.add(feed["id"])
            threading.Thread(target=self._build, args=(feed,), name="hoard-agenda-feed", daemon=True).start()
        get = (headers or {}).get if headers is not None else lambda *_: ""
        self.book.feed_read(feed["id"], str(get("User-Agent") or ""))
        extra = {"ETag": hit[2], "Cache-Control": "private, max-age=300", "Content-Disposition": 'inline; filename="agenda.ics"'}
        if hit[2] and hit[2] in str(get("If-None-Match") or ""):
            return Reply(body=b"", status=304, content_type="text/calendar; charset=utf-8", headers=extra)
        return Reply(body=hit[1], content_type="text/calendar; charset=utf-8", headers=extra)

    def _build(self, feed: dict[str, Any]) -> tuple[float, bytes, str]:
        import hashlib
        try:
            body = self.feed_text(feed)
            tag = '"' + hashlib.sha256(re.sub(rb"DTSTAMP:\S+", b"", body)).hexdigest()[:24] + '"'
            made = (time.monotonic(), body, tag)
            with self._lock:
                self._feeds[feed["id"]] = made
            return made
        finally:
            self._building.discard(feed["id"])

    def doors(self, *, look: bool = True) -> list[dict[str, str]]:
        """The addresses under which a phone finds this Hub's calendars: its own network of devices first, then home."""
        out = []
        port = int(getattr(self.hub.config, "port", 0) or 0)
        lan = int((self.today._cfg.get("ics") or {}).get("lan_port") or 0) if self.today._lan is not None else 0
        if look:
            for local in dict.fromkeys(p for p in (port, lan) if p):
                try:
                    net = phone.private_network(local, run=self._run)
                except Exception:  # noqa: BLE001
                    break
                if net["published"] and not net["public"]:
                    out.append({"id": "private", "url": net["url"]})
                    break
                if net["state"] != "ready":
                    break
        if lan:
            out.append({"id": "home", "url": f"http://{self.today._lan_address()}:{lan}"})
        out.append({"id": "here", "url": self.hub.config.url.rstrip("/")})
        return out

    def feeds(self, *, look: bool = True) -> dict[str, Any]:
        doors = self.doors(look=look)
        rows = []
        for feed in self.book.feeds():
            urls = {door["id"]: f"{door['url']}/calendar/{feed['token']}.ics" for door in doors}
            best = urls.get("private") or urls.get("home") or ""
            rows.append({**{k: feed[k] for k in ("id", "name", "what", "read", "reads", "reader")}, "urls": urls, "url": best or urls["here"], "phone": bool(best)})
        lan = int((self.today._cfg.get("ics") or {}).get("lan_port") or 0)
        return {"ok": True, "feeds": rows, "doors": [d["id"] for d in doors], "home_port": lan, "home_error": self.today._lan_error}

    def reach(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Open or close the way of a phone to the calendars, and only to them: a small port that answers nothing else, at
        home and, when the computer is in the person's private network of devices, there too."""
        wanted = bool(raw.get("open", True))
        port = int((self.today._cfg.get("ics") or {}).get("lan_port") or 0)
        note: dict[str, Any] = {}
        if wanted:
            if not port:
                self.today.set_ics_config(None, HOME_PORT)
                port = HOME_PORT
            if self.today._lan is None:
                raise AgendaError(f"No se pudo abrir el puerto {port}: {self.today._lan_error}", f"Port {port} could not be opened: {self.today._lan_error}", "unavailable")
            net = phone.publish(port, run=self._run)
            note = {"private": net["state"], **{k: net[k] for k in ("error", "enable_url") if net.get(k)}}
        elif port:
            phone.withdraw(port, run=self._run)
            self.today.set_ics_config(None, 0)
        return {**self.feeds(), **note}

    # -- lifecycle ------------------------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        if self._background:
            threading.Thread(target=self._loop, name="hoard-agenda", daemon=True).start()

    def _loop(self) -> None:
        wait = 240.0
        while not self._stop.wait(wait):
            wait = PLAN_EVERY_S
            try:
                self.warn()
            except Exception:  # noqa: BLE001
                logger.exception("agenda: looking ahead failed")

    def close(self) -> None:
        self._stop.set()

    # -- HTTP --------------------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _failed(exc: AgendaError) -> dict[str, Any]:
        return {"ok": False, "status": {"gone": 404, "conflict": 409, "fixed": 409, "unavailable": 503}.get(exc.code, 400), "code": exc.code,
                "error": {"es": exc.es, "en": exc.en}}

    def get(self, req: Request) -> Optional[Any]:
        feed = FEED.match(req.path)
        if feed:
            return self.feed_reply(feed.group(1), req.headers)
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        try:
            return self._get(req)
        except AgendaError as exc:
            return self._failed(exc)

    def _get(self, req: Request) -> Optional[Any]:
        rest = req.path[len(ROUTE):]
        if rest == "":
            from .today import _parse_day
            today = self.today.today_date()
            d0 = _parse_day(req.q("from"), today, today - timedelta(days=today.weekday()))
            assert d0 is not None
            d1 = _parse_day(req.q("to"), today, d0 + timedelta(days=6))
            assert d1 is not None
            d1 = min(max(d0, d1), d0 + timedelta(days=370))
            return self.view(d0, d1, sphere=req.q("sphere"), clock=str(req.q("clock") or "auto"), refresh=req.q_bool("refresh"))
        if rest == "/plan":
            return self.plan()
        if rest == "/event":                             # everything written about one of the Hub's own appointments
            event = self.book.event(self.book.split_id(str(req.q("id") or ""))[0])
            if event is None:
                raise AgendaError("Esa cita ya no existe", "That appointment is gone", "gone")
            return {"ok": True, "event": event}
        if rest == "/settings":
            return self.settings()
        if rest == "/calendars":
            return {"ok": True, "calendars": self.book.calendars()}
        if rest == "/feeds":
            return self.feeds()
        if rest == "/feeds/qr":
            feed = next((f for f in self.feeds()["feeds"] if f["id"] == req.q("id")), None)
            if feed is None:
                raise AgendaError("Esa suscripción ya no existe", "That subscription is gone", "gone")
            return Reply(body=codes.svg(codes.qr_matrix(feed["url"], "L"), title=feed["name"]).encode(), content_type="image/svg+xml", headers={"Cache-Control": "no-store"})
        if rest == "/export":
            feed = self.book.feed(feed_id=str(req.q("id") or "")) or {"id": "", "name": "Agenda", "what": {}}
            return Reply(body=self.feed_text(feed), content_type="text/calendar; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="agenda.ics"'})
        return {"ok": False, "status": 404, "error": "no such page of the agenda"}

    def settings(self) -> dict[str, Any]:
        names = {str(s["id"]): s.get("name") for s in self.today._spheres()}
        return {"ok": True, "tz": self.home, "tz_set": bool(self.today._cfg.get("tz")), "hours": self.hours(), "names": names,
                "region": str(self.book.db.get_setting("region", "ES") or "ES"), "regions": {k: v["name"] for k, v in bizdays.REGIONS.items()}}

    def save_settings(self, raw: dict[str, Any]) -> dict[str, Any]:
        if "tz" in raw:
            try:
                self.today.set_home_zone(raw["tz"])
            except ValueError:
                raise AgendaError(f"No conozco la zona horaria «{raw['tz']}»", f"The time zone “{raw['tz']}” is unknown") from None
        if isinstance(raw.get("hours"), dict):
            saved = self.book.db.get_setting("hours", {}) or {}
            for sphere, rows in raw["hours"].items():
                clean = timing.read_hours(rows)
                if rows and not clean:
                    raise AgendaError("Esas horas no se entienden", "Those hours are not understood")
                saved = {**saved, str(sphere)[:40]: clean} if clean else {k: v for k, v in saved.items() if k != sphere}
            self.book.db.set_setting("hours", saved)
        if "region" in raw:
            region = str(raw["region"] or "ES")
            if region not in ("ES", "none", *bizdays.REGIONS):
                raise AgendaError("No tengo los festivos de ahí", "The holidays of that place are not known")
            self.book.db.set_setting("region", region)
        self._say("settings")
        return self.settings()

    def post(self, req: Request) -> Optional[Any]:
        if req.path == "/api/today/parse":
            path = ROUTE + "/parse"
        elif req.path.startswith(ROUTE + "/"):
            path = req.path
        else:
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        try:
            return self._post(path[len(ROUTE):], req.body or {}, req)
        except AgendaError as exc:
            return self._failed(exc)
        except (ValueError, TypeError, KeyError) as exc:
            return {"ok": False, "status": 400, "code": "invalid", "error": {"es": f"No se entiende: {exc}"[:200], "en": f"Not understood: {exc}"[:200]}}

    def _post(self, rest: str, body: dict[str, Any], req: Request) -> Any:
        simple: dict[str, Callable[[], Any]] = {
            "/parse": lambda: self.parse(body.get("text") or ""), "/add": lambda: self.add(body, said=fam_offline.did_at(req.headers or {})), "/change": lambda: self.change(body),
            "/undo": lambda: self.undo(str(body.get("undo") or "")), "/when": lambda: self.when(body), "/place": lambda: self.place(body)}
        if rest in simple:
            return simple[rest]()
        if rest == "/lasts":
            self.book.set_lasts(str(body["id"]).split("@")[0], body.get("minutes"))
            self._say("lasts")
            return {"ok": True}
        if rest == "/apart":
            a, b = (str(body[k]).split("@")[0] for k in ("a", "b"))
            self.book.set_apart(a, b, bool(body.get("apart", True)))
            self._say("apart")
            return {"ok": True}
        denied = deny_unless_hub(req)                    # settings, calendars and subscriptions are the person's
        if denied:
            return denied
        if rest == "/settings":
            return self.save_settings(body)
        if rest == "/calendars/import":
            made = self.book.import_calendar(url=str(body.get("url") or ""), text=str(body.get("text") or ""), name=str(body.get("name") or ""), sphere=str(body.get("sphere") or ""))
            self._say("calendars")
            return {"ok": True, "calendar": made}
        if rest == "/calendars/edit":
            made = self.book.edit_calendar(str(body.get("id") or ""), body)
            self._say("calendars")
            return {"ok": True, "calendar": made}
        if rest == "/calendars/remove":
            steps = self.book.remove_calendar(str(body.get("id") or ""))
            self._say("calendars")
            return {"ok": True, "undo": self._undo_token(steps)}
        if rest == "/calendars/refresh":
            changed = self.book.refresh_calendars(force=True, only=str(body.get("id") or ""))
            if changed:
                self._say("calendars")
            return {"ok": True, "changed": changed, "calendars": self.book.calendars()}
        if rest == "/feeds/save":
            self.book.save_feed(body)
        elif rest == "/feeds/remove":
            self.book.remove_feed(str(body.get("id") or ""))
        elif rest == "/feeds/renew":
            self.book.renew_feed(str(body.get("id") or ""))
        elif rest == "/feeds/reach":
            return self.reach(body)
        else:
            return {"ok": False, "status": 404, "error": "no such action of the agenda"}
        with self._lock:
            self._feeds.clear()
        return self.feeds()

    # -- tools ---------------------------------------------------------------------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text = {"type": "string"}
        when = {"type": "string", "description": "YYYY-MM-DD for a whole day or YYYY-MM-DDTHH:MM on the person's clock."}
        item = {"type": "string", "description": "id of an item of hub_agenda (any of its sources)."}
        return [
            {"name": "hub_agenda_add",
             "description": "Write a date where it belongs: the calendar, or the app that keeps that kind of thing / crear cita, apuntar en el calendario.\n"
                            "text is enough: «dentista el jueves a las 5», «yoga cada martes de 19 a 20 hasta junio», «pagar el IBI antes del 5 de marzo». Or title and "
                            "start. dry_run only tells what was understood, where it would go and what it overlaps. Answers undo. Keywords: cita, reunión, recordar, plazo, agenda.",
             "inputSchema": {"type": "object", "properties": {"text": text, "title": text, "start": when, "end": when, "all_day": {"type": "boolean"}, "minutes": {"type": "integer"},
                                                              "place": text, "person": text, "notes": text, "tz": {**text, "description": "Zone of its clock when it is not the person's (America/New_York)."},
                                                              "rule": {**text, "description": "RFC 5545 rule, e.g. FREQ=WEEKLY;BYDAY=TU"}, "where": {**text, "description": "calendar or a place of dry_run (kafka:deadline)."},
                                                              "dry_run": {"type": "boolean"}}, "additionalProperties": False}},
            {"name": "hub_agenda_change",
             "description": "Move, finish, rename or remove a date in the app that owns it / mover una cita o un plazo, marcar hecho, borrar.\n"
                            "action: move (start, end?), done, reopen, rename (title), remove, edit (only appointments of the calendar). scope for a repetition: one, after or all. "
                            "When the date is not the person's to change it says who sets it. Answers undo. Keywords: aplazar, reprogramar, cambiar de día.",
             "inputSchema": {"type": "object", "properties": {"id": item, "action": {"type": "string", "enum": ["move", "done", "reopen", "rename", "remove", "edit"]}, "start": when, "end": when,
                                                              "all_day": {"type": "boolean"}, "title": text, "place": text, "notes": text, "rule": text, "minutes": {"type": "integer"},
                                                              "scope": {"type": "string", "enum": ["one", "after", "all"]}}, "required": ["id", "action"], "additionalProperties": False}},
            {"name": "hub_agenda_when",
             "description": "Find time for a piece of work before its date, and reserve it / ¿cuándo puedo?, buscar hueco, reservar un rato.\n"
                            "id of a dated thing, or title with due; minutes it takes. Answers slots (best marked), or pieces when no gap is long enough, or how much is missing with the first "
                            "gap after the date and what could be moved. Respects working hours, modes with hours and trips. place: a start of the answer, or best, reserves it. With no "
                            "arguments: everything that does not fit before its date. Keywords: hueco, disponibilidad, planificar, time blocking.",
             "inputSchema": {"type": "object", "properties": {"id": item, "title": text, "minutes": {"type": "integer"}, "due": when, "app": {**text, "description": "App the work is done in (writer)."},
                                                              "sphere": text, "place": {**text, "description": "best, or the start of one of the slots."}, "again": {"type": "boolean", "description": "Free what it had reserved first."}},
                             "additionalProperties": False}},
            {"name": "hub_agenda_undo", "description": "Undo a change of the agenda / deshacer un cambio de la agenda.\nundo: the value the change answered.",
             "inputSchema": {"type": "object", "properties": {"undo": text}, "required": ["undo"], "additionalProperties": False}},
            {"name": "hub_calendars",
             "description": "Calendars from outside, only read: list, import from an address or a file, refresh, hide, remove / importar un calendario (.ics).\n"
                            "action: list (default), import (url, or path of a .ics file, name?), refresh, edit (id, name, shown, busy), remove (id). Nothing is ever sent to them. "
                            "Keywords: ics, webcal, suscribirse a un calendario, festivos.",
             "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["list", "import", "refresh", "edit", "remove"]}, "id": text, "url": text, "path": text, "name": text,
                                                              "shown": {"type": "boolean"}, "busy": {"type": "boolean"}}, "additionalProperties": False}},
            {"name": "hub_calendar_feeds",
             "description": "Subscriptions of the agenda for a phone or another calendar / ver mi agenda en el móvil.\n"
                            "action: list (default), save (name, what: {apps, kinds, spheres, not_apps, not_kinds, detail: full|title|busy, alarms}), renew (new secret address), remove, "
                            "reach (open: true lets the phone in, only to the calendars). Each address is secret: it is for the person's own devices.",
             "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["list", "save", "renew", "remove", "reach"]}, "id": text, "name": text,
                                                              "what": {"type": "object"}, "open": {"type": "boolean"}}, "additionalProperties": False}},
        ]

    def handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        def safe(fn: Callable[[dict[str, Any]], Any]) -> Callable[[dict[str, Any]], Any]:
            def run(args: dict[str, Any]) -> Any:
                try:
                    return fn(args)
                except AgendaError as exc:
                    out = self._failed(exc)
                    return {"ok": False, "code": out["code"], "error": exc.es if self.today.lang() == "es" else exc.en}
                except (ValueError, TypeError, KeyError) as exc:
                    return {"ok": False, "code": "invalid", "error": str(exc)[:200]}
            return run

        def add(a: dict[str, Any]) -> Any:
            if a.pop("dry_run", False):
                read = self.parse(a.get("text") or a.get("title") or "")
                read["places"] = [p["id"] for p in read["places"]]
                return read
            return self.add(a, by="agent")

        def when(a: dict[str, Any]) -> Any:
            if not a.get("id") and not a.get("title"):
                return self.plan()
            found = self.when(a)
            wanted = str(a.get("place") or "")
            if not wanted or found.get("asks"):
                return found
            slots = found.get("slots") or []
            chosen = next((s for s in slots if (s.get("best") if wanted == "best" else s["start"][:16] == wanted[:16])), None)
            if chosen is None and wanted == "best" and found.get("pieces"):
                return {**self.place({**a, "pieces": found["pieces"]}, by="agent"), "pieces": found["pieces"]}
            if chosen is None and wanted == "best":
                return found
            if chosen is None:
                chosen = {"start": wanted, "minutes": found.get("left") or found["minutes"]}
            return {**self.place({"id": a.get("id"), "title": a.get("title"), "again": a.get("again"), "start": chosen["start"], "minutes": chosen["minutes"]}, by="agent"), "slot": chosen}

        def calendars(a: dict[str, Any]) -> Any:
            action = a.get("action") or "list"
            if action == "import":
                text = ""
                if a.get("path"):
                    path = os.path.abspath(os.path.expanduser(str(a["path"])))
                    if not path.lower().endswith((".ics", ".ical", ".ifb")) or not os.path.isfile(path) or os.path.getsize(path) > 20_000_000:
                        raise AgendaError("Ese fichero no es un calendario (.ics)", "That file is not a calendar (.ics)")
                    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
                        text = fh.read()
                made = self.book.import_calendar(url=str(a.get("url") or ""), text=text, name=str(a.get("name") or ""))
                self._say("calendars")
                return {"ok": True, "calendar": made}
            if action == "refresh":
                self.book.refresh_calendars(force=True, only=str(a.get("id") or ""))
            elif action == "edit":
                self.book.edit_calendar(str(a.get("id") or ""), a)
            elif action == "remove":
                return {"ok": True, "undo": self._undo_token(self.book.remove_calendar(str(a.get("id") or "")))}
            if action != "list":
                self._say("calendars")
            return {"ok": True, "calendars": self.book.calendars()}

        def feeds(a: dict[str, Any]) -> Any:
            action = a.get("action") or "list"
            if action == "save":
                self.book.save_feed(a)
            elif action == "renew":
                self.book.renew_feed(str(a.get("id") or ""))
            elif action == "remove":
                self.book.remove_feed(str(a.get("id") or ""))
            elif action == "reach":
                return self.reach(a)
            return self.feeds()
        return {"hub_agenda_add": safe(add), "hub_agenda_change": safe(lambda a: self.change(a, by="agent")), "hub_agenda_when": safe(when),
                "hub_agenda_undo": safe(lambda a: self.undo(str(a.get("undo") or ""))), "hub_calendars": safe(calendars), "hub_calendar_feeds": safe(feeds)}
