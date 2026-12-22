"""«Hoy», the Hub's front page (facet today_home): each block from its source, blocks that fail alone, the small
record of what was opened (bounded, no text, can be cleared and turned off), the routes and the tool, the window of
what is new (24 h / 7 d) with the memory's own groups and counts, the last write by app, the memory panel's report
that never holds the page (just after the Hub starts), and the cards in a real browser at desktop and phone widths
(``HUB_FIN_SHOTS=<folder>`` saves screenshots)."""
from __future__ import annotations

import calendar
import json
import os
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoard_link.hub import mcp, open_uri, ops_watch, tools
from hoard_link.hub.facets import catalogue
from hoard_link.hub.today_home import HISTORY_KEEP, MEMORY_APP, PERIODS, RECENT_TOOL, TodayHomeFacet, internal_event

from ._hub_fakes import FakeApp, http, make_hub, serve, ui_headers, ui_url, wait_for, watch_console

RECENT = [
    {"uri": "hoard://kafka/document/abc", "kind": "document", "title": "Insurance letter", "app": "kafka", "by_app": "kafka",
     "recorded_from": "2026-12-09T08:10:00+00:00", "change": "new"},
    {"uri": "hoard://kafka/document/def", "kind": "document", "title": "Water bill", "app": "kafka", "by_app": "kafka",
     "recorded_from": "2026-12-09T07:00:00+00:00", "change": "changed"},
    {"uri": "hoard://links/document/article-9", "kind": "article", "title": "Garden guide", "app": "links", "by_app": "links",
     "recorded_from": "2026-12-08T21:00:00+00:00", "change": "new"},
    {"uri": "not a uri", "title": "ignored"},
]
#: Recorded earlier in the week: only the 7-day window holds them. People declares no place for its items.
OLDER = [
    {"uri": "hoard://people/person/7", "kind": "person", "title": "Marta, the adjuster", "app": "people", "by_app": "people",
     "recorded_from": "2026-12-05T10:00:00+00:00", "change": "new"},
] + [{"uri": f"hoard://kafka/document/old-{n}", "kind": "document", "title": f"Old bill {n}", "app": "kafka", "by_app": "kafka",
      "recorded_from": f"2026-12-04T0{n}:00:00+00:00", "change": "changed"} for n in range(1, 7)]


def _ago(hours):
    """An ISO moment that many hours before now (the freshness by app is judged against the real clock)."""
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - hours * 3600))


APP_FRESHNESS = {
    "kafka": {"last_recorded": _ago(2), "imports": [{"importer": "kafka", "last_ok": _ago(4), "finished": _ago(4), "ok": True}]},
    "links": {"last_recorded": _ago(13), "imports": [{"importer": "links", "last_ok": _ago(19 * 24), "finished": _ago(4), "ok": False}]},
    "people": {"last_recorded": _ago(96), "imports": []},
}
REFRESH = {"enabled": True, "running": False, "sources": [
    {"name": "kafka-documents", "every_hours": 6, "last_ok": "2026-12-09T06:00:00+00:00",
     "last_run": {"ok": True, "finished": "2026-12-09T06:00:00+00:00", "summary": {"status": "complete"}}},
    {"name": "links-articles", "every_hours": 24, "last_ok": "2026-11-20T06:00:00+00:00",
     "last_run": {"ok": True, "finished": "2026-11-20T06:00:00+00:00"}},
    {"name": "people-cards", "every_hours": 24, "last_ok": None,
     "last_run": {"ok": False, "error": "source folder missing"}},
]}


def _recent(a):
    """``mopple_recent`` as the memory answers it: the window's items newest first, its own groups and counts by app
    (most items first), the counts by type, and the freshness by app without a query."""
    if a.get("freshness") and a.get("limit") == 0:
        return {"ok": True, "items": [], "total": None, "has_more": True, "freshness": APP_FRESHNESS}
    window = [i for i in (RECENT if a.get("since") == "24h" else RECENT + OLDER)]
    valid = [i for i in window if i.get("app")]
    out = {"ok": True, "items": window[: a.get("limit", 50)], "total": len(valid), "has_more": False,
           "since": a.get("since"), "group_by": a.get("group_by", "none"), "order_by": a.get("order_by")}
    by_app, by_kind = {}, {}
    for i in valid:
        by_app[i["app"]] = by_app.get(i["app"], 0) + 1
        by_kind[i["kind"]] = by_kind.get(i["kind"], 0) + 1
    out["facets"] = {"app": by_app, "kind": by_kind, "day": {}}
    if a.get("group_by") == "app":
        out["items"] = [{**i, **({"group": i["app"]} if i.get("app") else {})} for i in out["items"]]
        out["groups"] = [{"key": k, "count": n} for k, n in sorted(by_app.items(), key=lambda kv: (-kv[1], kv[0]))]
    return out


def _memory(with_listing=True, recent=_recent):
    tools_ = [{"name": "mopple_recall", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}]
    handlers = {"mopple_recall": lambda a: {"ok": True, "hits": []}}
    if with_listing:
        tools_.append({"name": RECENT_TOOL, "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}})
        handlers[RECENT_TOOL] = recent
    return FakeApp("mopple", tools_, handlers)


def _listing_calls(memory, windowed=True):
    """The arguments of the ``mopple_recent`` calls: the window's listing, or the freshness-only ones."""
    return [c["arguments"] for c in memory.calls if c["name"] == RECENT_TOOL and ("since" in c["arguments"]) == windowed]


def _states(monkeypatch, hub, states, where=None):
    where = where or {}
    real = getattr(hub, "_real_snapshot", None) or hub.snapshot
    hub._real_snapshot = real

    def snap():
        apps = []
        for a in hub.apps:
            row = {**a.to_dict(check_icon=False), "state": states.get(a.id, "running")}
            if a.id in where:
                row.update(where=where[a.id], launchable=False)
            apps.append(row)
        return {**real(), "apps": apps}
    monkeypatch.setattr(hub, "snapshot", snap)


def _refresh_reader(hub, monkeypatch, refresh=REFRESH):
    ks = hub.facet("knowledge_status")

    def request(app, method, path, timeout=3.0):
        if path == "/api/refresh":
            return 200, refresh
        if path == "/api/store/vectors":
            return 200, {"spaces": []}
        return 404, {"error": "not found"}
    monkeypatch.setattr(ks, "request", request)
    ks.clock = lambda: calendar.timegm((2026, 12, 9, 10, 0, 0))


def test_blocks_from_their_sources(tmp_path, monkeypatch):
    memory, kafka = _memory(), FakeApp("kafka")
    hub = make_hub(tmp_path, [memory, kafka], extra_apps=["links", "people", "writer", "spark"])
    hub.get("kafka").family["open"] = [{"uri": "hoard://kafka/document/{id}", "path": "/documents/{id}"}]
    hub.get("links").launchable = True
    _states(monkeypatch, hub, {"links": "down", "people": "down", "writer": "down", "spark": "down"},
            where={"spark": "Spark 1"})
    _refresh_reader(hub, monkeypatch)
    monkeypatch.setattr(hub.facet("keepalive"), "apps", lambda: ["kafka", "writer", "spark"])
    monkeypatch.setattr(hub.facet("app_restore"), "status", lambda: {"last": {"items": [
        {"app": "people", "name": "People's Hoard", "action": "failed", "reason": "start_failed",
         "reason_text": {"es": "No arrancó.", "en": "Did not start."}},
        {"app": "kafka", "name": "Kafka's Hoard", "action": "failed"},          # running again now: not listed
    ]}})
    hub.events.emit("hub.app.started", {"app": "kafka", "secret": "never shown"}, source="hub")
    hub.events.emit("kafka.document.added", {"title": "private title"}, source="kafka")
    hub.events.emit("kafka.document.added", {"title": "another"}, source="kafka")
    for _ in range(5):                                       # plumbing: counted apart, never above the facts
        hub.events.emit("agent.call", {"tool": "kafka_search"}, source="kafka")
    hub.events.emit("links.job.progress", {"pct": 10}, source="links")
    try:
        home = hub.facet("today_home")
        out = home.report(fresh=True)
        b = out["blocks"]
        assert out["ok"] and set(b) == {"attention", "memory", "freshness", "resume", "apps", "activity"}

        # Novedades: the last 24 hours by app, the memory's own groups and counts, each resolved by «Abrir por URI».
        assert _listing_calls(memory)[-1] == {"limit": 40, "order_by": "recorded_from", "since": "24h", "group_by": "app"}
        groups = {g["app"]: g for g in b["memory"]["groups"]}
        assert b["memory"]["state"] == "ok" and list(groups) == ["kafka", "links"] and b["memory"]["count"] == 3
        assert b["memory"]["period"] == "24h" == out["period"] and b["memory"]["periods"] == list(PERIODS) == ["24h", "7d"]
        assert b["memory"]["total"] == 3 and b["memory"]["exact"] is True
        assert b["memory"]["kinds"] == [{"kind": "document", "count": 2}, {"kind": "article", "count": 1}]
        assert (groups["kafka"]["count"], groups["kafka"]["more"], groups["links"]["count"]) == (2, 0, 1)
        first = groups["kafka"]["items"][0]
        assert first["title"] == "Insurance letter" and first["when"].startswith("2026-12-09T08:10")
        assert first["change"] == "new" and groups["kafka"]["items"][1]["change"] == "changed"
        assert first["open"]["exact"] is True and first["open"]["action"] == "open" and "memory_page" not in first["open"]
        assert groups["links"]["items"][0]["open"]["action"] == "start"          # stopped and startable
        assert groups["links"]["items"][0]["open"]["memory_page"]["url"].startswith(hub.get("mopple").url.rstrip("/") + "/item?uri=")

        # Necesita atención: memory panel warnings, the failed restore, the keep-alive app that is down.
        codes = [(i["kind"], i["code"], i["app"]) for i in b["attention"]["items"]]
        assert ("restore", "restore_failed", "people") in codes and ("keepalive", "keepalive_down", "writer") in codes
        assert ("memory", "refresh_stale", "mopple") in codes and ("memory", "refresh_failed", "mopple") in codes
        assert not any(c[2] in ("kafka", "spark") and c[0] != "memory" for c in codes)
        assert all(i["text"]["es"] and i["text"]["en"] for i in b["attention"]["items"])

        # Frescura: per refresh source, late and failed first.
        fresh = b["freshness"]
        assert fresh["state"] == "ok" and fresh["late"] == 2 and fresh["failed"] == 1
        names = [s["name"] for s in fresh["sources"]]
        assert names[-1] == "kafka-documents" and fresh["sources"][-1]["late"] is False
        # ... and the last write of each app, newest first, from the listing tool's freshness without a query.
        assert _listing_calls(memory, windowed=False)[-1] == {"limit": 0, "counts": False, "freshness": True}
        assert [(a["app"], a["stale"]) for a in fresh["apps"]] == [("kafka", False), ("links", True), ("people", False)]
        assert fresh["apps"][0]["name"] == "Kafka's Hoard" and fresh["apps"][0]["last_recorded"] == APP_FRESHNESS["kafka"]["last_recorded"]
        assert fresh["apps"][1]["failing"] is True and fresh["apps_late"] == 1 and "partial" not in fresh

        # Aplicaciones: running / stopped / on another machine.
        counts = b["apps"]["counts"]
        assert counts == {"running": 2, "asleep": 0, "stopped": 3, "elsewhere": 1, "total": 6}
        assert [s["id"] for s in b["apps"]["shortcuts"]][:3] == ["kafka", "writer", "spark"]     # keep-alive first

        # Actividad: counts of types per app, never the event data.
        act = b["activity"]
        assert act["state"] == "ok" and act["apps"][0]["app"] == "kafka" and act["apps"][0]["total"] == 2
        assert act["facts"] == 3
        assert act["apps"][0]["types"] == [{"type": "kafka.document.added", "count": 2}]
        assert "links" not in [a["app"] for a in act["apps"]]                    # only progress ticks: no row
        assert act["internal"]["total"] >= 6 and act["internal"]["types"][0] == {"type": "agent.call", "count": 5}
        assert act["facts"] == sum(a["total"] for a in act["apps"]) and act["total"] >= act["facts"] + 6
        assert "never shown" not in json.dumps(out) and "private title" not in json.dumps(out)

        assert b["resume"]["state"] == "empty"
        assert home.report()["cached"] is True
    finally:
        hub.close()
        memory.stop()
        kafka.stop()


def test_a_big_import_does_not_hide_the_two_things_somebody_edited(tmp_path, monkeypatch):
    def thing(app, n, minute):
        return {"uri": f"hoard://{app}/document/{n}", "title": f"{app} {n}", "app": app, "kind": "document", "change": "new",
                "recorded_from": f"2026-12-09T09:{minute:02}:00+00:00"}
    window = [thing("kafka", n, 30) for n in range(150)] + [thing("cicero", n, 10) for n in range(2)]
    asked = []

    def recent(a):
        if a.get("freshness") and a.get("limit") == 0:
            return _recent(a)
        asked.append(a)
        items = [i for i in window if a.get("source_app") in (None, i["app"])][: a["limit"]]
        if a.get("source_app"):
            return {"ok": True, "items": items, "total": None}
        return {"ok": True, "items": [{**i, "group": i["app"]} for i in items], "total": 152, "group_by": "app",
                "groups": [{"key": "kafka", "count": 150}, {"key": "cicero", "count": 2}]}
    memory = _memory(recent=recent)
    hub = make_hub(tmp_path, [memory], extra_apps=["kafka", "cicero"])
    _states(monkeypatch, hub, {})
    try:
        block = hub.facet("today_home").report("memory")["blocks"]["memory"]
    finally:
        hub.close()
        memory.stop()
    assert [(g["app"], g["count"], len(g["items"]), g["more"]) for g in block["groups"]] == [("kafka", 150, 4, 146), ("cicero", 2, 2, 0)]
    assert [a.get("source_app") for a in asked] == [None, "cicero"]              # only for the app that was left out


def test_memory_without_listing_down_and_failing_blocks_alone(tmp_path, monkeypatch):
    memory = _memory(with_listing=False)
    hub = make_hub(tmp_path, [memory], extra_apps=["kafka"])
    _states(monkeypatch, hub, {"kafka": "down"})             # nothing listens there: the panel must not wait for it
    try:
        home = hub.facet("today_home")
        b = home.report(fresh=True)["blocks"]
        assert b["memory"] == {"state": "unsupported", "reason": "no_listing", "tool": RECENT_TOOL}
        asked = len(memory.calls)
        assert home.report(fresh=True)["blocks"]["memory"]["reason"] == "no_listing"
        assert len(memory.calls) == asked                              # not asked again for ten minutes

        _states(monkeypatch, hub, {"kafka": "down", "mopple": "down"})
        b = home.report(fresh=True)["blocks"]
        assert b["memory"] == {"state": "unavailable", "reason": "memory_down"}
        assert b["freshness"]["state"] == "unavailable" and b["freshness"]["reason"] == "memory_down"
        assert any(i["code"] == "mopple_down" for i in b["attention"]["items"])

        # A slow block and a broken block: each one alone, within the deadline; the rest answers.
        home.block_deadline_s = 0.6
        monkeypatch.setattr(home, "_activity", lambda: time.sleep(3) or {"state": "ok"})
        monkeypatch.setattr(home, "_apps_block", lambda apps: 1 / 0)
        t0 = time.monotonic()
        b = home.report(fresh=True)["blocks"]
        assert time.monotonic() - t0 < 2.0
        assert (b["activity"]["state"], b["activity"]["reason"]) == ("unavailable", "timeout")
        assert b["apps"]["state"] == "unavailable" and b["apps"]["reason"] == "error" and "ZeroDivision" in b["apps"]["error"]
        assert b["resume"]["state"] == "empty" and b["memory"]["reason"] == "memory_down"
        # ... and each keeps its last good answer, marked as old, next to the reason it failed now.
        assert b["apps"]["stale"] is True and b["apps"]["last"]["state"] == "ok" and b["apps"]["last"]["counts"]["total"] >= 1
        assert b["activity"]["stale"] is True and b["activity"]["last"]["state"] in ("ok", "empty")
        assert b["apps"]["updated_at"] == b["apps"]["last"]["updated_at"] and b["apps"]["age_s"] >= 0
        assert "stale" not in b["resume"] and isinstance(b["resume"]["updated_at"], float)
    finally:
        hub.close()
        memory.stop()


def test_each_card_keeps_its_last_good_answer_with_its_age(tmp_path, monkeypatch):
    """A source that fails after answering: the block says it fails now (state, reason) and carries the last good
    answer with when it was made; past the keep window, or with nothing earlier, only the failure."""
    memory = _memory()
    hub = make_hub(tmp_path, [memory], extra_apps=["kafka", "links"])
    _states(monkeypatch, hub, {})
    _refresh_reader(hub, monkeypatch)
    try:
        home = hub.facet("today_home")
        now = [1_800_000_000.0]
        home.clock = lambda: now[0]
        good = home.report(fresh=True)["blocks"]
        assert good["memory"]["state"] == "ok" and good["memory"]["updated_at"] == now[0] and "stale" not in good["memory"]
        now[0] += 12 * 60                                     # twelve minutes later the memory is down
        _states(monkeypatch, hub, {"mopple": "down"})
        b = home.report(fresh=True)["blocks"]["memory"]
        assert (b["state"], b["reason"], b["stale"], b["age_s"]) == ("unavailable", "memory_down", True, 720)
        assert b["updated_at"] == now[0] - 720 and b["last"]["groups"][0]["app"] == "kafka"
        # the other period never answered: nothing to keep
        week = home.report(fresh=True, period="7d")["blocks"]["memory"]
        assert week == {"state": "unavailable", "reason": "memory_down"}
        # back up: fresh data again, no mark
        _states(monkeypatch, hub, {})
        assert "stale" not in home.report(fresh=True)["blocks"]["memory"]
        # past the keep window the old answer is dropped
        _states(monkeypatch, hub, {"mopple": "down"})
        now[0] += home.last_good_keep_s + 1
        assert home.report(fresh=True)["blocks"]["memory"] == {"state": "unavailable", "reason": "memory_down"}
    finally:
        hub.close()
        memory.stop()


def test_the_window_of_what_is_new_and_an_older_listing(tmp_path, monkeypatch):
    memory = _memory()
    hub = make_hub(tmp_path, [memory], extra_apps=["kafka", "links", "people"])
    _states(monkeypatch, hub, {})
    _refresh_reader(hub, monkeypatch)
    try:
        home = hub.facet("today_home")
        week = home.report(fresh=True, period="7d")
        b = week["blocks"]["memory"]
        assert week["period"] == b["period"] == "7d" and _listing_calls(memory)[-1]["since"] == "7d"
        groups = {g["app"]: g for g in b["groups"]}
        assert list(groups) == ["kafka", "links", "people"] and b["total"] == 10          # most items first, as the memory orders
        assert (groups["kafka"]["count"], len(groups["kafka"]["items"]), groups["kafka"]["more"]) == (8, 4, 4)   # exact, beyond the page
        assert b["kinds"][0] == {"kind": "document", "count": 8}
        marta = groups["people"]["items"][0]["open"]                                       # no place of its own: the memory's page too
        assert marta["exact"] is False and "uri=hoard%3A%2F%2Fpeople%2Fperson%2F7" in marta["memory_page"]["url"]
        # each period has its own cached answer; an unknown period is the default one
        assert home.report(period="7d")["cached"] is True and home.report(period="24h")["cached"] is False
        assert home.report(period="1y")["period"] == "24h"
        assert tools.call(hub, "hub_today_home", {"period": "7d"})["blocks"]["memory"]["total"] == 10
    finally:
        hub.close()
        memory.stop()

    # A listing from before windows and groups refuses them: asked again the old way, grouped here, counts of the page.
    def older(a):
        if "since" in a or "group_by" in a or "freshness" in a:
            raise ValueError("since: Extra inputs are not permitted")
        return {"ok": True, "items": RECENT}
    memory = _memory(recent=older)
    hub = make_hub(tmp_path / "older", [memory], extra_apps=["kafka", "links"])
    _states(monkeypatch, hub, {})
    _refresh_reader(hub, monkeypatch)
    try:
        b = hub.facet("today_home").report(fresh=True)["blocks"]
        assert b["memory"]["state"] == "ok" and b["memory"]["period"] is None and b["memory"]["exact"] is False
        assert [(g["app"], g["count"]) for g in b["memory"]["groups"]] == [("kafka", 2), ("links", 1)]
        assert b["freshness"]["state"] == "ok" and b["freshness"]["apps"] == [] and b["freshness"]["partial"] == {"apps": "unavailable"}
    finally:
        hub.close()
        memory.stop()


def test_the_memory_panels_report_never_holds_the_page(tmp_path, monkeypatch):
    """Just after the Hub starts the report of every app takes longer than a block may wait. «attention» then answers
    with its other sources and says the memory is still being checked, «freshness» reads the memory alone, and the
    next page finds the report that went on being read."""
    memory = _memory()
    hub = make_hub(tmp_path, [memory], extra_apps=["kafka", "writer"])
    _states(monkeypatch, hub, {"writer": "down"})
    _refresh_reader(hub, monkeypatch)
    monkeypatch.setattr(hub.facet("keepalive"), "apps", lambda: ["writer"])
    ks, home = hub.facet("knowledge_status"), hub.facet("today_home")
    slow, release, real_report = threading.Event(), threading.Event(), ks.report

    def cold_report(fresh=False):
        slow.set()
        release.wait(10)                                     # every app is slow to answer: far beyond any block's wait
        return real_report(fresh=True)
    monkeypatch.setattr(ks, "report", cold_report)
    home.knowledge_wait_s = 0.3
    try:
        t0 = time.monotonic()
        first = home.report()
        assert time.monotonic() - t0 < home.block_deadline_s and slow.is_set()      # the report (10 s) held nobody
        b = first["blocks"]
        assert b["attention"]["state"] == "ok" and b["attention"]["partial"] == {"memory": "warming"}
        assert [(i["kind"], i["app"]) for i in b["attention"]["items"]
                if i["kind"] != "operations"] == [("keepalive", "writer")]
        assert b["freshness"]["state"] == "ok" and b["freshness"]["late"] == 2 and len(b["freshness"]["apps"]) == 3
        assert "timeout" not in json.dumps(first["blocks"])
        assert home.report()["cached"] is False              # an answer still waiting for the report is not kept
        release.set()                                        # the read in the background ends
        wait_for(lambda: home._kn_report is not None)
        full = home.report()["blocks"]["attention"]
        assert "partial" not in full and ("memory", "refresh_stale") in [(i["kind"], i["code"]) for i in full["items"]]
        # later the report is slow again: the last one still counts while a new one is read
        release.clear()
        home.cache_ttl_s = 0.0
        again = home.report(fresh=True)["blocks"]["attention"]
        assert "partial" not in again and again["memory_age_s"] >= 0 and len(again["items"]) == len(full["items"])
        release.set()
    finally:
        release.set()
        hub.close()
        memory.stop()


def test_every_app_is_read_at_once_and_the_hub_warms_the_report(tmp_path, monkeypatch):
    slow_apps = [FakeApp(f"app{n}") for n in range(20)]
    hub = make_hub(tmp_path, slow_apps)
    monkeypatch.setattr(hub, "snapshot", lambda: {"apps": [{**a.to_dict(check_icon=False), "state": "running"} for a in hub.apps]})
    ks, home = hub.facet("knowledge_status"), hub.facet("today_home")
    monkeypatch.setattr(ks, "call_tool", lambda *a, **k: {"ok": False, "status": 404, "error": "unknown tool"})
    # nobody gets an answer until the twenty have asked: read in waves, the first wave would wait in vain
    everyone, asked, broken = threading.Barrier(20, timeout=10), set(), []

    def request(app, method, path, timeout=3.0):
        name = app if isinstance(app, str) else getattr(app, "id", str(app))
        if name not in asked:
            asked.add(name)
            try:
                everyone.wait()
            except threading.BrokenBarrierError:
                broken.append(name)
        return 200, {"ok": True}
    monkeypatch.setattr(ks, "request", request)
    try:
        report = ks.report(fresh=True)
        assert report["summary"]["running"] == 20 and report["summary"]["unreachable"] == 0
        assert len(asked) == 20 and not broken, broken
        # the warm-up reads it off the request path; a Hub without its scheduler (a test, a one-off) does not
        assert home._warm_timer is None and home._kn_report is None
        home.warm()
        wait_for(lambda: home._kn_report is not None)
        assert home._knowledge()[0]["summary"]["running"] == 20
    finally:
        hub.close()
        for a in slow_apps:
            a.stop()


def test_history_is_small_bounded_clearable_and_can_be_turned_off(tmp_path, monkeypatch):
    kafka = FakeApp("kafka")
    hub = make_hub(tmp_path, [kafka])
    hub.get("kafka").family["open"] = [{"uri": "hoard://kafka/document/{id}", "path": "/documents/{id}"}]
    _states(monkeypatch, hub, {})
    shown = []
    monkeypatch.setattr(open_uri, "open_window", lambda url, app_id, *a, **k: shown.append(url) or {"ok": True, "mode": "window"})
    server = serve(hub)
    base = hub.config.url
    try:
        home = hub.facet("today_home")
        headers = ui_headers(hub)
        status, opened = http(base + "/api/open", {"uri": "hoard://kafka/document/abc", "title": "Insurance letter"}, headers)
        assert status == 200 and opened["opened"] and shown
        resume = home.report(fresh=True)["blocks"]["resume"]
        item = resume["items"][0]
        assert resume["state"] == "ok" and item["uri"] == "hoard://kafka/document/abc" and item["title"] == "Insurance letter"
        assert item["app"] == "kafka" and item["open"]["exact"] and resume["apps"][0]["id"] == "kafka"
        saved = json.loads((tmp_path / "hubdata" / "today_home.json").read_text(encoding="utf-8"))
        assert set(saved["opened"][0]) == {"uri", "title", "app", "ts"}                    # nothing else, no text
        # an unknown item does not reach the record; a failed open neither
        assert http(base + "/api/open", {"uri": "hoard://nobody/x/1", "title": "x"}, headers)[0] == 404
        assert len(home.report(fresh=True)["blocks"]["resume"]["items"]) == 1
        # reopening moves it to the top and keeps the title; the list is bounded
        for i in range(3):
            home.record_open(f"hoard://kafka/document/n{i}", f"Note {i}", "kafka")
        home.record_open("hoard://kafka/document/abc", None, "kafka")
        assert home._store["opened"][0]["title"] == "Insurance letter" and len(home._store["opened"]) == 4
        for i in range(HISTORY_KEEP + 5):
            home.record_open(f"hoard://kafka/document/m{i}", f"Note {i}", "kafka")
        assert len(home._store["opened"]) == HISTORY_KEEP
        assert home.record_open("javascript:alert(1)", "x", "kafka") is False

        # opening an app through the Hub is noted too
        monkeypatch.setattr(hub, "open", lambda app_id, **k: {"ok": True, "app": app_id})
        assert http(base + "/api/apps/kafka/open", {"mode": "window"}, headers)[0] == 200
        assert home._store["apps"]["kafka"]["count"] >= 2

        # clear and the setting: only the hub's own page; off stops recording and empties the record
        assert http(base + "/api/today/home/history/clear", {})[0] in (401, 403)
        status, cleared = http(base + "/api/today/home/history/clear", {}, headers)
        assert status == 200 and cleared["ok"] and home.report(fresh=True)["blocks"]["resume"]["state"] == "empty"
        home.record_open("hoard://kafka/document/abc", "Insurance letter", "kafka")
        assert http(base + "/api/today/home/settings", {"history": "no"}, headers)[0] == 400
        status, off = http(base + "/api/today/home/settings", {"history": False}, headers)
        assert status == 200 and off["settings"] == {"history": False}
        assert home.report(fresh=True)["blocks"]["resume"] == {"state": "off", "items": [], "apps": []}
        assert http(base + "/api/open", {"uri": "hoard://kafka/document/abc", "title": "x"}, headers)[0] == 200
        assert home._store["opened"] == [] and home._store["apps"] == {}
        # the setting survives a restart of the facet
        assert TodayHomeFacet(hub).settings() == {"history": False}
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        kafka.stop()


def test_route_needs_a_caller_and_tool_is_read_only(tmp_path, monkeypatch):
    hub = make_hub(tmp_path, extra_apps=["kafka"])
    _states(monkeypatch, hub, {"kafka": "down"})
    server = serve(hub)
    try:
        assert http(hub.config.url + "/api/today/home")[0] == 401
        status, page = http(hub.config.url + "/api/today/home?fresh=1", headers=ui_headers(hub))
        assert status == 200 and page["ok"] and page["cached"] is False and page["settings"] == {"history": True}
        tool = next(t for t in catalogue() if t["name"] == "hub_today_home")
        assert tool["annotations"]["readOnlyHint"] is True
        res = tools.call(hub, "hub_today_home", {"fresh": True})
        assert res["ok"] and res["blocks"]["memory"]["reason"] == "memory_missing"
    finally:
        server.shutdown()
        server.server_close()
        hub.close()


def test_operations_alerts_over_http_and_mcp(tmp_path, monkeypatch):
    memory = _memory()
    hub = make_hub(tmp_path, [memory])
    _states(monkeypatch, hub, {})
    _refresh_reader(hub, monkeypatch, {
        "enabled": True, "running": True,
        "background": {"status": "running", "last_wake": "2026-12-09T07:59:59Z"},
    })
    home = hub.facet("today_home")
    now = hub.facet("knowledge_status").clock()
    home.clock = lambda: now
    store = hub.backups
    store._now = lambda: now - 31 * 3600
    origins = hub.backup_source_inventory()["sources"]
    assert store.snapshot(origins, full=True)["ok"]
    with closing(sqlite3.connect(Path(origins[MEMORY_APP]) / "synthetic.db")) as db:
        db.execute("CREATE TABLE sample (body)")
        db.execute("INSERT INTO sample VALUES (zeroblob(2097152))")
        db.commit()
    store.max_sqlite_bytes = 1 << 20
    store._now = lambda: now - 120
    assert store.snapshot(origins, full=True)["sqlite_omitted"] == 1
    store.max_sqlite_bytes = 3 << 20
    store._now = lambda: now
    assert store.snapshot({MEMORY_APP: origins[MEMORY_APP]}, label="nightly")["ok"]
    monkeypatch.setattr(ops_watch.shutil, "disk_usage", lambda _: SimpleNamespace(total=10**12, free=9 * 10**10))
    home._ops.check()
    server = serve(hub)
    try:
        status, response = http(f"{hub.config.url}/api/today/home?fresh=1", headers=ui_headers(hub))
        assert status == 200 and response["ok"]
        expected = {"disk_low", "backup_stale", "backup_incomplete", "backup_same_disk", "refresh_long"}
        items = response["blocks"]["attention"]["items"]
        assert expected <= {i["code"] for i in items}
        incomplete = next(i for i in items if i["code"] == "backup_incomplete")
        assert incomplete["href"] == "#hub/backups" and incomplete["reason_text"]["es"] == "Bases omitidas: 1"
        monkeypatch.setattr(mcp, "_url", lambda: hub.config.url)
        monkeypatch.setattr(mcp, "_token", lambda: Path(hub.config.token_file).read_text(encoding="utf-8").strip())
        monkeypatch.setattr(mcp, "_ensure_hub", lambda: True)
        tool = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "hub_today_home", "arguments": {"fresh": True}}})["result"]
        assert not tool["isError"]
        result = json.loads(tool["content"][0]["text"])
        assert expected <= {i["code"] for i in result["blocks"]["attention"]["items"]}
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        memory.stop()


def test_no_fault_for_the_backups_somebody_turned_off(tmp_path, monkeypatch):
    memory = _memory()
    hub = make_hub(tmp_path, [memory])
    copy = {"then": [{"kind": "hub", "tool": "hub_backup_run", "args": {}}]}
    monkeypatch.setattr(ops_watch, "backup_warnings", lambda *args: [{"code": "backup_stale"}, {"code": "backup_same_disk"},
                                                                     {"code": "disk_low", "volume": "/", "free_bytes": 1}])
    watch, codes = hub.facet("today_home")._ops, lambda: (watch.check(), {w["code"] for w in watch.warnings})[1]
    server = serve(hub)
    try:
        assert "backup_stale" in codes()                                     # nobody has said anything about them yet
        job = hub.jobs.add({"name": "Nightly", "at": "04:00", "enabled": False, **copy})["job"]
        rule = hub.rules.add({"name": "On stop", "when": {"type": "hub.app.stopped"}, "enabled": False, **copy})["rule"]
        assert codes() == {"disk_low"}                                       # off on purpose: the page of the backups says it, and only there
        home, notify = hub.facet("today_home"), hub.facet("notify")
        for warning in ({"code": "backup_stale"}, {"code": "disk_low", "volume": "/"}):
            home._notify_ops(warning)
        home._settle_ops({("disk_low", "/")})                                # and the notice it left is over too
        assert notify.query("SELECT dedupe_key, closed_how FROM notifications WHERE grp = 'operations' ORDER BY id", ()) == [
            ("operations:backup_stale:", "resolved"), ("operations:disk_low:/", "")]
        assert http(f"{hub.config.url}/api/backups", headers=ui_headers(hub))[1]["automatic_off"] is True
        assert hub.jobs.update(job["id"], {"enabled": True})["ok"]
        assert {"backup_stale", "backup_same_disk"} <= codes()
        assert http(f"{hub.config.url}/api/backups", headers=ui_headers(hub))[1]["automatic_off"] is False and rule["enabled"] is False
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        memory.stop()


def test_operations_notifies_once_per_episode(monkeypatch):
    seen = []
    current = [{"code": "backup_stale"}]
    monkeypatch.setattr(ops_watch, "backup_warnings", lambda *args: current.copy())
    hub = SimpleNamespace(backup_source_inventory=lambda: {}, backups=None, facet=lambda _: None,
                          config=SimpleNamespace(jobs_enabled=True, isolated=False))
    settled = []
    watch = ops_watch.OpsWatch(hub, lambda: 0, seen.append, settled.append)
    watch.check()
    watch.check()
    assert seen == current and settled == [{("backup_stale", "")}] * 2
    current.clear()
    watch.check()
    assert settled[-1] == set()
    current.append({"code": "backup_stale"})
    watch.check()
    assert seen == current * 2


@pytest.mark.parametrize("width", [1440, 390])
def test_front_page_in_a_browser(tmp_path, width, monkeypatch):
    browser_api = pytest.importorskip("playwright.sync_api")
    release_memory = threading.Event()

    def recent(args):
        if width == 390 and args.get("since") == "24h":
            release_memory.wait(3)
        return _recent(args)

    memory, kafka = _memory(recent=recent), FakeApp("kafka")
    hub = make_hub(tmp_path, [memory, kafka], extra_apps=["links", "writer", "people"])
    hub.get("kafka").family["open"] = [{"uri": "hoard://kafka/document/{id}", "path": "/documents/{id}"}]
    hub.get("links").launchable = True
    _states(monkeypatch, hub, {"links": "down", "writer": "down", "people": "down"})
    _refresh_reader(hub, monkeypatch)
    home = hub.facet("today_home")
    home._ops.check()
    monkeypatch.setattr(hub.facet("keepalive"), "apps", lambda: ["writer"])
    shots = Path(os.environ["HUB_FIN_SHOTS"]) if os.environ.get("HUB_FIN_SHOTS") else None
    shown, started = [], []
    monkeypatch.setattr(open_uri, "open_window", lambda url, app_id, *a, **k: shown.append((app_id, url)) or {"ok": True, "mode": "window"})
    monkeypatch.setattr(hub, "start", lambda app_id, wait=True, **k: started.append(app_id) or {"ok": True, "app": app_id})
    server = serve(hub)
    try:
        with browser_api.sync_playwright() as p:
            try:
                browser = p.chromium.launch(channel="chrome", headless=True)
            except browser_api.Error as exc:
                if "distribution" in str(exc) and "not found" in str(exc):
                    pytest.skip("Chrome is not installed")
                raise
            try:
                page = browser.new_page(viewport={"width": width, "height": 900}, locale="es-ES")
                errors = watch_console(page)
                page.goto(ui_url(hub, "/#hub/home"))
                cards = page.locator("#hub-landing .ht-card")
                if width == 390:
                    page.locator('.ht-card[data-block="apps"][data-state="ok"]').wait_for()
                    assert page.locator('.ht-card[data-block="memory"]').get_attribute("data-state") == "loading"
                    release_memory.set()
                page.locator('.ht-card[data-block="memory"][data-state="ok"]').wait_for()
                assert cards.count() == 5
                def shot(name):
                    if shots:
                        shots.mkdir(parents=True, exist_ok=True)
                        page.screenshot(path=str(shots / f"today-{width}-{name}.png"), full_page=True)

                memory_card = page.locator('.ht-card[data-block="memory"]')
                assert "Insurance letter" in memory_card.inner_text() and "sitio exacto" in memory_card.inner_text()
                # What was opened is kept in Search, where one goes to find it again: the machine's page has only the machine.
                assert page.locator('.ht-card[data-block="resume"]').count() == 0
                resume = page.locator('#tab-search .ht-card[data-block="resume"]')

                def left_off(*titles):
                    page.evaluate("location.hash = '#hub/search'")
                    resume.wait_for()
                    for title in titles:
                        resume.locator(".ht-main", has_text=title).wait_for()
                    if not titles:
                        resume.locator(".ht-empty").wait_for()
                    page.evaluate("location.hash = '#hub/home'")
                    memory_card.locator(".ht-row").first.wait_for()

                left_off()          # nothing opened yet
                # The last 24 hours by default: the window's count and types, each app with the memory's own count,
                # each item new or changed and how long ago.
                assert memory_card.locator('.ht-period-btn[aria-pressed="true"]').inner_text() == "24 h"
                summary = " ".join(memory_card.locator(".ht-summary").inner_text().split())
                assert summary.startswith("3 elementos en las últimas 24 horas") and "2 documentos" in summary
                assert memory_card.locator(".ht-group", has_text="Kafka's Hoard").locator(".ht-group-count").inner_text() == "2"
                letter = memory_card.locator(".ht-row", has_text="Insurance letter")
                assert letter.locator(".ht-tag.is-new").inner_text() == "nuevo" and letter.locator(".ht-when").inner_text()
                assert memory_card.locator(".ht-row", has_text="Water bill").locator(".ht-tag.is-changed").inner_text() == "cambiado"
                assert memory_card.locator(".ht-memory-page").count() == 1          # only the item whose app declares no place (Links)
                fresh_card = page.locator('.ht-card[data-block="freshness"]')
                fresh_card.locator(".ht-app-fresh").first.wait_for()
                assert "atrasada" in fresh_card.inner_text()
                # ... and the last write of each app, with the one whose import failed marked.
                assert "última escritura por aplicación" in fresh_card.inner_text().lower()      # a group heading (shown in capitals)
                late = fresh_card.locator(".ht-app-fresh.is-bad")
                assert late.count() == 1 and "Links" in late.inner_text() and "importación fallida" in late.inner_text()
                assert "último dato hace" in fresh_card.locator(".ht-app-fresh", has_text="Kafka's Hoard").inner_text()
                shot("24h")
                if width == 390:
                    def fail_memory(route):
                        if "block=memory" in route.request.url:
                            route.fulfill(json={"ok": False})
                        else:
                            route.continue_()

                    page.route("**/api/today/home?**", fail_memory)
                    page.locator(".hub-today-stamp", has_text="Actualizado").wait_for()
                    page.locator(".hub-today-refresh").click()
                    page.locator('.ht-card[data-block="memory"][data-stale="true"]').wait_for()
                    assert "Sin actualizar" in memory_card.inner_text() and "Insurance letter" in memory_card.inner_text()
                    page.unroute("**/api/today/home?**", fail_memory)
                # Seven days: more items, the count beyond what is listed, and an item whose app has no place for it
                # offers the memory's own page.
                memory_card.locator('.ht-period-btn[data-period="7d"]').click()
                memory_card.locator(".ht-row", has_text="Marta, the adjuster").wait_for()
                assert memory_card.locator('.ht-period-btn[aria-pressed="true"]').inner_text() == "7 días"
                assert " ".join(memory_card.locator(".ht-summary").inner_text().split()).startswith("10 elementos en los últimos 7 días")
                assert memory_card.locator(".ht-group", has_text="Kafka's Hoard").locator(".ht-group-count").inner_text() == "8"
                assert "y 4 más" in memory_card.inner_text()
                assert page.evaluate("localStorage.getItem('hub.today.period')") == "7d"
                marta = memory_card.locator(".ht-row", has_text="Marta, the adjuster")
                assert marta.locator(".ht-memory-page").inner_text() == "Ver en la memoria"
                shot("7d")
                marta.locator(".ht-memory-page").click()
                wait_for(lambda: shown)
                assert shown[-1] == ("mopple", hub.get("mopple").url.rstrip("/") + "/item?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7")
                shown.clear()
                memory_card.locator('.ht-period-btn[data-period="24h"]').click()
                memory_card.locator(".ht-row", has_text="Marta, the adjuster").wait_for(state="detached")
                attention = page.locator('.ht-card[data-block="attention"]')
                assert "Ver las 7" in attention.inner_text() and attention.locator(".is-bad").count() == 4      # the first ones here, and all of them in Averías
                whole = browser.new_page(locale="es-ES")
                whole.goto(ui_url(hub, "/#hub/faults"))
                whole.locator("#tab-faults", has_text="No hay una copia completa de las últimas 30 h").wait_for()
                assert "Writer" in whole.locator("#tab-faults").inner_text()
                assert "El almacén de copias comparte unidad con los datos" in whole.locator("#tab-faults").inner_text()
                whole.close()
                # what was opened in the memory is also «where you left off»
                left_off("Marta, the adjuster")
                if width < 600:
                    box = page.locator("#hub-landing .hub-today").bounding_box()
                    assert box["x"] >= 0 and box["x"] + box["width"] <= width

                # Keyboard: focus the first new item and open it with Enter; it shows up in «Seguir donde lo dejaste».
                memory_card.locator(".ht-main", has_text="Insurance letter").focus()
                page.keyboard.press("Enter")
                wait_for(lambda: shown)
                assert shown[-1][0] == "kafka" and shown[-1][1].endswith("/documents/abc")
                left_off("Insurance letter")

                # A stopped app's item asks first; Escape cancels, the confirm button starts it and opens.
                guide = memory_card.locator(".ht-main", has_text="Garden guide")
                guide.focus()
                page.keyboard.press("Enter")
                confirm = memory_card.locator(".ht-row.is-confirm")
                confirm.wait_for()
                page.keyboard.press("Escape")
                confirm.wait_for(state="detached")
                assert not started
                memory_card.locator(".ht-main", has_text="Garden guide").click()
                memory_card.locator(".ht-yes").click()
                wait_for(lambda: started)
                assert started == ["links"]

                # Clear the history (confirmed inline), then turn it off.
                page.evaluate("location.hash = '#hub/search'")
                resume.locator(".ht-clear").click()
                resume.locator(".ht-yes").click()
                resume.locator(".ht-empty").wait_for()
                resume.locator(".ht-switch input").uncheck()
                resume.locator(".ht-note", has_text="apagado").wait_for()
                assert hub.facet("today_home").settings() == {"history": False}
                page.evaluate("location.hash = '#hub/home'")

                # The memory goes down: the page stays, the card says why.
                _states(monkeypatch, hub, {"links": "down", "writer": "down", "people": "down", "mopple": "down"})
                page.locator(".hub-today-refresh").click()
                page.locator('.ht-card[data-block="memory"][data-state="unavailable"]').wait_for()
                down = page.locator('.ht-card[data-block="memory"]')
                assert "no está en marcha" in down.inner_text()
                # ... and it keeps its last good answer, saying how old it is, next to the reason.
                assert down.get_attribute("data-stale") == "true"
                stale_note = down.locator(".ht-stale").inner_text()
                assert stale_note.startswith("Sin actualizar · dato de ") and "no está en marcha" in stale_note
                assert down.locator(".ht-row", has_text="Insurance letter").count() == 1
                shot("stale")
                assert page.locator('.ht-card[data-block="apps"][data-state="ok"]').count() == 1
                assert errors == []
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        memory.stop()
        kafka.stop()


def test_the_way_back_to_where_an_item_was_opened(tmp_path, monkeypatch):
    """Opening from a Hub page keeps where it came from (the page's address with its query, filters and row): «Hoy»
    and hub_return_point give the way back; anything that is not a Hub page address is dropped."""
    kafka = FakeApp("kafka")
    hub = make_hub(tmp_path, [kafka])
    hub.get("kafka").family["open"] = [{"uri": "hoard://kafka/document/{id}", "path": "/documents/{id}"}]
    _states(monkeypatch, hub, {})
    monkeypatch.setattr(open_uri, "open_window", lambda url, app_id, *a, **k: {"ok": True, "mode": "window"})
    server = serve(hub)
    try:
        home, headers = hub.facet("today_home"), ui_headers(hub)
        origin = {"view": "search", "hash": "#hub/search?q=factura+agua&app=kafka&sel=hoard%3A%2F%2Fkafka%2Fdocument%2Fabc",
                  "label": "factura agua"}
        status, _ = http(hub.config.url + "/api/open", {"uri": "hoard://kafka/document/abc", "title": "Water bill",
                                                        "origin": origin}, headers)
        assert status == 200
        item = home.report(fresh=True)["blocks"]["resume"]["items"][0]
        assert item["origin"] == origin
        back = tools.call(hub, "hub_return_point", {"uri": "hoard://kafka/document/abc#p.2"})
        assert back["found"] and back["origin"]["hash"] == origin["hash"] and back["url"] == hub.config.url.rstrip("/") + "/" + origin["hash"]
        assert tools.call(hub, "hub_return_point", {})["uri"] == "hoard://kafka/document/abc"
        assert http(hub.config.url + "/api/today/return?uri=hoard%3A%2F%2Fkafka%2Fdocument%2Fabc")[0] == 401
        assert http(hub.config.url + "/api/today/return?uri=hoard%3A%2F%2Fkafka%2Fdocument%2Fabc", headers=headers)[1]["found"]
        # opened again from Hoy (no origin): the way back stays
        home.record_open("hoard://kafka/document/abc", None, "kafka")
        assert home._store["opened"][0]["origin"] == origin
        # only the Hub's own page addresses are kept
        for bad in ({"hash": "javascript:alert(1)"}, {"hash": "https://example.invalid/"}, {"hash": "#hub/x y"}, "nope"):
            home.record_open("hoard://kafka/document/zz", "x", "kafka", bad)
            assert "origin" not in home._store["opened"][0]
        assert tools.call(hub, "hub_return_point", {"uri": "hoard://kafka/document/none"}) == {
            "ok": True, "found": False, "uri": "hoard://kafka/document/none"}
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        kafka.stop()


def test_activity_opens_what_changed_and_leaves_out_what_was_only_looked_at(tmp_path):
    kafka = FakeApp("kafka")
    hub = make_hub(tmp_path, [kafka])
    try:
        for kind, uri, title in [("kafka.document.added", "hoard://kafka/document/1", "Old name"), ("kafka.document.opened", "hoard://kafka/document/9", "Seen"),
                                 ("agent.call", "hoard://kafka/document/8", "Plumbing"), ("kafka.document.deleted", "hoard://kafka/document/7", "Gone"),
                                 ("kafka.document.updated", "hoard://kafka/document/1#page:2", "Water bill")]:
            hub.events.emit(kind, {"uri": uri, "title": title}, source="kafka")
        hub.events.emit("kafka.document.added", {"title": "no address"}, source="kafka")
        things = hub.facet("today_home").report(fresh=True)["blocks"]["activity"]["things"]
        assert [(t["uri"], t["title"], t["type"], t["app"]) for t in things] == [("hoard://kafka/document/1", "Water bill", "kafka.document.updated", "kafka")]
        assert things[0]["open"]["app"] == "kafka" and things[0]["ts"] > 0
        materials, look = hub.facet("materials"), hub.facet("materials").look                       # an event with the address alone: its name is asked for
        materials.look = lambda uri, **kw: {"title": "Water bill of June"} if uri.endswith("/3") else look(uri, **kw)
        hub.events.emit("kafka.document.updated", {"uri": "hoard://kafka/document/3"}, source="kafka")
        assert hub.facet("today_home").report(fresh=True)["blocks"]["activity"]["things"][0]["title"] == "Water bill of June"
    finally:
        hub.close()
        kafka.stop()


def test_an_app_at_rest_in_the_app_host_is_counted_apart(tmp_path, monkeypatch):
    hub = make_hub(tmp_path, [], extra_apps=["kafka", "cicero", "dorian"])
    real = hub.snapshot
    state = {"kafka": {"state": "running", "asleep": True}, "cicero": {"state": "running", "asleep": False}, "dorian": {"state": "down"}}
    monkeypatch.setattr(hub, "snapshot", lambda: {**real(), "apps": [{**a.to_dict(check_icon=False), **state[a.id]} for a in hub.apps]})
    try:
        block = hub.facet("today_home").report("apps")["blocks"]["apps"]
    finally:
        hub.close()
    assert block["state"] == "ok", block
    assert block["counts"] == {"running": 1, "asleep": 1, "stopped": 1, "elsewhere": 0, "total": 3}
    assert {s["id"]: s["bucket"] for s in block["shortcuts"]} == {"kafka": "asleep", "cicero": "running", "dorian": "stopped"}


@pytest.mark.parametrize("kind, inner", [("trace.span", True), ("things.changed", True), ("hub.summary.changed", True), ("digest.item", True),
                                         ("notify.held", True), ("faustus.turn.completed", True), ("kafka.document.changed", False),
                                         ("hub.app.started", False), ("mail.received", False)])
def test_what_only_moves_the_screens_is_not_a_change_in_your_things(kind, inner):
    assert internal_event(kind) is inner
