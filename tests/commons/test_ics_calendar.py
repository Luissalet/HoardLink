"""Whole calendars: zones, days taken out, moved ones, and files other programs write."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from hoard_link import ics

OUTLOOK = """BEGIN:VCALENDAR\r
PRODID:-//Example Corp//Calendar 16.0//EN\r
METHOD:PUBLISH\r
X-WR-CALNAME:Trabajo\r
BEGIN:VTIMEZONE\r
TZID:Hora de la oficina\r
BEGIN:STANDARD\r
DTSTART:16010101T030000\r
TZOFFSETFROM:+0200\r
TZOFFSETTO:+0100\r
RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=10\r
END:STANDARD\r
BEGIN:DAYLIGHT\r
DTSTART:16010101T020000\r
TZOFFSETFROM:+0100\r
TZOFFSETTO:+0200\r
RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=3\r
END:DAYLIGHT\r
END:VTIMEZONE\r
BEGIN:VEVENT\r
UID:semanal\r
SUMMARY:Reunión semanal\\, planta 3\r
DTSTART;TZID=Hora de la oficina:20261005T093000\r
DTEND;TZID=Hora de la oficina:20261005T100000\r
RRULE:FREQ=WEEKLY;UNTIL=20270329T073000Z;BYDAY=MO\r
EXDATE;TZID=Hora de la oficina:20261207T093000,20261228T093000\r
SEQUENCE:3\r
BEGIN:VALARM\r
TRIGGER:-PT15M\r
ACTION:DISPLAY\r
END:VALARM\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:semanal\r
RECURRENCE-ID;TZID=Hora de la oficina:20261221T093000\r
SUMMARY:Reunión semanal (cambiada)\r
DTSTART;TZID=Romance Standard Time:20261222T120000\r
DURATION:PT45M\r
END:VEVENT\r
END:VCALENDAR\r
"""


def test_a_file_from_another_program():
    cal = ics.parse_calendar(OUTLOOK)
    assert (cal["name"], len(cal["events"])) == ("Trabajo", 2)
    weekly, moved = cal["events"]
    assert weekly["tzid"] == "Hora de la oficina" and weekly["exdates"] == ["2026-12-07T09:30:00", "2026-12-28T09:30:00"]
    assert weekly["summary"] == "Reunión semanal, planta 3" and weekly["alarms"] == [15] and weekly["sequence"] == 3
    office = cal["zones"]["Hora de la oficina"]
    assert datetime(2027, 1, 4, 9, 30, tzinfo=office).utcoffset().total_seconds() == 3600
    assert datetime(2026, 10, 5, 9, 30, tzinfo=office).utcoffset().total_seconds() == 7200
    assert (moved["recurrence_id"], moved["start"], moved["end"], moved["tzid"]) == (
        "2026-12-21T09:30:00", "2026-12-22T12:00:00", "2026-12-22T12:45:00", "Europe/Paris")


def test_what_we_write_is_read_by_others():
    icalendar = pytest.importorskip("icalendar")
    text = ics.build_ics([
        {"uid": "vuelo", "title": "Vuelo MAD → NRT", "start": "2026-12-23T11:05:00", "end": "2026-12-24T08:40:00", "tz": "Europe/Madrid", "end_tz": "Asia/Tokyo"},
        {"uid": "yoga", "title": "Yoga", "start": "2026-09-01T19:00:00", "end": "2026-09-01T20:00:00", "tz": "Europe/Madrid", "rrule": "FREQ=WEEKLY;BYDAY=TU",
         "exdates": ["2026-12-22T19:00:00"], "alarms": [30], "sequence": 2, "modified": "2026-12-20T10:00:00Z"},
        {"uid": "yoga", "title": "Yoga (otra hora)", "start": "2026-12-30T18:00:00", "tz": "Europe/Madrid", "recurrence_id": "2026-12-29T19:00:00"},
        {"uid": "itv", "title": "ITV", "start": "2027-01-14", "exdates": []},
    ], name="Mi agenda", now="2026-12-22T00:00:00Z", zones=True, refresh_minutes=60)
    cal = icalendar.Calendar.from_ical(text)
    events = {(str(e["UID"]), "RECURRENCE-ID" in e): e for e in cal.walk("VEVENT")}
    flight = events[("vuelo@hoard", False)]
    assert (flight["DTEND"].dt - flight["DTSTART"].dt).total_seconds() == (13 * 60 + 35) * 60        # the clock of Tokyo, eight hours ahead
    assert {str(z["TZID"]) for z in cal.walk("VTIMEZONE")} == {"Europe/Madrid", "Asia/Tokyo"}
    assert "EXDATE;TZID=Europe/Madrid:20261222T190000" in text and "RECURRENCE-ID;TZID=Europe/Madrid:20261229T190000" in text
    assert "REFRESH-INTERVAL;VALUE=DURATION:PT60M" in text and "LAST-MODIFIED:20261220T100000Z" in text
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))


def test_there_and_back():
    events = [{"uid": "a@x", "title": "Clase", "start": "2026-10-20T18:00:00", "end": "2026-10-20T19:30:00", "tz": "Europe/Madrid", "rrule": "FREQ=WEEKLY;BYDAY=TU",
               "exdates": ["2026-11-03T18:00:00"], "location": "Aula 2", "transp": "opaque"}]
    back = ics.parse_calendar(ics.build_ics(events, name="X", tz="Europe/Madrid", zones=True))
    e = back["events"][0]
    assert (e["uid"], e["start"], e["end"], e["tzid"], e["rrule"], e["exdates"], e["location"]) == (
        "a@x", "2026-10-20T18:00:00", "2026-10-20T19:30:00", "Europe/Madrid", "FREQ=WEEKLY;BYDAY=TU", ["2026-11-03T18:00:00"], "Aula 2")
    assert back["tz"] == "Europe/Madrid"


def test_broken_files_do_not_raise():
    for text in ("", "hola", "BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:sin fecha\nEND:VEVENT", OUTLOOK[:700], OUTLOOK.replace("\r\n", "\n")):
        assert isinstance(ics.parse_calendar(text)["events"], list)
    assert datetime.now(timezone.utc)
