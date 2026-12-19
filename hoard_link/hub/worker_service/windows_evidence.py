"""Correlate positive SCM Session 0 observations with the signed service response."""

from __future__ import annotations

from .protocol import ProtocolError


def process_identity(pid):
    import ctypes as c
    from ctypes import wintypes as w

    import win32api

    from .windows_launch import check, created_filetime, process_token, session_id, token_privileges, token_sid

    proc = win32api.OpenProcess(0x1000, False, pid)
    try:
        session = w.DWORD()
        check(session_id(pid, c.byref(session)))
        with process_token(int(proc), 8) as token:
            return {"pid": pid, "created_filetime": created_filetime(int(proc)), "session": session.value,
                    "user_sid": token_sid(token), "privileges": token_privileges(token)}
    finally:
        proc.Close()


def process_gone(observed, timeout):
    import pywintypes
    import win32api

    from .windows_launch import created_filetime, wait

    pid, created = observed["pid"], observed["created_filetime"]
    if type(pid) is not int or pid <= 0 or type(created) is not int or created <= 0:
        raise ProtocolError("invalid_pilot_process_identity")
    try:
        proc = win32api.OpenProcess(0x101000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
    except pywintypes.error as exc:
        if exc.winerror == 87:
            return True
        raise
    try:
        if created_filetime(int(proc)) != created:
            return True
        state = wait(int(proc), max(0, min(30000, int(timeout * 1000))))
        if state not in (0, 258):
            raise ProtocolError("cannot_wait_for_pilot_process")
        return state == 0
    finally:
        proc.Close()


def watcher_active(expected, heartbeat):
    from .runtime import load_policy
    from .windows_watch import ticks

    observed = load_policy(heartbeat)
    if not isinstance(expected, dict) or set(expected) != {"pid", "created_filetime"}:
        return False
    completed = observed.get("completed_tick_ms")
    return (all(observed.get(key) == value for key, value in expected.items())
            and type(completed) is int and 0 <= ticks() - completed <= 2000
            and not process_gone(expected, 0))


def ungranted_pipe_access_denied(pid, authorised_sids):
    import win32api

    from .pipe_windows import PIPE, client
    from .windows_launch import process_token, token_sid

    with process_token(win32api.GetCurrentProcess(), 8) as token:
        if token_sid(token) in authorised_sids:
            raise ProtocolError("pilot_requires_distinct_probe_identity")
    try:
        with client(PIPE, pid):
            return False
    except OSError as exc:
        if getattr(exc, "winerror", None) == 5:
            return True
        raise


def pipe_absent():
    import ctypes as c

    from .pipe_windows import PIPE, wait_pipe

    if wait_pipe(PIPE, 1):
        return False
    error = c.get_last_error()
    if error == 2:  # ERROR_FILE_NOT_FOUND
        return True
    if error in (121, 231):  # Existing but busy or timed out.
        return False
    raise c.WinError(error)




def session_zero(actual, signed, service_sid):
    shared = ("pid", "created_filetime", "session", "user_sid", "privileges")
    expected = ["SeChangeNotifyPrivilege", "SeIncreaseQuotaPrivilege"]
    station = signed.get("station")
    if (not all(key in actual and key in signed and actual[key] == signed[key] for key in shared)
            or signed.get("ready") is not True or type(actual["session"]) is not int or actual["session"] != 0
            or type(actual["pid"]) is not int or actual["pid"] <= 0
            or type(actual["created_filetime"]) is not int or actual["created_filetime"] <= 0
            or actual["user_sid"] != service_sid
            or actual["privileges"] != expected or signed.get("station_visible") is not False
            or not isinstance(station, str) or not station.casefold().startswith("service-")):
        raise ProtocolError("native_session_zero_evidence_mismatch")
    return {**actual, "station": station, "station_visible": False, "pipe_pid": signed["pid"],
            "scm_created_filetime": actual["created_filetime"], "pipe_created_filetime": signed["created_filetime"],
            "scm_state": "Running", "hub_signature_accepted": True}
