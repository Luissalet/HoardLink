import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from collections import defaultdict

import pytest

from hoard_link import fam_know, family
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub
from hoard_link.hub.registry import scan
from hoard_link.hub.server import make_server

from .conftest import free_port, write_manifest
from hoard_link.hub import services


@pytest.mark.parametrize(("installed", "alias"), [("boltagon", "cyrano"), ("cyrano", "boltagon")])
def test_voice_app_alias_uses_one_catalogue_entry_and_start_lock(tmp_path, monkeypatch, caplog, installed, alias):
    write_manifest(tmp_path / "Voice", installed, 5253, name="Boltagon's Hoard")
    hub = Hub.__new__(Hub)
    hub._lock = threading.RLock()
    hub._start_locks = {}
    hub._stopping_all = threading.Event()
    hub._manual_stops = {installed}
    hub._apps = {app.id: app for app in scan([str(tmp_path)])}
    hub.config = SimpleNamespace(isolated=False)
    hub.placement = SimpleNamespace(local_block=lambda _: None)

    [voice] = hub.apps
    assert voice.id == installed and hub.get(alias) is voice
    assert hub.get("unknown") is None
    assert f"App ID {alias} resolved to {installed}" in caplog.text
    assert hub.automation_blocked(alias)
    assert hub.start(alias, automatic=True) == {
        "ok": False, "app": installed, "error": "manually stopped; start it explicitly to resume",
    }
    assert list(hub._start_locks) == [installed]

    stopped = []
    monkeypatch.setattr(hub, "_manual_stop", lambda ids: stopped.extend(ids))
    monkeypatch.setattr(hub, "_stop_app", lambda app: {"ok": True, "app": app.id})
    assert hub.stop(alias) == {"ok": True, "app": installed}
    assert stopped == [installed, installed] and list(hub._start_locks) == [installed]

    monkeypatch.setattr(services.contract, "app_tools", lambda app: {"id": app.id})
    assert hub.app_tools(alias) == {"id": installed}
    proxy_calls = []
    monkeypatch.setattr(services.contract, "call_app",
                        lambda app, *args, **kwargs: {"ok": True, "app": app.id})
    monkeypatch.setattr(hub, "_safe_emit", lambda _, data: proxy_calls.append(data))
    assert hub.call_app(alias, "dictation_understand") == {"ok": True, "app": installed}
    assert proxy_calls[0]["app"] == installed


def test_owner_catalogues_and_missing_services_do_not_start_models(monkeypatch):
    owners = {owner for _, owner, _ in services.SERVICES} - {"hub"}
    apps = {owner: SimpleNamespace(id=owner, name=owner.title(), url="http://fixture.invalid") for owner in owners | {"funes", "prospero"}}
    expected = defaultdict(set)
    for key, owner, required in services.SERVICES:
        if owner in owners and key not in ("stt", "tts"):
            expected[owner].update(required)
    expected["funes"].update(services.SERVICE_TOOLS["stt"])
    calls = []
    def catalogue(app, timeout):
        calls.append(app)
        names = expected[app.id]
        return {"ok": True, "tools": [{"name": name} for name in names]}
    monkeypatch.setattr(services.contract, "app_tools", catalogue)
    hub = SimpleNamespace(get=apps.get, facet=lambda key: SimpleNamespace(settings=lambda: {"enabled": True},
                          mail_accounts=lambda: {"ok": True, "available": True}))
    facet = services.ServicesFacet(hub)
    rows = {r["service"]: r for r in facet.status()["services"]}
    assert rows["media"]["available"] and rows["docs"]["available"] and rows["web"]["available"]
    assert rows["stt"]["available"] and rows["stt"]["owner"] == "funes"
    assert rows["stt"]["registered_owner"] == "boltagon" and rows["stt"]["fallback"] is True
    assert rows["dictation"]["available"] and rows["dictation"]["owner"] == "boltagon"
    assert rows["dictation"]["tools"] == [
        "dictation_understand", "dictation_audio", "dictation_session_open", "dictation_session_get",
        "dictation_session_turn", "dictation_session_fix", "dictation_session_cancel", "dictation_session_undo",
    ]
    assert rows["tts"]["state"] == "incompatible" and rows["tts"]["missing_tools"] == ["voice_tts"]
    assert rows["embed"]["available"] and rows["embed"]["owner"] == "mopple"
    assert rows["know"]["available"] and rows["know"]["owner"] == "mopple"
    assert rows["storage"]["available"] and rows["storage"]["owner"] == "atlas"
    assert rows["mail"]["available"] and rows["mail"]["owner"] == "hub"
    calls_at_refresh = len(calls)
    assert facet.status()["services"] == list(rows.values()) and len(calls) == calls_at_refresh
    facet.status(refresh=True)
    assert len(calls) == 2 * calls_at_refresh


def test_slow_voice_catalogue_is_retried_and_available_fallback_wins(monkeypatch):
    app_ids = ("boltagon", "funes", "prospero")
    apps = {app: SimpleNamespace(id=app, name=app, url="http://fixture.invalid") for app in app_ids}
    apps["cyrano"] = apps["boltagon"]
    hub = SimpleNamespace(get=apps.get, facet=lambda key: None)
    slow = {"boltagon", "funes"}

    def catalogue(app, timeout):
        assert timeout == 2
        if app.id in slow:
            return {"ok": False, "transport": "timeout"}
        tools = services.SERVICE_TOOLS["stt" if app.id == "funes" else "tts"]
        return {"ok": True, "tools": [{"name": name} for name in tools]}

    monkeypatch.setattr(services.contract, "app_tools", catalogue)
    facet = services.ServicesFacet(hub)

    def stt():
        return next(row for row in facet.status()["services"] if row["service"] == "stt")

    timed_out = stt()
    assert timed_out["state"] == "timed_out" and not timed_out["available"]
    slow.remove("funes")
    found = stt()
    assert found["state"] == "ready" and found["available"]
    assert found["owner"] == "funes" and found["registered_owner"] == "boltagon"


def test_a_local_owner_with_nothing_listening_is_down_not_timed_out(monkeypatch):
    apps = {"mopple": SimpleNamespace(id="mopple", name="Mopple", url="http://127.0.0.1:59871", port=59871),
            "kafka": SimpleNamespace(id="kafka", name="Kafka", url="http://127.0.0.1:59872", port=59872)}
    asked = []

    def catalogue(app, timeout):
        asked.append(app.id)
        return {"ok": True, "tools": [{"name": n} for n in services.SERVICE_TOOLS["docs"]]}

    monkeypatch.setattr(services.contract, "app_tools", catalogue)
    monkeypatch.setattr(services.procs, "listening_pids", lambda: {59872: 4242})
    facet = services.ServicesFacet(SimpleNamespace(get=apps.get, facet=lambda key: None))
    rows = {r["service"]: r for r in facet.status()["services"]}
    assert rows["embed"]["state"] == "down" and "59871" in rows["embed"]["error"] and not rows["embed"]["available"]
    assert rows["docs"]["state"] == "ready" and rows["docs"]["available"]
    assert "mopple" not in asked and "kafka" in asked
    assert facet.status() is facet.status()   # nothing timed out, so the answer is cached


def test_knowledge_client_over_real_hub_replays_lost_owner_reply(tmp_path, monkeypatch):
    """The owner commits once even if the first response cannot reach the client."""
    data = {}
    calls = []

    class MoppleOwner(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, body, status=200):
            encoded = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def do_GET(self):
            if self.path == "/api/agent/tools":
                return self.reply({"tools": [{"name": t} for t in services.SERVICE_TOOLS["know"]]})
            return self.reply({"service": "mopple-hoard"})

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.headers.get("Authorization") != "Bearer synthetic-mopple":
                return self.reply({"error": "incorrect owner token"}, 401)
            args = request["arguments"]
            calls.append((request["name"], request["caller"], args))
            if request["name"] == "mopple_remember":
                key = (request["caller"], args["idempotency_key"])
                if key not in data:
                    data[key] = args["item"]
                    self.close_connection = True
                    return
                return self.reply(data[key])
            if request["name"] == "mopple_recall":
                if args.get("query") == "older owner" and set(args) & {"granularity", "per_document"}:
                    refused = "; ".join(f"{name}: Extra inputs are not permitted"
                                        for name in ("granularity", "per_document") if name in args)
                    return self.reply({"error": refused, "code": "invalid_arguments"}, 400)
                paging = ("match", "order", "offset", "future_flag")
                if args.get("query") == "older paging" and set(args) & set(paging):
                    refused = "; ".join(f"{name}: Extra inputs are not permitted" for name in paging if name in args)
                    return self.reply({"error": refused, "code": "invalid_arguments"}, 400)
                return self.reply(list(data.values()))
            return self.reply({"error": "unknown tool"}, 404)

    with ThreadingHTTPServer(("127.0.0.1", 0), MoppleOwner) as owner:
        apps = tmp_path / "fixtures"
        mopple = write_manifest(apps / "Mopple", "mopple", owner.server_port)
        caller = write_manifest(apps / "Caller", "caller", free_port())
        for folder, token in ((mopple, "synthetic-mopple"), (caller, "synthetic-caller")):
            (folder / "data").mkdir()
            (folder / "data" / "mcp-token").write_text(token, encoding="utf-8")
        config = HubConfig(port=free_port(), data_dir=str(tmp_path / "hub-data"), roots=[str(apps)],
                           icon_dirs=[], faustus_urls=[], jobs_enabled=False, isolated_catalog=True)
        config.isolated = True
        hub = Hub(config)
        # Expose only the synthetic listeners. The isolated catalogue strips URLs by default.
        hub._apps = {app.id: app for app in scan(config.roots, fixture_root=hub.fixture_root)}
        with make_server(hub, port=config.port) as proxy:
            listeners = (owner, proxy)
            threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in listeners]
            for thread in threads:
                thread.start()
            try:
                monkeypatch.setattr(family, "_state", family.status())
                token_file = caller / "data" / "mcp-token"
                family.configure("caller", token_file.parent, token_file=str(token_file), hub=config.url)
                item = {"uri": "hoard://caller/note/example", "text": "Bóveda de prueba"}
                write = fam_know.remember(item, idempotency_key="proof")
                assert write["kind"] == "app_down" and write["queued"], write
                assert family.health_block()["know"]["pending"] == 1
                assert fam_know.replay() == {"ok": True, "via": "mopple", "sent": 1, "pending": 0}
                assert fam_know.recall("bóveda")["result"] == [item]
                assert calls[:2] == [("mopple_remember", "caller", {"item": item, "idempotency_key": "proof"})] * 2
                assert calls[-1] == ("mopple_recall", "caller", {"query": "bóveda", "limit": 10})
                assert fam_know.recall("bóveda", granularity="passage", per_document=1)["result"] == [item]
                assert calls[-1] == ("mopple_recall", "caller", {"query": "bóveda", "limit": 10,
                                                                 "granularity": "passage", "per_document": 1})
                older = fam_know.recall("older owner", granularity="passage", per_document=3)
                assert older["kind"] == "tool_error" and not older["ok"] and "Extra inputs" in older["error"]
                assert older["unsupported"] == ["granularity", "per_document"] and "update" in older["hint"]
                assert fam_know.recall("older owner")["ok"]                     # without the options it still answers
                paged = fam_know.recall("bóveda", source_app="caller", match="all", order="recent", offset=0,
                                        options={"future_flag": True})
                assert paged["result"] == [item]
                assert calls[-1] == ("mopple_recall", "caller", {"query": "bóveda", "limit": 10, "source_app": "caller",
                                                                 "match": "all", "order": "recent", "offset": 0,
                                                                 "future_flag": True})
                sent = len(calls)
                older = fam_know.recall("older paging", order="recent", offset=5, options={"future_flag": 1})
                assert older["kind"] == "tool_error" and "Extra inputs" in older["error"]
                assert older["unsupported"] == ["order", "offset", "future_flag"] and "update" in older["hint"]
                assert len(calls) == sent + 1                                    # no retry without the options
                assert fam_know.recall("older paging", source_app="caller")["ok"]
                assert list(data.values()) == [item] and family.health_block()["know"]["pending"] == 0
                rows = {r["service"]: r for r in hub.facet("services").status()["services"]}
                assert rows["know"]["owner"] == "mopple" and rows["know"]["available"]

                messages = [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                        "name": "hub_call_app", "arguments": {
                            "app": "mopple", "tool": "mopple_recall",
                            "arguments": {"query": "bóveda", "granularity": "passage", "per_document": 2},
                        },
                    }},
                ]
                mcp = subprocess.run(
                    [sys.executable, "-m", "hoard_link.hub.mcp"],
                    env={**os.environ, "HOARD_HUB_URL": config.url, "HOARD_HUB_AUTOSTART": "0",
                         "HOARD_HUB_TOKEN_FILE": os.path.join(config.data_dir, "mcp-token")},
                    input="".join(json.dumps(msg) + "\n" for msg in messages),
                    capture_output=True, encoding="utf-8", timeout=45, check=True,
                )
                _, receipt = [json.loads(line) for line in mcp.stdout.splitlines()]
                assert receipt["id"] == 2 and not receipt["result"]["isError"]
                assert json.loads(receipt["result"]["content"][0]["text"])["result"] == [item]
                assert calls[-1][0] == "mopple_recall"
                assert calls[-1][2] == {"query": "bóveda", "granularity": "passage", "per_document": 2}
            finally:
                for server, thread in zip(listeners, threads):
                    server.shutdown()
                    thread.join()
                hub.close()
