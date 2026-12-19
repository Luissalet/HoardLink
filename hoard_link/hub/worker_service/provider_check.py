"""The maintenance-only Codex acceptance round trip in the pilot's restricted job A."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from itertools import chain
import json
import os
from pathlib import Path
import re
import subprocess
from time import monotonic
from uuid import uuid4

from ..._process import popen_hidden
from ..agora_capacity import CodexCapacityError, build_usage_report
from .protocol import ProtocolError
from .runtime import checked_path

PROFILE_CONFIG = b'''cli_auth_credentials_store = "keyring"
forced_login_method = "chatgpt"
approval_policy = "never"
sandbox_mode = "read-only"
[features]
secret_auth_storage = true
[windows]
sandbox = "unelevated"
'''
SECRET_STORE = Path("secrets/codex_auth.age")
ACCOUNT_ID = re.compile(r"codex-[0-9a-f]{40}\Z")
THREAD_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}\Z")
FRAME_LIMIT = 1024 * 1024
SYNTHETIC_PROMPT = "Reply with only PILOT_OK. Do not use tools or read files."
PROBE_SECONDS = 180


class AppServer:
    def __init__(self, process):
        self.process = process
        self.sequence = 0
        self.completions = []

    def send(self, message):
        self.process.stdin.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        self.process.stdin.flush()

    def messages(self):
        while True:
            line = self.process.stdout.readline(FRAME_LIMIT + 1)
            if not line or len(line) > FRAME_LIMIT or not line.endswith(b"\n"):
                raise ProtocolError("pilot_codex_rpc_incomplete")
            message = json.loads(line)
            if not isinstance(message, dict) or ("method" in message and "id" in message):
                # This fixed automation cannot approve a tool, solicit input, or answer another server request.
                raise ProtocolError("pilot_codex_rpc_unexpected")
            yield message

    def call(self, method, params=None):
        self.sequence += 1
        message = {"id": self.sequence, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        for incoming in self.messages():
            if incoming.get("method") == "turn/completed":
                self.completions.append(incoming)
                if len(self.completions) > 2:
                    raise ProtocolError("pilot_codex_rpc_unexpected")
            if incoming.get("id") == self.sequence:
                result = incoming.get("result")
                if "error" in incoming or not isinstance(result, dict):
                    raise ProtocolError("pilot_codex_rpc_failed")
                return result

    def turn(self, thread_id):
        self.completions.clear()
        result = self.call("turn/start", {"threadId": thread_id,
                                         "input": [{"type": "text", "text": SYNTHETIC_PROMPT}]})
        turn_id = result.get("turn", {}).get("id")
        if not isinstance(turn_id, str) or not THREAD_ID.fullmatch(turn_id):
            raise ProtocolError("pilot_codex_turn_unconfirmed")
        for message in chain(self.completions, self.messages()):
            if message.get("method") == "turn/completed":
                details = message.get("params", {})
                turn = details.get("turn", {})
                if details.get("threadId") == thread_id and turn.get("id") == turn_id:
                    if turn.get("status") != "completed" or turn.get("error") is not None:
                        raise ProtocolError("pilot_codex_turn_failed")
                    return


@contextmanager
def app_server(executable, worktree):
    flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    with popen_hidden([str(executable), "app-server", "--listen", "stdio://"], cwd=worktree,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=flags) as process:
        try:
            rpc = AppServer(process)
            rpc.call("initialize", {"clientInfo": {"name": "hoard_worker_pilot", "version": "1"}})
            rpc.send({"method": "initialized", "params": {}})
            yield rpc
        finally:
            process.stdin.close()
            try:
                code = process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
                raise ProtocolError("pilot_codex_shutdown_unconfirmed") from None
            if code != 0:
                raise ProtocolError("pilot_codex_shutdown_unconfirmed")


def _quota(rpc, expected):
    account = rpc.call("account/read", {"refreshToken": False}).get("account")
    if not isinstance(account, dict) or account.get("type") != "chatgpt":
        raise ProtocolError("pilot_codex_credential_unconfirmed")
    try:
        report = build_usage_report(account, rpc.call("account/rateLimits/read"))
    except CodexCapacityError:
        raise ProtocolError("pilot_codex_quota_unconfirmed") from None
    if report["pool_id"] != expected:
        raise ProtocolError("pilot_codex_account_mismatch")
    values = [row["remaining_percent"] for row in report["windows"] if row["measurement"] == "measured"]
    if not values:
        raise ProtocolError("pilot_codex_quota_unconfirmed")
    return min(values)


def _thread(result):
    thread = result.get("thread", {})
    identifier = thread.get("id")
    if (not isinstance(identifier, str) or not THREAD_ID.fullmatch(identifier)
            or thread.get("ephemeral") is not False or thread.get("modelProvider") != "openai"):
        raise ProtocolError("pilot_codex_thread_unconfirmed")
    return identifier


def round_trip(connect, expected):
    with connect() as first:
        first_quota = _quota(first, expected)
        options = {"sandbox": "read-only", "approvalPolicy": "never", "modelProvider": "openai", "ephemeral": False}
        started = _thread(first.call("thread/start", options))
        first.turn(started)
    with connect() as second:
        remaining = min(first_quota, _quota(second, expected))
        resumed = _thread(second.call("thread/resume", {"threadId": started, "excludeTurns": True}))
        if started != resumed:
            raise ProtocolError("pilot_codex_resume_mismatch")
        second.turn(resumed)
    return {"provider": "codex", "account_id": expected, "remaining_percent": remaining,
            "session_id": started, "resumed_session_id": resumed, "credential_valid": True}


def provider_worker(sid, job, runtime, account):
    from .acl_check import _worker_identity

    _worker_identity(sid, job, runtime)
    profile = checked_path(os.environ["CODEX_HOME"], directory=True)
    root = profile.parents[3]
    worktree = checked_path(root / "worktrees" / "A", directory=True)
    if (not ACCOUNT_ID.fullmatch(account) or profile != root / "state" / "jobs" / "A" / "profile"
            or root.parent.name != "pilot-service" or "_qa" not in root.parts or Path.cwd() != worktree
            or os.path.lexists(profile / "auth.json")
            or checked_path(profile / "config.toml", directory=False).read_bytes() != PROFILE_CONFIG):
        raise ProtocolError("pilot_codex_profile_not_sealed")
    checked_path(profile / SECRET_STORE, directory=False)
    executable = checked_path(root / "probe-runtime" / "provider" / "codex.exe", directory=False)
    print(json.dumps(round_trip(lambda: app_server(executable, worktree), account)), flush=True)


def provider_receipt(policy, identity):
    from .acl_check import _dir, controller, pilot_root, restricted_context, stop_worker, wait_worker_report
    from .pilot import CLOSED
    from .windows_launch import launch

    root = pilot_root(policy, identity)
    sid, jobs, runtime = policy["service_sid"], policy["pilot_job_sids"], policy["runtime_sid"]
    account = policy["pilot_provider_account"]
    profile = checked_path(root / "state" / "jobs" / "A" / "profile", directory=True)
    secrets = checked_path(profile / SECRET_STORE, directory=False)
    cwd = checked_path(root / "worktrees" / "A", directory=True)
    temporary = checked_path(profile.parent / "temporary", directory=True)
    env = {**CLOSED, "CODEX_HOME": str(profile), "USERPROFILE": str(profile),
           "HOME": str(profile), "APPDATA": str(profile), "LOCALAPPDATA": str(profile),
           "TEMP": str(temporary), "TMP": str(temporary)}
    argv = [str(controller(root)), "provider-worker", "--service-sid", sid, "--job-sid", jobs["A"],
            "--runtime-sid", runtime, "--account", account]
    log = checked_path(policy["control"], directory=True) / f"provider-worker-{uuid4().hex}.jsonl"
    with restricted_context(sid, jobs["A"], runtime):
        if not _dir(secrets, 1):
            raise ProtocolError("pilot_codex_own_store_denied")
    with restricted_context(sid, jobs["B"], runtime):
        # Read, overwrite and replace are tested against the actual encrypted store and its directory.
        if any((_dir(secrets, 1), _dir(secrets, 2), _dir(secrets, 0x10000),
                _dir(secrets.parent, 2), _dir(secrets.parent, 0x40))):
            raise ProtocolError("pilot_codex_peer_store_accessible")
    with ExitStack() as resources:
        with log.open("xb") as out:
            resources.callback(log.unlink)
            process = launch(argv, cwd=cwd, env=env, log=out, job_sid=jobs["A"], policy=policy, fixture=False)
            resources.callback(stop_worker, process)
        answer = wait_worker_report(process, log, deadline=monotonic() + PROBE_SECONDS, must_exit=True)
    return {**answer, "other_job_denied": True, "maintenance_only": True}
