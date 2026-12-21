"""``hoard_link.recur`` against dateutil (when it is here) and against what a person expects."""

from __future__ import annotations

import random
from datetime import datetime, timedelta

import pytest

from hoard_link import recur


def test_same_as_dateutil():
    rrule = pytest.importorskip("dateutil.rrule")
    rnd = random.Random(7)
    start0 = datetime(2026, 1, 5, 19, 0)
    for _ in range(600):
        freq = rnd.choice(recur.FREQS)
        parts = [f"FREQ={freq}"]
        if rnd.random() < .5:
            parts.append(f"INTERVAL={rnd.randint(1, 5)}")
        start = start0 + timedelta(days=rnd.randint(0, 500))
        if freq == "WEEKLY" and rnd.random() < .7:
            parts.append("BYDAY=" + ",".join(rnd.sample(recur.DAYS, rnd.randint(1, 4))))
            if rnd.random() < .3:
                parts.append("WKST=SU")
        elif freq == "MONTHLY":
            kind = rnd.random()
            if kind < .35:
                parts.append(f"BYDAY={rnd.choice([1, 2, 3, 4, 5, -1, -2])}{rnd.choice(recur.DAYS)}")
            elif kind < .6:
                parts.append(f"BYMONTHDAY={rnd.choice([1, 15, 29, 30, 31, -1])}")
            elif kind < .75:
                parts.append(f"BYDAY=MO,TU,WE,TH,FR;BYSETPOS={rnd.choice([1, -1])}")
        elif freq == "YEARLY" and rnd.random() < .4:
            parts.append(f"BYMONTH={rnd.randint(1, 12)};BYDAY={rnd.choice([1, 2, -1])}{rnd.choice(recur.DAYS)}")
        elif freq == "DAILY" and rnd.random() < .3:
            parts.append("BYDAY=MO,WE,FR")
        end = rnd.random()
        if end < .3:
            parts.append(f"COUNT={rnd.randint(1, 60)}")
        elif end < .6:
            parts.append("UNTIL=" + (start + timedelta(days=rnd.randint(1, 900))).strftime("%Y%m%dT%H%M%S"))
        rule = ";".join(parts)
        lo = start + timedelta(days=rnd.randint(-100, 700))
        hi = lo + timedelta(days=rnd.randint(1, 500))
        want = [d for d in rrule.rrulestr(rule, dtstart=start).between(lo - timedelta(seconds=1), hi, inc=False) if d != start]
        got = [d for d in recur.occurrences(start, rule, lo, hi) if d != start]
        count_shift = "COUNT" in rule and rrule.rrulestr(rule, dtstart=start)[0] != start        # we count the start itself, as calendars do
        assert got == want[:len(got)] if count_shift else got == want, (rule, start, lo, hi)
        assert recur.occurrences(start, recur.write_rule(recur.parse_rule(rule)), lo, hi) == recur.occurrences(start, rule, lo, hi)


def test_days_taken_out_added_and_moved():
    got = recur.series("2026-09-01T19:00:00", "FREQ=WEEKLY;BYDAY=TU", "2026-12-01", "2027-01-15", exdates=["2026-12-22T19:00:00", "2026-12-29"],
                       rdates=["2026-12-23T18:00:00"])
    assert [d.strftime("%d %H") for d in got] == ["01 19", "08 19", "15 19", "23 18", "05 19", "12 19"]


def test_a_rule_that_never_comes_ends():
    assert recur.occurrences("2026-01-31", "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30", "2026-02-01", "2036-01-01") == []
    assert recur.parse_rule("FREQ=HOURLY") is None
    assert [d.month for d in recur.occurrences("2026-01-31", "FREQ=MONTHLY", "2026-01-01", "2027-01-01")] == [1, 3, 5, 7, 8, 10, 12]


@pytest.mark.parametrize("rule,es,en", [
    ("FREQ=WEEKLY;BYDAY=TU,TH", "cada martes y jueves", "every Tuesday and Thursday"),
    ("FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", "de lunes a viernes", "every weekday"),
    ("FREQ=WEEKLY;INTERVAL=2;BYDAY=FR", "cada 2 semanas, viernes", "every 2 weeks on Friday"),
    ("FREQ=MONTHLY;BYDAY=1MO", "el primer lunes de cada mes", "the first Monday of every month"),
    ("FREQ=MONTHLY;BYMONTHDAY=-1", "el último día de cada mes", "the last day of every month"),
    ("FREQ=DAILY;COUNT=10", "cada día, 10 veces", "every day, 10 times"),
    ("FREQ=WEEKLY;UNTIL=20270630", "cada semana hasta el 30 de junio de 2027", "every week until June 30, 2027")])
def test_in_words(rule, es, en):
    assert (recur.describe(rule), recur.describe(rule, lang="en")) == (es, en)


def test_ending_a_series_before_a_day():
    rule = recur.end_before("FREQ=WEEKLY;BYDAY=TU;COUNT=40", "2027-02-02T19:00:00")
    assert rule == "FREQ=WEEKLY;BYDAY=TU;UNTIL=20270202T185959"
    assert recur.occurrences("2026-12-22T19:00:00", rule, "2027-01-20", "2027-03-01")[-1] == datetime(2027, 1, 26, 19)
