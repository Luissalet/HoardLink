"""``fam_place`` and ``fam-place.js``: an app without a page says where a thing was left, and never waits nor fails for it."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from hoard_link import fam_place, family

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def hub(monkeypatch):
    got = []

    class Page(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def _answer(self, body):
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            got.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self._answer({"ok": True})

        def do_GET(self):
            got.append((self.path, None))
            self._answer({"ok": True, "days": 3})

    server = HTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("HOARD_HUB_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setitem(family._state, "hub_url", None)                       # whatever another test configured
    yield got
    server.shutdown()


def wait_for(got, n=1):
    end = time.time() + 10
    while len(got) < n and time.time() < end:
        time.sleep(.02)
    return got


def test_python_says_it_and_reads_it(hub):
    fam_place.left("hoard://vulcan/asset/7", title="Carcasa", did={"text": {"es": "Escalaste a 40 mm", "en": "Scaled to 40 mm"}}, left=["Hacer el agujero"], view={"tab": "print"})
    path, body = wait_for(hub)[0]
    assert path == "/api/places" and body["uri"] == "hoard://vulcan/asset/7" and body["title"] == "Carcasa" and body["left"] == ["Hacer el agujero"] and body["view"] == {"tab": "print"}
    assert fam_place.where("hoard://vulcan/asset/7")["days"] == 3
    assert "uri=hoard%3A%2F%2Fvulcan%2Fasset%2F7" in hub[-1][0]


def test_without_a_hub_nothing_happens(monkeypatch):
    monkeypatch.setenv("HOARD_HUB_URL", "http://127.0.0.1:9")
    monkeypatch.setitem(family._state, "hub_url", None)
    began = time.monotonic()
    fam_place.left("hoard://vulcan/asset/7", title="Carcasa")
    assert time.monotonic() - began < .5
    assert not (fam_place.where("hoard://vulcan/asset/7") or {}).get("ok")


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not here")
def test_node_says_the_same(hub, tmp_path):
    script = tmp_path / "left.mjs"
    script.write_text(f"""import {{ placeLeft, placeWhere }} from {json.dumps((ROOT / 'js/hoard-commons/fam-place.js').as_uri())};
await placeLeft({{ uri: 'hoard://links/item/3', title: 'Un enlace', left: ['Leerlo'] }});
console.log(JSON.stringify(await placeWhere('hoard://links/item/3')));""", encoding="utf-8")
    done = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.strip().splitlines()[-1])["days"] == 3
    path, body = hub[0]
    assert path == "/api/places" and body["uri"] == "hoard://links/item/3" and body["left"] == ["Leerlo"]
