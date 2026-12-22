"""The night turn of Faustus through the Hub (facet ``night``)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from hoard_link.hub import night
from hoard_link.hub.facets import FACET_MODULES, Reply, Request

PIECE = "p_3f0c1a9b7e21"


@pytest.fixture
def faustus():
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def answer(self, status, body, kind="application/json"):
            raw = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            asked.append(("GET", self.path, None, self.headers.get("Authorization")))
            if self.path.endswith("/preview"):
                return self.answer(200, b"<p>pieza</p>", "text/html; charset=utf-8")
            self.answer(200, {"ok": True, "pieces": [{"id": PIECE, "preview": {"url": f"/api/night-shift/deliveries/{PIECE}/preview"}}], "suggestion": None})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            asked.append(("POST", self.path, body, self.headers.get("Authorization")))
            if body.get("decision") == "discard":
                return self.answer(409, {"detail": "That piece was already decided"})
            self.answer(200, {"ok": True, "piece": {"id": PIECE, "state": "kept"}})
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_port}", asked=asked, stop=server.shutdown)
    server.shutdown()
    server.server_close()


def test_a_busy_faustus_that_misses_its_health_probe_is_still_asked(facet, faustus, monkeypatch):
    assert facet.deliveries()["pieces"]
    monkeypatch.setattr(night, "_url", lambda hub: "")
    assert not facet.deliveries().get("saved")
    facet.where["job"] = {"running": True}
    assert facet.deliveries()["saved"]


@pytest.fixture
def facet(tmp_path, faustus):
    where = {"location": "sparks", "urls": {"faustus": faustus.url}}
    hub = SimpleNamespace(token="tok", config=SimpleNamespace(data_dir=str(tmp_path), faustus_urls=[]), placement=SimpleNamespace(state=lambda: where))
    made = night.NightFacet(hub)
    made.where = where
    return made


def ask(facet, method, path, body=None, caller="ui"):
    req = Request(method, path, {}, body or {}, lambda: caller, lambda: False)
    return (facet.get if method == "GET" else facet.post)(req)


def test_the_pieces_come_from_faustus_and_the_last_ones_stay_while_it_is_down(facet, faustus):
    seen = ask(facet, "GET", "/api/night")
    assert seen["pieces"][0]["preview"]["url"] == f"/api/night/deliveries/{PIECE}/preview" and "saved" not in seen
    assert faustus.asked[0] == ("GET", "/api/night-shift/deliveries", None, "Bearer tok")
    facet.where["urls"]["faustus"] = "http://127.0.0.1:9"
    kept = ask(facet, "GET", "/api/night")
    assert kept["saved"] is True and kept["pieces"] == seen["pieces"]
    assert ask(facet, "POST", f"/api/night/deliveries/{PIECE}/decide", {"decision": "keep"})["status"] == 503


def test_a_turn_that_rests_or_waits_is_not_under_way(facet, monkeypatch):
    plan = {"ok": True, "night": {"state": "skipped", "waiting_for": ""}, "making": None}
    monkeypatch.setattr(facet, "_json", lambda method, path, *a, **k: {"ok": True, "state": "working", "pieces": []} if path == "/deliveries" else plan)
    assert facet.deliveries()["state"] == "skipped"
    plan["night"] = {"state": "working", "waiting_for": "person"}
    assert (facet.deliveries()["state"], facet.deliveries()["waits"]) == ("working", "person")
    plan["making"] = {"id": PIECE, "title": "x"}
    assert "waits" not in facet.deliveries()


def test_a_preview_is_a_page_that_reaches_nothing(facet):
    page = ask(facet, "GET", f"/api/night/deliveries/{PIECE}/preview")
    assert isinstance(page, Reply) and page.body == b"<p>pieza</p>" and "sandbox" in page.headers["Content-Security-Policy"]


def test_decisions_and_marks_are_forwarded_and_refusals_keep_their_reason(facet, faustus):
    assert ask(facet, "POST", f"/api/night/deliveries/{PIECE}/decide", {"decision": "keep"})["piece"]["state"] == "kept"
    refused = ask(facet, "POST", f"/api/night/deliveries/{PIECE}/decide", {"decision": "discard"})
    assert refused == {"ok": False, "status": 409, "error": "That piece was already decided"}
    ask(facet, "POST", "/api/night/queue", {"uri": "hoard://writer/chapter/7"})
    assert faustus.asked[-1][1:3] == ("/api/night-shift/queue", {"uri": "hoard://writer/chapter/7"})


def test_only_the_paths_of_the_night_are_forwarded_and_only_for_the_family(facet, faustus):
    assert ask(facet, "GET", "/api/night/../settings")["status"] == 404
    assert ask(facet, "POST", "/api/night/deliveries/x/decide", {})["status"] == 404
    assert ask(facet, "GET", "/api/night", caller=None)["status"] == 401
    assert ask(facet, "GET", "/api/other") is None and faustus.asked == []


def test_an_agent_reads_marks_and_decides(facet, faustus):
    run = facet.handlers()
    assert {t["name"] for t in facet.tools()} == set(run) and "night" in FACET_MODULES
    assert run["hub_night"]({})["pieces"][0]["id"] == PIECE
    assert run["hub_night"]({"id": PIECE})["ok"] and faustus.asked[-1][1] == f"/api/night-shift/deliveries/{PIECE}"
    run["hub_night_queue"]({"instruction": "Escribe el guion"})
    assert faustus.asked[-1][2] == {"instruction": "Escribe el guion", "source": "hub"}
    run["hub_night_decide"]({"id": PIECE, "decision": "keep", "changes": [1]})
    assert faustus.asked[-1][2] == {"decision": "keep", "changes": [1]}
    assert run["hub_night_decide"]({"id": "x", "decision": "keep"})["ok"] is False
