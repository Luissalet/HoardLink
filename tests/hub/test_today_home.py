"""«Hoy», the Hub's front page (facet today_home): each block from its source, blocks that fail alone, the small
record of what was opened (bounded, no text, can be cleared and turned off), the routes and the tool, and the cards
in a real browser at desktop and phone widths."""
from __future__ import annotations

import calendar
import json
import time

import pytest

from hoard_link.hub import open_uri, tools
from hoard_link.hub.facets import catalogue
from hoard_link.hub.today_home import HISTORY_KEEP, RECENT_TOOL, TodayHomeFacet

from ._hub_fakes import FakeApp, http, make_hub, serve, ui_headers, ui_url, wait_for

RECENT = [
    {"uri": "hoard://kafka/document/abc", "kind": "document", "title": "Insurance letter", "by_app": "kafka",
     "recorded_from": "2026-12-09T08:10:00+00:00"},
    {"uri": "hoard://kafka/document/def", "kind": "document", "title": "Water bill", "by_app": "kafka",
     "recorded_from": "2026-12-09T07:00:00+00:00"},
    {"uri": "hoard://links/document/article-9", "kind": "article", "title": "Garden guide", "by_app": "links",
     "recorded_from": "2026-12-08T21:00:00+00:00"},
    {"uri": "not a uri", "title": "ignored"},
]
REFRESH = {"enabled": True, "running": False, "sources": [
    {"name": "kafka-documents", "every_hours": 6, "last_ok": "2026-12-09T06:00:00+00:00",
     "last_run": {"ok": True, "finished": "2026-12-09T06:00:00+00:00", "summary": {"status": "complete"}}},
    {"name": "links-articles", "every_hours": 24, "last_ok": "2026-11-20T06:00:00+00:00",
     "last_run": {"ok": True, "finished": "2026-11-20T06:00:00+00:00"}},
    {"name": "people-cards", "every_hours": 24, "last_ok": None,
     "last_run": {"ok": False, "error": "source folder missing"}},
]}


def _memory(with_listing=True, calls=None):
    tools_ = [{"name": "mopple_recall", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}]
    handlers = {"mopple_recall": lambda a: {"ok": True, "hits": []}}
    if with_listing:
        tools_.append({"name": RECENT_TOOL, "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}})
        handlers[RECENT_TOOL] = lambda a: {"ok": True, "items": RECENT[: a.get("limit", 40)]}
    return FakeApp("mopple", tools_, handlers)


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
    try:
        home = hub.facet("today_home")
        out = home.report(fresh=True)
        b = out["blocks"]
        assert out["ok"] and set(b) == {"attention", "memory", "freshness", "resume", "apps", "activity"}

        # Novedades: grouped by app, newest first as the memory gave them, each resolved by «Abrir por URI».
        assert memory.calls[-1]["name"] == RECENT_TOOL
        assert memory.calls[-1]["arguments"] == {"limit": 40, "order_by": "recorded_from"}
        groups = {g["app"]: g for g in b["memory"]["groups"]}
        assert b["memory"]["state"] == "ok" and list(groups) == ["kafka", "links"] and b["memory"]["count"] == 3
        first = groups["kafka"]["items"][0]
        assert first["title"] == "Insurance letter" and first["when"].startswith("2026-12-09T08:10")
        assert first["open"]["exact"] is True and first["open"]["action"] == "open"
        assert groups["links"]["items"][0]["open"]["action"] == "start"          # stopped and startable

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

        # Aplicaciones: running / stopped / on another machine.
        counts = b["apps"]["counts"]
        assert counts == {"running": 2, "stopped": 3, "elsewhere": 1, "total": 6}
        assert [s["id"] for s in b["apps"]["shortcuts"]][:3] == ["kafka", "writer", "spark"]     # keep-alive first

        # Actividad: counts of types per app, never the event data.
        act = b["activity"]
        assert act["state"] == "ok" and act["apps"][0]["app"] == "kafka" and act["apps"][0]["total"] == 2
        assert act["apps"][0]["types"] == [{"type": "kafka.document.added", "count": 2}]
        assert "never shown" not in json.dumps(out) and "private title" not in json.dumps(out)

        assert b["resume"]["state"] == "empty"
        assert home.report()["cached"] is True
    finally:
        hub.close()
        memory.stop()
        kafka.stop()


def test_memory_without_listing_down_and_failing_blocks_alone(tmp_path, monkeypatch):
    memory = _memory(with_listing=False)
    hub = make_hub(tmp_path, [memory], extra_apps=["kafka"])
    _states(monkeypatch, hub, {})
    try:
        home = hub.facet("today_home")
        b = home.report(fresh=True)["blocks"]
        assert b["memory"] == {"state": "unsupported", "reason": "no_listing", "tool": RECENT_TOOL}
        asked = len(memory.calls)
        assert home.report(fresh=True)["blocks"]["memory"]["reason"] == "no_listing"
        assert len(memory.calls) == asked                              # not asked again for ten minutes

        _states(monkeypatch, hub, {"mopple": "down"})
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
        assert b["activity"] == {"state": "unavailable", "reason": "timeout"}
        assert b["apps"]["state"] == "unavailable" and b["apps"]["reason"] == "error" and "ZeroDivision" in b["apps"]["error"]
        assert b["resume"]["state"] == "empty" and b["memory"]["reason"] == "memory_down"
    finally:
        hub.close()
        memory.stop()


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


@pytest.mark.parametrize("width", [1440, 390])
def test_front_page_in_a_browser(tmp_path, width, monkeypatch):
    browser_api = pytest.importorskip("playwright.sync_api")
    memory, kafka = _memory(), FakeApp("kafka")
    hub = make_hub(tmp_path, [memory, kafka], extra_apps=["links", "writer"])
    hub.get("kafka").family["open"] = [{"uri": "hoard://kafka/document/{id}", "path": "/documents/{id}"}]
    hub.get("links").launchable = True
    _states(monkeypatch, hub, {"links": "down", "writer": "down"})
    _refresh_reader(hub, monkeypatch)
    monkeypatch.setattr(hub.facet("keepalive"), "apps", lambda: ["writer"])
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
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
                page.goto(ui_url(hub, "/#hub/home"))
                cards = page.locator(".hub-today .ht-card")
                page.locator('.ht-card[data-block="memory"][data-state="ok"]').wait_for()
                assert cards.count() == 6
                assert page.locator("#hub-today-title").inner_text() in ("Buenos días", "Buenas tardes", "Buenas noches")
                memory_card = page.locator('.ht-card[data-block="memory"]')
                assert "Insurance letter" in memory_card.inner_text() and "sitio exacto" in memory_card.inner_text()
                assert "atrasada" in page.locator('.ht-card[data-block="freshness"]').inner_text()
                assert "Writer" in page.locator('.ht-card[data-block="attention"]').inner_text()
                assert page.locator('.ht-card[data-block="resume"] .ht-empty').count() == 1
                if width < 600:
                    box = page.locator(".hub-today").bounding_box()
                    assert box["x"] >= 0 and box["x"] + box["width"] <= width

                # Keyboard: focus the first new item and open it with Enter; it shows up in «Seguir donde lo dejaste».
                memory_card.locator(".ht-main", has_text="Insurance letter").focus()
                page.keyboard.press("Enter")
                wait_for(lambda: shown)
                assert shown[-1][0] == "kafka" and shown[-1][1].endswith("/documents/abc")
                page.locator('.ht-card[data-block="resume"] .ht-main', has_text="Insurance letter").wait_for()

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
                resume = page.locator('.ht-card[data-block="resume"]')
                resume.locator(".ht-clear").click()
                resume.locator(".ht-yes").click()
                resume.locator(".ht-empty").wait_for()
                resume.locator(".ht-switch input").uncheck()
                resume.locator(".ht-note", has_text="apagado").wait_for()
                assert hub.facet("today_home").settings() == {"history": False}

                # The memory goes down: the page stays, the card says why.
                _states(monkeypatch, hub, {"links": "down", "writer": "down", "mopple": "down"})
                page.locator(".hub-today-refresh").click()
                page.locator('.ht-card[data-block="memory"][data-state="unavailable"]').wait_for()
                assert "no está en marcha" in page.locator('.ht-card[data-block="memory"]').inner_text()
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
