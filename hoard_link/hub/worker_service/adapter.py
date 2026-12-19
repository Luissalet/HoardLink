"""Opt-in bridge from the Hub worker lifecycle to the Session 0 service."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
from shutil import copyfile
from time import sleep
from uuid import uuid4

from .protocol import ID, ProtocolError, RemoteError, call, probe_rejected_signature
from .runtime import checked_path, load_policy

CONFIG = "HOARD_AGORA_WORKER_SERVICE_CONFIG"
MARKER = "session0_worker_service"


@contextmanager
def _scm():
    import pywintypes
    import win32service

    try:
        scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
        try:
            service = win32service.OpenService(scm, "HoardAgoraWorker", win32service.SERVICE_QUERY_STATUS)
            try:
                yield win32service.QueryServiceStatusEx(service)
            finally:
                win32service.CloseServiceHandle(service)
        finally:
            win32service.CloseServiceHandle(scm)
    except pywintypes.error as exc:
        raise ProtocolError("worker_service_scm_unavailable") from exc


class NativeClient:
    def __init__(self, spec):
        import win32crypt
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        self.spec = spec
        protected = checked_path(spec["signing_blob"], directory=False).read_bytes()
        raw = win32crypt.CryptUnprotectData(protected, None, None, None, 1)[1]
        self.key = Ed25519PrivateKey.from_private_bytes(raw)

    def expected_pid(self):
        if self.spec.get("fixture", False):
            return self.spec["expected_server_pid"]
        with _scm() as status:
            if status["CurrentState"] != 4:
                raise ProtocolError("worker_service_not_running")
            return status["ProcessId"]

    @contextmanager
    def _channel(self):
        from . import pipe_windows

        pid = self.expected_pid()
        with pipe_windows.client(self.spec["pipe"], pid, fixture=self.spec.get("fixture", False)) as channel:
            if self.expected_pid() != pid:
                raise ProtocolError("worker_service_changed_during_connect")
            yield channel

    def probe_rejected_key(self, *, missing):
        with self._channel() as channel:
            return probe_rejected_signature(channel, missing=missing)

    def request(self, operation, arguments, *, request_id=None):
        with self._channel() as channel:
            if operation == "console_canary":
                channel.receive_timeout = 16000
            elif operation == "acl_canary":
                channel.receive_timeout = 40000
            elif operation == "provider_canary":
                channel.receive_timeout = 200000
            result = call(channel, self.key, operation, arguments, request_id=request_id)
            try:
                channel.send(b".")
            except OSError:
                # The typed receipt has arrived. The final byte only releases the listener.
                pass
            return result


class ManagedProcess:
    def __init__(self, client, arguments, pid, source, log_path, result_path, *, start_args=None):
        self.client, self.arguments, self.pid = client, arguments, pid
        self.source, self.log_path, self.result_path = source, log_path, result_path
        self.offset = log_path.stat().st_size if log_path.is_file() else 0
        self.paths = (log_path, result_path)
        self.started_at = None
        self.returncode = None
        self.start_args = start_args
        self._stop_id = uuid4().hex

    def begin(self):
        try:
            receipt = self.client.request("start", self.start_args, request_id=self.arguments["input_id"])
        except OSError:
            # The service may have accepted it. The durable intent is reconciled by Status.
            return
        pid = receipt.get("pid")
        if type(pid) is int and pid > 0 and receipt.get("running") is True:
            self.pid = pid

    def _status(self):
        try:
            return self.client.request("status", self.arguments)
        except RemoteError as exc:
            if self.pid is None and str(exc) == "unknown_run":
                # The single service listener has finished processing our Start before this Status.
                return {"pid": 0, "running": False, "code": 126}
            raise

    def _copy_log(self):
        source = self.source.with_suffix(".jsonl")
        if source.is_file():
            with checked_path(source, directory=False).open("rb") as reader, self.log_path.open("ab") as target:
                reader.seek(self.offset)
                while block := reader.read(65536):
                    target.write(block)
                self.offset = reader.tell()

    def poll(self):
        if self.returncode is not None:
            return self.returncode
        state = self._status()
        pid = state.get("pid")
        if type(pid) is not int or pid < 0 or (self.pid is not None and self.pid != pid):
            raise ProtocolError("worker_service_run_identity_changed")
        if pid:
            self.pid = pid
        self._copy_log()
        if state.get("running") is True:
            return None
        code = state.get("code")
        if type(code) is not int:
            raise ProtocolError("worker_service_invalid_exit_code")
        result = self.source.with_suffix(".txt")
        if result.is_file():
            copyfile(checked_path(result, directory=False), self.result_path)
        self.returncode = code
        return code

    def wait(self, stopping=None, observe=None):
        observed = None
        while stopping is None or not stopping.is_set():
            try:
                code = self.poll()
            except OSError:
                if observe is None:
                    raise
                if observed is not False:
                    observe(False)
                observed = False
            else:
                if observe is not None and observed is not True:
                    observe(True)
                observed = True
                if code is not None:
                    return code
            if stopping is None:
                sleep(0.25)
            else:
                stopping.wait(1)
        return None

    def terminate(self):
        try:
            receipt = self.client.request("stop", self.arguments, request_id=self._stop_id)
        except RemoteError as exc:
            if self.pid is None and str(exc) == "unknown_run":
                self.returncode = 125
                return
            raise
        if receipt.get("stop_requested") is not True:
            raise ProtocolError("worker_service_stop_rejected")


class HubWorkerService:
    def __init__(self, spec, client=None):
        self.spec = spec
        self.client = client if client is not None else NativeClient(spec)
        self.inbox = checked_path(spec["inbox"], directory=True)

    def task_worktree(self, space_id, task_id, provider):
        entries = [(key, entry) for key, entry in self.spec["worktrees"].items()
                   if entry.get("agora_space") == space_id and entry.get("agora_task_id") == task_id
                   and provider in entry.get("providers", [])]
        if len(entries) != 1 or provider not in self.spec["providers"]:
            raise ProtocolError("unregistered_worker_service_task")
        key, entry = entries[0]
        return key, checked_path(entry["path"], directory=True)

    def prepare(self, worker_id, provider, command, cwd, log_path, result_path, *, worktree_id=None):
        workspace = checked_path(cwd, directory=True)
        entries = [(key, entry) for key, entry in self.spec["worktrees"].items()
                   if Path(entry["path"]) == workspace and provider in entry.get("providers", [])
                   and (worktree_id is None or key == worktree_id)]
        if len(entries) != 1 or provider not in self.spec["providers"]:
            raise ProtocolError("unregistered_worker_service_workspace")
        worktree_id, entry = entries[0]
        output = checked_path(entry["output"], directory=True)
        arguments = []
        for arg in command[1:]:
            if arg == str(result_path):
                arguments.append("{result}")
            elif arg == str(cwd):
                arguments.append("{workspace}")
            else:
                arguments.append(arg)
        input_id = uuid4().hex
        path = self.inbox / (input_id + ".json")
        staging = path.with_suffix(".tmp")
        with staging.open("x", encoding="utf-8") as stream:
            json.dump({"arguments": arguments}, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        staging.replace(path)
        identity = {"job_id": entry["job_id"], "input_id": input_id}
        local = log_path.with_suffix(".service.json")
        pending = local.with_suffix(".tmp")
        with pending.open("x", encoding="utf-8") as stream:
            json.dump({"worker_id": worker_id, "worktree_id": worktree_id, "identity": identity,
                       "provider": provider}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        pending.replace(local)
        return ManagedProcess(self.client, identity, None, output / input_id, log_path, result_path,
                              start_args={**identity, "provider": provider, "worktree_id": worktree_id})

    def start(self, worker_id, provider, command, cwd, log_path, result_path, *, worktree_id=None):
        process = self.prepare(worker_id, provider, command, cwd, log_path, result_path, worktree_id=worktree_id)
        process.begin()
        return process

    @staticmethod
    def recorded_worktree(log):
        return load_policy(Path(log).with_suffix(".service.json"))["worktree_id"]

    def recover(self, row, directory):
        log = Path(row["log_path"])
        if log.parent != directory or log.suffix != ".jsonl" or not log.stem.startswith(row["id"]):
            raise ProtocolError("invalid_worker_service_receipt_path")
        metadata = load_policy(log.with_suffix(".service.json"))
        entry = self.spec["worktrees"].get(metadata.get("worktree_id"))
        identity = metadata["identity"]
        pid = row["pid"] or metadata.get("pid")
        fields = dict(row)
        if (entry is None or metadata.get("worker_id") != row["id"]
                or identity.get("job_id") != entry["job_id"]
                or (fields.get("launch_cwd") and Path(fields["launch_cwd"]) != Path(entry["path"]))
                or (fields.get("agora_task_id") and fields["agora_task_id"] != entry.get("agora_task_id"))
                or not isinstance(identity.get("input_id"), str) or ID.fullmatch(identity["input_id"]) is None
                or (metadata.get("pid") and row["pid"] and metadata["pid"] != row["pid"])):
            raise ProtocolError("worker_service_receipt_mismatch")
        output = checked_path(entry["output"], directory=True)
        result = log.with_suffix(".txt") if "-resume-" in log.stem else directory / (row["id"] + ".result.txt")
        process = ManagedProcess(self.client, identity, pid, output / identity["input_id"], log, result)
        process.started_at = row["process_started_at"]
        return process


def configured():
    """The old launcher remains selected unless an explicit Windows policy is provided."""
    path = os.environ.get(CONFIG)
    if not path:
        return None
    if os.name != "nt":
        raise ProtocolError("worker_service_requires_windows")
    return HubWorkerService(load_policy(path))
