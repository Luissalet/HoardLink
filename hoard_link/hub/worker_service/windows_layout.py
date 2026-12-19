"""Protected directory inventory for a new pilot below its own QA root."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import file_digest, sha256
from pathlib import Path
import os
import re
import stat
from uuid import uuid4

from .protocol import ProtocolError
from .runtime import checked_path

SYSTEM = "S-1-5-18"
ADMINISTRATORS = "S-1-5-32-544"
OWNER_RIGHTS = "S-1-3-4"
FULL = 0x1F01FF
TRAVERSE = 0x00100020
READ = 0x001200A9
WRITE_CHILDREN = 0x001201BF
MODIFY = 0x001301BF
OWNER_CHANGES = 0x000C0000
INHERIT_CHILDREN = 3
INHERIT_ONLY = 8
LOCAL_SID = re.compile(r"S-1-5-21-(?:[0-9]+-){3}[0-9]+\Z")


@dataclass(frozen=True)
class Directory:
    path: Path
    aces: tuple
    contains_work: bool = False

    def sddl(self):
        types = {0: "A", 1: "D"}
        flags = {0: "", INHERIT_CHILDREN: "OICI", INHERIT_CHILDREN | INHERIT_ONLY: "OICIIO"}
        return "O:BAD:P" + "".join(
            f"({types[kind]};{flags[mask_flags]};0x{mask:08x};;;{sid})"
            for kind, mask_flags, mask, sid in self.aces
        )


def protected_directory(path, access, *, contains_work=False, inherit=False):
    flags = INHERIT_CHILDREN if contains_work or inherit else 0
    aces = ((1, flags, OWNER_CHANGES, OWNER_RIGHTS), (0, flags, FULL, SYSTEM),
            (0, flags, FULL, ADMINISTRATORS), *access)
    return Directory(path, aces, contains_work)


DIRECTORIES = {
    "acl": ".",
    "config": "config",
    "state": "state",
    "control": "state/control",
    "inbox": "state/inbox",
    "jobs": "state/jobs",
    "job_A": "state/jobs/A",
    "profile_A": "state/jobs/A/profile",
    "temporary_A": "state/jobs/A/temporary",
    "out_A": "state/jobs/A/output",
    "job_B": "state/jobs/B",
    "profile_B": "state/jobs/B/profile",
    "temporary_B": "state/jobs/B/temporary",
    "out_B": "state/jobs/B/output",
    "worktrees": "worktrees",
    "worktree_A": "worktrees/A",
    "worktree_B": "worktrees/B",
}


def _allow(sid, mask, flags=0):
    return (0, flags, mask, sid)


def directory_policy(root, service, hub, jobs):
    a, b = jobs["A"], jobs["B"]
    principal_sids = (service, hub, a, b)
    if (len(set(principal_sids)) != len(principal_sids)
            or not all(isinstance(sid, str) and LOCAL_SID.fullmatch(sid) for sid in principal_sids)):
        raise ProtocolError("pilot_directory_principals_conflict")
    traverse = tuple(_allow(sid, TRAVERSE) for sid in principal_sids)
    result = {}
    for name, relative in DIRECTORIES.items():
        role = name.rsplit("_", 1)[-1]
        if name in {"acl", "state", "jobs", "worktrees"}:
            entries, writable = traverse, False
        elif name == "config":
            entries, writable = (_allow(service, READ, INHERIT_CHILDREN),), False
        elif name == "control":
            entries, writable = (_allow(service, MODIFY, INHERIT_CHILDREN),), True
        elif name == "inbox":
            entries, writable = (_allow(service, READ, INHERIT_CHILDREN), _allow(hub, MODIFY, INHERIT_CHILDREN)), True
        elif name.startswith("job_"):
            entries, writable = tuple(_allow(sid, TRAVERSE) for sid in (service, hub, jobs[role])), False
        else:
            # The standing pair may write below its leaf but may not delete the leaf itself.
            entries = tuple(_allow(sid, WRITE_CHILDREN) for sid in (service, jobs[role]))
            entries += tuple(_allow(sid, MODIFY, INHERIT_CHILDREN | INHERIT_ONLY) for sid in (service, jobs[role]))
            if name.startswith("out_"):
                entries += (_allow(hub, READ, INHERIT_CHILDREN),)
            writable = True
        result[name] = protected_directory(root / relative, entries, contains_work=writable, inherit=name == "config")
    return result


class DirectoryResource:
    """An independently journaled directory, created with its final protected DACL."""

    def __init__(self, path, policy, fs):
        self.path = path
        self.policy = policy
        self.fs = fs

    def inspect(self, expected):
        try:
            path = checked_path(self.path, directory=True)
        except FileNotFoundError:
            return None
        spec = self.policy()
        self.fs.require_policy(spec)
        metadata = path.stat()
        identity = {"path": str(path), "device": metadata.st_dev, "file_id": metadata.st_ino,
                    "policy_sha256": sha256(spec.sddl().encode()).hexdigest()}
        if expected is not None and identity != expected:
            raise ProtocolError("pilot_directory_identity_changed")
        return identity

    def create(self):
        checked_path(self.path.parent, directory=True)
        if self.inspect(None) is not None:
            raise ProtocolError("pilot_directory_already_exists")
        self.fs.create(self.policy())

    def remove(self, expected):
        if self.inspect(expected) is not None:
            self.fs.remove(self.policy())


class ConfigurationResource:
    """One immutable file published within the protected config leaf."""

    def __init__(self, path, contents):
        self.path = path
        self.contents = contents

    def inspect(self, expected):
        try:
            path = checked_path(self.path, directory=False)
        except FileNotFoundError:
            return None
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if expected is None:
                desired = self.contents()
                value = stream.read(len(desired) + 1)
                if value != desired:
                    raise ProtocolError("pilot_config_contents_changed")
                digest = sha256(value).hexdigest()
            else:
                # The initial receipt already bound these bytes to the plan. Removal need not reach their source.
                if expected.get("path") != str(path) or expected.get("file_id") != info.st_ino:
                    raise ProtocolError("pilot_config_identity_changed")
                if info.st_size > 256 * 1024 * 1024:
                    raise ProtocolError("pilot_config_contents_changed")
                digest = file_digest(stream, "sha256").hexdigest()
                if digest != expected.get("sha256"):
                    raise ProtocolError("pilot_config_contents_changed")
        return {"path": str(path), "file_id": info.st_ino, "sha256": digest}

    def create(self):
        checked_path(self.path.parent, directory=True)
        if os.path.lexists(self.path):
            raise ProtocolError("pilot_config_already_exists")
        desired = self.contents()
        temporary = self.path.with_name(f".{self.path.name}.{uuid4().hex}")
        try:
            with temporary.open("xb") as stream:
                stream.write(desired)
                stream.flush()
                os.fsync(stream.fileno())
            if os.path.lexists(self.path):
                raise ProtocolError("pilot_config_already_exists")
            temporary.rename(self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def remove(self, expected):
        if self.inspect(expected) is not None:
            self.path.unlink()


def _owned_tree(root):
    """Collect identities before deleting any child. Never descend through a reparse point."""
    pending = [root]
    entries = []
    device = root.stat().st_dev
    while pending:
        path = pending.pop()
        checked_path(path)
        info = path.lstat()
        if info.st_dev != device or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise ProtocolError("pilot_directory_unowned_content")
        directory = stat.S_ISDIR(info.st_mode)
        if directory:
            pending.extend(path.iterdir())
        elif info.st_nlink != 1:
            raise ProtocolError("pilot_directory_unowned_content")
        entries.append((path, directory, info.st_ino))
    return entries


class WindowsDirectoryOps:
    def require_policy(self, spec):
        import win32security as security

        checked_path(spec.path, directory=True)
        info = security.GetNamedSecurityInfo(str(spec.path), security.SE_FILE_OBJECT,
                                             security.OWNER_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION)
        owner = security.ConvertSidToStringSid(info.GetSecurityDescriptorOwner())
        control, _ = info.GetSecurityDescriptorControl()
        acl = info.GetSecurityDescriptorDacl()
        if owner != ADMINISTRATORS or not control & 0x1000 or acl is None:
            raise ProtocolError("pilot_directory_dacl_mismatch")
        observed = []
        for index in range(acl.GetAceCount()):
            ace = acl.GetAce(index)
            if len(ace) != 3 or len(ace[0]) != 2:
                raise ProtocolError("pilot_directory_dacl_mismatch")
            (kind, flags), mask, sid = ace
            observed.append((kind, flags, mask & 0xFFFFFFFF, security.ConvertSidToStringSid(sid)))
        if tuple(observed) != spec.aces:
            raise ProtocolError("pilot_directory_dacl_mismatch")

    def create(self, spec):
        import pywintypes
        import win32file
        import win32security as security

        attributes = pywintypes.SECURITY_ATTRIBUTES()
        attributes.SECURITY_DESCRIPTOR = security.ConvertStringSecurityDescriptorToSecurityDescriptor(spec.sddl(), 1)
        win32file.CreateDirectory(str(spec.path), attributes)

    def remove(self, spec):
        self.require_policy(spec)
        if not spec.contains_work:
            spec.path.rmdir()
            return
        for path, directory, identity in reversed(_owned_tree(spec.path)):
            info = checked_path(path, directory=directory).lstat()
            if info.st_ino != identity:
                raise ProtocolError("pilot_directory_identity_changed")
            if directory:
                path.rmdir()
            else:
                path.unlink()
