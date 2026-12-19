"""Exercise native resource contracts without making Windows security changes."""

from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

from hoard_link.hub.worker_service.acceptance_evidence import verify_step
from hoard_link.hub.worker_service.delegation_store import STORE_NAME, DelegationStore
from hoard_link.hub.worker_service.pilot_grant_bridge import GrantRelay
from hoard_link.hub.worker_service.pilot_grants import PilotGrants
from hoard_link.hub.worker_service.protocol import ProtocolError
from hoard_link.hub.worker_service.runtime import WorkerService
from hoard_link.hub.worker_service.windows_evidence import session_zero
from hoard_link.hub.worker_service.windows_inventory import WindowsInventory
from hoard_link.hub.worker_service.windows_layout import (
    OWNER_RIGHTS, TRAVERSE, ConfigurationResource, DirectoryResource, directory_policy,
)

HUB = "S-1-5-21-10-20-30-1001"
SERVICE = "S-1-5-21-10-20-30-1002"
A = "S-1-5-21-10-20-30-1003"
B = "S-1-5-21-10-20-30-1004"
INSTALLATION = "1" * 32


def test_layout_keeps_private_profiles_and_separates_inbox_and_outputs(tmp_path):
    layout = directory_policy(tmp_path, SERVICE, HUB, {"A": A, "B": B})
    assert (0, 0, TRAVERSE, HUB) in layout["acl"].aces
    assert {ace[3] for ace in layout["acl"].aces if ace[2] == TRAVERSE} == {HUB, SERVICE, A, B}
    for name, subject, peer in (("A", A, B), ("B", B, A)):
        private = layout["profile_" + name]
        assert private.path.is_relative_to(tmp_path / "state" / "jobs" / name)
        assert private.sddl().startswith("O:BAD:P")
        assert private.aces[0][3] == OWNER_RIGHTS
        assert subject in {ace[3] for ace in private.aces}
        assert {peer, HUB}.isdisjoint(ace[3] for ace in private.aces)
        assert HUB in {ace[3] for ace in layout["out_" + name].aces}
    for name in ("config", "control", "inbox"):
        assert {A, B}.isdisjoint(ace[3] for ace in layout[name].aces)
    with pytest.raises(ProtocolError, match="principals_conflict"):
        directory_policy(tmp_path, SERVICE, HUB, {"A": A, "B": A})


def test_directory_inventory_declines_replaced_or_repermissioned_objects(tmp_path):
    root = tmp_path / "pilot"
    spec = directory_policy(root, SERVICE, HUB, {"A": A, "B": B})["acl"]
    policies = {}

    class FileSystem:
        def require_policy(self, expected):
            if policies.get(expected.path) != expected.aces:
                raise ProtocolError("synthetic_dacl_changed")

        def create(self, expected):
            expected.path.mkdir()
            policies[expected.path] = expected.aces

        def remove(self, expected):
            expected.path.rmdir()

    resource = DirectoryResource(root, lambda: spec, FileSystem())
    resource.create()
    proof = resource.inspect(None)
    with pytest.raises(ProtocolError, match="identity_changed"):
        resource.remove({**proof, "file_id": proof["file_id"] - 1})
    policies[root] = ()
    with pytest.raises(ProtocolError, match="synthetic_dacl_changed"):
        resource.remove(proof)
    assert root.exists()
    policies[root] = spec.aces
    resource.remove(proof)
    assert resource.inspect(proof) is None


def test_config_rollback_uses_the_persisted_identity_without_its_source(tmp_path):
    source = tmp_path / "source.key"
    source.write_bytes(b"synthetic public key")
    target = tmp_path / "hub.key"
    resource = ConfigurationResource(target, source.read_bytes)
    resource.create()
    proof = resource.inspect(None)
    source.unlink()
    assert resource.inspect(proof) == proof
    resource.remove(proof)
    assert not target.exists()


def test_config_file_with_changed_contents_is_preserved(tmp_path):
    file = tmp_path / "service.json"
    resource = ConfigurationResource(file, lambda: b"configured")
    resource.create()
    proof = resource.inspect(None)
    file.write_bytes(b"foreign")
    with pytest.raises(ProtocolError, match="pilot_config_contents_changed"):
        resource.remove(proof)
    assert file.read_bytes() == b"foreign"


class Seal:
    def __init__(self):
        self.values = {}
        self.calls = 0

    def protect(self, value, entropy):
        self.calls += 1
        ciphertext = uuid4().bytes
        self.values[(entropy, ciphertext)] = value
        return ciphertext

    def unprotect(self, value, entropy):
        return self.values[(entropy, value)]


def test_relay_seals_one_grant_under_service_identity_and_returns_no_secret(tmp_path, monkeypatch):
    from hoard_link.hub.worker_service import pilot

    control = tmp_path / "_qa" / "pilot-service" / INSTALLATION / "state" / "control"
    control.mkdir(parents=True)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    identity = {"session": 0, "user_sid": SERVICE, "station_visible": False}
    seal = Seal()
    with pytest.raises(ProtocolError, match="wrong_service_identity"):
        DelegationStore(control, INSTALLATION, SERVICE, {**identity, "user_sid": HUB}, seal)
    store = DelegationStore(control, INSTALLATION, SERVICE, identity, seal, clock=lambda: 10)
    grants = PilotGrants(tmp_path / "grant.db", clock=lambda: 10)
    raw = grants.issue(INSTALLATION)

    def route(path, token):
        assert path.endswith(f"/{INSTALLATION}/check") and token == raw["token"]
        return (200 if grants.permits(INSTALLATION, token) else 401), {}

    monkeypatch.setattr(pilot, "request", route)
    spec = tmp_path / "worker-pilot-relay.json"
    spec.write_text(json.dumps({"installation_id": INSTALLATION, "hub_sid": HUB,
                                "signing_blob": str(tmp_path / "worker-pilot-signing.dpapi")}))
    seen = []
    reactor = WorkerService({"control": control, "inbox": inbox, "pilot_installation_id": INSTALLATION},
                            lambda *_: pytest.fail("unexpected launch"), delegation=store,
                            probes={"acl_canary": lambda: seen.append("acl") or {"jobs": {}},
                                    "provider_canary": lambda: seen.append("codex") or {"provider": "codex"}})

    class Client:
        def request(self, action, arguments):
            return reactor.dispatch({"id": uuid4().hex, "operation": action, "arguments": arguments})

    def make_client(policy):
        assert Path(policy["signing_blob"]).parent == tmp_path
        return Client()

    relay = GrantRelay(tmp_path, INSTALLATION, HUB, grants, client_factory=make_client)
    try:
        assert relay.binding() == {"stored": False}
        with pytest.raises(ProtocolError, match="pilot_native_canary_disabled"):
            relay.canary("acl_canary")
        assert not seen
        with pytest.raises(ProtocolError, match="pilot_delegated_probe_missing"):
            relay.delegated_check()
        with pytest.raises(ProtocolError, match="pilot_ordinary_admission_disabled"):
            Client().request("start", {"job_id": "test", "input_id": "once"})
        fields = {"installation": INSTALLATION, "token": raw["token"], "expires": raw["expires"], "service_sid": SERVICE}
        receipt = relay.deliver(fields)
        assert receipt == {"stored": True, "grant_id": INSTALLATION, "service_sid": SERVICE, "expires": raw["expires"]}
        assert relay.deliver(fields) == receipt
        assert relay.delegated_check() == {"grant_id": INSTALLATION, "status": 200}
        assert relay.canary("acl_canary") == {"jobs": {}} and seen == ["acl"]
        with pytest.raises(ProtocolError, match="pilot_provider_requires_revoked_grant"):
            relay.canary("provider_canary")
        assert seal.calls == 1 and raw["token"].encode() not in (control / STORE_NAME).read_bytes()
        with pytest.raises(ProtocolError, match="pilot_delegation_already_bound"):
            store.provision({"installation": INSTALLATION, "token": "f" * 64, "expires": str(raw["expires"])})
        assert relay.binding() == receipt
        key = tmp_path / "worker-pilot-signing.dpapi"
        public_key = tmp_path / "worker-pilot-public.key"
        key.write_bytes(b"synthetic")
        public_key.write_bytes(b"public fixture")
        with pytest.raises(ProtocolError, match="pilot_signing_key_still_in_use"):
            relay.discard_signing()
        assert key.exists() and public_key.exists()
        grants.revoke(INSTALLATION)
        assert relay.delegated_check() == {"grant_id": INSTALLATION, "status": 401}
        assert relay.canary("provider_canary") == {"provider": "codex"} and seen == ["acl", "codex"]
        with pytest.raises(ProtocolError, match="pilot_ordinary_admission_disabled"):
            Client().request("start", {"job_id": "test", "input_id": "different"})
        with pytest.raises(ProtocolError, match="relay_rejected"):
            relay.deliver(fields)
        assert relay.discard_signing()["signing_key_absent"]
        assert relay.discard_signing()["signing_key_absent"]
        assert not key.exists() and not public_key.exists()
    finally:
        reactor.close()


def test_signed_session_zero_must_match_native_identity_and_is_only_part_of_receipt():
    known = {"pid": 37, "created_filetime": 990, "session": 0, "user_sid": SERVICE,
             "privileges": ["SeChangeNotifyPrivilege", "SeIncreaseQuotaPrivilege"]}
    signed = {**known, "ready": True, "station_visible": False, "station": "Service-0-0"}
    for other in ({**signed, "pid": 97}, {**signed, "created_filetime": 991},
                  {**signed, "user_sid": HUB}, {**signed, "station_visible": True}):
        with pytest.raises(ProtocolError, match="evidence_mismatch"):
            session_zero(known, other, SERVICE)
    evidence = session_zero(known, signed, SERVICE)
    assert evidence["hub_signature_accepted"] and evidence["scm_created_filetime"] == 990
    with pytest.raises(ProtocolError, match="evidence does not authorise"):
        verify_step("session0", evidence, {}, {"service_sid": SERVICE})
    with pytest.raises(ProtocolError, match="native_administrative_run_not_authorized"):
        WindowsInventory.require_complete_acceptance(None)


def test_retention_requires_a_fresh_signed_before_and_after_for_this_installation(tmp_path):
    from hoard_link.hub.worker_service.native_plan import verify_retention
    from hoard_link.hub.worker_service.protocol import encode

    ed = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    owner = ed.Ed25519PrivateKey.generate()
    handoff = tmp_path / "retained-handoff"
    handoff.mkdir()
    plan = {"installation_id": INSTALLATION, "native": {
        "host": "FIXTURE-PC", "retained_ids": ["hub-bundle", "version"],
        "retention_key": owner.public_key().public_bytes_raw().hex(),
    }}
    files = {"hub-bundle": "a" * 64, "version": "b" * 64}

    def save(stage, signed_stage, rows):
        msg = ["pilot-retention/v1", signed_stage, INSTALLATION, "FIXTURE-PC", rows]
        proof = {"files": rows, "signature": owner.sign(encode(msg)).hex()}
        (handoff / f"{INSTALLATION}.{stage}.json").write_text(json.dumps(proof))

    save("before", "before", files)
    saved = verify_retention(plan, tmp_path, "before")
    save("after", "before", files)
    with pytest.raises(ProtocolError, match="pilot_retention_signature_invalid"):
        verify_retention(plan, tmp_path, "after")
    save("after", "after", {**files, "version": "c" * 64})
    assert verify_retention(plan, tmp_path, "after") != saved
    save("after", "after", files)
    assert verify_retention(plan, tmp_path, "after") == saved


def test_pilot_plan_binds_bundle_and_handoffs_to_the_same_qa_tree(tmp_path):
    from hashlib import sha256
    from hoard_link.hub.worker_service.native_plan import bundle_hashes, paths_for_plan

    qa = tmp_path / "_qa"
    bundle = qa / "bundle"
    bundle.mkdir(parents=True)
    (bundle / "controller.exe").write_bytes(b"reviewed")
    hub = qa / "pilot-data" / INSTALLATION
    hub.mkdir(parents=True)
    service = qa / "pilot-service" / INSTALLATION
    service.parent.mkdir()
    evidence = qa / "evidence"
    ready = evidence / "hub-handoff" / f"{INSTALLATION}.hub-ready.json"
    ready.parent.mkdir(parents=True)
    ready.write_text("{}")
    plan = {"installation_id": INSTALLATION, "hub_data_dir": str(hub), "hub_ready": str(ready),
            "native": {"bundle": str(bundle), "root": str(service)}}
    assert paths_for_plan(plan) == (bundle, evidence)
    assert bundle_hashes(bundle) == {"controller.exe": sha256(b"reviewed").hexdigest()}
    foreign = tmp_path / "other"
    foreign.mkdir()
    plan["native"]["bundle"] = str(foreign)
    with pytest.raises(ProtocolError, match="pilot_paths_not_co_located"):
        paths_for_plan(plan)


def test_native_windows_profile_must_match_the_exact_dedicated_leaf(tmp_path):
    from hoard_link.hub.worker_service.windows_profile import validate_profile_path

    allowed = tmp_path / "HoardAgoraWorker"
    allowed.mkdir()
    foreign = tmp_path / "untouched"
    foreign.mkdir()
    assert validate_profile_path(allowed, allowed) == allowed
    with pytest.raises(ProtocolError, match="pilot_profile_path_not_owned"):
        validate_profile_path(foreign, allowed)
    assert foreign.exists()


def test_console_canary_receipt_requires_child_in_a_private_session_zero_job():
    from hoard_link.hub.worker_service.console_check import validate_report

    parent = {"pid": 80, "session": 0, "user_sid": SERVICE, "station": "Service-0-0",
              "desktop": "HoardAgora-1", "station_visible": False, "inside_job": True}
    child = {**parent, "pid": 81, "console_pids": [81]}
    assert validate_report(parent, child, SERVICE, launched_pid=80)["inside_service_job"]
    for changed in ({**child, "session": 1}, {**child, "inside_job": False},
                    {**child, "console_pids": [80, 81]}, {**child, "desktop": "Default"}):
        with pytest.raises(ProtocolError, match="native_console_canary_invalid"):
            validate_report(parent, changed, SERVICE, launched_pid=80)


def test_independent_signer_must_bind_distinct_pid_same_sid_and_same_service():
    from hoard_link.hub.worker_service.signer_check import inspect_signer_report

    parent = {"pid": 1, "user_sid": HUB}
    child = {"pid": 2, "user_sid": HUB, "desktop": "HoardAgora-7", "has_console_window": False}
    peer = {"ready": True, "pid": 5, "user_sid": SERVICE, "created_filetime": 20}
    report = {"caller": child, "service": peer}
    assert inspect_signer_report(report, parent, 2, peer)
    for other in ({**report, "caller": {**child, "user_sid": A}},
                  {**report, "caller": {**child, "pid": 1}},
                  {**report, "service": {**peer, "created_filetime": 21}}):
        with pytest.raises(ProtocolError, match="native_independent_signer_unconfirmed"):
            inspect_signer_report(other, parent, 2, peer)



@pytest.mark.skipif(sys.platform != "win32", reason="exercises the Win32 probe bindings with doubles")
def test_acl_probe_measures_each_live_process_and_token_against_both_jobs(tmp_path, monkeypatch):
    import win32api
    import win32event
    import win32security

    from hoard_link.hub.worker_service import acl_check, pipe_windows, windows_launch

    root = tmp_path / "_qa" / "pilot-service" / INSTALLATION
    control = root / "state/control"
    control.mkdir(parents=True)
    (root / "config").mkdir()
    for job in ("A", "B"):
        for leaf in ("profile", "temporary"):
            (root / "state/jobs" / job / leaf).mkdir(parents=True)
    identity = {"user_sid": SERVICE, "session": 0, "station_visible": False, "station": "Service-0"}
    policy = {"control": control, "service_sid": SERVICE, "pilot_job_sids": {"A": A, "B": B},
              "runtime_sid": "runtime", "pilot_installation_id": INSTALLATION}
    pids, handles, calls, stopped = {}, {}, [], []
    current = None

    def launch(argv, *, job_sid, **kwargs):
        name = "A" if job_sid == A else "B"
        pid = 101 if name == "A" else 202
        pids[pid], handles[pid + 20] = job_sid, job_sid
        return SimpleNamespace(pid=pid, handle=pid + 20, poll=lambda: None)

    def report(process, log, **kwargs):
        row = {**identity, "desktop": f"HoardAgora-{process.pid}", "inside_job": True, "pid": process.pid,
               "job_sid": pids[process.pid], "has_console_window": False,
               "default_dacl": [list(ace) for ace in windows_launch.worker_aces(SERVICE, pids[process.pid])]}
        return {"initial": row, "descendant": {**row, "pid": process.pid + 1}}

    @contextmanager
    def impersonate(sid, job, runtime):
        nonlocal current
        assert sid == SERVICE and runtime == "runtime"
        current = job
        yield
        current = None

    def opened(kind, rights, target):
        calls.append((current, kind, rights, target))
        return current == target

    def directory(path, access):
        parts = path.relative_to(root).parts
        return access == 1 and parts[:2] == ("state", "jobs") and current == policy["pilot_job_sids"][parts[2]]

    monkeypatch.setattr(windows_launch, "launch", launch)
    monkeypatch.setattr(acl_check, "controller", lambda path: path / "ignored.exe")
    monkeypatch.setattr(acl_check, "wait_worker_report", report)
    monkeypatch.setattr(acl_check, "stop_worker", lambda worker: stopped.append(worker.pid))
    monkeypatch.setattr(acl_check, "restricted_context", impersonate)
    monkeypatch.setattr(acl_check, "_event", lambda *args: None)
    monkeypatch.setattr(pipe_windows, "close", lambda _: None)
    monkeypatch.setattr(acl_check, "_dir", directory)
    monkeypatch.setattr(acl_check, "_opens", lambda get: get())
    monkeypatch.setattr(win32api, "OpenProcess", lambda rights, inherit, pid: opened("process", rights, pids[pid]))
    monkeypatch.setattr(win32security, "OpenProcessToken", lambda process, rights: opened("token", rights, handles[process]))
    monkeypatch.setattr(win32event, "OpenEvent",
                        lambda rights, inherit, name: opened("event", rights, policy["pilot_job_sids"][name[-1]]))
    proof = acl_check.access_receipt(policy, identity)
    verify_step("effective-acl", proof, {}, {"service_sid": SERVICE, "job_sids": {"A": A, "B": B}})
    for subject in (A, B):
        for target in (A, B):
            assert (subject, "process", 0x1000, target) in calls
            assert (subject, "token", 8, target) in calls
    assert sorted(stopped) == [101, 202]
    for row in proof["jobs"].values():
        assert row["own_access"]["tokens"] is True and row["peer_access"]["processes"] is False
        assert row["workers"]["initial"]["default_dacl"] == row["workers"]["descendant"]["default_dacl"]

    monkeypatch.setattr(win32security, "OpenProcessToken", lambda process, rights: True)
    with pytest.raises(ProtocolError, match="evidence does not authorise"):
        verify_step("effective-acl", acl_check.access_receipt(policy, identity), {},
                    {"service_sid": SERVICE, "job_sids": {"A": A, "B": B}})
    parent = SimpleNamespace(pid=101)
    observed = report(parent, None)
    observed["descendant"]["desktop"] = "HoardAgora-foreign"
    with pytest.raises(ProtocolError, match="native_acl_worker_receipt_invalid"):
        acl_check.validate_workers(observed, parent.pid, SERVICE, A)


@pytest.mark.parametrize("fault", [None, "resume", "account", "quota", "turn"])
def test_provider_checks_quota_and_resumes_with_a_fresh_app_server(fault):
    from hoard_link.hub.agora_capacity import build_usage_report
    from hoard_link.hub.worker_service.provider_check import round_trip

    verified = {"type": "chatgpt", "accountId": "synthetic"}
    quota = {"rateLimits": {"primary": {"usedPercent": 21}}}
    expected = build_usage_report(verified, quota)["pool_id"]
    events = []

    class Rpc:
        def __init__(self, index):
            self.index = index

        def call(self, method, params=None):
            events.append((self.index, method))
            if method == "account/read":
                return {"account": {**verified, "accountId": "other"} if fault == "account" and self.index else verified}
            if method == "account/rateLimits/read":
                return {"rateLimits": {"primary": {}}} if fault == "quota" and self.index else quota
            if method == "thread/start":
                assert self.index == 0 and params["sandbox"] == "read-only" and params["approvalPolicy"] == "never"
            else:
                assert method == "thread/resume" and self.index == 1 and params["threadId"] == "thread-123"
            return {"thread": {"id": "other" if fault == "resume" and self.index else "thread-123",
                               "modelProvider": "openai", "ephemeral": False}}

        def turn(self, session):
            assert session == "thread-123"
            events.append((self.index, "turn"))
            if self.index and fault == "turn":
                raise ProtocolError("pilot_codex_turn_failed")

    @contextmanager
    def connect():
        index = sum(method == "open" for _, method in events)
        events.append((index, "open"))
        try:
            yield Rpc(index)
        finally:
            events.append((index, "closed"))

    if fault:
        with pytest.raises(ProtocolError, match="pilot_codex_"):
            round_trip(connect, expected)
    else:
        result = round_trip(connect, expected)
        assert result == {"provider": "codex", "account_id": expected, "remaining_percent": 79,
                          "session_id": "thread-123", "resumed_session_id": "thread-123", "credential_valid": True}
        assert events.index((0, "closed")) < events.index((1, "open"))
        assert (0, "turn") in events and (1, "turn") in events


def test_provider_inventory_checks_same_grant_and_always_stops_maintenance(monkeypatch):
    inventory = WindowsInventory.__new__(WindowsInventory)
    inventory.installation = INSTALLATION
    events = []
    statuses = iter((401, 403, 401, 200, 200))

    def delegated(grant):
        events.append(("check", grant))
        return next(statuses)

    def request(path, fields):
        assert path == "provider-canary" and fields == {"installation": INSTALLATION}
        events.append(("provider", path))
        return {"maintenance_only": True}

    monkeypatch.setattr(inventory, "check_delegated_access", delegated)
    monkeypatch.setattr(inventory, "_grant_request", request)
    monkeypatch.setattr(inventory, "start_service", lambda sid, timeout: events.append(("start", sid)) or "Running")
    monkeypatch.setattr(inventory, "stop_service", lambda timeout: events.append(("stop", None)) or "Stopped")
    state = {"grant_id": INSTALLATION, "service_sid": SERVICE}
    assert inventory.observe("synthetic-provider", state, 480)["grant_still_revoked"]
    assert events == [("check", INSTALLATION), ("start", SERVICE), ("provider", "provider-canary"),
                      ("check", INSTALLATION), ("stop", None)]
    events.clear()
    with pytest.raises(ProtocolError, match="pilot_provider_grant_reactivated"):
        inventory.observe("synthetic-provider", state, 480)
    assert events[-1] == ("stop", None)
    events.clear()
    with pytest.raises(ProtocolError, match="pilot_provider_requires_revoked_grant"):
        inventory.observe("synthetic-provider", state, 480)
    assert events == [("check", INSTALLATION)]


def test_bundle_probe_manifest_requires_codex_and_rejects_escape_and_aliases():
    from hoard_link.hub.worker_service.native_plan import probe_files

    hashes = {"HoardAgoraPilotCtl.exe": "a" * 64, "provider/codex.exe": "b" * 64}
    plan = {"native": {"bundle_hashes": hashes}, "provider": "codex", "provider_account_id": "codex-" + "f" * 40}
    assert probe_files(plan) == hashes
    for name in ("../other.exe", "Provider/CODEX.EXE", "provider//extra.exe", "NUL.txt", "provider"):
        with pytest.raises(ProtocolError, match="pilot_bundle_path"):
            probe_files({**plan, "native": {"bundle_hashes": {**hashes, name: "f" * 64}}})
    with pytest.raises(ProtocolError, match="pilot_codex_profile_not_sealed"):
        probe_files({**plan, "provider": "other"})



def test_codex_probe_requires_a_completed_turn_and_never_answers_server_requests():
    from io import BytesIO

    from hoard_link.hub.worker_service.provider_check import AppServer

    reply = {"id": 1, "result": {"turn": {"id": "turn-1"}}}
    finished = {"method": "turn/completed", "params": {
        "threadId": "thread-1", "turn": {"id": "turn-1", "status": "completed"}}}

    def client(*frames):
        wire = b"".join(json.dumps(frame).encode() + b"\n" for frame in frames)
        return AppServer(SimpleNamespace(stdout=BytesIO(wire), stdin=BytesIO()))

    rpc = client(finished, reply)
    rpc.turn("thread-1")
    request = json.loads(rpc.process.stdin.getvalue())
    assert request["method"] == "turn/start" and request["params"]["threadId"] == "thread-1"
    with pytest.raises(ProtocolError, match="pilot_codex_rpc_incomplete"):
        client(reply).turn("thread-1")
    with pytest.raises(ProtocolError, match="pilot_codex_rpc_unexpected"):
        client(reply, {"id": 8, "method": "item/commandExecution/requestApproval"}).turn("thread-1")


@pytest.mark.skipif(sys.platform != "win32", reason="exercises the Win32 launch bindings with doubles")
def test_provider_receipt_must_open_own_store_and_deny_peer_write_or_replace(tmp_path, monkeypatch):
    from hoard_link.hub.worker_service import acl_check, provider_check, windows_launch

    root = tmp_path / "_qa" / "pilot-service" / INSTALLATION
    control, cwd = root / "state/control", root / "worktrees/A"
    profile, temporary = root / "state/jobs/A/profile", root / "state/jobs/A/temporary"
    store = profile / provider_check.SECRET_STORE
    for directory in (control, cwd, temporary, store.parent):
        directory.mkdir(parents=True)
    store.write_bytes(b"synthetic")
    jobs = {"A": A, "B": B}
    policy = {"control": control, "service_sid": SERVICE, "pilot_job_sids": jobs, "runtime_sid": "runtime",
              "pilot_installation_id": INSTALLATION, "pilot_provider_account": "codex-" + "a" * 40}
    identity = {"session": 0, "station_visible": False, "user_sid": SERVICE, "station": "Service-0"}
    current, leaked, stopped = None, False, []

    @contextmanager
    def impersonate(sid, job, runtime):
        nonlocal current
        assert (sid, runtime) == (SERVICE, "runtime")
        current = job
        yield
        current = None

    def open_path(path, mask):
        assert path in (store, store.parent)
        return current == A or (leaked and current == B and path == store.parent and mask == 0x40)

    def launch(argv, *, cwd, env, job_sid, **kwargs):
        assert "provider-worker" in argv and job_sid == A and env["CODEX_HOME"] == str(profile)
        assert "CODEX_API_KEY" not in env and "OPENAI_API_KEY" not in env
        assert "HOARD_HUB_TOKEN" not in env and str(cwd) == str(root / "worktrees/A")
        return 211

    monkeypatch.setattr(acl_check, "controller", lambda path: path / "controller.exe")
    monkeypatch.setattr(acl_check, "_dir", open_path)
    monkeypatch.setattr(acl_check, "restricted_context", impersonate)
    monkeypatch.setattr(acl_check, "stop_worker", stopped.append)
    monkeypatch.setattr(acl_check, "wait_worker_report", lambda *args, **kwargs: {"credential_valid": True})
    monkeypatch.setattr(windows_launch, "launch", launch)
    assert provider_check.provider_receipt(policy, identity) == {
        "credential_valid": True, "other_job_denied": True, "maintenance_only": True}
    assert stopped == [211]
    leaked = True
    with pytest.raises(ProtocolError, match="pilot_codex_peer_store_accessible"):
        provider_check.provider_receipt(policy, identity)
    assert stopped == [211]
