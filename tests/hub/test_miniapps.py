"""The mini apps of Faustus are things of the family although Faustus is not one of the Hub's apps."""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

import pytest

from hoard_link.hub import open_uri, tools
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub

from ._hub_fakes import _QuietServer, http, serve, ui_headers, wait_for
from .conftest import free_port

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40


class Faustus:
    """What the facet asks of Faustus, with one app kept and one being made."""

    def __init__(self):
        self.asked, self.apps, self.jobs, self.port = [], {"lavadoras": {"id": "lavadoras", "name": "Lavadoras", "icon": "washing-machine", "size": [420, 640], "summary": "2 esta semana"}}, {}, free_port()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D102
                pass

            def out(self, body, status=200, kind="application/json"):
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):  # noqa: N802
                u = urlsplit(self.path)
                outer.asked.append(("GET", self.path, self.headers.get("Authorization")))
                q = parse_qs(u.query)
                if u.path == "/api/family/things":
                    rows = [{"uri": f"hoard://faustus/miniapp/{a['id']}", "kind": "miniapp", "type": "miniapp", "title": a["name"], "summary": a["summary"], "updated": "2026-12-22T01:00:00Z",
                             "revision": a.get("rev", "1.0"), "formats": ["miniapp/html", "table/csv", "data/json"]} for a in outer.apps.values()]
                    if q.get("uri"):
                        rows = [r for r in rows if r["uri"] == q["uri"][0]]
                    return self.out({"ok": True, "v": 1, "app": "faustus", "things": rows, "more": False})
                if u.path == "/api/family/things/preview":
                    return self.out({"ok": True, "v": 1, "uri": q["uri"][0], "title": "Lavadoras", "type": "miniapp", "revision": "1.0",
                                     "blocks": [{"as": "image", "src": "/api/family/things/asset?uri=x&n=0", "alt": "Lavadoras", "width": 420, "height": 640}]})
                if u.path == "/api/family/things/asset" or u.path.endswith("/icon.png"):
                    return self.out(PNG, kind="image/png")
                if u.path == "/api/family/material":
                    return self.out({"ok": True, "v": 1, "uri": q["uri"][0], "type": "data/json", "title": "Lavadoras", "name": "Lavadoras.json", "json": {"lists": {}}})
                if u.path == "/api/miniapps":
                    return self.out({"ok": True, "apps": list(outer.apps.values()), "running": []})
                if u.path.startswith("/api/miniapps/jobs/"):
                    job = outer.jobs[u.path.rsplit("/", 1)[1]]
                    job["looks"] += 1
                    if job["looks"] > 1 and job["state"] == "running":
                        app = {"id": "cenas", "name": "Cenas", "icon": "dices", "size": [480, 720], "summary": ""}
                        outer.apps["cenas"] = app
                        job.update(state="done", result=app)
                    return self.out({"ok": True, **job})
                if u.path.startswith("/api/miniapps/"):
                    app = outer.apps.get(u.path.rsplit("/", 1)[1])
                    return self.out({"ok": True, **app}) if app else self.out({"ok": False, "error": "no"}, 404)
                return self.out({"status": "healthy"})

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                outer.asked.append(("POST", self.path, body))
                job = {"id": "m0a1b2c3d4e", "kind": "make", "state": "running", "text": "Escribiéndola", "looks": 0}
                outer.jobs[job["id"]] = job
                return self.out({"ok": True, **job})

        self.server = _QuietServer(("127.0.0.1", self.port), H)
        self.server.daemon_threads = True
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.05), daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def house(tmp_path):
    faustus = Faustus()
    hub = Hub(HubConfig(port=free_port(), data_dir=str(tmp_path / "hubdata"), roots=[str(tmp_path / "apps")], icon_dirs=[], faustus_urls=[f"http://127.0.0.1:{faustus.port}"], jobs_enabled=False))
    try:
        yield hub, faustus
    finally:
        hub.close()
        faustus.stop()


def test_the_kept_apps_are_things_with_their_picture(house):
    hub, faustus = house
    facet = hub.facet("materials")
    assert hub.facet("miniapps").base() == f"http://127.0.0.1:{faustus.port}"
    assert facet.refresh("faustus", full=True)["things"] == 1
    row = facet.things(app="faustus")["things"][0]
    assert row["title"] == "Lavadoras" and row["app_name"] == "Faustus" and row["type_label"]["es"] == "Miniapp" and row["running"] and row["summary"] == "2 esta semana"
    assert facet.thumb(row["uri"]).body == PNG
    assert facet.take(row["uri"], "data/json")["json"] == {"lists": {}}
    assert all(a[2] == "Bearer " + hub.token for a in faustus.asked if a[0] == "GET" and "/family/" in a[1])


def test_opened_by_its_address_it_is_called_by_its_name(house):
    hub, _ = house
    hub.facet("materials").refresh("faustus", full=True)
    home = next(f for f in hub.facets if hasattr(f, "record_open"))
    home.record_open("hoard://faustus/miniapp/lavadoras", "", "faustus", None)
    assert [i["title"] for i in home._resume([])["items"]] == ["Lavadoras"]


def test_with_faustus_down_what_was_there_stays(house):
    hub, faustus = house
    facet = hub.facet("materials")
    facet.refresh("faustus", full=True)
    faustus.stop()
    hub.facet("miniapps")._seen = (time.monotonic(), "")
    listed = facet.things(app="faustus")
    assert listed["total"] == 1 and listed["things"][0]["running"] is False
    assert hub.facet("miniapps").make({"request": "algo"})["code"] == "faustus_unavailable"


def test_one_opens_in_a_window_of_its_own(house, monkeypatch):
    hub, faustus = house
    shown = []
    monkeypatch.setattr(open_uri, "open_window", lambda url, app_id, root, **kw: shown.append((url, app_id, kw)) or {"ok": True, "mode": "app-window"})
    found = hub.facet("open_uri").open("hoard://faustus/miniapp/lavadoras")
    assert found["ok"] and found["exact"] and found["opened"]
    url, app_id, kw = shown[0]
    assert url == f"http://127.0.0.1:{faustus.port}/apps/lavadoras" and app_id == "faustus"
    assert kw["window"] == "miniapp-lavadoras" and kw["size"] == (420, 640) and kw["name"] == "Lavadoras" and open(kw["icon"], "rb").read() == PNG
    hub.facet("open_uri").open("hoard://faustus/memory/1")
    assert "window" not in shown[1][2]
    hub._faustus_cache = (time.time(), {"reachable": False, "url": hub.config.faustus_urls[0]})                  # seen before it started
    hub.invalidate_snapshot()
    hub.snapshot()
    assert hub.facet("open_uri").open("hoard://faustus/miniapp/lavadoras")["opened"]


def test_any_thing_becomes_a_mini_app(house):
    hub, faustus = house
    facet = hub.facet("materials")
    reg = facet.registry()
    for start in (reg.loose("table/csv"), reg.holder("cookhoard", "recipe", type_="recipe", formats=["recipe/json"])):
        assert [s.id for s in reg.routes(start, "faustus")[0].steps] == ["faustus:miniapp"]
    done = hub.call_app("faustus", "hub_miniapp_make", {"request": "Una ruleta con esto", "uris": ["hoard://cookhoard/recipe/7", "no"], "context": "Lentejas"})["result"]
    assert faustus.asked[-1][2]["uris"] == ["hoard://cookhoard/recipe/7"] and faustus.asked[-1][2]["context"] == "Lentejas"
    assert hub.call_app("faustus", "hub_miniapps", {"job": done["id"]})["result"]["state"] == "running"
    assert hub.call_app("faustus", "hub_miniapps", {"job": done["id"]})["result"]["result"]["uri"] == "hoard://faustus/miniapp/cenas"
    assert hub.facet("miniapps").job("../x")["ok"] is False


def test_a_conversion_ends_in_an_app_that_works(house):
    hub, faustus = house
    facet = hub.facet("materials")
    hub.facet("miniapps").base()
    order = facet.runner.convert({"text": "a;b\n1;2", "type": "table/csv", "title": "Puntos", "to": "faustus", "args": {"request": "Un tablero con esto"}})
    assert order["ok"], order
    done = facet.runner.wait(order["id"], 30)
    assert done["state"] == "done" and done["result"]["uri"] == "hoard://faustus/miniapp/cenas", done


def test_the_page_and_the_tools_ask_for_one(house, monkeypatch):
    hub, faustus = house
    shown = []
    monkeypatch.setattr(open_uri, "open_window", lambda url, app_id, root, **kw: shown.append((url, kw)) or {"ok": True, "mode": "app-window"})
    server = serve(hub)
    try:
        status, body = http(hub.config.url + "/api/miniapps/make", {"request": "Un contador"}, ui_headers(hub))
        assert status == 200 and body["id"].startswith("m") and shown[0][0].endswith("/apps/?job=" + body["id"]) and shown[0][1]["window"] == "miniapps"
        assert http(hub.config.url + "/api/miniapps")[0] == 401
        with urllib.request.urlopen(hub.config.url + "/api/apps/faustus/icon") as icon:
            assert icon.status == 200 and b"<svg" in icon.read()
    finally:
        server.shutdown()
    assert tools.call(hub, "hub_miniapps", {})["apps"][0]["uri"] == "hoard://faustus/miniapp/lavadoras"
    assert tools.call(hub, "hub_miniapp_make", {"request": "Un marcador"})["ok"] and len(shown) == 1
    assert hub.facet("miniapps").make({"request": " "})["ok"] is False
    assert hub.facet("miniapps").can_do()[0]["asks"][0]["arg"] == "request"


def test_a_sentence_that_asks_for_one_is_heard(house, monkeypatch):
    hub, faustus = house
    minis, can = hub.facet("miniapps"), hub.facet("can")
    minis.base()
    first = can.plans("hazme un contador de vueltas")["plans"][0]
    assert first["id"] == "miniapps:make" and first["sure"] and first["args"] == {"request": "hazme un contador de vueltas"} and first["asks"] == [] and first["apps"][0]["name"] == "Faustus"
    for said in ("una ruleta con mis recetas", "make me a timer for the eggs", "quiero una app para contar vueltas"):
        assert minis.can_hear(said), said
    for said in ("abre el contador", "una app", "imprime el mapa", "quiero que la app de la cocina vaya mejor", "contador"):
        assert not minis.can_hear(said), said
    monkeypatch.setattr(open_uri, "open_window", lambda *a, **kw: {"ok": False})
    done = can.begin({"id": first["id"], "args": first["args"], "uri": "hoard://cookhoard/recipe/7"})
    assert done["ok"] and "/apps/?job=" in done["url"] and faustus.asked[-1][2]["uris"] == ["hoard://cookhoard/recipe/7"]
    opened = []
    monkeypatch.setattr(open_uri, "open_window", lambda *a, **kw: opened.append(a) or {"ok": True})
    monkeypatch.setattr(hub.facet("open_uri"), "_elsewhere", lambda: True)
    assert "/apps/?job=" in can.begin({"id": first["id"], "args": first["args"]})["url"] and opened == []             # from the phone


def test_what_faustus_says_on_the_bus_refreshes_the_list(house):
    hub, faustus = house
    facet = hub.facet("materials")
    facet.start()
    hub.facet("miniapps").base()
    assert wait_for(lambda: facet.things(app="faustus")["total"] == 1, 12)
    facet.write("UPDATE asked SET seen=0")
    faustus.apps["lavadoras"].update(summary="3 esta semana", rev="1.4")
    hub.events.emit("faustus.miniapp.changed", {"uri": "hoard://faustus/miniapp/lavadoras"}, source="faustus")
    assert wait_for(lambda: facet.things(app="faustus")["things"][0]["summary"] == "3 esta semana", 12)
