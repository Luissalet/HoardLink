"""The gestures module in the pages of an app: hoard_link/fam_gestures.py and its Node twin."""
from __future__ import annotations

import http.server
import json
import re
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi import FastAPI                                                      # noqa: E402
from fastapi.testclient import TestClient                                        # noqa: E402

from hoard_link import fam_gestures, family                                      # noqa: E402
from hoard_link.service import install_spa                                       # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
COMMONS = ROOT / "js" / "hoard-commons"


@pytest.fixture
def hub():
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.command, self.path, self.headers.get("Authorization"), self.headers.get("Range")))
            length = int(self.headers.get("Content-Length") or 0)
            sent = self.rfile.read(length) if length else b""
            body = b"0123456789"[2:5] if self.headers.get("Range") else json.dumps({"ok": True, "sent": sent.decode()}).encode()
            self.send_response(206 if self.headers.get("Range") else 200)
            self.send_header("Content-Type", "audio/wav" if self.headers.get("Range") else "application/json")
            self.send_header("Content-Length", str(len(body)))
            if self.headers.get("Range"):
                self.send_header("Content-Range", "bytes 2-4/10")
            self.end_headers()
            self.wfile.write(body)
        do_POST = do_GET

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", seen
    server.shutdown()


def _app(tmp_path, monkeypatch, hub_url=None, **options):
    monkeypatch.setenv("HOARD_COPILOT", "0")
    dist = tmp_path / "demo" / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<!doctype html><html><body><h1>Demo</h1></body></html>", encoding="utf-8")
    (tmp_path / "demo" / "faustus-plugin.json").write_text(json.dumps({"id": "demo", "name": "Demo's Hoard", "x-family": {"open": [
        {"uri": "hoard://demo/paper/{id}", "path": "/#/papers/{id}"}, {"uri": "hoard://demo/paper/{id}", "locator": "p{n}", "path": "/#/papers/{id}?p={n}"}]}}))
    family.configure("demo", str(tmp_path / "data"), hub=hub_url)
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "mcp-token").write_text("t" * 40)
    app = FastAPI()
    install_spa(app, dist, **options)
    return TestClient(app)


def test_install_spa_puts_the_module_in_every_page_and_serves_what_it_needs(tmp_path, monkeypatch):
    client = _app(tmp_path, monkeypatch)
    for page in ("/", "/papers/3"):
        assert client.get(page).text.count(fam_gestures.SCRIPT_PATH) == 1
    assert "rowsHook" in client.get(fam_gestures.FAST_PATH).text
    assert "customElements.define('hoard-preview'" in client.get(fam_gestures.SCRIPT_PATH).text
    theme = client.get(fam_gestures.THEME_PATH)
    assert "--hoard-accent" in theme.text                      # the tone of each app; the windows take their look from the page
    assert client.get(fam_gestures.THEME_PATH, headers={"If-None-Match": theme.headers["etag"]}).status_code == 304
    for name in fam_gestures.FONTS:
        assert client.get(fam_gestures.FONTS_PATH + name).content[:4] == b"wOF2"
    assert client.get(fam_gestures.FONTS_PATH + "../hoard-theme.css").status_code == 404
    info = client.get(fam_gestures.INFO_PATH).json()
    assert info == {"ok": True, "app": "demo", "name": "Demo's Hoard", "hub": fam_gestures.HUB_PATH, "things": False,
                    "open": [{"uri": "hoard://demo/paper/{id}", "path": "/#/papers/{id}"}]}


def test_every_module_a_page_asks_for_is_there_before_the_page_of_the_app(tmp_path, monkeypatch):
    client = _app(tmp_path, monkeypatch)                                       # with the route that answers any address with its page
    for path in fam_gestures.GESTURES_PUBLIC_PATHS:
        answer = client.get(path)
        assert answer.status_code == 200 and "text/html" not in answer.headers["content-type"], path
    assert client.get("/api/family/model/waits").json()["ok"]


@pytest.mark.parametrize("how", ["argument", "environment"])
def test_an_app_can_leave_the_gestures_out(tmp_path, monkeypatch, how):
    if how == "environment":
        monkeypatch.setenv("HOARD_GESTURES", "0")
    client = _app(tmp_path, monkeypatch, **({"gestures": False} if how == "argument" else {}))
    assert fam_gestures.SCRIPT_PATH not in client.get("/").text
    assert client.get(fam_gestures.SCRIPT_PATH).status_code == 404


def test_the_page_reaches_the_hub_through_the_app_with_its_token(tmp_path, monkeypatch, hub):
    url, seen = hub
    client = _app(tmp_path, monkeypatch, url)
    base = fam_gestures.HUB_PATH
    assert client.get(base + "/api/things/preview?uri=hoard%3A%2F%2Fdemo%2Fpaper%2F1").json()["ok"]
    assert seen[-1] == ("GET", "/api/things/preview?uri=hoard%3A%2F%2Fdemo%2Fpaper%2F1", "Bearer " + "t" * 40, None)
    part = client.get(base + "/api/things/asset?n=1", headers={"Range": "bytes=2-4"})
    assert (part.status_code, part.content, part.headers["content-range"]) == (206, b"234", "bytes 2-4/10")
    assert client.post(base + "/api/materials/convert", json={"uri": "hoard://demo/paper/1"}).json()["sent"] == '{"uri":"hoard://demo/paper/1"}'
    before = len(seen)
    for method, path in (("GET", "/api/config"), ("POST", "/api/apps/demo/stop"), ("POST", "/api/things"), ("GET", "/api/things/../config")):
        assert client.request(method, base + path).status_code in (404, 405)
    assert len(seen) == before


def test_a_hub_that_is_down_is_said_in_one_answer(tmp_path, monkeypatch):
    client = _app(tmp_path, monkeypatch, "http://127.0.0.1:9")
    got = client.get(fam_gestures.HUB_PATH + "/api/tray")
    assert got.status_code == 200 and got.json() == {"ok": False, "reason": "hub_unavailable"}      # said, not logged as an error
    assert client.get(fam_gestures.HUB_PATH + "/api/things/asset?n=1").status_code == 503             # an image cannot say it


def test_the_node_copies_are_the_same_files():
    for name in ("gestures.js", "player.js", *fam_gestures.COMPARE_PATHS.values(), "hoard-theme.css", *("fonts/" + f for f in fam_gestures.FONTS)):
        assert (COMMONS / name).read_bytes() == (ROOT / "hoard_link" / "ui" / name).read_bytes(), name


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_node_twin_says_the_same(tmp_path):
    for name in ("gestures.js", "player.js", *fam_gestures.COMPARE_PATHS.values()):
        subprocess.run(["node", "--check", str(COMMONS / name)], check=True)
    source = (COMMONS / "fam-gestures.js").read_text(encoding="utf-8")
    for name in ("GET_ALLOWED", "POST_ALLOWED", "FILES"):
        node = re.search(rf"{name} = /\^?(.*?)\$?/;", source).group(1).replace("\\/", "/")
        assert node == getattr(fam_gestures, name).pattern
    server = tmp_path / "server"
    shutil.copytree(COMMONS, server / "hoard-commons")
    shutil.copy2(ROOT / "js" / "hoard-link.js", server / "hoard-link.js")
    (tmp_path / "package.json").write_text('{"type":"module"}')
    (tmp_path / "faustus-plugin.json").write_text('{"id":"demo","name":"Demo\'s Hoard"}')
    script = """
      import { installGestures, injectGestures, describe, GESTURES_PUBLIC_PATHS } from "./server/hoard-commons/fam-gestures.js";
      const routes = []; const app = { get: (p) => routes.push(String(p)), post: (p) => routes.push("POST " + p) };
      console.log(JSON.stringify({ first: installGestures(app, { root: "./dist" }), again: installGestures(app, {}), routes,
        html: injectGestures(injectGestures("<body>a</body>")), about: describe({ id: "x", "x-family": { open: [{ uri: "u", path: "p" }, { uri: "u", path: "p", locator: "l" }] } }), open: GESTURES_PUBLIC_PATHS }));"""
    (tmp_path / "t.mjs").write_text(script)
    out = json.loads(subprocess.run(["node", "t.mjs"], cwd=tmp_path, check=True, capture_output=True, text=True).stdout)
    assert out["first"]["installed"] and out["again"] == out["first"] and {*fam_gestures.COMPARE_PATHS, *fam_gestures.VOICE_PATHS, fam_gestures.FAST_PATH, fam_gestures.WORLD_PATH} <= set(out["routes"])
    assert out["html"] == '<body>a<script type="module" src="/api/family/gestures.js"></script></body>'
    assert out["about"] == fam_gestures.describe({"id": "x", "x-family": {"open": [{"uri": "u", "path": "p"}]}})
    assert out["open"] == list(fam_gestures.GESTURES_PUBLIC_PATHS)
