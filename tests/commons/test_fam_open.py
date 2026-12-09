"""«Family links» (hoard_link.fam_open, its Node twin js/hoard-commons/fam-open.js and the script's two copies) against a
toy hub.

The toy hub answers what the module uses: ``GET /api/open`` (resolve), ``POST /api/open`` (open in the app's window),
``GET /api/apps`` (names and addresses) and ``POST /api/apps/mopple/call`` (the central memory's ``mopple_where``).
All data is invented."""
from __future__ import annotations

import json
import subprocess
import tempfile
import textwrap
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from hoard_link import fam_know as know, fam_open as fo, fam_related as rel, family
from hoard_link.uri_links_element import URI_LINKS_JS
from tests.commons.jsrun import JS_DIR, ROOT, node

TOKEN = "toy-token-456"
RESOLVED = {"ok": True, "uri": "hoard://kafka/document/7", "locator": "page:3", "uri_app": "kafka", "app": "kafka",
            "app_name": "Kafka's Hoard", "state": "running", "launchable": True, "action": "open",
            "url": "http://127.0.0.1:5200/#/documentos/7?p=3", "exact": True, "locator_used": True,
            "pattern": {"uri": "hoard://kafka/document/{id}", "path": "/#/documentos/{id}?p={page}"},
            "reason": "pattern", "note": {"es": "Abre el documento.", "en": "Opens the document."}}

#: texts and the URIs both finders must agree on
FIND_CASES = [
    "see hoard://kafka/document/41#page:3, and hoard://links/link/7.",
    "x hoard://Kafka/doc/1 y hoard://a/b nohoard://x/y/z mail.hoard://x/y/z",
    "(hoard://talos/digest/meeting-3) **hoard://mopple/skill/a%20b** «hoard://people/person/9»",
    "hoard://kafka/document/41# `hoard://x/y/z` hoard://x/y/z/w#sec-2; end",
    "hoard://hypatia/question/q%E9 hoard://links/document/article-12#p-0123456789abcdef-4…",
    "line one\nhoard://darwin/source/12\thoard://coase/case/3?\"quoted hoard://cicero/deck/5\"",
]


class ToyHub:
    def __init__(self):
        self.open_answer = (200, RESOLVED)
        self.post_answer = lambda body: (200, {**RESOLVED, "opened": True, "mode": "window"})
        self.where = lambda args: {"ok": True, "uri": args["thing"], "app": "kafka", "kind": "document", "record": "7",
                                   "title": "  Lease   renewal 2026 ", "source": {}, "by_app": "kafka"}
        self.memory = "running"
        self.delay = 0.0
        self.apps = [{"id": "kafka", "name": "Kafka's Hoard", "url": "http://127.0.0.1:5200"},
                     {"id": "talos", "name": "Talos's Hoard", "url": "http://127.0.0.1:5260/"}]
        self.gets: list[str] = []
        self.posts: list[dict] = []
        self.calls: list[dict] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, payload):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

            def do_GET(self):  # noqa: N802
                outer.gets.append(self.path)
                url = urlsplit(self.path)
                if self.headers.get("Authorization") != "Bearer " + TOKEN:
                    return self._send(401, {"ok": False, "error": "token"})
                if url.path == "/api/apps":
                    return self._send(200, {"apps": outer.apps})
                if url.path == "/api/open":
                    status, body = outer.open_answer
                    return self._send(status, body(parse_qs(url.query)) if callable(body) else body)
                return self._send(404, {"ok": False, "error": "not found"})

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.headers.get("Authorization") != "Bearer " + TOKEN:
                    return self._send(401, {"ok": False, "error": "use the hub's page or send the hub's bearer token"})
                if self.path == "/api/open":
                    outer.posts.append({"body": body, "app": self.headers.get("X-Hoard-App")})
                    status, answer = outer.post_answer(body)
                    return self._send(status, answer)
                if self.path != "/api/apps/mopple/call":
                    return self._send(404, {"ok": False, "error": "unknown app"})
                outer.calls.append({"tool": body.get("tool"), "args": body.get("arguments")})
                base = {"app": "mopple", "tool": body.get("tool"), "contract": "shared", "ms": 2}
                if outer.memory != "running":
                    return self._send(502, {"ok": False, "status": None, "error": "not reachable", **base})
                if outer.delay:
                    time.sleep(outer.delay)
                return self._send(200, {"ok": True, "status": 200, "result": outer.where(body.get("arguments")), **base})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def _no_script_left_installed(monkeypatch):
    """``install_fastapi`` notes, for the whole process, that this app serves the script (an app is one process). A
    test must not leave that note for the tests that follow."""
    monkeypatch.setattr(fo, "_installed_script", fo._installed_script)


@pytest.fixture
def hub(tmp_path, monkeypatch):
    toy = ToyHub()
    monkeypatch.setattr(family, "_state", family.status())
    monkeypatch.setattr(know, "_cache", {})
    token_file = tmp_path / "mcp-token"
    token_file.write_text(TOKEN, encoding="utf-8")
    family.configure("people", tmp_path, token_file=str(token_file), hub=toy.url)
    fo.forget()
    try:
        yield toy
    finally:
        fo.forget()
        toy.close()


# ---------------------------------------------------------------------------------------------------------------------
# the URI
# ---------------------------------------------------------------------------------------------------------------------

def test_parse_follows_the_hub_grammar():
    assert fo.parse(" hoard://kafka/document/41#page%3A3 ") == {"uri": "hoard://kafka/document/41", "app": "kafka",
                                                                 "kind": "document", "id": "41", "locator": "page:3"}
    assert fo.parse("hoard://talos/digest/meeting-3/part%202")["id"] == "meeting-3/part 2"
    assert fo.parse("hoard://kafka/series")["id"] == ""
    for bad in (None, "", "hoard://Kafka/x/1", "hoard://k/a b", "http://kafka/x/1", "hoard:///x/1",
                "hoard://" + "k" * 65 + "/x/1", "hoard://k/" + "x" * fo.MAX_URI):
        assert fo.parse(bad) is None, bad


def test_find_uris_trims_punctuation_and_skips_lookalikes():
    got = fo.find_uris(FIND_CASES[0])
    assert got == [{"uri": "hoard://kafka/document/41", "locator": "page:3", "start": 4, "end": 36},
                   {"uri": "hoard://links/link/7", "locator": None, "start": 42, "end": 62}]
    assert fo.find_uris(FIND_CASES[1]) == []                     # capital app, no id, glued to a word or a host
    assert [u["uri"] for u in fo.find_uris(FIND_CASES[2])] == [
        "hoard://talos/digest/meeting-3", "hoard://mopple/skill/a%20b", "hoard://people/person/9"]
    assert fo.find_uris(FIND_CASES[4])[0]["uri"] == "hoard://hypatia/question/q%E9"
    assert fo.find_uris(FIND_CASES[4])[1]["locator"] == "p-0123456789abcdef-4"
    assert fo.find_uris("hoard://k/x/" + "y" * 3000) == []
    assert fo.find_uris(None) == [] and fo.find_uris("no uri here") == []


# ---------------------------------------------------------------------------------------------------------------------
# resolve and open
# ---------------------------------------------------------------------------------------------------------------------

def test_related_open_target_runs_this_one(hub, monkeypatch):
    seen, original = [], fo.open_target
    monkeypatch.setattr(fo, "open_target", lambda *a, **k: seen.append((a, k)) or {"ok": True})
    assert rel.open_target("hoard://links/link/7", "p3", timeout_s=0.7) == {"ok": True}
    assert seen == [(("hoard://links/link/7", "p3"), {"timeout_s": 0.7, "fetch": rel._fetch})]
    monkeypatch.setattr(fo, "open_target", original)
    hub.open_answer = (200, {"url": "http://127.0.0.1:5181/#/links/7", "app": "links", "state": "running", "exact": True})
    assert rel.open_target("hoard://links/link/7") == {"ok": True, "url": "http://127.0.0.1:5181/#/links/7",
                                                       "app": "links", "state": "running", "exact": True, "via": "hub"}


def test_open_target_full_carries_what_the_page_needs(hub):
    got = fo.open_target("hoard://kafka/document/7", " page:3 ", full=True)
    assert got == {"ok": True, "url": RESOLVED["url"], "app": "kafka", "state": "running", "exact": True, "via": "hub",
                   "uri": "hoard://kafka/document/7", "locator": "page:3", "app_name": "Kafka's Hoard",
                   "action": "open", "note": RESOLVED["note"], "reason": "pattern"}
    assert hub.gets[-1] == "/api/open?uri=hoard%3A%2F%2Fkafka%2Fdocument%2F7&locator=page%3A3"
    hub.open_answer = (200, {**RESOLVED, "action": "start", "state": "stopped"})
    assert fo.open_target("hoard://kafka/document/7", full=True)["action"] == "start"
    hub.open_answer = (400, {"ok": False, "error": "bad_uri"})
    assert fo.open_target("hoard://kafka/document/7", full=True) == {"ok": False, "uri": "hoard://kafka/document/7",
                                                                    "app": "kafka", "reason": "bad_uri"}
    hub.open_answer = (404, {"ok": False})                            # an older hub: the app's address, flagged
    got = fo.open_target("hoard://talos/digest/1", full=True)
    assert got["url"] == "http://127.0.0.1:5260" and got["exact"] is False and got["via"] == "app"
    assert got["app_name"] == "Talos's Hoard" and got["action"] == "open" and got["reason"] == "hub_unknown"
    hub.open_answer = (200, {**RESOLVED, "url": "javascript:alert(1)"})
    assert fo.open_target("hoard://kafka/document/7", full=True)["via"] == "app"
    assert fo.open_target("hoard://nobody/x/1", full=True) == {"ok": False, "app": "nobody", "reason": "no_target",
                                                              "uri": "hoard://nobody/x/1"}


def test_open_in_app_relays_with_the_apps_token(hub):
    got = fo.open_in_app("hoard://kafka/document/7", "page:3")
    assert got["ok"] is True and got["opened"] is True and got["status"] == 200 and "pattern" not in got
    assert hub.posts == [{"body": {"uri": "hoard://kafka/document/7", "start": False, "locator": "page:3"}, "app": "people"}]
    hub.post_answer = lambda body: (409, {**RESOLVED, "ok": False, "status": 409, "code": "not_running",
                                          "action": "start"}) if not body["start"] else (200, {**RESOLVED, "opened": True})
    stopped = fo.open_in_app("hoard://kafka/document/7")
    assert stopped["ok"] is False and stopped["status"] == 409 and stopped["code"] == "not_running"
    started = fo.open_in_app("hoard://kafka/document/7", start=True, mode="browser")
    assert started["ok"] is True and hub.posts[-1]["body"] == {"uri": "hoard://kafka/document/7", "start": True, "mode": "browser"}
    hub.post_answer = lambda body: (200, {**RESOLVED, "opened": False, "mode": "headless"})
    assert fo.open_in_app("hoard://kafka/document/7")["opened"] is False
    sent = len(hub.posts)
    assert fo.open_in_app("javascript:alert(1)") == {"ok": False, "status": 400, "reason": "bad_uri"}
    assert fo.open_in_app("hoard://k/a b")["reason"] == "bad_uri" and len(hub.posts) == sent


def test_open_in_app_without_a_hub_answers_fast(tmp_path, monkeypatch):
    monkeypatch.setattr(family, "_state", family.status())
    family.configure("people", tmp_path, hub="http://127.0.0.1:9")
    started = time.monotonic()
    got = fo.open_in_app("hoard://kafka/document/7")
    assert got == {"ok": False, "status": 502, "reason": "hub_unavailable", "uri": "hoard://kafka/document/7"}
    assert fo.open_target("hoard://kafka/document/7", full=True)["reason"] == "no_target"
    assert time.monotonic() - started < 4


# ---------------------------------------------------------------------------------------------------------------------
# describe
# ---------------------------------------------------------------------------------------------------------------------

def test_describe_names_the_item_from_the_memory_and_caches_it(hub):
    got = fo.describe("hoard://kafka/document/7#page:3")
    assert got == {"ok": True, "uri": "hoard://kafka/document/7", "app": "kafka", "kind": "document", "id": "7",
                   "locator": "page:3", "title": "Lease renewal 2026", "app_name": "Kafka's Hoard", "known": True,
                   "reason": None}
    assert hub.calls == [{"tool": "mopple_where", "args": {"thing": "hoard://kafka/document/7"}}]
    again = fo.describe("hoard://kafka/document/7")
    assert again["cached"] is True and again["title"] == "Lease renewal 2026" and again["locator"] is None
    assert len(hub.calls) == 1


def test_describe_without_the_item_or_the_memory_still_names_app_and_type(hub):
    hub.where = lambda args: {"ok": False, "kind": "not_found", "error": "No visible item matches that URI"}
    got = fo.describe("hoard://talos/digest/meeting-3")
    assert got["ok"] is True and got["title"] is None and got["known"] is False and got["reason"] == "not_found"
    assert (got["app"], got["kind"], got["id"], got["app_name"]) == ("talos", "digest", "meeting-3", "Talos's Hoard")
    hub.memory = "down"
    down = fo.describe("hoard://kafka/document/8")
    assert down["reason"] == "memory_unavailable" and down["title"] is None and down["kind"] == "document"
    assert fo.describe("not a uri") == {"ok": False, "reason": "bad_uri"}


def test_describe_never_waits_past_its_budget(hub):
    hub.delay = 3.0
    started = time.monotonic()
    got = fo.describe("hoard://kafka/document/9", timeout_s=0.4)
    assert time.monotonic() - started < 1.0
    assert got["reason"] == "timeout" and got["title"] is None and got["app"] == "kafka"
    calls = len(hub.calls)
    assert fo.describe("hoard://kafka/document/9", timeout_s=0.4)["cached"] is True     # a failure is kept briefly
    assert len(hub.calls) == calls


def test_describe_is_bounded_when_the_memory_hangs(hub, monkeypatch):
    hub.delay = 2.0
    monkeypatch.setattr(fo, "_slots", threading.BoundedSemaphore(2))
    reasons = [fo.describe(f"hoard://kafka/document/{n}", timeout_s=0.1)["reason"] for n in range(4)]
    assert reasons[:2] == ["timeout", "timeout"] and reasons[2:] == ["busy", "busy"]


def test_never_raises(hub, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("kaput")
    monkeypatch.setattr(fo, "_fetch", boom)
    assert fo.open_target("hoard://kafka/document/7")["reason"] == "error"
    assert fo.open_in_app("hoard://kafka/document/7")["reason"] == "error"
    assert fo.apps() == {}
    monkeypatch.setattr(know, "where", boom)
    assert fo.describe("hoard://kafka/document/70")["reason"] == "memory_unavailable"


# ---------------------------------------------------------------------------------------------------------------------
# the routes
# ---------------------------------------------------------------------------------------------------------------------

def _client(**options):
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    app = fastapi.FastAPI()

    @app.get("/{rest:path}")
    def catch_all(rest: str):
        return {"spa": rest}

    @app.post("/{rest:path}")
    def catch_all_post(rest: str):
        return {"spa_post": rest}

    assert fo.install_fastapi(app, **options) == {"installed": True, "path": fo.OPEN_PATH,
                                                  "script": None if options.get("script") is False else fo.SCRIPT_PATH}
    return TestClient(app)


def test_routes_resolve_open_describe_and_serve_the_script(hub):
    client = _client()
    res = client.get(fo.OPEN_PATH, params={"uri": "hoard://kafka/document/7", "locator": "page:3"})
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    assert res.json()["url"] == RESOLVED["url"] and res.json()["action"] == "open"
    assert client.get(fo.OPEN_PATH, params={"uri": "javascript:alert(1)"}).status_code == 400
    opened = client.post(fo.OPEN_PATH, json={"uri": "hoard://kafka/document/7", "locator": "page:3"})
    assert opened.status_code == 200 and opened.json()["opened"] is True
    assert hub.posts[-1]["body"] == {"uri": "hoard://kafka/document/7", "start": False, "locator": "page:3"}
    hub.post_answer = lambda body: (409, {**RESOLVED, "ok": False, "code": "not_running", "action": "start"})
    assert client.post(fo.OPEN_PATH, json={"uri": "hoard://kafka/document/7"}).status_code == 409
    assert client.post(fo.OPEN_PATH, json={"uri": "hoard://kafka/document/7", "start": "yes"}).json()["code"] == "not_running"
    assert hub.posts[-1]["body"]["start"] is False                   # only a JSON true starts an app
    assert client.post(fo.OPEN_PATH, content=b"[1]", headers={"Content-Type": "application/json"}).status_code == 400
    named = client.get(fo.OPEN_PATH + "/describe", params={"uri": "hoard://kafka/document/7"}).json()
    assert named["title"] == "Lease renewal 2026"
    assert client.get(fo.OPEN_PATH + "/describe", params={"uri": "x"}).status_code == 400
    script = client.get(fo.SCRIPT_PATH)
    assert script.status_code == 200 and "javascript" in script.headers["content-type"] and script.text == URI_LINKS_JS
    assert client.get("/elsewhere").json() == {"spa": "elsewhere"}


def test_script_can_be_left_out(hub):
    client = _client(script=False)
    assert client.get(fo.SCRIPT_PATH).json() == {"spa": "api/family/uri-links.js"}


def test_the_installed_script_is_what_the_assistants_panel_is_told(hub, monkeypatch):
    monkeypatch.setattr(fo, "_installed_script", None)
    assert fo.installed_script() is None
    _client()
    assert fo.installed_script() == fo.SCRIPT_PATH
    _client(script=False)                                   # leaving it out does not take another app's say back
    assert fo.installed_script() == fo.SCRIPT_PATH
    fo.declare_script(None)
    assert fo.installed_script() is None
    fo.declare_script("https://elsewhere.example/x.js")     # only a path of the app itself
    assert fo.installed_script() is None


def test_route_times_out_with_a_hung_hub(hub):
    hub.open_answer = (200, RESOLVED)
    client = _client(timeout_s=0.3)
    original = hub.open_answer

    def slow(q):
        time.sleep(1.5)
        return original[1]
    hub.open_answer = (200, slow)
    hub.apps = []
    started = time.monotonic()
    body = client.get(fo.OPEN_PATH, params={"uri": "hoard://kafka/document/7"}).json()
    assert time.monotonic() - started < 1.4 and body["ok"] is False


# ---------------------------------------------------------------------------------------------------------------------
# the script's two copies, the sync registration and the Node twin
# ---------------------------------------------------------------------------------------------------------------------

def test_script_file_matches_the_python_text():
    assert (JS_DIR / "uri-links.js").read_text(encoding="utf-8") == URI_LINKS_JS


def test_sync_script_regenerates_and_carries_the_companions():
    import runpy
    script = runpy.run_path(str(ROOT / "scripts" / "sync_vendored.py"))
    assert ("uri-links.js", "uri_links_element.py", "URI_LINKS_JS") in script["GENERATED_JS"]
    assert script["with_companions"]({"fam-open.js"}) >= {"uri-links.js", "fam-services.js"}
    assert script["with_companions"]({"fam_open.py"}) >= {"fam-open.js", "uri-links.js", "uri_links_element.py"}
    assert script["with_companions"]({"fam_related.py"}) >= {"fam_open.py"}


def test_node_twin_answers_like_python(hub, tmp_path):
    py = {
        "find": [fo.find_uris(text) for text in FIND_CASES],
        "parse": [fo.parse(u) for u in ("hoard://kafka/document/41#page%3A3", "hoard://Kafka/x/1", "hoard://k/a")],
        "resolved": fo.open_target("hoard://kafka/document/7", "page:3", full=True),
        "described": fo.describe("hoard://kafka/document/7#page:3"),
        "opened": fo.open_in_app("hoard://kafka/document/7", "page:3"),
        "bad": fo.open_in_app("javascript:alert(1)"),
    }
    hub.where = lambda args: {"ok": False, "kind": "not_found", "error": "none"}
    py["missing"] = fo.describe("hoard://talos/digest/1")
    hub.where = lambda args: {"ok": True, "uri": args["thing"], "title": "  Lease   renewal 2026 "}
    calls = len(hub.calls)
    script = textwrap.dedent(f"""
        import * as fo from {json.dumps((JS_DIR / "fam-open.js").resolve().as_uri())};
        import * as link from {json.dumps((ROOT / "js" / "hoard-link.js").resolve().as_uri())};
        link.configure({{ app: "people", dataDir: {json.dumps(str(tmp_path))}, tokenFile: {json.dumps(str(tmp_path / "mcp-token"))},
                          hub: {json.dumps(hub.url)} }});
        const cases = {json.dumps(FIND_CASES)};
        const out = {{
          find: cases.map((t) => fo.findUris(t)),
          parse: ["hoard://kafka/document/41#page%3A3", "hoard://Kafka/x/1", "hoard://k/a"].map((u) => fo.parse(u)),
          resolved: await fo.openTarget("hoard://kafka/document/7", "page:3", {{ full: true }}),
          described: await fo.describe("hoard://kafka/document/7#page:3"),
          opened: await fo.openInApp("hoard://kafka/document/7", "page:3"),
          bad: await fo.openInApp("javascript:alert(1)"),
        }};
        out.cached = (await fo.describe("hoard://kafka/document/7")).cached === true;
        process.stdout.write(JSON.stringify(out));
    """)
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "twin.mjs"
        file.write_text(script, encoding="utf-8")
        proc = subprocess.run([node(), str(file)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout)
    for key in ("find", "parse", "resolved", "described", "opened", "bad"):
        assert out[key] == json.loads(json.dumps(py[key])), key
    assert out["cached"] is True and len(hub.calls) == calls + 1
    assert hub.posts[-1] == {"body": {"uri": "hoard://kafka/document/7", "start": False, "locator": "page:3"}, "app": "people"}


def test_node_routes_answer_like_python(hub, tmp_path):
    script = textwrap.dedent(f"""
        import * as fo from {json.dumps((JS_DIR / "fam-open.js").resolve().as_uri())};
        import * as link from {json.dumps((ROOT / "js" / "hoard-link.js").resolve().as_uri())};
        import {{ Readable }} from "node:stream";
        link.configure({{ app: "people", dataDir: {json.dumps(str(tmp_path))}, tokenFile: {json.dumps(str(tmp_path / "mcp-token"))},
                          hub: {json.dumps(hub.url)} }});
        const routes = {{}};
        const app = {{ get: (p, fn) => {{ routes["GET " + p] = fn; }}, post: (p, fn) => {{ routes["POST " + p] = fn; }} }};
        const before = fo.installedScript();
        const installed = fo.installOpen(app);
        const marks = [before, fo.installedScript(), globalThis[fo.LINKS_MARK]];
        fo.installOpen({{ get() {{}}, post() {{}} }}, {{ path: "/api/elsewhere" }});       // routes the script would not find
        marks.push(fo.installedScript());
        const call = (key, req) => new Promise((resolve) => {{
          const res = {{ code: 200, headers: {{}}, set(k, v) {{ this.headers[k] = v; return this; }},
            status(c) {{ this.code = c; return this; }}, type(t) {{ this.headers.type = t; return this; }},
            json(b) {{ resolve({{ status: this.code, body: b, cache: this.headers["Cache-Control"] }}); }},
            send(b) {{ resolve({{ status: this.code, text: b, type: this.headers.type }}); }} }};
          routes[key](req, res);
        }});
        const raw = Readable.from([Buffer.from(JSON.stringify({{ uri: "hoard://kafka/document/7", start: true }}))]);
        const out = {{
          installed, marks, keys: Object.keys(routes).sort(),
          resolve: await call("GET /api/family/open", {{ query: {{ uri: "hoard://kafka/document/7", locator: "page:3" }} }}),
          badResolve: await call("GET /api/family/open", {{ query: {{ uri: "javascript:x" }} }}),
          open: await call("POST /api/family/open", {{ body: {{ uri: "hoard://kafka/document/7" }} }}),
          openRaw: await call("POST /api/family/open", raw),
          badOpen: await call("POST /api/family/open", {{ body: [1] }}),
          describe: await call("GET /api/family/open/describe", {{ query: {{ uri: "hoard://kafka/document/7" }} }}),
          script: await call("GET /api/family/uri-links.js", {{}}),
        }};
        process.stdout.write(JSON.stringify(out));
    """)
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "routes.mjs"
        file.write_text(script, encoding="utf-8")
        proc = subprocess.run([node(), str(file)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout)
    assert out["installed"] == {"installed": True, "path": fo.OPEN_PATH, "script": fo.SCRIPT_PATH}
    # what /api/copilot/info names as family_links: nothing before, the script once installed, nothing for other routes
    assert out["marks"] == [None, fo.SCRIPT_PATH, fo.SCRIPT_PATH, None]
    assert out["keys"] == ["GET /api/family/open", "GET /api/family/open/describe", "GET /api/family/uri-links.js",
                           "POST /api/family/open"]
    assert out["resolve"]["status"] == 200 and out["resolve"]["cache"] == "no-store"
    assert out["resolve"]["body"]["url"] == RESOLVED["url"] and out["resolve"]["body"]["app_name"] == "Kafka's Hoard"
    assert out["badResolve"]["status"] == 400
    assert out["open"]["status"] == 200 and out["open"]["body"]["opened"] is True
    assert out["openRaw"]["status"] == 200 and hub.posts[-1]["body"] == {"uri": "hoard://kafka/document/7", "start": True}
    assert out["badOpen"]["status"] == 400
    assert out["describe"]["body"]["title"] == "Lease renewal 2026"
    assert out["script"]["text"] == URI_LINKS_JS and out["script"]["type"] == "application/javascript"
