from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest

from hoard_link.hub.agora_console import AgoraConsoleFacet, THREAD_ID
from hoard_link.hub.facets import FACET_MODULES, Request
from hoard_link.hub.placement import Placement
from hoard_link.hub.tools import call



@pytest.fixture(autouse=True)
def use_mockable_worker_launcher(monkeypatch):
    # These tests stub the portable subprocess path. Native APIs have their own tests.
    monkeypatch.setattr("hoard_link.hub.agora_worker_launch.IS_WINDOWS", False)


class FakeAgora:
    def __init__(self):
        self.posts = []

    def agents(self):
        return {"ok": True, "agents": [{"id": x, "state": "idle"} for x in
                                         ("codex-investiga", "claude", "cursor")]}

    def post(self, args):
        self.posts.append(args)
        return {"ok": True, "message_id": 902, "thread": {"id": THREAD_ID}}

    def thread_recent(self, args):
        assert args == {"thread_id": THREAD_ID, "limit": 40}
        return {"ok": True, "thread": {"id": THREAD_ID}, "messages": []}

    def usage(self):
        return {"ok": True, "providers": [{"provider_id": "codex", "pools": [{"pool_id": "team"}]}]}


class FakeHub:
    def __init__(self, tmp_path: Path):
        self.config = SimpleNamespace(data_dir=str(tmp_path), token_file=str(tmp_path / "mcp-token"),
                                      url="http://127.0.0.1:62841",
                                      faustus_urls=["http://127.0.0.1:7000"],
                                      person_profile={"id": "person", "name": "Test operator"})
        self.agora = FakeAgora()
        self.faustus_runtime = SimpleNamespace(installation=lambda: (tmp_path, "python-test"))

    def facet(self, facet_id):
        return SimpleNamespace(agora=self.agora) if facet_id == "agora" else None

    def get(self, app_id):
        return None

    def faustus_status(self):
        return {"reachable": True, "url": "http://127.0.0.1:7000",
                "body": {"service": "faustus"}}

    def _refresh_faustus(self):
        return self.faustus_status()


def _request(method, path, body=None, query=None, caller="ui", agent=False):
    return Request(method=method, path=path, query=query or {}, body=body or {},
                   caller=lambda: caller, agent=lambda: agent)


def _facet(tmp_path):
    facet = AgoraConsoleFacet(FakeHub(tmp_path))
    facet._provider_cache = {
        "codex": {"state": "available", "detail": "real catalog", "catalog": [
            {"id": "codex-model-from-cli", "name": "Current CLI model", "efforts": ["low", "high"], "default_effort": "low"}]},
        "claude": {"state": "unverified", "detail": "no catalog", "catalog": []},
        "cursor": {"state": "unavailable", "detail": "no runner", "catalog": []},
        "faustus": {"state": "available", "detail": "health only", "catalog": []},
    }
    facet._provider_at = 10**9
    return facet


@pytest.mark.parametrize("settings,polling,account_usage,readers", [
    ({}, None, None, ["codex", "account"]),
    ({"HOARD_HUB_ISOLATED_CATALOG": "1"}, None, None, []),
    ({"HOARD_HUB_DATA_DIR": "private"}, None, None, []),
    ({"HOARD_HUB_PORT": "62841"}, None, None, []),
    ({"HOARD_HUB_DATA_DIR": "private"}, "1", None, ["codex", "account"]),
    ({"HOARD_HUB_DATA_DIR": "private"}, "invalid", "1", []),
    ({"HOARD_HUB_DATA_DIR": "private"}, "1", "0", ["codex"]),
    ({}, "0", None, []),
])
def test_quota_reporters_follow_hub_isolation(tmp_path, monkeypatch, settings, polling, account_usage, readers):
    from hoard_link.hub import agora_capacity, agora_capacity_accounts
    from hoard_link.hub.config import HubConfig

    facet = _facet(tmp_path)
    env = dict(settings)
    if "HOARD_HUB_DATA_DIR" in env:
        env["HOARD_HUB_DATA_DIR"] = str(tmp_path / "private")
    facet.hub.config = HubConfig.load(tmp_path / "hub.json", env=env)
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    for name, value in (("HOARD_AGORA_QUOTA_POLLING", polling), ("HOARD_AGORA_ACCOUNT_USAGE", account_usage)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    starts = []
    monkeypatch.setattr(agora_capacity, "start_codex_capacity_reporter", lambda **kw: starts.append("codex"))
    monkeypatch.setattr(agora_capacity_accounts, "start_account_capacity_reporter", lambda **kw: starts.append("account"))
    monkeypatch.setattr(agora_capacity, "stop_codex_capacity_reporter", lambda: None)
    monkeypatch.setattr(agora_capacity_accounts, "stop_account_capacity_reporter", lambda: None)
    try:
        facet.start()
        assert starts == readers
    finally:
        facet.close()


def test_orphan_workers_are_reconciled_without_changing_finished_receipts(tmp_path, monkeypatch):
    import psutil

    from hoard_link.hub import procs

    started = time.time() - 120
    pids = {3649, 3650, 3651, 3652}
    directory = tmp_path / "agora-console" / "workers"
    directory.mkdir(parents=True)
    result = directory / "finished.result.txt"
    result.write_text("Final answer", encoding="utf-8")
    os.utime(result, (started + 30, started + 30))
    calls = []

    def process(pid):
        if pid not in pids:
            raise psutil.NoSuchProcess(pid)
        # The recycled PID has a different creation time. The unrelated CLI
        # has a superficially similar result filename in another Hub's folder.
        output = result if pid == 3649 else tmp_path.parent / "finished.result.txt"
        return SimpleNamespace(pid=pid, create_time=lambda: started + (1 if pid == 3651 else 0),
                               cmdline=lambda: ["codex.exe", "exec", "--output-last-message", str(output)],
                               status=lambda: "sleeping", is_running=lambda: pid in pids,
                               terminate=lambda: terminate(pid, created_at=started, exact_identity=True))

    def terminate(pid, *, created_at, exact_identity):
        calls.append((pid, created_at, exact_identity))
        pids.remove(pid)
        return {"ok": True, "stopped": [pid]}

    monkeypatch.setattr(procs, "_psutil", lambda: SimpleNamespace(
        pids=lambda: list(pids), Process=process, Error=psutil.Error, NoSuchProcess=psutil.NoSuchProcess,
        STATUS_ZOMBIE="zombie"))
    monkeypatch.setattr(procs, "terminate_tree", terminate)
    facet = _facet(tmp_path)
    with facet._db() as db:
        for worker_id, state, pid, recorded_at in (
            ("finished", "completed", 3649, None),
            ("interrupted", "running", 3650, started),
            ("recycled", "failed", 3651, started),
            ("other", "failed", 3652, None),
        ):
            db.execute("INSERT INTO workers(id,parent_id,model,effort,task,state,pid,log_path,created_at,updated_at,"
                       "process_started_at) VALUES(?,'codex','model','','Assignment',?,?,?,?,?,?)",
                       (worker_id, state, pid, str(directory / f"{worker_id}.jsonl"), started, started + 60, recorded_at))
        db.executemany("INSERT INTO workers(id,parent_id,model,effort,task,state,created_at,updated_at)"
                       " VALUES(?,'codex','model','','Later assignment','completed',?,?)",
                       [(f"later-{i}", started + 60, started + 60) for i in range(101)])
    facet = _facet(tmp_path)  # startup reconciliation, with no local Popen handles
    assert calls == []
    found = facet.worker({"action": "reconcile"})["orphans"]
    assert {row["id"]: row["state"] for row in found} == {"finished": "completed"}
    finished = next(row for row in found if row["id"] == "finished")
    assert finished["task"] == "Assignment"
    assert finished["can_continue"] is False
    assert finished["orphan_process"]["last_activity_at"] == pytest.approx(started + 30)
    assert finished["orphan_process"]["age_seconds"] >= 120
    assert {row["id"] for row in facet.overview()["workers"] if row.get("orphan_process")} == {"finished"}
    assert facet.worker({"action": "stop", "worker_id": "finished"})["status"] == 409
    assert facet.worker({"action": "continue", "worker_id": "finished"})["status"] == 409
    stop = {"action": "stop_orphan", "worker_id": "finished"}
    assert facet.worker(stop, "codex")["status"] == 400
    assert facet.worker({**stop, "confirm_process": {"pid": 3649, "started_at": started + 1}}, "codex")["status"] == 409
    stop["confirm_process"] = {"pid": 3649, "started_at": started}
    assert facet.worker(stop, "codex-other")["status"] == 403
    assert calls == []
    stopped = facet.worker(stop, "codex")
    assert stopped["ok"] and stopped["irreversible"] and stopped["undo"] is None
    assert calls == [(3649, started, True)]
    assert facet.worker({"action": "reconcile"})["orphans"] == []
    assert facet.worker({"action": "stop_orphan", "worker_id": "interrupted",
                         "confirm_process": {"pid": 3650, "started_at": started}}, "codex")["status"] == 409
    assert facet.worker({"action": "stop", "worker_id": "interrupted"}, "codex")["ok"]
    assert calls == [(3649, started, True), (3650, started, True)]
    with facet._db() as db:
        assert db.execute("SELECT state FROM workers WHERE id='finished'").fetchone()[0] == "completed"
        assert db.execute("SELECT state FROM workers WHERE id='interrupted'").fetchone()[0] == "stopping"


def test_restart_adopts_matching_workers_and_keeps_unverified_pids_without_controls(tmp_path, monkeypatch):
    import psutil

    from hoard_link.hub import procs

    directory = tmp_path / "agora-console" / "workers"
    directory.mkdir(parents=True)
    started = time.time() - 60
    live = {
        101: (started, ["python.exe", "faustus_run.py", "-p", "private assignment", "--session", "native"]),
        102: (started + 10, ["codex.exe"]),
        103: (started, ["python.exe", "faustus_run.py", "-p", "different text", "--session", "other"]),
        104: (started, ["codex.exe", "exec", "--output-last-message", str(directory / "legacy.result.txt")]),
        105: (started, ["codex.exe", "exec", "--output-last-message", str(directory / "unrelated.result.txt")]),
        106: (started, ["codex.exe"]),
        107: (started, ["codex.exe"]),
    }
    signalled = []

    def process(pid):
        if pid not in live:
            raise psutil.NoSuchProcess(pid)
        return SimpleNamespace(pid=pid, create_time=lambda: live[pid][0], cmdline=lambda: live[pid][1],
                               status=lambda: "sleeping", is_running=lambda: pid in live,
                               wait=lambda **_: None, terminate=lambda: signalled.append(pid))

    monkeypatch.setattr(procs, "_psutil", lambda: SimpleNamespace(
        pids=lambda: list(live), Process=process, STATUS_ZOMBIE="zombie", NoSuchProcess=psutil.NoSuchProcess,
        Error=psutil.Error, AccessDenied=psutil.AccessDenied, TimeoutExpired=psutil.TimeoutExpired))
    saved = json.dumps(["python.exe", "faustus_run.py", "-p", "", "--session", "native"])
    original = _facet(tmp_path)
    for worker_id, provider, state, outcome, pid, recorded, command in (
        ("native", "faustus", "running", "unverified", 101, started, saved),
        ("recycled", "codex", "running", "unverified", 102, started, ""),
        ("wrong-command", "faustus", "running", "unverified", 103, started, saved),
        ("legacy", "codex", "unknown", "hub_restart", 104, None, ""),
        ("legacy-without-match", "codex", "running", "unverified", 105, None, ""),
        ("stopping", "codex", "unknown", "hub_restart_stopping", 106, started, ""),
        ("paused", "codex", "paused", "unverified", 107, started, ""),
    ):
        with original._db() as db:
            db.execute("INSERT INTO workers(id,parent_id,model,effort,task,state,outcome,pid,log_path,created_at,"
                       "updated_at,process_started_at,launch_command) VALUES(?,?,'model','','assignment',?,?,?,?,?,?,?,?)",
                       (worker_id, provider, state, outcome, pid, str(directory / f"{worker_id}.jsonl"),
                        started, started + 30, recorded, command))
    log = directory / "legacy.jsonl"
    log.write_text(json.dumps({"type": "thread.started", "thread_id": "session", "cwd": str(tmp_path)}),
                   encoding="utf-8")
    result = directory / "legacy.result.txt"
    result.write_text("Verified result", encoding="utf-8")

    facet = _facet(tmp_path)
    assert signalled == []
    rows = {row["id"]: row for row in facet._worker_rows()}
    assert {worker_id: rows[worker_id]["state"] for worker_id in facet._processes} == {
        "native": "running", "legacy": "running", "stopping": "stopping", "paused": "paused"}
    assert rows["legacy"]["session_id"] == "session"
    assert rows["legacy"]["workspace"] == str(tmp_path)
    with facet._db() as db:
        assert db.execute("SELECT process_started_at FROM workers WHERE id='legacy'").fetchone()[0] == started
    report = facet.worker({"action": "reconcile"})
    assert not report["orphans"]
    assert {row["id"]: row["restart_issue"] for row in report["unverified"]} == {
        "recycled": "pid_reused", "legacy-without-match": "legacy_identity_unverified",
        "wrong-command": "command_mismatch",
    }
    for row in report["unverified"]:
        assert row["state"] == "unknown" and not row["can_continue"]
        assert set(row["detail_i18n"]) == {"es", "en"}
        assert "private assignment" not in str(row)
        for action in ("stop", "continue", "replace"):
            refusal = facet.worker({"action": action, "worker_id": row["id"]})
            assert refusal["status"] == 409 and refusal["code"] == row["restart_issue"]
    for action in ("continue", "replace"):
        assert facet.worker({"action": action, "worker_id": "legacy"})["status"] == 409
    assert signalled == []

    # The adopted worker uses the normal delivery monitor, even on platforms
    # that cannot supply the exit code of a process spawned by the old Hub.
    monkeypatch.setattr(facet, "_verify_worker_delivery", lambda row: {"issues": []})
    facet._monitor_worker("legacy", facet._processes["legacy"], result)
    worker = next(row for row in facet._worker_rows() if row["id"] == "legacy")
    assert worker["state"] == "completed" and worker["outcome"] == "submitted"
    assert worker["process_exit_code"] is None
    assert worker["result"] == "Verified result"
    assert "legacy" not in facet._processes

    facet.close()
    facet._monitor_worker("native", facet._processes["native"], directory / "native.result.txt")
    with facet._db() as db:
        assert db.execute("SELECT state FROM workers WHERE id='native'").fetchone()[0] == "running"
    assert signalled == []


def test_capacity_reporter_starts_with_this_hub_configuration(tmp_path, monkeypatch):
    calls = []
    stopped = []
    monkeypatch.setattr("hoard_link.hub.agora_capacity.start_codex_capacity_reporter",
                        lambda **kwargs: calls.append(kwargs))
    monkeypatch.setattr("hoard_link.hub.agora_capacity.stop_codex_capacity_reporter",
                        lambda: stopped.append(True))
    monkeypatch.setattr("hoard_link.hub.agora_capacity_accounts.start_account_capacity_reporter", lambda **_: None)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("HOARD_AGORA_QUOTA_POLLING", "1")
    monkeypatch.setenv("HOARD_HUB_URL", "http://127.0.0.1:8810")

    facet = _facet(tmp_path)
    facet.start()

    assert calls == [{
        "interval_seconds": 90,
        "reporter_kwargs": {
            "repo_root": Path(__file__).resolve().parents[1],
            "env": {
                "HOARD_HUB_URL": "http://127.0.0.1:62841",
                "HOARD_HUB_DATA_DIR": str(tmp_path),
                "HOARD_HUB_TOKEN_FILE": str(tmp_path / "mcp-token"),
            },
        },
    }]
    assert os.environ["HOARD_HUB_URL"] == "http://127.0.0.1:8810"

    facet.close()
    assert stopped == [True]


def _mock_faustus_controller(tmp_path, monkeypatch, *, active=False, session_id="controller-owned-session"):
    controller_dir = tmp_path / "faustus-agora"
    controller_dir.mkdir(exist_ok=True)
    (controller_dir / "faustus_agora.py").write_text("# controller stub", encoding="utf-8")
    (controller_dir / "run.lock").touch(exist_ok=True)
    monkeypatch.setenv("FAUSTUS_AGORA_DIR", str(controller_dir))
    snapshot = {"session": session_id, "local_turn_active": active}
    (controller_dir / "state.json").write_text(json.dumps(snapshot), encoding="utf-8")
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.run", lambda *args, **kwargs:
                        SimpleNamespace(returncode=0, stdout=json.dumps(snapshot)))


def test_facet_order_routes_console_before_legacy_agora():
    assert FACET_MODULES.index("agora_console") < FACET_MODULES.index("agora")


def test_overview_uses_canonical_thread_and_persisted_preferences(tmp_path):
    facet = _facet(tmp_path)
    saved = facet.set_preferences({"leader_id": "codex", "model": "codex-model-from-cli"})
    assert saved["ok"] and saved["verified"] and saved["applies_to"] == "next_console_leader_turn_and_child_worker_default"

    response = facet.get(_request("GET", "/api/agora/console/overview"))

    assert response["thread_id"] == THREAD_ID
    assert response["leaders"][0]["model"] == "codex-model-from-cli"
    assert response["leaders"][0]["effort"] == "low"
    assert response["leaders"][2]["state"] == "unavailable"
    assert response["quota_pools"][0]["pools"][0]["pool_id"] == "team"
    assert response["messages"]["thread"]["id"] == THREAD_ID


def test_overview_exposes_declarations_without_replacing_verified_settings(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    declared = {"declared_model": "external-model", "declared_effort": "high",
                "declared_at": "2026-11-14T01:00:00+00:00"}
    monkeypatch.setattr(facet.hub.agora, "agents", lambda: {"agents": [
        {"id": "claude", **declared}, {"id": "codex-child", **declared}]})
    monkeypatch.setattr(facet, "_worker_rows", lambda: [
        {"id": "child", "agent_id": "codex-child", "model": "verified-model", "effort": "low"}])
    response = facet.overview()
    leader = next(row for row in response["leaders"] if row["id"] == "claude")
    assert {key: leader[key] for key in declared} == declared
    worker = response["workers"][0]
    assert {key: worker[key] for key in declared} == declared
    assert worker["model"] == "verified-model" and worker["effort"] == "low"
    assert all({key: row[key] for key in declared} == declared for row in response["agents"])


def test_message_posts_attributed_canonical_message_and_queues_real_provider_turn(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    facet.set_preferences({"leader_id": "codex", "model": "codex-model-from-cli"})
    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda _: "codex-test.exe")
    monkeypatch.setattr(facet, "_ensure_leader_drain", lambda _: None)

    response = facet.post(_request("POST", "/api/agora/console/message", {
        "body": "Review this candidate when your next turn starts.", "recipients": ["codex", "faustus"],
        "actor": "codex-investiga"
    }))

    assert response["ok"]
    assert response["thread_id"] == THREAD_ID and response["message_id"] == 902
    assert response["author"] == "person"
    assert response["dispatch"][0]["status"] == "queued"
    assert "independent Codex console session" in response["dispatch"][0]["detail"]
    assert response["dispatch"][0]["legacy_mention"]["status"] == "queued"
    assert response["dispatch"][1]["status"] == "queued"
    assert facet.hub.agora.posts == [{"agent": "person", "_person": True, "thread_id": THREAD_ID,
                                     "body": "Review this candidate when your next turn starts.",
                                     "kind": "comment", "mentions": ["codex-investiga"]}]
    with facet._db() as db:
        turn = db.execute("SELECT state,model,effort,prompt FROM leader_turns").fetchone()
    assert turn["state"] == "queued" and turn["model"] == "codex-model-from-cli" and turn["effort"] == "low"
    assert "Recent canonical thread 32" in turn["prompt"]


def test_http_and_mcp_share_write_handlers_and_auth_boundary(tmp_path):
    facet = _facet(tmp_path)
    denied = facet.post(_request("POST", "/api/agora/console/preferences", {}, caller=None))
    assert denied["status"] == 401

    tools = {tool["name"]: tool for tool in facet.tools()}
    assert {"hub_agora_console_overview", "hub_agora_console_message", "hub_agora_console_preferences",
            "hub_agora_console_worker"} <= set(tools)
    assert tools["hub_agora_console_overview"]["annotations"]["readOnlyHint"] is True
    assert tools["hub_agora_console_message"]["annotations"]["readOnlyHint"] is False
    overview = facet.handlers()["hub_agora_console_overview"]({})
    codex = next(row for row in overview["leaders"] if row["id"] == "codex")
    assert {"state_source", "agent_last_seen", "agent_heartbeat_fresh"} <= codex.keys()
    result = facet.handlers()["hub_agora_console_preferences"]({
        "leader_id": "codex", "model": "codex-model-from-cli", "effort": "low", "actor": "cursor-agora"})
    assert result["ok"] and result["verified"]
    assert facet._preferences()["codex"]["updated_by"] == "cursor-agora"


def test_worker_unavailable_is_recorded_without_fabricating_a_reply(tmp_path):
    facet = _facet(tmp_path)

    response = facet.worker({"leader_id": "claude", "model": "unknown", "effort": "high",
                             "task": "Summarize the open review thread."})

    assert response["ok"]
    assert response["worker"]["state"] == "unavailable"
    assert response["worker"]["result"] == ""
    assert "no catalog" in response["worker"]["detail"]
    assert response["worker"]["agent_id"].startswith("claude-worker-")
    assert facet.overview()["workers"][0]["id"] == response["worker"]["id"]


def test_worker_prompt_and_receipt_use_a_distinct_child_identity(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    facet.set_preferences({"leader_id": "codex", "model": "codex-model-from-cli", "effort": "low"})
    monkeypatch.setattr(facet, "_codex_executable", lambda: "codex-test.exe")
    commands = []
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.Popen", lambda command, **kwargs: (
        commands.append((command, kwargs)) or SimpleNamespace(pid=1234)))

    class DeferredThread:
        def __init__(self, *args, **kwargs):
            self.args, self.kwargs = args, kwargs
        def start(self):
            pass
    monkeypatch.setattr("hoard_link.hub.agora_console.threading.Thread", DeferredThread)

    response = facet.worker({"leader_id": "codex", "model": "codex-model-from-cli", "effort": "low",
                             "task": "Inspect one isolated candidate."})

    worker = response["worker"]
    command = commands[0][0]
    prompt = command[-1]
    assert worker["agent_id"] == f"codex-worker-{worker['id'][:8]}"
    assert worker["parent_id"] == "codex"
    assert f"--as {worker['agent_id']} hb" in prompt
    assert "create or claim an Agora task" in prompt
    assert "CRITERIOS.md" in prompt and "MEMORY.md" in prompt
    assert commands[0][1]["cwd"] == str(Path(__file__).resolve().parents[1])


def test_unrecorded_persistent_worker_is_stopped(tmp_path):
    facet = _facet(tmp_path)
    stopped = []
    process = SimpleNamespace(job_name="fixture", terminate=lambda: stopped.append(True))
    with pytest.raises(ValueError, match="receipt failed"):
        with facet._record_worker_launch("worker", process):
            raise ValueError("receipt failed")
    assert stopped == [True]
    assert "worker" not in facet._processes


def test_service_worker_uses_task_worktree_and_recovers_ambiguous_start(tmp_path, monkeypatch):
    from hoard_link.hub.worker_service import adapter

    facet = _facet(tmp_path)
    directories = {name: tmp_path / name for name in ("worktree", "inbox", "output")}
    for directory in directories.values():
        directory.mkdir()
    workspace = directories["worktree"]
    operations = []
    start_input = {}
    channel_ready = False
    resume = False

    class Client:
        def request(self, action, identity, *, request_id=None):
            operations.append((action, identity.copy()))
            if action == "start":
                with facet._db() as db:
                    row = db.execute("SELECT * FROM workers WHERE state='starting'").fetchone()
                intent = Path(row["log_path"]).with_suffix(".service.json")
                assert json.loads(intent.read_text())["identity"]["input_id"] == request_id
                assert row["agora_task_id"] == 17 and Path(row["launch_cwd"]) == workspace
                if resume:
                    assert identity["worktree_id"] == start_input["worktree_id"]
                    assert identity["job_id"] == start_input["job_id"]
                    assert identity["input_id"] != start_input["input_id"]
                    return {"pid": 492, "running": True}
                start_input.update(identity)
                raise OSError("lost start reply")
            assert identity == {key: start_input[key] for key in ("job_id", "input_id")}
            if not channel_ready:
                raise OSError("pipe offline")
            return {"pid": 491, "running": True, "code": None} if action == "status" else {"stop_requested": True}

    bridge = adapter.HubWorkerService({
        "inbox": str(directories["inbox"]), "providers": {"codex": {}},
        "worktrees": {"slot": {"path": str(workspace), "output": str(directories["output"]),
                               "job_id": "service-job", "agora_task_id": 17, "agora_space": facet.space_id,
                               "providers": ["codex"]}},
    }, Client())
    monkeypatch.setattr(adapter, "configured", lambda: bridge)
    monkeypatch.setattr("hoard_link.hub.agora_console.agora_worker_processes.started_at", lambda pid: None)
    monkeypatch.setattr("hoard_link.hub.agora_console.threading.Thread", lambda **kw: SimpleNamespace(start=lambda: None))

    args = {"leader_id": "codex", "task": "Write a synthetic receipt", "task_id": 17,
            "model": "codex-model-from-cli", "effort": "low"}
    tool = facet.handlers()["hub_agora_console_worker"]
    assert tool({**args, "task_id": 18})["status"] == 409 and not operations
    started = tool(args)
    assert started["ok"] and started["worker"]["state"] == "unknown"
    worker_id = started["worker"]["id"]
    staged = json.loads((directories["inbox"] / (start_input["input_id"] + ".json")).read_text())
    argv = staged["arguments"]
    assert argv[argv.index("--cd") + 1] == "{workspace}" and "--worktree" not in argv
    for action in ("stop", "continue"):
        error = tool({"action": action, "worker_id": worker_id})
        assert error["status"] == 409 and error["code"] == "worker_service_unavailable"
        assert set(error["error_i18n"]) == {"es", "en"}

    facet._processes.clear()
    with facet._db() as db:
        row = db.execute("SELECT * FROM workers WHERE id=?", (worker_id,)).fetchone()
    facet._recover_worker(row)
    channel_ready = True
    process = facet._processes[worker_id]
    assert process.poll() is None and process.pid == 491
    stopped = tool({"action": "stop", "worker_id": worker_id})
    assert stopped["ok"] and stopped["state"] == "stopping"
    assert sum(action == "start" for action, _ in operations) == 1

    (workspace / ".git").write_text("gitdir: ../metadata", encoding="utf-8")
    session_id = "aaaaaaaa-1111-2222-3333-bbbbbbbbbbbb"
    facet._processes.clear()
    with facet._db() as db:
        db.execute("UPDATE workers SET state='completed',verification='{}',session_id=? WHERE id=?",
                   (session_id, worker_id))
    resume = True
    continued = tool({"action": "continue", "worker_id": worker_id})
    assert continued["ok"] and continued["session_id"] == session_id
    assert continued["worker_id"] == worker_id and facet._processes[worker_id].pid == 492


def test_external_worker_registration_requires_real_receipt_and_tracks_lifecycle(tmp_path):
    facet = _facet(tmp_path)
    incomplete = facet.worker({"action": "register", "worker_id": "child-1", "leader_id": "codex"})
    assert not incomplete["ok"] and incomplete["status"] == 400

    registered = facet.worker({"action": "register", "worker_id": "child-1", "parent_id": "codex-console",
                               "leader_id": "codex", "model": "gpt-6-luna", "effort": "low",
                               "task": "Review an isolated candidate", "session_id": "actual-session-17",
                               "model_source": "runner metadata"})
    assert registered["ok"]
    worker = registered["worker"]
    assert worker["state"] == "running" and worker["session_id"] == "actual-session-17"
    assert worker["model_source"] == "runner metadata" and worker["result"] == ""

    heartbeat = facet.worker({"action": "heartbeat", "worker_id": "child-1"})["worker"]
    assert heartbeat["state"] == "running" and heartbeat["session_id"] == "actual-session-17"
    finished = facet.worker({"action": "finish", "worker_id": "child-1", "result": "Review completed."})["worker"]
    assert finished["state"] == "completed" and finished["result"] == "Review completed."


def test_cursor_catalog_is_discovered_from_installed_cli_model_output(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    monkeypatch.setattr(Path, "is_file", lambda path: path.name in {"node.exe", "index.js"})
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout="Available models\nauto - Auto\ngpt-5.6-luna-low - GPT 5.6 Luna Low\nclaude-sonnet-5-high - Claude Sonnet High\ngpt-5.3-codex-fast - GPT Codex Fast\n"))

    provider = facet._cursor_status()

    assert provider["state"] == "available"
    assert provider["current_model"] == "auto" and provider["current_effort"] == "default"
    assert provider["catalog"] == [
        {"id": "auto", "name": "Auto", "efforts": ["default"],
         "default_effort": "default", "effort_in_model_id": False},
        {"id": "gpt-5.6-luna-low", "name": "GPT 5.6 Luna Low", "efforts": ["low"],
         "default_effort": "low", "effort_in_model_id": True},
        {"id": "claude-sonnet-5-high", "name": "Claude Sonnet High", "efforts": ["high"],
         "default_effort": "high", "effort_in_model_id": True},
        {"id": "gpt-5.3-codex-fast", "name": "GPT Codex Fast", "efforts": ["default"],
         "default_effort": "default", "effort_in_model_id": False},
    ]


def test_codex_runner_falls_back_to_the_installed_app_binary(tmp_path, monkeypatch):
    executable = tmp_path / "OpenAI" / "Codex" / "bin" / "installed-version" / "codex.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"installed CLI marker")
    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda _: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    assert AgoraConsoleFacet._codex_executable() == str(executable)


def test_faustus_catalog_selects_local_models_by_sparks_host(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    inventory = tmp_path / "prometheus"
    (inventory / "data").mkdir(parents=True)
    (inventory / "data" / "settings.json").write_text(json.dumps({"nodes": [
        {"name": "Spark 1", "ssh": "Spark-One", "host": "192.0.2.11"},
        {"name": "Spark 4", "ssh": "Spark-Four", "host": "192.0.2.24", "api_host": "192.0.2.14"},
    ]}), encoding="utf-8")
    facet.hub.get = lambda app_id: SimpleNamespace(folder=inventory) if app_id == "prometheus" else None
    facet.hub.placement = Placement(facet.hub)
    assert {"spark-one", "192.0.2.14", "192.0.2.24"} <= facet.hub.placement.spark_hosts()
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "mcp-token").write_text("local-test-token", encoding="utf-8")
    replies = iter([
        (200, {"items": [
            {"endpoint_id": "pc-local", "endpoint_name": "Sparks lookalike", "models": ["pc-model"],
             "url": "http://127.0.0.1:11434/v1/chat/completions", "category": "local"},
            {"endpoint_id": "cloud", "endpoint_name": "Cloud", "models": ["cloud-model"],
             "url": "https://spark-one/v1/chat/completions", "category": "api"},
            {"endpoint_id": "bad-url", "endpoint_name": "Invalid URL", "models": ["invalid"],
             "url": "http://[", "category": "local"},
            {"endpoint_id": "spark-main", "endpoint_name": "Sparks · glm53", "models": ["glm-flash"],
             "url": "http://SPARK-ONE.:8080/v1/chat/completions", "category": "local"},
            {"endpoint_id": "spark-vision", "endpoint_name": "Vision - Spark 4", "models": [],
             "models_extra": ["vision-flash"], "url": "http://192.0.2.14:30001/v1/chat/completions",
             "category": "local"},
        ]}),
        (200, {"levels": ["low", "high"], "default": "high", "source": "verified template"}),
        (200, {"levels": []}),
    ])
    seen = []
    def get(url, token, timeout):
        seen.append((url, token, timeout))
        return next(replies)
    monkeypatch.setattr("hoard_link.hub.contract._get", get)

    provider = facet._faustus_status()

    assert provider["state"] == "available"
    assert [row["id"] for row in provider["catalog"]] == ["spark-main::glm-flash", "spark-vision::vision-flash"]
    assert provider["catalog"][1]["name"] == "Vision - Spark 4: vision-flash"
    assert provider["catalog"][0]["efforts"] == ["low", "high"]
    assert seen[0][0] == "http://127.0.0.1:7000/api/models?background=false"
    assert seen[0][1] == "local-test-token"

    facet._provider_cache["faustus"] = provider
    saved = facet.set_preferences({"leader_id": "faustus", "model": "spark-main::glm-flash", "effort": "low"})
    assert saved["verified"] and saved["applies_to"] == "queued_until_native_session_idle"
    assert "controller is not present" in saved["warning"]
    with facet._db() as db:
        pending = db.execute("SELECT session_id,model,effort,state FROM native_preferences").fetchone()
    assert pending["session_id"] == ""
    assert pending["model"] == "spark-main::glm-flash" and pending["effort"] == "low"
    assert pending["state"] == "pending"


def test_faustus_native_preference_uses_controller_and_api_confirmed_idle_binding(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    sid = "controller-owned-session"
    _mock_faustus_controller(tmp_path, monkeypatch)
    facet._provider_cache["faustus"] = {"state": "available", "detail": "verified catalog", "catalog": [
        {"id": "spark-main::glm-flash", "endpoint_id": "spark-main", "model_id": "glm-flash",
         "efforts": ["low", "high"], "default_effort": "high"}]}
    facet._provider_at = 10**9
    calls = []
    def request(method, path, fields=None):
        calls.append((method, path, fields))
        if path.startswith("/api/projects/resolve/session/"):
            return 200, {"project": {"id": "faustus-project"}}
        if path == f"/api/coordination/{sid}":
            return 200, {"binding": {"session_id": sid, "project_id": "faustus-project",
                                     "actor": "faustus", "active": True}}
        if path == "/api/chat/activity":
            return 200, {"running": [], "unverified": 0}
        if path == "/api/sessions":
            return 200, [{"id": sid, "model": "glm-flash", "endpoint_url": "http://spark-main.test/v1/chat/completions"}]
        if method == "PATCH":
            return 200, {"id": sid, "model": "glm-flash", "reasoning_effort": "low"}
        if sum(call[0] == "GET" for call in calls) == 1:
            return 200, {"session_id": sid, "reasoning_effort": "high", "available_levels": ["low", "high"]}
        return 200, {"session_id": sid, "reasoning_effort": "low", "available_levels": ["low", "high"]}
    monkeypatch.setattr(facet, "_faustus_session_request", request)

    saved = facet.set_preferences({"leader_id": "faustus", "model": "spark-main::glm-flash", "effort": "low"})

    assert saved["verified"] and saved["applies_to"] == "next_native_session_turn" and saved["warning"] is None
    patch = next(call for call in calls if call[0] == "PATCH")
    assert patch[1] == f"/api/session/{sid}"
    assert patch[2] == {"model": "glm-flash", "endpoint_id": "spark-main",
                        "endpoint_url": "http://spark-main.test/v1/chat/completions",
                        "reasoning_effort": "low"}
    with facet._db() as db:
        native = db.execute("SELECT session_id,model,effort,state FROM native_preferences").fetchone()
    assert tuple(native) == (sid, "spark-main::glm-flash", "low", "applied")


def test_faustus_native_preference_waits_when_controller_reports_active_turn(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    session_id = "controller-owned-session"
    _mock_faustus_controller(tmp_path, monkeypatch, active=True)
    facet._provider_cache["faustus"] = {"state": "available", "detail": "verified catalog", "catalog": [
        {"id": "spark-main::glm-flash", "endpoint_id": "spark-main", "model_id": "glm-flash",
         "efforts": ["low", "high"], "default_effort": "high"}]}
    facet._provider_at = 10**9
    calls = []
    def request(method, path, fields=None):
        calls.append((method, path, fields))
        if path.startswith("/api/projects/resolve/session/"):
            return 200, {"project": {"id": "faustus-project"}}
        if path == f"/api/coordination/{session_id}":
            return 200, {"binding": {"session_id": session_id, "project_id": "faustus-project",
                                     "actor": "faustus", "active": True}}
        if path == "/api/chat/activity":
            return 200, {"running": [session_id], "unverified": 0}
        raise AssertionError((method, path))
    monkeypatch.setattr(facet, "_faustus_session_request", request)

    saved = facet.set_preferences({"leader_id": "faustus", "model": "spark-main::glm-flash", "effort": "low"})

    assert saved["applies_to"] == "queued_until_native_session_idle"
    assert "observed working" in saved["warning"]
    assert [call[1] for call in calls] == [f"/api/projects/resolve/session/{session_id}",
                                               f"/api/coordination/{session_id}", "/api/chat/activity"]
    with facet._db() as db:
        native = db.execute("SELECT session_id,state FROM native_preferences").fetchone()
    assert tuple(native) == (session_id, "pending")

    _mock_faustus_controller(tmp_path, monkeypatch, active=False)
    def idle_request(method, path, fields=None):
        calls.append((method, path, fields))
        if path.startswith("/api/projects/resolve/session/"):
            return 200, {"project": {"id": "faustus-project"}}
        if path == f"/api/coordination/{session_id}":
            return 200, {"binding": {"session_id": session_id, "project_id": "faustus-project",
                                     "actor": "faustus", "active": True}}
        if path == "/api/chat/activity":
            return 200, {"running": [], "unverified": 0}
        if path == "/api/sessions":
            return 200, [{"id": session_id, "model": "glm-flash", "endpoint_url": "http://spark-main.test/v1/chat/completions"}]
        if method == "PATCH":
            return 200, {"id": session_id, "model": "glm-flash", "reasoning_effort": "low"}
        level = "high" if sum(call[0] == "GET" and "/reasoning-effort" in call[1] for call in calls) == 1 else "low"
        return 200, {"session_id": session_id, "reasoning_effort": level,
                     "available_levels": ["low", "high"]}
    monkeypatch.setattr(facet, "_faustus_session_request", idle_request)
    overview = facet.overview()
    assert overview["ok"]
    assert any(call[0] == "PATCH" for call in calls)
    with facet._db() as db:
        native = db.execute("SELECT state FROM native_preferences").fetchone()
    assert native["state"] == "applied"


def test_faustus_preference_rotates_only_to_verified_native_controller_session(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    old_sid, new_sid = "old-native-session", "rotated-native-session"
    _mock_faustus_controller(tmp_path, monkeypatch, session_id=old_sid)
    facet._provider_cache["faustus"] = {"state": "available", "detail": "verified catalog", "catalog": [
        {"id": "spark-main::glm-flash", "endpoint_id": "spark-main", "model_id": "glm-flash",
         "efforts": ["low", "high"], "default_effort": "high"}]}
    facet._provider_at = 10**9
    current = {"sid": old_sid, "model": "glm-flash", "effort": "low"}
    patches = []

    def request(method, path, fields=None):
        sid = current["sid"]
        if path.startswith("/api/projects/resolve/session/"):
            return 200, {"project": {"id": "faustus-project", "workspace": str(tmp_path / "workspace")}}
        if path == f"/api/coordination/{sid}":
            return 200, {"binding": {"session_id": sid, "project_id": "faustus-project",
                                     "actor": "faustus", "active": True}}
        if path == "/api/chat/activity":
            return 200, {"running": [], "unverified": 0}
        if path == "/api/sessions":
            return 200, [{"id": sid, "model": current["model"], "endpoint_url": "http://spark-main.test/v1/chat/completions"}]
        if path == f"/api/session/{sid}/reasoning-effort":
            return 200, {"session_id": sid, "reasoning_effort": current["effort"],
                         "available_levels": ["low", "high"]}
        if method == "PATCH" and path == f"/api/session/{sid}":
            patches.append((sid, fields))
            current["model"] = fields["model"]
            current["effort"] = fields["reasoning_effort"]
            return 200, {"id": sid, **fields}
        raise AssertionError((method, path))

    monkeypatch.setattr(facet, "_faustus_session_request", request)
    saved = facet.set_preferences({"leader_id": "faustus", "model": "spark-main::glm-flash", "effort": "low"})
    assert saved["applies_to"] == "next_native_session_turn"
    assert patches == [(old_sid, {"model": "glm-flash", "endpoint_id": "spark-main",
                                  "endpoint_url": "http://spark-main.test/v1/chat/completions",
                                  "reasoning_effort": "low"})]

    current.update(sid=new_sid, model="old-model", effort="high")
    _mock_faustus_controller(tmp_path, monkeypatch, active=True, session_id=new_sid)
    result = facet._apply_pending_faustus_preference()

    assert result["state"] == "pending" and result["session_id"] == new_sid
    assert len(patches) == 1
    with facet._db() as db:
        pending = db.execute("SELECT session_id,state FROM native_preferences WHERE leader_id='faustus'").fetchone()
    assert tuple(pending) == (new_sid, "pending")

    _mock_faustus_controller(tmp_path, monkeypatch, session_id=new_sid)
    result = facet._apply_pending_faustus_preference()
    assert result["state"] == "applied" and result["session_id"] == new_sid
    assert [sid for sid, _ in patches] == [old_sid, new_sid]
    overview = facet.overview()
    faustus = next(row for row in overview["leaders"] if row["id"] == "faustus")
    assert faustus["current_model"] == "glm-flash" and faustus["current_effort"] == "low"
    assert faustus["native_session"]["session_id"] == new_sid


def test_faustus_native_preference_rejects_foreign_coordination_binding(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    _mock_faustus_controller(tmp_path, monkeypatch)
    facet._provider_cache["faustus"] = {"state": "available", "catalog": [
        {"id": "spark-main::glm-flash", "endpoint_id": "spark-main", "model_id": "glm-flash",
         "efforts": ["low", "high"]}]}
    facet._provider_at = 10**9
    def request(method, path, fields=None):
        if path.startswith("/api/projects/resolve/session/"):
            return 200, {"project": {"id": "faustus-project"}}
        if path == "/api/coordination/controller-owned-session":
            return 200, {"binding": {"session_id": "controller-owned-session", "project_id": "faustus-project",
                                     "actor": "codex-investiga", "active": True}}
        raise AssertionError("an unverified binding must prevent any further session API request")
    monkeypatch.setattr(facet, "_faustus_session_request", request)

    saved = facet.set_preferences({"leader_id": "faustus", "model": "spark-main::glm-flash", "effort": "low"})

    assert saved["applies_to"] == "queued_until_native_session_idle"
    assert "actor/project binding" in saved["warning"]
    with facet._db() as db:
        native = db.execute("SELECT state FROM native_preferences").fetchone()
    assert native["state"] == "pending"


def test_faustus_controller_status_forces_utf8_decode_and_reports_verified_binding(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    controller_dir = tmp_path / "faustus-agora"
    controller_dir.mkdir()
    (controller_dir / "faustus_agora.py").write_text("# controller stub", encoding="utf-8")
    monkeypatch.setenv("FAUSTUS_AGORA_DIR", str(controller_dir))
    snapshot = {"session": "controller-owned-session", "local_turn_active": False, "note": "Faustus\u0081"}
    run_calls = []
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.run", lambda *args, **kwargs: (
        run_calls.append(kwargs) or SimpleNamespace(returncode=0, stdout=json.dumps(snapshot, ensure_ascii=False))))

    def request(method, path, fields=None):
        if path.startswith("/api/projects/resolve/session/"):
            return 200, {"project": {"id": "faustus-project"}}
        if path == "/api/coordination/controller-owned-session":
            return 200, {"binding": {"session_id": "controller-owned-session", "project_id": "faustus-project",
                                     "actor": "faustus", "active": True}}
        if path == "/api/chat/activity":
            return 200, {"running": [], "unverified": 0}
        raise AssertionError((method, path))
    monkeypatch.setattr(facet, "_faustus_session_request", request)

    bound, error = facet._faustus_bound_session()

    assert bound["binding"] == "native" and bound["state"] == "idle"
    assert error == ""
    assert run_calls[0]["encoding"] == "utf-8" and run_calls[0]["errors"] == "replace"


def test_overview_uses_unique_native_model_mapping_and_keeps_null_effort_unknown(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    sid = "controller-owned-session"
    _mock_faustus_controller(tmp_path, monkeypatch, session_id=sid)
    model = {"id": "sparks-main::glm-flash", "model_id": "glm-flash", "endpoint_id": "sparks-main",
             "efforts": ["low", "high"], "default_effort": "high"}
    facet._provider_cache["faustus"] = {"state": "available", "detail": "provider catalog", "catalog": [model]}
    facet._provider_at = 10**9
    facet._agora().agents = lambda: {"agents": [{"id": "faustus", "state": "working"}]}

    def request(method, path, fields=None):
        if path.startswith("/api/projects/resolve/session/"):
            return 200, {"project": {"id": "faustus-project"}}
        if path == f"/api/coordination/{sid}":
            return 200, {"binding": {"session_id": sid, "project_id": "faustus-project",
                                     "actor": "faustus", "active": True}}
        if path == "/api/chat/activity":
            return 200, {"running": [], "unverified": 0}
        if path == "/api/sessions":
            return 200, [{"id": sid, "model": "glm-flash", "reasoning_effort": None}]
        if path == f"/api/session/{sid}/reasoning-effort":
            return 200, {"session_id": sid, "reasoning_effort": None, "available_levels": ["low", "high"]}
        raise AssertionError((method, path))
    monkeypatch.setattr(facet, "_faustus_session_request", request)

    overview = facet.overview()
    faustus = next(row for row in overview["leaders"] if row["id"] == "faustus")

    assert faustus["model"] == model["id"] and faustus["current_model"] == "glm-flash"
    assert faustus["effort"] is None and faustus["current_effort"] is None
    assert faustus["state"] == "available"  # stale Agora working state is not a live native activity check


def test_unverified_native_activity_does_not_claim_faustus_is_working(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    _mock_faustus_controller(tmp_path, monkeypatch)
    def request(method, path, fields=None):
        if path.startswith("/api/projects/resolve/session/"):
            return 200, {"project": {"id": "faustus-project"}}
        if path == "/api/coordination/controller-owned-session":
            return 200, {"binding": {"session_id": "controller-owned-session", "project_id": "faustus-project",
                                     "actor": "faustus", "active": True}}
        if path == "/api/chat/activity":
            return 200, {"running": [], "unverified": 1}
        raise AssertionError((method, path))
    monkeypatch.setattr(facet, "_faustus_session_request", request)

    bound, error = facet._faustus_bound_session()

    assert error == "" and bound["binding"] == "native"
    assert bound["state"] == "unknown"


def test_roster_uses_active_console_turn_as_current_leader_activity(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    now = time.time()
    with facet._db() as db:
        db.execute("INSERT INTO leader_turns(id,leader_id,message_id,prompt,model,effort,state,created_at,updated_at) "
                   "VALUES('active-cursor-turn','cursor','901','Review task','cursor-model','low','working',?,?)",
                   (now, now))
        db.execute("INSERT INTO leader_sessions(leader_id,session_id,state,detail,updated_at) "
                   "VALUES('cursor','cursor-session','working','Provider turn started',?)", (now,))
    providers = {leader_id: {"state": "available", "detail": "provider reachable", "catalog": []}
                 for leader_id in ("codex", "claude", "cursor", "faustus")}
    providers["cursor"] = {"state": "unavailable", "detail": "catalog probe failed", "catalog": []}
    monkeypatch.setattr(facet, "_provider_data", lambda force=False: providers)
    monkeypatch.setattr(facet, "_faustus_current_settings", lambda: {"current_model": None, "current_effort": None,
                                                                         "native_session": None})
    facet._agora().agents = lambda: {"agents": [{"id": "cursor", "state": "idle", "last_seen": now}]}

    cursor = next(row for row in facet.overview()["leaders"] if row["id"] == "cursor")

    assert cursor["state"] == "working" and cursor["state_source"] == "console_turn"
    assert cursor["console_session"]["session_id"] == "cursor-session"
    assert cursor["agent_id"] == "cursor"


def test_roster_uses_only_fresh_agora_working_heartbeats(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    now = time.time()
    providers = {leader_id: {"state": "available", "detail": "provider status", "catalog": []}
                 for leader_id in ("codex", "claude", "cursor", "faustus")}
    providers["claude"] = {"state": "unverified", "detail": "CLI authentication is unverified", "catalog": []}
    monkeypatch.setattr(facet, "_provider_data", lambda force=False: providers)
    monkeypatch.setattr(facet, "_faustus_current_settings", lambda: {"current_model": None, "current_effort": None,
                                                                         "native_session": None})
    facet._agora().agents = lambda: {"agents": [
        {"id": "claude", "state": "working", "doing": "current review", "last_seen": now - 2 * 60 * 60},
        {"id": "cursor", "state": "working", "doing": "old session", "last_seen": now - 3 * 60 * 60 - 1},
        {"id": "codex-investiga", "state": "working", "doing": "unknown timestamp"},
    ]}

    leaders = {row["id"]: row for row in facet.overview()["leaders"]}

    assert leaders["claude"]["state"] == "working"
    assert leaders["claude"]["state_source"] == "agora_heartbeat"
    assert leaders["claude"]["agent_heartbeat_fresh"] is True
    assert leaders["cursor"]["state"] == "available"
    assert leaders["cursor"]["state_source"] == "provider"
    assert leaders["cursor"]["agent_heartbeat_fresh"] is False
    assert leaders["codex"]["state"] == "available"
    assert leaders["codex"]["state_source"] == "provider"


def test_faustus_session_patch_uses_configured_owner_token_and_form_contract(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    monkeypatch.setenv("FAUSTUS_OWNER_API_TOKEN", "configured-owner-token")
    requests = []
    class Response:
        status = 200
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def read(self, limit):
            return b'{"id":"session-1"}'
    class Opener:
        def open(self, request, timeout):
            requests.append((request, timeout))
            return Response()
    monkeypatch.setattr("urllib.request.build_opener", lambda *args: Opener())

    result = facet._faustus_session_request("PATCH", "/api/session/session-1", {
        "model": "glm-flash", "endpoint_id": "spark-main", "endpoint_url": "", "reasoning_effort": "low"})

    assert result == (200, {"id": "session-1"})
    request, timeout = requests[0]
    assert request.full_url == "http://127.0.0.1:7000/api/session/session-1"
    assert request.get_method() == "PATCH" and timeout == 8.0
    assert request.headers["Authorization"] == "Bearer configured-owner-token"
    assert parse_qs(request.data.decode("utf-8"), keep_blank_values=True) == {
        "model": ["glm-flash"], "endpoint_id": ["spark-main"], "endpoint_url": [""],
        "reasoning_effort": ["low"]}


def test_faustus_session_patch_does_not_forward_family_token(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    monkeypatch.delenv("FAUSTUS_OWNER_API_TOKEN", raising=False)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "mcp-token").write_text("family-agent-token", encoding="utf-8")
    requests = []
    class Response:
        status = 200
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def read(self, *args):
            return b'{"session_id":"session-1"}'
    class Opener:
        def open(self, request, timeout):
            requests.append(request)
            return Response()
    monkeypatch.setattr("urllib.request.build_opener", lambda *args: Opener())

    result = facet._faustus_session_request("GET", "/api/session/session-1/reasoning-effort")

    assert result == (200, {"session_id": "session-1"})
    assert "Authorization" not in requests[0].headers


def test_faustus_child_session_creation_uses_native_form_api(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    requests = []
    class Response:
        status = 200
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def read(self, *args):
            return b'{"id":"child-session"}'
    class Opener:
        def open(self, request, timeout):
            requests.append((request, timeout))
            return Response()
    monkeypatch.setattr("urllib.request.build_opener", lambda *args: Opener())

    status, data = facet._faustus_session_request("POST", "/api/session", {
        "name": "Agora worker faustus-worker-a1b2c3d4", "model": "glm-flash",
        "endpoint_id": "spark-main", "project_id": "faustus-project", "skip_validation": "true"})

    request, timeout = requests[0]
    assert (status, data) == (200, {"id": "child-session"})
    assert request.get_method() == "POST" and timeout == 8.0
    assert request.full_url.endswith("/api/session")
    assert parse_qs(request.data.decode("utf-8")) == {
        "name": ["Agora worker faustus-worker-a1b2c3d4"], "model": ["glm-flash"],
        "endpoint_id": ["spark-main"], "project_id": ["faustus-project"], "skip_validation": ["true"]}


@pytest.mark.parametrize(("method", "path", "body"), [
    ("PUT", "/api/coordination/child-session", {"connector_id": "agora", "actor": "faustus-fixture"}),
    ("PATCH", "/api/projects/project", {"workspace": "fixture-workspace"}),
])
def test_faustus_binding_requests_use_owner_scoped_json_api(tmp_path, monkeypatch, method, path, body):
    facet = _facet(tmp_path)
    monkeypatch.setenv("FAUSTUS_OWNER_API_TOKEN", "configured-owner-token")
    requests = []
    class Response:
        status = 200
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def read(self, *args):
            return b'{"binding":{"actor":"faustus-worker-a1b2c3d4"}}'
    class Opener:
        def open(self, request, timeout):
            requests.append((request, timeout))
            return Response()
    monkeypatch.setattr("urllib.request.build_opener", lambda *args: Opener())
    status, _ = facet._faustus_session_request(method, path, body)

    request, timeout = requests[0]
    assert status == 200 and request.full_url.endswith(path)
    assert request.get_method() == method and timeout == 8.0
    assert request.headers["Content-type"] == "application/json"
    assert request.headers["Authorization"] == "Bearer configured-owner-token"
    assert json.loads(request.data.decode("utf-8")) == body


def test_faustus_worker_starts_independent_native_project_session(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    monkeypatch.delenv("FAUSTUS_OWNER_API_TOKEN", raising=False)
    monkeypatch.setenv("FAUSTUS_API_TOKEN", "family-token-must-not-be-forwarded")
    _mock_faustus_controller(tmp_path, monkeypatch)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "faustus_run.py").write_text("# installed runner", encoding="utf-8")
    facet._provider_cache["faustus"] = {"state": "available", "detail": "real Sparks catalog", "catalog": [
        {"id": "spark-main::glm-flash", "model_id": "glm-flash", "endpoint_id": "spark-main",
         "efforts": ["low", "high"], "default_effort": "high"}]}
    calls = []
    def request(method, path, fields=None):
        calls.append((method, path, fields))
        if path.startswith("/api/projects/resolve/session/"):
            return 200, {"project": {"id": "faustus-project", "workspace": str(tmp_path / "workspace")}}
        if path == "/api/coordination/controller-owned-session":
            return 200, {"binding": {"session_id": "controller-owned-session", "project_id": "faustus-project",
                                     "actor": "faustus", "active": True, "connector_id": "agora",
                                     "operations": ["poll", "post"], "resources": [], "repos": [],
                                     "thread_ids": [32]}}
        if path == "/api/coordination/new-child-session":
            if method == "PUT":
                assert fields["actor"].startswith("faustus-worker-")
                return 200, {"binding": {"actor": fields["actor"]}}
            return 200, {"binding": {"session_id": "new-child-session", "project_id": "faustus-project",
                                     "actor": calls[-2][2]["actor"], "active": True}}
        if path == "/api/chat/activity":
            return 200, {"running": [], "unverified": 0}
        if method == "POST" and path == "/api/session":
            return 200, {"id": "new-child-session", "model": "glm-flash"}
        if path == "/api/projects/resolve/session/new-child-session":
            return 200, {"project": {"id": "faustus-project", "workspace": str(tmp_path / "workspace")}}
        if method == "PATCH" and path == "/api/session/new-child-session":
            return 200, {"id": "new-child-session", "model": "glm-flash", "reasoning_effort": "low"}
        if path == "/api/session/new-child-session/reasoning-effort":
            return 200, {"session_id": "new-child-session", "reasoning_effort": "low",
                         "available_levels": ["low", "high"]}
        raise AssertionError((method, path))
    monkeypatch.setattr(facet, "_faustus_session_request", request)
    commands = []
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.Popen", lambda command, **kwargs: (
        commands.append((command, kwargs)) or SimpleNamespace(pid=4321)))

    class DeferredThread:
        def __init__(self, *args, **kwargs):
            self.args, self.kwargs = args, kwargs
        def start(self):
            pass
    monkeypatch.setattr("hoard_link.hub.agora_console.threading.Thread", DeferredThread)

    response = facet.worker({"leader_id": "faustus", "model": "spark-main::glm-flash", "effort": "low",
                             "task": "Inspect this isolated project."})

    worker = response["worker"]
    command, options = commands[0]
    assert worker["state"] == "running" and worker["agent_id"].startswith("faustus-worker-")
    assert worker["session_id"] == "new-child-session" and worker["parent_id"] == "faustus"
    assert command[command.index("--session") + 1] == "new-child-session"
    assert "--no-timeout" in command and "--timeout" not in command
    assert float(command[command.index("--idle-timeout") + 1]) == 3600
    assert command[command.index("--max-legs") + 1] == "0"
    assert "submit TASK_ID" in command[command.index("-p") + 1]
    assert command[command.index("--project-id") + 1] == "faustus-project"
    assert command[command.index("--agent-id") + 1] == worker["agent_id"]
    assert command[command.index("--model") + 1] == "glm-flash"
    assert command[command.index("--effort") + 1] == "low" and "--approve" in command
    assert options["cwd"] == str(tmp_path)
    assert options["env"].get("FAUSTUS_API_TOKEN") is None
    created = next(call for call in calls if call[0] == "POST")
    assert created[2]["project_id"] == "faustus-project" and created[2]["endpoint_id"] == "spark-main"
    patched_paths = [call[1] for call in calls if call[0] == "PATCH"]
    assert patched_paths == ["/api/session/new-child-session"]
    patch = next(call for call in calls if call[0] == "PATCH")
    assert patch[2] == {"reasoning_effort": "low"}
    put = next(call for call in calls if call[0] == "PUT")
    assert put[1] == "/api/coordination/new-child-session"
    assert put[2]["actor"] == worker["agent_id"] and put[2]["actor"] != "faustus"
    assert put[2]["connector_id"] == "agora" and put[2]["thread_ids"] == [32]


def test_faustus_worker_setup_exception_becomes_failed_receipt(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    _mock_faustus_controller(tmp_path, monkeypatch)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "faustus_run.py").write_text("# installed runner", encoding="utf-8")
    facet._provider_cache["faustus"] = {"state": "available", "catalog": [
        {"id": "spark-main::glm-flash", "model_id": "glm-flash", "endpoint_id": "spark-main",
         "efforts": ["low", "high"], "default_effort": "high"}]}
    facet._provider_at = 10**9
    def request(method, path, fields=None):
        if path.startswith("/api/projects/resolve/session/"):
            return 200, {"project": {"id": "faustus-project"}}
        if path == "/api/coordination/controller-owned-session":
            return 200, {"binding": {"session_id": "controller-owned-session", "project_id": "faustus-project",
                                     "actor": "faustus", "active": True}}
        if path == "/api/chat/activity":
            return 200, {"running": [], "unverified": 0}
        if method == "POST" and path == "/api/session":
            raise TypeError("JSON object is None")
        raise AssertionError((method, path))
    monkeypatch.setattr(facet, "_faustus_session_request", request)
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.Popen",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("runner must not start")))

    response = facet.worker({"leader_id": "faustus", "model": "spark-main::glm-flash", "effort": "low",
                             "task": "Create an isolated helper session."}, actor="codex-investiga")

    worker = response["worker"]
    assert response["ok"] and worker["state"] == "failed"
    assert worker["process_exit_code"] is None and worker["outcome"] == "unverified"
    assert "TypeError" in worker["detail"] and "no child runner was launched" in worker["detail"]
    assert worker["session_id"] == ""


@pytest.mark.parametrize(("stopped", "lang", "code", "message"), [
    (True, "es", "faustus_manually_stopped", "Faustus está parado manualmente."),
    (True, "en", "faustus_manually_stopped", "Faustus was stopped manually."),
    (False, "es", "faustus_unreachable", "Faustus está parado (no responde)."),
    (False, "en", "faustus_unreachable", "Faustus is not responding."),
])
def test_faustus_worker_mcp_refuses_unhealthy_service_without_receipt(tmp_path, monkeypatch, stopped, lang, code, message):
    from hoard_link.hub.agora_console import _STARTING_LOCK

    facet = _facet(tmp_path)
    facet.hub.facets = [facet]

    def health():
        assert _STARTING_LOCK.locked()
        return {"reachable": False, "manually_stopped": stopped}

    facet.hub._refresh_faustus = health
    monkeypatch.setattr(facet, "_provider_data", lambda: pytest.fail("read a catalog before checking health"))
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: pytest.fail("attempted to launch a worker"))
    result = call(facet.hub, "hub_agora_console_worker", {
        "leader_id": "faustus", "task": "Synthetic assignment.", "lang": lang, "actor": "codex-fixture",
    })
    assert not result["ok"] and result["status"] == 409 and result["code"] == code
    assert result["error"] == result["error_i18n"][lang] == message
    assert "worker" not in result
    with facet._db() as db:
        assert db.execute("SELECT COUNT(*) FROM workers").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM activity").fetchone()[0] == 0


@pytest.mark.parametrize("drop_at", ["catalog", "session"])
def test_faustus_worker_mcp_loses_service_after_health_check(tmp_path, monkeypatch, drop_at):
    from hoard_link.hub.agora import Agora

    facet = _facet(tmp_path)
    facet.hub.facets = [facet]
    refreshes = []
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "faustus_run.py").touch()
    commands = _capture_popen(monkeypatch)
    monkeypatch.setattr(facet, "_faustus_current_settings", lambda: {})

    def health():
        healthy = not refreshes
        refreshes.append(healthy)
        return {"reachable": healthy, "url": "http://placed.invalid", "body": {"service": "faustus"}}

    def catalog():
        if drop_at == "catalog":
            return {"faustus": {"state": "unverified", "catalog": []}}
        return {"faustus": {"state": "available", "current_model": "fixture", "catalog": [
            {"id": "fixture", "model_id": "fixture", "endpoint_id": "fixture", "efforts": []},
        ]}}

    def request(method, path, fields=None, **kwargs):
        assert drop_at == "session" and (method, path) == ("GET", "/api/model-endpoints")
        return None, {"transport": "connection_failed"}

    facet.hub._refresh_faustus = health
    monkeypatch.setattr(facet, "_provider_data", catalog)
    monkeypatch.setattr(facet, "_faustus_session_request", request)

    with closing(Agora(tmp_path / "agora.db")) as root:
        facet.hub.agora = root
        root.space_create({"agent": "codex-fixture", "id": "estudio", "title": "Studio"})
        created = call(facet.hub, "hub_agora_console_worker", {
            "leader_id": "faustus", "space_id": "estudio", "task": "Synthetic race.",
            "actor": "codex-fixture", "name": "faustus-race",
        })
        assert refreshes == [True, False]
        worker = created["worker"]
        assert worker["state"] == "failed" and "Faustus is not responding" in worker["detail"]
        assert worker["session_id"] == "" and commands == [] and "undo" not in created
        console = facet.for_space("estudio")
        with console._db() as db:
            rows = db.execute("SELECT id,state,pid FROM workers").fetchall()
        assert [tuple(row) for row in rows] == [(worker["id"], "failed", None)]
        assert not root.for_space("estudio").db.one("SELECT 1 FROM agents WHERE id='faustus-race'")


@pytest.mark.parametrize("tools, catalogue, expected, message", [
    (["app_project_update"], [], ["app_project_update"], "does not offer"),
    (["app_project_update"], ["app_project_patch"], ["app_project_update", "app_project_patch"], None),
    (["app_project_update", "app_project_patch"], ["app_project_patch"], ["app_project_update", "app_project_patch"], None),
    (["app_project_patch"], [], [], "does not offer"),
    (["app_project_update", "app_project_patch"], None, ["app_project_update"], "could not be read"),
    (["app_project_get"], ["app_project_patch"], ["app_project_get"], None),
    (["app_project_update", *[f"custom_{i}" for i in range(15)]], ["app_project_patch"], None, "Free a slot"),
    pytest.param(
        ["app_project_update", "app_project_edit_source", *[f"frontend_{i}" for i in range(14)]],
        ["app_project_edit_source", "app_project_patch"], None, "Free a slot", id="full-with-source-edit",
    ),
])
def test_frontend_patch_scope_preserves_explicit_grants(tmp_path, tools, catalogue, expected, message):
    from hoard_link.hub import agora_faustus

    probes = []

    def app_tools(app):
        probes.append(app)
        return {"ok": False} if catalogue is None else {"ok": True, "tools": [{"name": name} for name in catalogue]}

    declared = {"apps": {"vitruvius": tools, "writer": ["wh_document_open"]}}
    before = json.dumps(declared)
    (tmp_path / "src").mkdir()
    (tmp_path / "src/worker_app_scope.py").write_text(
        "_SUPPORTED = {'vitruvius': {'app_project_patch': (set(), set())}}", encoding="utf-8")
    hub = SimpleNamespace(app_tools=app_tools,
                          faustus_runtime=SimpleNamespace(installation=lambda: (tmp_path, None)))
    scope = agora_faustus.file_scope("fixture", declared)
    resolved, warning = agora_faustus.frontend_patch_scope(hub, scope, studio=True)
    assert resolved["apps"].get("vitruvius", []) == (tools if expected is None else expected)
    assert resolved["apps"]["writer"] == declared["apps"]["writer"]
    assert json.dumps(declared) == before
    assert probes == ([] if tools == ["app_project_get"] else ["vitruvius"])
    if message:
        assert message in warning["en"] and "app_project_patch" in warning["es"]
    else:
        assert warning is None


@pytest.mark.parametrize("with_related", [False, True], ids=["primary", "with-related"])
def test_faustus_worker_mcp_order_and_registration(tmp_path, monkeypatch, with_related):
    from hoard_link.hub import agora_console, agora_faustus
    from hoard_link.hub.agora import Agora

    now = time.time()
    clock = SimpleNamespace(time=lambda: now, time_ns=lambda: int(now * 1_000_000_000))
    monkeypatch.setattr(agora_console, "time", clock)
    monkeypatch.setattr(agora_faustus, "time", clock)
    monkeypatch.setattr(agora_console, "codex_observation", lambda: {})
    monkeypatch.setattr(agora_console.agora_worker_processes, "live_pids", lambda: set())
    monkeypatch.setattr(agora_console.agora_worker_processes, "started_at", lambda _pid: now)
    facet = _facet(tmp_path)
    facet.hub.facets = [facet]
    facet.hub._refresh_faustus = lambda: {
        "reachable": True, "url": "http://placed.invalid", "body": {"service": "faustus"},
    }
    facet.hub.call_app = lambda *a, **kw: {"ok": True, "result": {"modules": [{"id": "data", "enabled": True}]}}
    patch = "app_project_patch"
    catalogue_reads = []

    def app_tools(app):
        catalogue_reads.append(app)
        return {"ok": True, "tools": [{"name": patch}] if with_related else []}

    facet.hub.app_tools = app_tools
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "faustus_run.py").write_text("# fixture", encoding="utf-8")
    src = tmp_path / "src"
    src.mkdir()
    catalog = {**facet._provider_cache, "faustus": {"state": "available", "current_model": "fixture", "catalog": [
        {"id": "fixture", "model_id": "fixture", "endpoint_id": "fixture", "efforts": []},
    ]}}
    monkeypatch.setattr(facet, "_provider_data", lambda force=False: catalog)
    monkeypatch.setattr(facet, "_faustus_current_settings", lambda: {})
    monkeypatch.setattr(facet, "leader_states", lambda **kwargs: {"states": {}})
    commands = _capture_popen(monkeypatch)
    bindings = []
    sessions = []
    scopes = []
    service_checks = []
    launch_service = agora_faustus.launch_service
    monkeypatch.setattr(agora_faustus, "launch_service", lambda hub: service_checks.append(hub) or launch_service(hub))

    def request(method, path, body=None, **kwargs):
        if path == "/api/model-endpoints":
            return 200, [{"id": "fixture", "is_enabled": True, "base_url": "http://model.invalid/v1"}]
        if path == "/api/projects":
            return (200, []) if method == "GET" else (200, {"id": "project-fixture"})
        if path == "/api/mcp/servers":
            return 200, [{"id": "agora", "status": "connected"}]
        if path == "/api/session":
            session = f"session-{len(sessions) + 1}"
            sessions.append(session)
            return 200, {"id": session, "model": "fixture"}
        if path == "/api/chat/activity":
            return 200, {"running": [], "runs": {}}
        if path == "/api/sessions":
            return 200, [{"id": session} for session in sessions]
        if path.startswith("/api/coordination/"):
            bindings.append(body)
            return 200, {"binding": {"actor": body["actor"], "project_id": "project-fixture"}}
        pytest.fail(f"unexpected Faustus request {method} {path}")

    def start_pc(*_args, file_scope, **_kwargs):
        scopes.append(file_scope)
        return {"url": "http://worker.invalid", "file_scope": file_scope, "tool_approval_mode": "auto"}

    monkeypatch.setattr(facet, "_faustus_session_request", request)
    monkeypatch.setattr(agora_faustus, "start_pc", start_pc)

    actor = "codex-fixture"
    with closing(Agora(tmp_path / "agora.db", clock=clock.time)) as root:
        facet.hub.agora = root
        root.space_create({"agent": actor, "id": "estudio", "title": "Studio"})
        agora = root.for_space("estudio")
        standalone = agora.task_add({"agent": actor, "title": "Standalone task"})["task"]
        order = agora.order_create({"agent": actor, "title": "Fixture order", "words": "Create one piece."})["order"]
        inputs = []
        for name in ("primary", "related"):
            file = tmp_path / f"{name}.txt"
            file.write_text(name, encoding="utf-8")
            inputs.append(agora.piece_add({"agent": actor, "order_id": order["id"], "title": name,
                                           "kind": "text", "path": str(file)})["piece"]["id"])
        jobs = agora.plan_set({"agent": actor, "order_id": order["id"], "jobs": [
            {"key": "piece", "title": "Create piece", "inputs": [inputs[0]]},
            {"key": "related", "title": "Check piece", "inputs": [inputs[1]]},
            {"key": "unlisted", "title": "Prepare next piece"},
        ]})["keys"]
        task_id = jobs["piece"]
        task = agora._task_row(task_id)
        related = agora._task_row(jobs["related"])

        def tool(action, **args):
            return call(facet.hub, "hub_agora_console_worker",
                        {"action": action, "space_id": "estudio", "actor": actor, **args})

        options = {"leader_id": "faustus", "task": "Synthetic production assignment."}
        update = "app_project_update"
        source_edit = "app_project_edit_source"
        tool_count = 8 if with_related else 9
        frontend = [update, "app_project_undo", source_edit, "app_project_archive",
                    "app_project_create", "app_project_get", "app_project_preview",
                    *[f"fixture_tool_{i}" for i in range(tool_count)]]
        app_scope = {"apps": {"nightingale": ["data_ingest"], "writer": ["wh_document_new"], "vitruvius": frontend}}
        supported = {app: {name: (set(), set()) for name in tools} for app, tools in app_scope["apps"].items()}
        supported["vitruvius"][patch] = (set(), set())
        (src / "worker_app_scope.py").write_text(f"_SUPPORTED = {supported!r}\n", encoding="utf-8")
        rejected = tool("create", **options, task_id=standalone["id"], file_scope=app_scope)
        assert not rejected["ok"] and rejected["code"] == "worker_order_job_required"
        assert "hub_agora_plan_set" in rejected["error_i18n"]["es"]
        assert commands == scopes == bindings == catalogue_reads == []
        console = facet.for_space("estudio")
        assert console._worker_rows() == []

        if with_related:
            def other_job(view):
                new_order = view.order_create({"agent": actor, "title": "Other order"})["order"]
                return view.plan_set({"agent": actor, "order_id": new_order["id"], "jobs": [
                    {"key": "other", "title": "Other job"},
                ]})["keys"]["other"]

            root.space_create({"agent": actor, "id": "other-studio", "title": "Other studio"})
            other_space = root.for_space("other-studio")
            invalid = [
                ([other_job(agora)], "related_task_outside_order"),
                ([other_job(other_space)], "related_task_outside_order"),
                ([999_999], "related_task_outside_order"),
                ([2**63], "related_task_outside_order"),
                ([str(related["id"])], "invalid_related_task_ids"),
                ([True], "invalid_related_task_ids"),
                ([1.5], "invalid_related_task_ids"),
                ([0], "invalid_related_task_ids"),
                ([related["id"]] * 9, "invalid_related_task_ids"),
                (None, "invalid_related_task_ids"),
            ]
            prior_checks = len(service_checks)
            for ids, code in invalid:
                reply = tool("create", **options, task_id=task_id, related_task_ids=ids, lang="es")
                assert reply["status"] == 400 and reply["code"] == code
                assert reply["error"] == reply["error_i18n"]["es"]
            for primary in (None, standalone["id"]):
                reply = tool("create", **options, task_id=primary, related_task_ids=[related["id"]])
                assert reply["status"] == 400 and reply["code"] == "related_task_order_required"
            assert len(service_checks) == prior_checks
            assert commands == sessions == scopes == bindings == console._worker_rows() == []

        warning = tool("create", **options, task_id=standalone["id"], lang="en")
        assert warning["ok"] and warning["worker"]["state"] == "running"
        assert warning["warning"] == warning["warning_i18n"]["en"]
        assert "cannot register pieces" in warning["warning"]
        assert scopes[0]["production"]["order_id"] is None
        registered_agent = warning["worker"]["agent_id"]
        now += 1
        agora.heartbeat({"agent": registered_agent})

        related_args = {"related_task_ids": [related["id"]]} if with_related else {}
        declared_scope = {**app_scope, "read_budget": 0 if with_related else 7}
        created = tool("create", **options, **related_args, task_id=task_id, file_scope=declared_scope, lang="es")
        worker = created["worker"]
        assert created["ok"] and worker["state"] == "running" and created["undo"]
        expected_apps = app_scope["apps"]
        if with_related:
            assert "warning" not in created
            expected_apps = {**expected_apps, "vitruvius": [*frontend, patch]}
        else:
            assert created["warning"] == created["warning_i18n"]["es"]
            assert "no ofrece app_project_patch" in created["warning"]
            assert "does not offer app_project_patch" in created["warning_i18n"]["en"]
        assert catalogue_reads == ["vitruvius"]
        assert scopes[1]["production"] == {
            "space_id": "estudio", "order_id": order["id"], "task_id": task_id, "agent": worker["agent_id"],
        }
        assert "vitruvius_receipt_agent" not in scopes[1]
        assert scopes[1]["apps"] == expected_apps
        assert len(scopes[1]["apps"]["vitruvius"]) == 16
        assert frontend[2] == source_edit and patch not in frontend
        assert [Path(path).read_text(encoding="utf-8") for path in scopes[1]["read_files"]] == ["primary"]
        expected_threads = [console.thread_id, task["thread_id"]]
        if with_related:
            expected_threads.append(related["thread_id"])
            assert worker["related_task_ids"] == [related["id"]]
            assert scopes[1]["read_budget"] == 0
        assert bindings[1]["actor"] == worker["agent_id"] and bindings[1]["thread_ids"] == expected_threads
        assert bindings[1]["repos"] == bindings[1]["resources"] == []
        assert len(commands) == 2
        assert f"thread_id={task['thread_id']}, body=your report" in commands[1][0][commands[1][0].index("-p") + 1]
        root.heartbeat({"agent": worker["agent_id"]})
        with console._db() as db:
            db.execute("UPDATE workers SET state='failed',process_exit_code=3 WHERE id=?", (worker["id"],))
        now += agora_faustus.REGISTRATION_TIMEOUT_S - 1
        assert tool("reconcile")["not_started"] == []
        now += 1
        ticks = iter((False, True))
        monkeypatch.setattr(facet, "_recovery_stop", SimpleNamespace(wait=lambda _: next(ticks)))
        facet._watch_worker_registrations()
        thread = agora.thread_recent({"thread_id": task["thread_id"]})["messages"]
        assert any("No arrancó" in entry["body"] for entry in thread)
        missing = tool("reconcile")["not_started"]
        assert [item["id"] for item in missing] == [worker["id"]]
        assert "código 3" in missing[0]["startup"]["detail_i18n"]["es"]
        assert "code 3" in missing[0]["startup"]["detail_i18n"]["en"]
        overview = call(facet.hub, "hub_agora_console_overview", {"space_id": "estudio"})
        assert overview["ok"], overview
        assert next(item for item in overview["workers"] if item["id"] == worker["id"])["startup"] == missing[0]["startup"]
        assert [item["id"] for item in tool("reconcile")["not_started"]] == [worker["id"]]
        thread = agora.thread_recent({"thread_id": task["thread_id"]})["messages"]
        notices = [entry for entry in thread if "No arrancó" in entry["body"]]
        assert len(notices) == 1 and notices[0]["author"] == "agora-console"
        assert worker["agent_id"] in notices[0]["body"] and actor in notices[0]["mentions"]
        assert agora._task_row(task_id)["owner"] is None
        if with_related:
            console._processes.pop(worker["id"], None)
            continued = tool("continue", worker_id=worker["id"])
            assert continued["ok"], continued
            resumed = next(item for item in console._worker_rows() if item["id"] == worker["id"])
            assert resumed["related_task_ids"] == worker["related_task_ids"]
            assert resumed["session_id"] == worker["session_id"]
            assert len(bindings) == 2 and bindings[1]["thread_ids"] == expected_threads

            agora.task_claim({"agent": worker["agent_id"], "task_id": related["id"]})
            agora.task_claim({"agent": worker["agent_id"], "task_id": jobs["unlisted"]})
            console._processes.pop(worker["id"], None)
            with console._db() as db:
                db.execute("UPDATE workers SET state='failed',session_id='' WHERE id=?", (worker["id"],))
            assert tool("continue", worker_id=worker["id"])["code"] == "worker_session_unavailable"
            replace = {"action": "replace", "space_id": "estudio", "actor": worker["agent_id"],
                       "worker_id": worker["id"]}
            outside = call(facet.hub, "hub_agora_console_worker", {**replace, "task_id": jobs["unlisted"]})
            assert outside["code"] == "replacement_task_outside_scope"
            replacement = call(facet.hub, "hub_agora_console_worker", {**replace, "task_id": related["id"]})
            assert replacement["ok"] and replacement["handover"]["task_id"] == related["id"]
            new_worker = next(item for item in console._worker_rows() if item["id"] == replacement["worker_id"])
            assert new_worker["related_task_ids"] == [related["id"]] and new_worker["task_id"] == task_id
            assert bindings[-1]["thread_ids"] == expected_threads and bindings[-1]["actor"] == new_worker["agent_id"]
            assert scopes[-1]["production"]["task_id"] == task_id and scopes[-1]["apps"] == expected_apps
            assert scopes[-1]["read_budget"] == 0
            assert scopes[-1]["read_files"] == scopes[1]["read_files"]
            assert "vitruvius_receipt_agent" not in scopes[-1]
        else:
            monkeypatch.setattr(facet, "_recovery_stop", threading.Event())
            original = worker["agent_id"]
            agora.task_claim({"agent": original, "task_id": task_id})
            for overrides in ({}, {"file_scope": {"write_paths": [str(tmp_path / "output")]}}):
                console._processes.pop(worker["id"], None)
                with console._db() as db:
                    db.execute("UPDATE workers SET state='failed',session_id='' WHERE id=?", (worker["id"],))
                assert tool("continue", worker_id=worker["id"])["code"] == "worker_session_unavailable"
                reply = tool("replace", actor=worker["agent_id"], task_id=task_id, worker_id=worker["id"], **overrides)
                assert reply["ok"], reply
                relief = next(item for item in console._worker_rows() if item["id"] == reply["worker_id"])
                assert scopes[-1]["apps"] == app_scope["apps"]
                assert scopes[-1]["production"] == {**scopes[1]["production"], "agent": relief["agent_id"]}
                assert scopes[-1]["vitruvius_receipt_agent"] == original
                if overrides:
                    assert "read_budget" not in scopes[-1]
                else:
                    assert scopes[-1]["read_budget"] == 7
                assert scopes[-1]["read_files"] == scopes[1]["read_files"]
                assert scopes[-1]["workspace"] != worker["workspace"]
                assert scopes[-1]["write_paths"] == overrides.get("file_scope", {}).get("write_paths", [])
                assert "vitruvius_receipt_agent" not in relief["file_scope"]
                command = commands[-1][0]
                assert "vitruvius_receipt_agent" not in command[command.index("-p") + 1]

                agora.heartbeat({"agent": relief["agent_id"]})
                console._replacement_handoff(worker["id"])
                assert agora._task_row(task_id)["owner"] == relief["agent_id"]
                worker = relief


def test_claude_auth_status_is_live_sanitized_and_does_not_invent_catalog(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda _: "claude-test.exe")
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout='{"loggedIn":true,"email":"private@example.test"}'))

    provider = facet._claude_status()

    assert provider["state"] == "unverified"
    assert provider["auth_state"] == "reported_logged_in"
    assert provider["checked_at"].endswith("Z")
    assert provider["catalog"] == []
    assert "private@example.test" not in provider["detail"]


def test_provider_diagnostics_are_persisted_with_probe_timestamp(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    monkeypatch.setattr(facet, "_codex_catalog", lambda: {"state": "available", "detail": "catalog", "catalog": []})
    monkeypatch.setattr(facet, "_claude_status", lambda: {"state": "unverified", "auth_state": "unknown", "detail": "no safe catalog", "catalog": []})
    monkeypatch.setattr(facet, "_cursor_status", lambda: {"state": "unavailable", "detail": "not installed", "catalog": []})
    monkeypatch.setattr(facet, "_faustus_status", lambda: {"state": "unavailable", "detail": "not reachable", "catalog": []})

    providers = facet._provider_data(force=True)

    with facet._db() as db:
        rows = {row["provider_id"]: dict(row) for row in db.execute("SELECT * FROM provider_diagnostics")}
    assert set(rows) == {"codex", "claude", "cursor", "faustus"}
    assert rows["claude"]["auth_state"] == "unknown"
    assert rows["claude"]["checked_at"] == providers["claude"]["checked_at"]
    assert rows["faustus"]["checked_at"].endswith("Z")


def test_console_static_routes_index_and_rejects_escape(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    root = tmp_path / "dist"
    root.mkdir()
    (root / "index.html").write_text('<main>Agora</main><script src="./assets/app.js"></script>', encoding="utf-8")
    (tmp_path / "secret.txt").write_text("outside", encoding="utf-8")
    monkeypatch.setattr(facet, "_static_root", lambda: root)

    result = facet.get(_request("GET", "/agora"))
    assert result.status == 200
    assert result.body == b'<main>Agora</main><script src="/agora/assets/app.js"></script>'
    escaped = facet.get(_request("GET", "/agora/../secret.txt"))
    assert escaped["status"] == 404


def test_existing_agora_usage_route_is_delegated_to_legacy_facet(tmp_path):
    facet = _facet(tmp_path)
    assert facet.get(_request("GET", "/api/agora/console/usage")) is None


def test_mcp_dispatch_calls_the_same_console_handler_as_http(tmp_path):
    facet = _facet(tmp_path)
    facet.hub.facets = [facet]

    response = call(facet.hub, "hub_agora_console_preferences", {
        "leader_id": "codex", "model": "codex-model-from-cli", "effort": "high"})

    assert response["ok"] and response["verified"]
    assert facet._preferences()["codex"]["model"] == "codex-model-from-cli"


def test_mcp_message_identity_is_explicit_and_cannot_forge_luis(tmp_path):
    facet = _facet(tmp_path)
    result = facet.handlers()["hub_agora_console_message"]({"body": "hello", "recipients": ["claude"], "actor": "claude"})
    assert result["author"] == "claude"
    assert facet.hub.agora.posts[-1]["agent"] == "claude"

    rejected = facet.handlers()["hub_agora_console_message"]({"body": "hello", "actor": "person"})
    assert not rejected["ok"] and rejected["status"] == 400


def test_authenticated_agent_identity_is_preserved_by_http_dispatch(tmp_path):
    facet = _facet(tmp_path)

    response = facet.post(_request("POST", "/api/agora/console/message", {
        "body": "Reply under my own identity.", "recipients": ["faustus"], "actor": "person"},
        caller="codex-agora", agent=True))

    assert response["ok"] and response["author"] == "codex-agora"
    assert facet.hub.agora.posts[-1]["agent"] == "codex-agora"


def test_hub_bearer_http_writes_as_console_identity_not_reserved_hub_or_luis(tmp_path):
    facet = _facet(tmp_path)

    response = facet.post(_request("POST", "/api/agora/console/message", {
        "body": "QA message from the authenticated Hub API.", "recipients": ["faustus"], "actor": "person"},
        caller="hub", agent=True))

    assert response["ok"] and response["author"] == "codex-console"
    assert facet.hub.agora.posts[-1]["agent"] == "codex-console"


def test_console_leader_posts_only_a_real_runner_result_with_its_own_identity(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    with facet._db() as db:
        db.execute("INSERT INTO leader_turns(id,leader_id,message_id,prompt,model,effort,state,created_at,updated_at) VALUES('turn-1','codex','902','prompt','codex-model-from-cli','high','working',1,1)")

    commands = []
    def runner(command, **kwargs):
        commands.append(command)
        result_path = Path(command[command.index("--output-last-message") + 1])
        result_path.write_text("A real answer from the Codex CLI.", encoding="utf-8")
        log_path = tmp_path / "agora-console" / "leaders" / "codex" / "turn-1.jsonl"
        log_path.write_text('{"type":"thread.started","payload":{"thread_id":"provider-session-9"}}\n', encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda _: "codex-test.exe")
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.run", runner)
    facet._run_leader_turn({"id": "turn-1", "leader_id": "codex", "model": "codex-model-from-cli",
                            "effort": "high", "prompt": "prompt"})

    with facet._db() as db:
        turn = db.execute("SELECT state,result,session_id FROM leader_turns WHERE id='turn-1'").fetchone()
        session = db.execute("SELECT session_id,model,effort,state FROM leader_sessions WHERE leader_id='codex'").fetchone()
    assert tuple(turn) == ("completed", "A real answer from the Codex CLI.", "provider-session-9")
    assert tuple(session) == ("provider-session-9", "codex-model-from-cli", "high", "idle")
    assert "--sandbox" in commands[0] and commands[0][commands[0].index("--sandbox") + 1] == "danger-full-access"
    assert 'approval_policy="never"' in commands[0] and "--dangerously-bypass-approvals-and-sandbox" not in commands[0]
    with facet._db() as db:
        metrics = db.execute("SELECT process_exit_code,outcome,tool_success_count,tool_failure_count FROM leader_turns WHERE id='turn-1'").fetchone()
    assert tuple(metrics) == (0, "unverified", 0, 0)
    assert facet.hub.agora.posts[-1] == {"agent": "codex-agora", "thread_id": THREAD_ID,
                                         "body": "A real answer from the Codex CLI.", "kind": "comment", "mentions": []}


def test_console_leader_resume_uses_supported_resume_options_and_keeps_session_cwd(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    with facet._db() as db:
        db.execute("INSERT INTO leader_turns(id,leader_id,message_id,prompt,model,effort,state,created_at,updated_at) VALUES('turn-2','codex','903','new explicit prompt','codex-model-from-cli','low','working',2,2)")
        db.execute("INSERT INTO leader_sessions(leader_id,session_id,model,effort,state,updated_at) VALUES('codex','provider-session-9','codex-model-from-cli','high','working',1)")

    commands, run_kwargs = [], []
    def runner(command, **kwargs):
        commands.append(command)
        run_kwargs.append(kwargs)
        result_path = Path(command[command.index("--output-last-message") + 1])
        result_path.write_text("Reply from the resumed provider session.", encoding="utf-8")
        log_path = tmp_path / "agora-console" / "leaders" / "codex" / "turn-2.jsonl"
        log_path.write_text('{"type":"thread.started","payload":{"thread_id":"provider-session-9"}}\n', encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda _: "codex-test.exe")
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.run", runner)
    facet._run_leader_turn({"id": "turn-2", "leader_id": "codex", "model": "codex-model-from-cli",
                            "effort": "low", "prompt": "new explicit prompt"})

    command = commands[0]
    resume = command.index("resume")
    assert command[resume:resume + 3] == ["resume", "--json", "--model"]
    assert command[resume + 3] == "codex-model-from-cli"
    assert command[resume + 4:resume + 6] == ["--config", 'model_reasoning_effort="low"']
    assert command[resume + 6:resume + 8] == ["--config", 'approval_policy="never"']
    assert command[resume + 8:resume + 10] == ["--config", 'sandbox_mode="danger-full-access"']
    assert command[resume + 10] == "provider-session-9"
    assert "--sandbox" not in command and "--cd" not in command
    assert run_kwargs[0]["cwd"] is None
    with facet._db() as db:
        turn = db.execute("SELECT state,result,session_id FROM leader_turns WHERE id='turn-2'").fetchone()
    assert tuple(turn) == ("completed", "Reply from the resumed provider session.", "provider-session-9")


def test_cursor_group_leader_passes_explicit_worktree_name_before_prompt(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    turn_id = "group-turn-123"
    prompt = "Review the current task and report findings."
    managed_worktree = tmp_path / "home" / ".cursor" / "worktrees" / "hoardlink" / "agora-cursor-group-turn-123"
    managed_worktree.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    with facet._db() as db:
        db.execute("INSERT INTO leader_turns(id,leader_id,message_id,prompt,model,effort,state,created_at,updated_at) "
                   "VALUES(?,?,?,?,?,?,'working',1,1)",
                   (turn_id, "cursor", "902", prompt, "cursor-model", "low"))
    original_is_file = Path.is_file
    def is_file(path):
        if str(path).lower().replace("/", "\\").endswith((r"cursor\runtime\dist-package\node.exe",
                                       r"cursor\runtime\dist-package\index.js")):
            return True
        return original_is_file(path)
    monkeypatch.setattr(Path, "is_file", is_file)
    commands = []
    def runner(command, **kwargs):
        commands.append(command)
        kwargs["stdout"].write(json.dumps({"type": "system", "subtype": "init",
                                            "session_id": "cursor-session", "cwd": str(managed_worktree)}) + "\n")
        kwargs["stdout"].write(json.dumps({"type": "result", "session_id": "cursor-session",
                                            "text": "Review complete."}) + "\n")
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.run", runner)

    facet._run_leader_turn({"id": turn_id, "leader_id": "cursor", "model": "cursor-model",
                            "effort": "low", "prompt": prompt})

    command = commands[0]
    worktree = next(arg for arg in command if arg.startswith("--worktree="))
    assert re.fullmatch(r"--worktree=agora-cursor-[A-Za-z0-9._-]+", worktree)
    worktree_index = command.index(worktree)
    assert command[worktree_index + 1:] == ["--trust", "--force", "--", prompt]
    assert "--yolo" not in command and "-f" not in command
    with facet._db() as db:
        saved = db.execute("SELECT session_id,workspace FROM leader_sessions WHERE leader_id='cursor'").fetchone()
    assert saved["session_id"] == "cursor-session" and Path(saved["workspace"]) == managed_worktree.resolve()


def test_cursor_group_leader_resumes_with_autonomous_cli_mode(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    turn_id = "group-resume-234"
    prompt = "Continue the current group task."
    saved_worktree = tmp_path / "home" / ".cursor" / "worktrees" / "hoardlink" / "agora-cursor-group-resume-234"
    saved_worktree.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    with facet._db() as db:
        db.execute("INSERT INTO leader_turns(id,leader_id,message_id,prompt,model,effort,state,created_at,updated_at) "
                   "VALUES(?,?,?,?,?,?,'working',1,1)",
                   (turn_id, "cursor", "903", prompt, "cursor-model", "low"))
        db.execute("INSERT INTO leader_sessions(leader_id,session_id,model,effort,state,workspace,updated_at) "
                   "VALUES('cursor','cursor-console-session','cursor-model','low','idle','',1)")
    receipt_dir = tmp_path / "agora-console" / "leaders" / "cursor"
    receipt_dir.mkdir(parents=True)
    (receipt_dir / "original-turn.jsonl").write_text(json.dumps({
        "type": "system", "subtype": "init", "session_id": "cursor-console-session",
        "cwd": str(saved_worktree),
    }) + "\n", encoding="utf-8")
    # A later turn from R3 reported the source checkout. It must not replace
    # the session's original managed worktree.
    (receipt_dir / "bad-resume.jsonl").write_text(json.dumps({
        "type": "system", "subtype": "init", "session_id": "cursor-console-session",
        "cwd": str(tmp_path),
    }) + "\n", encoding="utf-8")
    original_is_file = Path.is_file
    def is_file(path):
        if str(path).lower().replace("/", "\\").endswith((r"cursor\runtime\dist-package\node.exe",
                                       r"cursor\runtime\dist-package\index.js")):
            return True
        return original_is_file(path)
    monkeypatch.setattr(Path, "is_file", is_file)
    commands = []
    run_options = []
    def runner(command, **kwargs):
        commands.append(command)
        run_options.append(kwargs)
        kwargs["stdout"].write(json.dumps({"type": "result", "session_id": "cursor-console-session",
                                            "text": "Continued."}) + "\n")
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.run", runner)

    facet._run_leader_turn({"id": turn_id, "leader_id": "cursor", "model": "cursor-model",
                            "effort": "low", "prompt": prompt})

    command = commands[0]
    resume_index = command.index("--resume")
    assert command[resume_index:resume_index + 2] == ["--resume", "cursor-console-session"]
    assert command[resume_index + 2:] == ["--trust", "--force", "--", prompt]
    assert "--worktree" not in command and "--yolo" not in command and "-f" not in command
    assert command[command.index("--workspace") + 1] == str(saved_worktree.resolve())
    assert run_options[0]["cwd"] == str(saved_worktree.resolve())
    with facet._db() as db:
        saved = db.execute("SELECT workspace FROM leader_sessions WHERE leader_id='cursor'").fetchone()
    assert Path(saved["workspace"]) == saved_worktree.resolve()


def test_cursor_resume_refuses_workspace_outside_its_managed_worktrees(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    with facet._db() as db:
        db.execute("INSERT INTO leader_turns(id,leader_id,message_id,prompt,model,effort,state,created_at,updated_at) "
                   "VALUES('unsafe-resume','cursor','904','Do not use the shared checkout.','cursor-model','low','working',1,1)")
        db.execute("INSERT INTO leader_sessions(leader_id,session_id,model,effort,state,workspace,updated_at) "
                   "VALUES('cursor','cursor-session','cursor-model','low','idle',?,1)", (str(tmp_path),))
    original_is_file = Path.is_file
    def is_file(path):
        if str(path).lower().replace("/", "\\").endswith((r"cursor\runtime\dist-package\node.exe",
                                       r"cursor\runtime\dist-package\index.js")):
            return True
        return original_is_file(path)
    monkeypatch.setattr(Path, "is_file", is_file)
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.run",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("unsafe resume must not launch")))

    facet._run_leader_turn({"id": "unsafe-resume", "leader_id": "cursor", "model": "cursor-model",
                            "effort": "low", "prompt": "Do not use the shared checkout."})

    with facet._db() as db:
        turn = db.execute("SELECT state,detail FROM leader_turns WHERE id='unsafe-resume'").fetchone()
    assert turn["state"] == "failed" and "no resumed turn was launched" in turn["detail"]


def test_cursor_child_worker_passes_explicit_worktree_name_before_prompt(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    original_is_file = Path.is_file
    def is_file(path):
        if str(path).lower().replace("/", "\\").endswith((r"cursor\runtime\dist-package\node.exe",
                                       r"cursor\runtime\dist-package\index.js")):
            return True
        return original_is_file(path)
    monkeypatch.setattr(Path, "is_file", is_file)
    facet._provider_cache["cursor"] = {"state": "available", "detail": "installed catalog",
                                        "current_model": "cursor-model", "current_effort": "low",
                                        "catalog": [{"id": "cursor-model", "model_id": "cursor-model",
                                                     "efforts": ["low"], "default_effort": "low"}]}
    commands = []
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.Popen", lambda command, **kwargs: (
        commands.append(command) or SimpleNamespace(pid=4321)))
    class DeferredThread:
        def __init__(self, *args, **kwargs):
            pass
        def start(self):
            pass
    monkeypatch.setattr("hoard_link.hub.agora_console.threading.Thread", DeferredThread)
    prompt_task = "Inspect the isolated fixture."

    response = facet.worker({"leader_id": "cursor", "model": "cursor-model", "effort": "low",
                             "task": prompt_task})

    command = commands[0]
    worktree = next(arg for arg in command if arg.startswith("--worktree="))
    assert re.fullmatch(r"--worktree=agora-cursor-[A-Za-z0-9._-]+", worktree)
    worktree_index = command.index(worktree)
    assert command[worktree_index + 1:worktree_index + 4] == ["--trust", "--force", "--"]
    assert "--yolo" not in command and "-f" not in command
    assert command[-1].endswith(f"Task: {prompt_task}")
    assert response["worker"]["state"] == "running"


def test_console_preserves_provider_text_and_reports_task_outcome_as_unverified(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    with facet._db() as db:
        db.execute("INSERT INTO leader_turns(id,leader_id,message_id,prompt,model,effort,state,created_at,updated_at) VALUES('turn-incomplete','codex','902','prompt','codex-model-from-cli','high','working',1,1)")

    def runner(command, **kwargs):
        result_path = Path(command[command.index("--output-last-message") + 1])
        result_path.write_text("No pude completar la revisión: el entorno no tiene la herramienta.", encoding="utf-8")
        log_path = tmp_path / "agora-console" / "leaders" / "codex" / "turn-incomplete.jsonl"
        log_path.write_text('{"type":"thread.started","payload":{"thread_id":"session-10"}}\n', encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda _: "codex-test.exe")
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.run", runner)
    facet._run_leader_turn({"id": "turn-incomplete", "leader_id": "codex", "model": "codex-model-from-cli",
                            "effort": "high", "prompt": "prompt"})

    with facet._db() as db:
        turn = db.execute("SELECT state,result,detail,outcome,process_exit_code FROM leader_turns WHERE id='turn-incomplete'").fetchone()
    assert turn["state"] == "completed" and "No pude completar" in turn["result"]
    assert turn["outcome"] == "unverified" and turn["process_exit_code"] == 0
    assert "task outcome is unverified" in turn["detail"]
    assert facet.hub.agora.posts[-1]["body"] == turn["result"]


def test_runner_metrics_keep_tool_success_and_failure_counts_separate(tmp_path):
    log = tmp_path / "provider.jsonl"
    log.write_text("\n".join([
        '{"type":"item.completed","payload":{"item":{"type":"command_execution","exit_code":0}}}',
        '{"type":"item.completed","payload":{"item":{"type":"command_execution","exit_code":1}}}',
        '{"type":"turn.failed","payload":{"message":"provider returned an explicit error"}}',
    ]), encoding="utf-8")

    metrics = AgoraConsoleFacet._runner_metrics(log)

    assert metrics["tool_success_count"] == 1 and metrics["tool_failure_count"] == 1
    assert metrics["provider_error"] == "provider returned an explicit error"


def test_faustus_run_summary_error_is_provider_error_with_native_tool_counts(tmp_path):
    facet = _facet(tmp_path)
    worker_id = "faustus-summary-error"
    log = tmp_path / "faustus-run.jsonl"
    log.write_text("\n".join([
        '{"type":"tool_output","tool":"read_file","exit_code":0}',
        '{"type":"tool_output","tool":"run_command","exit_code":2}',
        '{"type":"run_summary","session":"child-session","stop":"error","text":"",'
        '"tools":["read_file","run_command"],"error":"The resumed chat keeps its automatic identity."}',
    ]), encoding="utf-8")
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,log_path,created_at,updated_at) "
                   "VALUES(?,?,?,?,?,?,'running',?,?,?)",
                   (worker_id, "faustus", "faustus-worker-12345678", "glm", "low", "task", str(log), 1, 1))

    metrics = facet._runner_metrics(log)
    session_id, text, workspace = facet._read_runner_receipt(log)

    assert metrics["provider_error"] == "The resumed chat keeps its automatic identity."
    assert metrics["tool_success_count"] == 1 and metrics["tool_failure_count"] == 1
    assert session_id == "child-session" and text == "" and workspace == ""

    class Process:
        def wait(self):
            return 1
    facet._monitor_worker(worker_id, Process(), tmp_path / "missing-result.txt")

    with facet._db() as db:
        row = db.execute("SELECT state,detail,outcome,process_exit_code,tool_success_count,tool_failure_count,provider_error "
                         "FROM workers WHERE id=?", (worker_id,)).fetchone()
    assert row["state"] == "failed" and row["outcome"] == "provider_error"
    assert row["process_exit_code"] == 1 and row["tool_success_count"] == 1 and row["tool_failure_count"] == 1
    assert row["provider_error"] == "The resumed chat keeps its automatic identity."
    assert "Faustus: turno interrumpido" in row["detail"] and "missing_final_response" not in row["detail"]


def test_hub_restart_marks_ambiguous_leader_turn_unknown_without_replay(tmp_path):
    facet = _facet(tmp_path)
    with facet._db() as db:
        db.execute("INSERT INTO leader_turns(id,leader_id,message_id,prompt,model,effort,state,created_at,updated_at) VALUES('ambiguous','cursor','902','prompt','cursor-model','high','working',1,1)")
        db.execute("INSERT INTO leader_sessions(leader_id,session_id,state,updated_at) VALUES('cursor','cursor-session','working',1)")

    facet._reconcile_workers()

    with facet._db() as db:
        turn = db.execute("SELECT state,detail FROM leader_turns WHERE id='ambiguous'").fetchone()
        session = db.execute("SELECT state FROM leader_sessions WHERE leader_id='cursor'").fetchone()
    assert turn["state"] == "unknown" and "not be retried automatically" in turn["detail"]
    assert session["state"] == "unknown"
    started = []
    facet._run_leader_turn = lambda turn: started.append(turn)
    facet._drain_leader("cursor")
    assert not started
    queued = facet.worker({"action": "reconcile", "leader_id": "cursor", "session_id": "cursor-session",
                           "confirm_idle": True})
    assert queued["ok"] and "remains unknown" in queued["detail"]
    # The explicit operator acknowledgement may release later queued work, but
    # it never changes the ambiguous turn's terminal record.
    with facet._db() as db:
        assert db.execute("SELECT state FROM leader_turns WHERE id='ambiguous'").fetchone()["state"] == "unknown"


def test_leader_colours_are_shared_validated_and_resettable(tmp_path):
    """the person picks a colour per provider; every client reads it from the overview (Agora #239)."""
    facet = _facet(tmp_path)
    saved = facet.post(_request("POST", "/api/agora/console/color", {"leader_id": "cursor", "color": "#7AA2F7"}))
    assert saved == {"ok": True, "leader_id": "cursor", "color": "#7aa2f7"}
    leaders = {row["id"]: row for row in facet.get(_request("GET", "/api/agora/console/overview"))["leaders"]}
    assert leaders["cursor"]["color"] == "#7aa2f7"
    assert leaders["claude"]["color"] is None, "no saved colour means the client default"
    assert facet.post(_request("POST", "/api/agora/console/color", {"leader_id": "cursor", "color": "red"}))["status"] == 400
    assert facet.post(_request("POST", "/api/agora/console/color", {"leader_id": "nobody", "color": "#000000"}))["status"] == 400
    assert facet.post(_request("POST", "/api/agora/console/color", {"leader_id": "cursor", "color": ""}))["color"] is None
    leaders = {row["id"]: row for row in facet.get(_request("GET", "/api/agora/console/overview"))["leaders"]}
    assert leaders["cursor"]["color"] is None
    tool = facet.handlers()["hub_agora_console_color"]
    assert tool({"leader_id": "claude", "color": "#d97757", "actor": "claude"})["color"] == "#d97757"
    assert "hub_agora_console_color" in {t["name"] for t in facet.tools()}


# ---- Claude child sessions, and models that offer no effort levels -------------------------------------------------

CLAUDE_HELP = """Usage: claude [options] [command] [prompt]

Options:
  --effort <level>                                  Effort level for the current session (low, medium, high, max)
  --model <model>                                   Model for the current session. Provide an alias for the latest model (e.g. 'sonnet' or 'opus') or a model's full name.
  --output-format <format>                          Output format (only works with --print)
  --permission-mode <mode>                          Permission mode to use for the session
  -p, --print                                       Print response and exit
  -w, --worktree [name]                             Create a new git worktree for this session
"""


def _claude_cli(monkeypatch, tmp_path, *, help_text=CLAUDE_HELP, settings=None, logged_in=True):
    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda name: "claude-test.exe" if name == "claude" else None)
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if command[1:] == ["auth", "status"]:
            return SimpleNamespace(returncode=0, stdout=json.dumps({"loggedIn": logged_in, "email": "private@example.test"}))
        if command[1:] == ["--help"]:
            return SimpleNamespace(returncode=0, stdout=help_text)
        raise AssertionError(command)
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.run", run)
    home = tmp_path / "claude-home"
    home.mkdir(exist_ok=True)
    if settings is not None:
        (home / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    return calls


def test_claude_catalog_is_what_the_installed_cli_says_it_takes(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    _claude_cli(monkeypatch, tmp_path, settings={"effortLevel": "high", "enabledPlugins": {}})

    provider = facet._claude_status()

    assert provider["state"] == "available" and provider["auth_state"] == "reported_logged_in"
    assert [row["id"] for row in provider["catalog"]] == ["default", "opus", "sonnet", "haiku"]
    assert all(row["efforts"] == ["default", "low", "medium", "high", "max"] and row["default_effort"] == "default"
               for row in provider["catalog"])
    assert provider["current_model"] == "default" and provider["current_effort"] == "high"
    assert "private@example.test" not in json.dumps(provider)

    # a newer CLI wraps its help and names an alias this hub did not know: its levels are read all the same, and
    # the alias is offered (a model's full name given as an example is not an alias)
    wrapped = """Usage: claude [options] [command] [prompt]

Options:
  --effort <level>                      Effort level for the current session
                                        (low, medium, high, xhigh, max)
  --environment <environment_id>        Create a new cloud session (experimental)
  --fallback-model <model>              Enable automatic fallback to the
                                        'spare' model (only works with --print)
  --model <model>                       Model for the current session. Provide
                                        an alias for the latest model (e.g.
                                        'fable', 'opus', or 'sonnet') or a
                                        model's full name (e.g. 'claude-sonnet-4-6').
                                        The word 'latest' is no alias either.
  -n, --name <name>                     Set a display name ('quoted' here is no alias)
  --output-format <format>              Output format (only works with --print)
  --permission-mode <mode>              Permission mode to use for the session
  -p, --print                           Print response and exit
"""
    _claude_cli(monkeypatch, tmp_path, help_text=wrapped)
    provider = facet._claude_status()
    assert [row["id"] for row in provider["catalog"]] == ["default", "fable", "opus", "sonnet", "haiku"]
    assert provider["catalog"][1]["name"] == "Fable"
    assert provider["catalog"][0]["efforts"] == ["default", "low", "medium", "high", "xhigh", "max"]

    # the model the person runs, when it is none of the aliases, is offered under its own name
    _claude_cli(monkeypatch, tmp_path, settings={"model": "their-own-model", "effortLevel": "turbo"})
    provider = facet._claude_status()
    assert [row["id"] for row in provider["catalog"]][-1] == "their-own-model"
    assert provider["current_model"] == "their-own-model" and provider["current_effort"] == "default"


def test_claude_has_no_catalog_when_logged_out_or_when_the_cli_shows_no_headless_options(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    _claude_cli(monkeypatch, tmp_path, logged_in=False)
    logged_out = facet._claude_status()
    assert logged_out["state"] == "unavailable" and logged_out["catalog"] == []
    _claude_cli(monkeypatch, tmp_path, help_text="Usage: claude [prompt]\n  --model <model>  Model\n")
    old = facet._claude_status()
    assert old["state"] == "unverified" and old["catalog"] == []
    # a CLI that lists no effort levels still starts, with the one choice of passing none
    _claude_cli(monkeypatch, tmp_path, help_text=CLAUDE_HELP.replace("  --effort <level>", "  --other <level>"))
    assert facet._claude_status()["catalog"][0]["efforts"] == ["default"]


def _claude_provider(facet):
    facet._provider_cache["claude"] = {"state": "available", "detail": "installed CLI", "current_model": "default",
                                        "current_effort": "default", "catalog": [
        {"id": model, "name": model, "efforts": ["default", "low", "medium", "high", "max"], "default_effort": "default"}
        for model in ("default", "opus", "sonnet", "haiku")]}


def _capture_popen(monkeypatch):
    commands = []
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.Popen", lambda command, **kwargs: (
        commands.append((command, kwargs)) or SimpleNamespace(pid=2468)))

    class DeferredThread:
        def __init__(self, *args, **kwargs):
            pass
        def start(self):
            pass
    monkeypatch.setattr("hoard_link.hub.agora_console.threading.Thread", DeferredThread)
    return commands


def test_claude_child_worker_is_a_headless_session_of_its_own_with_the_chosen_model_and_effort(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    _claude_provider(facet)
    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda name: "claude-test.exe" if name == "claude" else None)
    commands = _capture_popen(monkeypatch)

    response = facet.worker({"leader_id": "claude", "model": "sonnet", "effort": "high", "task": "Review the open delivery."})

    worker = response["worker"]
    command, options = commands[0]
    assert worker["state"] == "running" and worker["parent_id"] == "claude"
    assert worker["agent_id"] == f"claude-worker-{worker['id'][:8]}"
    assert command[0] == "claude-test.exe" and command[1:5] == ["--print", "--output-format", "stream-json", "--verbose"]
    assert command[command.index("--permission-mode") + 1] == "bypassPermissions"
    assert command[command.index("--model") + 1] == "sonnet" and command[command.index("--effort") + 1] == "high"
    assert command[command.index("--session-id") + 1] == worker["session_id"] and re.fullmatch(r"[0-9a-f-]{36}", worker["session_id"])
    assert command[command.index("--name") + 1] == worker["agent_id"]
    assert not any(part.startswith("--worktree") for part in command)        # no worktree of the Hub that nobody uses
    assert command[-2] == "--" and command[-1].endswith("Task: Review the open delivery.")
    assert f"--as {worker['agent_id']} hb" in command[-1] and "folder that is not a repository" in command[-1]
    start = Path(options["cwd"])
    assert start != Path(__file__).resolve().parents[1]                      # nor does it start inside the Hub repository
    assert not (start / ".git").exists()
    assert worker["model"] == "sonnet" and worker["effort"] == "high" and "Claude Code CLI" in worker["model_source"]


def test_claude_default_model_and_effort_pass_no_option_and_the_saved_choice_is_the_default(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    _claude_provider(facet)
    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda name: "claude-test.exe" if name == "claude" else None)
    commands = _capture_popen(monkeypatch)

    facet.worker({"leader_id": "claude", "model": "default", "effort": "default", "task": "Say hello."})
    assert "--model" not in commands[0][0] and "--effort" not in commands[0][0]

    saved = facet.set_preferences({"leader_id": "claude", "model": "opus", "effort": "max"})
    assert saved["ok"] and saved["verified"] and saved["warning"] is None and saved["applies_to"] == "child_worker_default"
    facet.worker({"leader_id": "claude", "task": "Use what was saved."})
    command = commands[1][0]
    assert command[command.index("--model") + 1] == "opus" and command[command.index("--effort") + 1] == "max"
    leader = next(row for row in facet.overview()["leaders"] if row["id"] == "claude")
    assert leader["model"] == "opus" and leader["effort"] == "max" and len(leader["catalog"]) == 4

    unknown = facet.set_preferences({"leader_id": "claude", "model": "not-a-model", "effort": "high"})
    assert unknown["ok"] and not unknown["verified"] and "not verified" in unknown["warning"]


def test_a_claude_worker_that_cannot_start_says_exactly_why(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    _claude_provider(facet)
    commands = _capture_popen(monkeypatch)
    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda name: "claude-test.exe" if name == "claude" else None)

    odd_effort = facet.worker({"leader_id": "claude", "model": "opus", "effort": "ultra", "task": "x"})
    assert odd_effort["worker"]["state"] == "unavailable" and "does not offer the effort level 'ultra'" in odd_effort["warning"]
    odd_model = facet.worker({"leader_id": "claude", "model": "gpt-something", "effort": "high", "task": "x"})
    assert odd_model["worker"]["state"] == "unavailable" and "not in the Claude catalog" in odd_model["warning"]
    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda name: None)
    no_cli = facet.worker({"leader_id": "claude", "model": "opus", "effort": "high", "task": "x"})
    assert no_cli["worker"]["state"] == "unavailable" and "child runner is unavailable" in no_cli["warning"]
    assert commands == []


def test_a_model_that_offers_no_effort_levels_starts_without_one(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    monkeypatch.delenv("FAUSTUS_OWNER_API_TOKEN", raising=False)
    _mock_faustus_controller(tmp_path, monkeypatch)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "faustus_run.py").write_text("# installed runner", encoding="utf-8")
    facet._provider_cache["faustus"] = {"state": "available", "detail": "real Sparks catalog", "catalog": [
        {"id": "spark-main::plain-model", "model_id": "plain-model", "endpoint_id": "spark-main", "efforts": [], "default_effort": None}]}
    calls = []

    def request(method, path, fields=None):
        calls.append((method, path, fields))
        if path == "/api/coordination/controller-owned-session":
            return 200, {"binding": {"session_id": "controller-owned-session", "project_id": "faustus-project",
                                     "actor": "faustus", "active": True, "connector_id": "agora",
                                     "operations": ["poll", "post"], "resources": [], "repos": [], "thread_ids": [32]}}
        if path == "/api/coordination/new-child-session":
            if method == "PUT":
                return 200, {"binding": {"actor": fields["actor"]}}
            return 200, {"binding": {"session_id": "new-child-session", "project_id": "faustus-project",
                                     "actor": calls[-2][2]["actor"], "active": True}}
        if path == "/api/chat/activity":
            return 200, {"running": [], "unverified": 0}
        if method == "POST" and path == "/api/session":
            return 200, {"id": "new-child-session", "model": "plain-model"}
        if path.startswith("/api/projects/resolve/session/"):
            return 200, {"project": {"id": "faustus-project", "workspace": str(tmp_path / "workspace")}}
        raise AssertionError((method, path))          # no effort is set on the child, and none is read back
    monkeypatch.setattr(facet, "_faustus_session_request", request)
    commands = _capture_popen(monkeypatch)

    # an effort sent by a page that still remembers another model's does not stop it
    response = facet.worker({"leader_id": "faustus", "model": "spark-main::plain-model", "effort": "high", "task": "Inspect."})

    worker = response["worker"]
    command = commands[0][0]
    assert worker["state"] == "running" and worker["effort"] == ""
    assert command[command.index("--model") + 1] == "plain-model" and "--effort" not in command
    assert not [call for call in calls if call[0] == "PATCH"]


def test_faustus_native_preference_for_a_model_without_levels_sets_the_model_alone(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    sid = "controller-owned-session"
    _mock_faustus_controller(tmp_path, monkeypatch)
    facet._provider_cache["faustus"] = {"state": "available", "detail": "verified catalog", "catalog": [
        {"id": "spark-main::plain-model", "endpoint_id": "spark-main", "model_id": "plain-model",
         "efforts": [], "default_effort": None}]}
    facet._provider_at = 10**9
    calls = []
    def request(method, path, fields=None):
        calls.append((method, path, fields))
        if path.startswith("/api/projects/resolve/session/"):
            return 200, {"project": {"id": "faustus-project"}}
        if path == f"/api/coordination/{sid}":
            return 200, {"binding": {"session_id": sid, "project_id": "faustus-project",
                                     "actor": "faustus", "active": True}}
        if path == "/api/chat/activity":
            return 200, {"running": [], "unverified": 0}
        if path == "/api/sessions":
            return 200, [{"id": sid, "model": "glm-flash", "endpoint_url": "http://spark-main.test/v1/chat/completions"}]
        if method == "PATCH":
            return 200, {"id": sid, "model": "plain-model", "reasoning_effort": None}
        return 200, {"session_id": sid, "reasoning_effort": None, "available_levels": []}
    monkeypatch.setattr(facet, "_faustus_session_request", request)

    saved = facet.set_preferences({"leader_id": "faustus", "model": "spark-main::plain-model", "effort": "high"})

    assert saved["effort"] == "" and saved["verified"] and saved["applies_to"] == "next_native_session_turn"
    patch = next(call for call in calls if call[0] == "PATCH")
    assert patch[2] == {"model": "plain-model", "endpoint_id": "spark-main",
                        "endpoint_url": "http://spark-main.test/v1/chat/completions"}
    with facet._db() as db:
        native = db.execute("SELECT session_id,model,effort,state FROM native_preferences").fetchone()
    assert tuple(native) == (sid, "spark-main::plain-model", "", "applied")


def test_a_claude_session_refused_for_its_sign_in_takes_claude_off_the_offer_until_the_person_signs_in(tmp_path, monkeypatch):
    from hoard_link.hub import agora_console
    monkeypatch.setattr(agora_console, "_SIGN_IN_REFUSED", {})
    facet = _facet(tmp_path)
    _claude_cli(monkeypatch, tmp_path, settings={})
    credentials = tmp_path / "claude-home" / ".credentials.json"
    credentials.write_text("{}", encoding="utf-8")
    os.utime(credentials, (1_000, 1_000))
    assert facet._claude_status()["state"] == "available"

    log = tmp_path / "claude-run.jsonl"
    log.write_text("\n".join([
        '{"type":"system","subtype":"init","cwd":"E:/somewhere","session_id":"3b4e0aa9-304b-42e6-9736-9b27f5278159"}',
        '{"type":"result","subtype":"success","is_error":true,"result":"Failed to authenticate. API Error: 401 '
        '{\\"type\\":\\"error\\",\\"error\\":{\\"type\\":\\"authentication_error\\",\\"message\\":\\"OAuth access token has expired.\\"}}",'
        '"session_id":"3b4e0aa9-304b-42e6-9736-9b27f5278159"}',
    ]), encoding="utf-8")
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,log_path,created_at,updated_at) "
                   "VALUES(?,?,?,?,?,?,'running',?,?,?)",
                   ("claude-refused", "claude", "claude-worker-12345678", "haiku", "low", "task", str(log), 1, 1))

    class Process:
        def wait(self):
            return 1
    tidied = []
    monkeypatch.setattr(AgoraConsoleFacet, "_tidy_claude_worktree", staticmethod(lambda worker_id, root=None: tidied.append(worker_id)))
    facet._monitor_worker("claude-refused", Process(), tmp_path / "missing-result.txt")
    assert tidied == ["claude-refused"]                      # and its untouched worktree is taken away

    with facet._db() as db:
        row = db.execute("SELECT state,outcome,result FROM workers WHERE id='claude-refused'").fetchone()
    assert row["state"] == "failed" and row["outcome"] == "provider_error" and "Failed to authenticate" in row["result"]
    refused = facet._claude_status()
    assert refused["state"] == "unavailable" and refused["auth_state"] == "expired" and refused["catalog"] == []
    assert "sign in again" in refused["detail"]
    # what was kept from before the refusal is not served: the next look already says so, and a session is not tried
    facet._provider_cache = {"codex": {"state": "unverified", "catalog": []}, "claude": {"state": "available", "auth_state": "reported_logged_in",
                                                                                          "catalog": [{"id": "haiku", "efforts": ["low"]}]},
                             "cursor": {"state": "unverified", "catalog": []}, "faustus": {"state": "unverified", "catalog": []}}
    facet._provider_at = time.monotonic()
    monkeypatch.setattr(facet, "_codex_catalog", lambda: {"state": "unverified", "catalog": []})
    monkeypatch.setattr(facet, "_cursor_status", lambda: {"state": "unverified", "catalog": []})
    monkeypatch.setattr(facet, "_faustus_status", lambda: {"state": "unverified", "catalog": []})
    assert facet._provider_data()["claude"]["auth_state"] == "expired"
    commands = _capture_popen(monkeypatch)
    again = facet.worker({"leader_id": "claude", "model": "haiku", "effort": "low", "task": "x"})
    assert again["worker"]["state"] == "unavailable" and "sign in again" in again["warning"] and commands == []

    # the person signs in: the stored sign-in changes and Claude is offered again
    os.utime(credentials, (2_000, 2_000))
    assert facet._claude_status()["state"] == "available"
    assert facet._provider_data()["claude"]["state"] == "available"


def test_a_claude_session_that_fails_for_another_reason_does_not_blame_the_sign_in(tmp_path, monkeypatch):
    from hoard_link.hub import agora_console
    monkeypatch.setattr(agora_console, "_SIGN_IN_REFUSED", {})
    monkeypatch.setattr(AgoraConsoleFacet, "_tidy_claude_worktree", staticmethod(lambda worker_id, root=None: False))
    facet = _facet(tmp_path)

    class Process:
        def wait(self):
            return 1
    # a turn limit; a model that worked (it cost something) and whose own answer talks about a sign-in problem;
    # the same words in an event that is not the CLI's closing error
    endings = (
        '{"type":"result","subtype":"error_max_turns","is_error":true,"result":"Reached the turn limit."}',
        '{"type":"result","subtype":"error_max_turns","is_error":true,"total_cost_usd":0.02,'
        '"result":"Failed to authenticate. API Error: 401 authentication_error is the bug I was asked to fix."}',
        '{"type":"result","subtype":"success","is_error":false,"result":"Failed to authenticate. API Error: 401 authentication_error"}',
        '{"type":"assistant","message":{"content":[{"type":"text","text":"Failed to authenticate. API Error: 401 authentication_error"}]}}',
    )
    for n, ending in enumerate(endings):
        log = tmp_path / f"claude-run-{n}.jsonl"
        log.write_text(ending, encoding="utf-8")
        assert not AgoraConsoleFacet._claude_refused_sign_in(log)
        with facet._db() as db:
            db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,log_path,created_at,updated_at) "
                       "VALUES(?,?,?,?,?,?,'running',?,?,?)",
                       (f"claude-other-{n}", "claude", f"claude-worker-8765432{n}", "haiku", "low", "task", str(log), 1, 1))
        facet._monitor_worker(f"claude-other-{n}", Process(), tmp_path / "missing-result.txt")
    assert agora_console._SIGN_IN_REFUSED == {} and not facet._claude_sign_in_refused()
    assert not AgoraConsoleFacet._claude_refused_sign_in(tmp_path / "no-such-log.jsonl")


def test_a_recorded_refusal_does_not_make_every_look_probe_the_providers_again(tmp_path, monkeypatch):
    from hoard_link.hub import agora_console
    monkeypatch.setattr(agora_console, "_SIGN_IN_REFUSED", {})
    facet = _facet(tmp_path)
    probes = []
    monkeypatch.setattr(facet, "_codex_catalog", lambda: probes.append("codex") or {"state": "unverified", "catalog": []})
    monkeypatch.setattr(facet, "_cursor_status", lambda: {"state": "unverified", "catalog": []})
    monkeypatch.setattr(facet, "_faustus_status", lambda: {"state": "unverified", "catalog": []})
    # Claude has since signed out altogether: its status no longer says "expired", yet the refusal is still on record
    monkeypatch.setattr(facet, "_claude_status", lambda: {"state": "unavailable", "auth_state": "logged_out", "catalog": []})
    monkeypatch.setattr(AgoraConsoleFacet, "_claude_sign_in_stamp", staticmethod(lambda: 1_000.0))
    facet._provider_cache, facet._provider_at = {}, 0.0
    facet._note_claude_sign_in_refused()
    for _ in range(4):
        assert facet._provider_data()["claude"]["auth_state"] == "logged_out"
    assert probes == ["codex"]                                # looked at once, then kept for its usual while
    monkeypatch.setattr(AgoraConsoleFacet, "_claude_sign_in_stamp", staticmethod(lambda: 2_000.0))   # signed in again
    facet._provider_data()
    assert probes == ["codex", "codex"]                       # that is news: looked at again, once
    facet._provider_data()
    assert probes == ["codex", "codex"]


def test_only_the_runners_that_can_start_without_an_effort_do_so(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    levelless = [{"id": "plain", "name": "plain", "efforts": []}, {"id": "bare", "name": "bare"}]
    facet._provider_cache["codex"] = {"state": "available", "detail": "catalog", "catalog": levelless}
    monkeypatch.setattr(facet, "_codex_executable", lambda: "codex-test.exe")
    commands = _capture_popen(monkeypatch)

    for model in ("plain", "bare"):                           # a catalog row without levels is not a runnable model there
        response = facet.worker({"leader_id": "codex", "model": model, "effort": "high", "task": "x"})
        assert response["worker"]["state"] == "unavailable" and "does not offer the effort level" in response["warning"]
        saved = facet.set_preferences({"leader_id": "codex", "model": model, "effort": "high"})
        assert saved["ok"] and not saved["verified"] and saved["effort"] == "high"
    assert commands == []


def test_a_claude_worktree_left_as_it_was_found_is_taken_away_and_nothing_is_forced(tmp_path, monkeypatch):
    calls = []
    answers = {"worktree": 0}
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.run", lambda command, **kwargs: (
        calls.append(command) or SimpleNamespace(returncode=answers.get(command[3], 0))))
    worker = "08d22ae4-a695-4dd1-a35d-d9512b7001d9"
    assert AgoraConsoleFacet._tidy_claude_worktree(worker, tmp_path) is False and calls == []      # it made none
    folder = tmp_path / ".claude" / "worktrees" / "agora-claude-08d22ae4"
    folder.mkdir(parents=True)

    assert AgoraConsoleFacet._tidy_claude_worktree(worker, tmp_path) is True
    assert calls == [["git", "-C", str(tmp_path), "worktree", "remove", str(folder)],
                     ["git", "-C", str(tmp_path), "branch", "-d", "worktree-agora-claude-08d22ae4"]]
    assert not any("--force" in part or part == "-D" for command in calls for part in command)

    calls.clear()
    answers["branch"] = 1                                     # git keeps a branch that holds work of its own: asked, never forced
    assert AgoraConsoleFacet._tidy_claude_worktree(worker, tmp_path) is True
    assert [command[3:5] for command in calls] == [["worktree", "remove"], ["branch", "-d"]]

    calls.clear()
    answers["worktree"] = 1                                   # git refuses: it holds changes
    (folder / "notes.txt").write_text("work in progress", encoding="utf-8")
    assert AgoraConsoleFacet._tidy_claude_worktree(worker, tmp_path) is False
    assert calls == [["git", "-C", str(tmp_path), "worktree", "remove", str(folder)]]       # and its branch is left alone
    assert (folder / "notes.txt").is_file()

    # git emptied and forgot the worktree but could not take the folder away (still held by the program that left):
    # the empty folder goes, and so does the branch
    calls.clear()
    (folder / "notes.txt").unlink()
    assert AgoraConsoleFacet._tidy_claude_worktree(worker, tmp_path) is True and not folder.exists()
    assert [command[3:5] for command in calls] == [["worktree", "remove"], ["worktree", "prune"], ["branch", "-d"]]


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_the_lock_a_session_left_on_its_worktree_is_lifted_and_nobody_elses(tmp_path):
    """A newer program locks the worktree of its session and leaves it locked when it ends: git then refuses to take
    the worktree away, and every session left one behind."""
    def git(*args, cwd=tmp_path):
        done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=cwd,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert done.returncode == 0, done.stderr
        return done.stdout

    git("init", "-q", "-b", "main")
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    git("add", "a.txt"); git("commit", "-q", "-m", "first")

    def session(worker, reason):
        name = f"agora-claude-{worker[:8]}"
        folder = tmp_path / ".claude" / "worktrees" / name
        git("worktree", "add", "-q", "-b", f"worktree-{name}", str(folder))
        git("worktree", "lock", "--reason", reason, str(folder))
        return name, folder

    name, folder = session("11111111-aaaa", "claude session agora-claude-11111111 (pid 4242)")
    assert AgoraConsoleFacet._tidy_claude_worktree("11111111-aaaa", tmp_path) is True
    assert not folder.exists() and name not in git("worktree", "list") and name not in git("branch", "--list")

    def locked():
        return git("worktree", "list", "--porcelain").count("\nlocked")

    # somebody wants these kept: a lock of their own, even one that names the worktree
    for worker, reason in (("22222222-bbbb", "kept by hand"), ("44444444-dddd", "do not touch agora-claude-44444444")):
        name, folder = session(worker, reason)
        assert AgoraConsoleFacet._tidy_claude_worktree(worker, tmp_path) is False
        assert folder.is_dir() and name in git("branch", "--list")
    assert locked() == 2

    name, folder = session("33333333-cccc", "claude session agora-claude-33333333 (pid 4243)")
    (folder / "notes.txt").write_text("work in progress", encoding="utf-8")       # its own lock, but it left work
    assert AgoraConsoleFacet._tidy_claude_worktree("33333333-cccc", tmp_path) is False
    assert (folder / "notes.txt").is_file() and name in git("branch", "--list")
    assert locked() == 3 and "claude session agora-claude-33333333 (pid 4243)" in git("worktree", "list", "--porcelain")


def test_the_controller_of_the_local_agent_is_found_where_the_agents_runtimes_live(tmp_path, monkeypatch):
    root = tmp_path / "IA" / "Faustus"
    root.mkdir(parents=True)
    monkeypatch.delenv("FAUSTUS_AGORA_DIR", raising=False)
    beside, agents = tmp_path / "IA" / "faustus-agora", tmp_path / "IA" / "Agents" / "faustus-agora"
    assert AgoraConsoleFacet._faustus_controller_dir(root) == beside            # nowhere yet: where it always was looked for
    beside.mkdir()
    (beside / "faustus_agora.py").write_text("", encoding="utf-8")
    assert AgoraConsoleFacet._faustus_controller_dir(root) == beside
    agents.mkdir(parents=True)
    (agents / "faustus_agora.py").write_text("", encoding="utf-8")
    assert AgoraConsoleFacet._faustus_controller_dir(root) == agents            # with the other agents' runtimes first
    monkeypatch.setenv("FAUSTUS_AGORA_DIR", str(tmp_path / "elsewhere"))
    assert AgoraConsoleFacet._faustus_controller_dir(root) == tmp_path / "elsewhere"   # what the person says wins


# ---- the name and the rank a session comes in with ------------------------------------------------------------------

def _live_claude_catalog(facet, monkeypatch):
    """Providers answered as the hub would ask them again, with Claude's catalog built from its aliases and the
    full names kept: what changes when a name is added or dropped is seen."""
    others = {name: dict(facet._provider_cache[name]) for name in ("codex", "cursor", "faustus")}

    def claude():
        names = ["default", "opus", "sonnet", "haiku", *facet._claude_named_models()]
        return {"state": "available", "detail": "installed CLI", "current_model": "default", "current_effort": "default",
                "catalog": [{"id": m, "name": m, "efforts": ["default", "low", "high"], "default_effort": "default"} for m in names]}
    monkeypatch.setattr(facet, "_claude_status", claude)
    monkeypatch.setattr(facet, "_codex_catalog", lambda: others["codex"])
    monkeypatch.setattr(facet, "_cursor_status", lambda: others["cursor"])
    monkeypatch.setattr(facet, "_faustus_status", lambda: others["faustus"])
    facet._provider_cache = {}


def test_a_model_of_claude_can_be_asked_for_by_its_full_name_and_is_dropped_when_refused(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    _live_claude_catalog(facet, monkeypatch)
    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda name: "claude-test.exe" if name == "claude" else None)
    commands = _capture_popen(monkeypatch)
    offered = lambda: [m["id"] for m in facet._provider_data()["claude"]["catalog"]]            # noqa: E731
    assert offered() == ["default", "opus", "sonnet", "haiku"]
    assert next(l for l in facet.overview()["leaders"] if l["id"] == "claude")["takes_model_names"] is True
    assert next(l for l in facet.overview()["leaders"] if l["id"] == "codex")["takes_model_names"] is False

    # a name nobody kept is the person's to bring in: an agent asking for it is told it is not offered
    assert facet.worker({"leader_id": "claude", "model": "claude-fable-5", "effort": "low", "task": "x"}, "claude-opus-1")["worker"]["state"] == "unavailable"
    assert facet._claude_named_models() == [] and commands == []
    started = facet.worker({"leader_id": "claude", "model": "claude-fable-5", "effort": "low", "task": "x"}, "person")
    command = commands[-1][0]
    assert started["worker"]["state"] == "running" and command[command.index("--model") + 1] == "claude-fable-5"
    assert offered()[-1] == "claude-fable-5" and facet._claude_named_models() == ["claude-fable-5"]
    # once kept, anyone starts a session with it
    assert facet.worker({"leader_id": "claude", "model": "claude-fable-5", "effort": "low", "task": "x"}, "claude-opus-1")["worker"]["state"] == "running"
    assert facet.suggest_worker_name("claude", "claude-fable-5")["name"] == "claude-fable-1"
    # and what the person starts it as is told with the provider, for the next one of that model
    facet.worker({"leader_id": "claude", "model": "claude-fable-5", "effort": "low", "task": "x", "rank": "director"}, "person")
    assert next(l for l in facet.overview()["leaders"] if l["id"] == "claude")["model_ranks"] == {"claude-fable-5": "director"}
    # a name that is not a model's full name is as unknown as before
    for bad in ("fable", "gpt-6", "claude-", "claude fable"):
        assert facet.worker({"leader_id": "claude", "model": bad, "effort": "low", "task": "x"}, "person")["worker"]["state"] == "unavailable"
    assert facet._claude_named_models() == ["claude-fable-5"] and len(commands) == 3
    # a name comes in with a session that started, not with a saved preference; another provider has only its catalog
    assert not facet.set_preferences({"leader_id": "claude", "model": "claude-opus-9", "effort": "low"})["verified"]
    assert "claude-opus-9" not in offered()
    assert facet.worker({"leader_id": "codex", "model": "claude-opus-9", "effort": "low", "task": "x"}, "person")["worker"]["state"] == "unavailable"
    facet.worker({"leader_id": "claude", "model": "claude-opus-9", "effort": "low", "task": "x"}, "person")
    assert offered()[-2:] == ["claude-fable-5", "claude-opus-9"]
    facet.set_preferences({"leader_id": "claude", "model": "claude-fable-5", "effort": "low"}, "person")
    facet.set_model_rank({"leader_id": "claude", "model": "claude-fable-5", "rank": "lead"}, "person")

    # its provider refuses the model itself, at no cost: it is not offered again; any other failure leaves it
    def ends(worker_id, text, cost=0):
        log = facet._worker_log_path(worker_id)
        log.write_text(json.dumps({"type": "result", "is_error": True, "total_cost_usd": cost, "result": text}) + "\n", encoding="utf-8")

        class Gone:
            def wait(self):
                return 1
        facet._monitor_worker(worker_id, Gone(), tmp_path / "no-result.txt")
    ends(started["worker"]["id"], "Something else went wrong")
    ends(started["worker"]["id"], "API Error: 400 this model does not support effort 'max'")
    assert "claude-fable-5" in offered()
    ends(started["worker"]["id"], "There's an issue with the selected model (claude-fable-5). It may not exist or you may not have access to it.", cost=0.2)
    assert "claude-fable-5" in offered()                                   # it was paid for: it ran
    ends(started["worker"]["id"], "There's an issue with the selected model (claude-fable-5). It may not exist or you may not have access to it.")
    assert "claude-fable-5" not in offered() and "claude-opus-9" in offered()
    # with it go the preference and the role this server kept for it
    assert facet._preferences().get("claude") is None and "claude-fable-5" not in facet._model_ranks().get("claude", {})
    # the other refusal of the program's own: a version too old for the model
    facet.worker({"leader_id": "claude", "model": "claude-fable-5", "effort": "low", "task": "x"}, "person")
    assert "claude-fable-5" in offered()
    ends(started["worker"]["id"], 'API Error: 400 {"type":"error","error":{"type":"invalid_request_error","message":"Claude Code 2.1.104 does not support this model; version 2.1.290 or newer is required."}}')
    assert "claude-fable-5" not in offered()
    # the list does not grow for ever: the newest stay
    for n in range(45):
        facet._keep_claude_model(f"claude-test-{n}")
    kept = facet._claude_named_models()
    assert len(kept) == 40 and kept[-1] == "claude-test-44" and "claude-opus-9" not in kept


def test_the_person_says_once_which_rank_the_sessions_of_a_model_start_with(tmp_path, monkeypatch):
    from hoard_link.hub import agora_ranks
    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    store.heartbeat({"agent": "claude-opus-1", "state": "working"})
    store.member_rank_set({"agent": "person", "_person": True, "member": "claude-opus-1", "rank": "lead"})
    _claude_provider(facet)
    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda name: "claude-test.exe" if name == "claude" else None)
    _capture_popen(monkeypatch)
    base = {"leader_id": "claude", "effort": "low", "task": "x"}
    rank = lambda name: agora_ranks.rank_of(store, name)                     # noqa: E731
    kept = lambda: facet._model_ranks().get("claude", {})                    # noqa: E731
    try:
        assert kept() == {}
        # starting one as the person says it for that model, here; the next one of that model needs no telling
        facet.worker({**base, "model": "opus", "name": "claude-a", "rank": "director"}, "person")
        assert kept() == {"opus": "director"}
        assert facet.worker({**base, "model": "opus", "name": "claude-b"}, "person")["rank"] == "director" and rank("claude-b") == "director"
        assert facet.worker({**base, "model": "sonnet", "name": "claude-c"}, "person")["rank"] == "agent"     # another model: the usual
        # an agent starting one of that model still stands no higher than itself, and what it asks for changes nothing kept
        assert facet.worker({**base, "model": "opus", "name": "claude-d"}, "claude-opus-1")["rank"] == "lead"
        facet.worker({**base, "model": "opus", "name": "claude-e", "rank": "support"}, "claude-opus-1")
        assert kept() == {"opus": "director"}
        # said again by the person, also down to the usual rank; and said without starting anything
        facet.worker({**base, "model": "opus", "name": "claude-f", "rank": "agent"}, "person")
        assert kept() == {"opus": "agent"} and facet.worker({**base, "model": "opus", "name": "claude-g"}, "person")["rank"] == "agent"
        saved = facet.set_model_rank({"leader_id": "claude", "model": "haiku", "rank": "support"}, "person")
        assert saved["ok"] and saved["model_ranks"] == {"opus": "agent", "haiku": "support"} == kept()
        assert facet.worker({**base, "model": "haiku", "name": "claude-h"}, "person")["rank"] == "support"
        # only the person does: an agent's word, also with _person in the body of a request, is refused; no tool does it
        assert facet.set_model_rank({"leader_id": "claude", "model": "haiku", "rank": "director"}, "claude-opus-1")["status"] == 403
        refused = facet.post(_request("POST", "/api/agora/console/model_rank", caller="hub", agent=True,
                                      body={"leader_id": "claude", "model": "haiku", "rank": "director", "_person": True}))
        assert refused["status"] == 403 and kept()["haiku"] == "support"
        assert not [name for name in facet.handlers() if "rank" in name]
        for bad in ({"model": "haiku", "rank": "emperor"}, {"model": "no-such-model", "rank": "lead"}, {"model": "haiku"}):
            assert facet.set_model_rank({"leader_id": "claude", **bad}, "person")["status"] == 400
        page = facet.post(_request("POST", "/api/agora/console/model_rank", body={"leader_id": "claude", "model": "sonnet", "rank": "lead"}))
        assert page["ok"] and kept()["sonnet"] == "lead"
        # saving a model and an effort says nothing about roles
        facet.set_preferences({"leader_id": "claude", "model": "sonnet", "effort": "high"}, "claude-opus-1")
        assert kept()["sonnet"] == "lead"
    finally:
        store.close()

def _with_real_agora(facet, tmp_path):
    from hoard_link.hub.agora import Agora
    store = Agora(tmp_path / "agora.db")
    facet.hub.agora = store
    return store


def test_a_session_takes_the_name_it_is_given_and_the_hub_proposes_free_ones(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    store.heartbeat({"agent": "claude-sonnet-1", "state": "working"})          # a name somebody already answers to
    _claude_provider(facet)
    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda name: "claude-test.exe" if name == "claude" else None)
    commands = _capture_popen(monkeypatch)
    try:
        assert facet.suggest_worker_name("claude", "sonnet")["name"] == "claude-sonnet-2"
        assert facet.suggest_worker_name("claude", "default")["name"] == "claude-1"
        assert facet.suggest_worker_name("codex", "gpt-6.1-sol")["name"] == "codex-sol-1"
        assert facet.suggest_worker_name("faustus", "sparks-068db9bc::deepseek-v4.1-flash")["name"] == "faustus-flash-1"
        assert facet.suggest_worker_name("nobody")["ok"] is False
        assert facet.get(_request("GET", "/api/agora/console/name", query={"leader_id": ["claude"], "model": ["opus"]}))["name"] == "claude-opus-1"

        started = facet.worker({"leader_id": "claude", "model": "sonnet", "effort": "low", "task": "Review it.", "name": "Claude-Revisor"})
        worker, command = started["worker"], commands[0][0]
        assert worker["agent_id"] == "claude-revisor" and worker["state"] == "running"
        assert command[command.index("--name") + 1] == "claude-revisor" and "--as claude-revisor hb" in command[-1]
        assert "Your rank on this server is agent" in command[-1]
        assert facet.worker({"leader_id": "claude", "model": "sonnet", "effort": "low", "task": "x"})["worker"]["agent_id"].startswith("claude-worker-")

        # a name is the provider's, well formed and nobody else's
        for bad, status in (("claude-revisor", 409), ("claude-sonnet-1", 409), ("codex-agora", 400), ("claude", 400),
                            ("codex-otro", 400), ("claude-con espacios", 400), ("claude-" + "x" * 60, 400),
                            ("claude-", 400), ("claude-revisor-", 400)):
            out = facet.worker({"leader_id": "claude", "model": "sonnet", "effort": "low", "task": "x", "name": bad})
            assert out["ok"] is False and out["status"] == status, bad
            if status == 409:
                assert out["code"] == "worker_name_in_use" and out["spaces"] == ["ecosystem"]
                assert bad in out["error"] and "ya está en uso" in out["error"]
        assert len(commands) == 2
        # the name of a session that never got to start is free again
        monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda name: None)
        assert facet.worker({"leader_id": "claude", "model": "sonnet", "effort": "low", "task": "x", "name": "claude-otra"})["worker"]["state"] == "unavailable"
        monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda name: "claude-test.exe" if name == "claude" else None)
        assert facet.worker({"leader_id": "claude", "model": "sonnet", "effort": "low", "task": "x", "name": "claude-otra"})["worker"]["state"] == "running"
    finally:
        store.close()


def test_a_session_gets_the_rank_the_person_gives_and_never_more_than_whoever_starts_it(tmp_path, monkeypatch):
    from hoard_link.hub import agora_ranks
    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    store.heartbeat({"agent": "claude-opus-1", "state": "working"})
    store.member_rank_set({"agent": "person", "_person": True, "member": "claude-opus-1", "rank": "lead"})
    _claude_provider(facet)
    monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda name: "claude-test.exe" if name == "claude" else None)
    commands = _capture_popen(monkeypatch)
    base = {"leader_id": "claude", "model": "sonnet", "effort": "low", "task": "x"}
    rank = lambda name: agora_ranks.rank_of(store, name)                     # noqa: E731
    try:
        # the person, from the hub's page or from another of their pages
        facet.post(_request("POST", "/api/agora/console/worker", body={**base, "name": "claude-a", "rank": "director"}))
        assert rank("claude-a") == "director" and "Your rank on this server is director" in commands[-1][0][-1]
        facet.worker({**base, "name": "claude-b", "rank": "director", "_person": True}, "codex-console")
        assert rank("claude-b") == "director"
        with store.db.tx():
            assert store.db.one("SELECT set_by FROM agora_ranks WHERE agent='claude-b'")["set_by"] == "person"
        # an agent starting one: its own rank is the ceiling, whatever it asks for or writes in the body
        facet.worker({**base, "name": "claude-c", "rank": "director"}, "claude-opus-1")
        assert rank("claude-c") == "lead" and "Your rank on this server is lead" in commands[-1][0][-1]
        lowered = facet.worker({**base, "name": "claude-c2", "rank": "director"}, "claude-opus-1")
        assert lowered["rank"] == "lead" and lowered["rank_asked"] == "director"      # it is told what it got
        asked = facet.worker({**base, "name": "claude-c3", "rank": "support"}, "claude-opus-1")
        assert asked["rank"] == "support" and "rank_asked" not in asked
        facet.worker({**base, "name": "claude-d", "rank": "support"}, "claude-opus-1")
        assert rank("claude-d") == "support"
        facet.post(_request("POST", "/api/agora/console/worker", body={**base, "name": "claude-e", "rank": "director", "_person": True},
                            caller="hub", agent=True))
        assert rank("claude-e") == "agent"                                # the body does not make anyone the person
        tool = facet.handlers()["hub_agora_console_worker"]
        tool({**base, "name": "claude-f", "rank": "director", "_person": True, "actor": "claude-opus-1"})
        assert rank("claude-f") == "lead"
        # no rank asked for: an agent like any other, and nothing is written
        facet.worker({**base, "model": "haiku", "name": "claude-g"}, "person")
        assert rank("claude-g") == "agent" and store.db.one("SELECT 1 AS x FROM agora_ranks WHERE agent='claude-g'") is None
        out = facet.worker({**base, "name": "claude-h", "rank": "emperor"}, "person")
        assert out["ok"] is False and out["status"] == 400 and len(commands) == 9
        # a session that cannot start is given no rank
        monkeypatch.setattr("hoard_link.hub.agora_console.shutil.which", lambda name: None)
        refused = facet.worker({**base, "name": "claude-i", "rank": "director"}, "person")
        assert refused["worker"]["state"] == "unavailable" and rank("claude-i") == "agent"

        # a session that fails without ever being on the server leaves no rank under its name, which is free again;
        # one that is on the server keeps the rank it has there
        class Gone:
            def wait(self):
                return 1
        ids = {w["agent_id"]: w["id"] for w in facet._worker_rows()}
        store.heartbeat({"agent": "claude-b", "state": "working"})
        for name in ("claude-a", "claude-b"):
            facet._monitor_worker(ids[name], Gone(), tmp_path / "no-result.txt")
        assert rank("claude-a") == "agent" and rank("claude-b") == "director"
    finally:
        store.close()


@pytest.mark.parametrize("leader,submit,dirty,expected", [
    ("codex", False, False, "incomplete"),
    ("claude", True, True, "incomplete"),
    ("faustus", True, False, "completed"),
])
def test_managed_worker_checks_task_delivery_and_git(tmp_path, monkeypatch, leader, submit, dirty, expected):
    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    agent = leader + "-qa"
    task_id = store.task_add({"agent": agent, "title": "Check delivery", "repo": "QA"})["task"]["id"]
    store.task_claim({"agent": agent, "task_id": task_id})
    if submit:
        store.task_submit({"agent": agent, "task_id": task_id, "summary": "Verified fixture"})
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    subprocess.run(["git", "init", "-q", str(workspace)], check=True)
    if dirty:
        (workspace / "uncommitted.txt").write_text("uncommitted", encoding="utf-8")
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,workspace,created_at,updated_at)"
                   " VALUES('test',?,?, 'model','', 'task','running',?,1,1)",
                   (leader, agent, str(workspace)))
    monkeypatch.setattr(facet, "_tidy_claude_worktree", lambda *a: None)
    facet._monitor_worker("test", SimpleNamespace(wait=lambda: 0), tmp_path / "no-result")
    worker = facet._worker_rows()[0]
    assert worker["state"] == expected
    detail = worker["detail_i18n"]
    assert worker["detail"] == detail["es"]
    task = store.task({"task_id": task_id})
    assert task["task"]["status"] == ("review" if submit else "blocked")
    if expected == "incomplete":
        expected_issue = "sin commit" if dirty else "sin entregar"
        assert detail["es"].startswith("Trabajo incompleto:") and expected_issue in detail["es"]
        assert detail["en"].startswith("Incomplete work:")
        assert ("uncommitted changes" if dirty else "still unsubmitted") in detail["en"]
        assert expected_issue in task["messages"][-1]["body"]
    else:
        assert detail == {"es": "Entrega comprobada en el Ágora.", "en": "Delivery verified in Agora."}


def test_worker_receipt_keeps_historical_text_and_ignores_superseded_translations(tmp_path):
    facet = _facet(tmp_path)
    detail = "Entrega original."
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,model,effort,task,state,detail,created_at,updated_at)"
                   " VALUES('test','codex','model','','task','completed',?,1,1)", (detail,))
    worker = facet._worker_rows()[0]
    assert worker["detail"] == detail and "detail_i18n" not in worker

    with facet._db() as db:
        db.execute("UPDATE workers SET state='running', detail=?, verification=? WHERE id='test'",
                   ("Continuación en curso.", json.dumps({"detail_i18n": {"es": detail, "en": "Original delivery."}})))
    worker = facet._worker_rows()[0]
    assert worker["detail"] == "Continuación en curso." and "detail_i18n" not in worker


def test_worker_delivery_verification_error_has_localized_receipt(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,model,effort,task,state,created_at,updated_at)"
                   " VALUES('test','codex','model','','task','running',1,1)")

    def fail(_worker):
        raise RuntimeError("Fixture failed to verify the delivery.")

    monkeypatch.setattr(facet, "_verify_worker_delivery", fail)
    facet._monitor_worker("test", SimpleNamespace(wait=lambda: 0), tmp_path / "no-result")
    worker = facet._worker_rows()[0]
    assert worker["outcome"] == "verification_error"
    assert worker["detail_i18n"] == {
        "es": "El proceso terminó, pero no se pudo verificar el resultado.",
        "en": "The process ended, but its result could not be verified.",
    }


@pytest.mark.parametrize("restart", [False, True])
def test_interrupted_faustus_worker_continues_original_session_once(tmp_path, monkeypatch, restart):
    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    agent = "faustus-qa"
    task = store.task_add({"agent": agent, "title": "Continue fixture"})["task"]
    store.task_claim({"agent": agent, "task_id": task["id"]})
    log = tmp_path / "first.jsonl"
    if not restart:
        log.write_text(json.dumps({"type": "run_summary", "stop": "inactivity", "idle_timeout": 120,
                                   "error": "no events", "session": "native-child"}), encoding="utf-8")
    command = ["python", "faustus_run.py", "-p", "original", "--url", "http://127.0.0.1:7000",
               "--session", "native-child", "--project-id", "project", "--agent-id", agent,
               "--workspace", str(tmp_path), "--no-timeout"]
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,workspace,created_at,updated_at,"
                   "session_id,faustus_url,launch_command,launch_cwd,log_path) "
                   "VALUES('test','faustus',?,'model','','task','running',?,1,1,'native-child',?,?,?,?)",
                   (agent, str(tmp_path), "http://127.0.0.1:7000", json.dumps(command), str(tmp_path), str(log)))
    monkeypatch.setattr(facet, "_faustus_session_request", lambda method, path, **kw: (
        (200, {"runs": {}, "running": []}) if path == "/api/chat/activity" else (200, [{"id": "native-child"}])))
    commands = []
    popen = subprocess.Popen
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.Popen", lambda cmd, **kw: (
        popen(cmd, **kw) if cmd[0] == "git" else commands.append(cmd) or SimpleNamespace(pid=2)))
    thread = threading.Thread
    monkeypatch.setattr("hoard_link.hub.agora_console.threading.Thread", lambda **kw: (
        SimpleNamespace(start=lambda: None) if kw.get("name", "").startswith("agora-worker-") else thread(**kw)))
    if restart:
        facet._reconcile_workers()
        with facet._db() as db:
            row = db.execute("SELECT * FROM workers WHERE id='test'").fetchone()
        facet._recover_worker(row)
    else:
        facet._monitor_worker("test", SimpleNamespace(wait=lambda: 3), tmp_path / "no-result")
    worker = facet._worker_rows()[0]
    assert worker["state"] == "running" and worker["retry_count"] == 1
    assert worker["workspace"] == str(tmp_path) and worker["session_id"] == "native-child"
    assert commands[0][4:] == command[4:]
    assert "commit" in commands[0][3] and "submit" in commands[0][3]
    cause = "reinicio" if restart else "inactividad tras 2 min"
    assert cause in worker["detail"]
    assert store.task({"task_id": task["id"]})["task"]["status"] == "blocked"
    process = facet._processes["test"]
    process.wait = lambda: 1
    facet._monitor_worker("test", process, tmp_path / "no-result")
    worker = facet._worker_rows()[0]
    assert worker["state"] == "failed" and worker["can_continue"] and len(commands) == 1
    assert "still unsubmitted" in worker["detail_i18n"]["en"]


def test_faustus_checks_the_registered_task_branch_outside_the_space_workspace(tmp_path):
    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    repo, worktree = tmp_path / "repo", tmp_path / "task worktree"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                    "commit", "--allow-empty", "-qm", "Baseline"], check=True)
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-qb", "qa-branch", str(worktree)], check=True)
    store.repo_lookup = lambda name: repo if name == "QA" else None
    agent = "faustus-qa"
    task = store.task_add({"agent": agent, "title": "Check branch worktree", "repo": "QA",
                           "paths": ["draft.txt"]})["task"]
    store.task_claim({"agent": agent, "task_id": task["id"]})
    store.task_submit({"agent": agent, "task_id": task["id"], "summary": "Fixture", "branch": "qa-branch"})
    worker = {"agent_id": agent, "workspace": str(tmp_path), "created_at": 1}
    assert facet._verify_worker_delivery(worker)["issues"] == []
    (worktree / "draft.txt").write_text("dirty", encoding="utf-8")
    assert facet._verify_worker_delivery(worker)["issues"] == [f"Hay cambios sin commit en {worktree.as_posix()}."]


def test_legacy_faustus_receipt_reuses_session_and_replaces_old_time_limit(tmp_path):
    facet = _facet(tmp_path)
    log = tmp_path / "old-run.jsonl"
    log.write_text(json.dumps({"type": "run_start", "session": "native-child", "project_id": "original-project",
                               "agent_id": "faustus-qa", "model": "fixture", "timeout": 1800}), encoding="utf-8")
    row = {"parent_id": "faustus", "agent_id": "faustus-qa", "session_id": "native-child",
           "state": "failed", "launch_command": "", "workspace": str(tmp_path / "worktree"),
           "log_path": str(log), "faustus_url": "http://127.0.0.1:7000", "effort": ""}
    assert facet._worker_can_continue(row)
    command, cwd = facet._worker_launch_spec(row)
    assert cwd == str(tmp_path)
    assert command[command.index("--session") + 1] == "native-child"
    assert command[command.index("--project-id") + 1] == "original-project"
    assert command[command.index("--workspace") + 1] == row["workspace"]
    assert "--no-timeout" in command and "--timeout" not in command


def test_completed_codex_worker_resumes_exact_session_with_follow_up(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    session_id = "aaaaaaaa-1111-2222-3333-bbbbbbbbbbbb"
    worktree = tmp_path / "isolated worktree"
    worktree.mkdir()
    (worktree / ".git").write_text("gitdir: ../metadata", encoding="utf-8")
    sessions = tmp_path / "sessions"
    day = sessions / "2026" / "11" / "21"
    day.mkdir(parents=True)
    (day / f"rollout-fixture-{session_id}.jsonl").write_text(json.dumps({
        "type": "session_meta", "payload": {"id": session_id, "cwd": str(worktree)},
    }), encoding="utf-8")
    log = tmp_path / "completed.jsonl"
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,result,session_id,log_path,"
                   "created_at,updated_at) VALUES('worker','codex','codex-fixture','model','low','task','completed',"
                   "'Previous report',?,?,1,1)", (session_id, str(log)))
    monkeypatch.setattr("hoard_link.hub.agora_console.resolve_paths", lambda: {"codex_sessions": sessions})
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setattr(facet, "_codex_executable", lambda: "codex-test.exe")
    launches = []
    monkeypatch.setattr(subprocess, "Popen", lambda command, **kwargs: (
        launches.append((command, kwargs)) or SimpleNamespace(pid=17)))
    monkeypatch.setattr(facet, "_monitor_worker", lambda *args: None)

    assert facet._worker_rows()[0]["can_continue"]
    tool = facet.handlers()["hub_agora_console_worker"]
    result = tool({"action": "continue", "worker_id": "worker", "actor": "codex-reviewer",
                   "message": "Corrige los puntos de la revisión."})
    assert result["ok"] and result["session_id"] == session_id and result["worker_id"] == "worker"
    command, options = launches[0]
    assert command[:3] == ["codex-test.exe", "exec", "resume"]
    assert command[-2] == session_id and "Corrige los puntos de la revisión." in command[-1]
    assert "--worktree" not in command and options["cwd"] == str(worktree)
    assert facet._worker_rows()[0]["result"] == "Previous report"
    assert result["undo"]["arguments"]["action"] == "stop"
    assert tool({"action": "continue", "worker_id": "worker"})["status"] == 409
    assert len(launches) == 1


@pytest.mark.parametrize("provider", ["codex", "claude", "faustus"])
@pytest.mark.parametrize("launch_state", ["running", "unknown"])
def test_missing_worker_session_offers_replacement_with_context_and_lock_handover(tmp_path, monkeypatch, provider, launch_state):
    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    original, caller = f"{provider}-fixture", "codex-reviewer"
    declared = {"read_paths": [], "write_paths": [str(tmp_path)], "read_budget": 0} if provider == "faustus" else {}
    task = store.task_add({"agent": original, "title": "Replace fixture"})["task"]
    store.task_claim({"agent": original, "task_id": task["id"], "locks": ["path:qa/draft.txt"]})
    store.task_submit({"agent": original, "task_id": task["id"], "summary": "Initial delivery", "reviewer": caller})
    store.task_review({"agent": caller, "task_id": task["id"], "verdict": "changes", "body": "Revise the draft.",
                       "expected_submission_revision": 1})
    from hoard_link.hub.agora_ranks import set_rank
    set_rank(store, original, "support", caller, "ecosystem")
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,result,session_id,log_path,"
                   "created_at,updated_at,worker_file_scope,tool_approval_mode) "
                   "VALUES('worker',?,?,'model','low','Previous assignment','completed','Previous result',?,?,1,1,?,?)",
                   (provider, original, "" if declared else "no-session", str(tmp_path / "old.jsonl"),
                    json.dumps(declared), "auto" if declared else ""))
    assert facet.worker({"action": "continue", "worker_id": "worker"}, caller)["reason"] == "missing_session"

    started = []
    def launch(args, actor, *, worker_id, vitruvius_receipt_agent):
        assert not vitruvius_receipt_agent
        started.append((args, actor, worker_id))
        with facet._db() as db:
            db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,created_at,updated_at) "
                       "VALUES(?,'codex','codex-new','model','low',?,?,1,1)", (worker_id, args["task"], launch_state))
        return {"ok": True, "worker": {"id": worker_id, "state": launch_state}}

    monkeypatch.setattr(facet, "_create_worker", launch)
    monkeypatch.setattr(facet, "_start_replacement_handoff", lambda *_: None)
    options = {"action": "replace", "worker_id": "worker", "task_id": task["id"], "message": "Make the requested correction."}
    first = facet.worker(options, caller)
    assert first["ok"] and first["handover"]["state"] == "waiting_for_worker"
    assert facet.worker(options, caller)["worker_id"] == first["worker_id"]
    assert len(started) == 1 and started[0][1] == caller
    assert started[0][0]["task_id"] == task["id"]
    assert started[0][0].get("file_scope", {}) == declared
    prompt = started[0][0]["task"]
    assert all(text in prompt for text in ("Previous assignment", "Previous result", options["message"], f"#{task['id']}"))
    assert store.task({"task_id": task["id"]})["task"]["owner"] == original
    store.heartbeat({"agent": "codex-new", "state": "working"})
    facet._replacement_handoff("worker")

    after = store.task({"task_id": task["id"]})
    assert after["task"]["owner"] == "codex-new"
    assert after["task"]["status"] == "changes" and after["task"]["submission_revision"] == 1
    assert [lock["owner"] for lock in after["locks"]] == ["codex-new"]
    finished = facet.worker(options, caller)["handover"]
    assert finished["state"] == "transferred" and finished["undo_handover"]["arguments"]["to_agent"] == original


def _worker_with_faustus_session(facet, tmp_path, state):
    agent = "faustus-fixture"
    command = ["python", "faustus_run.py", "-p", "", "--url", "http://127.0.0.1:9",
               "--session", "original", "--project-id", "fixture", "--agent-id", agent]
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,created_at,updated_at,"
                   "session_id,faustus_url,launch_command,launch_cwd,log_path,process_started_at) "
                   "VALUES('worker','faustus',?,'model','','task',?,1,1,'original',?,?,?,?,1)",
                   (agent, state, command[5], json.dumps(command), str(tmp_path), str(tmp_path / "worker.jsonl")))
    return agent


@pytest.mark.parametrize("ledger_available,lang", [(True, "es"), (False, "en"), (None, "en")])
def test_stopped_faustus_worker_new_session_has_an_interruption_notice(tmp_path, monkeypatch, ledger_available, lang):
    from datetime import datetime, timezone

    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    facet.hub.facets = [facet]
    agent = _worker_with_faustus_session(facet, tmp_path, "running")
    store.heartbeat({"agent": agent, "state": "working"})
    task = store.task_add({"agent": agent, "title": "Cut turn fixture"})["task"]
    store.task_claim({"agent": agent, "task_id": task["id"]})
    requests = []
    old_runtime_closed = False

    def request(method, path, *args, **kwargs):
        requests.append(path)
        assert kwargs["base_url"] == "http://127.0.0.1:9"
        if path == "/api/chat/activity":
            return 200, {"runs": {} if old_runtime_closed else {"original": "cut-run"}}
        if path == "/api/chat/stop/original":
            assert method == "POST" and kwargs["expected_run_id"] == "cut-run"
            return 200, {"stopped": True}
        if path == "/api/sessions":
            return 200, []
        assert path == "/api/runs/original/ledger?run_id=cut-run" and method == "GET"
        assert not old_runtime_closed
        if ledger_available is None:
            from http.client import IncompleteRead
            raise IncompleteRead(b"truncated")
        if not ledger_available:
            return 503, None
        return 200, {"replay": {"session_id": "original", "run_id": "cut-run", "event_count": 11, "calls": [
            {"tool": "hub_call_app", "attempts": [{}]},
            {"tool": "hub_call_app", "attempts": [{}, {}]},
            {"tool": "read_file", "attempts": [{"status": "failed"}]},
            {"tool": "not_dispatched", "attempts": []},
        ]}}

    def close(_worker):
        nonlocal old_runtime_closed
        old_runtime_closed = True

    monkeypatch.setattr(facet, "_faustus_session_request", request)
    monkeypatch.setattr(facet, "_close_worker_runtime", close)
    monkeypatch.setattr(threading, "Thread", lambda **_kw: SimpleNamespace(start=lambda: None))

    def worker(action, **args):
        return call(facet.hub, "hub_agora_console_worker",
                    {"action": action, "worker_id": "worker", "actor": agent, **args}, agent=agent)

    before_stop = time.time()
    assert worker("stop")["state"] == "stopped"
    with facet._db() as db:
        row = db.execute("SELECT interrupted_turn FROM workers WHERE id='worker'").fetchone()
    cut_at = json.loads(row["interrupted_turn"])["cut_at"]
    assert before_stop <= cut_at <= time.time()
    continued = worker("continue")
    assert continued.get("code") == "worker_session_unavailable", continued

    started = []
    monkeypatch.setattr(facet, "_create_worker", lambda args, actor, worker_id, vitruvius_receipt_agent: (
        started.append(args) or {"ok": True, "worker": {"state": "running"}}))
    monkeypatch.setattr(facet, "_start_replacement_handoff", lambda *_: None)
    result = worker("replace", task_id=task["id"], lang=lang)
    assert result["ok"], result
    first_line = started[0]["task"].splitlines()[0]
    assert datetime.fromtimestamp(cut_at, timezone.utc).isoformat(timespec="seconds") in first_line
    if ledger_available:
        assert "El turno anterior se cortó" in first_line
        assert "hub_call_app: 2, read_file: 1" in first_line and "not_dispatched" not in first_line
        assert "si no recuerdas un resultado, di que no lo recuerdas; no lo niegues" in first_line
    else:
        assert "The previous turn was interrupted" in first_line
        assert "Execution ledger unavailable" in first_line and "hub_call_app" not in first_line
    assert sum("/ledger" in path for path in requests) == 1


@pytest.mark.parametrize("saved", ["{", "[]", '{"cut_at":1e300}', '{"cut_at":1,"counts":{"x":-1}}'])
def test_invalid_interruption_data_degrades_to_a_notice(tmp_path, saved):
    facet = _facet(tmp_path)
    row = {"id": "test", "state": "failed", "parent_id": "faustus", "interrupted_turn": saved}
    notice = facet._interrupted_worker_notice(row, "en")
    assert "Execution ledger unavailable" in notice


def test_completed_faustus_worker_continues_without_an_interruption_notice(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    _worker_with_faustus_session(facet, tmp_path, "completed")
    responses = {"/api/chat/activity": {"runs": {}}, "/api/sessions": [{"id": "original"}]}
    monkeypatch.setattr(facet, "_faustus_session_request", lambda method, path, **kw: (200, responses[path]))
    launches = []
    monkeypatch.setattr("hoard_link.hub.agora_console.launch_worker",
                        lambda config, cmd, **kw: launches.append(cmd) or SimpleNamespace(pid=123))
    monkeypatch.setattr(facet, "_resumed_worker", lambda row, *_args: {"ok": True, "session_id": row["session_id"]})
    answer = facet.worker({"action": "continue", "worker_id": "worker", "message": "Next fixture turn"})
    assert answer == {"ok": True, "session_id": "original"}
    prompt = launches[0][3]
    assert "Next fixture turn" in prompt
    assert "previous turn was interrupted" not in prompt and "turno anterior se cortó" not in prompt


@pytest.mark.parametrize("partial", [False, True])
def test_failed_faustus_worker_records_its_attempts_before_closing_the_runtime(tmp_path, monkeypatch, partial):
    facet = _facet(tmp_path)
    _worker_with_faustus_session(facet, tmp_path, "running")
    path = "/api/runs/original/ledger"
    responses = {
        path + "?limit=1": {"session_id": "original", "runs": [
            {"run_id": "cut", "first_at": "2026-11-27T00:00:00Z", "events": 9},
        ]},
        path + "?run_id=cut": {"replay": {"session_id": "original", "run_id": "cut", "event_count": 9,
                                         "calls": [{"tool": "hub_call_app", "attempts": [{}]}]}},
    }
    process = SimpleNamespace(wait=lambda: 1)
    facet._processes["worker"] = process
    steps = []
    def request(method, path, **kw):
        assert not steps
        if partial:
            from http.client import IncompleteRead
            raise IncompleteRead(b"partial")
        return 200, responses[path]
    monkeypatch.setattr(facet, "_faustus_session_request", request)
    monkeypatch.setattr(facet, "_close_worker_runtime", lambda worker: steps.append(worker))
    monkeypatch.setattr(facet, "_verify_worker_delivery", lambda worker: {"issues": []})
    monkeypatch.setattr(facet, "_post_worker_status", lambda *_args: None)
    monkeypatch.setattr(facet, "_forget_rank_of_absent", lambda _agent: None)
    facet._monitor_worker("worker", process, tmp_path / "absent-result.txt")
    with facet._db() as db:
        row = db.execute("SELECT state,interrupted_turn FROM workers WHERE id='worker'").fetchone()
    assert row["state"] == "failed" and steps == ["worker"]
    snapshot = json.loads(row["interrupted_turn"])
    assert snapshot["cut_at"] > 1 and snapshot["counts"] == (None if partial else {"hub_call_app": 1})


def test_recovery_adopts_only_the_recorded_runtime_process(tmp_path, monkeypatch):
    from hoard_link.hub import procs
    facet = _facet(tmp_path)
    row = {"id": "worker", "runtime_pid": 1200, "runtime_started_at": 77.0}
    monkeypatch.setattr(procs, "proc_info", lambda pid: SimpleNamespace(created_at=78.0))
    facet._adopt_worker_runtime(row)
    assert not facet._faustus_runtimes

    killed = []
    monkeypatch.setattr(procs, "proc_info", lambda pid: SimpleNamespace(created_at=77.0))
    monkeypatch.setattr(procs, "terminate_tree", lambda pid, **kw: killed.append((pid, kw)))
    facet._adopt_worker_runtime(row)
    facet._close_worker_runtime("worker")
    assert killed == [(1200, {"created_at": 77.0})]
    assert not facet._faustus_runtimes


def _fixture_repo(tmp_path):
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                    "commit", "--allow-empty", "-qm", "Baseline"], check=True)
    return repo


def _commit_in(folder, name):
    (folder / name).write_text(name, encoding="utf-8")
    subprocess.run(["git", "-C", str(folder), "add", name], check=True)
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                    "commit", "-qm", f"Add {name}"], check=True)
    return subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
@pytest.mark.parametrize("secondary,expected", [("known", "completed"), ("unknown", "completed"),
                                                ("missing_commit", "incomplete")])
def test_managed_worker_checks_each_repository_in_a_grouped_delivery(tmp_path, secondary, expected):
    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    hub_repo = _fixture_repo(tmp_path / "hub")
    other_repo = _fixture_repo(tmp_path / "other")
    hub_tree, other_tree = tmp_path / "hub worktree", tmp_path / "other worktree"
    for repo, worktree in ((hub_repo, hub_tree), (other_repo, other_tree)):
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-qb", "worker-branch", str(worktree)], check=True)
    hub_commit = _commit_in(hub_tree, "hub.txt")
    other_commit = _commit_in(other_tree, "other.txt")
    repos = {"Hoard Hub": hub_repo}
    if secondary != "unknown":
        repos["Second repo"] = other_repo
    store.repo_lookup = repos.get
    agent = "codex-qa"
    task_id = store.task_add({"agent": agent, "title": "Grouped delivery", "repo": "Hoard Hub"})["task"]["id"]
    store.task_claim({"agent": agent, "task_id": task_id})
    store.task_submit({"agent": agent, "task_id": task_id, "summary": "Fixture", "branch": "worker-branch",
                       "commits_by_repo": {"Hoard Hub": [hub_commit], "Second repo": [
                           "f" * 40 if secondary == "missing_commit" else other_commit]}})
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,workspace,created_at,updated_at)"
                   " VALUES('test','codex',?,'model','','task','running',?,1,1)", (agent, str(hub_tree)))
    facet._monitor_worker("test", SimpleNamespace(wait=lambda: 0), tmp_path / "no-result")
    worker = facet._worker_rows()[0]
    assert worker["state"] == expected
    if secondary == "unknown":
        assert "Second repo" in worker["detail"] and "no está registrado" in worker["detail"]
        assert "repository Second repo is unregistered" in worker["detail_i18n"]["en"]
        assert "is unregistered" not in worker["detail_i18n"]["es"]
        assert "no está registrado" not in worker["detail_i18n"]["en"]
        warning, = worker["verification_warnings"]
        assert "Second repo" in warning
    elif secondary == "missing_commit":
        assert "ffffffffffff no están en el repositorio Second repo" in worker["detail"]
        assert "ffffffffffff are missing from repository Second repo" in worker["detail_i18n"]["en"]
    else:
        assert "verification_warnings" not in worker
        (other_tree / "draft.txt").write_text("dirty", encoding="utf-8")
        verification = facet._verify_worker_delivery(worker)
        assert verification["issues"] == [f"Hay cambios sin commit en {other_tree.as_posix()}."], verification


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_legacy_delivery_stays_unverified_until_its_branch_is_recorded(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    repo = _fixture_repo(tmp_path)
    worktree = tmp_path / "research" / "repo-task"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-qb", "task-branch", str(worktree)], check=True)
    commit = _commit_in(worktree, "done.txt")
    unrelated = tmp_path / "unrelated"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "--detach", str(unrelated), commit], check=True)
    (unrelated / "unrelated.txt").write_text("another worker's file", encoding="utf-8")
    store.repo_lookup = lambda name: repo if name == "QA" else None
    agent = "faustus-qa"
    task = store.task_add({"agent": agent, "title": "Deliver", "repo": "QA", "paths": ["done.txt"]})["task"]
    store.task_claim({"agent": agent, "task_id": task["id"]})
    store.task_submit({"agent": agent, "task_id": task["id"], "summary": "Fixture", "commits": [commit]})
    worker = {"agent_id": agent, "workspace": "", "created_at": 1}

    calls = []
    git = facet._git_worker_info

    def observe(path, *args, **kwargs):
        calls.append((path, args))
        return git(path, *args, **kwargs)

    monkeypatch.setattr(facet, "_git_worker_info", observe)
    result = facet._verify_worker_delivery(worker)
    assert result["issues"] == []
    assert "commits sin verificar" in result["warnings"][0]
    assert not any(args[0] == "status" for _, args in calls)

    store.task_submit({"agent": agent, "task_id": task["id"], "summary": "Branch recorded",
                       "commits": [commit[:10]], "branch": "task-branch"})
    calls.clear()
    result = facet._verify_worker_delivery(worker)
    assert result["issues"] == result["warnings"] == []
    assert [args[0] for _, args in calls].count("worktree") == 1
    assert [(Path(path), args[0]) for path, args in calls if args[0] == "status"] == [(worktree, "status")]
    assert all(Path(path) != unrelated for path, _ in calls)
    (worktree / "stray.txt").write_text("left over", encoding="utf-8")
    assert facet._verify_worker_delivery(worker)["issues"] == [f"Hay cambios sin commit en {worktree.as_posix()}."]
    (worktree / "stray.txt").unlink()

    # the worker moved on: its worktree holds a descendant of the submitted commit
    later = _commit_in(worktree, "more.txt")
    result = facet._verify_worker_delivery(worker)
    assert later != commit and result["issues"] == result["warnings"] == []
    (worktree / "stray.txt").write_text("left over", encoding="utf-8")
    assert len(facet._verify_worker_delivery(worker)["issues"]) == 1

    # a commit the repository does not have is a real problem
    unknown = store.task_add({"agent": agent, "title": "Lost", "repo": "QA", "paths": ["x"]})["task"]
    store.task_claim({"agent": agent, "task_id": unknown["id"]})
    store.task_submit({"agent": agent, "task_id": unknown["id"], "summary": "Fixture", "commits": ["f" * 40]})
    calls.clear()
    issues = facet._verify_worker_delivery(worker)["issues"]
    assert any("no están en el repositorio QA" in issue for issue in issues)
    assert [args[0] for _, args in calls].count("worktree") == 1


def test_delivery_git_checks_share_one_deadline_and_note_timeout(tmp_path, monkeypatch):
    from hoard_link.hub import agora_console

    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    store.repo_lookup = lambda name: tmp_path
    agent = "codex-qa"
    task_id = store.task_add({"agent": agent, "title": "Bounded verification", "repo": "QA"})["task"]["id"]
    store.task_claim({"agent": agent, "task_id": task_id})
    store.task_submit({"agent": agent, "task_id": task_id, "summary": "Fixture", "commits": ["a1b2c3d"]})
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,workspace,created_at,updated_at)"
                   " VALUES('test','codex',?,'model','','task','running',?,1,1)", (agent, str(tmp_path)))
    elapsed = 0.0
    monkeypatch.setattr(agora_console, "time", SimpleNamespace(time=time.time, monotonic=lambda: elapsed))
    monkeypatch.setattr(agora_console, "DELIVERY_VERIFY_TIMEOUT_S", 3.0)
    calls = []

    def slow_git(path, *args, timeout, **kwargs):
        nonlocal elapsed
        calls.append((args[0], timeout))
        elapsed += 2.0
        if timeout < 2.0:
            raise subprocess.TimeoutExpired(args, timeout)
        return subprocess.CompletedProcess(args, 0, stdout=tmp_path.as_posix() + "\n")

    monkeypatch.setattr(facet, "_git_worker_info", slow_git)
    facet._monitor_worker("test", SimpleNamespace(wait=lambda: 0), tmp_path / "no-result")
    assert calls == [("rev-parse", 3.0), ("worktree", 1.0)]
    receipt, = facet._worker_rows()
    assert receipt["outcome"] == "unverified"
    assert "sin verificar" in receipt["detail_i18n"]["es"]
    assert "timed out" in receipt["detail_i18n"]["en"]
    result = store.task({"task_id": task_id})
    assert result["task"]["status"] == "review"
    assert any("se agotó el plazo" in message["body"] for message in result["messages"])


def test_stop_request_defers_delivery_verification(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    agent = "faustus-qa"
    task_id = store.task_add({"agent": agent, "title": "Stop fixture"})["task"]["id"]
    store.task_claim({"agent": agent, "task_id": task_id})
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,session_id,faustus_url,"
                   "created_at,updated_at) VALUES('test','faustus',?,'model','','task','running','session',?,1,1)",
                   (agent, "http://127.0.0.1:1"))
    monkeypatch.setattr(facet, "_faustus_session_request", lambda method, path, *args, **kw: (
        (200, {"runs": {"session": "run"}}) if method == "GET" else (200, {"stopped": True})))
    seen = []
    monkeypatch.setattr(facet, "_verify_worker_delivery", lambda worker: (
        seen.append(worker["id"]) or {"tasks": [task_id], "issues": []}))
    queued = []
    monkeypatch.setattr(threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: queued.append(kw)))
    response = facet.worker({"action": "stop", "worker_id": "test"})
    assert response["ok"] and response["state"] == "stopped"
    assert not seen
    job, = queued
    job["target"](*job["args"])
    assert seen == ["test"]
    assert store.task({"task_id": task_id})["task"]["status"] == "blocked"


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_loose_files_in_the_folder_a_session_started_in_do_not_spoil_a_delivery_made_elsewhere(tmp_path):
    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    repo = _fixture_repo(tmp_path)
    worktree = tmp_path / "work" / "repo-task"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-qb", "task-branch", str(worktree)], check=True)
    commit = _commit_in(worktree, "done.txt")
    started_in = tmp_path / "hub"                                        # where the session was started: another repository
    subprocess.run(["git", "init", "-q", str(started_in)], check=True)
    (started_in / "scratch-test.py").write_text("print(1)", encoding="utf-8")
    store.repo_lookup = lambda name: repo if name == "QA" else None
    agent = "claude-worker-aaaaaaaa"
    task = store.task_add({"agent": agent, "title": "Deliver", "repo": "QA", "paths": ["done.txt"]})["task"]
    store.task_claim({"agent": agent, "task_id": task["id"]})
    store.task_submit({"agent": agent, "task_id": task["id"], "summary": "Fixture", "commits": [commit]})

    result = facet._verify_worker_delivery({"agent_id": agent, "workspace": str(started_in), "created_at": 1})
    assert result["issues"] == [] and result["tasks"] == [task["id"]]

    # but when the task is about the repository the session started in, what it left there still counts
    store.repo_lookup = lambda name: started_in if name == "QA" else None
    subprocess.run(["git", "-C", str(started_in), "add", "scratch-test.py"], check=True)
    subprocess.run(["git", "-C", str(started_in), "-c", "user.name=F", "-c", "user.email=f@example.test",
                    "commit", "-qm", "Scratch"], check=True)
    own = subprocess.run(["git", "-C", str(started_in), "rev-parse", "HEAD"], capture_output=True, text=True,
                         check=True).stdout.strip()
    second = store.task_add({"agent": agent, "title": "Own", "repo": "QA", "paths": ["a"]})["task"]
    store.task_claim({"agent": agent, "task_id": second["id"]})
    store.task_submit({"agent": agent, "task_id": second["id"], "summary": "Fixture", "commits": [own]})
    (started_in / "loose.txt").write_text("left", encoding="utf-8")
    issues = facet._verify_worker_delivery({"agent_id": agent, "workspace": str(started_in), "created_at": 1})["issues"]
    assert [i for i in issues if "sin commit" in i] == [f"Hay cambios sin commit en {started_in.as_posix()}."]


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_childs_worktree_of_the_hub_is_retired_with_its_loose_changes_written_into_the_thread(tmp_path):
    facet = _facet(tmp_path)
    store = _with_real_agora(facet, tmp_path)
    hub = _fixture_repo(tmp_path)

    def session(worker_id):
        name = f"agora-claude-{worker_id[:8]}"
        folder = hub / ".claude" / "worktrees" / name
        subprocess.run(["git", "-C", str(hub), "worktree", "add", "-qb", f"worktree-{name}", str(folder)], check=True)
        return name, folder

    def branches():
        return subprocess.run(["git", "-C", str(hub), "branch", "--list"], capture_output=True, text=True).stdout

    agent = "claude-worker-bbbbbbbb"
    task = store.task_add({"agent": agent, "title": "Elsewhere"})["task"]
    store.task_claim({"agent": agent, "task_id": task["id"]})
    posted = []
    facet._post_worker_status = lambda worker, text, verification: posted.append(text)
    verification = {"issues": [], "tasks": [task["id"]]}

    # loose files and nothing committed: written into the thread, then the folder and its empty branch go
    name, folder = session("bbbbbbbb-1111")
    (folder / "scratch-test.py").write_text("print('scratch')", encoding="utf-8")
    assert facet._retire_claude_worktree({"id": "bbbbbbbb-1111", "agent_id": agent}, verification, hub) is True
    assert not folder.exists() and name not in branches()
    assert len(posted) == 1 and "scratch-test.py" in posted[0] and "print('scratch')" in posted[0]

    # commits that are nowhere else: the worktree and its branch stay, nothing is posted
    name, folder = session("cccccccc-2222")
    _commit_in(folder, "work.txt")
    (folder / "loose.txt").write_text("left", encoding="utf-8")
    assert facet._retire_claude_worktree({"id": "cccccccc-2222", "agent_id": agent}, verification, hub) is False
    assert (folder / "loose.txt").is_file() and name in branches() and len(posted) == 1

    # changes that do not fit in the thread are not thrown away
    name, folder = session("dddddddd-3333")
    (folder / "big.txt").write_text("x" * 20000, encoding="utf-8")
    assert facet._retire_claude_worktree({"id": "dddddddd-3333", "agent_id": agent}, verification, hub) is False
    assert (folder / "big.txt").is_file() and len(posted) == 1

    # no task to report to: they stay as well; a worktree left as found simply goes
    name, folder = session("eeeeeeee-4444")
    (folder / "loose.txt").write_text("left", encoding="utf-8")
    assert facet._retire_claude_worktree({"id": "eeeeeeee-4444", "agent_id": agent}, {"issues": [], "tasks": []}, hub) is False
    name, clean = session("ffffffff-5555")
    assert facet._retire_claude_worktree({"id": "ffffffff-5555", "agent_id": agent}, verification, hub) is True
    assert not clean.exists()


def test_a_finished_claude_child_has_its_worktree_retired_whatever_the_outcome(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    retired = []
    monkeypatch.setattr(facet, "_retire_claude_worktree", lambda worker, verification, root=None: retired.append(worker["id"]))
    for n, code in enumerate((0, 1)):
        with facet._db() as db:
            db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,created_at,updated_at) "
                       "VALUES(?,?,?,?,?,?,'running',1,1)", (f"claude-end-{n}", "claude", f"claude-worker-1234567{n}", "haiku", "low", "task"))
        facet._monitor_worker(f"claude-end-{n}", SimpleNamespace(wait=lambda code=code: code), tmp_path / "none.txt")
    assert retired == ["claude-end-0", "claude-end-1"]


def test_legacy_dedicated_continuation_replaces_implicit_workspace(tmp_path, monkeypatch):
    from hoard_link.hub import agora_faustus

    facet = _facet(tmp_path)
    profile = tmp_path / "profile"
    profile.mkdir()
    assets = profile / "assets"
    log = tmp_path / "worker.jsonl"
    log.touch()
    legacy_scope = agora_faustus.file_scope(str(profile), {"read_paths": [str(assets)]})
    command = ["python", "runner.py", "--session", "original", "--agent-id", "faustus-fixture",
               "--project-id", "project", "--model", "fixture-model", "--url", "http://127.0.0.1:49100",
               "--workspace", str(profile), "--approve", "-p", ""]
    old_url, new_url = "http://127.0.0.1:49100", "http://127.0.0.1:49101"
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,log_path,session_id,"
                   "created_at,updated_at,faustus_url,workspace,runtime_endpoint,launch_command,launch_cwd,"
                   "worker_file_scope) VALUES('legacy','faustus','faustus-fixture','fixture','','task',"
                   "'incomplete',?,'original',1,1,?,?,'http://models.example/v1',?,?,?)",
                   (str(log), old_url, str(profile), json.dumps(command), str(tmp_path), json.dumps(legacy_scope)))
    launched = []
    rebound = []

    def start(*args, file_scope, resume):
        assert resume
        launched.append(file_scope)
        return {"url": new_url, "tool_approval_mode": "auto"}

    def request(method, path, fields=None, *, base_url):
        if base_url == old_url:
            return 503, {}
        assert base_url == new_url
        if path == "/api/chat/activity":
            return 200, {"running": [], "runs": {}}
        if path == "/api/sessions":
            return 200, [{"id": "original"}]
        assert method == "PATCH" and path == "/api/projects/project"
        rebound.append(fields["workspace"])
        return 200, fields

    monkeypatch.setattr(agora_faustus, "start_pc", start)
    monkeypatch.setattr(facet, "_faustus_session_request", request)
    monkeypatch.setattr(facet, "_resumed_worker", lambda *_: {"ok": True})
    monkeypatch.setattr("hoard_link.hub.agora_console.subprocess.Popen", lambda *args, **kwargs: SimpleNamespace(pid=1))
    assert facet._continue_worker("legacy")["ok"]
    workspace, = rebound
    persisted, = facet._worker_rows()
    assert persisted["workspace"] == workspace != str(profile)
    assert agora_faustus.owns_worker_workspace(facet, "faustus-fixture", workspace)
    assert persisted["file_scope"] == launched[0] == {**legacy_scope, "workspace": workspace}
    assert persisted["session_id"] == "original"
    with facet._db() as db:
        resumed = json.loads(db.execute("SELECT launch_command FROM workers WHERE id='legacy'").fetchone()[0])
    assert resumed[resumed.index("--workspace") + 1] == workspace and "--approve" not in resumed
