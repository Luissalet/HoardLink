"""«Related across the family» (hoard_link.fam_related and its Node twin js/hoard-commons/fam-related.js) against a toy hub.

The toy hub answers the three hub routes the module uses: ``POST /api/apps/mopple/call`` (the central memory's
``mopple_recall``), ``GET /api/apps`` (names and addresses) and ``GET /api/open`` (the exact place of a record). All data
is invented."""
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

from hoard_link import fam_know as know, fam_related as rel, family
from hoard_link.related_element import RELATED_JS
from tests.commons.jsrun import JS_DIR, ROOT, load_vectors, node, normalise, python_call, run_js

TOKEN = "toy-token-123"
PERSONAL = {"sphere": "personal", "project": None, "world": None}
WORK = {"sphere": "work", "project": None, "world": None}


def hit(uri, title, snippet="", score=0.5, *, scope=PERSONAL, locator=None, chunk_uri=None, **extra):
    return {"uri": uri, "kind": uri.split("/")[3] if uri.startswith("hoard://") else "note", "title": title,
            "scope": scope, "source": extra.pop("source", {}), "by_app": uri.split("/")[2] if uri.startswith("hoard://") else "",
            "locator": locator, "snippet": snippet, "score": score, "chunk_uri": chunk_uri, "also_in": [], **extra}


class ToyHub:
    def __init__(self):
        self.recall = lambda args: {"ok": True, "hits": [], "granularity": "passage"}
        self.memory = "running"           # running | down
        self.delay = 0.0
        self.open_answer = (404, {"ok": False, "error": "not found"})
        self.apps = [{"id": "links", "name": "Links's Hoard", "url": "http://127.0.0.1:5181"},
                     {"id": "talos", "name": "Talos's Hoard", "url": "http://127.0.0.1:5260/"},
                     {"id": "kafka", "name": "Kafka's Hoard", "url": "http://127.0.0.1:5200"}]
        self.calls: list[dict] = []
        self.gets: list[str] = []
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
                self.wfile.write(body)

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
                if self.path != "/api/apps/mopple/call":
                    return self._send(404, {"ok": False, "error": "unknown app"})
                outer.calls.append({"tool": body.get("tool"), "args": body.get("arguments"), "timeout_s": body.get("timeout_s")})
                base = {"app": "mopple", "tool": body.get("tool"), "contract": "shared", "ms": 2}
                if outer.memory != "running":
                    return self._send(502, {"ok": False, "status": None, "error": "not reachable", **base})
                if outer.delay:
                    time.sleep(outer.delay)
                return self._send(200, {"ok": True, "status": 200, "result": outer.recall(body.get("arguments")), **base})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def hub(tmp_path, monkeypatch):
    toy = ToyHub()
    monkeypatch.setattr(family, "_state", family.status())
    monkeypatch.setattr(know, "_cache", {})
    token_file = tmp_path / "mcp-token"
    token_file.write_text(TOKEN, encoding="utf-8")
    family.configure("kafka", tmp_path, token_file=str(token_file), hub=toy.url)
    rel.forget()
    try:
        yield toy
    finally:
        rel.forget()
        toy.close()


TEXT = ("The landlord Aurelio Montoya sent the lease. Montoya asks for the deposit before March. The deposit covers two "
        "months; Aurelio signs the lease renewal in Valencia. Valencia office, Calle Colón 14. ") * 3


# ---------------------------------------------------------------------------------------------------------------------
# the question
# ---------------------------------------------------------------------------------------------------------------------

def test_query_is_the_title_plus_distinctive_words_and_never_the_whole_text():
    built = rel.query_for("Lease renewal 2026", TEXT + " and the of with" * 5000)
    assert built["query"].startswith("Lease renewal 2026 ")
    assert len(built["query"]) <= rel.MAX_QUERY_CHARS
    words = built["query"].split()[3:]
    assert words[:3] == ["valencia", "aurelio", "montoya"]          # names written with a capital rank first
    assert "lease" not in words and "renewal" not in words           # already in the title
    assert not {"the", "for", "before", "two"} & set(words)          # common words never travel
    assert built["terms"][:3] == ["lease", "renewal", "2026"]
    long = rel.query_for("x" * 500, "")
    assert len(long["query"]) == rel.MAX_TITLE_CHARS


def test_shared_vectors_agree_between_python_and_node():
    cases = load_vectors("related")
    python = [normalise(python_call(rel, case)) for case in cases]
    for case, got in zip(cases, python):
        assert got == case["expect"], case["fn"]
    assert run_js("fam-related.js", cases) == python


def test_recall_is_asked_for_passages_in_the_scope_given(hub):
    rel.related(title="Lease renewal 2026", text=TEXT, scope="work", limit=5, timeout_s=2)
    [call] = hub.calls
    assert call["tool"] == "mopple_recall"
    args = call["args"]
    assert args["query"] == rel.query_for("Lease renewal 2026", TEXT)["query"]
    # one passage per document; limit * overfetch (2) + 2 for the item itself and the caller's own hits
    assert args["granularity"] == "passage" and args["per_document"] == 1 and args["limit"] == 12
    assert args["scope"] == {"sphere": "work"}
    assert call["timeout_s"] == rel.LATE_S                        # the caller waits 2 s; the question may go on
    assert TEXT not in json.dumps(call)


def test_no_question_no_call(hub):
    assert rel.related(uri="hoard://kafka/document/1") == {"ok": True, "items": [], "apps": [], "terms": [], "took_ms": 0,
                                                          "reason": "no_query"}
    assert rel.related(title="  ", text="de la que el para") ["reason"] == "no_query"
    assert hub.calls == []


# ---------------------------------------------------------------------------------------------------------------------
# what comes back
# ---------------------------------------------------------------------------------------------------------------------

def _hits():
    return [
        hit("hoard://kafka/document/41", "The document itself", "itself", 0.99),
        hit("hoard://links/link/7", "Lease guide", "How a lease renewal works", 0.9, locator="p3",
            chunk_uri="hoard://links/link/7#p3", source={"saved_at": "2026-11-02T10:00:00Z"}),
        hit("hoard://links/link/7", "Lease guide", "Second passage", 0.88, locator="p9"),
        hit("hoard://talos/minutes/3", "Flat meeting", "Renewal agreed with Montoya", 0.85, valid_from="2026-10-01"),
        hit("hoard://atlas/case/5", "Work case", "Only at work", 0.84, scope=WORK),
        hit("hoard://kafka/document/2", "Another document of this app", "own", 0.8),
        hit("hoard://links/link/8", "Deposit rules", "deposit", 0.7),
        hit("hoard://links/link/9", "Third link", "over the cap", 0.65),
        hit("hoard://links/link/10", "Fourth link", "over the cap", 0.6),
    ]


def test_excludes_own_app_and_item_one_entry_per_document_grouped_by_app(hub):
    hub.recall = lambda args: {"ok": True, "hits": _hits(), "granularity": "passage"}
    got = rel.related(uri="hoard://kafka/document/41", title="Lease renewal 2026", text=TEXT, timeout_s=2)
    assert got["ok"] and got["reason"] is None and isinstance(got["took_ms"], int)
    assert [i["uri"] for i in got["items"]] == ["hoard://links/link/7", "hoard://links/link/8", "hoard://links/link/9",
                                                "hoard://talos/minutes/3"]         # links capped at 3 of 6, then talos
    first = got["items"][0]
    assert set(first) == {"uri", "title", "app", "kind", "snippet", "when", "locator", "score", "scope"}
    assert first == {"uri": "hoard://links/link/7", "title": "Lease guide", "app": "links", "kind": "link",
                     "snippet": "How a lease renewal works", "when": "2026-11-02T10:00:00Z", "locator": "p3", "score": 0.9,
                     "scope": PERSONAL}
    assert got["items"][3]["when"] == "2026-10-01"
    assert got["apps"] == [
        {"app": "links", "name": "Links's Hoard", "url": "http://127.0.0.1:5181", "count": 3},     # no icon unless asked
        {"app": "talos", "name": "Talos's Hoard", "url": "http://127.0.0.1:5260", "count": 1}]
    assert got["terms"][:3] == ["lease", "renewal", "2026"]


def test_exclude_app_list_and_unknown_app_names(hub):
    hub.recall = lambda args: {"ok": True, "hits": _hits()}
    got = rel.related(title="Lease", exclude_app=["links", "TALOS"], timeout_s=2)
    assert [i["app"] for i in got["items"]] == ["kafka", "kafka"]          # the caller's app is allowed when it says so
    hub.apps = []
    rel.forget()
    got = rel.related(title="Lease", exclude_app="kafka", scope="work", timeout_s=2)
    assert [i["uri"] for i in got["items"]] == ["hoard://atlas/case/5"]
    assert got["apps"] == [{"app": "atlas", "name": "Atlas", "url": "", "count": 1}]


def test_scopes_are_never_mixed(hub):
    hub.recall = lambda args: {"ok": True, "hits": _hits()}
    personal = rel.related(title="Lease", timeout_s=2)
    assert "hoard://atlas/case/5" not in [i["uri"] for i in personal["items"]]
    work = rel.related(title="Lease", scope={"sphere": "work"}, timeout_s=2)
    assert [i["uri"] for i in work["items"]] == ["hoard://atlas/case/5"]
    project = rel.related(title="Lease", scope='{"sphere": "work", "project": "acme"}', timeout_s=2)
    assert project["items"] == [] and project["ok"]
    assert hub.calls[-1]["args"]["scope"] == {"sphere": "work", "project": "acme"}
    bad = rel.related(title="Lease", scope=["work"])
    assert bad["ok"] is False and bad["reason"] == "bad_scope"


# ---------------------------------------------------------------------------------------------------------------------
# failing fast, caching, never raising
# ---------------------------------------------------------------------------------------------------------------------

def test_memory_down_answers_fast(hub):
    hub.memory = "down"
    t0 = time.monotonic()
    got = rel.related(title="Lease renewal", text=TEXT)
    assert time.monotonic() - t0 < 1.5
    assert got["ok"] is False and got["reason"] == "memory_unavailable" and got["items"] == []


def test_hub_absent_answers_fast(tmp_path, monkeypatch):
    monkeypatch.setattr(family, "_state", family.status())
    monkeypatch.setattr(know, "_cache", {})
    (tmp_path / "mcp-token").write_text(TOKEN, encoding="utf-8")
    probe = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = probe.server_port
    probe.server_close()                                          # nothing listens there any more
    family.configure("kafka", tmp_path, token_file=str(tmp_path / "mcp-token"), hub=f"http://127.0.0.1:{port}")
    rel.forget()
    t0 = time.monotonic()
    got = rel.related(title="Lease renewal", timeout_s=1.0)
    assert time.monotonic() - t0 < 1.4                            # within the budget even where a refused connection is slow
    assert got["ok"] is False and got["reason"] in ("memory_unavailable", "timeout")


def test_slow_memory_times_out_within_the_budget(hub):
    hub.delay = 3.0
    t0 = time.monotonic()
    got = rel.related(title="Lease renewal", timeout_s=0.5)
    assert time.monotonic() - t0 < 1.0
    assert got == {**got, "ok": False, "reason": "timeout", "items": []}


def test_a_late_answer_is_kept_for_the_next_question_and_never_asked_twice(hub):
    """Slow is not down: the first question gives up at its deadline, the memory's answer still arrives, and the same
    question asked again collects it without a second call."""
    hub.recall = lambda args: {"ok": True, "hits": _hits()}
    hub.delay = 1.0
    ask = dict(uri="hoard://kafka/document/41", title="Lease renewal", timeout_s=0.3)
    first, second = rel.related(**ask), rel.related(**ask)
    assert first["reason"] == second["reason"] == "timeout"
    assert len(hub.calls) == 1                                    # the second waited for the first one's answer
    got = rel.related(**{**ask, "timeout_s": 3})
    assert got["ok"] is True and got["items"] and [a["name"] for a in got["apps"]]
    assert len(hub.calls) == 1
    hub.delay = 0.0
    assert rel.related(**ask)["cached"] is True and len(hub.calls) == 1


def test_a_stopped_memory_says_so_and_is_not_called_slow(hub):
    hub.memory = "down"
    got = rel.related(title="Lease renewal", timeout_s=2)
    assert (got["reason"], got["detail"]) == ("memory_unavailable", "app_down")


def test_the_node_twin_keeps_the_late_answer_too(hub, tmp_path):
    hub.recall = lambda args: {"ok": True, "hits": _hits()}
    hub.delay = 1.0
    script = f"""
        import * as rel from {json.dumps((JS_DIR / "fam-related.js").resolve().as_uri())};
        import * as link from {json.dumps((ROOT / "js" / "hoard-link.js").resolve().as_uri())};
        link.configure({{ app: "kafka", dataDir: {json.dumps(str(tmp_path))}, tokenFile: {json.dumps(str(tmp_path / "mcp-token"))},
                          hub: {json.dumps(hub.url)} }});
        const ask = {{ uri: "hoard://kafka/document/41", title: "Lease renewal" }};
        const out = [await rel.related({{ ...ask, timeoutS: 0.3 }}), await rel.related({{ ...ask, timeoutS: 3 }}), await rel.related({{ ...ask, timeoutS: 0.3 }})];
        console.log(JSON.stringify(out.map((x) => [x.ok, x.reason, x.items.length > 0, Boolean(x.cached)])));
    """
    file = tmp_path / "late.mjs"
    file.write_text(script, encoding="utf-8")
    proc = subprocess.run([node(), str(file)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == [[False, "timeout", False, False], [True, None, True, False], [True, None, True, True]]
    assert len(hub.calls) == 1


def test_answers_are_kept_per_item_and_scope_and_failures_briefly(hub, monkeypatch):
    hub.recall = lambda args: {"ok": True, "hits": _hits()}
    first = rel.related(uri="hoard://kafka/document/41", title="Lease", timeout_s=2)
    again = rel.related(uri="hoard://kafka/document/41", title="Lease", timeout_s=2)
    assert len(hub.calls) == 1 and again["cached"] is True and again["items"] == first["items"]
    rel.related(uri="hoard://kafka/document/41", title="Lease", scope="work", timeout_s=2)
    rel.related(title="Lease", text="other text", timeout_s=2)
    rel.related(title="Lease", text="other text", timeout_s=2)
    assert len(hub.calls) == 3                                    # new scope, new hash; the repeat came from the cache
    monkeypatch.setattr(rel, "CACHE_S", 0.0)
    rel.forget()
    hub.memory = "down"
    monkeypatch.setattr(know, "_cache", {})
    rel.related(title="Down", timeout_s=2)
    calls = len(hub.calls)
    t0 = time.monotonic()
    kept = rel.related(title="Down", timeout_s=2)
    assert kept["reason"] == "memory_unavailable" and len(hub.calls) == calls and time.monotonic() - t0 < 0.1
    monkeypatch.setattr(rel, "FAIL_CACHE_S", 0.0)
    rel.forget()
    rel.related(title="Down", timeout_s=2)
    assert len(hub.calls) == calls + 1


def test_never_raises(hub, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("synthetic")
    monkeypatch.setattr(know, "recall", boom)
    got = rel.related(title="Lease")
    assert got["ok"] is False and got["reason"] == "error" and "synthetic" in got["error"]
    monkeypatch.setattr(rel, "_fetch", boom)
    assert rel.open_target("hoard://links/link/7")["reason"] == "error"


# ---------------------------------------------------------------------------------------------------------------------
# opening the exact place
# ---------------------------------------------------------------------------------------------------------------------

def test_open_asks_the_hub_then_falls_back_to_the_app(hub):
    hub.open_answer = (200, lambda q: {"url": "http://127.0.0.1:5181/#/links/7?at=" + q["locator"][0], "app": "links",
                                        "state": "running", "exact": True})
    got = rel.open_target("hoard://links/link/7", "p3")
    assert got == {"ok": True, "url": "http://127.0.0.1:5181/#/links/7?at=p3", "app": "links", "state": "running",
                   "exact": True, "via": "hub"}
    assert hub.gets[-1] == "/api/open?uri=hoard%3A%2F%2Flinks%2Flink%2F7&locator=p3"
    hub.open_answer = (404, {"ok": False, "error": "not found"})          # a hub without the route
    assert rel.open_target("hoard://talos/minutes/3") == {"ok": True, "url": "http://127.0.0.1:5260", "app": "talos",
                                                          "state": "unknown", "exact": False, "via": "app"}
    hub.open_answer = (200, {"url": "javascript:alert(1)", "exact": True})          # never a non-http address
    assert rel.open_target("hoard://links/link/7")["via"] == "app"
    assert rel.open_target("hoard://nobody/x/1") == {"ok": False, "app": "nobody", "reason": "no_target"}
    assert rel.open_target("") == {"ok": False, "reason": "no_uri"}


# ---------------------------------------------------------------------------------------------------------------------
# the routes
# ---------------------------------------------------------------------------------------------------------------------

def _client(**options):
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    app = fastapi.FastAPI()

    @app.get("/{rest:path}")
    def catch_all(rest: str):                       # an SPA catch-all registered first must not shadow the routes
        return {"spa": rest}

    assert rel.install_fastapi(app, **options) == {"installed": True, "path": rel.RELATED_PATH,
                                                   "script": None if options.get("script") is False else rel.SCRIPT_PATH}
    return TestClient(app)


def test_route_answers_related_and_open(hub):
    hub.recall = lambda args: {"ok": True, "hits": _hits()}
    hub.open_answer = (200, {"url": "http://127.0.0.1:5181/#/links/7", "app": "links", "state": "running", "exact": True})
    client = _client()
    res = client.get(rel.RELATED_PATH, params={"uri": "hoard://kafka/document/41", "title": "Lease renewal 2026",
                                               "text": TEXT * 40, "limit": "2"})
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    body = res.json()
    assert body["ok"] and [i["uri"] for i in body["items"]] == ["hoard://links/link/7", "hoard://talos/minutes/3"]
    assert len(hub.calls[-1]["args"]["query"]) <= rel.MAX_QUERY_CHARS
    across = client.get(rel.RELATED_PATH, params={"title": "Lease renewal 2026", "scope": "all"}).json()
    assert any(item["scope"] == WORK for item in across["items"])
    assert hub.calls[-1]["args"]["scope_mode"] == "all"
    assert "scope" not in hub.calls[-1]["args"]
    assert client.get(rel.RELATED_PATH, params={"title": "x", "scope": '{"sphere": 5}'}).status_code == 400
    opened = client.get(rel.RELATED_PATH + "/open", params={"uri": "hoard://links/link/7", "locator": "p3"}).json()
    assert opened["exact"] is True and opened["url"] == "http://127.0.0.1:5181/#/links/7"
    script = client.get(rel.SCRIPT_PATH)
    assert script.status_code == 200 and "javascript" in script.headers["content-type"]
    assert script.text == RELATED_JS
    assert client.get("/elsewhere").json() == {"spa": "elsewhere"}


def test_route_scope_from_the_app_wins_over_the_page(hub):
    hub.recall = lambda args: {"ok": True, "hits": _hits()}
    client = _client(scope=lambda request: {"sphere": "work"}, script=False)
    body = client.get(rel.RELATED_PATH, params={"title": "Lease", "scope": "personal"}).json()
    assert [i["uri"] for i in body["items"]] == ["hoard://atlas/case/5"]
    assert hub.calls[-1]["args"]["scope"] == {"sphere": "work"}
    assert client.get(rel.SCRIPT_PATH).json() == {"spa": "api/family/related.js"}


# ---------------------------------------------------------------------------------------------------------------------
# the browser element's two copies and the Node twin
# ---------------------------------------------------------------------------------------------------------------------

def test_element_file_matches_the_python_text():
    assert (JS_DIR / "related.js").read_text(encoding="utf-8") == RELATED_JS


@pytest.mark.parametrize("scope, mode", [(None, None), ("todos", "all")])
def test_node_twin_answers_like_python(hub, tmp_path, scope, mode):
    project = {"sphere": "work", "project": "sample", "world": None}
    hub.recall = lambda args: {"ok": True, "hits": [
        *_hits(), hit("hoard://atlas/case/6", "Project case", scope=project),
    ]}
    hub.open_answer = (404, {"ok": False})
    python = rel.related(uri="hoard://kafka/document/41", title="Lease renewal 2026", text=TEXT, scope=scope, timeout_s=2)
    calls = len(hub.calls)
    script = textwrap.dedent(f"""
        import * as rel from {json.dumps((JS_DIR / "fam-related.js").resolve().as_uri())};
        import * as link from {json.dumps((ROOT / "js" / "hoard-link.js").resolve().as_uri())};
        link.configure({{ app: "kafka", dataDir: {json.dumps(str(tmp_path))}, tokenFile: {json.dumps(str(tmp_path / "mcp-token"))},
                          hub: {json.dumps(hub.url)} }});
        const got = await rel.related({{ uri: "hoard://kafka/document/41", title: "Lease renewal 2026", text: {json.dumps(TEXT)}, scope: {json.dumps(scope)}, timeoutS: 2 }});
        const again = await rel.related({{ uri: "hoard://kafka/document/41", title: "Lease renewal 2026", text: {json.dumps(TEXT)}, scope: {json.dumps(scope)}, timeoutS: 2 }});
        const opened = await rel.openTarget("hoard://talos/minutes/3", "p1");
        const none = await rel.related({{ title: "" }});
        process.stdout.write(JSON.stringify({{ got, again: again.cached === true, opened, none }}));
    """)
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "twin.mjs"
        file.write_text(script, encoding="utf-8")
        proc = subprocess.run([node(), str(file)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout)
    assert {k: v for k, v in out["got"].items() if k != "took_ms"} == {k: v for k, v in python.items() if k != "took_ms"}
    assert out["again"] is True and len(hub.calls) == calls + 1
    for call in hub.calls:
        assert call["args"].get("scope_mode") == mode
        assert "scope" not in call["args"]
    scopes = {item["uri"]: item["scope"] for item in out["got"]["items"]}
    assert scopes["hoard://links/link/7"] == PERSONAL
    if mode == "all":
        assert scopes["hoard://atlas/case/5"] == WORK
        assert scopes["hoard://atlas/case/6"] == project
    else:
        assert "hoard://atlas/case/5" not in scopes and "hoard://atlas/case/6" not in scopes
    assert out["opened"] == {"ok": True, "url": "http://127.0.0.1:5260", "app": "talos", "state": "unknown", "exact": False,
                             "via": "app"}
    assert out["none"]["reason"] == "no_query"
