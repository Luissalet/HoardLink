"""Win32 inventory primitives for the pilot's marked local resources."""

from __future__ import annotations

from contextlib import contextmanager
from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import token_urlsafe
from types import SimpleNamespace

from .protocol import ProtocolError
from .runtime import checked_path
from .scm import ServiceControl
from .windows_layout import (
    DIRECTORIES, INHERIT_CHILDREN, READ, ConfigurationResource, DirectoryResource, WindowsDirectoryOps,
    directory_policy, protected_directory,
)

ACCOUNT = "HoardAgoraWorker"
DISABLED = 0x0002
USER_FLAGS = DISABLED | 0x0200 | 0x10000  # NORMAL_ACCOUNT | DONT_EXPIRE_PASSWD
RIGHTS = frozenset({"SeServiceLogonRight", "SeDenyInteractiveLogonRight", "SeDenyRemoteInteractiveLogonRight",
                    "SeDenyNetworkLogonRight", "SeIncreaseQuotaPrivilege"})


class WindowsInventory:
    def __init__(self, plan):
        import pywintypes
        import win32api
        import win32net
        import win32security

        self.plan = plan
        self.error = pywintypes.error
        self.net = win32net
        self.security = win32security
        self.computer = win32api.GetComputerName()
        self.installation = plan["installation_id"]
        self.marker = "HoardAgoraWorkerInstaller:" + self.installation
        self.hub_sid = plan["hub_sid"]
        self.password = None
        self.scm = None
        self.root = None
        self.directory_ops = WindowsDirectoryOps()
        if "native" in plan:
            native = plan["native"]
            folder = checked_path(native["bundle"], directory=True)
            program = checked_path(folder / "HoardAgoraPilotCtl.exe", directory=False)
            root = Path(native["root"])
            parent = checked_path(root.parent, directory=True)
            if root.name != self.installation or parent.name != "pilot-service" or "_qa" not in parent.parts:
                raise ProtocolError("pilot_service_root_not_owned")
            self.root = root
            self.scm = ServiceControl(program, root / "config" / "service.json")

    def _lookup(self, name):
        sid, domain, _kind = self.security.LookupAccountName(None, f"{self.computer}\\{name}")
        if domain.casefold() != self.computer.casefold():
            raise ProtocolError("nonlocal_pilot_principal")
        return self.security.ConvertSidToStringSid(sid)

    def _account(self, expected):
        try:
            row = self.net.NetUserGetInfo(None, ACCOUNT, 1)
        except self.error as exc:
            if exc.winerror == 2221:
                return None
            raise
        if row["comment"] != self.marker or (expected is None and not row["flags"] & DISABLED):
            raise ProtocolError("unowned_pilot_account")
        actual = {"sid": self._lookup(ACCOUNT)}
        if expected is not None and expected != actual:
            raise ProtocolError("pilot_account_sid_changed")
        return actual

    def _add_account(self):
        self.password = token_urlsafe(32) + "!4Az"
        self.net.NetUserAdd(None, 1, {"name": ACCOUNT, "password": self.password, "priv": 1,
                                      "comment": self.marker, "flags": USER_FLAGS})

    def _remove_account(self, expected):
        if self._account(expected):
            self.net.NetUserDel(None, ACCOUNT)

    def _group(self, name, expected):
        try:
            row = self.net.NetLocalGroupGetInfo(None, name, 1)
        except self.error as exc:
            if exc.winerror == 2220:
                return None
            raise
        if row["comment"] != self.marker:
            raise ProtocolError("unowned_pilot_group")
        members, count, resume = self.net.NetLocalGroupGetMembers(None, name, 0)
        if members or count or resume:
            raise ProtocolError("pilot_group_not_empty")
        identity = {"sid": self._lookup(name)}
        if expected is not None and expected != identity:
            raise ProtocolError("pilot_group_sid_changed")
        return identity

    def _remove_group(self, name, expected):
        if self._group(name, expected):
            self.net.NetLocalGroupDel(None, name)

    @contextmanager
    def _lsa(self, access):
        handle = self.security.LsaOpenPolicy(None, access)
        try:
            yield handle
        finally:
            self.security.LsaClose(handle)

    def _account_sid_for_rights(self, expected=None):
        if expected is not None:
            self._account({"sid": expected["sid"]})
            return self.security.ConvertStringSidToSid(expected["sid"])
        account = self._account(None)
        return self.security.ConvertStringSidToSid(account["sid"]) if account else None

    def _rights(self, expected):
        sid = self._account_sid_for_rights(expected)
        if sid is None:
            return None
        with self._lsa(0x0800) as handle:
            try:
                present = set(self.security.LsaEnumerateAccountRights(handle, sid))
            except self.error as exc:
                if exc.winerror not in (2, 1332):
                    raise
                present = set()
        if present - RIGHTS:
            raise ProtocolError("unexpected_pilot_account_rights")
        return {"sid": self.security.ConvertSidToStringSid(sid)} if present else None

    def _add_rights(self):
        sid = self._account_sid_for_rights()
        with self._lsa(0x0810) as handle:  # POLICY_LOOKUP_NAMES | POLICY_CREATE_ACCOUNT
            self.security.LsaAddAccountRights(handle, sid, sorted(RIGHTS))

    def _remove_rights(self, expected):
        if self._rights(expected):
            sid = self._account_sid_for_rights(expected)
            with self._lsa(0x0800) as handle:
                self.security.LsaRemoveAccountRights(handle, sid, False, sorted(RIGHTS))

    def _service(self, expected):
        if self.scm is None or self.scm.status() is None:
            return None
        identity = {"command": self.scm.command, "account": self.scm.account}
        if expected is not None and expected != identity:
            raise ProtocolError("pilot_scm_identity_changed")
        return identity

    def _register(self):
        if not self.password:
            account = self._account(None)
            if account is None:
                raise ProtocolError("disabled_pilot_account_required")
            self.password = token_urlsafe(32) + "!4Az"
            self.net.NetUserSetInfo(None, ACCOUNT, 1003, {"password": self.password})
        self.scm.register(self.password, self.hub_sid)
        self.password = None

    def _remove_service(self, expected):
        if self._service(expected):
            self.scm.stop()
            self.scm.delete_stopped()

    def check_manifest_root(self, root):
        root = checked_path(root, directory=True)
        security = self.security
        info = security.GetNamedSecurityInfo(str(root), security.SE_FILE_OBJECT,
                                             security.OWNER_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION)
        owner = security.ConvertSidToStringSid(info.GetSecurityDescriptorOwner())
        control, _ = info.GetSecurityDescriptorControl()
        principals = {"S-1-5-18", "S-1-5-32-544"}
        acl = info.GetSecurityDescriptorDacl()
        if owner not in principals or not control & 0x1000 or acl is None:
            raise ProtocolError("pilot_manifest_root_unprotected")
        for index in range(acl.GetAceCount()):
            ace = acl.GetAce(index)
            if len(ace) != 3 or security.ConvertSidToStringSid(ace[2]) not in principals:
                raise ProtocolError("pilot_manifest_root_unprotected")

    def check_quiescence(self):
        status = self.scm.status() if self.scm is not None else None
        if status is not None and status["CurrentState"] in (2, 3, 5, 6):
            raise ProtocolError("pilot_scm_operation_pending")

    def preflight(self, observed, timeout, *, journal=None):
        from .native_plan import bundle_hashes, paths_for_plan, probe_files, provider_revocation_key, verify_retention
        from .pilot import require_closed
        from .windows_evidence import process_gone, watcher_active

        require_closed()
        native = self.plan["native"]
        if native.get("host", "").casefold() != self.computer.casefold():
            raise ProtocolError("pilot_host_mismatch")
        administrators = self.security.ConvertStringSidToSid("S-1-5-32-544")
        if not self.security.CheckTokenMembership(None, administrators):
            raise ProtocolError("pilot_requires_elevated_controller")
        bundle, evidence_root = paths_for_plan(self.plan)
        provider_revocation_key(self.plan)
        if bundle_hashes(bundle) != probe_files(self.plan):
            raise ProtocolError("pilot_bundle_not_sealed")
        if process_gone(observed, 0):
            raise ProtocolError("isolated_hub_not_running")
        heartbeat = evidence_root / "watch-handoff" / f"{self.installation}.watch.json"
        if not watcher_active(self.plan.get("watcher"), heartbeat):
            raise ProtocolError("pilot_watcher_unavailable")
        recorded = journal or {}
        if recorded.get("hub", observed) != observed:
            raise ProtocolError("pilot_manifest_hub_changed")
        entries = recorded.get("resources", {})
        for name, operation in self.operations():
            row = entries.get(name, {})
            if operation.inspect(row.get("identity")) is not None and name not in entries:
                raise ProtocolError("pilot_target_already_exists")
        baseline = verify_retention(self.plan, evidence_root, "before")
        return {"host_matches": True, "watcher_active": True, "rollback_ready": True,
                "targets_available": True, "no_installed_paths_or_ports": True, "retained_before": baseline}

    def _group_names(self):
        return {"runtime": "HoardAgoraRuntime", "A": f"HoardAgoraJob-{self.installation[:10]}-A",
                "B": f"HoardAgoraJob-{self.installation[:10]}-B"}

    def _directory_spec(self, role):
        names = self._group_names()
        jobs = {name: self._lookup(names[name]) for name in ("A", "B")}
        return directory_policy(self.root, self._lookup(ACCOUNT), self.hub_sid, jobs)[role]

    def _hub_public_key(self):
        root = checked_path(self.plan["hub_data_dir"], directory=True)
        key = checked_path(root / "worker-pilot-public.key", directory=False)
        with key.open("rb") as stream:
            data = stream.read(33)
        if len(data) != 32:
            raise ProtocolError("invalid_pilot_public_key")
        return data

    def _service_policy(self):
        names = self._group_names()
        policy = {
            "pilot_installation_id": self.installation,
            "pilot_job_sids": {name: self._lookup(names[name]) for name in ("A", "B")},
            "service_sid": self._lookup(ACCOUNT), "hub_sid": self.hub_sid,
            "runtime_sid": self._lookup(names["runtime"]),
            "pipe": r"\\.\pipe\HoardAgoraWorker.v1",
            "public_key": str(self.root / "config" / "hub.key"),
            "control": str(self.root / "state" / "control"),
            "inbox": str(self.root / "state" / "inbox"),
            # The maintenance probe is fixed; ordinary Start has no registered targets in this service.
            "providers": {}, "worktrees": {},
        }
        if "provider/codex.exe" in self.plan["native"].get("bundle_hashes", {}):
            policy["pilot_provider_account"] = self.plan["provider_account_id"]
        return json.dumps(policy, sort_keys=True).encode()

    def start_service(self, sid, timeout):
        expected = {"sid": sid}
        if self.scm is None or self._account(expected) != expected:
            raise ProtocolError("pilot_service_account_unconfirmed")
        config = ConfigurationResource(self.root / "config" / "service.json", self._service_policy)
        if config.inspect(None) is None:
            raise ProtocolError("pilot_service_config_missing")
        account = self.net.NetUserGetInfo(None, ACCOUNT, 1)
        if account["flags"] & DISABLED:
            self.net.NetUserSetInfo(None, ACCOUNT, 1008, {"flags": account["flags"] & ~DISABLED})
        return "Running" if self.scm.start(timeout)["CurrentState"] == 4 else None

    def stop_service(self, timeout):
        current = self.scm.stop(timeout) if self.scm is not None else None
        return "Stopped" if current is None or current["CurrentState"] == 1 else None

    def _grant_request(self, endpoint, payload=None):
        from .acceptance import _hub, _grant_path
        from .pilot import request

        _, control = _hub(self.plan)
        status, answer = request(_grant_path(self.plan) + "/" + endpoint, control,
                                 post=payload is not None, payload=payload,
                                 timeout={"service-identity": 20, "console-canary": 20, "acl-canary": 45,
                                          "provider-canary": 240}.get(endpoint, 3))
        if status != 200:
            raise ProtocolError("pilot_service_grant_not_confirmed")
        return answer

    def deliver_delegation(self, sid, grant, timeout):
        # The service waits for DPAPI provisioning before accepting Start.
        if self.start_service(sid, timeout) != "Running":
            raise ProtocolError("pilot_scm_start_unconfirmed")
        self._grant_request("deliver", {"installation": self.installation, "token": grant["token"],
                                        "expires": grant["expires"], "service_sid": sid})

    def delegation_binding(self, sid, grant_id):
        answer = self._grant_request("binding")
        return (answer.get("stored") is True and answer.get("service_sid") == sid
                and answer.get("grant_id") == grant_id)

    def check_delegated_access(self, grant_id):
        answer = self._grant_request("delegated-check")
        if answer.get("grant_id") != grant_id or answer.get("status") not in (200, 401, 403):
            raise ProtocolError("pilot_delegated_probe_unconfirmed")
        return answer["status"]

    def hub_closed(self, observed, timeout):
        from .windows_evidence import process_gone

        return process_gone(observed, timeout)

    def observe(self, phase, state, timeout):
        if phase == "new-console":
            from .console_observer import measure_console
            from .native_plan import paths_for_plan

            _, evidence_root = paths_for_plan(self.plan)
            return measure_console(evidence_root, self.installation, self.plan["watcher"], state["service_sid"],
                                   lambda: self._grant_request("console-canary", {"installation": self.installation}))
        if phase == "effective-acl":
            return self._grant_request("acl-canary", {"installation": self.installation})
        if phase == "synthetic-provider":
            return self._observe_provider(state, timeout)
        if phase != "session0":
            raise ProtocolError("native_acceptance_probe_unavailable")
        from .windows_evidence import process_identity, session_zero, ungranted_pipe_access_denied

        scm = self.scm.status() if self.scm is not None else None
        if scm is None or scm["CurrentState"] != 4:
            raise ProtocolError("pilot_scm_not_running")
        pid = scm["ProcessId"]
        actual = process_identity(pid)
        forwarded = self._grant_request("service-identity")
        current = self.scm.status()
        if current is None or current["CurrentState"] != 4 or current["ProcessId"] != pid:
            raise ProtocolError("pilot_scm_changed_during_probe")
        sid = state["service_sid"]
        evidence = session_zero(actual, forwarded["identity"], sid)
        evidence.update(
            missing_key_rejected=forwarded.get("missing_key_rejected") is True,
            incorrect_signature_rejected=forwarded.get("incorrect_signature_rejected") is True,
            other_user_rejected=ungranted_pipe_access_denied(pid, {sid, self.hub_sid}),
            same_sid_signer_accepted=forwarded.get("same_sid_signer_accepted") is True,
        )
        return evidence

    def close_admission(self, timeout):
        if self.stop_service(timeout) != "Stopped":
            raise ProtocolError("pilot_scm_stop_unconfirmed")

    def prepare_removal(self, state, timeout):
        account = state["resources"].get("account", {}).get("identity")
        if self.root is not None and account is not None:
            from .windows_profile import delete_profile, registered_profile

            live = self._account(account)
            if live is None:
                if registered_profile(account["sid"]) is not None:
                    raise ProtocolError("pilot_profile_account_not_owned")
            else:
                delete_profile(live["sid"], ACCOUNT)

    def removal_evidence(self, state, timeout):
        from .delegation_store import STORE_NAME
        from .native_plan import paths_for_plan, verify_retention
        from .windows_evidence import pipe_absent
        from .windows_profile import profiles_directory, registered_profile

        paths_absent = self.root is not None and not os.path.lexists(self.root)
        service_absent = self.scm is not None and self.scm.status() is None
        resources = state["resources"]
        account = resources.get("account", {}).get("identity") or {}
        tracked_sid = state.get("service_sid", account.get("sid"))
        rights = resources.get("rights", {}).get("identity")
        if not (paths_absent and service_absent):
            raise ProtocolError("native_pilot_inventory_still_present")
        if state.get("shutdown_requested") is not True:
            reply = self._grant_request("discard-signing", {"installation": self.installation})
            if reply != {"grant_id": self.installation, "signing_key_absent": True}:
                raise ProtocolError("pilot_signing_key_removal_unconfirmed")
        root = Path(self.plan["hub_data_dir"])
        _, evidence_root = paths_for_plan(self.plan)
        baseline = state.get("retained_before")
        profile_absent = (tracked_sid is None or (registered_profile(tracked_sid) is None
                          and not os.path.lexists(profiles_directory() / ACCOUNT)))
        return {
            "account_absent": self._account({"sid": tracked_sid} if tracked_sid else None) is None,
            "groups_absent": all(self._group(name, None) is None for name in self._group_names().values()),
            "service_absent": service_absent,
            "pipe_closed": pipe_absent(),
            "grant_revoked": state.get("grant_revoked") is True,
            "blob_absent": not os.path.lexists(self.root / "state" / "control" / STORE_NAME),
            "pilot_key_absent": not os.path.lexists(root / "worker-pilot-signing.dpapi"),
            "rights_removed": self._rights(rights) is None,
            "aces_removed": paths_absent,
            "pilot_paths_removed": paths_absent and profile_absent,
            "installed_preserved": bool(baseline and verify_retention(self.plan, evidence_root, "after") == baseline),
        }

    def provider_removal_evidence(self, state):
        from .native_plan import paths_for_plan, verify_provider_removal

        _, evidence_root = paths_for_plan(self.plan)
        return verify_provider_removal(self.plan, evidence_root, state)

    def _observe_provider(self, state, timeout):
        grant = state["grant_id"]
        if self.check_delegated_access(grant) not in (401, 403):
            raise ProtocolError("pilot_provider_requires_revoked_grant")
        try:
            if self.start_service(state["service_sid"], min(20, timeout)) != "Running":
                raise ProtocolError("pilot_scm_start_unconfirmed")
            result = self._grant_request("provider-canary", {"installation": self.installation})
            if self.check_delegated_access(grant) not in (401, 403):
                raise ProtocolError("pilot_provider_grant_reactivated")
            return {**result, "grant_still_revoked": True}
        finally:
            if self.stop_service(min(20, timeout)) != "Stopped":
                raise ProtocolError("pilot_maintenance_stop_unconfirmed")

    def require_complete_acceptance(self):
        # The administrative run and its rollback require separate authorization.
        raise ProtocolError("native_administrative_run_not_authorized")

    def _probe_directory(self, path):
        names = self._group_names()
        principals = (self._lookup(ACCOUNT), self._lookup(names["runtime"]))
        return protected_directory(path, tuple((0, INHERIT_CHILDREN, READ, sid) for sid in principals), inherit=True)

    def _probe_content(self, relative, digest):
        bundle = checked_path(self.plan["native"]["bundle"], directory=True)
        source = checked_path(bundle / relative, directory=False)
        with source.open("rb") as stream:
            body = stream.read(256 * 1024 * 1024 + 1)
        if len(body) > 256 * 1024 * 1024 or sha256(body).hexdigest() != digest:
            raise ProtocolError("pilot_bundle_not_sealed")
        return body

    def _probe_resources(self):
        from .native_plan import probe_files
        from .provider_check import PROFILE_CONFIG

        root = self.root / "probe-runtime"
        files = probe_files(self.plan)
        directories = {root, *(parent for name in files for parent in (root / name).parents
                                if parent.is_relative_to(root))}
        for path in sorted(directories, key=lambda path: (len(path.parts), str(path))):
            identifier = sha256(path.relative_to(root).as_posix().encode()).hexdigest()
            yield "probe_dir_" + identifier, DirectoryResource(path, partial(self._probe_directory, path),
                                                               self.directory_ops)
        for name, digest in sorted(files.items()):
            identifier = sha256(name.encode()).hexdigest()
            yield "probe_file_" + identifier, ConfigurationResource(root / name,
                                                                    partial(self._probe_content, name, digest))
        yield "provider_config", ConfigurationResource(self.root / "state/jobs/A/profile/config.toml",
                                                       lambda: PROFILE_CONFIG)

    def operations(self):
        yield "account", SimpleNamespace(inspect=self._account, create=self._add_account, remove=self._remove_account)
        for role, name in self._group_names().items():
            yield role, SimpleNamespace(inspect=partial(self._group, name),
                                        create=partial(self.net.NetLocalGroupAdd, None, 1,
                                                       {"name": name, "comment": self.marker}),
                                        remove=partial(self._remove_group, name))
        yield "rights", SimpleNamespace(inspect=self._rights, create=self._add_rights, remove=self._remove_rights)
        if self.root is not None:
            for role, relative in DIRECTORIES.items():
                yield role, DirectoryResource(self.root / relative, partial(self._directory_spec, role), self.directory_ops)
            if "provider/codex.exe" in self.plan["native"].get("bundle_hashes", {}):
                yield from self._probe_resources()
            yield "signing", ConfigurationResource(self.root / "config" / "hub.key", self._hub_public_key)
            yield "policy", ConfigurationResource(self.root / "config" / "service.json", self._service_policy)
        if self.scm is not None:
            yield "service", SimpleNamespace(inspect=self._service, create=self._register, remove=self._remove_service)
