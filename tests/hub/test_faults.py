"""«This is wrong» (docs/commons/faults.md): the server side of an app, the joining by cause and the place in the source."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from hoard_link import fam_faults
from hoard_link.hub import fault_where
from hoard_link.hub.faults import CLOSED, FIXED, OPEN, FaultsFacet, cause_key, plain_message, plain_route

PIXEL = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


class _Events:
    def __init__(self):
        self.seen = []

    def emit(self, name, data, source=""):
        self.seen.append((name, data))


class _Hub:
    token = "t"

    def __init__(self, folder: Path, app: Path):
        self.config = type("C", (), {"data_dir": str(folder), "url": "http://127.0.0.1:1", "faustus_urls": []})()
        self.events = _Events()
        self._app = type("A", (), {"folder": str(app), "name": "Kafka's Hoard"})()

    def get(self, ident):
        return self._app if ident == "kafka" else None


def _git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def source(tmp_path):
    app = tmp_path / "app"
    (app / "client/src").mkdir(parents=True)
    (app / "kafka_hoard").mkdir()
    (app / "client/dist/assets").mkdir(parents=True)
    (app / "client/src/Papers.jsx").write_text("import React from 'react';\n\nexport function Papers({ t, rows }) {\n  return (\n    <section className=\"papers\">\n      <h2>{t.papersTitle}</h2>\n"
                                               "      <button className=\"h-btn save-all\" onClick={() => rows.draft.save()}>{t.saveAll}</button>\n      <p className=\"note-line\">{rows.note}</p>\n    </section>\n  );\n}\n", encoding="utf-8")
    (app / "client/src/i18n.js").write_text("export const es = {\n  papersTitle: 'Papeles por guardar',\n  saveAll: 'Guardar todos',\n};\n", encoding="utf-8")
    (app / "client/src/app.css").write_text(".papers { padding: 8px; }\n\n.note-line {\n  color: #333;\n  width: 80px;\n  overflow: hidden;\n}\n", encoding="utf-8")
    (app / "kafka_hoard/routes.py").write_text("from fastapi import APIRouter\nr = APIRouter()\n\n\n@r.get('/api/papers/{paper_id}/file')\ndef paper_file(paper_id: str):\n    paper = None\n    return paper['file']\n", encoding="utf-8")
    (app / "client/dist/assets/index-DAVezr12.js").write_text("var a=1;" * 80 + 'function P({t:e,rows:n}){return j("section",{className:"papers",children:[j("button",{className:"h-btn save-all",onClick:()=>n.draft.save(),children:e.saveAll})]})}' + "var b=2;" * 80, encoding="utf-8")
    (app / ".gitignore").write_text("dist/\n")
    _git(app, "init", "-q")
    _git(app, "add", "-A")
    _git(app, "commit", "-qm", "one")
    return app


@pytest.fixture
def facet(tmp_path, source):
    made = FaultsFacet(_Hub(tmp_path / "hub", source))
    yield made
    made.close()


def _server(**more):
    return {"kind": "server", "name": "TypeError", "message": "'NoneType' object is not subscriptable", "frames": [{"file": "kafka_hoard/routes.py", "line": 8, "func": "paper_file"}], "at": time.time(), "times": 1,
            "request": {"method": "GET", "path": "/api/papers/91/file", "status": 500}, **more}


def test_same_cause_whatever_the_data():
    assert plain_route("/api/papers/91/file?x=1") == "/api/papers/…/file" and plain_route("/api/v2/papers") == "/api/v2/papers"
    assert plain_message("No paper 'P-2041' in 3f2a9c1be0774d5a") == plain_message("No paper 'P-7' in 99aa9c1be0774d5b")
    assert "'draft'" in plain_message("Cannot read properties of null (reading 'draft')")
    one, two = _server(), _server(request={"method": "GET", "path": "/api/papers/17/file"})
    assert cause_key(one) == cause_key(two)
    assert cause_key({"kind": "page", "name": "TypeError", "message": "x is undefined", "screen": "/a"}) == cause_key({"kind": "page", "name": "TypeError", "message": "x is undefined", "screen": "/b"})
    assert cause_key({"kind": "page", "name": "Error", "message": "Error", "screen": "/a"}) != cause_key({"kind": "page", "name": "Error", "message": "Error", "screen": "/b"})


def test_one_line_for_what_page_and_server_saw_of_the_same_thing(facet):
    step = {"do": "click", "name": "Ver el PDF"}
    facet.seen("kafka", {"events": [{"kind": "request", "name": "HTTP 500", "message": "Internal", "request": {"method": "GET", "path": "/api/papers/91/file", "status": 500}, "screen": "/papers/91", "step": step, "at": time.time()}]})
    facet.seen("kafka", {"events": [_server()], "version": {"commit": "abc"}})
    facet.seen("kafka", {"events": [{"kind": "page", "name": "Error", "message": "HTTP 500", "after": {"method": "GET", "path": "/api/papers/12/file", "status": 500}, "screen": "/papers/12", "step": step, "at": time.time()}]})
    facet.seen("kafka", {"events": [_server(request={"method": "GET", "path": "/api/papers/12/file"})]})
    found = facet.listing()["faults"]
    assert len(found) == 1 and found[0]["kind"] == "server" and found[0]["times"] == 2
    assert found[0]["after"] == ["Ver el PDF"] and "Ver el PDF" in found[0]["title"]["es"]
    where = facet.whole(found[0]["id"])["where"]
    assert (where[0]["file"], where[0]["line"]) == ("kafka_hoard/routes.py", 8)


def test_only_what_bothers_is_shown_and_what_stops_closes_itself(facet):
    facet.seen("kafka", {"events": [{"kind": "asset", "name": "img", "message": "/x.png", "request": {"method": "GET", "path": "/x.png"}, "screen": "/", "at": time.time()}, _server()]})
    facet._bump(facet.db.one("SELECT * FROM faults WHERE kind = 'server'"), {"step": {"do": "click", "name": "Abrir"}}, {}, count=False)
    listing = facet.listing()
    assert [f["kind"] for f in listing["faults"]] == ["server"] and listing["minor"] == 1
    ident = listing["faults"][0]["id"]
    assert {"key": ident, "screen": "", "route": "GET /api/papers/…/file", "step": "Abrir"} in facet.here("kafka")["watching"]
    for _ in range(3):
        facet.seen("kafka", {"passed": [ident]})
        facet.db.execute("UPDATE faults SET passed_at = passed_at - 60")
    row = facet._row(ident)
    assert row["status"] == CLOSED and row["closed_by"] == "stopped"
    facet.seen("kafka", {"events": [_server()]})
    row = facet._row(ident)
    assert row["status"] == OPEN and row["back"] == 1 and facet.listing()["faults"][0]["back"]


def _report(**more):
    return {"id": "f_0123456789ab", "words": "se corta", "screen": "/papers/91#x", "zone": [10, 10, 80, 20], "picture": {"whole": PIXEL, "size": [1, 1]}, "state": {"local": {"a": "1"}}, "answers": {"/api/papers": {"status": 200, "body": "[]"}},
            "place": {"sel": "p", "tag": "p", "role": "p", "name": "", "texts": [], "attrs": {"class": "note-line"}, "rules": [{"selector": ".note-line", "sheet": "/assets/i.css", "css": "color:#333;width:80px;overflow:hidden"}],
                      "line": [{"tag": "section", "class": "papers"}], "wrong": [{"kind": "cut", "sel": "p"}]}, "steps": [], "requests": [], "console": [], "errors": [], **more}


def test_a_report_is_kept_whole_once_and_says_where(facet):
    assert facet.report("kafka", _report()) == {"ok": True, "id": "f_0123456789ab"}
    assert facet.report("kafka", _report())["again"]
    whole = facet.whole("f_0123456789ab", state=True)
    assert whole["state"]["local"] == {"a": "1"} and whole["answers"]["/api/papers"]["body"] == "[]" and whole["title"]["es"] == "se corta"
    assert whole["where"][0]["file"] == "client/src/app.css" and whole["where"][0]["line"] in (3, 5, 6)
    assert (facet.folder / "f_0123456789ab" / "picture").stat().st_size > 20
    assert facet.forget("f_0123456789ab")["ok"] and not (facet.folder / "f_0123456789ab").exists()


def test_the_error_that_led_to_a_report_goes_inside_it(facet):
    error = {"kind": "page", "name": "TypeError", "message": "Cannot read properties of undefined (reading 'save')", "stack": "", "ago": 900, "step": {"do": "click", "name": "Guardar todos"}, "screen": "/"}
    facet.seen("kafka", {"events": [{**error, "at": time.time()}]})
    facet.report("kafka", _report(errors=[error]))
    listing = facet.listing(everything=True)
    assert [f["by"] for f in listing["faults"]] == ["person"]
    assert facet.whole("f_0123456789ab")["causes"][0]["times"] == 1


def test_the_place_of_an_error_in_a_build_without_names(source):
    text = (source / "client/dist/assets/index-DAVezr12.js").read_text()
    column = text.index("draft.save") + 1
    event = {"kind": "page", "name": "TypeError", "message": "Cannot read properties of undefined (reading 'save')", "stack": f"TypeError: x\n    at onClick (http://127.0.0.1:5200/assets/index-DAVezr12.js:1:{column})"}
    found = fault_where.locate(source, {"event": event})
    assert found[0]["file"] == "client/src/Papers.jsx" and abs(found[0]["line"] - 7) <= 3


def test_the_place_of_a_button_whose_text_is_in_a_table(source):
    place = {"tag": "button", "role": "button", "name": "Guardar todos", "texts": ["Guardar todos"], "attrs": {"class": "h-btn save-all"}, "line": [{"tag": "section", "class": "papers"}], "wrong": [{"kind": "dead"}], "rules": []}
    assert fault_where.locate(source, {"place": place})[0]["file"] == "client/src/Papers.jsx"


def test_a_fix_is_told_once_and_only_when_the_app_that_runs_has_it(facet, source):
    facet.report("kafka", _report())
    before = _git(source, "rev-parse", "HEAD")
    (source / "client/src/app.css").write_text(".papers { padding: 8px; }\n", encoding="utf-8")
    _git(source, "checkout", "-qb", "faults/x")
    _git(source, "commit", "-qam", "fix")
    commit = _git(source, "rev-parse", "HEAD")
    assert facet.work("f_0123456789ab", {"state": "proposed", "piece": "p_1", "before": PIXEL, "after": PIXEL})["fault"]["status"] == "proposed"
    facet.work("f_0123456789ab", {"state": "kept", "commit": commit, "branch": "faults/x"})
    assert facet.here("kafka", before)["fixed"] == []
    fixed = facet.here("kafka", commit)["fixed"]
    assert [f["text"]["es"] for f in fixed] == ["se corta"] and facet._row("f_0123456789ab")["status"] == FIXED
    facet.told({"ids": [fixed[0]["id"]]})
    assert facet.here("kafka", commit)["fixed"] == []
    assert facet.set_status("f_0123456789ab", OPEN)["fault"]["back"]


def test_a_note_from_a_test_run_joins_the_list_once(facet):
    first = facet.note("kafka", {"words": "El aviso queda detrás del fondo", "by": "usuarios", "severity": 1, "screen": "/"})
    assert facet.note("kafka", {"words": "El aviso queda detrás del fondo", "by": "usuarios", "severity": 1})["id"] == first["id"]
    assert facet.listing()["faults"][0]["times"] == 2
    facet.db.execute("UPDATE faults SET last_at = last_at - 20 * 86400")
    facet.sweep()
    assert facet._row(first["id"])["closed_by"] == "quiet"


# -- the app -----------------------------------------------------------------------------------------------------------

@pytest.fixture
def app(tmp_path, monkeypatch):
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from hoard_link import fam_gestures, family
    (tmp_path / "faustus-plugin.json").write_text(json.dumps({"id": "kafka", "name": "Kafka's Hoard", "version": "1.2.3"}))
    monkeypatch.setattr(fam_faults, "_sites", [])
    monkeypatch.setattr(family, "status", lambda: {"app": "kafka", "token_file": str(tmp_path / "data" / "mcp-token")})
    api = fastapi.FastAPI()
    sent = []
    fam_gestures.install_fastapi(api, root=tmp_path)
    site = api.state.hoard_faults
    site.up = True
    site.ask = lambda method, path, body=None, timeout=0: (sent.append((path, body)) or (200, {"ok": True})) if site.up else (0, None)
    module = tmp_path / "broken.py"
    module.write_text("def divide(total, parts, token='x'):\n    return total / parts\n")
    space: dict = {}
    exec(compile(module.read_text(), str(module), "exec"), space)

    @api.post("/api/split/{ident}")
    async def split(ident: int, data: dict):
        return space["divide"](ident, 0)

    @api.get("/api/off")
    def off():
        return fastapi.responses.JSONResponse({"error": "no", "code": "hub_unavailable"}, status_code=503)

    @api.get("/")
    def page():
        return fastapi.responses.HTMLResponse("<!doctype html><html><head><title>x</title></head><body>hola</body></html>")
    return TestClient(api, raise_server_exceptions=False), site, sent, tmp_path


def _wait(sent, count=1):
    for _ in range(60):
        if len(sent) >= count:
            return
        time.sleep(0.05)


def test_an_exception_of_the_server_is_told_with_its_frames_and_its_request(app):
    client, _site, sent, _folder = app
    for _ in range(2):
        assert client.post("/api/split/7?a=1", json={"password": "secreto", "n": 1}).status_code == 500
    _wait(sent)
    (path, body), = sent
    event, = body["events"]
    assert path == "/seen" and body["app"] == "kafka" and body["version"]["version"] == "1.2.3" and event["times"] == 2
    assert event["name"] == "ZeroDivisionError" and event["frames"][-1]["file"] == "broken.py" and event["frames"][-1]["values"]["total"] == "7" and "token" not in event["frames"][-1]["values"]
    assert event["request"]["route"] == "/api/split/{ident}" and event["request"]["query"] == "a=1" and "secreto" not in event["request"]["body"]


def test_something_switched_off_is_not_a_fault(app):
    client, _site, sent, _folder = app
    assert client.get("/api/off").status_code == 503
    time.sleep(1)
    assert sent == []


def test_the_watcher_goes_first_and_the_outbox_keeps_what_the_hub_misses(app):
    client, site, sent, folder = app
    html = client.get("/").text
    assert html.index("faults-watch.js") < html.index("<title>") < html.index("gestures.js")
    assert "__hoardWatch" in client.get("/api/family/faults-watch.js").text and client.get("/api/family/faults/version").json()["version"] == "1.2.3"
    site.up = False
    answer = client.post("/api/family/faults/report", json={"words": "mal"})
    assert answer.status_code == 202 and answer.json()["waiting"] and (folder / "data" / fam_faults.OUTBOX).is_file()
    site.up = True
    client.get("/api/family/faults/here?screen=/")
    kept = [body for path, body in sent if path == "/report"]
    assert kept[0]["words"] == "mal" and kept[0]["id"] == answer.json()["id"] and not (folder / "data" / fam_faults.OUTBOX).exists()


def test_the_node_twin_says_the_same(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("no node")
    commons = Path(__file__).resolve().parents[2] / "js" / "hoard-commons"
    (tmp_path / "server").mkdir()
    (tmp_path / "server" / "a.mjs").write_text("export function open(paper) { return paper.file; }\n")
    script = tmp_path / "t.mjs"
    script.write_text(f"""
import {{ framesOf, injectWatch, commitOf }} from {json.dumps((commons / "fam-faults.js").as_uri())};
import {{ open }} from {json.dumps((tmp_path / "server" / "a.mjs").as_uri())};
let out; try {{ open(null); }} catch (e) {{ out = framesOf(e.stack, {json.dumps(str(tmp_path))}); }}
console.log(JSON.stringify([out, injectWatch('<html><head><title>x</title></head></html>'), commitOf({json.dumps(str(Path(__file__).resolve().parents[2]))}).length]));
""")
    frames, html, commit = json.loads(subprocess.run([node, str(script)], check=True, capture_output=True, text=True).stdout)
    assert frames[-1] == {"file": "server/a.mjs", "line": 1, "func": "open"} and html.startswith("<html><head><script src=") and commit in (0, 40)
