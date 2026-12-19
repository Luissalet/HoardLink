"""Native opens against the pilot's two restricted tokens and scoped objects."""

from __future__ import annotations

from contextlib import contextmanager, ExitStack
import json
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4

from ..._process import run_hidden
from .protocol import ProtocolError
from .runtime import checked_path


@contextmanager
def restricted_context(sid, job, runtime):
    import win32api
    import win32security

    from .windows_launch import restricted_token, token_sid

    token = restricted_token(sid, job, runtime)
    try:
        win32security.ImpersonateLoggedOnUser(token)
        try:
            effective = win32security.OpenThreadToken(win32api.GetCurrentThread(), 8, True)
            try:
                limits = {win32security.ConvertSidToStringSid(item) for item, _
                          in win32security.GetTokenInformation(effective, win32security.TokenRestrictedSids)}
                if token_sid(effective) != sid or limits != {job, runtime}:
                    raise ProtocolError("native_acl_probe_wrong_token")
            finally:
                effective.Close()
            yield
        finally:
            try:
                win32security.RevertToSelf()
            except Exception as exc:
                # If reverting fails, close this service process instead of accepting another request as a test job.
                raise RuntimeError("native_acl_probe_cannot_revert_token") from exc
    finally:
        token.Close()


def _opens(get):
    import pywintypes

    try:
        handle = get()
    except pywintypes.error as exc:
        if exc.winerror == 5:
            return False
        raise
    handle.Close()
    return True


def _dir(path, access):
    import win32file

    return _opens(lambda: win32file.CreateFile(str(path), access, 7, None, 3, 0x02000000, None))


def _event(name, sid, job):
    import ctypes as c
    from ctypes import wintypes as w

    from .pipe_windows import SecurityAttributes, api, check
    from .windows_launch import security

    create = api("CreateEventExW", w.HANDLE, c.POINTER(SecurityAttributes), w.LPCWSTR, w.DWORD, w.DWORD)
    sddl = f"D:P(D;;WDWO;;;OW)(A;;GA;;;SY)(A;;0x100002;;;{sid})(A;;0x100002;;;{job})"
    with security(sddl) as attributes:
        return check(create(c.byref(attributes), name, 0, 0x100002))


def pilot_root(policy, identity):
    root = checked_path(policy["control"], directory=True).parent.parent
    sid = policy["service_sid"]
    jobs = policy["pilot_job_sids"]
    if (identity["user_sid"] != sid or type(identity["session"]) is not int or identity["session"] != 0
            or identity["station_visible"] is not False
            or not str(identity.get("station", "")).casefold().startswith("service-") or set(jobs) != {"A", "B"}
            or jobs["A"] == jobs["B"] or root.name != policy["pilot_installation_id"]
            or root.parent.name != "pilot-service" or "_qa" not in root.parts):
        raise ProtocolError("native_acl_probe_requires_pilot_service")
    return root


def _worker_identity(sid, job, runtime):
    from .console_check import _identity
    from .windows_launch import _checked_child

    row = _identity(sid)
    if row["has_console_window"]:
        raise ProtocolError("native_acl_worker_console")
    return {**row, "job_sid": job, "default_dacl": _checked_child(-1, sid, job, runtime)}


def acl_worker(sid, job, runtime, descendant):
    observed = _worker_identity(sid, job, runtime)
    if descendant:
        print(json.dumps(observed), flush=True)
        return
    exe = checked_path(Path(sys.executable).resolve(), directory=False)
    args = [str(exe), "acl-worker", "--service-sid", sid, "--job-sid", job, "--runtime-sid", runtime]
    child = run_hidden([*args, "--descendant"], stdin=subprocess.DEVNULL, capture_output=True,
                           check=True, timeout=12, creationflags=subprocess.CREATE_NO_WINDOW |
                           subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    print(json.dumps({"initial": observed, "descendant": json.loads(child.stdout)}), flush=True)
    # Keep the exact process/token pair available for the service's subsequent opens.
    sleep(60)


def validate_workers(report, pid, sid, job):
    from .windows_launch import worker_aces

    expected_dacl = [list(ace) for ace in worker_aces(sid, job)]
    initial, descendant = report.get("initial"), report.get("descendant")
    if (not all(isinstance(row, dict) and row.get("user_sid") == sid and row.get("job_sid") == job
                and row.get("default_dacl") == expected_dacl and row.get("has_console_window") is False
                and type(row.get("pid")) is int and row["pid"] > 0
                and type(row.get("session")) is int and row["session"] == 0
                and row.get("station_visible") is False and row.get("inside_job") is True
                and str(row.get("desktop", "")).startswith("HoardAgora-")
                and str(row.get("station", "")).casefold().startswith("service-")
                for row in (initial, descendant))
            or initial["pid"] != pid or descendant["pid"] == pid
            or any(initial[key] != descendant[key] for key in ("station", "desktop"))):
        raise ProtocolError("native_acl_worker_receipt_invalid")


def controller(root):
    if getattr(sys, "frozen", False) is not True:
        raise ProtocolError("native_probe_requires_bundled_controller")
    return checked_path(root / "probe-runtime" / "HoardAgoraPilotCtl.exe", directory=False)


def stop_worker(process):
    try:
        process.terminate()
    finally:
        process.close()


def wait_worker_report(process, path, *, deadline, must_exit):
    while monotonic() < deadline:
        code = process.poll()
        if (must_exit and code == 0) or (not must_exit and code is None):
            with path.open("rb") as source:
                line = source.readline(16385)
            if len(line) <= 16384 and line.endswith(b"\n"):
                answer = json.loads(line)
                if isinstance(answer, dict):
                    return answer
            if must_exit or len(line) > 16384:
                break
        elif code is not None:
            break
        sleep(0.05)
    raise ProtocolError("native_worker_receipt_unavailable")


OBJECTS = ("directories", "files", "events", "processes", "tokens")


def object_access(target, process, open_process, open_token, open_event):
    folder, file, event = target
    # A trusted launch handle lets the token access check run independently of the process DACL.
    return (_dir(folder, 1), _dir(file, 1), _opens(lambda: open_event(0x100000, False, event)),
            _opens(lambda: open_process(0x1000, False, process.pid)),
            _opens(lambda: open_token(process.handle, 8)))


def access_receipt(policy, identity):
    import win32api
    import win32event
    import win32security

    from .pipe_windows import close
    from .pilot import CLOSED
    from .windows_launch import launch

    root = pilot_root(policy, identity)
    sid, jobs, runtime = policy["service_sid"], policy["pilot_job_sids"], policy["runtime_sid"]
    exe = controller(root)
    suffix = uuid4().hex
    targets = {}
    admission = checked_path(root / "state" / "control", directory=True)
    outsider = checked_path(root / "config", directory=True)
    with ExitStack() as owned:
        workers = {}
        deadline = monotonic() + 30
        for name in ("A", "B"):
            folder = checked_path(root / "state" / "jobs" / name / "profile", directory=True)
            marker = folder / f"pilot-probe-{suffix}.txt"
            with marker.open("xb") as stream:
                stream.write(b"worker pilot acceptance")
            owned.callback(marker.unlink)
            event_name = f"Local\\HoardAgora-{suffix}-{name}"
            event = _event(event_name, sid, jobs[name])
            owned.callback(close, event)
            targets[name] = (folder, marker, event_name)
            log = admission / f"acl-worker-{suffix}-{name}.jsonl"
            argv = [str(exe), "acl-worker", "--service-sid", sid, "--job-sid", jobs[name], "--runtime-sid", runtime]
            with log.open("xb") as sink:
                owned.callback(log.unlink)
                temporary = checked_path(folder.parent / "temporary", directory=True)
                env = {**CLOSED, "TEMP": str(temporary), "TMP": str(temporary)}
                process = launch(argv, cwd=folder, env=env, log=sink, job_sid=jobs[name], policy=policy, fixture=False)
                owned.callback(stop_worker, process)
            workers[name] = (process, log)

        reports = {}
        for name, (process, log) in workers.items():
            report = wait_worker_report(process, log, deadline=deadline, must_exit=False)
            validate_workers(report, process.pid, sid, jobs[name])
            reports[name] = report

        result = {}
        for name, peer in (("A", "B"), ("B", "A")):
            file = targets[name][1]
            first, second = workers[name][0], workers[peer][0]
            if any(process.poll() is not None for process in (first, second)):
                raise ProtocolError("native_acl_worker_exited_during_opens")
            opens = (win32api.OpenProcess, win32security.OpenProcessToken, win32event.OpenEvent)
            with restricted_context(sid, jobs[name], runtime):
                own = object_access(targets[name], first, *opens)
                foreign = object_access(targets[peer], second, *opens)
                blocked_outside = not _dir(outsider, 1)
                blocked_control = not _dir(admission, 1)
                owner_denied = not _dir(file, 0x40000) and not _dir(file, 0x80000)
            report = reports[name]
            result[name] = {"user_sid": sid, "job_sid": jobs[name], "checked_objects": list(OBJECTS),
                            "own_objects_allowed": all(own), "peer_objects_denied": not any(foreign),
                            "default_dacl_initial": True, "default_dacl_descendant": True,
                            "ungranted_denied": blocked_outside, "admission_denied": blocked_control,
                            "owner_write_denied": owner_denied,
                            "own_access": dict(zip(OBJECTS, own, strict=True)),
                            "peer_access": dict(zip(OBJECTS, foreign, strict=True)),
                            "workers": {role: {key: report[role][key] for key in ("pid", "desktop", "default_dacl")}
                                        for role in ("initial", "descendant")}}
        return {"jobs": result}
