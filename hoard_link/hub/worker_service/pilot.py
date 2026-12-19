"""Pilot controller entry points. Fixture and SCM modes have separate trust roots."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from hmac import compare_digest
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from threading import Event, Thread
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from .protocol import ProtocolError
from .runtime import checked_path, load_policy

PORT = 54167
URL = f"http://127.0.0.1:{PORT}"
CLOSED = {
    "HOARD_HUB_URL": "http://127.0.0.1:9",
    "HOARD_HUB_TOKEN_FILE": r"E:\nonexistent\hub-token",
    "HOARD_HUB_AUTOSTART": "0",
    "CYRANO_URL": "http://127.0.0.1:9",
    "CYRANO_TOKEN_FILE": r"E:\nonexistent\token",
    "VITRUVIUS_URL": "http://127.0.0.1:9",
    "VITRUVIUS_TOKEN_FILE": r"E:\nonexistent\token",
    "HOARD_FAUSTUS_URL": "http://127.0.0.1:9",
    "HOARD_FAUSTUS_TOKEN": "",
    "HOARD_LLM_URL": "http://127.0.0.1:9",
    "HOARD_COMFY_URL": "http://127.0.0.1:9",
}
INSTALL_ID = re.compile(r"[0-9a-f]{32}\Z")


def require_closed():
    if any(os.environ.get(key, "") != value for key, value in CLOSED.items()):
        raise ProtocolError("pilot_requires_closed_environment")


def write_json(path, data):
    path = Path(path)
    parent = checked_path(path.parent, directory=True)
    target = parent / path.name
    if target.exists():
        checked_path(target, directory=False)
    staging = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
    with staging.open("x", encoding="utf-8") as stream:
        json.dump(data, stream)
        stream.flush()
        os.fsync(stream.fileno())
    staging.replace(target)


def receipt(plan, step, evidence, target):
    write_json(target, {"installation_id": plan["installation_id"], "step": step, "ok": True, "evidence": evidence})


def read_plan(path):
    plan = load_policy(path)
    number = plan.get("installation_id")
    hub_sid = plan.get("hub_sid")
    if (not isinstance(number, str) or INSTALL_ID.fullmatch(number) is None or plan.get("hub_url") != URL
            or not isinstance(hub_sid, str) or re.fullmatch(r"S-1-5-21-(?:[0-9]+-){3}[0-9]+", hub_sid) is None
            or type(plan.get("fixture", False)) is not bool):
        raise ProtocolError("invalid_pilot_plan")
    root = checked_path(Path(plan["hub_data_dir"]).parent, directory=True)
    if Path(plan["hub_data_dir"]).name != number or root.name != "pilot-data" or "_qa" not in root.parts:
        raise ProtocolError("pilot_data_outside_qa")
    return plan


@contextmanager
def isolated_config(data_dir):
    from ..config import HubConfig

    parent = checked_path(Path(data_dir).parent, directory=True)
    env_names = ("TEMP", "TMP", "TMPDIR")
    prior = {key: os.environ.get(key) for key in env_names}
    prior_tempdir = tempfile.tempdir
    for key in env_names:
        os.environ[key] = str(parent.parent)
    tempfile.tempdir = str(parent.parent)
    try:
        cfg = HubConfig.load(env={
            "HOARD_HUB_DATA_DIR": str(data_dir),
            "HOARD_HUB_PORT": str(PORT),
            "HOARD_HUB_FAUSTUS_DIR": str(Path(data_dir) / "faustus"),
            "HOARD_HUB_ISOLATED_CATALOG": "1",
            "HOARD_HUB_JOBS": "0",
            "HOARD_HUB_TOKEN_FILE": str(Path(data_dir) / "mcp-token"),
        })
        if cfg.url != URL or not cfg.isolated or not cfg.isolated_catalog or cfg.roots or cfg.icon_dirs:
            raise ProtocolError("isolated_hub_policy_mismatch")
        yield cfg
    finally:
        tempfile.tempdir = prior_tempdir
        for key, value in prior.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class _NoPilotRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(url_path, token=None, *, post=False, payload=None, timeout=3):
    if not url_path.startswith("/api/") or "?" in url_path:
        raise ProtocolError("invalid_pilot_route")
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    data = b"" if post else None
    if payload is not None:
        if not post:
            raise ProtocolError("invalid_pilot_request")
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    call = Request(URL + url_path, headers=headers, method="POST" if post else "GET", data=data)
    try:
        with build_opener(ProxyHandler({}), _NoPilotRedirect()).open(call, timeout=timeout) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        with exc:
            return exc.code, {}


def pilot_server(hub, observed, installation_id=None, *, native_relay=False):
    from .. import server, ui_session
    from .pilot_grant_bridge import GrantRelay
    from .pilot_grants import PilotGrants
    from .protocol import decode

    if not hub.config.isolated or not hub.config.isolated_catalog or hub.config.url != URL:
        raise ProtocolError("pilot_requires_isolated_hub")
    grants = PilotGrants(Path(hub.config.data_dir) / "worker-pilot-grants.sqlite3") if installation_id else None
    prefix = f"/api/worker-pilot/grants/{installation_id}/"
    relay = GrantRelay(hub.config.data_dir, installation_id, observed["sid"], grants) if native_relay else None

    class Handler(server._HubHandler):
        def _pilot_token(self):
            value = self.headers.get("Authorization", "")
            return value.removeprefix("Bearer ") if value.startswith("Bearer ") else ""

        def _pilot_admin(self):
            return self.headers.get("Host") == f"127.0.0.1:{PORT}" and compare_digest(
                self._pilot_token().encode(), hub.token.encode())

        def _serve_grant(self, *, post):
            if grants is None or not self.path.startswith(prefix):
                return False
            step = self.path[len(prefix):]
            if step == "check" and not post:
                local = self.headers.get("Host") == f"127.0.0.1:{PORT}"
                allowed = local and (self._pilot_admin() or grants.permits(installation_id, self._pilot_token()))
                self._json({"ok": allowed}, 200 if allowed else 401)
            elif not self._pilot_admin():
                self._json({"ok": False}, 401)
            elif step == "status" and not post:
                self._json(grants.status(installation_id))
            elif step == "issue" and post:
                try:
                    payload = grants.issue(installation_id)
                except ProtocolError:
                    self._json({"ok": False}, 409)
                else:
                    self._json(payload, 201, headers={"Cache-Control": "no-store"})
            elif step == "revoke" and post:
                self._json(grants.revoke(installation_id))
            elif relay is not None and ((step in {"deliver", "discard-signing", "console-canary", "acl-canary", "provider-canary"} and post)
                                        or (step in {"binding", "service-identity", "delegated-check"} and not post)):
                try:
                    if post:
                        self.connection.settimeout(3)
                        size = int(self.headers.get("Content-Length", "0"))
                        if not 0 < size <= 1024:
                            raise ProtocolError("invalid_pilot_grant_body")
                        fields = decode(self.rfile.read(size))
                        if step == "deliver":
                            data = relay.deliver(fields)
                        elif fields == {"installation": installation_id}:
                            data = (relay.discard_signing() if step == "discard-signing"
                                    else relay.canary(step.replace("-", "_")))
                        else:
                            raise ProtocolError("invalid_pilot_grant_body")
                    elif step == "binding":
                        data = relay.binding()
                    elif step == "delegated-check":
                        data = relay.delegated_check()
                    else:
                        data = relay.service_identity()
                except (OSError, ValueError, KeyError):
                    self._json({"ok": False}, 409)
                else:
                    self._json(data, headers={"Cache-Control": "no-store"})
            else:
                self._json({"ok": False}, 404)
            return True
        def do_GET(self):
            if self._serve_grant(post=False):
                return
            if self.path != "/api/worker-pilot/identity":
                return super().do_GET()
            if not self._pilot_admin():
                return self._json({"ok": False}, 401)
            return self._json(observed)

        def do_POST(self):
            if self._serve_grant(post=True):
                return
            if self.path != "/api/worker-pilot/shutdown":
                return super().do_POST()
            if not self._pilot_admin():
                return self._json({"ok": False}, 401)
            self._json({"ok": True})
            Thread(target=self.server.shutdown, daemon=True).start()

    Handler.hub = hub
    Handler.ui_sessions = ui_session.BrowserSessions(hub.config.data_dir, URL)
    return server._HubServer(("127.0.0.1", PORT), Handler, hub)


def isolated_hub(plan, ready):
    from ..core import Hub
    from .windows_launch import identity

    require_closed()
    found = identity()
    if found["user_sid"] != plan["hub_sid"]:
        raise ProtocolError("wrong_pilot_hub_account")
    root = Path(plan["hub_data_dir"])
    if root.exists():
        checked_path(root, directory=True)
        if any(root.iterdir()):
            raise ProtocolError("pilot_hub_needs_fresh_data")
    observed = {"sid": found["user_sid"], "pid": found["pid"], "created_filetime": found["created_filetime"],
                "url": URL, "data_dir": str(root)}
    native_relay = "native" in plan and plan.get("fixture") is not True
    with isolated_config(root) as config:
        hub = Hub(config, gpu_fn=lambda: [])
        try:
            if native_relay:
                from .pilot_grant_bridge import initialise_signer

                initialise_signer(root, plan["installation_id"], found["user_sid"])
            with pilot_server(hub, observed, plan["installation_id"], native_relay=native_relay) as server:
                receipt(plan, "isolated-hub", observed, ready)
                server.serve_forever(poll_interval=0.2)
        finally:
            hub.close()


_SYNTHETIC_RUNNER = r'''
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys

user = ctypes.WinDLL("user32", use_last_error=True)
kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.GetConsoleWindow.restype = wintypes.HWND
user.GetThreadDesktop.argtypes = [wintypes.DWORD]
user.GetThreadDesktop.restype = wintypes.HANDLE
user.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
desktop = ctypes.create_unicode_buffer(256)
if (kernel.GetConsoleWindow()
        or not user.GetUserObjectInformationW(user.GetThreadDesktop(kernel.GetCurrentThreadId()),
                                              2, desktop, ctypes.sizeof(desktop), None)
        or not desktop.value.startswith("HoardAgora-")):
    raise SystemExit("synthetic_worker_requires_private_desktop")
args = sys.argv[1:]
workspace = Path(args[args.index("--cd") + 1])
if workspace != Path.cwd():
    raise SystemExit("synthetic_worker_wrong_workspace")
report = {"workspace": str(workspace), "desktop": desktop.value, "console": False, "pid": os.getpid()}
Path(args[args.index("--output-last-message") + 1]).write_text(json.dumps(report), encoding="utf-8")
print(json.dumps(report))
'''


def _exercise_worker_tool(hub, bridge, workspace, own_desktop):
    from time import monotonic, sleep
    from ..agora_console import AgoraConsoleFacet
    from ..tools import call as call_tool

    console = AgoraConsoleFacet(hub)
    # The isolated Hub skips process facets. Use only the console tool with its fixture provider and transport.
    hub.facets.append(console)
    console._worker_service = lambda: bridge
    console._provider_data = lambda force=False: {"codex": {"catalog": [
        {"id": "synthetic", "efforts": ["low"], "default_effort": "low"}]}}
    agora = console._agora()
    actor = "fixture-agent"
    task = agora.task_add({"agent": actor, "title": "Synthetic service test"})["task"]
    slot = bridge.spec["worktrees"]["fixture"]
    slot.update(agora_task_id=task["id"], agora_space=console.space_id)
    reply = call_tool(hub, "hub_agora_console_worker", {
        "action": "start", "leader_id": "codex", "model": "synthetic", "effort": "low",
        "task": "Report fixture desktop and workspace.", "task_id": task["id"], "actor": actor,
    }, agent=actor)
    if reply.get("ok") is not True:
        raise ProtocolError("ordinary_fixture_tool_rejected: " + str(reply.get("error", reply.get("code", ""))))
    worker_id = reply["worker"]["id"]
    deadline = monotonic() + 15
    while monotonic() < deadline:
        with console._db_lock, console._db() as db:
            row = db.execute("SELECT process_exit_code,log_path FROM workers WHERE id=?", (worker_id,)).fetchone()
        if row["process_exit_code"] is not None:
            break
        sleep(0.1)
    else:
        raise TimeoutError("ordinary_fixture_worker_receipt_timed_out")
    if row["process_exit_code"] != 0:
        raise ProtocolError("ordinary_fixture_worker_failed")
    output = Path(row["log_path"]).with_name(worker_id + ".result.txt")
    evidence = load_policy(output)
    if (Path(evidence["workspace"]) != workspace or evidence["desktop"] == own_desktop
            or not evidence["desktop"].startswith("HoardAgora-") or evidence["console"] is not False):
        raise ProtocolError("ordinary_fixture_worker_evidence_invalid")
    return {"worker_id": worker_id, "task_id": task["id"], "worker_exit": 0,
            "worker_desktop": evidence["desktop"], "workspace": str(workspace), "agent_tool": "hub_agora_console_worker"}


def _exercise_grant(installation_id, token):
    prefix = f"/api/worker-pilot/grants/{installation_id}"
    status, issued = request(prefix + "/issue", token, post=True)
    if status != 201 or issued.get("scope") != "worker-pilot:check":
        raise ProtocolError("ordinary_fixture_grant_issue_failed")
    delegated = issued["token"]
    before, _ = request(prefix + "/check", delegated)
    status, revoked = request(prefix + "/revoke", token, post=True)
    after, _ = request(prefix + "/check", delegated)
    control, _ = request(prefix + "/check", token)
    if (status != 200 or revoked.get("state") != "revoked"
            or (before, after, control) != (200, 401, 200)):
        raise ProtocolError("ordinary_fixture_grant_revocation_failed")
    return {"before": before, "revoked": after, "control": control}


def ordinary_fixture(plan, target):
    """Real signed pipe, hidden worker and passive isolated Hub, without SCM."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from ..core import Hub
    from . import pipe_windows
    from .adapter import HubWorkerService
    from .host import service
    from .protocol import call
    from .windows_launch import identity

    require_closed()
    if plan.get("fixture") is not True:
        raise ProtocolError("fixture_requires_explicit_ordinary_plan")
    parent = identity()
    if (parent["user_sid"] != plan["hub_sid"] or not parent["desktop"].startswith("HoardAgora-")
            or parent["has_console_window"]):
        raise ProtocolError("ordinary_fixture_requires_own_private_desktop")
    root = Path(plan["hub_data_dir"])
    root.mkdir(exist_ok=False)
    unit = root / "fixture"
    unit.mkdir()
    directories = {key: unit / key for key in ("control", "inbox", "workspace", "output")}
    for subdir in directories.values():
        subdir.mkdir()
    interpreter = str(checked_path(plan["python"], directory=False))
    if Path(interpreter).name.casefold() != "python.exe":
        raise ProtocolError("fixture_requires_native_python")
    runner = unit / "synthetic_runner.py"
    runner.write_text(_SYNTHETIC_RUNNER, encoding="utf-8")
    key = Ed25519PrivateKey.generate()
    public = unit / "public.key"
    public.write_bytes(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
    sid = parent["user_sid"]
    policy = {
        "fixture": True, "pipe": r"\\.\pipe\HoardAgoraWorkerProbe-" + uuid4().hex,
        "service_sid": sid, "hub_sid": sid, "public_key": str(public),
        "control": str(directories["control"]), "inbox": str(directories["inbox"]),
        "providers": {"codex": {"executable": interpreter, "prefix": ["-I", "-B", str(runner)], "environment": CLOSED}},
        "worktrees": {"fixture": {"job_id": "fixture", "job_sid": sid, "providers": ["codex"],
                                   "path": str(directories["workspace"]), "output": str(directories["output"])}},
    }
    config_path = unit / "service.json"
    write_json(config_path, policy)
    stopping = Event()

    class FixtureClient:
        def request(self, operation, arguments, *, request_id=None):
            with pipe_windows.client(policy["pipe"], parent["pid"], fixture=True) as channel:
                result = call(channel, key, operation, arguments, request_id=request_id)
                channel.send(b".")
                return result

    with isolated_config(unit / "hub") as config:
        hub = Hub(config, gpu_fn=lambda: [])
        try:
            with (pilot_server(hub, {"fixture": True}, plan["installation_id"]) as server,
                  service(config_path, fixture=True) as (_, serve)):
                server_thread = Thread(target=server.serve_forever)
                worker_thread = Thread(target=serve, args=(stopping,))
                server_thread.start()
                worker_thread.start()
                try:
                    health, _ = request("/api/health")
                    if health != 200:
                        raise ProtocolError("ordinary_fixture_hub_unavailable")
                    bridge = HubWorkerService(policy, FixtureClient())
                    run = _exercise_worker_tool(hub, bridge, directories["workspace"], parent["desktop"])
                    stopping.set()
                    worker_thread.join()
                    delegation = _exercise_grant(plan["installation_id"], hub.token)
                    receipt(plan, "fixture", {**run, "hub_health": health, "signed_pipe": True, "delegation": delegation,
                                              "fixture_desktop": parent["desktop"], "scm_exercised": False}, target)
                finally:
                    stopping.set()
                    worker_thread.join()
                    server.shutdown()
                    server_thread.join()
        finally:
            hub.close()


def private_fixture(plan, plan_path, result_path, *, source_entry=None):
    """Start the controller inside a private desktop before starting the test Hub."""
    from time import monotonic, sleep

    from .windows_launch import identity, launch

    if plan.get("fixture") is not True:
        raise ProtocolError("private_fixture_requires_ordinary_plan")
    if source_entry is None and not getattr(sys, "frozen", False):
        raise ProtocolError("private_fixture_requires_frozen_controller")
    result_path = Path(result_path)
    parent = checked_path(result_path.parent, directory=True)
    if "_qa" not in parent.parts:
        raise ProtocolError("fixture_evidence_outside_qa")
    command = [sys.executable]
    if source_entry is not None:
        command.extend(["-I", "-B", str(checked_path(source_entry, directory=False))])
    command.extend(["fixture", "--plan", str(plan_path), "--receipt", str(result_path)])
    with (parent / (result_path.stem + ".fixture.log")).open("xb") as log:
        environment = {**CLOSED, "FAUSTUS_DIR": str(parent / "faustus")}
        worker = launch(command, cwd=parent, env=environment, log=log, job_sid=None,
                        policy={"service_sid": identity()["user_sid"]}, fixture=True)
    try:
        deadline = monotonic() + 45
        while (code := worker.poll()) is None:
            if monotonic() >= deadline:
                raise TimeoutError("private_worker_service_fixture_timeout")
            sleep(0.1)
        if code != 0:
            raise ProtocolError("private_worker_service_fixture_failed")
    finally:
        try:
            worker.terminate()
        finally:
            worker.close()


def main(argv=None):
    options = argparse.ArgumentParser(description="Hoard worker pilot controller")
    commands = options.add_subparsers(dest="mode", required=True)
    for name in ("isolated-hub", "fixture", "fixture-private", "acceptance"):
        action = commands.add_parser(name)
        action.add_argument("--plan", type=Path, required=True)
        action.add_argument("--ready-receipt" if name == "isolated-hub" else "--receipt", type=Path, required=True)
        if name == "acceptance":
            action.add_argument("phase")
            action.add_argument("--timeout-seconds", type=int, required=True)
            action.add_argument("--prior-drain", type=Path)
    scm = commands.add_parser("service")
    scm.add_argument("--config", type=Path, required=True)
    signer = commands.add_parser("signer-check")
    signer.add_argument("--root", type=Path, required=True)
    signer.add_argument("--installation-id", required=True)
    signer.add_argument("--hub-sid", required=True)
    console = commands.add_parser("console-check")
    console.add_argument("--service-sid", required=True)
    console.add_argument("--child", action="store_true")
    for name in ("acl-worker", "provider-worker"):
        worker = commands.add_parser(name)
        worker.add_argument("--service-sid", required=True)
        worker.add_argument("--job-sid", required=True)
        worker.add_argument("--runtime-sid", required=True)
        if name == "acl-worker":
            worker.add_argument("--descendant", action="store_true")
        else:
            worker.add_argument("--account", required=True)
    watcher = commands.add_parser("watch")
    watcher.add_argument("--handoff", type=Path, required=True)
    watcher.add_argument("--installation-id", required=True)
    settings = options.parse_args(argv)
    if settings.mode == "service":
        from .host import run_scm

        os.environ.update(CLOSED)
        run_scm(settings.config)
        return
    require_closed()
    if settings.mode == "console-check":
        from .console_check import console_child_report, console_parent_report

        verify = console_child_report if settings.child else console_parent_report
        verify(settings.service_sid)
        return
    if settings.mode in ("acl-worker", "provider-worker"):
        if settings.mode == "acl-worker":
            from .acl_check import acl_worker

            acl_worker(settings.service_sid, settings.job_sid, settings.runtime_sid, settings.descendant)
        else:
            from .provider_check import provider_worker

            provider_worker(settings.service_sid, settings.job_sid, settings.runtime_sid, settings.account)
        return
    if settings.mode == "signer-check":
        from .signer_check import report_from_child

        report_from_child(settings.root, settings.installation_id, settings.hub_sid)
        return
    if settings.mode == "watch":
        from .windows_watch import watch_default

        path = checked_path(settings.handoff, directory=True)
        if path.name != "watch-handoff" or "_qa" not in path.parts:
            raise ProtocolError("watcher_handoff_outside_qa")
        watch_default(path, settings.installation_id)
    else:
        plan = read_plan(settings.plan)
        if settings.mode == "isolated-hub":
            isolated_hub(plan, settings.ready_receipt)
        elif settings.mode == "fixture":
            ordinary_fixture(plan, settings.receipt)
        elif settings.mode == "fixture-private":
            private_fixture(plan, settings.plan, settings.receipt)
        else:
            from .acceptance import run

            run(plan, settings.phase, settings.receipt, settings.timeout_seconds, settings.prior_drain)
