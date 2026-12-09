"""Manifest freshness: an edited faustus-plugin.json is noticed without restarting the Hub, a broken one never replaces
the good reading, and the read-only view and the explicit reload work over HTTP and as tools."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from hoard_link.hub import tools
from hoard_link.hub.manifest_watch import ManifestWatch, parse_error, signature

from ._hub_fakes import http, make_hub, serve

OPEN = [{"uri": "hoard://kafka/document/{id}", "path": "/documents/{id}"}]


def _manifest(hub, app_id="kafka") -> Path:
    return Path(hub.get(app_id).manifest_path)


def _edit(path: Path, change) -> None:
    raw = json.loads(path.read_text(encoding="utf-8"))
    change(raw)
    path.write_text(json.dumps(raw), encoding="utf-8")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))      # a later mtime on coarse file systems


def _add_open(raw):
    raw.setdefault("x-family", {})["open"] = OPEN


def test_an_edited_manifest_is_read_again_when_the_check_is_due(tmp_path, caplog):
    hub = make_hub(tmp_path, extra_apps=["kafka", "links"])
    try:
        now = [1000.0]
        watch = hub.manifests
        watch.clock = lambda: now[0]
        watch._last_check = now[0]
        old = hub.get("kafka")
        assert "open" not in old.family
        _edit(_manifest(hub), _add_open)
        assert "open" not in hub.get("kafka").family                 # not due yet: no disk access per call
        now[0] += watch.interval_s + 1
        caplog.set_level(logging.INFO, logger="hoard_hub.manifests")
        assert hub.get("kafka").family["open"] == OPEN                 # the call that found it due reloaded it
        assert hub.get("links") is not None and hub.get("kafka") is not old
        assert any("manifest of kafka reloaded" in r.getMessage() for r in caplog.records)
        events = hub.events.query(type="hub.manifest.reloaded", limit=5)
        assert events and events[0]["data"]["apps"] == ["kafka"]
        row = next(r for r in tools.call(hub, "hub_manifests", {})["manifests"] if r["app"] == "kafka")
        assert row["reloads"] == 1 and row["size"] == _manifest(hub).stat().st_size and "error" not in row
    finally:
        hub.close()


def test_open_uri_rereads_the_manifest_when_no_pattern_matches(tmp_path):
    hub = make_hub(tmp_path, extra_apps=["kafka"])
    try:
        assert tools.call(hub, "hub_open_uri", {"uri": "hoard://kafka/document/7"})["reason"] == "no_pattern"
        _edit(_manifest(hub), _add_open)
        res = tools.call(hub, "hub_open_uri", {"uri": "hoard://kafka/document/7"})
        assert res["reason"] == "pattern" and res["exact"] and res["url"].endswith("/documents/7")
    finally:
        hub.close()


def test_a_broken_manifest_keeps_the_last_good_reading(tmp_path, caplog):
    hub = make_hub(tmp_path, extra_apps=["kafka"])
    try:
        path = _manifest(hub)
        good = path.read_text(encoding="utf-8")
        before = hub.get("kafka")
        path.write_text(good[: len(good) // 2], encoding="utf-8")       # half written
        caplog.set_level(logging.WARNING, logger="hoard_hub.manifests")
        res = tools.call(hub, "hub_reload_manifests", {})
        assert res["ok"] and res["reloaded"] == [] and res["errors"][0]["app"] == "kafka"
        assert "invalid JSON" in res["errors"][0]["error"] and hub.get("kafka") is before
        tools.call(hub, "hub_reload_manifests", {})                    # same broken file: logged once, not twice
        assert sum("manifest of kafka not reloaded" in r.getMessage() for r in caplog.records) == 1
        path.write_text(json.dumps({"id": "kafka"}), encoding="utf-8")    # valid JSON, no app block
        res = tools.call(hub, "hub_reload_manifests", {})
        assert res["reloaded"] == [] and hub.get("kafka") is before and "no usable" in res["errors"][0]["error"]
        raw = json.loads(good)
        _add_open(raw)
        path.write_text(json.dumps(raw), encoding="utf-8")
        res = tools.call(hub, "hub_reload_manifests", {})
        assert res["reloaded"] == ["kafka"] and res["errors"] == [] and hub.get("kafka").family["open"] == OPEN
        assert tools.call(hub, "hub_reload_manifests", {})["reloaded"] == []          # idempotent
    finally:
        hub.close()


def test_full_reload_finds_new_apps_and_restart_rechecks(tmp_path, monkeypatch):
    from .conftest import free_port, write_manifest
    hub = make_hub(tmp_path, extra_apps=["kafka"])
    try:
        write_manifest(tmp_path / "apps" / "Newcomer", "newcomer", free_port())
        res = tools.call(hub, "hub_reload_manifests", {"full": True})
        assert res["added"] == ["newcomer"] and hub.get("newcomer") is not None
        _edit(_manifest(hub), lambda raw: raw.update(purpose="Edited purpose."))
        monkeypatch.setattr(hub, "_restart", lambda app_id, automatic=False: {"ok": True, "app": app_id})
        assert hub.restart("kafka")["ok"]
        assert hub.get("kafka").purpose == "Edited purpose."
    finally:
        hub.close()


def test_derived_views_are_dropped(tmp_path):
    hub = make_hub(tmp_path, extra_apps=["kafka"])
    try:
        knowledge = hub.facet("knowledge_status")
        knowledge._cache = (0.0, {"stale": True})
        search = hub.facet("search")
        search._catalogue["kafka"] = (0.0, [], "")
        epoch = hub._snapshot_epoch
        _edit(_manifest(hub), _add_open)
        assert hub.check_manifests(["kafka"]) == ["kafka"]
        assert knowledge._cache is None and "kafka" not in search._catalogue and hub._snapshot_epoch is not epoch
    finally:
        hub.close()


def test_routes_need_a_known_caller(tmp_path):
    hub = make_hub(tmp_path, extra_apps=["kafka"])
    server = serve(hub)
    base = hub.config.url
    try:
        assert http(base + "/api/manifests")[0] == 401
        status, body = http(base + "/api/manifests", headers={"Authorization": "Bearer token-kafka"})
        assert status == 200 and {r["app"] for r in body["manifests"]} == {"kafka"}
        assert http(base + "/api/manifests/reload", {})[0] == 401
        assert http(base + "/api/manifests/reload", {}, {"Authorization": "Bearer token-kafka"})[0] == 403
        status, body = http(base + "/api/manifests/reload", {}, {"Authorization": "Bearer " + hub.token})
        assert status == 200 and body["reloaded"] == []
    finally:
        server.shutdown()
        server.server_close()
        hub.close()


def test_watch_helpers(tmp_path):
    path = tmp_path / "m.json"
    assert signature(str(path)) is None and parse_error(str(path)).startswith("cannot read")
    path.write_text("[1]", encoding="utf-8")
    assert parse_error(str(path)) == "not a JSON object"
    path.write_text("{}", encoding="utf-8")
    assert parse_error(str(path)) == "" and signature(str(path))[1] == 2
    watch = ManifestWatch(lambda _id: (True, ""), lambda: [], enabled=False)
    assert watch.reload()["ok"] is False and watch.maybe_check() == [] and watch.check() == []