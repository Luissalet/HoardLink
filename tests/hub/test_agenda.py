"""The calendar of the family over a year of an invented person (``_agenda_year.py``)."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta

import pytest

from hoard_link import ics
from hoard_link.hub.agenda import Clock
from hoard_link.hub.agenda_merge import merge
from hoard_link.hub.agenda_store import AgendaError, AgendaStore
from hoard_link.hub.server import make_server

from . import _agenda_year as year


@pytest.fixture(scope="module")
def _world(tmp_path_factory):
    hub, apps = year.build(tmp_path_factory.mktemp("year"))
    yield hub, apps
    hub.close()
    for app in apps.values():
        app.close()


@pytest.fixture
def vera(_world, monkeypatch):
    """Each test starts from the same year."""
    hub, apps = _world
    now = {"at": year.NOW.timestamp()}
    others = {**year.other_rows(), "kafka": year.kafka_rows(), "people": year.people_rows(), "hermes": year.trip_rows()}
    for app_id, app in apps.items():
        app.rows, app.asked = others[app_id], []
        if app.server is None:
            app.open()
    today = hub.facet("today")
    for table in ("events", "calendars", "feeds", "lasts", "apart", "answers", "undo", "told", "settings"):
        try:
            today.book.db.execute(f"DELETE FROM {table}")
        except Exception:  # noqa: BLE001 - settings only exists once something was set
            pass
    today.forget()
    today._unsupported.clear()
    today._listeners = None
    year.settle(hub, lambda: now["at"])
    ns = type("Vera", (), {})()
    ns.hub, ns.apps, ns.now, ns.today, ns.agenda, ns.book = hub, apps, now, today, hub.facet("agenda"), today.book
    ns.at = lambda text: now.update(at=datetime.fromisoformat(text).timestamp()) or today.forget()
    ns.view = lambda a, b, **kw: hub.facet("agenda").view(date.fromisoformat(a), date.fromisoformat(b), **kw)
    return ns


def by_title(view, words):
    found = [i for i in view["items"] if words in i["title"]]
    assert found, f"{words!r} is not in {[i['title'] for i in view['items']]}"
    return found[0]


def titles(view, day=None):
    return [i["title"] for i in view["items"] if day is None or i["wall"]["start"][:10] == day]


# ---- everything in one place, once -------------------------------------------------------------------------------------

def test_an_app_that_runs_on_a_spark_is_asked_there(vera, monkeypatch):
    from dataclasses import replace
    far, alive = vera.hub.get("hermes"), vera.today._alive
    here = far.url
    monkeypatch.setattr(vera.hub, "reachable", lambda app: replace(app, url=here) if app.id == "hermes" else app)
    monkeypatch.setattr(vera.today, "_alive", lambda app: app.id != "hermes" and alive(app))                 # nobody listens for it on this PC
    view = vera.view("2026-12-01", "2027-12-01")
    source = next(s for s in view["sources"] if s["id"] == "hermes")
    assert source["items"] and not source.get("saved_at")


def test_today_brings_every_source(vera):
    view = vera.view("2026-12-22", "2026-12-22")
    assert set(titles(view)) == {"Hablar con Nora", "Bobinas de PLA mate", "Imprimiendo: maqueta de la torre", "Reunión de equipo", "Comida con Tomás", "Dentista", "Yoga",
                                 "Lentejas estofadas" if date(2026, 12, 22).weekday() == 0 else "Crema de calabaza", "Cena de empresa"}
    assert {s["id"] for s in view["sources"]} >= {"hub", "kafka", "people", "hermes", "cookhoard", "vulcan"} and any(s["kind"] == "calendar" and s["name"] == "Oficina" for s in view["sources"])
    assert view["errors"] == [] and view["home"] == "Europe/Madrid" and view["now"] == "2026-12-22T09:00"


def test_the_same_thing_from_two_apps_is_one_line_with_both(vera):
    january = vera.view("2027-01-09", "2027-01-15")
    boiler = [i for i in january["items"] if "caldera" in i["title"]]
    assert len(boiler) == 1 and {s["app"] for s in boiler[0]["sources"]} == {"kafka", "homehoard"} and boiler[0]["minutes"] == 90
    interview = [i for i in january["items"] if "Entrevista" in i["title"]]
    assert len(interview) == 1 and interview[0]["app"] == "jobhunter" and {s["app"] for s in interview[0]["sources"]} == {"jobhunter", "people"}
    assert interview[0]["wall"] == {"start": "2027-01-12T10:00", "end": "2027-01-12T11:00"}            # the end only People knew
    born = [i for i in vera.view("2026-12-23", "2026-12-23")["items"] if "Tomás" in i["title"]]
    assert len(born) == 1 and born[0]["kind"] == "birthday" and any(s.get("sure") is False for s in born[0]["sources"])


def test_two_things_the_person_says_are_two(vera):
    ids = [s["id"] for s in by_title(vera.view("2026-12-23", "2026-12-23"), "Tomás")["sources"]]
    vera.book.set_apart(*[i.split("@")[0] for i in ids])
    assert len([i for i in vera.view("2026-12-23", "2026-12-23")["items"] if "Tomás" in i["title"]]) == 2


def test_words_alone_only_join_what_is_plainly_the_same():
    def item(app, title, start, kind="appointment", **kw):
        return {"id": f"{app}:x:{title}", "app": app, "title": title, "start": start, "all_day": len(start) == 10, "kind": kind, **kw}

    def count(*items):
        return len(merge(items))
    five, six = "2027-01-12T17:00:00+01:00", "2027-01-12T18:00:00+01:00"
    assert count(item("people", "Dentista", five), item("cal:1", "Cita: dentista", five)) == 1
    assert count(item("people", "Dentista", five), item("cal:1", "Dentista", six)) == 2
    assert count(item("people", "Dentista", five), item("cal:1", "Dentista", "2027-01-12T16:00:00+00:00")) == 1        # the same instant said in London
    assert count(item("people", "Llamar a Ana", "2027-01-12"), item("kafka", "Pagar a Ana el curso", "2027-01-12", "deadline")) == 2
    assert count(item("hermes", "Vuelo IB3166 MAD → LHR", five, "travel"), item("cal:1", "Flight to London (IB 3166)", "2027-01-12")) == 1
    assert count(item("hermes", "Vuelo IB3166 MAD → LHR", five, "travel"), item("hermes", "Vuelo IB3168 MAD → LHR", five, "travel")) == 2
    assert count(item("kafka", "Renovar DNI", "2027-01-12", "renewal"), item("kafka", "Renovar DNI", "2027-01-12", "renewal", id="kafka:x:2")) == 2     # one app, two rows: two
    assert count(item("kafka", "Seguro", "2027-01-12", "renewal"), item("gamerhoard", "Seguro", "2027-01-12", "release")) == 2


def test_the_deadlines_of_one_trip_are_all_there():
    """They name the trip they come from, and that is not a reason to show one of them for the four."""
    trip = "hoard://hermes/trip/7"

    def due(title, day, **kw):
        return {"id": f"kafka:deadline:{title}", "app": "kafka", "title": title, "start": day, "all_day": True, "kind": "deadline", "dedupe_key": trip, **kw}
    kafka = [due("Pagar el hotel", "2027-02-20"), due("Renovar el DNI", "2027-02-20"), due("Sacar la tarjeta de embarque", "2027-03-25"), due("Viaje a Bolonia", "2027-03-20")]
    hermes = {"id": "hermes:trip:7", "app": "hermes", "title": "Viaje a Bolonia", "start": "2027-03-26", "end": "2027-03-29", "all_day": True, "kind": "trip", "dedupe_key": trip, "uri": trip}
    lines = merge([*kafka, hermes])
    assert sorted(i["title"] for i in lines) == ["Pagar el hotel", "Renovar el DNI", "Sacar la tarjeta de embarque", "Viaje a Bolonia"]
    moved = next(i for i in lines if i["title"] == "Viaje a Bolonia")
    assert moved["start"] == "2027-03-26" and [s["app"] for s in moved["sources"]] == ["hermes", "kafka"]         # its copy kept the old day
    assert len(merge([hermes, *kafka])) == len(merge([*reversed(kafka), hermes])) == 4                            # whoever answers first
    assert len(merge([*kafka, {**kafka[0], "id": "kafka:deadline:again"}])) == 4                                 # the same row twice is one
    meeting = "hoard://people/interaction/3"
    two = [due("Mandar el presupuesto", "2027-01-08", dedupe_key=meeting), due("Reservar sala", "2027-01-08", dedupe_key=meeting)]
    follow = {**two[0], "id": "people:followup:1", "app": "people", "title": "Mandar el presupuesto a Nuria", "kind": "followup"}
    assert sorted(len(i["sources"]) for i in merge([*two, follow])) == [1, 2]


# ---- hours, zones and repetitions --------------------------------------------------------------------------------------------

def test_the_trip_is_read_on_its_own_clock(vera):
    view = vera.view("2026-12-21", "2027-01-04")
    assert [(z["from"], z["to"], z["tz"]) for z in view["zones"]] == [("2026-12-24", "2027-01-02", "Asia/Tokyo")]
    assert by_title(view, "Ghibli")["wall"] == {"start": "2026-12-27T10:00", "end": "2026-12-27T12:00"}
    # as on a ticket: each hour is the one on the wall of its airport
    legs = [(i["wall"]["start"], i["wall"]["end"], i["lasts"]) for i in view["items"] if i["kind"] == "travel"]
    assert legs == [("2026-12-23T11:05", "2026-12-23T12:35", 150), ("2026-12-23T19:00", "2026-12-24T17:55", 835), ("2027-01-02T09:40", "2027-01-02T14:10", 810),
                    ("2027-01-02T19:20", "2027-01-02T22:45", 145)]
    assert view["today"] == "2026-12-22" and not any("clash" in i for i in view["items"] if i["kind"] == "travel")
    home = vera.view("2026-12-21", "2027-01-04", clock="home")
    assert by_title(home, "Ghibli")["wall"]["start"] == "2026-12-27T02:00" and by_title(home, "Ghibli")["wall"]["start_there"] == "2026-12-27T10:00" and home["zones"] == []


def test_a_clock_without_journeys_lasts_what_the_trip_lasts():
    dial = Clock.of([{"kind": "trip", "all_day": True, "start": "2027-07-01", "end": "2027-07-05", "tz": "America/New_York", "title": "Nueva York"}], "Europe/Madrid")
    assert dial.days(date(2027, 6, 28), date(2027, 7, 10)) == [{"from": "2027-07-01", "to": "2027-07-05", "tz": "America/New_York", "place": "Nueva York", "ahead": -360}]


def test_one_journey_kept_as_several_trips_stays_on_the_clock_of_the_place():
    fly = {"kind": "travel", "all_day": False}
    legs = [{**fly, "start": "2026-12-23T19:00:00+00:00", "end": "2026-12-24T17:55:00+09:00", "tz": "Europe/London", "end_tz": "Asia/Tokyo"},
            {**fly, "start": "2027-01-02T09:40:00+09:00", "end": "2027-01-02T14:10:00+00:00", "tz": "Asia/Tokyo", "end_tz": "Europe/London"},
            {**fly, "start": "2027-01-02T19:20:00+00:00", "end": "2027-01-02T22:45:00+01:00", "tz": "Europe/London", "end_tz": "Europe/Madrid"}]
    trips = [{"kind": "trip", "all_day": True, "title": t, "start": a, "end": b, "tz": tz} for t, a, b, tz in (
        ("Londres", "2026-12-23", "2026-12-24", "Europe/London"), ("Tokio", "2026-12-24", "2026-12-31", "Asia/Tokyo"), ("Londres", "2027-01-02", "2027-01-02", "Europe/London"))]
    days = Clock.of(legs + trips, "Europe/Madrid").days(date(2026, 12, 22), date(2027, 1, 5))
    assert [(d["tz"], d["from"], d["to"]) for d in days if d["tz"] == "Asia/Tokyo"] == [("Asia/Tokyo", "2026-12-24", "2027-01-02")]
    assert Clock.of(legs + trips, "Europe/Madrid").at(datetime.fromisoformat("2027-01-03T10:00:00+01:00"))[0] == "Europe/Madrid"
    gone = Clock.of(legs[:1] + trips[:1], "Europe/Madrid")                          # no way back is known: it ends with its trip
    assert gone.at(datetime.fromisoformat("2026-12-28T10:00:00+01:00"))[0] == "Europe/Madrid"


def test_repetitions_keep_their_hour_and_their_exceptions(vera):
    yoga = [i["wall"]["start"] for i in vera.view("2026-12-01", "2027-07-31")["items"] if i["title"] == "Yoga"]
    assert yoga[:4] == ["2026-12-01T19:00", "2026-12-08T19:00", "2026-12-15T19:00", "2026-12-22T19:00"] and "2026-12-29T19:00" not in yoga
    assert yoga[-1] == "2027-06-29T19:00" and all(y.endswith("T19:00") for y in yoga)                 # through both changes of the clocks
    team = [i for i in vera.view("2026-12-01", "2027-07-31", clock="home")["items"] if i["title"] == "Reunión de equipo"]
    starts = [i["wall"]["start"] for i in team]
    assert "2026-12-07T09:30" not in starts and "2026-12-28T09:30" not in starts and "2026-12-21T09:30" not in starts
    moved = next(i for i in team if i["wall"]["start"] == "2026-12-22T12:00")
    assert moved["place"] == "Sala 1" and starts[-1] == "2027-06-28T09:30" and {s[11:] for s in starts} == {"09:30", "12:00"}


def test_the_weeks_when_only_one_side_changed_its_clocks(vera):
    calls = [i for i in vera.view("2027-03-01", "2027-04-30")["items"] if "Nueva York" in i["title"]]
    assert [i["wall"]["start"] for i in calls] == ["2027-03-11T16:00", "2027-03-18T15:00", "2027-03-25T15:00", "2027-04-01T16:00"]
    assert {i["wall"]["start_there"][11:] for i in calls} == {"10:00"}


def test_what_overlaps_is_seen(vera):
    vera.agenda.add({"text": "llamar al gestor hoy a las 17:45"})
    vera.agenda.add({"title": "Repasar contrato", "start": "2026-12-22T18:00", "minutes": 30, "where": "calendar"})
    view = vera.view("2026-12-22", "2026-12-22")
    dentist, contract = by_title(view, "Dentista"), by_title(view, "contrato")
    assert contract["id"] in dentist["clash"] and dentist["id"] in contract["clash"] and "clash" not in by_title(view, "Yoga")
    assert "clash" not in by_title(view, "Imprimiendo")                                              # the printer does not need her


# ---- a stopped app ------------------------------------------------------------------------------------------------------------

def test_a_stopped_app_still_shows_what_it_had(vera):
    assert vera.today.keep_answers() >= 8
    vera.apps["kafka"].close()
    vera.today.forget()
    vera.today._listeners = None
    view = vera.view("2026-12-26", "2026-12-30")
    insurance = by_title(view, "seguro del coche")
    assert insurance["saved_at"] and next(s for s in view["sources"] if s["id"] == "kafka")["saved_at"] == year.NOW.timestamp()


# ---- changing things where they live ----------------------------------------------------------------------------------------------

def test_dragging_a_deadline_moves_it_in_its_app_and_undo_puts_it_back(vera):
    item = by_title(vera.view("2026-12-26", "2026-12-26"), "seguro")
    done = vera.agenda.change({"id": item["id"], "action": "move", "start": "2026-12-28"})
    assert done["apps"] == ["kafka"] and vera.apps["kafka"].row("kafka:deadline:2")["start"] == "2026-12-28"
    assert titles(vera.view("2026-12-26", "2026-12-26")).count("Renovar el seguro del coche") == 0
    vera.agenda.undo(done["undo"])
    assert vera.apps["kafka"].row("kafka:deadline:2")["start"] == "2026-12-26"
    with pytest.raises(AgendaError):
        vera.agenda.undo(done["undo"])                                                               # once


def test_a_copy_that_does_not_follow_is_told_too(vera):
    item = by_title(vera.view("2027-01-11", "2027-01-11"), "caldera")
    done = vera.agenda.change({"id": item["id"], "action": "move", "start": "2027-01-13"})
    assert vera.apps["homehoard"].row("homehoard:maintenance:caldera")["start"] == vera.apps["kafka"].row("kafka:deadline:5")["start"] == "2027-01-13"
    interview = by_title(vera.view("2027-01-12", "2027-01-12"), "Entrevista")
    done = vera.agenda.change({"id": interview["id"], "action": "move", "start": "2027-01-13T12:00"})
    assert done["apps"] == ["jobhunter", "people"]                                                    # JobHunter does not tell People here, so both are asked
    assert vera.apps["people"].row("people:reminder:31")["start"] == "2027-01-13T12:00:00+01:00" and vera.apps["people"].row("people:reminder:31")["end"] == "2027-01-13T13:00:00+01:00"
    vera.agenda.undo(done["undo"])
    assert vera.apps["people"].row("people:reminder:31")["start"] == vera.apps["jobhunter"].rows[0]["start"] == "2027-01-12T10:00:00+01:00"


def test_what_is_not_hers_to_move_says_who_sets_it(vera):
    for words, day, who in (("ITV", "2027-01-14", "La fecha la pone la ITV"), ("IB3166", "2026-12-23", "La hora la pone la aerolínea"), ("Oficina cerrada", "2026-12-24", "solo se lee")):
        item = by_title(vera.view(day, day), words)
        with pytest.raises(AgendaError) as wrong:
            vera.agenda.change({"id": item["id"], "action": "move", "start": "2027-02-01"})
        assert wrong.value.code == "fixed" and who in wrong.value.es
    with pytest.raises(AgendaError) as hour:                                                          # a day has no hour in Kafka
        vera.agenda.change({"id": "kafka:deadline:2", "action": "move", "start": "2026-12-28T10:00"})
    assert hour.value.code == "fixed" and vera.apps["kafka"].asked == []


def test_done_in_the_calendar_is_done_in_the_app(vera):
    done = vera.agenda.change({"id": "kafka:deadline:3", "action": "done"})
    assert not any(r["id"] == "kafka:deadline:3" for r in vera.apps["kafka"].rows) and vera.apps["kafka"].asked[-1]["action"] == "done" and done["undo"]


def test_an_app_that_is_down_and_does_not_start_changes_nothing(vera):
    vera.view("2026-12-26", "2026-12-26")
    vera.apps["kafka"].close()
    vera.today._listeners = None
    with pytest.raises(AgendaError) as down:
        vera.agenda.change({"id": "kafka:deadline:2", "action": "move", "start": "2026-12-28"})
    assert down.value.code == "unavailable" and "no se ha cambiado nada" in down.value.es


# ---- series --------------------------------------------------------------------------------------------------------------------------------

def yoga_on(vera, a, b):
    return [(i["wall"]["start"], i["id"]) for i in vera.view(a, b, clock="home")["items"] if i["title"] == "Yoga"]


def test_moving_one_class_the_next_ones_or_all(vera):
    before = yoga_on(vera, "2027-01-01", "2027-02-28")
    third = next(i for s, i in before if s.startswith("2027-01-19"))
    one = vera.agenda.change({"id": third, "action": "move", "start": "2027-01-20T20:00"})
    now = [s for s, _ in yoga_on(vera, "2027-01-01", "2027-02-28")]
    assert "2027-01-20T20:00" in now and "2027-01-19T19:00" not in now and "2027-01-26T19:00" in now
    vera.agenda.undo(one["undo"])
    assert yoga_on(vera, "2027-01-01", "2027-02-28") == before
    after = vera.agenda.change({"id": third, "action": "move", "start": "2027-01-20T20:00", "scope": "after"})
    assert [s for s, _ in yoga_on(vera, "2027-01-01", "2027-02-10")] == ["2027-01-12T19:00", "2027-01-20T20:00", "2027-01-27T20:00", "2027-02-03T20:00", "2027-02-10T20:00"]
    vera.agenda.undo(after["undo"])
    assert yoga_on(vera, "2027-01-01", "2027-02-28") == before
    every = vera.agenda.change({"id": third, "action": "move", "start": "2027-01-19T18:00", "scope": "all"})
    assert {s[11:] for s, _ in yoga_on(vera, "2026-09-01", "2027-06-30")} == {"18:00"}
    assert "2026-12-29T18:00" not in [s for s, _ in yoga_on(vera, "2026-12-01", "2027-01-31")]             # the days off stay off
    vera.agenda.undo(every["undo"])
    assert yoga_on(vera, "2027-01-01", "2027-02-28") == before


def test_removing_one_the_rest_or_all(vera):
    target = next(i for s, i in yoga_on(vera, "2027-01-01", "2027-02-28") if s.startswith("2027-01-19"))
    for scope, left in (("one", ["2027-01-12T19:00", "2027-01-26T19:00"]), ("after", ["2027-01-12T19:00"]), ("all", [])):
        done = vera.agenda.change({"id": target, "action": "remove", "scope": scope})
        assert [s for s, _ in yoga_on(vera, "2027-01-10", "2027-01-28")] == left
        vera.agenda.undo(done["undo"])
    assert len(yoga_on(vera, "2027-01-10", "2027-01-28")) == 3


def test_a_counted_series_keeps_its_count_when_it_is_split(vera, tmp_path):
    made = vera.agenda.add({"text": "natación cada lunes a las 8 de la mañana 6 veces"})
    starts = lambda: [i["wall"]["start"][:10] for i in vera.view("2026-12-22", "2027-03-31", clock="home")["items"] if i["title"] == "Natación"]          # noqa: E731
    assert len(starts()) == 6 and made["start"] == "2026-12-28T08:00:00"
    third = [i["id"] for i in vera.view("2026-12-22", "2027-03-31", clock="home")["items"] if i["title"] == "Natación"][2]
    vera.agenda.change({"id": third, "action": "move", "start": "2027-01-12T08:00", "scope": "after"})
    assert starts() == ["2026-12-28", "2027-01-04", "2027-01-12", "2027-01-19", "2027-01-26", "2027-02-02"]


def test_an_appointment_on_another_clock_stays_on_it(vera):
    item = by_title(vera.view("2027-01-08", "2027-01-08"), "traductora")                               # 18:00 there is midnight here
    assert item["wall"]["start"] == "2027-01-08T00:00" and item["wall"]["start_there"] == "2027-01-07T18:00"
    vera.agenda.change({"id": item["id"], "action": "move", "start": "2027-01-08T17:00", "end": "2027-01-08T18:00"})
    event = vera.book.event(item["id"].split(":")[2])
    assert (event["start"], event["end"], event["tz"]) == ("2027-01-08T11:00:00", "2027-01-08T12:00:00", "America/New_York")


# ---- writing ----------------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,where,start,title", [
    ("dentista el jueves a las 5", "calendar", "2026-12-24T17:00:00", "Dentista"),
    ("pagar el IBI antes del 5 de marzo", "kafka:deadline", "2027-03-05", "Pagar el IBI"),
    ("llamar a Irene mañana", "people:followup", "2026-12-23", "Llamar a Irene"),
    ("entregar la memoria para el 15 de enero", "kafka:deadline", "2027-01-15", "Entregar la memoria"),
    ("yoga los sábados de 10 a 11", "calendar", "2026-12-26T10:00:00", "Yoga"),
    ("call mum tomorrow at 6pm", "people:followup", "2026-12-23T18:00:00", "Call mum")])
def test_a_phrase_goes_where_it_belongs(vera, text, where, start, title):
    read = vera.agenda.parse(text)
    assert (read["where"], read["start"], read["title"]) == (where, start, title)


def test_a_phrase_that_waited_counts_from_when_it_was_written(vera):
    vera.at("2026-12-26T10:00:00+01:00")
    written = datetime.fromisoformat("2026-12-22T21:00:00+01:00")
    made = vera.agenda.add({"text": "comprar adaptador mañana a las 9:30"}, said=written)
    assert made["start"] == "2026-12-23T09:30:00"
    assert vera.agenda.add({"text": "comprar adaptador mañana a las 9:30"})["start"] == "2026-12-27T09:30:00"


def test_a_phrase_with_place_guest_and_clash(vera):
    read = vera.agenda.parse("cena con Marta Gil en Casa Lucio hoy a las 9")
    assert (read["title"], read["place"], read["person"], read["start"]) == ("Cena con Marta Gil", "Casa Lucio", "Marta Gil", "2026-12-22T21:00:00")
    assert [c["title"] for c in read["clash"]] == ["Cena de empresa"]
    assert vera.agenda.parse("comprar pan")["start"] is None
    with pytest.raises(AgendaError) as missing:
        vera.agenda.add({"text": "comprar pan"})
    assert "cuándo" in missing.value.es


def test_what_is_written_appears_and_can_be_undone(vera):
    made = vera.agenda.add({"text": "pagar el IBI antes del 5 de marzo, 30 minutos"})
    assert made["app"] == "kafka" and by_title(vera.view("2027-03-05", "2027-03-05"), "IBI")["minutes"] == 30
    vera.agenda.undo(made["undo"])
    assert not any("IBI" in r["title"] for r in vera.apps["kafka"].rows)
    here = vera.agenda.add({"text": "dentista el jueves a las 5", "start": "2026-12-24T16:30"})          # the hour corrected by hand
    assert here["app"] == "hub" and by_title(vera.view("2026-12-24", "2026-12-24", clock="home"), "Dentista")["wall"]["start"] == "2026-12-24T16:30"


# ---- when? ------------------------------------------------------------------------------------------------------------------------------------------

def test_when_finds_room_before_the_date_and_reserves_it(vera):
    vera.agenda.save_settings({"hours": {"personal": [{"days": "weekdays", "start": "18:30", "end": "22:30"}, {"days": "weekends", "start": "10:00", "end": "22:30"}]}})
    vera.at("2027-01-04T09:00:00+01:00")
    ask = vera.agenda.when({"id": "kafka:deadline:6"})
    assert ask["asks"] == "minutes" and ask["due"] == "2027-01-09T00:00"
    found = vera.agenda.when({"id": "kafka:deadline:6", "minutes": 120})
    best = next(s for s in found["slots"] if s.get("best"))
    assert "2027-01-04T18:30" <= best["start"] < "2027-01-09"
    busy = [(i["wall"]["start"], i["wall"]["end"]) for i in vera.view("2027-01-04", "2027-01-08")["items"] if not i["all_day"] and i.get("busy", True) and i["wall"]["end"]]
    assert not any(a < s["end"] and b > s["start"] for s in found["slots"] for a, b in busy)
    placed = vera.agenda.place({"id": "kafka:deadline:6", "start": best["start"], "minutes": 120})
    block = by_title(vera.view(best["start"][:10], best["start"][:10]), "capítulo 12")
    assert block["kind"] == "block" and block["thing"] == "hoard://kafka/deadline/6" and block["wall"]["start"] == best["start"]
    assert vera.agenda.when({"id": "kafka:deadline:6"})["left"] == 0
    vera.agenda.change({"id": "kafka:deadline:6", "action": "done"})                                       # finished: its time is free again
    assert not any(i["kind"] == "block" for i in vera.view("2027-01-04", "2027-01-09")["items"])
    assert placed["undo"]


def test_what_does_not_fit_is_said_with_time_and_once(vera):
    sent = []
    vera.agenda.save_settings({"hours": {"personal": [{"days": "daily", "start": "20:00", "end": "21:00"}]}})
    vera.book.set_lasts("hoard://kafka/deadline/3", 600)                                                    # ten hours, and she is away
    late = vera.agenda.plan()["late"]
    assert [t["title"] for t in late] == ["Presentar la justificación de la beca"] and late[0]["short"] > 0 and late[0]["short"] + late[0]["free"] == 600
    notify = vera.hub.facet("notify")
    original = notify.send
    notify.send = lambda title, body="", **kw: sent.append((title, body, kw)) or {"ok": True}
    try:
        assert vera.agenda.warn() == 1 and vera.agenda.warn() == 0
    finally:
        notify.send = original
    assert sent[0][0] == "No cabe a tiempo: Presentar la justificación de la beca" and "faltan" in sent[0][1] and sent[0][2]["topic"] == "deadline"


# ---- on the phone -------------------------------------------------------------------------------------------------------------------------------------

def test_a_subscription_carries_the_trip_on_its_clocks(vera):
    icalendar = pytest.importorskip("icalendar")
    feed = vera.book.save_feed({"name": "Mi agenda"})
    cal = icalendar.Calendar.from_ical(vera.agenda.feed_text(feed))
    events = {str(e["SUMMARY"]): e for e in cal.walk("VEVENT")}
    flight = events["Vuelo JL44 LHR → HND"]
    assert flight["DTSTART"].params["TZID"] == "Europe/London" and flight["DTEND"].params["TZID"] == "Asia/Tokyo"
    assert flight["DTEND"].dt - flight["DTSTART"].dt == timedelta(hours=13, minutes=55) and str(flight["DTEND"].dt)[:16] == "2026-12-24 17:55"
    assert str(events["Museo Ghibli"]["DTSTART"].dt)[:16] == "2026-12-27 10:00" and events["Museo Ghibli"]["LOCATION"] == "Mitaka"
    assert str(events["Tokio"]["DTEND"].dt) == "2027-01-04" and events["Tokio"]["TRANSP"] == "TRANSPARENT"
    assert {str(z["TZID"]) for z in cal.walk("VTIMEZONE")} >= {"Europe/Madrid", "Europe/London", "Asia/Tokyo", "America/New_York"}
    assert "127.0.0.1" not in vera.agenda.feed_text(feed).decode() and len([e for e in cal.walk("VEVENT") if "caldera" in e["SUMMARY"]]) == 1


def test_a_subscription_carries_only_what_was_chosen(vera):
    trip = vera.book.save_feed({"name": "Viaje", "what": {"apps": ["hermes"], "not_kinds": ["delivery", "deadline"]}})
    names = {e["summary"] for e in ics.parse_calendar(vera.agenda.feed_text(trip).decode())["events"]}
    assert names == {"Tokio", "Hotel Sakura, Ueno", "Museo Ghibli", "Vuelo IB3166 MAD → LHR", "Vuelo JL44 LHR → HND", "Vuelo JL41 HND → LHR", "Vuelo IB3177 LHR → MAD"}
    shy = vera.book.save_feed({"name": "Para otros", "what": {"detail": "busy"}})
    text = vera.agenda.feed_text(shy).decode()
    assert "Ocupado" in text and "Dentista" not in text and "Clínica" not in text


def test_our_own_calendar_coming_back_is_not_shown_twice(vera):
    feed = vera.book.save_feed({"name": "Mi agenda"})
    before = len(vera.view("2026-12-22", "2027-01-31")["items"])
    vera.book.import_calendar(text=vera.agenda.feed_text(feed).decode(), name="De vuelta")
    assert len(vera.view("2026-12-22", "2027-01-31")["items"]) == before


def test_an_address_is_read_again_and_a_failure_keeps_what_there_was(vera):
    answers = [("BEGIN:VCALENDAR\r\nX-WR-CALNAME:Club\r\nBEGIN:VEVENT\r\nUID:a\r\nSUMMARY:Torneo\r\nDTSTART;VALUE=DATE:20270116\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n", "v1")]
    asked = []

    def fetch(url, **kw):
        asked.append((url, kw["etag"]))
        body, tag = answers[-1]
        out = type("R", (), dict(ok=body is not None and tag != kw["etag"], not_modified=tag == kw["etag"], truncated=False, status=200, body=(body or "").encode(), text=body, etag=tag,
                                 last_modified="", error="connection refused" if body is None else ""))
        return out
    store = vera.book
    store._fetch = fetch
    cal = store.import_calendar(url="webcal://club.example/cal.ics")
    assert (cal["name"], cal["url"], cal["events"]) == ("Club", "https://club.example/cal.ics", 1) and "Torneo" in titles(vera.view("2027-01-16", "2027-01-16"))
    assert store.refresh_calendars() == []                                                                # it is not its time yet
    assert len(asked) == 1 and store.refresh_calendars(force=True) == [] and asked[-1][1] == "v1"
    answers.append((None, "v2"))
    assert store.refresh_calendars(force=True) == [] and store.calendars()[-1]["error"] == "connection refused" and "Torneo" in titles(vera.view("2027-01-16", "2027-01-16"))
    answers.append((answers[0][0].replace("Torneo", "Torneo aplazado").replace("20270116", "20270117"), "v3"))
    assert store.refresh_calendars(force=True) == [cal["id"]] and "Torneo aplazado" in titles(vera.view("2027-01-17", "2027-01-17"))
    with pytest.raises(AgendaError):
        store.import_calendar(url="https://club.example/cal.ics")
    with pytest.raises(AgendaError):
        store.import_calendar(text="<html>no</html>")
    store._fetch = None


# ---- over HTTP -------------------------------------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def http(vera):
    server = make_server(vera.hub)
    threading.Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(path, body=None, token=vera.hub.token, headers=None):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {}), **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return r.status, json.loads(raw) if r.headers.get_content_type() == "application/json" else raw, r.headers
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            return exc.code, json.loads(raw) if raw[:1] == b"{" else raw, exc.headers
    yield call
    server.shutdown()
    server.server_close()


def test_the_page_and_the_phone(vera, http):
    status, view, _ = http("/api/agenda?from=2026-12-21&to=2026-12-27")
    assert status == 200 and view["from"] == "2026-12-21" and len(view["items"]) >= 20
    assert http("/api/agenda?from=2026-12-21", token="")[0] == 401
    assert http("/api/today/parse", {"text": "cine el viernes a las 8"})[1]["start"] == "2026-12-25T20:00:00"
    status, answer, _ = http("/api/agenda/change", {"id": "kafka:deadline:4", "action": "move", "start": "2027-01-20"})
    assert (status, answer["code"], answer["error"]["en"]) == (409, "fixed", "The inspection sets the date")
    status, feeds, _ = http("/api/agenda/feeds/save", {"name": "Móvil"})
    path = feeds["feeds"][0]["urls"]["here"].split("/", 3)[3]
    status, body, headers = http("/" + path, token="")                                                         # a phone only has the address
    assert status == 200 and body.startswith(b"BEGIN:VCALENDAR") and headers["Content-Type"].startswith("text/calendar")
    assert http("/" + path, token="", headers={"If-None-Match": headers["ETag"]})[0] == 304
    assert http("/calendar/" + "x" * 32 + ".ics", token="")[0] == 404
    assert http("/api/agenda/feeds/qr?id=" + feeds["feeds"][0]["id"])[1].startswith(b"<svg")
    app_token = vera.apps["kafka"].token
    assert http("/api/agenda/feeds/save", {"name": "otra"}, token=app_token)[0] == 403                            # an app does not open doors
    renewed = http("/api/agenda/feeds/renew", {"id": feeds["feeds"][0]["id"]})[1]
    assert http("/" + path, token="")[0] == 404 and renewed["feeds"][0]["urls"]["here"].split("/", 3)[3] != path


def test_the_way_of_the_phone(vera, monkeypatch):
    ran = []
    served = {"on": False}

    def run(args, timeout):
        ran.append(args)
        if args[:2] == ["status", "--json"]:
            return 0, json.dumps({"BackendState": "Running", "Self": {"DNSName": "pc.tailnet.ts.net."}})
        if args[:2] == ["serve", "--bg"]:
            served["on"] = True
        if args[-1] == "off":
            served["on"] = False
        port = (vera.today._cfg.get("ics") or {}).get("lan_port")
        return 0, json.dumps({"Web": {f"pc.tailnet.ts.net:{port}": {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{port}"}}}}} if served["on"] else {})
    from .conftest import free_port
    monkeypatch.setattr("hoard_link.hub.agenda.HOME_PORT", free_port())
    monkeypatch.setattr(vera.agenda, "_run", run)
    vera.today._lan_ip = lambda: "192.168.1.20"
    feed = vera.book.save_feed({"name": "Móvil"})
    assert vera.agenda.feeds()["feeds"][0]["phone"] is False
    opened = vera.agenda.reach({"open": True})
    row, port = opened["feeds"][0], opened["home_port"]
    assert opened["private"] == "ready" and row["phone"] and row["url"] == f"https://pc.tailnet.ts.net:{port}/calendar/{feed['token']}.ics"
    assert row["urls"]["home"] == f"http://192.168.1.20:{port}/calendar/{feed['token']}.ics"
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/calendar/{feed['token']}.ics", timeout=30) as r:
        assert r.read(15) == b"BEGIN:VCALENDAR"
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(f"http://127.0.0.1:{port}/api/agenda", timeout=30)                               # nothing else is behind that door
    closed = vera.agenda.reach({"open": False})
    assert closed["feeds"][0]["phone"] is False and served["on"] is False


# ---- the store on its own ----------------------------------------------------------------------------------------------------------------------------------------

def test_the_store_refuses_what_makes_no_sense(tmp_path):
    store = AgendaStore(str(tmp_path), clock=lambda: 0.0, home=lambda: "Europe/Madrid")
    for bad in ({"title": "", "start": "2027-01-01"}, {"title": "x"}, {"title": "x", "start": "2027-01-01T10:00", "end": "2027-01-01T09:00"},
                {"title": "x", "start": "2027-01-01", "tz": "Mordor"}, {"title": "x", "start": "2027-01-01", "rule": "FREQ=HOURLY"}):
        with pytest.raises(AgendaError):
            store.create(bad)
    event, _ = store.create({"title": "Instante", "start": "2027-07-01T08:00:00Z"})
    assert event["start"] == "2027-07-01T10:00:00"
    store.close()


def test_tools(vera):
    h = vera.agenda.handlers()
    dry = h["hub_agenda_add"]({"text": "dentista el jueves a las 5", "dry_run": True})
    assert dry["where"] == "calendar" and dry["places"] == ["calendar", "kafka:deadline", "people:followup"]
    made = h["hub_agenda_add"]({"text": "dentista el jueves a las 5"})
    assert vera.book.event(made["id"].split(":")[2])["by"] == "agent"
    assert h["hub_agenda_undo"]({"undo": made["undo"]})["ok"] and h["hub_agenda_undo"]({"undo": made["undo"]})["code"] == "gone"
    reserved = h["hub_agenda_when"]({"title": "Ordenar fotos", "minutes": 30, "due": "2026-12-23", "place": "best"})
    assert reserved["ok"] and reserved["slot"]["start"].startswith("2026-12-22T20:15")
    assert h["hub_agenda_when"]({})["late"] == [] and h["hub_calendars"]({})["calendars"][0]["name"] == "Oficina"
    assert h["hub_agenda_change"]({"id": "nada:1", "action": "done"})["code"] == "gone"
    json.dumps(vera.agenda.tools())


def test_an_hour_written_for_a_day_of_the_trip_is_read_there(vera):
    """On the evening of the stop in London nine is nine in London; in Tokyo, nine there; asked in the hours of home, it is home's."""
    hub = vera.hub
    facet = hub.facet("agenda")
    read = facet.parse("cena con Ana el miércoles a las 21:00")
    assert read["start"] == "2026-12-23T21:00:00" and read["clock"] == "Europe/London"
    for day, clock, instant in (("2026-12-23", "auto", "21:00:00+00:00"), ("2026-12-27", "auto", "21:00:00+09:00"), ("2026-12-27", "home", "21:00:00+01:00")):
        made = facet.add({"title": f"Cena {day} {clock}", "start": f"{day}T21:00", "clock": clock})
        found = facet._find(made["id"], day)
        assert datetime.fromisoformat(found["start"]) == datetime.fromisoformat(f"{day}T{instant}")
    view = facet.view(date(2026, 12, 23), date(2026, 12, 23))
    assert next(i for i in view["items"] if i["title"] == "Cena 2026-12-23 auto")["wall"]["start"] == "2026-12-23T21:00"
    assert next(z for z in facet.view(date(2026, 12, 26), date(2026, 12, 26))["zones"])["place"] == "Tokio"


def test_the_gaps_found_can_be_drawn_on_the_clock_of_the_trip(vera):
    hub = vera.hub
    facet = hub.facet("agenda")
    found = facet.when({"title": "Leer el contrato", "minutes": 60, "due": "2026-12-28", "limit": 40})
    away = [s for s in found["slots"] if s.get("wall")]
    for slot in away:
        assert datetime.fromisoformat(slot["wall"]["start"]) - datetime.fromisoformat(slot["start"]) in (timedelta(hours=8), -timedelta(hours=1))
    placed = facet.place({"title": "Leer el contrato", "start": "2026-12-27T10:00", "minutes": 60, "clock": "auto"})
    assert datetime.fromisoformat(facet._find(placed["ids"][0], "2026-12-27")["start"]) == datetime.fromisoformat("2026-12-27T10:00:00+09:00")
