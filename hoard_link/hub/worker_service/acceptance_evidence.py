"""Typed acceptance receipts shared by the pilot controller and its supervisor."""

from __future__ import annotations

from hashlib import sha256
import re

from .protocol import ProtocolError, encode

SHA256 = re.compile(r"[0-9a-f]{64}\Z")
PROVIDER_REMOVAL_STATES = frozenset({"revoked", "never_enabled"})
SID = re.compile(r"S-1-5-21-(?:[0-9]+-){3}[0-9]+")
REMOVAL_CHECKS = ("account_absent", "groups_absent", "service_absent", "pipe_closed",
                  "grant_revoked", "blob_absent", "pilot_key_absent", "rights_removed", "aces_removed",
                  "pilot_paths_removed", "installed_preserved")


def positive(value):
    return type(value) is int and value > 0


def flags(evidence, *names):
    return all(evidence.get(name) is True for name in names)


def valid_hub_identity(actual, spec):
    return (isinstance(actual, dict)
            and actual.get("sid") == spec["hub_sid"] and actual.get("url") == spec["hub_url"]
            and actual.get("data_dir") == spec["hub_data_dir"]
            and positive(actual.get("pid")) and positive(actual.get("created_filetime")))


def valid_station(row, sid):
    return (isinstance(row, dict) and row.get("user_sid") == sid and positive(row.get("pid"))
            and type(row.get("session")) is int and row["session"] == 0
            and isinstance(row.get("station"), str) and row["station"].casefold().startswith("service-"))


def uncreated_journal(state):
    return state["resources"] == {} and not any(
        field in state for field in ("grant_id", "delegation", "last_phase", "service_sid", "provider_attempted"))


def provider_removal_binding(spec, state):
    profile = state["resources"].get("profile_A", {}).get("identity")
    return {"provider": spec["provider"], "account_id": spec["provider_account_id"], "profile": "A",
            "profile_sha256": sha256(encode(profile)).hexdigest(),
            "nonce": state["provider_removal_nonce"]}


def provider_removal_valid(proof, spec, state):
    if (not isinstance(proof, dict) or not isinstance(proof.get("status"), str)
            or proof["status"] not in PROVIDER_REMOVAL_STATES
            or not all(isinstance(proof.get(name), str) and proof[name] for name in ("provider", "account_id"))
            or proof["provider"] != spec.get("provider") or proof["account_id"] != spec.get("provider_account_id")
            or proof.get("profile") != "A"
            or not all(isinstance(proof.get(name), str) and SHA256.fullmatch(proof[name])
                       for name in ("profile_sha256", "nonce", "receipt_sha256"))):
        return False
    if "resources" in state:
        if "provider_removal_nonce" not in state:
            return False
        expected = provider_removal_binding(spec, state)
        if any(proof.get(key) != value for key, value in expected.items()):
            return False
        if proof["status"] == "never_enabled" and (state.get("provider_attempted") is True
                                                   or state.get("last_phase") == "synthetic-provider"):
            return False
    return True


def verify_step(step, e, spec, state, *, manifest=None):
    if not isinstance(e, dict):
        raise ProtocolError("invalid_acceptance_evidence")
    sid = state.get("service_sid")
    if step == "preflight":
        valid = e.get("hub") == state["hub"] and flags(
            e, "hub_token_checked", "hub_authenticated", "host_matches", "watcher_active", "rollback_ready",
            "targets_available", "no_installed_paths_or_ports")
    elif step == "abort-uncreated":
        valid = e.get("hub") == state.get("hub") and flags(e, "shutdown_requested")
    elif step == "create":
        manifest = manifest or {}
        sid = e.get("service_sid")
        job_sids = manifest.get("job_sids")
        valid = (isinstance(sid, str) and SID.fullmatch(sid) and sid != spec["hub_sid"]
                 and manifest.get("installation_id") == spec["installation_id"]
                 and manifest.get("service_sid") == sid and manifest.get("hub") == state["hub"]
                 and isinstance(e.get("grant_id"), str) and bool(e["grant_id"])
                 and manifest.get("grant_id") == e["grant_id"] and flags(e, "journal_synced", "pilot_only")
                 and isinstance(job_sids, dict) and set(job_sids) == {"A", "B"}
                 and all(isinstance(value, str) and SID.fullmatch(value) and value != sid for value in job_sids.values())
                 and job_sids["A"] != job_sids["B"])
        if valid:
            state.update(service_sid=sid, grant_id=e["grant_id"], job_sids=job_sids)
    elif step == "session0":
        valid = (valid_station(e, sid) and e.get("station_visible") is False
                 and e.get("scm_state") == "Running" and e.get("pipe_pid") == e["pid"]
                 and positive(e.get("scm_created_filetime")) and e.get("pipe_created_filetime") == e["scm_created_filetime"]
                 and sorted(e.get("privileges", [])) == ["SeChangeNotifyPrivilege", "SeIncreaseQuotaPrivilege"]
                 and flags(e, "hub_signature_accepted", "other_user_rejected", "missing_key_rejected",
                           "incorrect_signature_rejected", "same_sid_signer_accepted"))
    elif step == "new-console":
        parent, child = e.get("parent"), e.get("new_console")
        valid = (valid_station(parent, sid) and valid_station(child, sid) and parent["pid"] != child["pid"]
                 and parent["station"] == child["station"] and flags(e, "observer_active", "inside_service_job")
                 and isinstance(child.get("console_pids"), list) and child["pid"] in child["console_pids"]
                 and parent["pid"] not in child["console_pids"]
                 and all(type(e.get(key)) is int and e[key] == 0 for key in
                         ("new_default_windows", "new_watcher_lines", "new_console_hosts_outside_session0")))
    elif step == "effective-acl":
        jobs = e.get("jobs")
        valid = (isinstance(jobs, dict) and set(jobs) == {"A", "B"}
                 and all(isinstance(row, dict) and row.get("user_sid") == sid
                         and row.get("job_sid") == state["job_sids"][name]
                         and sorted(row.get("checked_objects", [])) == ["directories", "events", "files", "processes", "tokens"]
                         and flags(row, "own_objects_allowed", "peer_objects_denied",
                                                            "default_dacl_initial", "default_dacl_descendant",
                                                            "ungranted_denied", "admission_denied", "owner_write_denied")
                         for name, row in jobs.items())
                 and jobs["A"]["job_sid"] != jobs["B"]["job_sid"])
    elif step == "revoke-stopped":
        valid = (e.get("service_state") == "Stopped" and e.get("grant_id") == state["grant_id"]
                 and all(type(e.get(key)) is int for key in ("before_status", "revoked_status", "control_status"))
                 and e["before_status"] == 200 and e["revoked_status"] in (401, 403)
                 and e["control_status"] == 200)
    elif step == "synthetic-provider":
        quota = e.get("remaining_percent")
        valid = (e.get("provider") == spec["provider"] and e.get("account_id") == spec["provider_account_id"]
                 and type(quota) in (int, float) and 0 <= quota <= 100
                 and isinstance(e.get("session_id"), str) and bool(e["session_id"])
                 and e["session_id"] == e.get("resumed_session_id")
                 and flags(e, "credential_valid", "other_job_denied", "grant_still_revoked", "maintenance_only"))
    elif step == "quiesce":
        valid = ("prior_phase_id" in e and e["prior_phase_id"] == state["prior_phase_id"]
                 and flags(e, "phase_mutators_drained", "manifest_reconciled", "no_pending_scm_mutation"))
    elif step == "remove":
        valid = flags(e, "admission_closed", "rollback_recorded", "only_manifest_objects_removed")
    elif step == "verify-removed":
        closed = flags(e, "isolated_hub_closed", "manifest_closed")
        if e.get("aborted_without_resources") is True:
            valid = (closed and valid_hub_identity(e.get("hub"), spec) and e["hub"] == state.get("hub")
                     and "service_sid" not in state and ("resources" not in state or uncreated_journal(state)))
        else:
            valid = (closed and flags(e, *REMOVAL_CHECKS, "control_access_preserved")
                     and provider_removal_valid(e.get("provider_removal"), spec, state))
    else:
        raise ProtocolError("unknown_pilot_phase")
    if not valid:
        raise ProtocolError(f"{step}: evidence does not authorise advance")
