"""A fixed Session 0 canary. It refuses to create a console in any other session."""

from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w
import json
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4

from .protocol import ProtocolError
from .runtime import checked_path


def _identity(expected_sid):
    from .pipe_windows import api, check
    from .windows_launch import console_window, identity

    observed = identity()
    if (type(observed["session"]) is not int or observed["session"] != 0
            or observed["station_visible"] is not False or not observed["station"].casefold().startswith("service-")
            or not observed["desktop"].startswith("HoardAgora-") or observed["user_sid"] != expected_sid):
        raise ProtocolError("native_console_canary_requires_session_zero_private_desktop")
    process_in_job = api("IsProcessInJob", w.BOOL, w.HANDLE, w.HANDLE, c.POINTER(w.BOOL))
    get_console_pids = api("GetConsoleProcessList", w.DWORD, c.POINTER(w.DWORD), w.DWORD)
    inside = w.BOOL()
    check(process_in_job(-1, None, c.byref(inside)))
    if not inside.value:
        raise ProtocolError("native_console_canary_requires_job")
    console_pids = []
    if console_window():
        pids = (w.DWORD * 64)()
        count = get_console_pids(pids, len(pids))
        if not 0 < count <= len(pids):
            raise ProtocolError("native_console_canary_pid_list_unconfirmed")
        console_pids = list(pids[:count])
    return {**observed, "console_pids": console_pids, "inside_job": True}


def console_child_report(sid):
    observed = _identity(sid)
    if observed["pid"] not in observed["console_pids"]:
        raise ProtocolError("native_console_canary_child_not_attached")
    print(json.dumps(observed), flush=True)


def validate_report(parent, child, sid, launched_pid=None):
    if (not isinstance(parent, dict) or not isinstance(child, dict)
            or any(row.get("user_sid") != sid or type(row.get("session")) is not int or row["session"] != 0
                   or row.get("station_visible") is not False or row.get("inside_job") is not True
                   or not str(row.get("desktop", "")).startswith("HoardAgora-") for row in (parent, child))
            or not isinstance(parent.get("station"), str) or not parent["station"].casefold().startswith("service-")
            or parent["station"] != child.get("station") or parent["desktop"] != child["desktop"]
            or type(parent.get("pid")) is not int or parent["pid"] <= 0
            or type(child.get("pid")) is not int or child["pid"] <= 0
            or parent["pid"] == child["pid"] or (launched_pid is not None and parent["pid"] != launched_pid)
            or not isinstance(child.get("console_pids"), list) or child["pid"] not in child["console_pids"]
            or parent["pid"] in child["console_pids"]):
        raise ProtocolError("native_console_canary_invalid")
    return {"parent": parent, "new_console": child, "inside_service_job": True}


def console_parent_report(sid):
    parent = _identity(sid)
    if getattr(sys, "frozen", False) is not True:
        raise ProtocolError("native_console_canary_requires_bundled_controller")
    exe = checked_path(Path(sys.executable).resolve(), directory=False)
    if exe.name != "HoardAgoraPilotCtl.exe":
        raise ProtocolError("native_console_canary_requires_bundled_controller")
    # The validated parent already lives in the service's invisible Session 0 station and a private Job.
    result = subprocess.run(
        [str(exe), "console-check", "--child", "--service-sid", sid], capture_output=True, check=True,
        stdin=subprocess.DEVNULL, timeout=8,
        creationflags=subprocess.CREATE_NEW_CONSOLE | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
    )
    child = json.loads(result.stdout)
    print(json.dumps(validate_report(parent, child, sid)), flush=True)


def invoke(policy, service_identity):
    from .pilot import CLOSED
    from .windows_launch import launch

    root = checked_path(policy["control"], directory=True)
    exe = checked_path(Path(sys.executable).resolve(), directory=False)
    sid = policy["service_sid"]
    if (service_identity["user_sid"] != sid or service_identity["session"] != 0
            or service_identity["station_visible"] is not False or getattr(sys, "frozen", False) is not True
            or exe.name != "HoardAgoraPilotCtl.exe"):
        raise ProtocolError("native_console_canary_requires_service")
    log = root / f"console-check-{uuid4().hex}.json"
    with log.open("xb") as out:
        argv = [str(exe), "console-check", "--service-sid", sid]
        process = launch(argv, cwd=root, env={**CLOSED, "FAUSTUS_DIR": str(root / "faustus")},
                         log=out, job_sid=None, policy=policy, fixture=True)
    try:
        deadline = monotonic() + 12
        while (code := process.poll()) is None:
            if monotonic() >= deadline:
                raise ProtocolError("native_console_canary_timeout")
            sleep(0.05)
        if code != 0:
            raise ProtocolError("native_console_canary_failed")
        try:
            with log.open("r", encoding="utf-8") as stream:
                raw = json.loads(stream.read(16384))
            return validate_report(raw["parent"], raw["new_console"], sid, launched_pid=process.pid)
        except (ValueError, TypeError, KeyError):
            raise ProtocolError("native_console_canary_invalid") from None
    finally:
        try:
            process.terminate()
        finally:
            process.close()
