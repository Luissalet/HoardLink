"""hoard_link.copilot: what the FastAPI relay tells the panel and the options an app tunes it with (no package edits).

The destination header, Spark naming, runs bound to the Faustus that started them, the stream hook, the parallel
probe with a head start, the header timeout and the settings redirect."""

import asyncio
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from hoard_link import copilot, where

PC = "http://127.0.0.1:57101"
SPARK = "http://spark-3.lan:7000"
HEADER = copilot.DESTINATION_HEADER
REAL_ASYNC_CLIENT = httpx.AsyncClient
PLACED = {"location": "sparks", "node": "Spark 3", "urls": {"faustus": SPARK}, "job": {}}


class Upstreams:
    def __init__(self):
        self.online = {PC, SPARK}
        self.delays = {}
        self.probes = []
        self.cancelled = []
        self.calls = []
        self.stall = None

    async def handle(self, request):
        base = f"{request.url.scheme}://{request.url.host}:{request.url.port}"
        if request.url.path == "/api/hoard-copilot/capabilities":
            self.probes.append(base)
            try:
                await asyncio.sleep(self.delays.get(base, 0))
            except asyncio.CancelledError:
                self.cancelled.append(base)
                raise
            if base in self.online:
                return httpx.Response(200, json={"contract_version": "qa/v1"})
            raise httpx.ConnectError("offline", request=request)
        if base not in self.online:
            raise httpx.ConnectError("offline", request=request)
        self.calls.append((base, request.method, request.url.path, request.content))
        if self.stall:
            await asyncio.sleep(self.stall)
        if request.url.path in ("/api/chat_stream",) or request.url.path.startswith("/api/chat/resume/"):
            return httpx.Response(200, headers={"content-type": "text/event-stream", "x-odysseus-run-id": "run-1"},
                                  content=b'data: {"type":"secret"}\n\ndata: {"type":"delta","text":"hola"}\n\n')
        if request.url.path == "/api/hoard-copilot/panel.js":
            return httpx.Response(200, headers={"content-type": "application/javascript"}, content=b"export {};")
        return httpx.Response(200, json={"ok": True})


@pytest.fixture
def rig(tmp_path, monkeypatch):
    upstream = Upstreams()
    document = {"value": {}}
    monkeypatch.setattr(where, "current", lambda hub=None, **kwargs: document["value"])
    monkeypatch.setattr(where, "forget", lambda: None)
    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda **kwargs: REAL_ASYNC_CLIENT(transport=httpx.MockTransport(upstream.handle), **kwargs))

    def client(urls=(PC,), **options):
        app = FastAPI()
        copilot.install_copilot(app, "qa", tmp_path, app_name="QA", faustus_urls=list(urls), token="", inject=False,
                                **options)
        return TestClient(app)

    return upstream, document, client


def test_relayed_answers_name_the_destination_and_failures_say_why(rig):
    upstream, document, client = rig
    http = client()
    assert http.get("/api/copilot/info?recheck=1").json()["destination"] == "pc"
    answer = http.post("/api/copilot/proxy", json={"path": "/api/sessions"})
    assert answer.status_code == 200 and answer.headers[HEADER] == "pc"
    upstream.online = set()
    lost = http.post("/api/copilot/proxy", json={"path": "/api/sessions"})
    assert lost.status_code == 503 and lost.headers[HEADER] == "connection_lost"
    gone = http.get("/api/copilot/info?recheck=1")
    assert gone.status_code == 503 and gone.headers[HEADER] == "unavailable"


def test_a_placed_spark_is_named_and_the_settings_link_follows_it(rig):
    upstream, document, client = rig
    document["value"] = PLACED
    upstream.online = {SPARK}
    http = client()
    info = http.get("/api/copilot/info?recheck=1").json()
    assert info["destination"] == "spark:3" and info["settings_url"] == SPARK + "/studio/settings"
    redirect = http.get("/api/copilot/settings", follow_redirects=False)
    assert redirect.status_code == 302 and redirect.headers["location"] == SPARK + "/studio/settings"
    assert redirect.headers["cache-control"] == "no-store"


def test_sequential_probe_is_the_default_and_a_head_start_lets_the_fast_endpoint_win(rig):
    upstream, document, client = rig
    document["value"] = PLACED
    upstream.delays[PC] = 0.6
    assert client().get("/api/copilot/info?recheck=1").json()["destination"] == "pc"   # waits for the first one
    upstream.probes.clear()
    http = client(probe_head_start=0.05)
    assert http.get("/api/copilot/info?recheck=1").json()["destination"] == "spark:3"
    assert upstream.probes == [PC, SPARK] and upstream.cancelled == [PC]
    upstream.probes.clear()
    upstream.delays.clear()
    assert http.get("/api/copilot/info?recheck=1").json()["destination"] == "spark:3"   # the last good goes first
    assert upstream.probes[0] == SPARK


def test_resume_and_stop_reach_the_faustus_that_started_the_run_and_the_hook_sees_the_turn(rig):
    upstream, document, client = rig
    document["value"] = PLACED
    upstream.online = {SPARK}
    seen = []

    async def hook(chunks, turn):
        seen.append((turn.route, turn.method, turn.resume, turn.replay, turn.session, turn.project, turn.app_id))
        async for chunk in chunks:
            yield b"".join(event + b"\n\n" for event in chunk.split(b"\n\n") if event and b'"secret"' not in event)

    http = client(stream_hook=hook)
    body = {"session": "s1", "message": "hi", "hoard_context": {"project": {"external_project_id": "p-1"}}}
    turn = http.post("/api/copilot/proxy", json={"path": "/api/chat_stream", "method": "POST", "body": body})
    assert turn.status_code == 200 and turn.headers[HEADER] == "spark:3"
    assert b"secret" not in turn.content and b"hola" in turn.content
    # Faustus is back on the PC: a new turn would go there, but the running one resumes and stops on the Spark.
    document["value"] = {}
    upstream.online = {PC, SPARK}
    resumed = http.post("/api/copilot/proxy", json={"path": "/api/chat/resume/s1", "method": "GET",
                                                    "headers": {"X-Odysseus-Run-Id": "run-1"}})
    stopped = http.post("/api/copilot/proxy", json={"path": "/api/chat/stop/s1", "method": "POST", "body": {}})
    assert resumed.status_code == stopped.status_code == 200
    assert [call[0] for call in upstream.calls] == [SPARK, SPARK, SPARK]
    assert seen == [("/api/chat_stream", "POST", False, False, "s1", "p-1", "qa"),
                    ("/api/chat/resume/s1", "GET", True, False, "s1", "p-1", "qa")]


def test_multipart_turns_report_their_session_and_project(rig):
    upstream, document, client = rig
    seen = []

    async def hook(chunks, turn):
        seen.append((turn.session, turn.project))
        async for chunk in chunks:
            yield chunk

    boundary = "B0"
    context = json.dumps({"project": {"external_project_id": "abc"}})
    raw = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"session\"\r\n\r\ns2\r\n"
           f"--{boundary}\r\nContent-Disposition: form-data; name=\"context\"\r\n\r\n{context}\r\n"
           f"--{boundary}--\r\n").encode()
    import base64
    http = client(stream_hook=hook)
    answer = http.post("/api/copilot/proxy", json={"path": "/api/chat_stream", "method": "POST",
                                                   "raw_body": base64.b64encode(raw).decode(),
                                                   "content_type": f"multipart/form-data; boundary={boundary}"})
    assert answer.status_code == 200 and seen == [("s2", "abc")]
    sent = upstream.calls[-1][3].decode()
    assert '"data_space_id"' in sent and '"app_id": "qa"' in sent


def test_header_timeout_answers_504_and_the_default_waits(rig):
    upstream, document, client = rig
    upstream.stall = 0.4
    slow = client(header_timeout=0.1).post("/api/copilot/proxy", json={"path": "/api/sessions"})
    assert slow.status_code == 504 and slow.headers[HEADER] == "connection_lost"
    assert client().post("/api/copilot/proxy", json={"path": "/api/sessions"}).status_code == 200
    panel = client(panel_timeout=0.1).get("/api/copilot/panel.js")
    assert panel.status_code == 504


def test_helpers_keep_their_contract(tmp_path):
    assert copilot.panel_turn({"session": "s", "context": {"project": {"external_project_id": "../x"}}}) == ("s", None)
    assert copilot.panel_turn({"message": "no session"}) is None
    assert copilot.copilot_data_space_id(tmp_path, create=True) == copilot.copilot_data_space_id(tmp_path)
    assert copilot.copilot_info("a", "", "s", None)["destination"] == "unknown"
    assert copilot.copilot_info("a", "", "s", "http://localhost.:1")["destination"] == "pc"
    assert where.faustus_destination("http://spark-2:7000", {}) == "spark:2"
    assert where.faustus_destination("http://10.0.0.9:7000", {}) == "remote"


def test_an_app_launcher_replaces_the_shared_one_and_keeps_the_bridge(rig):
    from hoard_link.app_bridge import BRIDGE_JS
    from hoard_link.copilot_launcher import LAUNCHER_JS

    upstream, document, client = rig
    shared = client().get("/api/copilot/launcher.js").text
    assert shared == LAUNCHER_JS + "\n" + BRIDGE_JS
    own = client(launcher_js="/* app launcher */").get("/api/copilot/launcher.js")
    assert own.status_code == 200 and own.text == "/* app launcher */\n" + BRIDGE_JS
    assert own.headers["cache-control"] == "no-cache"


class Stop(BaseException):
    """Not an ``Exception``: the relay must close the answer and let it through."""


def test_a_stream_hook_that_raises_is_logged_and_the_turn_goes_on_without_it(rig, monkeypatch, caplog):
    upstream, document, client = rig
    opened = []

    class Tracked(REAL_ASYNC_CLIENT):
        closed = False

        async def aclose(self):
            self.closed = True
            await super().aclose()

        async def __aexit__(self, *exc):
            self.closed = True
            return await super().__aexit__(*exc)

    def make(**kwargs):
        opened.append(Tracked(transport=httpx.MockTransport(upstream.handle), **kwargs))
        return opened[-1]

    monkeypatch.setattr(httpx, "AsyncClient", make)

    def broken(chunks, turn):
        raise RuntimeError("hook fixture failure")

    http = client(stream_hook=broken)
    body = {"session": "s1", "message": "hi"}
    with caplog.at_level("ERROR", logger="hoard_link.copilot"):
        turn = http.post("/api/copilot/proxy", json={"path": "/api/chat_stream", "method": "POST", "body": body})
    assert turn.status_code == 200 and b"secret" in turn.content and b"hola" in turn.content
    assert any("stream_hook" in record.getMessage() for record in caplog.records)
    assert opened and all(c.closed for c in opened)

    def stopping(chunks, turn):
        raise Stop()

    opened.clear()
    http = client(stream_hook=stopping)
    with pytest.raises(Stop):
        http.post("/api/copilot/proxy", json={"path": "/api/chat_stream", "method": "POST", "body": body})
    relay_clients = [c for c in opened if c.closed]
    assert opened and len(relay_clients) == len(opened)              # the answer's own client is closed too

