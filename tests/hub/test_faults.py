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

        self.night = None

    def get(self, ident):
        return self._app if ident == "kafka" else None

    def facet(self, ident):
        return self.night if ident == "night" else None


class _Night:
    """The queue and the deliveries of Faustus, as the ``night`` facet gives them."""

    def __init__(self):
        self.queue, self.removed, self.found = [], [], {"ok": True}

    def _json(self, method, path, body=None, timeout=0):
        if path == "/queue":
            self.queue.append(body)
            return {"ok": True, "mark": {"id": f"m_{len(self.queue):012x}"}}
        if path.endswith("/remove"):
            self.removed.append(path.split("/")[2])
            return {"ok": True}
        return self.found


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


def test_a_router_with_a_prefix_is_found_behind_whoever_calls_it(source):
    (source / "client/src/find.js").write_text("export const find = (q) => fetch('/api/family/sources?' + q);\n", encoding="utf-8")
    (source / "kafka_hoard/sources.py").write_text("router = APIRouter()\n\n\n@router.get('/family/sources')\ndef sources(query: str):\n    return {}\n", encoding="utf-8")
    _git(source, "add", "-A")
    _git(source, "commit", "-qm", "two")
    asked = [{"method": "GET", "path": "/api/family/sources?query=a", "status": 404, "ago": 900}]
    found = fault_where.locate(source, {"requests": asked})
    assert (found[0]["file"], found[0]["kind"]) == ("kafka_hoard/sources.py", "route") and found[1]["file"] == "client/src/find.js"


def test_what_a_build_reads_keeps_its_names_and_a_colour_can_come_from_around(source):
    (source / "client/src/Papers.jsx").write_text((source / "client/src/Papers.jsx").read_text() + "\n" * 40 + "export const Row = ({ uri }) => <b className=\"row-name\">{uri.value.id}</b>;\n", encoding="utf-8")
    text = "var a=1;" * 80 + "function q({uri:n}){return n.value.id}" + "var b=2;" * 80
    (source / "client/dist/assets/index-DAVezr12.js").write_text(text, encoding="utf-8")
    event = {"kind": "page", "name": "TypeError", "message": "Cannot read properties of undefined (reading 'id')", "stack": f"TypeError: x\n    at q (http://127.0.0.1:5200/assets/index-DAVezr12.js:1:{text.index('.id}') + 2})"}
    found = fault_where.locate(source, {"event": event})[0]
    assert found["file"] == "client/src/Papers.jsx" and "uri.value.id" in found["text"]
    rules = [{"selector": ".papers", "sheet": "/assets/i.css", "css": "padding: 8px; color: #333;", "above": True}, {"selector": ".note-line", "sheet": "/assets/i.css", "css": "width: 80px;"}]
    (source / "client/src/app.css").write_text(".note-line { width: 80px; }\n" + "\n" * 30 + ".papers { padding: 8px; color: #333; }\n", encoding="utf-8")
    place = {"tag": "b", "role": "b", "name": "", "texts": [], "attrs": {}, "line": [], "rules": rules, "wrong": [{"kind": "contrast"}]}
    assert fault_where.locate(source, {"place": place})[0]["line"] == 32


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


def test_a_faustus_that_does_not_take_reports_is_asked_once(facet):
    facet.report("kafka", _report())
    asked = []
    facet._faustus = lambda path, body, timeout=0: asked.append(body["id"]) or {"ok": False, "status": 401}
    facet._hand_over()
    facet._hand_over()
    assert asked == ["f_0123456789ab"] and facet.repair("f_0123456789ab", {})["code"] == "faustus_older"
    facet._ask_again, facet._faustus = 0, lambda path, body, timeout=0: {"ok": True, "state": "queued"}
    facet._hand_over()
    assert facet.listing()["faults"][0]["work"]["state"] == "queued"


def _until(true, seconds=3.0):
    end = time.time() + seconds
    while not true() and time.time() < end:
        time.sleep(0.01)
    return true()


def test_what_somebody_points_at_waits_for_the_night_and_comes_back_written(facet):
    night = facet.hub.night = _Night()
    facet._faustus = lambda path, body, timeout=0: {"ok": False, "status": 401}
    error = {"kind": "page", "name": "TypeError", "message": "Cannot read properties of undefined (reading 'save')", "stack": "", "ago": 900, "step": {"do": "click", "name": "Guardar todos"}, "screen": "/"}
    facet.report("kafka", _report(errors=[error], steps=[{"do": "click", "text": "Pulsar «Guardar todos»"}], requests=[{"method": "GET", "path": "/api/papers", "status": 500}], window={"width": 390, "height": 844, "theme": "dark"}))
    facet._hand_over()
    facet._hand_over()
    assert len(night.queue) == 1 and facet.listing()["faults"][0]["work"] == {"state": "queued", "when": "tonight", "at": facet.listing()["faults"][0]["work"]["at"]}
    sent = night.queue[0]
    assert sent["title"] == "Kafka: se corta" and sent["when"] == "tonight" and len(sent["instruction"]) < 4000
    for said in ("«se corta»", "/papers/91", "390×844 dark", "texto cortado", "reading 'save'", "GET /api/papers 500", "1. Pulsar «Guardar todos»", "client/src/app.css:", "overflow: hidden;"):
        assert said in sent["instruction"], said
    night.found = {"ok": True, "pieces": [{"id": "p_00000000000a", "mark": "m_000000000001"}, {"id": "p_00000000000b", "mark": "m_other"}]}
    facet._follow()
    fault = facet.listing()["faults"][0]
    assert (fault["status"], fault["work"]["state"], fault["work"]["piece"]) == (OPEN, "written", "p_00000000000a")
    facet._faustus = lambda path, body, timeout=0: None
    assert facet.repair("f_0123456789ab", {})["code"] == "faustus_unavailable"


def test_what_is_taken_back_or_closed_leaves_the_queue_of_the_night(facet):
    night = facet.hub.night = _Night()
    facet._faustus = lambda path, body, timeout=0: {"ok": False, "status": 404}
    facet.report("kafka", _report())
    facet._hand_over()
    facet.forget("f_0123456789ab")
    assert _until(lambda: night.removed == ["m_000000000001"])
    noted = facet.note("kafka", {"words": "El aviso queda detrás del fondo", "by": "usuarios", "how": "Abrir Ajustes con el aviso puesto"})["id"]
    facet._hand_over()
    assert len(night.queue) == 1                              # only what a person pointed at goes by itself
    assert facet.repair(noted, {"when": "now"})["fault"]["work"]["state"] == "queued" and night.queue[1]["when"] == "now" and "Abrir Ajustes" in night.queue[1]["instruction"]
    facet.set_status(noted, CLOSED)
    assert _until(lambda: night.removed[1:] == ["m_000000000002"]) and "state" not in facet.whole(noted)["work"]
    facet.set_status(noted, OPEN)
    facet.repair(noted, {})
    facet._looked, night.found = 0, {"ok": True, "questions": [{"id": "p_1", "mark": "m_000000000003", "question": "¿Qué ventana tapa el aviso?"}]}
    facet._follow()
    assert facet.whole(noted)["work"]["refusal"]["es"] == "¿Qué ventana tapa el aviso?"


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
