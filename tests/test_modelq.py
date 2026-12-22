"""The caller's side of the model's queue: who waits for each call, and what a client does while its turn comes."""
import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hoard_link import CapabilityConfig, Link, LinkConfig, family, modelq
from hoard_link.errors import BackendError, ModelAway, ModelStopped, Unavailable


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOARD_HOME", str(tmp_path))
    monkeypatch.setattr(modelq, "_known", (0.0, 0.0, ""))
    yield tmp_path


@pytest.fixture
def queue():
    """A server that signs its answers and speaks while one waits, as the real one does."""
    state = {"asked": [], "headers": [], "posts": [], "wait": 0.0, "away": False, "signed": True, "error": None, "pause": 0.0, "gone": threading.Event()}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def _json(self, status, body, **more):
            raw = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            for k, v in {"Content-Type": "application/json", "Content-Length": str(len(raw)), **more}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            text = {"es": "Modelo descargado, vuelve a las 7:00", "en": "Model unloaded, back at 7:00"} if state["away"] else {"es": "Libre", "en": "Free"}
            self._json(200, {"ok": True, "state": "away" if state["away"] else "ready", "why": "workshop", "back_at": 1797919200.0, "text": text})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path.startswith("/hoard/"):
                state["posts"].append((self.path, body))
                return self._json(200, {"ok": True})
            state["asked"].append(body)
            state["headers"].append({k.lower(): v for k, v in self.headers.items()})
            sign = {"X-Hoard-Ticket": self.headers.get("X-Hoard-Ticket") or "q_x"} if state["signed"] else {}
            if state["error"]:
                return self._json(state["error"][0], {"error": state["error"][1]}, **sign)
            if not body.get("stream"):
                return self._json(200, {"choices": [{"message": {"content": "hola"}, "finish_reason": "stop"}], "usage": {"total_tokens": 3}}, **sign)
            self.send_response(200)
            for k, v in {"Content-Type": "text/event-stream", "Connection": "close", **sign}.items():
                self.send_header(k, v)
            self.end_headers()
            self.close_connection = True

            def say(text):
                self.wfile.write(text.encode())
                self.wfile.flush()

            def note(kind, seconds):
                end = time.monotonic() + seconds
                while time.monotonic() < end:
                    say(": hoard " + json.dumps({"state": kind, "ticket": "q_x", "place": 3, "eta_s": 40, "es": "Tercero, 40 s", "en": "Third, 40 s"}) + "\n\n")
                    time.sleep(0.1)

            try:
                note("away" if state["away"] else "waiting", state["wait"])
                say('data: {"id":"a","model":"m","choices":[{"index":0,"delta":{"role":"assistant","reasoning_content":"pienso"}}]}\n\n')
                say('data: {"choices":[{"index":0,"delta":{"content":"ho"}}]}\n\n')
                note("paused", state["pause"])
                say('data: {"choices":[{"index":0,"delta":{"content":"la","tool_calls":[{"index":0,"id":"c1","function":{"name":"f","arguments":"{}"}}]}}]}\n\n')
                say('data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: {"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\ndata: [DONE]\n\n')
            except OSError:
                state["gone"].set()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_address[1]}/v1"
    yield state
    server.shutdown()
    server.server_close()


def link_to(queue, app="writer"):
    return Link(LinkConfig(app=app, capabilities={"llm": CapabilityConfig(url=queue["url"], model="m1", api="openai", provider="llamacpp")}))


ASK = [{"role": "user", "content": "hola"}]


async def test_the_queue_is_known_by_its_signature_and_the_wait_is_not_time_of_the_call(queue):
    link = link_to(queue)
    assert (await link.chat(ASK, task="chapter-summary")).text == "hola"
    assert not queue["asked"][0].get("stream"), "nothing is asked to find out whether it is the queue"
    said = queue["headers"][0]
    assert (said["x-hoard-app"], said["x-hoard-for"]) == ("writer", "chapter-summary") and "x-hoard-turn" not in said
    assert modelq.remembered() == {"base": queue["url"], "model": link.config.capability("llm").model}

    queue.update(wait=1.2, pause=0.5)
    told = []
    res = await link.chat(ASK, task="chapter-summary", timeout=0.8, on_wait=told.append)
    assert (res.text, res.reasoning, res.usage.total_tokens, res.finish_reason) == ("hola", "pienso", 7, "stop")
    assert {t["state"] for t in told} == {"waiting", "paused"} and told[0]["es"] == "Tercero, 40 s"
    assert queue["asked"][1]["stream"] and queue["headers"][1]["x-hoard-ticket"].startswith("q_")
    await link.aclose()


async def test_the_time_of_the_call_still_counts_when_it_is_its_turn(queue):
    queue["pause"] = 0.0
    link = link_to(queue)
    await link.chat(ASK)
    queue["signed"] = True

    async def slow(*a, **k):
        await asyncio.sleep(5)

    link._chat_openai = slow
    with pytest.raises(TimeoutError):
        await link.chat(ASK, timeout=0.2)
    await link.aclose()


async def test_a_stream_tells_its_place_and_goes_on_after_a_pause(queue):
    queue.update(wait=0.6, pause=0.6)
    link = link_to(queue)
    events = [e async for e in link.stream_chat(ASK, timeout=0.5, idle_timeout=0.3, task="chat")]
    states = [e["state"] for e in events if e["type"] == "status"]
    assert states[:2] == ["resolving", "waiting_backend"] and {"waiting", "paused"} <= set(states)
    assert next(e for e in events if e.get("state") == "waiting")["place"] == 3
    assert events[-1]["type"] == "finish" and events[-1]["text"] == "hola"
    assert modelq.waits(everything=True) == []
    await link.aclose()


async def test_with_the_model_away_it_is_said_at_once_or_it_waits(queue):
    link = link_to(queue)
    await link.chat(ASK)
    queue["error"] = (503, {"code": "model_away", "message": "Modelo descargado, vuelve a las 7:00", "message_en": "Model unloaded, back at 7:00", "back_at": 1797919200.0, "retry_after": 60})
    for kind in (ModelAway, Unavailable, BackendError):
        with pytest.raises(kind) as caught:
            await link.chat(ASK)
    assert str(caught.value) == "Modelo descargado, vuelve a las 7:00" and caught.value.en.endswith("7:00") and caught.value.retry_after == 60
    queue["error"] = (429, {"code": "paused_by_person", "message": "Parado por ti", "message_en": "Stopped by you"})
    with pytest.raises(ModelStopped):
        await link.chat(ASK)
    await link.aclose()

    lost = Link(LinkConfig(app="writer", faustus_urls=("http://127.0.0.1:9",), hub_url="http://127.0.0.1:9"))
    lost._resolve_from_loopback = lambda *a, **k: asyncio.sleep(0, None)
    queue.update(error=None, away=True, wait=0.3)
    assert (await lost.chat(ASK, need="back")).text == "hola", "what can wait goes to the queue and waits there"
    with modelq.person_turn("voice"):
        with pytest.raises(ModelAway, match="vuelve a las 7:00"):
            await lost.chat(ASK)
        with pytest.raises(ModelAway):
            [e async for e in lost.stream_chat(ASK)]
    await lost.aclose()


async def test_nothing_is_said_to_a_server_that_is_not_ours(queue):
    assert all(modelq.near(u) for u in ("http://192.168.0.50:8887/v1", "http://127.0.0.1:1", "http://spark3:8887", "http://spark3.tail1.ts.net", "http://100.101.3.4/v1"))
    assert not any(modelq.near(u) for u in ("https://api.example.com/v1", "http://8.8.8.8", ""))
    queue["signed"] = False
    link = link_to(queue)
    await link.chat(ASK)
    assert modelq.remembered() is None and not modelq.is_queue(queue["url"])
    await link.aclose()


def test_who_waits_for_a_call():
    turn = modelq.new_turn("page", "writer")
    assert modelq.need_of() == "back" and modelq.headers(app="x") == {"X-Hoard-App": "x"}
    with modelq.incoming({"X-Hoard-Turn": turn}):
        assert modelq.need_of() == "person" and modelq.passing() == {"X-Hoard-Turn": turn, "X-Hoard-Class": "person"}
        with modelq.task("beta-reader", need="night", work="p_1"):
            assert modelq.need_of() == "night"
            assert modelq.passing() == {"X-Hoard-Class": "night", "X-Hoard-Work": "p_1"}, "what is for later does not take the person with it"
            assert modelq.body() == {"task": "beta-reader", "need": "night", "turn": turn, "work": "p_1"}
        with modelq.nobody():
            assert modelq.need_of() == "back" and "turn" not in modelq.current()
    with modelq.incoming({"Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}):
        assert modelq.need_of() == "sight"
    with modelq.incoming({"X-Hoard-Turn": "page.writer.1000000000.abcdef12"}):
        assert modelq.need_of() == "sight", "an old turn is nobody waiting"
    with modelq.incoming({"X-Hoard-Turn": "lo que sea"}):
        assert modelq.need_of() == "back"
    with modelq.task(need="person"):
        assert modelq.need_of() == "sight", "saying it is not enough"
    with pytest.raises(ValueError):
        modelq.task("x", need="now")


def test_a_job_keeps_who_asked_for_it_while_they_may_be_looking(monkeypatch):
    from hoard_link.lanes import Job, LaneScheduler

    seen = []
    lanes = LaneScheduler({"default": 1})
    lanes.start()
    try:
        turn = modelq.new_turn("page", "writer")
        with modelq.incoming({"X-Hoard-Turn": turn}):
            lanes.run_now(Job("index", fn=lambda: seen.append((modelq.need_of(), modelq.current()["task"]))))
            with monkeypatch.context() as m:
                m.setattr(modelq, "JOB_S", -1.0)
                lanes.run_now(Job("index", key="2", fn=lambda: seen.append((modelq.need_of(), sorted(modelq.passing())))))
        lanes.run_now(Job("tidy", fn=lambda: seen.append((modelq.need_of(), modelq.current()["task"]))))
    finally:
        lanes.stop()
    assert seen == [("person", "index"), ("back", ["X-Hoard-Class", "X-Hoard-Work"]), ("back", "tidy")]


def test_an_app_tells_its_page_what_waits_and_stops_it(queue):
    from starlette.testclient import TestClient

    fastapi = pytest.importorskip("fastapi")
    app = fastapi.FastAPI()
    assert modelq.install(app) and not modelq.install(app)

    @app.get("/api/chapters/{n}/summary")
    def summary(n: int):
        return {**modelq.headers(app="writer"), "need": modelq.need_of()}

    client = TestClient(app)
    turn = modelq.new_turn("page", "writer")
    said = client.get("/api/chapters/3/summary", headers={"X-Hoard-Turn": turn}).json()
    assert said.pop("X-Hoard-Work").startswith("r_"), "each request is a piece of work of its own"
    assert said == {"X-Hoard-App": "writer", "X-Hoard-For": "chapters-summary", "X-Hoard-Turn": turn, "need": "person"}
    assert client.get("/api/chapters/3/summary", headers={"X-Hoard-Work": "p_7"}).json()["X-Hoard-Work"] == "p_7"
    with modelq.call("q_1", base=queue["url"]) as tell:
        assert client.get("/api/family/model/waits").json()["waits"] == [], "nothing to say until the queue says it"
        tell({"state": "waiting", "place": 3, "eta_s": 40, "es": "Tercero, 40 s", "en": "Third, 40 s"})
        row = client.get("/api/family/model/waits").json()["waits"][0]
        assert (row["ticket"], row["place"], row["es"]) == ("q_1", 3, "Tercero, 40 s") and "base" not in row
        assert client.post("/api/family/model/cancel", json={"ticket": "q_1"}).json() == {"ok": True}
        assert queue["posts"] == [("/hoard/cancel", {"ticket": "q_1", "mine": True})]
    assert client.post("/api/family/model/cancel", json={"ticket": "q_1"}).status_code == 404


async def test_an_app_with_a_client_of_its_own_says_it_too(queue, monkeypatch):
    import httpx

    monkeypatch.setitem(family._state, "app", "seurat")
    modelq.watch_httpx()
    assert modelq.watch_httpx() is False, "once is enough"
    url, ask = queue["url"] + "/chat/completions", {"model": "m1", "messages": ASK}
    turn = modelq.new_turn("page", "seurat")
    with modelq.incoming({"X-Hoard-Turn": turn}), modelq.within("scene-plan"):
        httpx.post(url, json=ask)
        assert "x-hoard-app" not in queue["headers"][0] and modelq.is_queue(url), "the first answer says whose it is"
        httpx.post(url, json=ask)
        async with httpx.AsyncClient() as client:
            async with client.stream("POST", url, json={**ask, "stream": True}) as r:
                assert "hoard" not in (await r.aread()).decode()
            await client.post(url, json=ask, headers={"X-Hoard-App": "otra"})
            await client.post(queue["url"].replace("/v1", "/hoard/cancel"), json={})
    for said in queue["headers"][1:3]:
        assert (said["x-hoard-app"], said["x-hoard-for"], said["x-hoard-turn"]) == ("seurat", "scene-plan", turn)
    assert queue["headers"][3]["x-hoard-app"] == "otra" and "x-hoard-turn" not in queue["headers"][3], "who says it itself is left alone"


def test_through_the_hub_it_waits_the_same(queue, hub_for_chat):
    """``family.chat`` of an app that has no client of its own: its words reach the queue, and the wait is not a timeout."""
    call, link = hub_for_chat(queue)
    first = call(ASK)
    assert first["ok"] and first["text"] == "hola"
    queue.update(wait=1.5)
    told = []
    out = call(ASK, timeout=1.0, task="page-notes", work="p_9", on_wait=told.append)
    assert out["ok"] and out["text"] == "hola" and told and told[0]["place"] == 3
    said = queue["headers"][-1]
    assert (said["x-hoard-for"], said["x-hoard-work"]) == ("page-notes", "p_9")
    queue["error"] = (503, {"code": "model_away", "message": "Modelo descargado", "message_en": "Model unloaded", "back_at": 5.0})
    for need in ("back", "sight"):
        out = call(ASK, need=need)
        assert (out["ok"], out["error"], out["code"], out["es"], out["back_at"]) == (False, "no_model", "model_away", "Modelo descargado", 5.0)


@pytest.fixture
def hub_for_chat(tmp_path, monkeypatch):
    from hoard_link.hub.config import HubConfig
    from hoard_link.hub.linkchat import LinkService

    opened = []

    def build(queue):
        config = HubConfig(data_dir=str(tmp_path / "hub"))
        service = LinkService(config, link_factory=lambda app: link_to(queue, app))

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                modelq.attend(self.headers)
                if body.get("stream"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for event in service.stream_chat("argus", body):
                        self.wfile.write(f"data: {json.dumps(event, default=str)}\n\n".encode())
                        self.wfile.flush()
                    return
                status, out = service.chat("argus", body)
                raw = json.dumps(out).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        opened.append((server, service))
        monkeypatch.setattr(family, "_hub", lambda: f"http://127.0.0.1:{server.server_address[1]}")
        monkeypatch.setattr(family, "_reach", lambda what: None)
        return family.chat, service

    yield build
    for server, service in opened:
        server.shutdown()
        server.server_close()
        service.close()


def test_the_turn_goes_through_the_relays_to_the_hub_and_to_the_assistant(queue, tmp_path, monkeypatch):
    """A click in an app that ends in Faustus, or in the Hub, is still somebody waiting when it gets there."""
    from starlette.testclient import TestClient

    from hoard_link import fam_gestures
    from hoard_link.hub.copilot import CopilotProxy

    fastapi = pytest.importorskip("fastapi")
    monkeypatch.setattr(family, "_hub", lambda: queue["url"].removesuffix("/v1"))
    app = fastapi.FastAPI()
    fam_gestures.install_fastapi(app, app_id="demo", name="Demo", root=tmp_path)
    turn = modelq.new_turn("page", "demo")
    client = TestClient(app)
    client.post(fam_gestures.HUB_PATH + "/api/talk/say", json={"text": "hola"}, headers={"X-Hoard-Turn": turn})
    assert queue["headers"][-1]["x-hoard-turn"] == turn and queue["headers"][-1]["x-hoard-class"] == "person"
    client.post(fam_gestures.HUB_PATH + "/api/talk/say", json={"text": "hola"})
    assert "x-hoard-turn" not in queue["headers"][-1]

    proxy = CopilotProxy([], token="t")
    proxy.resolve = lambda: queue["url"].removesuffix("/v1")
    with modelq.incoming({"X-Hoard-Turn": turn}):
        proxy.open("demo", {"path": "/api/chat_stream", "method": "POST", "body": {"message": "hola"}}).read()
    assert queue["headers"][-1]["x-hoard-turn"] == turn and queue["headers"][-1]["x-hoard-caller"] == "demo"
