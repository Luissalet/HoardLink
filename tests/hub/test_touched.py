"""The day of a thing is when something was done with it, not when its app wrote it down again (touched.py)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from hoard_link import fam_materials as fm
from hoard_link.hub import touched as tw

from .test_materials import READER, family  # noqa: F401 - the fixture

NOW = datetime(2026, 12, 22, 4, 55, tzinfo=timezone.utc)


def at(**ago):
    return (NOW - timedelta(**ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def row(n=1, **more):
    return {"uri": f"hoard://reader/article/{n}", "title": "Una factura", "summary": "12 €", "project_title": "", "revision": "a", "updated": at(), "created": at(days=90), **more}


def test_what_changes_the_day_of_a_thing():
    alone, here = tw.crowd([]), lambda uri, t: True
    kept = row(updated=at(days=30), touched=at(days=60))
    assert tw.when(row(revision="b"), kept, alone, here) == at()                                                     # its contents are other
    assert tw.when(row(), kept, alone, here) == at(days=60)                                                          # nothing is
    assert tw.when(row(revision="r-2"), {**kept, "revision": "r-1"}, alone, here) == at(days=60)                     # looked at again
    assert tw.when(row(revision="r-2", summary="9 €"), {**kept, "revision": "r-1"}, alone, here) == at()             # and it costs less
    assert tw.when(row(revision="b"), kept, alone, lambda uri, t: False) == at(days=60)                              # nobody was there
    many = tw.crowd(tw.old_when_written(row(n)) for n in range(6))
    assert tw.when(row(revision="b"), kept, many, here) == at(days=60) and tw.when(row(), None, many, here) == at(days=90)
    assert tw.when(row(created=at(minutes=5)), None, many, lambda uri, t: False) == at()                             # it has just come
    assert tw.when(row(created=None), None, many, here) == at()
    history = [{"uri": "a", "ts": 100, "title": "x", "summary": s} for s in ("9 €", "9 €", "8 €", "8 €")] + [{"uri": "b", "ts": 100, "title": "x", "summary": ""}]
    assert tw.last_told([{**h, "ts": 1_700_000_000 + i} for i, h in enumerate(history)]) == {"a": fm.iso(1_700_000_002), "b": ""}


def test_an_app_that_reads_everything_again_does_not_bring_it_to_today(family):
    add, new_hub = family
    reader = add("reader", READER)
    now = datetime.now(timezone.utc)
    iso = lambda **ago: (now - timedelta(**ago)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    for n in range(8):
        reader.put("article", str(n), f"Factura {n}", f"uno {n}", updated=iso(days=40 + n), created=iso(days=40 + n))
    hub = new_hub()
    facet = hub.facet("materials")
    facet.refresh_all()
    day = lambda: {t["title"]: (t.get("touched") or t["updated"])[:10] for t in facet.things()["things"]}  # noqa: E731
    before = day()
    assert before["Factura 3"] == iso(days=43)[:10]
    for n in range(7):                                                                     # a new reading: all of them at once, with other words
        reader.put("article", str(n), f"Factura {n}", f"dos {n}", updated=iso(seconds=n), created=iso(days=40 + n), summary="leída")
    reader.put("article", "8", "Factura 8", "nueva", updated=iso(), created=iso())
    facet.refresh("reader", full=True)
    assert day() == {**before, "Factura 8": iso()[:10]}
    listed = {t["title"]: t for t in facet.things()["things"]}
    assert listed["Factura 3"]["updated"][:10] == iso()[:10] and "touched" not in listed["Factura 8"]
    reader.put("article", "7", "Factura 7", "a mano", updated=iso(minutes=30), created=iso(days=47))                # one alone, by somebody
    facet.refresh("reader", full=True)
    assert day()["Factura 7"] == iso(minutes=30)[:10]
    reader.put("article", "7", "Factura 7", "otra", updated=iso(minutes=20), created=iso(days=47), touched=iso(days=47))      # the app knows better
    facet.refresh("reader", full=True)
    assert day()["Factura 7"] == iso(days=47)[:10]
