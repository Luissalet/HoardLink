"""Console worker authentication with a real isolated Hub and a disposable runner."""

import hashlib
import json
import os
import runpy
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import urllib.request

import pytest

from hoard_link.hub import mcp, tools
from hoard_link.hub.agora_console import AgoraConsoleFacet

from ._hub_fakes import http, make_hub, serve


ROOT = Path(__file__).resolve().parents[2]
TOKEN_ENV = "HOARD_AGORA_WORKER_TOKEN"
SPACE = "estudio"
AGENT = "codex-fixture-worker"
OTHER = "fixture-other"
LEAD = "fixture-lead"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@pytest.fixture
def worker_hub(tmp_path, monkeypatch):
    hub = make_hub(tmp_path, [])
    agora = hub.facet("agora").agora
    agora.space_create({"agent": LEAD, "id": SPACE, "title": SPACE})
    console = hub.facet("agora_console").for_space(SPACE)
    monkeypatch.setattr(AgoraConsoleFacet, "_provider_data", lambda self: {"codex": {
        "state": "available", "catalog": [{"id": "fixture", "efforts": ["high"]}],
    }})
    monkeypatch.setattr(AgoraConsoleFacet, "_codex_executable", lambda self: "fixture-provider")
    monkeypatch.setattr(AgoraConsoleFacet, "_post_worker_status", lambda self, *args: None)
    marker = tmp_path / "runner-audit.json"
    expected_hash = hashlib.sha256(hub.token.encode()).hexdigest()
    runner = tmp_path / "provider.py"
    runner.write_text(
        "import hashlib, json, os, sys, time\n"
        "from pathlib import Path\n"
        "values = list(os.environ.values())\n"
        "audit = {'general_key': 'HOARD_HUB_TOKEN_FILE' in os.environ, "
        "'owner_key': 'FAUSTUS_OWNER_API_TOKEN' in os.environ, "
        "'fake_secret': 'B2_FAKE_SECRET_TOKEN' in os.environ, "
        "'general_path': any(sys.argv[2].casefold() in v.casefold() for v in values), "
        "'general_value': any(hashlib.sha256(v.encode()).hexdigest() == sys.argv[3] for v in values), "
        "'worker_credential': bool(os.environ.get(sys.argv[4]))}\n"
        "target = Path(sys.argv[1])\n"
        "target.with_suffix('.tmp').write_text(json.dumps(audit), encoding='utf-8')\n"
        "target.with_suffix('.tmp').replace(target)\n"
        "time.sleep(180)\n",
        encoding="utf-8",
    )
    launched = {}

    def fake_provider(_config, _command, *, cwd, env, log):
        process = subprocess.Popen([sys.executable, "-B", str(runner), str(marker),
                                    hub.config.token_file, expected_hash, TOKEN_ENV],
                                   cwd=cwd, env=env, stdout=log, stderr=log, creationflags=CREATE_NO_WINDOW)
        launched.update(process=process, env=env)
        return process

    monkeypatch.setattr("hoard_link.hub.agora_console.launch_worker", fake_provider)
    server = serve(hub)
    started = None
    try:
        with monkeypatch.context() as environment:
            fixture_keys = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PYTEST_CURRENT_TEST"}
            # Keep the native environment intact. Restoring an empty value on Windows
            # can otherwise remove a Git setting needed by subsequent subprocesses.
            environment.setattr(os, "environ", {k: v for k, v in os.environ.items() if k.upper() in fixture_keys})
            environment.setenv("FAUSTUS_OWNER_API_TOKEN", "synthetic-owner-only")
            environment.setenv("HOARD_HUB_TOKEN_FILE", hub.config.token_file)
            environment.setenv("B2_FAKE_SECRET_TOKEN", "synthetic-separate-secret")
            environment.setenv("B1_FIXTURE_BEARER", hub.token)
            started = console.worker({"leader_id": "codex", "task": "Synthetic assignment", "model": "fixture",
                                      "effort": "high", "name": AGENT, "rank": "support"}, LEAD)
        assert started["ok"] and started["worker"]["state"] == "running", started
        yield SimpleNamespace(hub=hub, agora=agora.for_space(SPACE), console=console, worker=started["worker"],
                              marker=marker, env=launched["env"])
    finally:
        if (process := launched.get("process")) is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        if started and started.get("worker"):
            monitor_name = f"agora-worker-{started['worker']['id'][:8]}"
            for thread in threading.enumerate():
                if thread.name == monitor_name:
                    thread.join(timeout=20)
        server.shutdown()
        server.server_close()
        hub.close()


def test_launched_worker_environment_does_not_inherit_hub_credentials(worker_hub):
    deadline = time.monotonic() + 40
    while not worker_hub.marker.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    audit = json.loads(worker_hub.marker.read_text(encoding="utf-8"))
    assert audit == {"general_key": False, "owner_key": False, "fake_secret": False, "general_path": False,
                     "general_value": False, "worker_credential": True}


def test_rank_failure_stops_new_provider_without_publishing_a_worker(worker_hub, monkeypatch):
    stopped = []
    provider = SimpleNamespace(terminate=lambda: stopped.append(True), pid=123)
    monkeypatch.setattr("hoard_link.hub.agora_console.launch_worker", lambda *a, **k: provider)
    monkeypatch.setattr(AgoraConsoleFacet, "_give_worker_rank", lambda *a: False)
    result = worker_hub.console.worker({"leader_id": "codex", "task": "Synthetic assignment",
                                        "model": "fixture", "effort": "high", "name": "codex-fixture-other",
                                        "rank": "support"}, LEAD)
    assert not result["ok"] and result["status"] == 503, result
    assert stopped == [True]


def test_console_tool_ignores_actor_override(worker_hub, monkeypatch):
    seen = []

    def observe(self, _args, actor):
        seen.append(actor)
        return {"ok": True}

    monkeypatch.setenv("HOARD_AGENT_ID", LEAD)
    monkeypatch.setattr(AgoraConsoleFacet, "worker", observe)
    result = tools.call(worker_hub.hub, "hub_agora_console_worker", {"space_id": SPACE, "actor": LEAD}, agent=AGENT)
    assert seen == [AGENT] or (not seen and result.get("status") == 403)


def test_worker_credential_binds_mcp_http_and_cli_to_the_worker(worker_hub, monkeypatch, tmp_path):
    hub = worker_hub.hub
    token = worker_hub.env.get(TOKEN_ENV)
    if not token or token == hub.token:
        pytest.fail("The runner did not receive a distinct worker credential.")
    if token in repr(worker_hub.worker):
        pytest.fail("The worker receipt exposed a credential.")
    auth = {"Authorization": f"Bearer {token}"}

    def cli(*args):
        return subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "agora.py"), "--json", *args],
                              env=worker_hub.env, capture_output=True, encoding="utf-8", timeout=60,
                              creationflags=CREATE_NO_WINDOW)

    own = cli("--as", AGENT, "hb", "Fixture heartbeat")
    assert own.returncode == 0, own.stderr
    task = worker_hub.agora.task_add({"agent": AGENT, "title": "Synthetic task", "claim": True})["task"]
    summary = tmp_path / "summary.txt"
    summary.write_text("Synthetic delivery", encoding="utf-8")
    submitted = cli("--as", AGENT, "submit", str(task["id"]), "--summary-file", str(summary))
    assert submitted.returncode == 0, submitted.stderr
    assert worker_hub.agora.task({"task_id": task["id"]})["task"]["owner"] == AGENT
    assert cli("--as", OTHER, "hb", "Fixture heartbeat").returncode != 0
    assert cli("--as", LEAD, "hb", "Fixture heartbeat").returncode != 0

    base = hub.config.url
    for path, data in [
        ("/api/hub-lifecycle", {"action": "stop"}),
        ("/api/agent/tools/hub_lifecycle", {"action": "restart"}),
        ("/api/agent/call", {"name": "hub_lifecycle", "arguments": {"action": "stop"}}),
        ("/api/agent/tools/hub_watchdog", {"action": "status"}),
    ]:
        assert http(base + path, data, headers=auth)[0] == 403
    assert http(base + "/api/agent/tools/hub_lifecycle", {"action": "status"},
                headers={"Authorization": f"Bearer {hub.token}"})[0] == 200
    heartbeat = "/api/agent/tools/hub_agora_heartbeat"
    status, genuine = http(base + heartbeat, {"space_id": SPACE}, headers=auth)
    assert status == 200 and genuine["ok"]
    status, rejected = http(base + heartbeat, {"space_id": SPACE, "agent": OTHER}, headers=auth)
    assert status == 403 or rejected.get("result", {}).get("status") == 403
    status, rejected = http(base + "/api/agora/heartbeat", {"space_id": "ecosystem", "agent": AGENT}, headers=auth)
    assert status == 403

    for key in ("HOARD_HUB_DATA_DIR", "HOARD_HUB_URL", "AGORA_SPACE", TOKEN_ENV):
        monkeypatch.setenv(key, worker_hub.env[key])
    monkeypatch.setenv("HOARD_HUB_AUTOSTART", "0")
    monkeypatch.setenv("HOARD_AGENT_ID", LEAD)
    reply = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "hub_agora_console_worker", "arguments": {"action": "heartbeat", "actor": LEAD,
                                                          "worker_id": worker_hub.worker["id"]}}})
    assert reply["result"]["isError"]

    stopped = worker_hub.console.worker({"action": "stop", "worker_id": worker_hub.worker["id"]}, LEAD)
    assert stopped["ok"], stopped
    status, _ = http(base + heartbeat, {"space_id": SPACE}, headers=auth)
    assert status == 401


def test_worker_cannot_bootstrap_hub(monkeypatch):
    monkeypatch.setenv(TOKEN_ENV, "synthetic-worker-token")
    monkeypatch.setattr(mcp, "_hub_up", lambda: pytest.fail("worker contacted Hub"))
    monkeypatch.setattr(mcp, "_request", lambda *a, **k: pytest.fail("worker contacted Hub"))
    for action in ("status", "start", "restart", "stop"):
        reply = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "hub_lifecycle", "arguments": {"action": action}}})
        assert reply["result"]["isError"]


@pytest.mark.parametrize("leader,allowed", [
    ("codex", {"CODEX_API_KEY", "OPENAI_API_KEY", "CODEX_HOME"}),
    ("claude", {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR"}),
    ("cursor", {"CURSOR_API_KEY", "CURSOR_CONFIG_DIR"}),
])
def test_worker_environment_does_not_inherit_hub_credentials(monkeypatch, leader, allowed):
    credentials = {"CODEX_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
                   "CLAUDE_CODE_OAUTH_TOKEN", "CURSOR_API_KEY"}
    settings = {"CODEX_HOME", "CLAUDE_CONFIG_DIR", "CURSOR_CONFIG_DIR"}
    for key in credentials | settings | {"B2_FAKE_SECRET_TOKEN"}:
        monkeypatch.setenv(key, "synthetic-" + key.lower())
    monkeypatch.setenv("USERNAME", "fixture-user")
    monkeypatch.setenv("LC_MESSAGES", "es_ES.UTF-8")
    monkeypatch.setenv("FAUSTUS_OWNER_API_TOKEN", "synthetic-hub-owner")
    config = SimpleNamespace(url="http://127.0.0.1:1", data_dir="fixture-data", token_file="fixture-master-file")
    console = object.__new__(AgoraConsoleFacet)
    console.hub = SimpleNamespace(config=config, token="synthetic-hub-master")
    console.space_id = SPACE
    launch_env = getattr(console, "_worker_launch_env", None)
    env = launch_env("fixture-worker", AGENT, leader)[0] if launch_env else console._runner_env()
    assert (credentials | settings) & env.keys() == allowed
    assert env["USERNAME"] == "fixture-user"
    assert env["LC_MESSAGES"] == "es_ES.UTF-8"
    assert not {"HOARD_HUB_TOKEN_FILE", "FAUSTUS_OWNER_API_TOKEN", "B2_FAKE_SECRET_TOKEN"} & env.keys()
    assert env[TOKEN_ENV] and env["HOARD_AGORA_WORKER_ID"] == "fixture-worker"


@pytest.mark.parametrize("worker_token", [None, ""])
def test_worker_clients_report_missing_credentials_without_falling_back(monkeypatch, tmp_path, capsys, worker_token):
    from hoard_link.hub import cli

    def no_fallback(*args, **kwargs):
        pytest.fail("The worker client tried to read a credential file or contact the Hub.")

    monkeypatch.setenv("HOARD_AGORA_WORKER_ID", "fixture-worker")
    monkeypatch.setenv("HOARD_HUB_URL", "http://127.0.0.1:1")
    if worker_token is None:
        monkeypatch.delenv(TOKEN_ENV, raising=False)
    else:
        monkeypatch.setenv(TOKEN_ENV, worker_token)
    fake_master = tmp_path / "mcp-token"
    fake_master.write_text("synthetic-master-token", encoding="utf-8")
    monkeypatch.setenv("HOARD_HUB_TOKEN_FILE", str(fake_master))
    real_read = Path.read_text

    def read(path, *args, **kwargs):
        if path == fake_master:
            no_fallback()
        return real_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    monkeypatch.setattr(cli, "_read_setting", no_fallback)
    monkeypatch.setattr(mcp, "_ensure_hub", no_fallback)
    monkeypatch.setattr(urllib.request, "build_opener", no_fallback)
    agora = runpy.run_path(str(ROOT / "scripts" / "agora.py"))
    assert agora["main"](["board"]) == 1
    assert TOKEN_ENV in capsys.readouterr().err
    with pytest.raises(ValueError, match=TOKEN_ENV):
        cli.Client(token_file=str(fake_master))
    response = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "hub_agora_board", "arguments": {}}})
    assert response["result"]["isError"]
    assert TOKEN_ENV in response["result"]["content"][0]["text"]
