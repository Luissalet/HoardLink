"""``hoard_link.tz``: the bundled rules say the same as the database of the system, on machines that have one."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from hoard_link import tz

zoneinfo = pytest.importorskip("zoneinfo")
ZONES = ("Europe/Madrid", "Europe/London", "Atlantic/Canary", "Europe/Dublin", "America/New_York", "America/Santiago", "Asia/Tokyo",
         "Asia/Kolkata", "Asia/Jerusalem", "Australia/Sydney", "Australia/Lord_Howe", "Pacific/Chatham", "America/Nuuk", "UTC")


def _system(name):
    try:
        return zoneinfo.ZoneInfo(name)
    except Exception:  # noqa: BLE001
        pytest.skip("this machine has no time zone database")


@pytest.mark.parametrize("name", ZONES)
def test_rules_match_the_database(name):
    ours, theirs = tz.RuleZone(tz._table()["rules"][name], name), _system(name)
    start = datetime(2027, 1, 1, tzinfo=timezone.utc)
    for step in range(0, 366 * 24 * 2):
        at = start + timedelta(minutes=30 * step)
        a, b = at.astimezone(ours), at.astimezone(theirs)
        assert (a.replace(tzinfo=None), a.utcoffset(), a.fold) == (b.replace(tzinfo=None), b.utcoffset(), b.fold), at
    if ours.dst_name:
        for change in ours._changes(2027):
            for minutes in range(-130, 131, 10):
                for fold in (0, 1):
                    wall = (change + timedelta(minutes=minutes)).replace(fold=fold)
                    assert wall.replace(tzinfo=ours).utcoffset() == wall.replace(tzinfo=theirs).utcoffset(), (wall, fold)


def test_names():
    assert tz.zone_name("Romance Standard Time") == "Europe/Paris"
    assert tz.zone_name("/freeassociation.sourceforge.net/Europe/Madrid") == "Europe/Madrid"
    assert tz.zone_name("europe/madrid") == "Europe/Madrid" and tz.zone_name("Mordor") is None
    assert tz.place_zone("Nueva York") == "America/New_York" and tz.place_zone("Lisboa") == "Europe/Lisbon"
    assert tz.place_zone("Tokyo") == "Asia/Tokyo" and tz.place_zone("Villabotijos") is None
    assert tz.zone_name(tz.local_zone())


def test_works_without_a_database(monkeypatch):
    tz.zone.cache_clear()
    monkeypatch.setattr(zoneinfo, "ZoneInfo", lambda _n: (_ for _ in ()).throw(zoneinfo.ZoneInfoNotFoundError()))
    try:
        madrid = tz.zone("Europe/Madrid")
        assert isinstance(madrid, tz.RuleZone)
        assert datetime(2027, 7, 1, 10, tzinfo=timezone.utc).astimezone(madrid).hour == 12
        assert tz.to_zone(datetime(2027, 1, 5, 6, 25), "America/New_York", home="Europe/Madrid").strftime("%H:%M") == "00:25"
    finally:
        tz.zone.cache_clear()


def test_an_hour_the_clocks_skip_moves_ahead():
    assert tz.localize(datetime(2027, 3, 28, 2, 30), "Europe/Madrid").strftime("%H:%M%z") == "03:30+0200"
    assert tz.localize(datetime(2027, 3, 28, 1, 30), "Europe/Madrid").strftime("%H:%M%z") == "01:30+0100"


def test_a_block_and_back():
    block = tz.vtimezone("Europe/Madrid")
    assert block[0] == "BEGIN:VTIMEZONE" and "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU" in block and "TZOFFSETTO:+0200" in block
    assert tz.vtimezone("UTC") == []
    zone = tz.zone_from_vtimezone([
        {"kind": "STANDARD", "DTSTART": "16010101T030000", "TZOFFSETTO": "+0100", "RRULE": "FREQ=YEARLY;BYDAY=-1SU;BYMONTH=10"},
        {"kind": "DAYLIGHT", "DTSTART": "16010101T020000", "TZOFFSETTO": "+0200", "RRULE": "FREQ=YEARLY;BYDAY=-1SU;BYMONTH=3"}])
    for month in range(1, 13):
        at = datetime(2027, month, 14, 12)
        assert at.replace(tzinfo=zone).utcoffset() == at.replace(tzinfo=tz.zone("Europe/Madrid")).utcoffset()
