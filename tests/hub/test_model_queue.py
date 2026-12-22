"""The model's queue as the Hub shows it: names a person reads, a pace, and what came of what was spent."""
from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from hoard_link import modelq
from hoard_link.hub.facets import Request
from hoard_link.hub.model_queue import ModelFacet
from hoard_link.hub.placement import Placement

ROW = {"ticket": "q_1", "app": "argus", "task": "offer-check", "class": "back", "since": 1.0, "eta_s": 12}


@pytest.fixture
def door(tmp_path, monkeypatch):
    monkeypatch.setenv("HOARD_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(modelq, "_known", (0.0, 0.0, ""))
    s = {"posts": [], "asked": [], "status": 200}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def _send(self, status, body):
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            s["asked"].append(self.path)
            if self.path.startswith("/hoard/queue"):
                return self._send(200, {"ok": True, "state": "ready", "text": {"es": "1 en marcha", "en": "1 running"}, "running": [ROW], "waiting": [{**ROW, "app": "", "task": ""}], "paused": []})
            return self._send(200, {"ok": True, "rows": [{"app": "faustus", "task": "night-piece", "seconds": 60, "pace": "normal"}], "days": int(parse_qs(urlsplit(self.path).query)["days"][0])})

        def do_POST(self):
            s["posts"].append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self._send(s["status"], {"ok": s["status"] == 200, **({} if s["status"] == 200 else {"error": "unknown ticket"})})

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    s["url"] = f"http://127.0.0.1:{server.server_port}/v1"
    yield s
    server.shutdown()
    server.server_close()


class Hub:
    def __init__(self, folder, url=""):
        self.config = SimpleNamespace(data_dir=str(folder))
        self.events, self.emitted, self.called, self.url, self.heard = self, [], [], url, []

    def get(self, app):
        path = Path(self.config.data_dir) / "faustus-plugin.json"
        path.write_text(json.dumps({"x-family": {"model_tasks": {"offer-check": {"es": "Mirar ofertas", "en": "Looking at offers"}}}}), encoding="utf-8")
        return SimpleNamespace(name="Argus's Hoard", manifest_path=str(path)) if app == "argus" else None

    def subscribe(self, fn):
        self.heard.append(fn)
        return lambda: self.heard.remove(fn)

    def _safe_emit(self, kind, data):
        self.emitted.append((kind, data))

    def call_app(self, app, tool, args, timeout=0):
        self.called.append((app, tool))
        return {"ok": True, "result": {"url": self.url, "model": "m"}} if self.url else {"ok": False}


def ask(facet, method, path, body=None, who="ui", **query):
    req = Request(method, path, {k: [str(v)] for k, v in query.items()}, body or {}, lambda: who, lambda: False)
    return facet.get(req) if method == "GET" else facet.post(req)


def test_it_is_found_through_prometheus_and_told_with_names(door, tmp_path):
    hub = Hub(tmp_path, door["url"])
    facet = ModelFacet(hub)
    out = ask(facet, "GET", "/api/model/queue")
    assert hub.called == [("prometheus", "model_queue")] and modelq.remembered()["model"] == "m"
    assert (out["running"][0]["app_name"], out["running"][0]["label"]["es"]) == ("Argus's Hoard", "Mirar ofertas"), "an app says how its functions are called"
    assert out["waiting"][0]["label"] == {"es": "Sin decir para qué", "en": "Without saying what for"}
    spent = ask(facet, "GET", "/api/model/spend", days=7)
    assert spent["days"] == 7 and spent["rows"][0]["label"]["es"] == "Turno de noche" and spent["rows"][0]["app_name"] == "Faustus"
    assert hub.called == [("prometheus", "model_queue")], "once its address is known nobody is asked again"
    assert ask(facet, "GET", "/api/model/queue", who=None)["status"] == 401 and ask(facet, "GET", "/api/otra") is None


def test_who_does_not_say_its_name_is_the_computer_it_asks_from(door, tmp_path):
    hub = Hub(tmp_path, door["url"])
    facet = ModelFacet(hub)
    assert facet._name("equipo-192.0.2.7") == "192.0.2.7", "an address nobody knows"
    class Known(Placement):
        def __init__(self):
            self._default_node = None

        def _configured_sparks(self):
            return [{"name": "Spark3", "ssh": "spark-3", "host": "192.0.2.7"}]

        def state(self):
            return {"node": None}
    hub.placement = Known()
    own = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)[0][4][0]              # Windows does not count 127.0.0.1 among its own
    assert (facet._name("equipo-192.0.2.7"), facet._name("equipo-192.0.2.8"), facet._name("equipo-" + own)) == ("Spark 3", "192.0.2.8", "PC")


def test_an_app_is_slowed_down_and_a_call_is_stopped(door, tmp_path):
    hub = Hub(tmp_path, door["url"])
    facet = ModelFacet(hub)
    assert ask(facet, "POST", "/api/model/pace", {"app": "argus", "pace": "deprisa"})["status"] == 400 and not door["posts"]
    assert ask(facet, "POST", "/api/model/pace", {"app": "argus", "task": "offer-check", "pace": "slow"})["ok"]
    assert door["posts"][-1] == ("/hoard/pace", {"app": "argus", "task": "offer-check", "pace": "slow", "by": "ui"})
    assert hub.emitted == [("model.pace.changed", {"app": "argus", "task": "offer-check", "pace": "slow"})]
    assert facet.handlers()["hub_model_cancel"]({"ticket": "q_1"})["ok"] and door["posts"][-1] == ("/hoard/cancel", {"ticket": "q_1"})
    door["status"] = 404
    assert ask(facet, "POST", "/api/model/cancel", {"ticket": "q_9"})["status"] == 404


def test_what_is_kept_and_discarded_goes_to_the_account_of_the_work(door, tmp_path):
    hub = Hub(tmp_path, door["url"])
    facet = ModelFacet(hub)
    facet.start()

    def say(kind, **data):
        n = len(door["posts"])
        hub.heard[0]({"type": kind, "data": data})
        end = time.time() + 2
        while time.time() < end and len(door["posts"]) == n and "counts" in data:
            time.sleep(0.01)
        time.sleep(0.05)

    say("writer.proposal.ready", proposal=1, work="p_7")
    say("writer.proposal.ready", proposal=2, work="p_7")
    say("writer.proposal.changed", proposal=1, counts={"kept": 2, "discarded": 1, "pending": 0})
    say("writer.proposal.changed", proposal=2, counts={"kept": 1, "discarded": 0, "pending": 3})
    say("writer.proposal.changed", proposal=1, counts={"kept": 3, "discarded": 0, "pending": 0})
    assert [p[1] for p in door["posts"]] == [{"work": "p_7", "kept": 2, "discarded": 1}, {"work": "p_7", "kept": 3, "discarded": 1}, {"work": "p_7", "kept": 4, "discarded": 0}]
    say("writer.proposal.changed", proposal=9, counts={"kept": 1})
    assert len(door["posts"]) == 3, "nobody said what it was spent on"
    facet.close()
    assert hub.heard == []

    again = ModelFacet(hub)                      # the Hub was closed in between
    again._count("writer", {"proposal": 2, "counts": {"kept": 0, "discarded": 4}})
    assert door["posts"][-1][1] == {"work": "p_7", "kept": 3, "discarded": 4}


def test_the_hub_writes_down_where_the_queue_is_without_being_asked(door, tmp_path, monkeypatch):
    monkeypatch.setattr(ModelFacet, "first_look_s", 0.02)
    quiet = ModelFacet(Hub(tmp_path, door["url"]))
    quiet.start()
    hub = Hub(tmp_path, door["url"])
    hub.config.jobs_enabled = True
    facet = ModelFacet(hub)
    facet.start()
    end = time.time() + 3
    while time.time() < end and modelq.remembered() is None:
        time.sleep(0.01)
    facet.close(), quiet.close()
    assert modelq.remembered()["model"] == "m" and hub.called == [("prometheus", "model_queue")] and quiet.hub.called == []


def test_without_a_queue_it_says_so_and_does_not_insist(door, tmp_path):
    hub = Hub(tmp_path)
    facet = ModelFacet(hub)
    for _ in range(3):
        out = ask(facet, "GET", "/api/model/queue")
    assert (out["ok"], out["status"], out["text"]["es"]) == (False, 503, "La cola del modelo no contesta") and len(hub.called) == 1


def test_the_names_of_the_functions_are_said_in_spanish():
    from hoard_link.hub.model_words import words

    said = {t: words(t)["es"] for t in ("outline_generate", "chapter-summary", "offer-check", "mail-triage", "ocr-fix", "translate-chapter", "index", "chat", "", "fragua-quantum", "slide-notes")}
    assert said == {"outline_generate": "Generar esquema", "chapter-summary": "Resumen de capítulo", "offer-check": "Comprobar oferta", "mail-triage": "Clasificar correo",
                    "ocr-fix": "Corregir OCR", "translate-chapter": "Traducir capítulo", "index": "Índice", "chat": "Conversación", "": "Sin decir para qué",
                    "fragua-quantum": "Fragua quantum", "slide-notes": "Notas de diapositiva"}
    assert words("outline_generate")["en"] == "Outline generate"
