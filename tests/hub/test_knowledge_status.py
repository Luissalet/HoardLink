"""Central memory panel (facet knowledge_status): normalising each status variant, the order of the reads, an app
that is stopped, without a block, failing or too slow, the central memory's refresh and vectors, the cache, the HTTP
route, the tool and the page in a real browser."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import pytest

from hoard_link.hub import tools
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub
from hoard_link.hub.knowledge_status import (KnowledgeStatusFacet, absorbed_host, declared_paths, find_block,
                                             host_modules, normalise_lane, normalise_refresh, normalise_vectors,
                                             probe_app, snake)

from ._hub_fakes import _QuietServer, http, serve, ui_headers, watch_console
from .conftest import free_port, write_manifest

NOW = 1_800_000_000.0          # a fixed "now" for the refresh ages


def iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


class Toy:
    """A toy app: ``routes`` maps a GET path to a body (or ``(status, body)``), ``tools`` a tool name to its result.
    ``/api/health`` always carries the service name the hub checks. Every request is recorded in ``hits``."""

    def __init__(self, app_id: str, routes: dict[str, Any] | None = None, tools_: dict[str, Any] | None = None,
                 delay: float = 0.0):
        self.app_id, self.routes, self.tools, self.delay = app_id, routes or {}, tools_ or {}, delay
        self.hits: list[tuple[str, str, Any]] = []
        self.port = free_port()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D102
                pass

            def _json(self, payload: Any, status: int = 200) -> None:
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                path = self.path.split("?")[0]
                outer.hits.append(("GET", path, None))
                if outer.delay:
                    time.sleep(outer.delay)
                value = outer.routes.get(path)
                if path == "/api/health":
                    value = value if value is not None else {}
                    status, body = value if isinstance(value, tuple) else (200, value)
                    return self._json({"service": f"{outer.app_id}-hoard", **body}, status)
                if value is None:
                    return self._json({"detail": "Not Found"}, 404)
                status, body = value if isinstance(value, tuple) else (200, value)
                return self._json(body, status)

            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                outer.hits.append(("POST", self.path, body))
                if self.path != "/api/agent/call" or body.get("name") not in outer.tools:
                    return self._json({"error": "unknown tool"}, 404)
                return self._json(outer.tools[body["name"]])

        self.server = _QuietServer(("127.0.0.1", self.port), H)
        self.server.daemon_threads = True
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.05), daemon=True).start()

    def count(self, method: str, path: str) -> int:
        return sum(1 for m, p, _ in self.hits if m == method and p == path)

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def family_hub(tmp_path: Path, toys: list[Toy], status_tools: dict[str, str] | None = None,
               missing: tuple[str, ...] = (), families: dict[str, dict] | None = None) -> Hub:
    root = tmp_path / "apps"
    for toy in toys:
        fam = dict((families or {}).get(toy.app_id) or {})
        if toy.app_id in (status_tools or {}):
            fam["status_tool"] = status_tools[toy.app_id]
        extra = {"x-family": fam} if fam else None
        folder = write_manifest(root / f"{toy.app_id.title()} Hoard", toy.app_id, toy.port, extra=extra)
        (folder / "data").mkdir(exist_ok=True)
        (folder / "data" / "mcp-token").write_text(f"token-{toy.app_id}", encoding="utf-8")
    for app_id in missing:                     # registered, nothing listening
        write_manifest(root / f"{app_id.title()} Hoard", app_id, free_port())
    cfg = HubConfig(port=free_port(), data_dir=str(tmp_path / "hubdata"), roots=[str(root)], icon_dirs=[],
                    faustus_urls=["http://127.0.0.1:1"], jobs_enabled=False)
    return Hub(cfg)

# ---- normalising the variants ---------------------------------------------------------------------------

def test_snake_and_aliases():
    assert snake("meanOverlap") == "mean_overlap" and snake("lastFallbackReason") == "last_fallback_reason"
    assert snake("knowledgeBackend") == "knowledge_backend" and snake("mopple-lanes") == "mopple_lanes"
    assert snake("reachable") == "mopple_reachable" and snake("served_by_mopple") == "served_by_mopple"


def test_find_block_variants_and_lookalikes():
    snake_block = {"backend": "shadow", "effective": "shadow", "comparisons": 4, "mean_overlap": 0.75}
    assert find_block({"service": "x", "knowledge": snake_block}) == ("knowledge", snake_block)
    camel = {"backend": "mopple", "meanOverlap": 0.5, "lastError": ""}
    assert find_block({"knowledgeBackend": camel}) == ("knowledge_backend", camel)
    lanes = {"notes": {"backend": "mopple"}, "docs": {"backend": "local"}}
    assert find_block({"mopple_lanes": lanes}) == ("mopple_lanes", lanes)
    assert find_block({"status": {"knowledge": snake_block}}) == ("knowledge", snake_block)          # one level down
    assert find_block({"ok": True, "tool": "t", "result": {"knowledge": snake_block}}) == ("knowledge", snake_block)
    assert find_block({"knowledge": "shadow"}) == ("knowledge", "shadow")
    # not blocks: the family outbox counter, an unrelated knowledge list, nothing at all
    assert find_block({"hoard_link": {"know": {"pending": 2}}, "knowledge": {"stores": 3}}) is None
    assert find_block({"knowledge": ["notes", "docs"]}) is None
    assert find_block({"service": "x"}) is None and find_block(None) is None and find_block("text") is None


@pytest.mark.parametrize("raw, says", [
    ({"backend": "mopple", "comparisons": 0, "served_by_mopple": 0, "fallbacks": 0}, "unused"),
    ({"backend": "shadow", "comparisons": 5, "mean_overlap": 0.02}, "few"),
    ({"backend": "shadow", "comparisons": 37, "mean_overlap": 0.02}, "low"),
    ({"backend": "shadow", "comparisons": 37, "mean_overlap": 0.28, "mean_local_recall": 0.6}, "partial"),
    ({"backend": "shadow", "comparisons": 37, "mean_overlap": 0.5, "mean_local_recall": 0.95}, "ready"),
    ({"backend": "mopple", "comparisons": 3, "served_by_mopple": 40, "mean_overlap": 0.1}, None),
    ({"backend": "local", "comparisons": 0}, None),
])
def test_each_lane_says_what_its_figures_mean(raw, says):
    assert normalise_lane(raw)["verdict"] == says


def test_normalise_lane_common_shape():
    lane = normalise_lane({"backend": "Mopple", "effective": "mopple", "comparisons": "12", "meanOverlap": 0.81234567,
                           "mean_local_recall": 0.9, "errors": 2, "lastError": "  read   timed out ", "reachable": False,
                           "dropped": 1, "read": {"servedByMopple": 30, "fallbacks": 3, "last_fallback_reason": "empty",
                                                  "local_only": 4, "last_mopple_ms": 41.5}})
    assert lane["stage"] == "mopple" and lane["backend"] == "mopple" and lane["comparisons"] == 12
    assert lane["mean_overlap"] == 0.8123 and lane["mean_local_recall"] == 0.9 and lane["last_error"] == "read timed out"
    assert lane["served_by_mopple"] == 30 and lane["fallbacks"] == 3 and lane["last_fallback_reason"] == "empty"
    assert lane["local_only"] == 4 and lane["last_mopple_ms"] == 41.5 and lane["mopple_reachable"] is False
    assert lane["attention"] == ["errors", "mopple_unreachable"]
    # a setting that behaves as another stage (mopple read as shadow) shows the effective one
    assert normalise_lane({"backend": "mopple", "effective": "shadow"})["stage"] == "shadow"
    publish = normalise_lane({"backend": "local", "publish": {"publish": "on", "published": 9, "pending": [1, 2], "refused": 1}})
    assert (publish["publish"], publish["published"], publish["pending"], publish["refused"]) == ("on", 9, 2, 1)
    assert publish["attention"] == ["refused"] and publish["stage"] == "local"
    empty = normalise_lane({"backend": "local", "comparisons": 0, "mean_overlap": None, "errors": 0})
    assert empty["attention"] == [] and empty["mean_overlap"] is None and empty["served_by_mopple"] is None
    assert normalise_lane("shadow")["stage"] == "shadow" and normalise_lane({"backend": "weird"})["stage"] is None
    assert len(normalise_lane({"backend": "local", "last_error": "x" * 900})["last_error"]) == 300


def test_a_past_error_does_not_keep_the_warning_while_reads_work():
    # reachable and no error text: the count is history
    past = normalise_lane({"backend": "shadow", "errors": 3, "mopple_reachable": True})
    assert past["attention"] == [] and past["errors"] == 3 and past["errors_past"] is True and past["read_ok"] is True
    # an error after the last good read: still a warning; a good read after it: history
    now = normalise_lane({"backend": "shadow", "errors": 3, "mopple_reachable": True, "last_error": "timed out",
                          "last_ok": "2026-12-10T08:00:00Z", "last_error_at": "2026-12-10T09:00:00Z"})
    assert now["attention"] == ["errors"] and now["errors_past"] is False
    healed = normalise_lane({"backend": "shadow", "errors": 3, "mopple_reachable": True, "last_error": "timed out",
                             "last_ok": "2026-12-10T10:00:00Z", "last_error_at": "2026-12-10T09:00:00Z"})
    assert healed["attention"] == [] and healed["errors_past"] is True
    # unreachable now: the errors warn whatever their age
    assert normalise_lane({"errors": 3, "mopple_reachable": False})["attention"] == ["errors", "mopple_unreachable"]


def test_the_panel_tells_new_errors_from_the_cumulative_count(tmp_path):
    facet = KnowledgeStatusFacet.__new__(KnowledgeStatusFacet)
    facet._errors_seen, facet._errors_lock, facet.errors_recent_s = {}, threading.Lock(), 900.0
    clock = [1000.0]
    facet.clock = lambda: clock[0]

    def lane(errors):
        return normalise_lane({"backend": "shadow", "errors": errors, "last_error": "read timed out"})
    first = lane(2)
    facet._judge_errors("kafka", first)
    assert first["attention"] == ["errors"] and first["errors_since"] == 1000.0       # just seen: a warning
    clock[0] += 600
    later = lane(2)
    facet._judge_errors("kafka", later)
    assert later["attention"] == ["errors"]                                          # not 15 minutes yet
    clock[0] += 400
    quiet = lane(2)
    facet._judge_errors("kafka", quiet)
    assert quiet["attention"] == [] and quiet["errors_past"] is True and quiet["errors"] == 2
    clock[0] += 10
    grew = lane(3)
    facet._judge_errors("kafka", grew)
    assert grew["attention"] == ["errors"] and grew["errors_since"] == clock[0]      # a new error warns again


def test_refresh_normalised_with_attention():
    day = 86400
    body = {"enabled": True, "running": False, "background": {"status": "error", "error": "OSError: disk"},
            "problems": [{"name": "bad", "error": "no such importer"}],
            "sources": [
                {"name": "kafka", "every_hours": 24, "due": False, "last_ok": iso(NOW - 3600),
                 "last_run": {"started": iso(NOW - 3700), "finished": iso(NOW - 3600), "ok": True, "seconds": 4.2,
                              "stage": "import", "summary": {"complete": True}}},
                {"name": "links", "every_hours": 24, "last_ok": iso(NOW - day),
                 "last_run": {"finished": iso(NOW - 60), "ok": False, "exit_code": 1, "stage": "import",
                              "error": "importer said conflict", "summary": {"status": "conflict"}}},
                {"name": "darwin", "every_hours": 24, "last_ok": iso(NOW - 3 * day),
                 "last_run": {"finished": iso(NOW - 3 * day), "ok": True}},
                {"name": "people", "every_hours": 12, "last_ok": None,
                 "last_run": {"finished": iso(NOW - 600), "ok": False, "error": "Traceback: boom", "stage": "snapshot"}},
                {"name": "new", "every_hours": 24, "last_ok": None, "last_run": None},
            ]}
    r = normalise_refresh(body, NOW)
    by = {s["name"]: s for s in r["sources"]}
    assert r["available"] and r["enabled"] and r["attention"] == ["refresh_error", "refresh_problems"]
    assert r["problems"] == ["no such importer"] and r["background"]["error"] == "OSError: disk"
    assert by["kafka"]["attention"] == [] and by["kafka"]["status"] == "complete" and by["kafka"]["age_s"] == 3600
    assert by["links"]["attention"] == ["refresh_conflict"] and by["links"]["status"] == "conflict"
    assert by["darwin"]["attention"] == ["refresh_stale"]
    assert by["people"]["attention"] == ["refresh_failed", "refresh_stale"] and by["people"]["error"] == "Traceback: boom"
    assert by["people"]["status"] == "failed" and by["kafka"]["error"] is None
    assert by["new"]["attention"] == ["refresh_stale"] and by["new"]["last_run_at"] is None and by["new"]["status"] is None
    assert normalise_refresh(None, NOW)["available"] is False
    assert normalise_refresh({"enabled": False, "sources": []}, NOW)["attention"] == []


def test_vectors_normalised():
    v = normalise_vectors({"coverage": {"items": {"with_text": 200, "by_model": {"bge:768": 150, "old:384": 20}},
                                        "chunks": {"with_text": 0, "by_model": {}}},
                           "filler": {"status": "error", "embedded": 12, "model": "bge", "error": "RuntimeError: no model"}})
    by = {s["space"]: s for s in v["spaces"]}
    assert by["items"]["with_vector"] == 150 and by["items"]["percent"] == 75.0 and by["chunks"]["percent"] is None
    assert v["filler"]["embedded"] == 12 and v["attention"] == ["vectors_error"]
    ok = normalise_vectors({"coverage": {"items": {"with_text": 10, "by_model": {"m:1": 10}}}, "filler": {"status": "complete"}})
    assert ok["attention"] == [] and ok["spaces"][0]["percent"] == 100.0
    assert normalise_vectors("nope")["available"] is False

# ---- the order of the reads -------------------------------------------------------------------------------

class _App:
    def __init__(self, family=None):
        self.id, self.name, self.url, self.family = "toy", "Toy", "http://127.0.0.1:9", family or {}


def test_probe_order_tool_then_health_then_status():
    calls: list[str] = []

    def call_tool(app, tool, args, *, timeout, caller):
        calls.append(f"tool {tool} {args}")
        return {"ok": True, "result": {"service": "toy"}}          # answers, but without a block

    answers = {"/api/health": (200, {"service": "toy"}), "/api/status": (200, {"knowledge": {"backend": "shadow"}})}

    def request(app, method, path, timeout):
        assert method == "GET"
        calls.append(f"GET {path}")
        return answers[path]

    res = probe_app(_App({"status_tool": "toy_status"}), call_tool=call_tool, request=request)
    assert calls == ["tool toy_status {}", "GET /api/health", "GET /api/status"]
    assert res["state"] == "reading" and res["via"] == "GET /api/status" and res["lanes"][0]["stage"] == "shadow"
    # the tool's block wins and nothing else is asked
    calls.clear()
    res = probe_app(_App({"status_tool": "toy_status"}), request=request,
                    call_tool=lambda *a, **k: {"ok": True, "result": {"knowledge": {"backend": "mopple"}}})
    assert res["via"] == "tool toy_status" and res["lanes"][0]["stage"] == "mopple" and calls == []
    # no tool declared: health first
    calls.clear()
    answers["/api/health"] = (200, {"service": "toy", "knowledge": {"backend": "local"}})
    res = probe_app(_App(), call_tool=call_tool, request=request)
    assert calls == ["GET /api/health"] and res["lanes"][0]["stage"] == "local"


def test_probe_without_block_failing_and_timeout():
    res = probe_app(_App(), request=lambda app, m, p, timeout: (200, {"service": "toy"}) if p == "/api/health"
                    else (404, {"detail": "Not Found"}))
    assert res == {"state": "no_block", "via": "GET /api/health", "lanes": [], "modules_off": []}
    res = probe_app(_App(), request=lambda app, m, p, timeout: (500, {"error": "boom"}))
    assert res["state"] == "unreachable" and res["error"] == "HTTP 500"
    res = probe_app(_App(), request=lambda app, m, p, timeout: (None, {"transport": "connection_failed"}))
    assert res["state"] == "unreachable" and res["error"] == "connection_failed"
    seen: list[float] = []

    def slow(app, m, p, timeout):
        seen.append(timeout)
        time.sleep(timeout)
        return None, {"error": "TimeoutError: timed out"}

    t0 = time.monotonic()
    res = probe_app(_App(), budget=0.3, timeout=0.2, request=slow)
    assert res["state"] == "unreachable" and res["error"] == "timeout"
    assert time.monotonic() - t0 < 1.0 and seen[0] == 0.2 and all(t <= 0.2 for t in seen)


# ---- through a hub with toy apps ----------------------------------------------------------------------------

@pytest.fixture
def toys():
    made: list[Toy] = []

    def make(*args, **kw) -> Toy:
        toy = Toy(*args, **kw)
        made.append(toy)
        return toy

    yield make
    for toy in made:
        toy.stop()


def mopple_routes() -> dict[str, Any]:
    return {
        "/api/refresh": {"enabled": True, "running": False, "background": {"status": "idle"}, "problems": [],
                         "sources": [{"name": "kafka", "every_hours": 24, "last_ok": iso(NOW - 3600),
                                      "last_run": {"finished": iso(NOW - 3600), "ok": True}},
                                     {"name": "links", "every_hours": 24, "last_ok": iso(NOW - 5 * 86400),
                                      "last_run": {"finished": iso(NOW - 60), "ok": False, "error": "locked",
                                                   "summary": {"status": "partial"}}}]},
        "/api/store/vectors": {"coverage": {"items": {"with_text": 10, "by_model": {"m:8": 9}}},
                               "filler": {"status": "complete", "embedded": 3}},
    }

def build_family(tmp_path, toys) -> tuple[Hub, dict[str, Toy]]:
    t = {
        "reader": toys("reader", {"/api/health": {"knowledge": {
            "backend": "shadow", "effective": "shadow", "comparisons": 8, "mean_overlap": 0.6, "mean_local_recall": 0.9,
            "errors": 2, "last_error": "TimeoutError", "mopple_reachable": True, "dropped": 0}}}),
        "camel": toys("camel", {"/api/status": {"knowledgeBackend": {
            "backend": "shadow", "meanOverlap": 0.5, "meanLocalRecall": 0.7, "comparisons": 3, "errors": 0,
            "moppleReachable": False}}}),
        "lanes": toys("lanes", tools_={"lanes_status": {"ok": True, "tool": "lanes_status", "result": {"mopple_lanes": {
            "notes": {"backend": "mopple", "effective": "mopple", "served_by_mopple": 5, "fallbacks": 1,
                      "last_fallback_reason": "empty", "last_mopple_ms": 33, "errors": 0},
            "docs": {"backend": "local"}}}}}),
        "publisher": toys("publisher", {"/api/health": {"knowledge": {
            "backend": "local", "publish": "on", "published": 4, "pending": 1, "refused": 2}}}),
        "plain": toys("plain"),
        "mopple": toys("mopple", mopple_routes()),
    }
    hub = family_hub(tmp_path, list(t.values()), status_tools={"lanes": "lanes_status"}, missing=("dead",))
    facet = hub.facet("knowledge_status")
    facet.clock = lambda: NOW
    return hub, t


def test_report_over_a_family(tmp_path, toys):
    hub, t = build_family(tmp_path, toys)
    try:
        r = hub.facet("knowledge_status").report(fresh=True)
        assert r["ok"] and r["cached"] is False
        rows = {row["id"]: row for row in r["apps"]}
        assert set(rows) == {"reader", "camel", "lanes", "publisher", "plain"}          # mopple has its own section
        assert [s["id"] for s in r["stopped"]] == ["dead"]
        reader = rows["reader"]
        assert reader["state"] == "reading" and reader["via"] == "GET /api/health"
        assert reader["lanes"][0]["errors"] == 2 and reader["attention"] == ["errors"]
        camel = rows["camel"]
        assert camel["via"] == "GET /api/status" and camel["lanes"][0]["mean_overlap"] == 0.5
        assert camel["lanes"][0]["mean_local_recall"] == 0.7 and camel["attention"] == ["mopple_unreachable"]
        lanes = rows["lanes"]
        assert lanes["via"] == "tool lanes_status" and [x["lane"] for x in lanes["lanes"]] == ["notes", "docs"]
        notes = lanes["lanes"][0]
        assert notes["stage"] == "mopple" and notes["served_by_mopple"] == 5 and notes["last_fallback_reason"] == "empty"
        assert t["lanes"].count("POST", "/api/agent/call") == 1
        assert [b for m, p, b in t["lanes"].hits if m == "POST"][0]["arguments"] == {}
        assert rows["publisher"]["attention"] == ["refused"] and rows["publisher"]["lanes"][0]["published"] == 4
        assert rows["plain"]["state"] == "no_block" and rows["plain"]["attention"] == []
        assert r["summary"]["stages"] == {"local": 2, "shadow": 2, "mopple": 1}
        assert (r["summary"]["running"], r["summary"]["no_block"], r["summary"]["stopped"]) == (5, 1, 1)
        # apps that need attention come first
        assert [row["id"] for row in r["apps"]][-1] == "plain"
        m = r["mopple"]
        assert m["running"] and m["refresh"]["enabled"] and m["vectors"]["spaces"][0]["percent"] == 90.0
        links = [s for s in m["refresh"]["sources"] if s["name"] == "links"][0]
        assert links["attention"] == ["refresh_conflict", "refresh_stale"]
        codes = {(a["app"], a.get("source"), a["code"]) for a in r["attention"]}
        assert {("reader", None, "errors"), ("camel", None, "mopple_unreachable"), ("publisher", None, "refused"),
                ("mopple", "links", "refresh_conflict"), ("mopple", "links", "refresh_stale")} == codes
        # read only: the only POST any app saw is the declared status tool
        for toy in t.values():
            posts = [p for m_, p, _ in toy.hits if m_ == "POST"]
            assert posts == (["/api/agent/call"] if toy.app_id == "lanes" else [])
    finally:
        hub.close()


def test_cache_and_fresh(tmp_path, toys):
    hub, t = build_family(tmp_path, toys)
    try:
        facet = hub.facet("knowledge_status")
        first = facet.report(fresh=True)
        seen = t["mopple"].count("GET", "/api/refresh")
        again = facet.report()
        assert again["cached"] is True and again["generated_at"] == first["generated_at"]
        assert t["mopple"].count("GET", "/api/refresh") == seen
        assert facet.report(fresh=True)["cached"] is False and t["mopple"].count("GET", "/api/refresh") == seen + 1
        facet.cache_ttl_s = 0
        assert facet.report()["cached"] is False
    finally:
        hub.close()


def test_slow_app_times_out_and_mopple_down(tmp_path, toys, monkeypatch):
    slow = toys("slow", {"/api/health": {"knowledge": {"backend": "shadow"}}}, delay=1.0)
    quick = toys("quick", {"/api/health": {"knowledge": {"backend": "local"}}})
    hub = family_hub(tmp_path, [slow, quick], missing=("mopple",))
    try:
        real = hub.snapshot

        def snapshot():                         # the slow app counts as running, as a busy app would
            data = real()
            for app in data["apps"]:
                if app["id"] == "slow":
                    app["state"] = "running"
            return data

        monkeypatch.setattr(hub, "snapshot", snapshot)
        facet = hub.facet("knowledge_status")
        facet.app_budget_s, facet.request_timeout_s = 0.4, 0.3
        t0 = time.monotonic()
        r = facet.report(fresh=True)
        rows = {row["id"]: row for row in r["apps"]}
        assert rows["slow"]["state"] == "unreachable" and rows["slow"]["error"] == "timeout"
        assert rows["quick"]["lanes"][0]["stage"] == "local"
        assert rows["slow"]["ms"] < 1500 and time.monotonic() - t0 < 6
        assert r["mopple"]["registered"] and r["mopple"]["running"] is False and r["mopple"]["attention"] == ["mopple_down"]
        assert {(a["app"], a["code"]) for a in r["attention"]} == {("slow", "unreachable"), ("mopple", "mopple_down")}
    finally:
        hub.close()


def test_route_tool_and_catalogue(tmp_path, toys):
    hub, t = build_family(tmp_path, toys)
    server = serve(hub)
    try:
        status, reply = http(hub.config.url + "/api/knowledge/status?fresh=1", headers=ui_headers(hub))
        assert status == 200 and reply["ok"] and reply["summary"]["running"] == 5
        status, facets_ = http(hub.config.url + "/api/facets", headers=ui_headers(hub))
        info = [f for f in facets_["facets"] if f["id"] == "knowledge_status"][0]
        assert info["ui_scripts"] == ["knowledge_status.js"]
        out = tools.call(hub, "hub_knowledge_status", {"fresh": "true"})
        assert out["ok"] and out["cached"] is False and {row["id"] for row in out["apps"]} >= {"reader", "plain"}
        assert tools.call(hub, "hub_knowledge_status", {})["cached"] is True
        spec = next(x for x in tools.all_tools() if x["name"] == "hub_knowledge_status")
        assert spec["annotations"] == {"readOnlyHint": True} and set(spec["inputSchema"]["properties"]) == {"fresh"}
        assert KnowledgeStatusFacet.tools()[0]["name"] == "hub_knowledge_status"
    finally:
        server.shutdown()
        server.server_close()
        hub.close()


# ---- declared paths, module hosts, publish-only and absorbed apps ---------------------------------------

def test_aliases_publish_only_and_parsers():
    hyp = normalise_lane({"backend": "mopple", "effectiveBackend": "shadow", "servedByMopple": 9})
    assert hyp["effective"] == "shadow" and hyp["stage"] == "shadow" and hyp["kind"] == "read"
    talos = normalise_lane({"publish": "off", "published": 0, "pending": 0, "refused": 0, "last_error": ""})
    assert talos["kind"] == "publish" and talos["publish"] == "off" and talos["stage"] is None and talos["attention"] == []
    assert normalise_lane({"backend": "local"})["kind"] == "read" and normalise_lane({})["kind"] == "read"
    assert declared_paths({"status_path": "/api/x"}) == [(None, "/api/x")]
    assert declared_paths({"status_path": ["/a", "http://evil/b", "//c", "/d"]}) == [("/a", "/a"), ("/d", "/d")]
    assert declared_paths({"status_path": {"design": "/design/api/health", "docs": "/babel/api/health", "x": 3}}) == \
        [("design", "/design/api/health"), ("docs", "/babel/api/health")]
    assert declared_paths({}) == [] and declared_paths(None) == [] and declared_paths({"status_path": "relative"}) == []
    assert host_modules({"modules": [{"module": "design", "state": "on"}, {"module": "Bad Name", "state": "on"},
                                     "loaded-name", {"module": "babel", "state": "off"}]}) == [("design", "on"), ("babel", "off")]
    assert host_modules({"modules": ["a", "b"]}) == [] and host_modules(None) == []
    assert absorbed_host({"absorbed_by": {"id": "talos"}, "standalone": False}) == "talos"
    assert absorbed_host({"absorbed_by": {"id": "talos", "standalone": True}}) is None
    assert absorbed_host({"absorbed_by": {"id": "talos"}, "standalone": True}) is None
    assert absorbed_host({"absorbed_by": "talos"}) is None and absorbed_host({}) is None


def _routes(table):
    def request(app, method, path, timeout):
        value = table.get(path, (404, {"detail": "Not Found"}))
        return value if isinstance(value, tuple) else (200, value)
    return request


def test_module_host_is_read_module_by_module():
    shadow = {"backend": "shadow", "effective": "shadow", "comparisons": 2}
    table = {"/api/health": {"ok": True, "modules": [{"module": "design", "state": "on"}, {"module": "babel", "state": "off"},
                                                     {"module": "theseus", "state": "off"}]},
             "/design/api/health": {"service": "v", "knowledge": shadow},
             "/babel/api/health": (409, {"error": "Module is off"})}
    res = probe_app(_App(), request=_routes(table))
    assert res["state"] == "reading" and res["via"] == "GET /design/api/health"
    assert [lane["lane"] for lane in res["lanes"]] == ["design"] and res["lanes"][0]["stage"] == "shadow"
    assert res["modules_off"] == ["babel", "theseus"]
    # nothing on reads nothing, and says so
    table["/api/health"] = {"modules": [{"module": "babel", "state": "off"}]}
    assert probe_app(_App(), request=_routes(table)) == {"state": "no_block", "via": "GET /api/health", "lanes": [],
                                                         "modules_off": ["babel"]}


def test_declared_status_paths_name_their_lanes():
    shadow = {"backend": "shadow", "effective": "shadow", "comparisons": 2}
    table = {"/design/api/health": {"knowledge": shadow}, "/babel/api/health": (409, {"error": "Module is off"}),
             "/api/health": {"knowledge": {"backend": "local"}}}
    fam = {"status_path": {"design": "/design/api/health", "docs": "/babel/api/health"}}
    res = probe_app(_App(fam), request=_routes(table))
    assert res["state"] == "reading" and res["via"] == "GET /design/api/health"
    design, docs = res["lanes"]
    assert (design["lane"], design["stage"], design["kind"]) == ("design", "shadow", "read")
    assert (docs["lane"], docs["kind"], docs["unavailable"], docs["attention"]) == ("docs", "unavailable", "HTTP 409", [])
    # a declared path may answer the bare block; one that gives nothing falls back to the known paths
    table["/api/knowledge/settings"] = {"backend": "mopple", "effective": "shadow"}
    res = probe_app(_App({"status_path": "/api/knowledge/settings"}), request=_routes(table))
    assert res["lanes"][0]["stage"] == "shadow" and res["via"] == "GET /api/knowledge/settings"
    res = probe_app(_App({"status_path": "/missing"}), request=_routes(table))
    assert res["via"] == "GET /api/health" and res["lanes"][0]["stage"] == "local"


def test_absorbed_and_publish_only_apps_in_a_hub(tmp_path, toys):
    host = toys("host", {"/api/health": {"knowledge": {"publish": "off", "published": 0, "pending": 0, "refused": 0}}})
    guest = toys("guest", {"/api/health": (409, {"error": "Module is off"})})
    modules = toys("modhost", {"/api/health": {"modules": [{"module": "design", "state": "on"}, {"module": "babel", "state": "off"}]},
                               "/design/api/health": {"knowledge": {"backend": "shadow", "comparisons": 1}}})
    hub = family_hub(tmp_path, [host, guest, modules],
                     families={"guest": {"absorbed_by": {"id": "host", "module": "guest"}, "standalone": False}})
    try:
        facet = hub.facet("knowledge_status")
        r = facet.report(fresh=True)
        rows = {row["id"]: row for row in r["apps"]}
        assert "guest" not in rows and r["hosted"] == [{"id": "guest", "name": "Guest's Hoard", "host": "host",
                                                                 "state": "down", "module_off": True}]
        assert guest.count("GET", "/api/status") == 0             # never read by the panel (only the hub's own health check)
        assert all(a["app"] != "guest" for a in r["attention"]) and r["attention"] == []
        assert rows["host"]["lanes"][0]["kind"] == "publish" and r["summary"]["publish_only"] == 1
        assert rows["modhost"]["lanes"][0]["lane"] == "design" and rows["modhost"]["modules_off"] == ["babel"]
        assert r["summary"]["stages"] == {"local": 0, "shadow": 1, "mopple": 0} and r["summary"]["hosted"] == 1
    finally:
        hub.close()

# ---- the page -------------------------------------------------------------------------------------------------

def test_page_in_a_real_browser(tmp_path, toys):
    playwright = pytest.importorskip("playwright.sync_api")
    from ._hub_fakes import ui_url
    hub, t = build_family(tmp_path, toys)
    server = serve(hub)
    try:
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            errors = watch_console(page)
            page.add_init_script("localStorage.setItem('hub.lang','es')")
            page.goto(ui_url(hub, "/#hub/knowledge_status"))
            panel = page.locator("#tab-knowledge_status")
            panel.locator(".ks-table").first.wait_for()
            text = panel.inner_text()
            assert "Necesita atención" in text and "Reader's Hoard" in text and "Sin lectura desde la memoria central" in text
            assert "Carril: notes" in text and "Refresco de fuentes" in text and "Cobertura de vectores" in text
            assert panel.locator(".ks-attention li").count() == 5
            assert panel.locator("table.ks-table").count() == 3
            assert panel.locator("a[href]").count() >= 6                     # each app and the central memory link out
            assert panel.locator("button").count() == 1                      # only Refresh: nothing here changes anything
            before = t["mopple"].count("GET", "/api/refresh")
            panel.locator("button").focus()
            page.keyboard.press("Enter")
            page.wait_for_function("document.querySelector('#tab-knowledge_status .ks-body').getAttribute('aria-busy')==='false'")
            assert t["mopple"].count("GET", "/api/refresh") == before + 1
            page.set_viewport_size({"width": 390, "height": 844})
            overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            assert overflow <= 1
            assert errors == []
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        hub.close()