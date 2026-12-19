"""Coordinate the pilot phases and check evidence before an administrative step advances."""

from __future__ import annotations

import os
from pathlib import Path
import re
from secrets import token_hex

from .acceptance_evidence import (
    REMOVAL_CHECKS, flags, positive, provider_removal_valid, uncreated_journal, valid_hub_identity, verify_step,
)
from .install_journal import InstallJournal
from .pilot import receipt, request
from .protocol import ProtocolError
from .runtime import checked_path, load_policy

STEPS = ("create", "session0", "new-console", "effective-acl", "revoke-stopped", "synthetic-provider")
INVENTORY = frozenset({"account", "rights", "runtime", "A", "B", "acl", "profile_A", "profile_B", "signing", "service"})


def _hub(plan):
    handoff = checked_path(plan["hub_ready"], directory=False)
    ready = load_policy(handoff)
    if (ready.get("step") != "isolated-hub" or ready.get("ok") is not True
            or ready.get("installation_id") != plan["installation_id"]):
        raise ProtocolError("pilot_hub_receipt_mismatch")
    evidence = ready.get("evidence")
    if not valid_hub_identity(evidence, plan):
        raise ProtocolError("pilot_hub_identity_mismatch")
    token = checked_path(Path(plan["hub_data_dir"]) / "mcp-token", directory=False).read_text().strip()
    status, actual = request("/api/worker-pilot/identity", token)
    if status != 200 or actual != evidence:
        raise ProtocolError("pilot_hub_authenticated_identity_mismatch")
    return evidence, token


def _require_drain(plan, prior_drain):
    if prior_drain is None:
        return None
    previous = load_policy(prior_drain)
    ticket = previous.get("phase") or {}
    phase_id = ticket.get("phase_id")
    if (ticket.get("installation_id") != plan["installation_id"]
            or not isinstance(phase_id, str) or re.fullmatch(r"[0-9a-f]{32}", phase_id) is None
            or type(previous.get("active_processes")) is not int or previous["active_processes"] != 0):
        raise ProtocolError("invalid_prior_phase_drain")
    return phase_id


def _shutdown(token):
    status, response = request("/api/worker-pilot/shutdown", token, post=True)
    if status != 200 or not isinstance(response, dict) or response.get("ok") is not True:
        raise ProtocolError("isolated_hub_shutdown_unconfirmed")


def _grant_path(plan):
    return "/api/worker-pilot/grants/" + plan["installation_id"]


def _issue(plan, token):
    status, grant = request(_grant_path(plan) + "/issue", token, post=True)
    secret = grant.get("token")
    if (status != 201 or grant.get("grant_id") != plan["installation_id"] or grant.get("scope") != "worker-pilot:check"
            or not positive(grant.get("expires")) or not isinstance(secret, str) or re.fullmatch(r"[0-9a-f]{64}", secret) is None):
        raise ProtocolError("pilot_delegation_issue_unconfirmed")
    return grant


def _revoke(plan, token):
    prefix = _grant_path(plan)
    status, grant = request(prefix + "/revoke", token, post=True)
    control_status, _ = request(prefix + "/check", token)
    if (status != 200 or not isinstance(grant, dict) or grant.get("grant_id") != plan["installation_id"]
            or grant.get("state") != "revoked" or control_status != 200):
        raise ProtocolError("pilot_delegation_revocation_unconfirmed")
    return control_status


def _bound_hub(plan, journal):
    observed, token = _hub(plan)
    if journal.state.get("hub") != observed:
        raise ProtocolError("pilot_manifest_hub_changed")
    return token


def _create(plan, native, journal, observed, token, timeout):
    if journal.state.get("hub", observed) != observed or journal.state.get("last_phase") is not None:
        raise ProtocolError("pilot_create_out_of_order")
    if "hub" not in journal.state:
        journal.record(hub=observed)
    journal.provision()
    resources = journal.state["resources"]
    sid = resources["account"]["identity"]["sid"]
    jobs = {label: resources[label]["identity"]["sid"] for label in ("A", "B")}
    grant_id = plan["installation_id"]
    provisioning = journal.state.get("delegation")
    if provisioning == "issuing":
        raise ProtocolError("pilot_delegation_delivery_interrupted")
    if provisioning is None:
        journal.record(grant_id=grant_id, delegation="issuing", service_sid=sid, job_sids=jobs)
        grant = _issue(plan, token)
        native.deliver_delegation(sid, grant, timeout)
        if not native.delegation_binding(sid, grant_id):
            raise ProtocolError("pilot_delegation_sid_not_verified")
        journal.record(delegation="installed", grant_expires=grant["expires"])
    elif provisioning != "installed" or not native.delegation_binding(sid, grant_id):
        raise ProtocolError("pilot_delegation_sid_not_verified")
    if native.start_service(sid, timeout) != "Running":
        raise ProtocolError("pilot_scm_start_unconfirmed")
    return {"service_sid": sid, "grant_id": grant_id, "journal_synced": True, "pilot_only": True}


def _revoke_stopped(plan, native, journal, token, timeout):
    grant_id = journal.state["grant_id"]
    before = journal.state.get("delegated_access_before_stop")
    if before is None:
        before = native.check_delegated_access(grant_id)
        if before != 200:
            raise ProtocolError("pilot_delegation_unavailable_before_stop")
        journal.record(delegated_access_before_stop=before)
    native.close_admission(timeout)
    if native.stop_service(timeout) != "Stopped":
        raise ProtocolError("pilot_scm_stop_unconfirmed")
    control = _revoke(plan, token)
    after = native.check_delegated_access(grant_id)
    return {"service_state": "Stopped", "grant_id": grant_id,
            "before_status": before, "revoked_status": after, "control_status": control}


def _record_provider_removal_intent(journal):
    if "provider_removal_nonce" not in journal.state:
        journal.record(provider_removal_nonce=token_hex(32), provider_removal_pending=True, removal_verified=False)


def _confirm_grant_revocation(plan, journal):
    if flags(journal.state, "grant_revoked", "control_access_preserved"):
        return True
    try:
        _revoke(plan, _bound_hub(plan, journal))
    except (OSError, ValueError):
        # Only the already-bound Hub can attest revocation. A network failure cannot undo local removal.
        return False
    journal.record(grant_revoked=True, control_access_preserved=True, grant_revocation_pending=False)
    return True


def _tracked_service(state):
    return state["resources"].get("service", {}).get("identity") is not None


def _remove(plan, native, journal, timeout):
    state = journal.state
    if state.get("rollback_ready") is not True:
        raise ProtocolError("pilot_rollback_requires_quiescence")
    uncreated = uncreated_journal(state)
    if not uncreated:
        _record_provider_removal_intent(journal)
        if not flags(state, "grant_revoked", "control_access_preserved") and not state.get("grant_revocation_pending"):
            journal.record(grant_revocation_pending=True, removal_verified=False)
    if state["state"] == "removed":
        journal.verify_removed()
    else:
        if _tracked_service(state):
            native.close_admission(timeout)
        if state["resources"]:
            native.prepare_removal(state, timeout)
        journal.remove()
    if not uncreated:
        _confirm_grant_revocation(plan, journal)


def _close_bound_hub(plan, native, journal, timeout):
    observed = journal.state["hub"]
    if not native.hub_closed(observed, 0):
        token = _bound_hub(plan, journal)
        if journal.state.get("shutdown_requested") is not True:
            journal.record(shutdown_requested=True)
        _shutdown(token)
        if not native.hub_closed(observed, timeout):
            raise ProtocolError("isolated_hub_exit_unconfirmed")


def _verify_uncreated(plan, native, journal, timeout):
    # Older versions could leave the initial empty journal before binding the Hub.
    if "hub" not in journal.state:
        observed, _ = _hub(plan)
        journal.record(hub=observed)
    _close_bound_hub(plan, native, journal, timeout)
    evidence = {"aborted_without_resources": True, "hub": journal.state["hub"],
                "isolated_hub_closed": True, "manifest_closed": True}
    verify_step("verify-removed", evidence, plan, journal.state)
    journal.record(removal_verified=True)
    return evidence


def _verify_removal(plan, native, journal, timeout):
    journal.verify_removed()
    state = journal.state
    if uncreated_journal(state):
        return _verify_uncreated(plan, native, journal, timeout)
    _record_provider_removal_intent(journal)
    if not _confirm_grant_revocation(plan, journal):
        journal.record(grant_revocation_pending=True, removal_verified=False)
        raise ProtocolError("pilot_grant_revocation_pending")
    if state.get("shutdown_requested") is not True:
        _bound_hub(plan, journal)
    evidence = native.removal_evidence(state, timeout)
    if not isinstance(evidence, dict) or not flags(evidence, *REMOVAL_CHECKS):
        raise ProtocolError("pilot_removal_inventory_unverified")
    _close_bound_hub(plan, native, journal, timeout)
    try:
        provider = native.provider_removal_evidence(state)
        if provider is None:
            raise ProtocolError("pilot_provider_revocation_pending")
        if not provider_removal_valid(provider, plan, state):
            raise ProtocolError("pilot_provider_revocation_unverified")
    except (OSError, ValueError):
        journal.record(provider_removal_pending=True, removal_verified=False)
        raise
    evidence = {**evidence, "control_access_preserved": state.get("control_access_preserved") is True,
                "isolated_hub_closed": True, "manifest_closed": True, "provider_removal": provider}
    verify_step("verify-removed", evidence, plan, state)
    journal.record(provider_removal_pending=False, removal_verified=True)
    return evidence


def run(plan, phase, target, timeout, prior_drain=None, *, native=None, manifest=None):
    if plan.get("fixture") is True:
        raise ProtocolError("ordinary_fixture_cannot_issue_scm_acceptance_receipts")
    if timeout <= 0:
        raise ProtocolError("invalid_phase_deadline")
    if manifest is None:
        manifest = Path(os.environ["ProgramData"]) / "HoardAgoraWorkerInstaller" / "install-state.json"
    if phase == "abort-uncreated":
        if os.path.lexists(manifest):
            raise ProtocolError("pilot_manifest_requires_native_inventory")
        observed, token = _hub(plan)
        _shutdown(token)
        receipt(plan, phase, {"hub": observed, "shutdown_requested": True}, target)
        return
    if phase not in (*STEPS, "preflight", "quiesce", "remove", "verify-removed"):
        raise ProtocolError("unknown_pilot_phase")
    if native is None:
        from .windows_inventory import WindowsInventory

        native = WindowsInventory(plan)
    forward = phase in (*STEPS, "preflight")
    if forward:
        native.require_complete_acceptance()
    operations = dict(native.operations())
    complete_inventory = INVENTORY.issubset(operations)
    if forward and not complete_inventory:
        raise ProtocolError("native_inventory_incomplete")
    native.check_manifest_root(manifest.parent)
    journal = InstallJournal(manifest, plan, operations) if os.path.lexists(manifest) or not forward else None
    if forward and journal is not None:
        journal.require_forward()

    if phase == "preflight":
        observed, _ = _hub(plan)
        evidence = {**native.preflight(observed, timeout, journal=journal.state if journal else None), "hub": observed,
                    "hub_token_checked": True, "hub_authenticated": True}
        verify_step(phase, evidence, plan, {"hub": observed})
    else:
        if phase == "create":
            observed, token = _hub(plan)
            # Recheck before the first mutation even when called without the supervisor.
            readiness = {**native.preflight(observed, timeout, journal=journal.state if journal else None), "hub": observed,
                         "hub_token_checked": True, "hub_authenticated": True}
            verify_step("preflight", readiness, plan, {"hub": observed})
        if journal is None:
            journal = InstallJournal(manifest, plan, operations, open_new=phase == "create",
                                     hub=observed if phase == "create" else None)
        if phase == "create":
            baseline = readiness.get("retained_before")
            if baseline is not None:
                if journal.state.get("retained_before", baseline) != baseline:
                    raise ProtocolError("pilot_retention_baseline_changed")
                journal.record(retained_before=baseline)
            evidence = _create(plan, native, journal, observed, token, timeout)
        elif phase in STEPS:
            state = journal.state
            if state.get("last_phase") != STEPS[STEPS.index(phase) - 1]:
                raise ProtocolError("pilot_acceptance_phase_out_of_order")
            token = _bound_hub(plan, journal)
            if phase == "synthetic-provider":
                # A killed helper can leave remote access active even when no phase receipt was written.
                journal.record(provider_attempted=True)
            evidence = (_revoke_stopped(plan, native, journal, token, timeout) if phase == "revoke-stopped"
                        else native.observe(phase, state, timeout))
        elif phase == "quiesce":
            prior = _require_drain(plan, prior_drain)
            journal.reconcile()
            if _tracked_service(journal.state):
                native.check_quiescence()
            journal.record(rollback_ready=True)
            evidence = {"prior_phase_id": prior, "phase_mutators_drained": True,
                        "manifest_reconciled": True, "no_pending_scm_mutation": True}
        elif phase == "remove":
            _remove(plan, native, journal, timeout)
            evidence = {"admission_closed": True, "rollback_recorded": True, "only_manifest_objects_removed": True,
                        "grant_revocation_pending": journal.state.get("grant_revocation_pending") is True}
        else:
            if not complete_inventory and not uncreated_journal(journal.state):
                journal.verify_removed()
                raise ProtocolError("native_removal_evidence_unavailable")
            evidence = _verify_removal(plan, native, journal, timeout)
        if phase in STEPS:
            # The supervisor checks this envelope independently before the next phase.
            verify_step(phase, evidence, plan, dict(journal.state), manifest=journal.state)
            if phase == "revoke-stopped":
                journal.record(last_phase=phase, grant_revoked=True, control_access_preserved=True,
                               grant_revocation_pending=False)
            else:
                journal.record(last_phase=phase)
    receipt(plan, phase, evidence, target)
