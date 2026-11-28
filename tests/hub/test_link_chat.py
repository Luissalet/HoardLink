"""Hoard Link 0.6: the hub serves chat/vision to every app (POST /api/link/chat, GET /api/link/status),
its agent tools, and the two clients (Python ``family.chat`` and Node ``chat()``)."""

from __future__ import annotations

import asyncio
import base64
import http.client
import json
import shutil
import subprocess
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import pytest

from hoard_link.errors import BackendError, Unavailable
from hoard_link.hub import tools
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub
from hoard_link.hub.linkchat import (BadRequest, Gate, LinkService, parse_json_loose, parse_request,
                                     with_json_instruction)
from hoard_link.hub.server import make_server
from hoard_link.types import ChatResult, Resolution, Usage

from .conftest import free_port
from .test_hub_and_server import _http

JS = Path(__file__).resolve().parents[2] / "js" / "hoard-link.js"
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfake-image-bytes").decode()


# ---- fakes ----------------------------------------------------------------------------

class FakeLink:
    """Stands in for hoard_link.Link: records calls, answers like a model."""

    def __init__(self, app: str, script=None):
        self.app = app
        self.calls: list[dict] = []
        self.script = script          # async (kwargs) -> text | raises
        self.resolve_calls = 0
        self.active = 0
        self.peak = 0

    async def chat(self, messages, images=None, max_tokens=None, temperature=None, capability="llm",
                   response_format=None, effort=None, timeout=None):
        kw = dict(messages=messages, images=images, max_tokens=max_tokens, temperature=temperature,
                  capability=capability, response_format=response_format, effort=effort)
        self.calls.append(kw)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            text = await self.script(kw) if self.script else "hola"
        finally:
            self.active -= 1
        return ChatResult(text=text, model="fake-model", provider="fakeserver", usage=Usage(1, 2, 3), elapsed_ms=12.0,
                          effort=effort)

    async def resolve(self, capability):
        self.resolve_calls += 1
        if capability == "vision":
            return Resolution(capability, None, None, None, None, "unavailable", "no vision model resident", {})
        if capability == "tts":
            raise RuntimeError("probe blew up")
        return Resolution(capability, "fakeserver", "http://127.0.0.1:1", f"{capability}-model", "openai", "resolved",
                          f"{capability} -> fakeserver", {})


@pytest.fixture
def lhub(tmp_path):
    cfg = HubConfig(port=free_port(), data_dir=str(tmp_path / "data"), roots=[str(tmp_path / "apps")], icon_dirs=[],
                    faustus_urls=["http://127.0.0.1:1"], jobs_enabled=False)
    h = Hub(cfg)
    links: dict[str, FakeLink] = {}

    def factory(app: str) -> FakeLink:
        links.setdefault(app, FakeLink(app))
        return links[app]

    h.link.close()
    h.link = LinkService(cfg, emit=lambda t, d: h.events.emit(t, d, source="hub"), link_factory=factory)
    h.fake_links = links
    server = make_server(h, port=cfg.port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield h, cfg.url
    server.shutdown()
    h.close()


def _auth(hub) -> dict:
    return {"Authorization": "Bearer " + hub.token}


def _msgs(text="hola") -> list[dict]:
    return [{"role": "user", "content": text}]


@pytest.fixture
def model_catalogue(lhub, monkeypatch, tmp_path):
    hub, url = lhub
    calls = Counter()
    state = {"catalogue": 200, "generation": 200}
    real_client = httpx.AsyncClient

    def backend(req):
        calls[(req.method, req.url.path)] += 1
        if req.url.path == "/api/health":
            return httpx.Response(200, json={"status": "healthy"})
        if req.url.path == "/api/models":
            if not state.get("registered", True):
                return httpx.Response(200, json={"items": []})
            preferred = {
                "model_type": "llm", "category": "local", "backend": "openai", "url": "http://127.0.0.1:18216/v1",
                "models": ["default-text", "other-text", "with-vision"], "models_vision": ["with-vision"],
            }
            items = [preferred]
            if state.get("fallback"):
                items.append({**preferred, "url": "http://127.0.0.1:18217/v1"})
            return httpx.Response(200, json={"items": items})
        if req.url.port == 18216 and req.url.path == "/v1/models":
            calls["provider_catalogue"] += 1
            return httpx.Response(state["catalogue"], json={"data": [
                {"id": name} for name in state.get("served", ("default-text", "other-text", "with-vision"))]})
        if req.url.port == 18217 and req.url.path == "/v1/models" and state.get("fallback"):
            return httpx.Response(200, json={"data": [{"id": "default-text"}]})
        if req.url.path == "/v1/chat/completions":
            body = json.loads(req.content)
            chosen = body["model"]
            calls[chosen] += 1
            if state["generation"] != 200:
                return httpx.Response(state["generation"], json={"error": state.get("generation_error", "not ready")})
            if body.get("stream"):
                delta = json.dumps({"choices": [{"delta": {"content": chosen}, "finish_reason": "stop"}]})
                return httpx.Response(200, text=f"data: {delta}\n\ndata: [DONE]\n\n")
            return httpx.Response(200, json={"choices": [{"message": {"content": chosen}, "finish_reason": "stop"}]})
        return httpx.Response(404)

    async def gated_backend(req):
        gate = state.get("gate")
        if gate is not None and req.url.path == gate[0]:
            gate[1].set()
            if not await asyncio.to_thread(gate[2].wait, 5):
                raise TimeoutError("catalogue test did not release its gate")
        return backend(req)

    def client(*args, **kwargs):
        return real_client(*args, **{**kwargs, "transport": httpx.MockTransport(gated_backend)})

    monkeypatch.setattr(httpx, "AsyncClient", client)
    monkeypatch.setenv("HOARD_FAUSTUS_URL", "http://127.0.0.1:18215")
    monkeypatch.delenv("HOARD_LLM_URL", raising=False)
    monkeypatch.delenv("HOARD_VISION_URL", raising=False)
    monkeypatch.setenv("HOARD_ROUTES_FILE", str(tmp_path / "routes.json"))
    hub.link.close()
    hub.link = LinkService(hub.config)
    return hub, url, calls, state


@pytest.mark.asyncio
async def test_chat_transport_opens_one_pool_per_scheme_and_verifies_https(monkeypatch):
    import ssl

    from hoard_link._chat_transport import ChatTransport

    pools = []

    class Pool:
        def __init__(self, *, verify=True, trust_env, limits):
            self.verify = verify
            self.trust_env = trust_env
            self.limits = limits
            self.requests = []
            self.closed = False
            pools.append(self)

        async def handle_async_request(self, request):
            self.requests.append(request.url.scheme)
            return httpx.Response(200)

        async def aclose(self):
            self.closed = True

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", Pool)
    limits = httpx.Limits(max_connections=5, max_keepalive_connections=2)
    transport = ChatTransport(limits)

    async with httpx.AsyncClient(transport=transport, trust_env=False) as client:
        assert pools == []
        for _ in range(2):
            assert (await client.get("http://backend.test/models")).status_code == 200
        assert len(pools) == 1 and pools[0].requests == ["http", "http"]
        assert pools[0].verify.verify_mode == ssl.CERT_REQUIRED
        assert pools[0].verify.check_hostname
        for _ in range(2):
            assert (await client.get("https://backend.test/models")).status_code == 200
        assert len(pools) == 2 and pools[1].requests == ["https", "https"]
        assert pools[1].verify is True
        with pytest.raises(httpx.UnsupportedProtocol):
            await client.get("ftp://backend.test/models")

    assert all(pool.closed and not pool.trust_env and pool.limits is limits for pool in pools)


def test_registered_model_selection_preserves_default_and_sse(model_catalogue):
    hub, url, calls, state = model_catalogue

    def chat(**options):
        return _http(url + "/api/link/chat", {"messages": _msgs(), **options}, _auth(hub))

    code, explicit = chat(model="other-text")
    assert code == 200
    assert explicit["text"] == explicit["model"] == explicit["requested_model"] == explicit["resolved_model"] == "other-text"
    code, default = chat()
    assert code == 200 and default["text"] == "default-text"
    assert {"requested_model", "resolved_model", "timing"}.isdisjoint(default)
    assert chat(model="missing")[0] == 400
    status, wrong = chat(model="other-text", capability="vision", images=[PNG])
    assert status == 400 and wrong["error"] == "invalid_model" and wrong["resolved_model"] is None
    assert calls[("POST", "/v1/chat/completions")] == 2

    for model, terminal in (("other-text", "finish"), ("missing", "error")):
        conn = http.client.HTTPConnection("127.0.0.1", hub.config.port, timeout=5)
        try:
            conn.request("POST", "/api/link/chat", json.dumps({"messages": _msgs(), "model": model, "stream": True}),
                         {"Content-Type": "application/json", **_auth(hub)})
            with conn.getresponse() as response:
                assert response.status == 200 and response.headers["Content-Type"].startswith("text/event-stream")
                events = [json.loads(line[6:]) for line in response if line.startswith(b"data: ")]
            finish = events[-1]
            assert finish["type"] == terminal and finish["requested_model"] == model
            assert finish["resolved_model"] == (model if terminal == "finish" else None)
            assert finish.get("resolved_endpoint") == ("127.0.0.1:18216" if terminal == "finish" else None)
            if terminal == "error":
                assert finish["error"] == "invalid_model"
        finally:
            conn.close()
    state["generation"] = 503
    code, failure = chat(model="other-text")
    assert code == 502 and failure["requested_model"] == failure["resolved_model"] == "other-text"
    assert failure["resolved_endpoint"] == "127.0.0.1:18216"


@pytest.mark.parametrize("value", ["", " ", "invalid\nID", 7, [], "m" * 257])
def test_parse_request_rejects_invalid_model_id(value):
    with pytest.raises(BadRequest, match="model"):
        parse_request({"messages": _msgs(), "model": value})


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("preferred_status", [200, 401])
def test_endpoint_receipt_preserves_preference_and_identifies_failover(
    lhub, monkeypatch, tmp_path, preferred_status, stream,
):
    hub, url = lhub
    ports = 18216, 18217
    model = "same-model"
    selected, verified = [], []
    state = {"preferred_status": preferred_status, "now": 0.0}
    real_client = httpx.AsyncClient

    async def backend(req):
        if req.url.port == 18215 and req.url.path == "/api/health":
            return httpx.Response(200, json={"status": "healthy"})
        if req.url.port == 18215 and req.url.path == "/api/models":
            return httpx.Response(200, json={"items": [
                {"model_type": "llm", "category": "local", "backend": "unknown", "models": [model],
                 "url": f"http://fixture-user:fixture-secret@127.0.0.1:{port}/test-private-path/v1"}
                for port in ports
            ]})
        if req.url.port in ports and req.url.path.endswith("/v1/models"):
            verified.append(req.url.port)
            if req.url.port == ports[0]:
                await asyncio.sleep(0.4)
                if state["preferred_status"] != 200:
                    return httpx.Response(state["preferred_status"], json={"error": "catalogue unavailable"})
            return httpx.Response(200, json={"data": [{"id": model}]})
        if req.url.port in ports and req.url.path.endswith("/v1/chat/completions"):
            selected.append(req.url.port)
            if stream:
                chunk = {"choices": [{"delta": {"content": "same"}, "finish_reason": "stop"}]}
                return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
            return httpx.Response(200, json={"choices": [{"message": {"content": "same"}, "finish_reason": "stop"}]})
        return httpx.Response(404)

    def client(**options):
        return real_client(**{**options, "transport": httpx.MockTransport(backend)})

    monkeypatch.setattr(httpx, "AsyncClient", client)
    monkeypatch.setenv("HOARD_FAUSTUS_URL", "http://127.0.0.1:18215")
    monkeypatch.delenv("HOARD_LLM_URL", raising=False)
    monkeypatch.setenv("HOARD_ROUTES_FILE", str(tmp_path / "routes.json"))
    hub.link.close()
    hub.link = LinkService(hub.config)
    link = hub.link._link("hub")
    link._now = lambda: state["now"]

    def chat():
        body = {"messages": _msgs(), "model": model, "stream": stream}
        if not stream:
            status, receipt = _http(url + "/api/link/chat", body, _auth(hub))
            assert status == 200
            return receipt
        conn = http.client.HTTPConnection("127.0.0.1", hub.config.port, timeout=5)
        try:
            conn.request("POST", "/api/link/chat", json.dumps(body),
                         {"Content-Type": "application/json", **_auth(hub)})
            with conn.getresponse() as reply:
                assert reply.status == 200
                events = [json.loads(line[6:]) for line in reply if line.startswith(b"data: ")]
            assert events[-1]["type"] == "finish"
            return events[-1]
        finally:
            conn.close()

    async def wait_for_refresh():
        pending = tuple(link._chat_routing._lookups.values())
        if pending:
            await asyncio.gather(*pending)

    first = chat()
    state.update(now=180 if preferred_status == 401 else 16, preferred_status=200)
    second = chat()
    asyncio.run_coroutine_threadsafe(wait_for_refresh(), hub.link._ensure_loop()).result(5)
    third = chat()
    expected = [ports[0]] * 3 if preferred_status == 200 else [ports[1], ports[1], ports[0]]
    assert selected == expected
    assert verified == ([ports[0]] * 2 if preferred_status == 200 else [*ports, ports[0]])
    for receipt, port in zip((first, second, third), expected):
        assert receipt["ok"] and receipt["text"] == "same" and receipt["provider"] == "unknown"
        assert receipt["model"] == receipt["requested_model"] == receipt["resolved_model"] == model
        assert receipt["resolved_endpoint"] == f"127.0.0.1:{port}"


def test_verified_route_reuses_pool_and_invalidates_on_failure_and_placement(model_catalogue):
    hub, url, calls, state = model_catalogue

    def chat():
        return _http(url + "/api/link/chat", {"messages": _msgs()}, _auth(hub))

    assert chat()[0] == chat()[0] == 200
    assert calls["provider_catalogue"] == 1
    link = hub.link._link("hub")
    other = hub.link._link("another-app")
    assert other.config.app == "another-app" and other._client is link._client

    state["generation"] = 503
    assert chat()[0] == 502
    assert calls[("POST", "/v1/chat/completions")] == 3
    state["generation"] = 200
    assert chat()[0] == 200 and calls["provider_catalogue"] == 2

    placement = Path(hub.config.data_dir) / "placement.json"
    placement.write_text('{"location":"pc"}', encoding="utf-8")
    assert chat()[0] == 200 and calls["provider_catalogue"] == 3
    replacement = hub.link._link("hub")
    assert replacement is not link and replacement._client is link._client

    backend_file = Path(hub.config.backend_file)
    backend_file.write_text(json.dumps({"capabilities": {"llm": {
        "url": "http://127.0.0.1:18216/v1", "model": "other-text", "api": "openai",
    }}}), encoding="utf-8")
    code, changed = chat()
    assert code == 200 and changed["model"] == "other-text" and calls["provider_catalogue"] == 3


def _placed_chat_fixture(hub):
    placement = Path(hub.config.data_dir) / "placement.json"
    placement.write_text(json.dumps({
        "location": "sparks", "urls": {"faustus": "http://127.0.0.1:18215"},
    }), encoding="utf-8")

    def restart():
        hub.link.close()
        hub.link = LinkService(hub.config, placement=lambda: json.loads(placement.read_text(encoding="utf-8")))

    restart()
    return placement, restart, Path(hub.config.data_dir) / "link-chat-route.json"


@pytest.mark.parametrize(("gate_path", "stream"), [("/api/models", False), ("/v1/models", True)])
def test_restart_reuses_verified_chat_route_while_catalogue_waits(model_catalogue, gate_path, stream):
    hub, url, calls, state = model_catalogue
    _, restart, saved = _placed_chat_fixture(hub)

    def chat(**options):
        with httpx.Client(trust_env=False, timeout=3) as client:
            return client.post(url + "/api/link/chat", headers=_auth(hub), json={"messages": _msgs(), **options})

    original = chat().json()
    assert original["ok"] and original["resolved_endpoint"] == "127.0.0.1:18216"
    assert saved.is_file()
    restart()
    entered, release = threading.Event(), threading.Event()
    state["gate"] = gate_path, entered, release
    try:
        response = chat(stream=stream)
        assert entered.wait(1)
        assert response.status_code == 200
        result = (json.loads([line[6:] for line in response.text.splitlines() if line.startswith("data: ")][-1])
                  if stream else response.json())
        for field in ("ok", "model", "provider", "resolved_endpoint"):
            assert result[field] == original[field]
        assert calls[("POST", "/v1/chat/completions")] == 2
        assert calls[("GET", gate_path)] == 1
    finally:
        release.set()


@pytest.mark.parametrize("change", ["missing", "expired", "placement", "explicit-model", "removed", "failed"])
def test_restart_rejects_unusable_chat_snapshot(model_catalogue, change):
    hub, url, calls, state = model_catalogue
    placement, restart, saved = _placed_chat_fixture(hub)

    def chat(**options):
        return _http(url + "/api/link/chat", {"messages": _msgs(), **options}, _auth(hub))

    assert chat()[0] == 200 and saved.is_file()
    if change == "missing":
        saved.unlink()
    elif change == "expired":
        snapshot = json.loads(saved.read_text(encoding="utf-8"))
        snapshot["verified_at"] -= 121
        saved.write_text(json.dumps(snapshot), encoding="utf-8")
    elif change == "placement":
        placement.write_text('{"location":"pc"}', encoding="utf-8")
    elif change == "removed":
        state["registered"] = False
    elif change == "failed":
        state["generation"] = 503
    restart()
    if change == "failed":
        assert chat()[0] == 502
        assert not saved.exists()
        assert calls[("POST", "/v1/chat/completions")] == 2
        return
    if change == "removed":
        # Let the background refresh see the empty catalogue before calling again.
        state["served"] = ()
        link = hub.link._link("hub")

        async def refresh():
            await link._resolve_chat("llm", None, None)
            await link._chat_routing._lookups[("llm", None, None)]

        asyncio.run_coroutine_threadsafe(refresh(), hub.link._ensure_loop()).result(3)
        assert not saved.exists()
        assert chat()[0] == 503 and calls[("POST", "/v1/chat/completions")] == 1
        return
    model = "other-text" if change == "explicit-model" else "default-text"
    code, receipt = chat(**({"model": model} if change == "explicit-model" else {}))
    assert code == 200 and receipt["model"] == model
    assert calls["provider_catalogue"] == 2


@pytest.mark.parametrize("stream", [False, True])
def test_restart_reuses_fallback_then_recovers_preferred(model_catalogue, stream):
    hub, url, calls, state = model_catalogue
    _, restart, saved = _placed_chat_fixture(hub)

    def chat():
        with httpx.Client(trust_env=False, timeout=3) as client:
            response = client.post(url + "/api/link/chat", headers=_auth(hub),
                                   json={"messages": _msgs(), "stream": stream})
        assert response.status_code == 200
        receipt = (json.loads([line[6:] for line in response.text.splitlines() if line.startswith("data: ")][-1])
                   if stream else response.json())
        assert receipt["ok"]
        return receipt["resolved_endpoint"]

    state.update(catalogue=401, fallback=True)
    assert chat() == "127.0.0.1:18217"
    assert saved.is_file()
    assert json.loads(saved.read_text(encoding="utf-8"))["url"] == "http://127.0.0.1:18217/v1"

    state["catalogue"] = 200
    restart()
    entered, release = threading.Event(), threading.Event()
    state["gate"] = "/v1/models", entered, release

    async def pending_refresh():
        pending = hub.link._link("hub")._chat_routing._lookups[("llm", None, None)]
        release.set()
        await pending

    try:
        assert chat() == "127.0.0.1:18217"
        assert entered.wait(1)
        assert calls[("POST", "/v1/chat/completions")] == 2
        asyncio.run_coroutine_threadsafe(pending_refresh(), hub.link._ensure_loop()).result(3)
    finally:
        release.set()

    # A successful probe alone must not overwrite the last route that served a chat.
    assert json.loads(saved.read_text(encoding="utf-8"))["url"] == "http://127.0.0.1:18217/v1"
    assert chat() == "127.0.0.1:18216"
    assert calls[("POST", "/v1/chat/completions")] == 3
    assert json.loads(saved.read_text(encoding="utf-8"))["url"] == "http://127.0.0.1:18216/v1"


@pytest.mark.parametrize("stream", [False, True])
def test_restart_does_not_save_route_after_failed_chat(model_catalogue, stream):
    hub, url, calls, state = model_catalogue
    _, _, saved = _placed_chat_fixture(hub)
    state.update(generation=400)
    with httpx.Client(trust_env=False, timeout=3) as client:
        response = client.post(url + "/api/link/chat", headers=_auth(hub),
                               json={"messages": _msgs(), "stream": stream})
    assert response.status_code == (200 if stream else 502)
    assert calls[("POST", "/v1/chat/completions")] == 1
    assert not saved.exists()


@pytest.mark.asyncio
async def test_expired_chat_route_serves_while_revalidating_and_does_not_republish_after_failure():
    from hoard_link._chat_routing import ChatRouting

    routing = ChatRouting()
    key = ("llm", None, None)
    current = Resolution(capability="llm", provider="fixture", url="http://old.test/v1", model="text",
                         api="openai", state="resolved", reason="verified")
    fallback = Resolution(capability="llm", provider="fixture", url="http://new.test/v1", model="text",
                          api="openai", state="resolved", reason="verified")
    clock = 0.0
    fetching = asyncio.Event()
    release = asyncio.Event()

    async def initial():
        return current

    async def revalidate():
        fetching.set()
        await release.wait()
        return current

    async def recover():
        return fallback

    assert await routing.resolve(key, initial, lambda: clock) is current
    clock = 180
    assert await asyncio.wait_for(routing.resolve(key, revalidate, lambda: clock), 1) is current
    await asyncio.wait_for(fetching.wait(), 1)
    pending = routing._lookups[key]
    assert await routing.resolve(key, recover, lambda: clock) is current
    assert routing._lookups[key] is pending

    routing.invalidate(key, current)
    assert await routing.resolve(key, recover, lambda: clock) is fallback
    release.set()
    await pending
    assert await routing.resolve(key, initial, lambda: clock) is fallback


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [401, None])
async def test_negative_chat_catalogue_backs_off_and_coalesces_expired_retries(failure):
    from hoard_link._chat_routing import ChatRouting

    routing = ChatRouting()
    url = "http://catalogue.test/v1/models"
    clock = 0.0
    calls = 0
    started = asyncio.Event()
    release = asyncio.Event()

    async def probe():
        nonlocal calls
        calls += 1
        if calls == 1:
            return failure, None
        started.set()
        await release.wait()
        return 200, {"data": []}

    assert await routing.catalogue(url, probe, lambda: clock) == (failure, None)
    clock = 20
    assert await routing.catalogue(url, probe, lambda: clock) == (failure, None)
    assert calls == 1

    clock = 180
    first = asyncio.create_task(routing.catalogue(url, probe, lambda: clock))
    await asyncio.wait_for(started.wait(), 1)
    second = asyncio.create_task(routing.catalogue(url, probe, lambda: clock))
    await asyncio.sleep(0)
    assert not first.done() and not second.done()
    release.set()
    assert await asyncio.gather(first, second) == [(200, {"data": []})] * 2
    assert calls == 2


@pytest.mark.parametrize(
    "change,model,expected",
    [("registry", None, 503), ("provider", "default-text", 503),
     ("registry", "default-text", 400), ("temporary", "default-text", 200)],
)
def test_route_refresh_distinguishes_model_removal_from_temporary_verification_failure(
    model_catalogue, change, model, expected,
):
    hub, url, calls, state = model_catalogue
    body = {"messages": _msgs(), **({"model": model} if model else {})}
    headers = _auth(hub)
    assert _http(url + "/api/link/chat", body, headers)[0] == 200

    if change == "registry":
        state["registered"] = False
    elif change == "provider":
        state["served"] = []
    else:
        state["catalogue"] = 503
    link = hub.link._link("hub")
    link._now = lambda: time.monotonic() + 16

    # The request that starts revalidation can still use its earlier route.
    assert _http(url + "/api/link/chat", body, headers)[0] == 200

    async def await_refresh():
        pending = tuple(link._chat_routing._lookups.values())
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    asyncio.run_coroutine_threadsafe(await_refresh(), hub.link._ensure_loop()).result(5)
    code, reply = _http(url + "/api/link/chat", body, headers)
    assert code == expected, reply
    if expected == 200:
        assert calls[("POST", "/v1/chat/completions")] == 3
    else:
        assert reply["error"] == ("invalid_model" if expected == 400 else "no_model")
        assert calls[("POST", "/v1/chat/completions")] == 2


@pytest.mark.parametrize("explicit", [False, True])
def test_no_model_verification_failure_is_not_cached(model_catalogue, explicit):
    hub, url, calls, state = model_catalogue
    state["catalogue"] = 503
    body = {"messages": _msgs(), **({"model": "default-text"} if explicit else {})}
    code, failed = _http(url + "/api/link/chat", body, _auth(hub))
    assert code == 503 and failed["error"] == "no_model" and "HTTP 503" in failed["detail"]
    if explicit:
        assert failed["requested_model"] == "default-text" and failed["resolved_model"] is None
    assert calls[("POST", "/v1/chat/completions")] == 0
    state["catalogue"] = 200
    code, recovered = _http(url + "/api/link/chat", body, _auth(hub))
    assert code == 200 and recovered["model"] == "default-text"
    assert calls["provider_catalogue"] == 2 and calls[("POST", "/v1/chat/completions")] == 1


def test_backend_model_not_found_invalidates_the_route_without_replaying(model_catalogue):
    hub, url, calls, state = model_catalogue
    body = {"messages": _msgs(), "model": "default-text"}
    headers = _auth(hub)
    assert _http(url + "/api/link/chat", body, headers)[0] == 200
    state.update(generation=400, generation_error={"code": "model_not_found"}, served=[])
    code, failed = _http(url + "/api/link/chat", body, headers)
    assert code == 502 and failed["error"] == "backend_error"
    assert calls[("POST", "/v1/chat/completions")] == 2
    code, missing = _http(url + "/api/link/chat", body, headers)
    assert code == 503 and missing["error"] == "no_model"
    assert calls[("POST", "/v1/chat/completions")] == 2


def test_chat_timings_are_opt_in_and_cover_resolution(model_catalogue, monkeypatch):
    hub, url, _, _ = model_catalogue
    monkeypatch.setenv("HOARD_LINK_CHAT_TIMINGS", "1")
    status, receipt = _http(url + "/api/link/chat", {"messages": _msgs()}, _auth(hub))
    assert status == 200
    stages = receipt["timing"]["ms"]
    assert {"identity", "parse_request", "link_instance", "resolution", "provider_catalogue",
            "lease", "backend_decode", "mediation", "receipt_record"} <= stages.keys()
    assert receipt["timing"]["counts"]["backend_requests"] == 1


# ---- JSON parsing -----------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ('{"a": 1}', {"a": 1}),
    ('  [1, 2, 3]  ', [1, 2, 3]),
    ('```json\n{"a": {"b": [1, 2]}}\n```', {"a": {"b": [1, 2]}}),
    ('```\n{"a": 1}\n```', {"a": 1}),
    ('Claro, aquí tienes: {"nombre": "Ana", "nota": "con } llave"} y nada más.', {"nombre": "Ana", "nota": "con } llave"}),
    ('Resultado: [{"x": 1}, {"x": 2}] fin', [{"x": 1}, {"x": 2}]),
    ('{not json} pero luego {"ok": true}', {"ok": True}),
    ('texto {"a": "comilla \\" escapada"} fin', {"a": 'comilla " escapada'}),
    ('42', 42),
])
def test_parse_json_loose_finds_the_document(text, expected):
    assert parse_json_loose(text) == (expected, True)


@pytest.mark.parametrize("text", ["", "   ", "no json aquí", "{sin cerrar", '{"a": }', None, 5])
def test_parse_json_loose_reports_nothing_found(text):
    assert parse_json_loose(text) == (None, False)


def test_json_instruction_goes_into_the_system_message():
    out = with_json_instruction([{"role": "system", "content": "Eres útil."}, {"role": "user", "content": "x"}],
                                {"type": "object", "properties": {"a": {"type": "string"}}})
    assert out[0]["content"].startswith("Eres útil.") and "JSON Schema" in out[0]["content"] and '"properties"' in out[0]["content"]
    assert len(out) == 2
    out = with_json_instruction([{"role": "user", "content": "x"}], None)
    assert out[0]["role"] == "system" and "JSON" in out[0]["content"] and "Schema" not in out[0]["content"]


# ---- request validation -------------------------------------------------------------------

def test_parse_request_defaults_and_caps():
    req = parse_request({"messages": _msgs(), "timeout_s": 99999})
    assert req.capability == "llm" and req.timeout_s == 1800.0 and not req.json_mode and req.images == []
    assert parse_request({"messages": _msgs()}).timeout_s == 300.0
    assert parse_request({"messages": _msgs(), "timeout_s": 0.2}).timeout_s == 1.0
    req = parse_request({"messages": _msgs(), "json": {"type": "object"}, "effort": "HIGH", "max_tokens": 50, "temperature": 0})
    assert req.json_mode and req.schema == {"type": "object"} and req.effort == "high" and req.max_tokens == 50 and req.temperature == 0.0
    assert parse_request({"messages": _msgs(), "effort": "auto"}).effort is None


def test_parse_request_images_decode_and_need_vision():
    req = parse_request({"capability": "vision", "messages": _msgs("qué ves"), "images": [PNG, "data:image/png;base64," + PNG]})
    assert [i[:4] for i in req.images] == [b"\x89PNG", b"\x89PNG"]


@pytest.mark.parametrize("body,fragment", [
    (None, "JSON object"), ([], "JSON object"), ({}, "messages"), ({"messages": []}, "messages"),
    ({"messages": ["x"]}, "messages[0]"), ({"messages": [{"role": "bot", "content": "x"}]}, "role"),
    ({"messages": [{"role": "user", "content": 5}]}, "content"),
    ({"messages": [{"role": "system", "content": "x"}]}, "user message"),
    ({"messages": _msgs(), "capability": "tts"}, "capability"),
    ({"messages": _msgs(), "images": [PNG]}, "only accepted with capability 'vision'"),
    ({"messages": _msgs(), "capability": "vision"}, "at least one image"),
    ({"messages": _msgs(), "capability": "vision", "images": ["###"]}, "base64"),
    ({"messages": _msgs(), "capability": "vision", "images": [""]}, "base64 string"),
    ({"messages": _msgs(), "json": "yes"}, "json"), ({"messages": _msgs(), "effort": "turbo"}, "effort"),
    ({"messages": _msgs(), "max_tokens": 0}, "max_tokens"), ({"messages": _msgs(), "max_tokens": "9"}, "max_tokens"),
    ({"messages": _msgs(), "temperature": 3}, "temperature"), ({"messages": _msgs(), "timeout_s": -1}, "timeout_s"),
])
def test_parse_request_rejects(body, fragment):
    with pytest.raises(BadRequest) as exc:
        parse_request(body)
    assert fragment in str(exc.value)


# ---- the gate ------------------------------------------------------------------------------

def test_gate_is_fifo_and_bounded():
    gate = Gate(1)
    assert gate.acquire(1) is True
    order: list[int] = []

    def waiter(n: int) -> None:
        if gate.acquire(5):
            order.append(n)
            time.sleep(0.02)
            gate.release()

    threads = []
    for n in range(3):
        t = threading.Thread(target=waiter, args=(n,))
        t.start()
        threads.append(t)
        time.sleep(0.05)               # arrival order 0, 1, 2
    assert gate.waiting == 3 and gate.active == 1
    gate.release()
    for t in threads:
        t.join(5)
    assert order == [0, 1, 2] and gate.active == 0 and gate.waiting == 0


def test_gate_timeout_leaves_the_line():
    gate = Gate(1)
    assert gate.acquire(1)
    t0 = time.monotonic()
    assert gate.acquire(0.2) is False and time.monotonic() - t0 < 2
    assert gate.waiting == 0 and gate.active == 1
    gate.release()
    assert gate.acquire(0.2) is True


# ---- the endpoint ----------------------------------------------------------------------------

def test_chat_needs_a_family_token(lhub):
    hub, url = lhub
    body = {"messages": _msgs()}
    assert _http(url + "/api/link/chat", body)[0] == 401
    assert _http(url + "/api/link/chat", body, headers={"Authorization": "Bearer nope"})[0] == 401
    assert hub.fake_links == {}                       # nothing reached a model
    assert hub.events.query(type="hub.link.chat") == []
    status, res = _http(url + "/api/link/chat", body, headers=_auth(hub))
    assert status == 200 and res["ok"] and res["text"] == "hola"


def test_chat_accepts_an_apps_own_token_and_records_who(lhub, tmp_path):
    hub, url = lhub
    folder = Path(hub.config.roots[0]) / "Notes Hoard"
    from .conftest import write_manifest
    write_manifest(folder, "notes", free_port(), service="notes-hoard")
    (folder / "data").mkdir()
    (folder / "data" / "mcp-token").write_text("notes-token-xyz", encoding="utf-8")
    hub.rescan()
    status, res = _http(url + "/api/link/chat", {"messages": _msgs("resume esto"), "effort": "low", "max_tokens": 64},
                        headers={"Authorization": "Bearer notes-token-xyz"})
    assert status == 200 and res["ok"] is True
    assert res["model"] == "fake-model" and res["provider"] == "fakeserver" and res["ms"] == 12
    assert res["usage"] == {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3} and res["json"] is None
    assert list(hub.fake_links) == ["notes"]           # one Link per calling app (its own lease owner)
    call = hub.fake_links["notes"].calls[0]
    assert call["effort"] == "low" and call["max_tokens"] == 64 and call["capability"] == "llm" and call["response_format"] is None
    ev = hub.events.query(type="hub.link.chat")[0]
    assert ev["source"] == "hub" and ev["data"]["app"] == "notes" and ev["data"]["ok"] is True
    assert ev["data"]["capability"] == "llm" and ev["data"]["model"] == "fake-model" and isinstance(ev["data"]["ms"], int)
    assert "resume esto" not in json.dumps(ev)           # contents never reach the bus


def test_chat_bad_requests_are_400(lhub):
    hub, url = lhub
    status, res = _http(url + "/api/link/chat", {"messages": []}, headers=_auth(hub))
    assert status == 400 and res["error"] == "bad_request" and "messages" in res["detail"]
    conn = http.client.HTTPConnection(url.split("//")[1])
    conn.request("POST", "/api/link/chat", body=b"{not json", headers={"Authorization": "Bearer " + hub.token})
    resp = conn.getresponse()
    assert resp.status == 400 and json.loads(resp.read())["error"] == "bad_request"
    ev = hub.events.query(type="hub.link.chat")[0]
    assert ev["data"]["ok"] is False and ev["data"]["error"] == "bad_request"


def test_chat_refuses_oversized_bodies_before_reading_them(lhub):
    hub, url = lhub
    conn = http.client.HTTPConnection(url.split("//")[1])
    conn.putrequest("POST", "/api/link/chat")
    conn.putheader("Authorization", "Bearer " + hub.token)
    conn.putheader("Content-Length", str(13 * 1024 * 1024))
    conn.endheaders()                                  # no body is ever sent
    resp = conn.getresponse()
    assert resp.status == 413 and json.loads(resp.read())["error"] == "too_large"


def test_no_model_is_503(lhub):
    hub, url = lhub

    async def nothing(kw):
        raise Unavailable("llm", ["no llm server is running", "Faustus not reachable"])

    hub.link._link("hub").script = nothing
    status, res = _http(url + "/api/link/chat", {"messages": _msgs()}, headers=_auth(hub))
    assert status == 503 and res == {"ok": False, "error": "no_model", "detail": "no llm server is running; Faustus not reachable"}
    ev = hub.events.query(type="hub.link.chat")[0]
    assert ev["data"]["ok"] is False and ev["data"]["error"] == "no_model"


def test_gpu_busy_is_503_with_its_own_word(lhub):
    hub, url = lhub

    async def busy(kw):
        raise Unavailable("llm", ["GPU busy: waited 300s for a lease"])

    hub.link._link("hub").script = busy
    status, res = _http(url + "/api/link/chat", {"messages": _msgs()}, headers=_auth(hub))
    assert status == 503 and res["error"] == "gpu_busy"


def test_backend_error_is_502_and_a_backend_timeout_is_504(lhub):
    hub, url = lhub
    box = {"exc": BackendError("llamacpp", 500, "model crashed")}

    async def boom(kw):
        raise box["exc"]

    hub.link._link("hub").script = boom
    status, res = _http(url + "/api/link/chat", {"messages": _msgs()}, headers=_auth(hub))
    assert status == 502 and res["error"] == "backend_error" and res["backend_status"] == 500 and "model crashed" in res["detail"]
    box["exc"] = BackendError("llamacpp", 0, "ReadTimeout at 127.0.0.1:8081: timed out")
    status, res = _http(url + "/api/link/chat", {"messages": _msgs()}, headers=_auth(hub))
    assert status == 504 and res["error"] == "timeout"


def test_slow_model_is_504_inside_the_callers_timeout(lhub):
    hub, url = lhub
    cancelled = threading.Event()

    async def slow(kw):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    hub.link._link("hub").script = slow
    t0 = time.monotonic()
    status, res = _http(url + "/api/link/chat", {"messages": _msgs(), "timeout_s": 1}, headers=_auth(hub))
    assert status == 504 and res["error"] == "timeout" and time.monotonic() - t0 < 6
    assert cancelled.wait(3)                           # the call was cancelled, not left running
    assert hub.link.gate.active == 0                   # and its place in the gate was given back


def test_json_true_asks_for_a_json_object_and_parses_a_fenced_answer(lhub):
    hub, url = lhub

    async def fenced(kw):
        return 'Aquí está:\n```json\n{"titulo": "Informe", "etiquetas": ["a", "b"]}\n```'

    hub.link._link("hub").script = fenced
    status, res = _http(url + "/api/link/chat", {"messages": [{"role": "system", "content": "Sé breve."}] + _msgs(), "json": True},
                        headers=_auth(hub))
    assert status == 200 and res["json"] == {"titulo": "Informe", "etiquetas": ["a", "b"]} and "json_error" not in res
    assert "```" in res["text"]                        # the evidence (the raw answer) is kept
    call = hub.fake_links["hub"].calls[0]
    assert call["response_format"] == {"type": "json_object"}
    assert call["messages"][0]["role"] == "system" and call["messages"][0]["content"].startswith("Sé breve.")
    assert "JSON" in call["messages"][0]["content"]


def test_json_schema_is_passed_and_retried_without_it_when_the_server_rejects_it(lhub):
    hub, url = lhub
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}

    async def picky(kw):
        if kw["response_format"] is not None:
            raise BackendError("openai", 400, "response_format json_schema is not supported")
        return '{"n": 3}'

    hub.link._link("hub").script = picky
    status, res = _http(url + "/api/link/chat", {"messages": _msgs(), "json": schema}, headers=_auth(hub))
    assert status == 200 and res["json"] == {"n": 3}
    first, second = hub.fake_links["hub"].calls
    assert first["response_format"]["type"] == "json_schema" and first["response_format"]["json_schema"]["schema"] == schema
    assert second["response_format"] is None and '"required":["n"]' in second["messages"][0]["content"]
    # a 500 is not retried
    hub.fake_links["hub"].calls.clear()

    async def dies(kw):
        raise BackendError("openai", 500, "boom")

    hub.fake_links["hub"].script = dies
    assert _http(url + "/api/link/chat", {"messages": _msgs(), "json": schema}, headers=_auth(hub))[0] == 502
    assert len(hub.fake_links["hub"].calls) == 1


def test_unparseable_json_answer_is_ok_with_null_json_and_says_so(lhub):
    hub, url = lhub

    async def prose(kw):
        return "No puedo darte JSON, lo siento."

    hub.link._link("hub").script = prose
    status, res = _http(url + "/api/link/chat", {"messages": _msgs(), "json": True}, headers=_auth(hub))
    assert status == 200 and res["ok"] and res["json"] is None and res["text"].startswith("No puedo") and "json_error" in res


def test_vision_decodes_images_and_needs_the_vision_capability(lhub):
    hub, url = lhub
    status, res = _http(url + "/api/link/chat", {"capability": "vision", "messages": _msgs("describe"), "images": [PNG]},
                        headers=_auth(hub))
    assert status == 200 and res["ok"]
    call = hub.fake_links["hub"].calls[0]
    assert call["capability"] == "vision" and call["images"] == [base64.b64decode(PNG)]
    status, res = _http(url + "/api/link/chat", {"messages": _msgs(), "images": [PNG]}, headers=_auth(hub))
    assert status == 400 and "vision" in res["detail"]


def test_concurrency_is_capped_and_the_rest_queue(lhub):
    hub, url = lhub
    assert hub.link.gate.limit == 2                    # the default of link_chat_concurrency
    release = threading.Event()

    async def work(kw):
        # Hold the two active slots until the rest are visibly queued. A fixed
        # sleep + queued_ms>=500 races under suite load (historical 430 < 500).
        await asyncio.get_running_loop().run_in_executor(None, release.wait)
        return "ok"

    hub.link._link("hub").script = work
    results: list = []

    def ask() -> None:
        results.append(_http(url + "/api/link/chat", {"messages": _msgs(), "timeout_s": 30}, headers=_auth(hub)))

    threads = [threading.Thread(target=ask) for _ in range(5)]
    for t in threads:
        t.start()
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not (hub.link.gate.active == 2 and hub.link.gate.waiting >= 3):
            time.sleep(0.02)
        assert hub.link.gate.active == 2 and hub.link.gate.waiting >= 3
    finally:
        # Always unblock FakeLink holders so a failed wait does not leave pytest hanging.
        release.set()
        for t in threads:
            t.join(30)
    assert [s for s, _ in results] == [200] * 5
    assert hub.fake_links["hub"].peak == 2             # never more than two model calls at once
    assert max(r["queued_ms"] for _, r in results) > 0  # at least one caller waited behind the gate


def test_a_caller_that_waits_too_long_in_the_queue_gets_504(tmp_path):
    cfg = HubConfig(port=free_port(), data_dir=str(tmp_path / "d"), roots=[], icon_dirs=[], link_chat_concurrency=1,
                    jobs_enabled=False)
    link = FakeLink("x")

    async def hold(kw):
        await asyncio.sleep(2)
        return "late"

    link.script = hold
    svc = LinkService(cfg, link_factory=lambda app: link)
    first = threading.Thread(target=lambda: svc.chat("a", {"messages": _msgs(), "timeout_s": 30}))
    first.start()
    time.sleep(0.3)
    status, res = svc.chat("b", {"messages": _msgs(), "timeout_s": 1})
    assert status == 504 and res["error"] == "timeout" and "queue" in res["detail"]
    first.join(10)
    assert len(link.calls) == 1                        # the one that gave up never reached the model
    svc.close()


# ---- status ------------------------------------------------------------------------------------

def test_status_reports_each_capability_and_caches(lhub):
    hub, url = lhub
    status, res = _http(url + "/api/link/status")
    assert status == 200 and res["ok"] is True
    assert res["llm"] == {"available": True, "model": "llm-model", "provider": "fakeserver", "reason": "llm -> fakeserver"}
    assert res["vision"]["available"] is False and res["vision"]["model"] is None and "no vision model" in res["vision"]["reason"]
    assert res["embed"]["available"] is True and res["embed"]["model"] == "embeddings-model"
    assert res["tts"]["available"] is False and "probe blew up" in res["tts"]["reason"]
    assert res["chat"] == {"concurrency": 2, "active": 0, "queued": 0}
    link = hub.fake_links["hoard-hub"]
    before = link.resolve_calls
    assert _http(url + "/api/link/status")[0] == 200 and link.resolve_calls == before       # cached for a few seconds
    assert _http(url + "/api/link/status?force=1")[0] == 200 and link.resolve_calls == before + 4


def test_status_cache_expires(tmp_path):
    cfg = HubConfig(port=1, data_dir=str(tmp_path / "d"), roots=[], icon_dirs=[], jobs_enabled=False)
    clock = {"t": 1000.0}
    link = FakeLink("x")
    svc = LinkService(cfg, link_factory=lambda app: link, now=lambda: clock["t"])
    svc.status()
    n = link.resolve_calls
    clock["t"] += 2
    svc.status()
    assert link.resolve_calls == n
    clock["t"] += 10
    svc.status()
    assert link.resolve_calls == 2 * n
    svc.close()


# ---- the agent tools ------------------------------------------------------------------------------

def test_link_tools_are_in_the_catalogue():
    cat = {t["name"]: t for t in tools.catalogue()}
    for name in ("hub_link_status", "hub_link_chat"):
        first = cat[name]["description"].split("\n")[0]
        assert len(first) <= 110, (name, len(first))
        assert "Sinónimos:" in cat[name]["description"]
    assert cat["hub_link_status"]["annotations"] == {"readOnlyHint": True}
    assert cat["hub_link_chat"]["annotations"].get("readOnlyHint") is False
    assert cat["hub_link_chat"]["annotations"].get("destructiveHint") is False


def test_link_tools_through_the_agent_route(lhub):
    hub, url = lhub
    status, res = _http(url + "/api/agent/call", {"tool": "hub_link_status", "arguments": {}}, headers=_auth(hub))
    assert status == 200 and res["result"]["llm"]["available"] is True
    status, res = _http(url + "/api/agent/call",
                        {"tool": "hub_link_chat", "arguments": {"system": "Responde corto.", "prompt": "¿Hola?", "effort": "off"}},
                        headers=_auth(hub))
    assert status == 200 and res["result"]["ok"] and res["result"]["text"] == "hola"
    call = hub.fake_links["hub-tool"].calls[0]
    assert [m["role"] for m in call["messages"]] == ["system", "user"] and call["effort"] == "off"
    # a refusal comes back as ok:false with the same words as the endpoint
    status, res = _http(url + "/api/agent/call", {"tool": "hub_link_chat", "arguments": {"prompt": "x", "capability": "vision"}},
                        headers=_auth(hub))
    assert status == 400 and res["result"]["error"] == "bad_request"


# ---- the real Link, end to end through backend.json ---------------------------------------------------

class _FakeLlama(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def log_message(self, *a):  # noqa: D102
        pass

    def do_GET(self):  # noqa: N802
        body = json.dumps({"status": "ok"}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(n))
        type(self).seen.append(payload)
        if payload.get("response_format", {}).get("type") == "json_schema" and "reject-schema" in self.path:
            self.send_response(400)
            self.end_headers()
            return
        body = json.dumps({"choices": [{"message": {"content": '{"ok": true, "n": 7}'}}],
                           "usage": {"prompt_tokens": 5, "completion_tokens": 4, "total_tokens": 9}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_real_link_resolved_from_the_hubs_backend_json(tmp_path, monkeypatch):
    # This test exercises the Hub's Faustus URLs and the models in backend.json.
    monkeypatch.delenv("HOARD_FAUSTUS_URL", raising=False)
    for capability in ("LLM", "VISION"):
        monkeypatch.delenv(f"HOARD_{capability}_URL", raising=False)
        monkeypatch.delenv(f"HOARD_{capability}_MODEL", raising=False)
    port = free_port()
    _FakeLlama.seen = []
    srv = HTTPServer(("127.0.0.1", port), _FakeLlama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    data = tmp_path / "data"
    data.mkdir()
    (data / "backend.json").write_text(json.dumps({"capabilities": {
        "llm": {"url": f"http://127.0.0.1:{port}/v1/chat/completions", "model": "qwen-test", "api": "openai", "provider": "llamacpp"},
        "vision": {"url": f"http://127.0.0.1:{port}/v1/chat/completions", "model": "qwen-vl-test", "api": "openai"}}}), encoding="utf-8")
    cfg = HubConfig(port=free_port(), data_dir=str(data), roots=[], icon_dirs=[], faustus_urls=["http://127.0.0.1:1"], jobs_enabled=False)
    hub = Hub(cfg)
    server = make_server(hub, port=cfg.port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        lc = hub.link.link_config("notes")
        assert lc.app == "notes" and lc.hub_url == cfg.url and lc.faustus_urls == ("http://127.0.0.1:1",)
        status, res = _http(cfg.url + "/api/link/chat", {"messages": [{"role": "system", "content": "S"}] + _msgs("dame json"),
                                                           "json": True, "effort": "off", "max_tokens": 100, "temperature": 0.1},
                            headers=_auth(hub))
        assert status == 200, res
        assert res["json"] == {"ok": True, "n": 7} and res["model"] == "qwen-test" and res["provider"] == "llamacpp"
        assert res["usage"]["total_tokens"] == 9
        sent = _FakeLlama.seen[-1]
        assert sent["model"] == "qwen-test" and sent["response_format"] == {"type": "json_object"} and sent["max_tokens"] >= 100
        assert sent["messages"][-1] == {"role": "user", "content": "dame json"}
        status, res = _http(cfg.url + "/api/link/chat", {"capability": "vision", "messages": _msgs("qué es"), "images": [PNG]},
                            headers=_auth(hub))
        assert status == 200 and res["model"] == "qwen-vl-test"
        part = _FakeLlama.seen[-1]["messages"][-1]["content"]
        assert part[0] == {"type": "text", "text": "qué es"} and part[1]["image_url"]["url"].startswith("data:image/png;base64,")
        st = _http(cfg.url + "/api/link/status")[1]
        assert st["llm"]["available"] and st["llm"]["model"] == "qwen-test" and st["llm"]["provider"] == "llamacpp"
        assert st["vision"]["model"] == "qwen-vl-test"
    finally:
        server.shutdown()
        hub.close()
        srv.shutdown()


def test_real_link_with_nothing_available_is_503_no_model(tmp_path, monkeypatch):
    """The real Link over a transport that refuses every connection (no server, no Faustus): the hub answers
    no_model with the reasons it collected, and the status says why each capability is unavailable."""
    from hoard_link.link import Link

    from ..conftest import make_client, refused

    # A configured URL selects a provider before the refusing transport is used.
    for capability in ("LLM", "VISION", "EMBEDDINGS", "TTS"):
        monkeypatch.delenv(f"HOARD_{capability}_URL", raising=False)

    cfg = HubConfig(port=free_port(), data_dir=str(tmp_path / "data"), roots=[], icon_dirs=[], faustus_urls=["http://127.0.0.1:1"],
                    jobs_enabled=False)
    svc = LinkService(cfg, link_factory=lambda app: Link(svc.link_config(app), client=make_client(refused)))
    status, res = svc.chat("notes", {"messages": _msgs(), "timeout_s": 30})
    assert status == 503 and res["ok"] is False and res["error"] == "no_model" and "Faustus" in res["detail"]
    st = svc.status(force=True)
    assert st["ok"] and st["llm"]["available"] is False and st["llm"]["model"] is None and st["llm"]["reason"]
    assert all(st[k]["available"] is False for k in ("llm", "vision", "embed", "tts"))
    status, res = svc.chat("notes", {"capability": "vision", "messages": _msgs(), "images": [PNG]})
    assert status == 503 and res["error"] == "no_model"
    svc.close()


def test_link_chat_concurrency_setting(tmp_path):
    cfg = HubConfig.load(None, env={"HOARD_HUB_DATA_DIR": str(tmp_path), "HOARD_HUB_LINK_CHAT_CONCURRENCY": "4"})
    assert cfg.link_chat_concurrency == 4
    (tmp_path / "hub.json").write_text(json.dumps({"link_chat_concurrency": 3}), encoding="utf-8")
    assert HubConfig.load(None, env={"HOARD_HUB_DATA_DIR": str(tmp_path)}).link_chat_concurrency == 3
    (tmp_path / "hub.json").write_text(json.dumps({"link_chat_concurrency": 0}), encoding="utf-8")
    assert HubConfig.load(None, env={"HOARD_HUB_DATA_DIR": str(tmp_path)}).link_chat_concurrency == 1
    assert HubConfig.load(None, env={"HOARD_HUB_DATA_DIR": str(tmp_path / "none")}).link_chat_concurrency == 2


# ---- the Python client --------------------------------------------------------------------------------

def test_python_client_chat_and_status(lhub, tmp_path, monkeypatch):
    hub, url = lhub
    from hoard_link import family
    monkeypatch.delenv("HOARD_HUB_URL", raising=False)
    tok = tmp_path / "tok"
    tok.write_text(hub.token, encoding="utf-8")
    family.configure("pyapp", None, token_file=str(tok), hub=url)

    async def script(kw):
        return '{"a": 1}' if kw["response_format"] else "texto"

    hub.link._link("hub").script = script
    r = family.chat(_msgs("hola"), effort="off", max_tokens=32)
    assert r["ok"] and r["text"] == "texto" and r["json"] is None and r["model"] == "fake-model" and r["provider"] == "fakeserver"
    assert r["error"] is None
    r = family.chat(_msgs("dame json"), json=True)
    assert r["ok"] and r["json"] == {"a": 1}
    r = family.chat(_msgs("mira"), capability="vision", images=[b"\x89PNGbytes", PNG])
    assert r["ok"]
    assert hub.fake_links["hub"].calls[-1]["images"][0] == b"\x89PNGbytes"
    bad = family.chat([])
    assert bad["ok"] is False and bad["error"] == "http_400" and bad["code"] == "bad_request" and bad["text"] == ""
    st = family.link_status()
    assert st["ok"] and st["llm"]["available"] and st["vision"]["available"] is False

    async def none(kw):
        raise Unavailable("llm", ["nothing resident"])

    hub.fake_links["hub"].script = none
    r = family.chat(_msgs())
    assert r["ok"] is False and r["error"] == "no_model" and "nothing resident" in r["detail"]
    # a token the hub does not know
    tok.write_text("wrong", encoding="utf-8")
    r = family.chat(_msgs())
    assert r["ok"] is False and r["error"] == "http_401" and "refused" in r["detail"]


def test_python_client_never_raises_when_the_hub_is_down_or_slow(monkeypatch):
    from hoard_link import family
    family.configure("pyapp", None, hub=f"http://127.0.0.1:{free_port()}")
    r = family.chat(_msgs(), timeout=1)
    assert r["ok"] is False and r["error"] == "hub_down" and r["text"] == "" and r["json"] is None
    assert family.link_status()["error"] == "hub_down"
    monkeypatch.setattr(family, "fetch_detailed", lambda *a, **k: (None, None, "timeout"))
    assert family.chat(_msgs(), timeout=1)["error"] == "timeout"
    assert family.link_status()["error"] == "timeout"


# ---- the Node client -----------------------------------------------------------------------------------

JS_TEST = r"""
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
const family = await import(process.argv[2]);
const seen = [];
let mode = "ok";
const srv = http.createServer((req, res) => {
  let raw = "";
  req.on("data", (c) => (raw += c));
  req.on("end", () => {
    const body = raw ? JSON.parse(raw) : null;
    seen.push({ url: req.url, auth: req.headers.authorization, body });
    const send = (st, obj) => { res.writeHead(st, { "Content-Type": "application/json" }); res.end(JSON.stringify(obj)); };
    if (req.url.startsWith("/api/link/status")) return send(200, { ok: true, llm: { available: true, model: "m", provider: "p", reason: "r" } });
    if (mode === "hang") return;
    if (mode === "no_model") return send(503, { ok: false, error: "no_model", detail: "nothing resident" });
    if (mode === "busy") return send(503, { ok: false, error: "gpu_busy", detail: "waited" });
    if (mode === "timeout") return send(504, { ok: false, error: "timeout", detail: "slow" });
    if (mode === "401") return send(401, { ok: false, error: "token" });
    return send(200, { ok: true, text: "hola", json: body.json ? { a: 1 } : null, model: "m", provider: "p", ms: 5, usage: { total_tokens: 3 } });
  });
});
await new Promise((r) => srv.listen(0, "127.0.0.1", r));
const port = srv.address().port;
const dir = fileURLToPath(new URL(".", import.meta.url));
fs.writeFileSync(path.join(dir, "mcp-token"), "app-token");
family.configure({ app: "jsapp", dataDir: dir, hub: `http://127.0.0.1:${port}` });
const out = {};
out.ok = await family.chat({ messages: [{ role: "user", content: "hi" }], json: { type: "object" }, effort: "low", maxTokens: 20, temperature: 0.1 });
out.sent = seen[seen.length - 1];
out.vision = await family.chat({ capability: "vision", messages: [{ role: "user", content: "x" }], images: [Buffer.from("png-bytes"), "QUJD"] });
out.visionSent = seen[seen.length - 1].body.images;
mode = "no_model"; out.no_model = await family.chat({ messages: [{ role: "user", content: "hi" }] });
mode = "busy"; out.busy = await family.chat({ messages: [{ role: "user", content: "hi" }] });
mode = "timeout"; out.timeout504 = await family.chat({ messages: [{ role: "user", content: "hi" }] });
mode = "401"; out.refused = await family.chat({ messages: [{ role: "user", content: "hi" }] });
mode = "hang"; out.hang = await family.chat({ messages: [{ role: "user", content: "hi" }], timeoutMs: 200, graceMs: 100 });
out.status = await family.linkStatus({ force: true });
out.statusUrl = seen.filter((s) => s.url.startsWith("/api/link/status")).pop().url;
out.auth = seen[0].auth;
await new Promise((r) => srv.close(r));
srv.closeAllConnections?.();
family.configure({ app: "jsapp", dataDir: dir, hub: "http://127.0.0.1:1" });
out.down = await family.chat({ messages: [{ role: "user", content: "hi" }] });
out.downStatus = await family.linkStatus();
console.log(JSON.stringify(out));
process.exit(0);
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_node_client_chat_and_status():
    with TemporaryDirectory() as tmp:
        script = Path(tmp) / "t.mjs"
        script.write_text(JS_TEST, encoding="utf-8")
        run = subprocess.run(["node", str(script), JS.as_uri()], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout.strip().splitlines()[-1])
    assert out["ok"] == {"ok": True, "text": "hola", "json": {"a": 1}, "model": "m", "provider": "p", "ms": 5,
                         "usage": {"total_tokens": 3}, "error": None, "detail": None}
    assert out["auth"] == "Bearer app-token"
    sent = out["sent"]["body"]
    assert out["sent"]["url"] == "/api/link/chat"
    assert sent["messages"] == [{"role": "user", "content": "hi"}] and sent["capability"] == "llm" and sent["json"] == {"type": "object"}
    assert sent["effort"] == "low" and sent["max_tokens"] == 20 and sent["temperature"] == 0.1 and sent["timeout_s"] == 300
    assert out["vision"]["ok"] and out["visionSent"] == [base64.b64encode(b"png-bytes").decode(), "QUJD"]
    assert out["no_model"]["ok"] is False and out["no_model"]["error"] == "no_model" and out["no_model"]["detail"] == "nothing resident"
    assert out["no_model"]["text"] == "" and out["no_model"]["json"] is None
    assert out["busy"]["error"] == "http_503" and out["busy"]["code"] == "gpu_busy"
    assert out["timeout504"]["error"] == "timeout"
    assert out["refused"]["error"] == "http_401" and "refused" in out["refused"]["detail"]
    assert out["hang"]["error"] == "timeout"
    assert out["status"]["llm"]["model"] == "m" and out["statusUrl"] == "/api/link/status?force=1"
    assert out["down"]["ok"] is False and out["down"]["error"] == "hub_down"
    assert out["downStatus"]["error"] == "hub_down"
