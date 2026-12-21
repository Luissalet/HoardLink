"""Free time: where a piece of work fits, in one go or in pieces, and what does not fit."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from hoard_link.hub import agenda_time as at

NOW = datetime(2026, 12, 22, 10, 30)                     # Tuesday
HOURS = {"personal": [{"days": "weekdays", "start": "18:30", "end": "22:30"}, {"days": "weekends", "start": "10:00", "end": "22:30"}],
         "work": [{"days": "weekdays", "start": "09:00", "end": "18:00"}]}


def ground(*busy, modes=(), away=lambda day: ""):
    return at.Ground(NOW, [(datetime.fromisoformat(a), datetime.fromisoformat(b), item) for a, b, item in busy],
                     lambda day, sphere: at.on_day(HOURS[sphere or "personal"], day), list(modes), away)


def starts(found):
    return [s["start"] for s in found["slots"]]


def test_a_two_hour_task_due_on_friday():
    found = at.find(ground(("2026-12-22T19:00", "2026-12-22T20:00", {}), ("2026-12-23T21:00", "2026-12-23T23:00", {})), 120, due=datetime(2026, 12, 26))
    assert starts(found) == ["2026-12-22T20:15", "2026-12-23T18:30", "2026-12-24T18:30", "2026-12-25T18:30"]     # after the class and its margin, on a quarter
    assert [s["start"] for s in found["slots"] if s.get("best")] == ["2026-12-24T18:30"] and found["short"] == 0


def test_a_weekend_offers_more_than_its_first_hour():
    found = at.find(at.Ground(datetime(2026, 12, 25, 23, 0), [], ground().hours), 60, due=datetime(2026, 12, 28))
    assert starts(found)[0] == "2026-12-26T10:00" and any(s.endswith("16:00") for s in starts(found))


def test_work_goes_in_working_hours():
    assert starts(at.find(ground(), 60, due=datetime(2026, 12, 23, 14), sphere="work")) == ["2026-12-22T10:45", "2026-12-22T16:00", "2026-12-23T09:00"]


def test_modes_keep_their_time():
    writing = [at.ModeTime(datetime(2026, 12, d, 20), datetime(2026, 12, d, 23, 30), "escribir", {"es": "Escribir"}, frozenset({"writer"})) for d in (22, 23, 24)]
    chapter = at.find(ground(modes=writing), 120, due=datetime(2026, 12, 25), app="writer")
    assert {s["mode"]["id"] for s in chapter["slots"] if s.get("best")} == {"escribir"}
    assert any(s["start"].endswith("20:00") for s in chapter["slots"])
    papers = at.find(ground(modes=writing), 90, due=datetime(2026, 12, 25), app="kafka")
    assert starts(papers) == ["2026-12-22T18:30", "2026-12-23T18:30", "2026-12-24T18:30"]            # never on top of the writing
    assert at.find(ground(modes=writing), 120, due=datetime(2026, 12, 25), app="kafka")["slots"] == []


def test_in_pieces_when_no_gap_is_long_enough():
    found = at.find(ground(*[(f"2026-12-{d}T20:00", f"2026-12-{d}T23:00", {}) for d in (22, 23, 24)]), 180, due=datetime(2026, 12, 25))
    assert found["slots"] == [] and [(p["start"][8:], p["minutes"]) for p in found["pieces"]] == [("22T18:30", 80), ("23T18:30", 80), ("24T18:30", 20)]


def test_what_does_not_fit_is_said_with_a_way_out():
    block = {"id": "hub:event:b", "kind": "block", "title": "Ordenar fotos", "limit": None}
    found = at.find(ground(("2026-12-22T18:30", "2026-12-22T22:30", block), ("2026-12-23T18:30", "2026-12-23T22:30", {})), 120, due=datetime(2026, 12, 24))
    assert (found["slots"], found["pieces"], found["short"]) == ([], [], 120)
    assert found["after"]["start"] == "2026-12-24T18:30"
    assert found["could_move"] == [{"id": "hub:event:b", "title": "Ordenar fotos", "start": "2026-12-22T18:30", "to": found["could_move"][0]["to"]}]
    assert found["could_move"][0]["to"]["start"] >= "2026-12-24"


def test_days_away_are_the_last_resort_and_say_where():
    away = lambda day: "Lisboa" if day >= date(2026, 12, 24) else ""        # noqa: E731
    found = at.find(ground(away=away), 60, due=datetime(2026, 12, 28))
    assert [s for s in found["slots"] if s.get("best")][0]["start"] < "2026-12-24" and {s.get("away") for s in found["slots"] if s["start"] >= "2026-12-24"} <= {"Lisboa"}


def test_an_eve_is_not_the_first_idea():
    found = at.find(at.Ground(NOW, ground(("2026-12-23T21:00", "2026-12-23T23:00", {})).busy, ground().hours, rest=lambda day: 30 if day.day in (24, 25) else 0), 120,
                    due=datetime(2026, 12, 26))
    assert [s["start"] for s in found["slots"] if s.get("best")] == ["2026-12-22T18:30"] and "2026-12-24T18:30" in starts(found)


def test_the_week_is_served_by_date():
    tasks = [{"key": "a", "title": "Declaración", "minutes": 240, "due": datetime(2026, 12, 24)}, {"key": "b", "title": "Capítulo", "minutes": 300, "due": datetime(2026, 12, 24)},
             {"key": "c", "title": "Fotos", "minutes": 60, "due": datetime(2026, 12, 27)}]
    late = at.fits(ground(), tasks)                                  # Tuesday and Wednesday evenings: eight hours for nine
    assert [(t["key"], t["short"]) for t in late] == [("a", 60)] and at.fits(ground(), tasks[1:]) == []


def test_cutting_and_joining():
    d = lambda h: datetime(2026, 12, 22, h)                          # noqa: E731
    assert at.cut([(d(9), d(18))], [(d(8), d(10)), (d(12), d(13)), (d(17), d(20))]) == [(d(10), d(12)), (d(13), d(17))]
    assert at.join([(d(9), d(11)), (d(10), d(12)), (d(14), d(15))]) == [(d(9), d(12)), (d(14), d(15))]
    assert at.on_day([{"days": "daily", "start": "22:00", "end": "01:00"}], date(2026, 12, 22)) == [(d(22), d(22) + timedelta(hours=3))]
    assert at.read_hours([{"start": "9:00", "end": "14:00"}, {"start": "x"}, {"days": "never", "start": "09:00", "end": "09:00"}]) == [
        {"days": "daily", "start": "09:00", "end": "14:00"}]
