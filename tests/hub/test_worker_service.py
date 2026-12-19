from __future__ import annotations

import json
from uuid import uuid4

import pytest

from hoard_link.hub.worker_service.adapter import HubWorkerService
from hoard_link.hub.worker_service.protocol import (
    ProtocolError, decode, encode, serve_request, signing_input,
)
from hoard_link.hub.worker_service.runtime import WorkerService


def request(op, args, *, identity=None):
    return {"id": identity or uuid4().hex, "operation": op, "arguments": args}


def test_duplicate_or_oversized_frames_are_rejected():
    with pytest.raises(ProtocolError, match="duplicate_field"):
        decode(b'{"x":1,"x":2}')
    with pytest.raises(ProtocolError, match="frame_too_large"):
        encode({"x": "a" * 4096})


def test_signed_command_cannot_be_changed_or_replayed():
    crypto = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    key = crypto.Ed25519PrivateKey.generate()
    seen = []
    original = request("ping", {})

    class Channel:
        def __init__(self, envelope=None, tamper=False):
            self.frames = []
            self.envelope = envelope
            self.tamper = tamper

        def send(self, data):
            self.frames.append(decode(data))

        def receive(self):
            if self.envelope is None:
                message = signing_input(self.frames[0]["challenge"], original)
                outgoing = original if not self.tamper else {**original, "operation": "stop"}
                self.envelope = encode({"request": outgoing, "signature": key.sign(message).hex()})
            return self.envelope

    live = Channel()
    dispatch = lambda row: seen.append(row) or {"ready": True}
    serve_request(live, key.public_key(), dispatch)
    assert live.frames[-1]["ok"] is True
    replay = Channel(live.envelope)
    serve_request(replay, key.public_key(), dispatch)
    assert replay.frames[-1] == {"ok": False, "error": "unauthorised"}
    tampered = Channel(tamper=True)
    serve_request(tampered, key.public_key(), dispatch)
    assert tampered.frames[-1]["ok"] is False
    assert seen == [original]


class Child:
    pid = 490

    def __init__(self):
        self.code = None

    def poll(self):
        return self.code

    def terminate(self):
        self.code = 125

    def close(self):
        pass


@pytest.fixture
def service_state(tmp_path):
    paths = {name: tmp_path / name for name in ("control", "inbox", "workspace", "output")}
    for directory in paths.values():
        directory.mkdir()
    runner = tmp_path / "fixture.exe"
    runner.touch()
    policy = {
        "control": str(paths["control"]),
        "inbox": str(paths["inbox"]),
        "providers": {"fixture": {"executable": str(runner), "prefix": ["--fixed"]}},
        "worktrees": {"slot": {"job_id": "fixed", "job_sid": "fixture", "providers": ["fixture"],
                               "path": str(paths["workspace"]), "output": str(paths["output"])}},
    }
    children = []

    def launch(argv, *, cwd, env, log, job_sid):
        assert argv[:2] == [str(runner), "--fixed"]
        assert cwd == paths["workspace"]
        assert job_sid == "fixture"
        child = Child()
        children.append(child)
        log.write(b'{"fixture":true}\n')
        return child

    service = WorkerService(policy, launch)
    try:
        yield service, paths, policy, children
    finally:
        service.close()


def test_persistent_operation_is_idempotent_and_conflict_is_rejected(service_state):
    service, paths, policy, launched = service_state
    (paths["inbox"] / "first.json").write_text(json.dumps({"arguments": ["task"]}), encoding="utf-8")
    args = {"job_id": "fixed", "provider": "fixture", "worktree_id": "slot", "input_id": "first"}
    policy["providers"]["separate"] = policy["providers"]["fixture"]
    with pytest.raises(ProtocolError, match="unregistered_job"):
        service.dispatch(request("start", {**args, "provider": "separate"}))
    message = request("start", args)
    assert service.dispatch(message) == {"pid": 490, "running": True}
    assert service.dispatch(message) == {"pid": 490, "running": True}
    assert len(launched) == 1
    conflict = request("start", {**args, "input_id": "changed"}, identity=message["id"])
    with pytest.raises(ProtocolError, match="request_id_conflict"):
        service.dispatch(conflict)
    with pytest.raises(ProtocolError, match="run_already_recorded"):
        service.dispatch(request("start", args))
    handle = {"job_id": "fixed", "input_id": "first"}
    assert service.dispatch(request("stop", handle)) == {"stop_requested": True}
    assert service.dispatch(request("status", handle))["code"] == 125


@pytest.mark.parametrize("effect_before_error", [False, True])
def test_interrupted_stop_rechecks_the_same_run_before_retrying(service_state, monkeypatch, effect_before_error):
    service, paths, _, children = service_state
    (paths["inbox"] / "first.json").write_text(json.dumps({"arguments": ["task"]}), encoding="utf-8")
    key = {"job_id": "fixed", "input_id": "first"}
    service.dispatch(request("start", {**key, "provider": "fixture", "worktree_id": "slot"}))
    child, = children
    calls = 0

    def terminate():
        nonlocal calls
        calls += 1
        if calls > 1 or effect_before_error:
            child.code = 125
        if calls == 1:
            raise OSError("transient termination failure")

    monkeypatch.setattr(child, "terminate", terminate)
    stop = request("stop", key)
    with pytest.raises(OSError, match="transient termination failure"):
        service.dispatch(stop)
    assert service.dispatch(request("status", key))["running"] is not effect_before_error
    conflict = request("stop", {**key, "input_id": "different"}, identity=stop["id"])
    with pytest.raises(ProtocolError, match="request_id_conflict"):
        service.dispatch(conflict)
    assert service.dispatch(stop) == {"stop_requested": True}
    assert service.dispatch(stop) == {"stop_requested": True}
    assert service.dispatch(request("status", key))["code"] == 125
    assert calls == (1 if effect_before_error else 2)


def test_durable_manifest_recovers_a_mutation_interrupted_before_the_sid_was_saved(tmp_path):
    from hoard_link.hub.worker_service.install_journal import InstallJournal

    plan = {"installation_id": "fixture-install", "purpose": "synthetic"}
    path = tmp_path / "install-state.json"
    live = {}

    class Resource:
        def inspect(self, expected):
            return live.copy() or None

        def create(self):
            live["sid"] = "fixture-sid"
            raise OSError("interruption after apply")

        def remove(self, expected):
            assert live == expected
            live.clear()

    resources = {"account": Resource()}
    journal = InstallJournal(path, plan, resources, open_new=True)
    with pytest.raises(OSError, match="interruption"):
        journal.provision()
    assert journal.state["resources"]["account"]["state"] == "creating"

    reopened = InstallJournal(path, plan, resources)
    reopened.reconcile()
    assert reopened.state["resources"]["account"]["identity"] == {"sid": "fixture-sid"}
    live["sid"] = "foreign-sid"
    with pytest.raises(ProtocolError, match="pilot_target_identity_changed"):
        reopened.remove()
    assert live["sid"] == "foreign-sid"
    live["sid"] = "fixture-sid"
    reopened.remove()
    reopened.verify_removed()
    reopened.remove()
    reopened.verify_removed()


def test_pilot_grant_is_installation_bound_and_revocable_without_a_service(tmp_path):
    from hoard_link.hub.worker_service.pilot_grants import PilotGrants

    now = 10
    grants = PilotGrants(tmp_path / "grants.sqlite3", clock=lambda: now)
    issued = grants.issue("installation-A")
    token = issued["token"]
    assert grants.status("installation-A")["state"] == "active"
    assert "token" not in grants.status("installation-A")
    assert grants.permits("installation-A", token)
    assert not grants.permits("installation-B", token)
    assert grants.revoke("installation-A")["state"] == "revoked"
    assert not grants.permits("installation-A", token)
    with pytest.raises(ProtocolError, match="pilot_grant_already_recorded"):
        grants.issue("installation-A")
    issued = grants.issue("installation-B")
    now += 1800
    assert grants.status("installation-B")["state"] == "expired"
    assert not grants.permits("installation-B", issued["token"])


def test_active_status_can_recover_without_a_second_start(service_state, tmp_path):
    service, paths, policy, launched = service_state
    status_failures = 1

    class Client:
        def request(self, action, args, *, request_id=None):
            nonlocal status_failures
            if action == "status" and status_failures:
                status_failures -= 1
                raise OSError("temporary pipe failure")
            return service.dispatch(request(action, args, identity=request_id))

    class StopSignal:
        def is_set(self):
            return False

        def wait(self, delay):
            launched[0].code = 0

    bridge = HubWorkerService(policy, Client())
    process = bridge.start("worker", "fixture", ["ignored", "task"], paths["workspace"],
                           tmp_path / "worker.jsonl", tmp_path / "worker.result.txt")
    observed = []
    assert process.wait(StopSignal(), observed.append) == 0
    assert observed == [False, True] and len(launched) == 1


def test_bridge_uses_registered_workspace_and_mirrors_receipts(service_state, tmp_path):
    service, paths, policy, launched = service_state

    class Client:
        def request(self, action, args, *, request_id=None):
            return service.dispatch(request(action, args, identity=request_id))

    bridge = HubWorkerService(policy, Client())
    log, result = tmp_path / "worker.jsonl", tmp_path / "worker.result.txt"
    metadata = (tmp_path / "worker.service.json")
    with pytest.raises(ProtocolError, match="unregistered_worker_service_workspace"):
        bridge.start("worker", "fixture", ["ignored", "task"], tmp_path, log, result)
    process = bridge.start("worker", "fixture", ["ignored", str(result), str(paths["workspace"])],
                           paths["workspace"], log, result)
    recorded = json.loads(metadata.read_text(encoding="utf-8"))
    assert recorded["worker_id"] == "worker"
    assert process.poll() is None
    assert log.read_bytes() == b'{"fixture":true}\n'
    input_id = recorded["identity"]["input_id"]
    (paths["output"] / f"{input_id}.txt").write_text("fixture result", encoding="utf-8")
    launched[0].code = 0
    recovered = bridge.recover({"id": "worker", "pid": 490, "log_path": str(log),
                                "process_started_at": None}, tmp_path)
    assert recovered.wait() == 0
    assert log.read_bytes() == b'{"fixture":true}\n'
    assert result.read_text(encoding="utf-8") == "fixture result"
