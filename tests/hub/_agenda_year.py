"""A year of an invented person, told by several fake apps that keep their dates in memory and let them be changed.

Vera lives in Madrid, writes at night, has a trip to Tokyo with a stop in London at Christmas, a weekly class with days off, a
calendar of the office in Outlook's words, papers, parcels, birthdays, a printer. Three zones, two changes of the clocks,
repetitions with exceptions, and the same thing told by two apps in five different ways."""

from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from hoard_link import fam_agenda
from hoard_link.hub import procs
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub

from .conftest import free_port, write_manifest

NOW = datetime.fromisoformat("2026-12-22T09:00:00+01:00")            # a Tuesday
MOVE, DAY = ["move", "time", "resize", "done", "remove"], ["move", "done"]


class YearApp:
    """An app of the family with dated things: ``rows`` are agenda items, changed through the real contract."""

    def __init__(self, app_id: str, name: str, rows: list[dict[str, Any]], *, adds: list[dict[str, Any]] | None = None, says: Any = None):
        self.app_id, self.name, self.rows, self.adds, self.says = app_id, name, rows, adds or [], says
        self.asked: list[dict[str, Any]] = []
        self.port, self.token, self.server = free_port(), f"token-{app_id}", None
        self.open()

    def change(self, c: fam_agenda.Change) -> dict[str, Any]:
        if c.action == "add":
            row = {"id": f"{self.app_id}:{c.kind}:{len(self.rows) + 1000}", "title": c.title, "start": c.start.isoformat(), "kind": c.kind, "can": DAY,
                   "uri": f"hoard://{self.app_id}/{c.kind}/{len(self.rows) + 1000}"}
            self.rows.append(row)
            return {"id": row["id"], "undo": {"id": row["id"], "action": "remove"}}
        row = next((r for r in self.rows if r["id"] == c.id), None)
        if row is None:
            raise fam_agenda.ChangeError("gone", "Ya no existe", "It is gone")
        if c.action in ("done", "remove"):
            self.rows.remove(row)
            self.done = row
            return {"undo": {"action": "reopen"}}
        if c.action == "rename":
            before, row["title"] = row["title"], c.title
            return {"undo": {"action": "rename", "title": before}}
        before = {k: row.get(k) for k in ("start", "end")}
        row["start"] = c.start.isoformat()
        if c.end:
            row["end"] = c.end.isoformat()
        elif before["end"]:
            row["end"] = (datetime.fromisoformat(before["end"]) + (datetime.fromisoformat(row["start"]) - datetime.fromisoformat(before["start"]))).isoformat()
        if self.says:
            self.says(self, row)
        return {"undo": {"action": "move", **{k: v for k, v in before.items() if v}}}

    def open(self) -> None:
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D102
                pass

            def _send(self, status, payload):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                u = urlsplit(self.path)
                if u.path == "/api/health":
                    return self._send(200, {"ok": True, "service": f"{outer.app_id}-hoard"})
                if u.path != fam_agenda.AGENDA_PATH:
                    return self._send(404, {"error": "not found"})
                if self.headers.get("Authorization") != "Bearer " + outer.token:
                    return self._send(401, {"ok": False})
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                a, b = q["from"], q["to"]
                rows = [r for r in outer.rows if str(r["start"])[:10] <= b and str(r.get("end") or r["start"])[:10] >= a]
                return self._send(200, {"ok": True, "items": fam_agenda.normalize_items(rows, app=outer.app_id), "from": a, "to": b, "adds": bool(outer.adds)})

            def do_POST(self):  # noqa: N802
                raw = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path != fam_agenda.CHANGE_PATH:
                    return self._send(404, {"error": "not found"})
                import asyncio
                outer.asked.append(raw)
                status, body = asyncio.run(fam_agenda.answer_change(outer.change, raw))
                return self._send(status, body)

        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        self.server.daemon_threads = True
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.05), daemon=True).start()
        procs.forget_listeners()

    def close(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
            procs.forget_listeners()

    def row(self, item_id: str) -> dict[str, Any]:
        return next(r for r in self.rows if r["id"] == item_id)


def _days(first: str, last: str, step: int):
    d, end = date.fromisoformat(first), date.fromisoformat(last)
    while d <= end:
        yield d
        d += timedelta(days=step)


def kafka_rows() -> list[dict[str, Any]]:
    def deadline(n, title, start, kind="deadline", **kw):
        return {"id": f"kafka:deadline:{n}", "uri": f"hoard://kafka/deadline/{n}", "title": title, "start": start, "kind": kind, "url": f"http://127.0.0.1:5200/#/plazos/{n}", "can": DAY, **kw}
    rows = [deadline(1, "Recurrir la multa del aparcamiento", "2026-12-18", priority="urgent", detail="Ayuntamiento, expediente 2291"),
            deadline(2, "Renovar el seguro del coche", "2026-12-26", "renewal", priority="high", detail="Avisar antes de que se prorrogue"),
            deadline(3, "Presentar la justificación de la beca", "2026-12-30", priority="high"),
            {**deadline(4, "ITV del coche", "2027-01-14", "maintenance"), "can": ["done"], "fixed": {"es": "La fecha la pone la ITV", "en": "The inspection sets the date"}},
            deadline(5, "Revisar la caldera", "2027-01-11", "maintenance", dedupe_key="homehoard:caldera"),
            deadline(6, "Entrega del capítulo 12 a la editora", "2027-01-08", priority="high")]
    rows += [deadline(100 + i, "Pagar el alquiler", d.replace(day=5).isoformat(), detail="1.150,00 €, transferencia") for i, d in enumerate(_days("2026-11-05", "2027-10-20", 30))]
    return rows


def people_rows() -> list[dict[str, Any]]:
    born = {"Irene": "02-27", "Tomás": "12-23", "Lucía": "01-02", "Marcos": "03-14", "Abuela Pilar": "10-12", "Nora": "05-30", "Hugo": "12-28"}
    rows = [{"id": f"people:birthday:{n}:{y}", "uri": f"hoard://people/person/{n}", "title": f"Cumpleaños de {n}", "start": f"{y}-{md}", "kind": "birthday", "person": n}
            for n, md in born.items() for y in (2026, 2027)]
    rows += [{"id": "people:followup:7:x", "uri": "hoard://people/person/7", "title": "Hablar con Nora", "start": "2026-12-22", "kind": "followup", "can": DAY, "person": "Nora"},
             {"id": "people:reminder:31", "uri": "hoard://people/reminder/31", "title": "Entrevista en Taller Norte", "start": "2027-01-12T10:00:00+01:00", "end": "2027-01-12T11:00:00+01:00", "kind": "appointment",
              "can": MOVE, "origin": {"uri": "hoard://jobhunter/job/9", "key": "interview", "revision": "2"}},
             {"id": "people:commitment:3", "uri": "hoard://people/commitment/3", "title": "Debo a Marcos: devolver el proyector", "start": "2026-12-29", "kind": "deadline", "can": DAY}]
    return rows


def trip_rows() -> list[dict[str, Any]]:
    trip = "hoard://hermes/trip/tokio"
    leg = {"kind": "travel", "fixed": {"es": "La hora la pone la aerolínea", "en": "The airline sets the time"}, "origin": {"uri": trip}}
    leg.pop("origin")
    return [
        {"id": "hermes:trip:tokio", "uri": trip, "title": "Tokio", "start": "2026-12-23", "end": "2027-01-03", "kind": "trip", "tz": "Asia/Tokyo", "place": "Tokio"},
        {**leg, "id": "hermes:segment:1", "uri": "hoard://hermes/segment/1", "title": "Vuelo IB3166 MAD → LHR", "start": "2026-12-23T11:05:00+01:00", "end": "2026-12-23T12:35:00+00:00",
         "tz": "Europe/Madrid", "end_tz": "Europe/London", "detail": "Localizador QX4T7P, terminal 4S"},
        {**leg, "id": "hermes:segment:2", "uri": "hoard://hermes/segment/2", "title": "Vuelo JL44 LHR → HND", "start": "2026-12-23T19:00:00+00:00", "end": "2026-12-24T17:55:00+09:00",
         "tz": "Europe/London", "end_tz": "Asia/Tokyo", "detail": "Asiento 41K"},
        {"id": "hermes:stay:3", "uri": "hoard://hermes/segment/3", "title": "Hotel Sakura, Ueno", "start": "2026-12-24", "end": "2027-01-02", "kind": "stay", "place": "Ueno 3-14, Tokio", "detail": "Entrada desde las 15:00",
         "fixed": {"es": "Es una reserva", "en": "It is a booking"}},
        {"id": "hermes:segment:4", "uri": "hoard://hermes/segment/4", "title": "Museo Ghibli", "start": "2026-12-27T10:00:00+09:00", "end": "2026-12-27T12:00:00+09:00", "kind": "appointment", "tz": "Asia/Tokyo", "place": "Mitaka"},
        {**leg, "id": "hermes:segment:5", "uri": "hoard://hermes/segment/5", "title": "Vuelo JL41 HND → LHR", "start": "2027-01-02T09:40:00+09:00", "end": "2027-01-02T14:10:00+00:00", "tz": "Asia/Tokyo", "end_tz": "Europe/London"},
        {**leg, "id": "hermes:segment:6", "uri": "hoard://hermes/segment/6", "title": "Vuelo IB3177 LHR → MAD", "start": "2027-01-02T19:20:00+00:00", "end": "2027-01-02T22:45:00+01:00", "tz": "Europe/London", "end_tz": "Europe/Madrid"},
        {"id": "hermes:delivery:8", "uri": "hoard://hermes/shipment/8", "title": "Bobinas de PLA mate", "start": "2026-12-22", "kind": "delivery", "detail": "Correos Express, en reparto", "priority": "high",
         "fixed": {"es": "La fecha la dice el transportista", "en": "The carrier says the date"}},
        {"id": "hermes:deadline:9", "uri": "hoard://hermes/shipment/9", "title": "Recoger: libro de mapas", "start": "2026-12-24", "kind": "deadline", "priority": "high", "place": "Oficina de Correos de Lavapiés",
         "can": ["done"], "fixed": {"es": "Después lo devuelven", "en": "After that it goes back"}},
    ]


def other_rows() -> dict[str, list[dict[str, Any]]]:
    dinners = ("Lentejas estofadas", "Crema de calabaza", "Tortilla de patatas", "Salmón al horno", "Pasta con pesto", "Pizza casera", "Sopa de cebolla")
    return {
        "homehoard": [{"id": "homehoard:maintenance:caldera", "uri": "hoard://homehoard/task/caldera", "title": "Revisar la caldera", "start": "2027-01-11", "kind": "maintenance", "can": DAY, "dedupe_key": "homehoard:caldera", "minutes": 90},
                      {"id": "homehoard:maintenance:filtro", "uri": "hoard://homehoard/task/filtro", "title": "Cambiar el filtro de la campana", "start": "2026-12-27", "kind": "maintenance", "can": DAY}],
        "cookhoard": [{"id": f"cookhoard:meal:{d}", "uri": f"hoard://cookhoard/menu/{d}", "title": dinners[d.weekday()], "start": f"{d}T21:00:00+01:00", "end": f"{d}T21:45:00+01:00", "kind": "meal", "busy": False, "can": ["move", "remove"]}
                      for d in _days("2026-12-14", "2026-12-22", 1)],
        "gamerhoard": [{"id": "gamerhoard:play:1", "uri": "hoard://gamerhoard/plan/1", "title": "Partida de rol con Hugo e Irene", "start": "2027-01-09T17:00:00+01:00", "end": "2027-01-09T21:00:00+01:00", "kind": "play", "can": MOVE},
                       {"id": "gamerhoard:release:2", "uri": "hoard://gamerhoard/game/2", "title": "Sale Hollow Lantern 2", "start": "2027-02-18", "kind": "release"}],
        "vulcan": [{"id": "vulcan:print:77", "uri": "hoard://vulcan/print/77", "title": "Imprimiendo: maqueta de la torre", "start": "2026-12-22T07:40:00+01:00", "end": "2026-12-22T16:10:00+01:00", "kind": "print", "busy": False}],
        "ledger": [{"id": f"ledger:charge:{i}", "uri": f"hoard://ledger/subscription/{i}", "title": t, "start": f"{y}-{m:02d}-{d:02d}", "kind": "renewal", "priority": "low", "detail": amount}
                   for i, (t, d, amount) in enumerate((("Hosting del portfolio", 9, "11,99 €"), ("Teléfono", 28, "23,00 €"))) for y, m in [(2026, 12), *[(2027, m) for m in range(1, 13)]]],
        "jobhunter": [{"id": "jobhunter:interview:9", "uri": "hoard://jobhunter/job/9", "title": "Entrevista · Diseñadora, Taller Norte", "start": "2027-01-12T10:00:00+01:00", "kind": "appointment",
                       "can": ["move", "done"], "details": {"key": "interview", "original": {"uri": "hoard://jobhunter/job/9", "revision": "2"}}}],
    }


OFFICE = """BEGIN:VCALENDAR
PRODID:-//Example Corp//Calendar 16.0//EN
X-WR-CALNAME:Oficina
BEGIN:VTIMEZONE
TZID:Sede central
BEGIN:STANDARD
DTSTART:16010101T030000
TZOFFSETFROM:+0200
TZOFFSETTO:+0100
RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=10
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:16010101T020000
TZOFFSETFROM:+0100
TZOFFSETTO:+0200
RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=3
END:DAYLIGHT
END:VTIMEZONE
BEGIN:VEVENT
UID:semanal@oficina
SUMMARY:Reunión de equipo
LOCATION:Sala 3
DTSTART;TZID=Sede central:20260907T093000
DTEND;TZID=Sede central:20260907T100000
RRULE:FREQ=WEEKLY;UNTIL=20270628T073000Z;BYDAY=MO
EXDATE;TZID=Sede central:20261207T093000
EXDATE;TZID=Sede central:20261228T093000
END:VEVENT
BEGIN:VEVENT
UID:semanal@oficina
RECURRENCE-ID;TZID=Sede central:20261221T093000
SUMMARY:Reunión de equipo
LOCATION:Sala 1
DTSTART;TZID=Sede central:20261222T120000
DTEND;TZID=Sede central:20261222T123000
END:VEVENT
BEGIN:VEVENT
UID:cliente@oficina
SUMMARY:Llamada con el cliente de Nueva York
DTSTART;TZID=Eastern Standard Time:20270311T100000
DTEND;TZID=Eastern Standard Time:20270311T110000
RRULE:FREQ=WEEKLY;COUNT=4
END:VEVENT
BEGIN:VEVENT
UID:cena@oficina
SUMMARY:Cena de empresa
DTSTART:20261222T200000Z
DTEND:20261222T230000Z
END:VEVENT
BEGIN:VEVENT
UID:puente@oficina
SUMMARY:Oficina cerrada
DTSTART;VALUE=DATE:20261224
DTEND;VALUE=DATE:20261227
END:VEVENT
END:VCALENDAR
"""

OWN = [
    {"title": "Yoga", "start": "2026-09-08T19:00:00", "end": "2026-09-08T20:00:00", "rule": "FREQ=WEEKLY;BYDAY=TU;UNTIL=20270630", "place": "Centro Sur",
     "exdates": ["2026-12-29T19:00:00", "2027-01-05T19:00:00"]},
    {"title": "Dentista", "start": "2026-12-22T17:30:00", "end": "2026-12-22T18:15:00", "place": "Clínica Prado", "alarms": [60]},
    {"title": "Comida con Tomás", "start": "2026-12-22T14:00:00", "end": "2026-12-22T15:30:00", "person": "Tomás", "place": "Casa Lucio"},
    {"title": "Cumpleaños de Tomás", "start": "2026-12-23", "all_day": True},
    {"title": "Llamada con la traductora", "start": "2027-01-07T18:00:00", "end": "2027-01-07T19:00:00", "tz": "America/New_York"},
    {"title": "Terminar el guion del corto", "start": "2027-01-10", "all_day": True, "kind": "task", "minutes": 300},
]

KAFKA_ADDS = [{"kind": "deadline", "label": {"es": "Plazo en Kafka", "en": "Deadline in Kafka"}, "limit": True,
               "words": ["pagar", "renovar", "presentar", "recurrir", "multa", "seguro", "impuestos?", "ibi", "itv", "dni", "pay", "renew", "tax(?:es)?"]}]
PEOPLE_ADDS = [{"kind": "followup", "label": {"es": "Recordatorio en People", "en": "Reminder in People"}, "words": ["llamar a", "escribir a", "felicitar", "call", "text"]}]


def build(tmp: Path, *, jobs: bool = False, port: int = 0) -> tuple[Hub, dict[str, YearApp]]:
    others = other_rows()
    apps = {"kafka": YearApp("kafka", "Kafka's Hoard", kafka_rows(), adds=KAFKA_ADDS), "people": YearApp("people", "People's Hoard", people_rows(), adds=PEOPLE_ADDS),
            "hermes": YearApp("hermes", "Hermes's Hoard", trip_rows()), "homehoard": YearApp("homehoard", "Home Hoard", others["homehoard"]),
            "cookhoard": YearApp("cookhoard", "Cook Hoard", others["cookhoard"]), "gamerhoard": YearApp("gamerhoard", "Gamer Hoard", others["gamerhoard"]),
            "vulcan": YearApp("vulcan", "Vulcan's Hoard", others["vulcan"]), "ledger": YearApp("ledger", "Ledger's Hoard", others["ledger"]),
            "jobhunter": YearApp("jobhunter", "JobHunter's Hoard", others["jobhunter"])}

    def mirror(app: YearApp, row: dict[str, Any]) -> None:          # what the date's owner and its copies tell each other
        if row["id"] == "homehoard:maintenance:caldera":
            apps["kafka"].row("kafka:deadline:5")["start"] = row["start"]
    apps["homehoard"].says = mirror
    root = tmp / "apps"
    for app in apps.values():
        family = {"agenda": True, **({"agenda_add": app.adds} if app.adds else {})}
        folder = write_manifest(root / f"{app.app_id}-folder", app.app_id, app.port, extra={"x-family": family, "name": app.name})
        (folder / "data").mkdir(exist_ok=True)
        (folder / "data" / "mcp-token").write_text(app.token, encoding="utf-8")
    cfg = HubConfig(port=port or free_port(), data_dir=str(tmp / "data"), roots=[str(root)], icon_dirs=[], faustus_urls=["http://127.0.0.1:9"], jobs_enabled=jobs, language="es")
    return Hub(cfg), apps


def settle(hub: Hub, clock: Any) -> None:
    """The Hub at the time of the story, with Vera's own appointments and the calendar of her office."""
    today = hub.facet("today")
    today.clock = today.book.clock = clock
    today.set_home_zone("Europe/Madrid")
    for event in OWN:
        today.book.create(event)
    today.book.import_calendar(text=OFFICE)
