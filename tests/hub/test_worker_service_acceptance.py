"""Administrative acceptance with a simulated host and an isolated grant store."""

from __future__ import annotations

import json

import pytest

from hoard_link.hub.worker_service import acceptance
from hoard_link.hub.worker_service.acceptance_evidence import REMOVAL_CHECKS, provider_removal_binding, verify_step
from hoard_link.hub.worker_service.install_journal import InstallJournal
from hoard_link.hub.worker_service.native_plan import verify_provider_removal
from hoard_link.hub.worker_service.pilot_grants import PilotGrants
from hoard_link.hub.worker_service.protocol import ProtocolError, encode


class Resource:
    def __init__(self, identity, name, events):
        self.identity, self.name, self.events = identity, name, events
        self.present = False

    def inspect(self, expected):
        if self.present:
            return self.identity
        return None

    def create(self):
        self.present = True
        self.events.append(("create", self.name))

    def remove(self, expected):
        assert expected == self.identity
        self.present = False
        self.events.append(("remove", self.name))


class Pilot:
    def __init__(self, path):
        self.plan = {"installation_id": "a" * 32, "hub_sid": "S-1-5-21-11-22-33-1001",
                     "hub_url": "http://127.0.0.1:54167", "hub_data_dir": str(path / "hub"),
                     "provider": "synthetic", "provider_account_id": "synthetic-profile",
                     "native": {"host": "FIXTURE-PC"}}
        self.hub = {"sid": self.plan["hub_sid"], "url": self.plan["hub_url"], "data_dir": self.plan["hub_data_dir"],
                    "pid": 36, "created_filetime": 12}
        self.manifest = path / "install-state.json"
        self.grants = PilotGrants(path / "grants.db")
        self.events = []
        self.hub_alive = True
        self.hub_reachable = True
        self.lose_revocation = False
        self.running = False
        self.credentials = None
        self.sid = "S-1-5-21-11-22-33-1002"
        sids = {"account": self.sid, "A": "S-1-5-21-11-22-33-1003", "B": "S-1-5-21-11-22-33-1004"}
        order = ("account", "runtime", "A", "B", "rights", "acl", "profile_A", "profile_B", "signing", "service")
        self.resources = {name: Resource({"marker": name} if name not in sids else {"sid": sids[name]},
                                         name, self.events) for name in order}
        self.fail_delivery = False
        self.fail_start = False
        self.bad_pipe_identity = False
        self.dirty_removal = False
        self.lose_shutdown = False
        self.provider_authorized = False
        self.interrupt_provider = False
        self.provider_proof = None

    def provider_removal_evidence(self, state):
        return self.provider_proof

    def publish_provider_removal(self, status):
        assert not self.provider_authorized, "fake provider must be revoked by its owner"
        binding = provider_removal_binding(self.plan, json.loads(self.manifest.read_text()))
        self.provider_proof = {**binding, "status": status, "receipt_sha256": "f" * 64}

    def authenticated_hub(self, plan):
        assert plan == self.plan
        if not self.hub_alive or not self.hub_reachable:
            raise OSError("isolated Hub unavailable")
        return self.hub, "fixture-admin"

    def request(self, path, token, *, post=False):
        assert self.hub_alive and token == "fixture-admin"
        installation = self.plan["installation_id"]
        if path == "/api/worker-pilot/shutdown":
            assert post
            if self.lose_shutdown:
                self.lose_shutdown = False
                raise OSError("shutdown interrupted before the request")
            self.events.append("hub-shutdown")
            self.hub_alive = False
            return 200, {"ok": True}
        prefix = "/api/worker-pilot/grants/" + installation
        assert path.startswith(prefix)
        if path.endswith("/issue"):
            assert post
            assert json.loads(self.manifest.read_text())["delegation"] == "issuing"
            return 201, self.grants.issue(installation)
        if path.endswith("/revoke"):
            assert post
            self.events.append(("revoke", "Running" if self.running else "Stopped"))
            revoked = self.grants.revoke(installation)
            if self.lose_revocation:
                self.lose_revocation = False
                raise OSError("grant revocation reply lost")
            return 200, revoked
        assert path.endswith("/check") and not post
        return 200, {"ok": True}

    def operations(self):
        return self.resources.items()

    def require_complete_acceptance(self):
        pass

    def check_manifest_root(self, folder):
        assert folder == self.manifest.parent

    def preflight(self, hub, timeout, *, journal=None):
        assert timeout > 0 and hub == self.hub
        return dict.fromkeys(("host_matches", "watcher_active", "rollback_ready", "targets_available",
                              "no_installed_paths_or_ports"), True)

    def deliver_delegation(self, sid, grant, timeout):
        assert sid == self.sid and timeout > 0
        self.credentials = (sid, grant["token"])
        if self.fail_delivery:
            raise OSError("delivery interrupted")

    def delegation_binding(self, sid, grant_id):
        return bool(self.credentials and self.credentials[0] == sid and self.grants.permits(grant_id, self.credentials[1]))

    def start_service(self, sid, timeout):
        assert sid == self.sid and timeout > 0
        assert all(item.present for item in self.resources.values())
        self.events.append("scm-start")
        if self.fail_start:
            raise OSError("synthetic SCM startup failure")
        self.running = True
        return "Running"

    def close_admission(self, timeout):
        self.events.append("close-admission")
        self.running = False

    def stop_service(self, timeout):
        self.events.append("scm-stop")
        self.running = False
        return "Stopped"

    def check_delegated_access(self, grant_id):
        return 200 if self.grants.permits(grant_id, self.credentials[1]) else 401

    def check_quiescence(self):
        self.events.append("checked-quiescence")

    def prepare_removal(self, state, timeout):
        assert state["rollback_ready"] is True and self.running is False
        self.credentials = None

    def removal_evidence(self, state, timeout):
        assert state["state"] == "removed" and all(not res.present for res in self.resources.values())
        assert self.credentials is None
        observed = dict.fromkeys(REMOVAL_CHECKS, True)
        if self.dirty_removal:
            observed["aces_removed"] = False
        return observed

    def hub_closed(self, observed, timeout):
        assert observed == self.hub
        return not self.hub_alive

    def observe(self, phase, state, timeout):
        first = {"user_sid": state["service_sid"], "pid": 51, "session": 0,
                 "station": "Service-0-x", "station_visible": False}
        if phase == "session0":
            return {**first, "scm_state": "Running", "pipe_pid": 99 if self.bad_pipe_identity else first["pid"],
                    "scm_created_filetime": 112, "pipe_created_filetime": 112,
                    "privileges": ["SeChangeNotifyPrivilege", "SeIncreaseQuotaPrivilege"],
                    **dict.fromkeys(("hub_signature_accepted", "other_user_rejected", "missing_key_rejected",
                                    "incorrect_signature_rejected", "same_sid_signer_accepted"), True)}
        if phase == "new-console":
            return {"parent": first, "new_console": {**first, "pid": 52, "console_pids": [52]},
                    "observer_active": True, "inside_service_job": True, "new_default_windows": 0,
                    "new_watcher_lines": 0, "new_console_hosts_outside_session0": 0}
        if phase == "effective-acl":
            return {"jobs": {name: {"user_sid": self.sid, "job_sid": sid,
                                   "checked_objects": ["directories", "events", "files", "processes", "tokens"],
                                   **dict.fromkeys(("own_objects_allowed", "peer_objects_denied", "default_dacl_initial",
                                                   "default_dacl_descendant", "ungranted_denied", "admission_denied",
                                                   "owner_write_denied"), True)}
                             for name, sid in state["job_sids"].items()}}
        assert phase == "synthetic-provider"
        assert self.grants.status(state["grant_id"])["state"] == "revoked"
        assert json.loads(self.manifest.read_text())["provider_attempted"] is True
        self.provider_authorized = True
        if self.interrupt_provider:
            raise OSError("provider interrupted after opening a session")
        return {"provider": self.plan["provider"], "account_id": self.plan["provider_account_id"],
                "remaining_percent": 85, "session_id": "synthetic-turn", "resumed_session_id": "synthetic-turn",
                "credential_valid": True, "other_job_denied": True, "grant_still_revoked": True, "maintenance_only": True}

    def phase(self, name, prior=None):
        result = self.manifest.with_name(f"result-{name}.json")
        acceptance.run(self.plan, name, result, 3, prior, native=self, manifest=self.manifest)
        data = json.loads(result.read_text())
        assert data["step"] == name and data["ok"] is True and data["installation_id"] == self.plan["installation_id"]
        return data["evidence"]


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    host = Pilot(tmp_path)
    monkeypatch.setattr(acceptance, "_hub", host.authenticated_hub)
    monkeypatch.setattr(acceptance, "request", host.request)
    return host


@pytest.fixture
def signed_handoff(pilot, monkeypatch):
    crypto = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    owner = crypto.Ed25519PrivateKey.generate()
    pilot.plan["native"]["provider_revocation_key"] = owner.public_key().public_bytes_raw().hex()

    def publish(status, *, signer=owner, installation=None, **changes):
        assert not pilot.provider_authorized, "fake provider must be revoked by its owner"
        binding = provider_removal_binding(pilot.plan, json.loads(pilot.manifest.read_text()))
        payload = {**binding, "status": status, **changes}
        install = pilot.plan["installation_id"]
        message = ["pilot-provider-removal/v1", installation or install, pilot.plan["native"]["host"], payload]
        signature = signer.sign(encode(message)).hex()
        path = pilot.manifest.parent / "provider-removal-handoff" / f"{install}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(encode({**payload, "signature": signature}))

    monkeypatch.setattr(pilot, "provider_removal_evidence",
                        lambda state: verify_provider_removal(pilot.plan, pilot.manifest.parent, state))
    monkeypatch.setattr(pilot, "publish_provider_removal", publish)
    return crypto.Ed25519PrivateKey.generate()


def test_administrative_contract_from_preflight_to_verified_removal(pilot):
    pilot.phase("preflight")
    with pytest.raises(ProtocolError, match="pilot_manifest_missing"):
        pilot.phase("new-console")
    assert not pilot.manifest.exists()
    create = pilot.phase("create")
    assert create["grant_id"] == pilot.plan["installation_id"]
    assert pilot.credentials[1] not in pilot.manifest.read_text()
    pilot.phase("session0")
    pilot.phase("new-console")
    pilot.phase("effective-acl")
    assert pilot.phase("revoke-stopped")["revoked_status"] == 401
    assert ("revoke", "Stopped") in pilot.events
    pilot.phase("synthetic-provider")

    with pytest.raises(ProtocolError, match="requires_quiescence"):
        pilot.phase("remove")
    prior = pilot.manifest.with_name("prior-drain.json")
    phase_id = "b" * 32
    prior.write_text(json.dumps({"active_processes": 0, "phase": {
        "installation_id": pilot.plan["installation_id"], "phase_id": phase_id}}))
    assert pilot.phase("quiesce", prior)["prior_phase_id"] == phase_id
    pilot.phase("remove")
    pilot.provider_authorized = False
    pilot.publish_provider_removal("revoked")
    result = pilot.phase("verify-removed")
    assert result["isolated_hub_closed"] is True and result["manifest_closed"] is True
    assert pilot.phase("verify-removed") == result
    removed = [name for event, name in (row for row in pilot.events if isinstance(row, tuple)) if event == "remove"]
    assert removed == list(reversed(pilot.resources))


def test_unconfirmed_session_and_unverified_removal_keep_the_gate_closed(pilot):
    pilot.phase("create")
    pilot.bad_pipe_identity = True
    with pytest.raises(ProtocolError, match="session0: evidence"):
        pilot.phase("session0")
    with pytest.raises(ProtocolError, match="out_of_order"):
        pilot.phase("new-console")
    pilot.phase("quiesce")
    pilot.phase("remove")
    assert ("revoke", "Stopped") in pilot.events
    pilot.dirty_removal = True
    with pytest.raises(ProtocolError, match="removal_inventory_unverified"):
        pilot.phase("verify-removed")
    assert pilot.hub_alive
    assert json.loads(pilot.manifest.read_text())["removal_verified"] is False
    pilot.dirty_removal = False
    pilot.publish_provider_removal("never_enabled")
    pilot.lose_shutdown = True
    with pytest.raises(OSError, match="shutdown interrupted"):
        pilot.phase("verify-removed")
    assert pilot.hub_alive
    assert pilot.phase("verify-removed")["isolated_hub_closed"] is True


def test_unknown_delivery_is_revoked_by_installation_without_reissuing(pilot):
    pilot.fail_delivery = True
    with pytest.raises(OSError, match="delivery interrupted"):
        pilot.phase("create")
    assert pilot.hub_alive and not pilot.running
    with pytest.raises(ProtocolError, match="delivery_interrupted"):
        pilot.phase("create")
    pilot.phase("quiesce")
    pilot.phase("remove")
    assert pilot.grants.status(pilot.plan["installation_id"])["state"] == "revoked"
    pilot.publish_provider_removal("never_enabled")
    assert pilot.phase("verify-removed")["isolated_hub_closed"] is True


@pytest.mark.parametrize("failed_start, next_phase", [(False, "session0"), (True, "create")])
def test_quiesce_permanently_blocks_further_acceptance(pilot, failed_start, next_phase):
    pilot.fail_start = failed_start
    if failed_start:
        with pytest.raises(OSError, match="SCM startup failure"):
            pilot.phase("create")
    else:
        pilot.phase("create")
    pilot.phase("quiesce")
    before = pilot.manifest.read_bytes()
    previous_events = pilot.events[:]
    pilot.fail_start = False

    for phase in ("preflight", next_phase):
        with pytest.raises(ProtocolError, match="pilot_rollback_already_prepared"):
            pilot.phase(phase)
    assert pilot.manifest.read_bytes() == before
    assert pilot.events == previous_events
    pilot.phase("remove")
    pilot.publish_provider_removal("never_enabled")
    assert pilot.phase("verify-removed")["manifest_closed"] is True


def test_missing_resource_keeps_create_unavailable(pilot):
    pilot.resources.pop("profile_B")
    with pytest.raises(ProtocolError, match="inventory_incomplete"):
        pilot.phase("create")
    assert not pilot.manifest.exists() and not pilot.events


def test_partial_inventory_can_unwind_owned_objects_but_cannot_certify_removal(pilot):
    pilot.resources.pop("profile_B")
    old = InstallJournal(pilot.manifest, pilot.plan, pilot.operations(), open_new=True)
    old.record(hub=pilot.hub)
    old.provision()
    pilot.phase("quiesce")
    assert pilot.phase("remove")["only_manifest_objects_removed"]
    with pytest.raises(ProtocolError, match="native_removal_evidence_unavailable"):
        pilot.phase("verify-removed")
    assert all(not item.present for item in pilot.resources.values())
    assert pilot.hub_alive



@pytest.mark.parametrize("progress", ["preauthorised", "interrupted", "completed"])
def test_provider_revocation_pending_survives_local_removal_and_retry(pilot, progress, signed_handoff):
    pilot.phase("create")
    if progress == "preauthorised":
        # The external owner can authorize the disposable profile before the provider step.
        pilot.provider_authorized = True
    else:
        for name in ("session0", "new-console", "effective-acl", "revoke-stopped"):
            pilot.phase(name)
        if progress == "interrupted":
            pilot.interrupt_provider = True
            with pytest.raises(OSError, match="after opening a session"):
                pilot.phase("synthetic-provider")
            assert json.loads(pilot.manifest.read_text())["last_phase"] == "revoke-stopped"
        else:
            pilot.phase("synthetic-provider")
    pilot.phase("quiesce")
    assert pilot.phase("remove")["only_manifest_objects_removed"]
    with pytest.raises(ProtocolError, match="pilot_provider_revocation_pending"):
        pilot.phase("verify-removed")
    pending = json.loads(pilot.manifest.read_text())
    assert pending["provider_removal_pending"] is True and pending["removal_verified"] is False
    assert pending.get("provider_attempted", False) == (progress != "preauthorised")
    assert not pilot.hub_alive and pilot.provider_authorized and not pilot.running
    assert not any(resource.present for resource in pilot.resources.values())
    assert not pilot.manifest.with_name("result-verify-removed.json").exists()

    # An independent revocation can be confirmed after both the local profile and its Hub are gone.
    pilot.provider_authorized = False
    if progress != "preauthorised":
        pilot.publish_provider_removal("never_enabled")
        with pytest.raises(ProtocolError, match="pilot_provider_revocation_unverified"):
            pilot.phase("verify-removed")
    pilot.publish_provider_removal("revoked")
    pilot.phase("quiesce")
    pilot.phase("remove")
    result = pilot.phase("verify-removed")
    assert result["provider_removal"]["status"] == "revoked" and result["manifest_closed"]
    closed = json.loads(pilot.manifest.read_text())
    assert closed["provider_removal_nonce"] == pending["provider_removal_nonce"]
    assert closed["provider_removal_pending"] is False and closed["removal_verified"] is True
    assert pilot.events.count("hub-shutdown") == 1


@pytest.mark.parametrize("fault", ["account", "profile", "nonce", "installation", "signer"])
def test_provider_attestation_rejects_forgery_or_replay(pilot, fault, signed_handoff):
    pilot.phase("create")
    pilot.phase("quiesce")
    pilot.phase("remove")
    overrides = {
        "account": {"account_id": "wrong"},
        "profile": {"profile_sha256": "c" * 64},
        "nonce": {"nonce": "b" * 64},
        "installation": {"installation": "b" * 32},
        "signer": {"signer": signed_handoff},
    }
    pilot.publish_provider_removal("never_enabled", **overrides[fault])
    with pytest.raises(ProtocolError, match="pilot_provider_revocation_(evidence_mismatch|signature_invalid)"):
        pilot.phase("verify-removed")
    pending = json.loads(pilot.manifest.read_text())
    assert pending["provider_removal_pending"] is True and pending["removal_verified"] is False
    assert not pilot.hub_alive
    pilot.publish_provider_removal("never_enabled")
    assert pilot.phase("verify-removed")["provider_removal"]["status"] == "never_enabled"


def test_supervisor_cannot_accept_the_old_removal_receipt_without_provider_evidence(pilot):
    previous = dict.fromkeys((*REMOVAL_CHECKS, "control_access_preserved", "isolated_hub_closed", "manifest_closed"), True)
    with pytest.raises(ProtocolError, match="verify-removed: evidence"):
        verify_step("verify-removed", previous, pilot.plan, {})



@pytest.mark.parametrize("partial", [False, True])
def test_rollback_removes_only_local_inventory_when_the_hub_has_died(pilot, partial):
    if partial:
        pilot.resources.pop("profile_B")
        journal = InstallJournal(pilot.manifest, pilot.plan, pilot.operations(), open_new=True, hub=pilot.hub)
        journal.provision()
        pilot.running = True
    else:
        pilot.phase("create")
    # One unrelated resource exists but has never been added to the journal.
    foreign = Resource({"marker": "foreign"}, "foreign", pilot.events)
    foreign.present = True
    pilot.resources["foreign"] = foreign
    pilot.hub_alive = False
    pilot.phase("quiesce")
    removed = pilot.phase("remove")
    assert removed["only_manifest_objects_removed"] and removed["grant_revocation_pending"]
    assert not pilot.running and all(not res.present for name, res in pilot.resources.items() if name != "foreign")
    assert foreign.present
    state = json.loads(pilot.manifest.read_text())
    assert state["state"] == "removed"
    assert state["grant_revocation_pending"] is True and state["removal_verified"] is False
    expected = "native_removal_evidence_unavailable" if partial else "pilot_grant_revocation_pending"
    with pytest.raises(ProtocolError, match=expected):
        pilot.phase("verify-removed")
    if not partial:
        assert pilot.grants.status(pilot.plan["installation_id"])["state"] == "active"


@pytest.mark.parametrize("failure", ["timeout", "wrong-hub", "lost-reply"])
def test_pending_grant_requires_the_original_authenticated_hub_on_retry(pilot, monkeypatch, failure):
    pilot.phase("create")
    pilot.phase("quiesce")
    if failure == "timeout":
        pilot.hub_reachable = False
    elif failure == "wrong-hub":
        monkeypatch.setattr(acceptance, "_hub", lambda _plan: ({**pilot.hub, "pid": 99}, "fixture-admin"))
    else:
        pilot.lose_revocation = True
    assert pilot.phase("remove")["grant_revocation_pending"]
    pending = json.loads(pilot.manifest.read_text())
    assert pending["state"] == "removed" and not pending.get("grant_revoked", False)
    assert pilot.events.count(("revoke", "Stopped")) == int(failure == "lost-reply")
    pilot.hub_reachable = True
    monkeypatch.setattr(acceptance, "_hub", pilot.authenticated_hub)
    assert pilot.phase("remove")["grant_revocation_pending"] is False
    pilot.publish_provider_removal("never_enabled")
    assert pilot.phase("verify-removed")["manifest_closed"]
    assert not pilot.hub_alive


@pytest.mark.parametrize("initial_binding", ["atomic", "legacy-unbound"])
def test_empty_journal_after_create_cut_shuts_down_only_the_authenticated_hub(pilot, monkeypatch, initial_binding):
    if initial_binding == "atomic":
        original_save = InstallJournal._save

        def save_then_cut(journal):
            original_save(journal)
            raise OSError("cut after initial journal write")

        with monkeypatch.context() as scoped:
            scoped.setattr(InstallJournal, "_save", save_then_cut)
            with pytest.raises(OSError, match="cut after initial journal write"):
                pilot.phase("create")
        assert json.loads(pilot.manifest.read_text())["hub"] == pilot.hub
    else:
        InstallJournal(pilot.manifest, pilot.plan, pilot.operations(), open_new=True)
        assert "hub" not in json.loads(pilot.manifest.read_text())

    pilot.phase("quiesce")
    assert pilot.phase("remove")["grant_revocation_pending"] is False
    result = pilot.phase("verify-removed")
    assert result == {"aborted_without_resources": True, "hub": pilot.hub,
                      "isolated_hub_closed": True, "manifest_closed": True}
    assert pilot.phase("verify-removed") == result
    assert pilot.events == ["hub-shutdown"]
    assert pilot.grants.status(pilot.plan["installation_id"])["state"] == "absent"
    assert json.loads(pilot.manifest.read_text())["removal_verified"] is True



def test_recorded_revocation_survives_hub_loss_after_the_rejection_was_verified(pilot):
    for phase in ("create", "session0", "new-console", "effective-acl", "revoke-stopped"):
        pilot.phase(phase)
    assert pilot.grants.status(pilot.plan["installation_id"])["state"] == "revoked"
    pilot.hub_alive = False
    pilot.phase("quiesce")
    assert pilot.phase("remove")["grant_revocation_pending"] is False
    state = json.loads(pilot.manifest.read_text())
    assert state["grant_revoked"] and state["control_access_preserved"] and not state["removal_verified"]
    with pytest.raises(OSError, match="isolated Hub unavailable"):
        pilot.phase("verify-removed")
