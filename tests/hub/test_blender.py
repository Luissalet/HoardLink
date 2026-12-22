"""The ``blender`` facet with a window played by the test: what the add-on asks, what it is told, and where a piece goes back to.

``test_blender_program.py`` does the other half with the real program."""

from __future__ import annotations

import json
import os
import stat
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

from hoard_link.hub import blender, tools

from ._hub_fakes import _QuietServer, http, serve, ui_headers, wait_for
from .conftest import free_port
from .test_materials import DOES, _label, family  # noqa: F401

MESH = {"kind": "part", "type": "mesh", "label": _label("Pieza"), "formats": ["mesh/stl"]}
TAKES = {"type": ["mesh/stl", "mesh/3mf"], "tool": "part_import", "args": {"path": "$path", "from": "$uri?"}, "gives": {"kind": "part", "id": "id"}, "does": DOES}
VARIANT = {"type": ["mesh/stl", "mesh/3mf"], "into": "part", "id": "variant", "tool": "part_variant", "args": {"path": "$path", "of": "$into"}, "does": DOES}
S = "ab12cd34ef56"


@pytest.fixture(autouse=True)
def _no_program(monkeypatch):
    """The Blenders of whoever runs the tests are not part of them."""
    monkeypatch.delenv("HOARD_BLENDER_PATHS", raising=False)


def _pulse(hub, wait=0, seen=None, **more):
    return hub.facet("blender").pulse({"session": S, "blender": "5.2.1", "addon": blender.addon_version(), "file": "/x/pieza.blend", "objects": 2, "pieces": [], "branches": [],
                                       "seen": seen or {}, "wait": wait, **more})


def _window(hub, answers, stop):
    """A window that obeys: ``answers[do](command)`` is what it says."""
    def run():
        while not stop.is_set():
            for command in _pulse(hub, wait=1, seen={"tray": "x", "things": "x"})["commands"]:
                hub.facet("blender").answer({"session": S, "id": command["id"], "answer": answers[command["do"]](command)})
            time.sleep(0.01)
    threading.Thread(target=run, daemon=True).start()
    assert wait_for(lambda: hub.facet("blender").windows())


def test_the_pulse_brings_the_tray_the_changes_and_the_orders(family):  # noqa: F811
    add, new_hub = family
    parts = add("parts", {"things": [MESH], "accepts": [TAKES]})
    parts.put("part", "1", "Carcasa", "v1")
    hub = new_hub()
    materials, facet = hub.facet("materials"), hub.facet("blender")
    materials.refresh_all()
    facet.start()
    first = _pulse(hub)
    assert first["ok"] and first["tray"]["items"] == [] and [a["id"] for a in first["apps"]] == ["parts"]
    assert first["latest"] == blender.addon_version() and first["lang"] in ("es", "en")
    seen = {"tray": first["tray"]["rev"], "things": first["things_version"]}
    quiet = time.monotonic()
    assert _pulse(hub, wait=0.4, seen=seen)["tray"] is None and time.monotonic() - quiet >= 0.35     # nothing new: it waits
    heard = []
    thread = threading.Thread(target=lambda: heard.append(_pulse(hub, wait=10, seen=seen)))
    thread.start()
    time.sleep(0.2)
    started = time.monotonic()
    tools.call(hub, "hub_tray_add", {"items": [{"uri": "hoard://parts/part/1"}]})
    thread.join(5)
    assert time.monotonic() - started < 2                                                            # and the tray wakes it up
    item = heard[0]["tray"]["items"][0]
    assert item["title"] == "Carcasa" and item["formats"] == ["mesh/stl"] and item["app_name"] == "Parts's Hoard"
    was = materials.look("hoard://parts/part/1")["revision"]
    parts.put("part", "1", "Carcasa", "v2", updated="2026-12-22T10:00:00Z")
    materials.refresh("parts", full=True)
    told = _pulse(hub, pieces=[{"uri": "hoard://parts/part/1", "revision": was, "title": "Carcasa"}])["revisions"]
    assert told["hoard://parts/part/1"]["revision"] != was


def test_an_order_reaches_the_window_and_its_answer_comes_back(family):  # noqa: F811
    _add, new_hub = family
    hub, stop = new_hub(), threading.Event()
    nobody = tools.call(hub, "hub_blender_scene", {})
    assert nobody["ok"] is False and nobody["code"] == "no_blender"
    ran = []
    _window(hub, {"scene": lambda c: {"ok": True, "objects": [{"name": "Cubo"}]}, "run": lambda c: ran.append(c) or {"ok": True, "result": 7},
                  "look": lambda c: {"ok": True, "png": "iVBORw0KGgo=", "facts": {"size_mm": [1, 2, 3]}}}, stop)
    try:
        assert tools.call(hub, "hub_blender_scene", {})["objects"][0]["name"] == "Cubo"
        assert tools.call(hub, "hub_blender_run", {"code": "result=7", "branch": "b1"})["result"] == 7 and ran[0]["branch"] == "b1"
        looked = tools.call(hub, "hub_blender_look", {"branch": "b1"})
        assert Path(looked["image_path"]).is_file() and looked["_images"][0]["mimeType"] == "image/png" and "png" not in looked
        assert tools.call(hub, "hub_blender", {})["windows"][0]["file"] == "/x/pieza.blend"
    finally:
        stop.set()


def test_a_piece_goes_back_as_a_revision_a_new_part_or_to_the_tray(family, tmp_path):  # noqa: F811
    add, new_hub = family
    made = []
    parts = add("parts", {"things": [MESH], "accepts": [TAKES, VARIANT]}, {"part_variant": lambda a: made.append(a) or {"ok": True}, "part_import": lambda a: {"id": "9"}})
    plain = add("plain", {"things": [MESH], "accepts": [TAKES]}, {"part_import": lambda a: made.append(a) or {"id": "2"}})
    closed = add("closed", {"things": [MESH]})
    for app in (parts, plain, closed):
        app.put("part", "1", "Carcasa", app.id)
    plain.put("part", "2", "Carcasa", "la de Blender")
    hub = new_hub()
    hub.facet("materials").refresh_all()
    facet, stl = hub.facet("blender"), tmp_path / "Carcasa.stl"
    stl.write_bytes(b"\0" * 84)

    def back(app):
        uri = f"hoard://{app}/part/1"
        return facet.give_back({"uri": uri, "revision": hub.facet("materials").look(uri)["revision"], "path": str(stl), "title": "Carcasa", "after": {"size_mm": [1, 1, 1]}})
    went = back("parts")
    assert went["how"] == "revision" and went["uri"] == "hoard://parts/part/1" and made[-1]["of"] == "1" and Path(made[-1]["path"]).name == "Carcasa.stl"
    assert back("plain")["how"] == "new" and made[-1]["from"] == "hoard://plain/part/1"              # the app is told what it comes from
    assert back("closed")["how"] == "tray" and hub.facet("tray").items()["items"][0]["title"] == "Carcasa"
    kept = facet.status()["returns"]
    assert [r["how"] for r in kept] == ["tray", "new", "revision"] and all(r["before_picture"] for r in kept)
    lineage = hub.facet("materials").lineage("hoard://plain/part/1")
    assert [m["result"]["uri"] for m in lineage["made"]] == ["hoard://plain/part/2"]


def test_a_piece_that_changed_there_too_comes_as_a_proposal(family, tmp_path):  # noqa: F811
    add, new_hub = family
    parts, opened = add("parts", {"things": [MESH], "accepts": [VARIANT]}), []
    parts.handlers = {"proposal_open": lambda a: opened.append(("open", a)) or {"ok": True, "id": "P1"}, "part_variant": lambda a: opened.append(("call", a)) or {"proposed": True},
                      "proposal_ready": lambda a: opened.append(("ready", a)) or {"ok": True}}
    parts.put("part", "1", "Carcasa", "la de ahora")
    hub = new_hub()
    hub.facet("materials").refresh_all()
    stl = tmp_path / "a.stl"
    stl.write_bytes(b"\0" * 84)
    got = hub.facet("blender").give_back({"uri": "hoard://parts/part/1", "revision": "la-de-antes", "path": str(stl), "title": "Carcasa"})
    assert got["how"] == "proposal" and got["changed_there"] is True
    assert [o[0] for o in opened] == ["open", "call", "ready"]
    assert opened[1][1]["_proposal"] == "P1" and opened[1][1]["_mode"] == "propose" and Path(opened[1][1]["path"]) != stl      # its own copy: it may be decided days later


def test_blender_is_one_more_receiver_of_the_family(family):  # noqa: F811
    add, new_hub = family
    parts = add("parts", {"things": [MESH]})
    parts.put("part", "1", "Carcasa", "v1")
    hub, stop, brought = new_hub(), threading.Event(), []
    hub.facet("materials").refresh_all()
    routes = lambda: tools.call(hub, "hub_routes", {"uri": "hoard://parts/part/1", "to": "blender"}).get("routes", [])  # noqa: E731
    assert routes() == []                                                                            # no Blender here: nothing to offer
    _window(hub, {"bring": lambda c: brought.append(c["thing"]) or {"ok": True, "objects": ["Carcasa"]}}, stop)
    try:
        assert routes()[0]["through"] == "blender"
        done = tools.call(hub, "hub_convert", {"uri": "hoard://parts/part/1", "to": "blender"})
        assert done["state"] == "done" and brought[0]["uri"] == "hoard://parts/part/1" and brought[0]["formats"] == ["mesh/stl"]
        assert hub.facet("materials").lineage("hoard://parts/part/1")["made"] == []                  # a scene is not something made from it
    finally:
        stop.set()


@pytest.mark.skipif(os.name == "nt", reason="a shell script stands for the program")
def test_the_button_installs_in_each_version(family, tmp_path, monkeypatch):  # noqa: F811
    _add, new_hub = family
    paths = []
    for version, says in (("5.2", '{"ok": true, "folder": "x"}'), ("4.5", '{"ok": false, "error": "read only"}'), ("2.9", "{}")):
        path = tmp_path / f"blender-{version}.0" / "blender"
        path.parent.mkdir()
        path.write_text(f"#!/bin/sh\necho \"$@\" > {path.parent}/args\necho '@MESA {says}'\n", encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        paths.append(str(path))
    monkeypatch.setenv("HOARD_BLENDER_PATHS", os.pathsep.join(paths))
    monkeypatch.setenv("BLENDER_USER_RESOURCES", str(tmp_path / "user"))
    hub = new_hub()
    server = serve(hub)
    try:
        base, headers = hub.config.url, ui_headers(hub)
        assert http(base + "/api/blender/install", {})[0] == 401
        rows = http(base + "/api/blender", headers=headers)[1]["blenders"]
        assert [(r["version"], r["state"]) for r in rows] == [("5.2", "missing"), ("4.5", "missing"), ("2.9", "too_old")]
        status, got = http(base + "/api/blender/install", {}, headers)
        assert [(r["version"], r["ok"]) for r in got["results"]] == [("5.2", True), ("4.5", False)] and got["results"][1]["error"] == "read only"
        sent = json.loads(Path(paths[0]).with_name("args").read_text().split("-- ", 1)[1])
        assert sent["link"] == {"hub": hub.config.url, "token_file": hub.config.token_file} and Path(sent["source"], "__init__.py").is_file()
    finally:
        server.shutdown()


def test_faustus_works_in_the_branch_and_its_last_words_close_it(family, monkeypatch):  # noqa: F811
    _add, new_hub = family
    asked = []

    class Faustus(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            self._json({"contract_version": "1.0"})

        def _json(self, body):
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked.append((self.path, body))
            if self.path.endswith("/conversations"):
                return self._json({"session_id": "chat-1"})
            self.send_response(200)
            self.end_headers()
            for event in ({"delta": "Lo miro."}, {"type": "tool_start"}, {"delta": "He **redondeado** los cantos."}):
                self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
            return None
    server = _QuietServer(("127.0.0.1", free_port()), Faustus)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    hub, stop, closed = new_hub(), threading.Event(), []
    from hoard_link.hub.copilot import proxy_for
    proxy_for(hub).urls = [f"http://127.0.0.1:{server.server_port}"]
    monkeypatch.setattr(proxy_for(hub), "placement", None)
    _window(hub, {"branch_ready": lambda c: closed.append(c) or {"ok": True}}, stop)
    try:
        got = hub.facet("blender").ask({"session": S, "branch": "b1", "text": "Redondea los cantos", "mm_per_unit": 1000, "lang": "es",
                                        "objects": [{"name": "Tapa", "size_mm": [60, 40, 3], "vertices": 8, "faces": 6}]})
        assert got["ok"] and got["chat"] == "chat-1" and got["chat_url"].endswith("/studio?s=chat-1")
        message = asked[1][1]["message"]
        assert message.startswith("Redondea los cantos") and "Tapa: 60 × 40 × 3 mm" in message and "10 mm is 0.01" in message and "hub_blender_run" in message
        assert wait_for(lambda: closed)[0]["summary"] == "He redondeado los cantos."                 # it did not say it was done: its last words do
    finally:
        stop.set()
        server.shutdown()
