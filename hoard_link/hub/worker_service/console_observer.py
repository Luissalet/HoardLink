"""Observe the active desktop and console-host start events around the Session 0 canary."""

from __future__ import annotations

from time import monotonic, sleep

from .console_check import validate_report
from .protocol import ProtocolError
from .runtime import checked_path, load_policy
from .windows_evidence import watcher_active

_QUERY = ("SELECT * FROM Win32_ProcessStartTrace WHERE ProcessName='conhost.exe' "
          "OR ProcessName='OpenConsole.exe' OR ProcessName='WindowsTerminal.exe'")


def active_snapshot():
    from .windows_watch import active_console, check, close_desktop, identity, open_desktop, snapshot

    info = identity()
    if info["session"] == 0 or info["session"] != active_console() or info["station"].casefold() != "winsta0":
        raise ProtocolError("console_observer_requires_active_session")
    desktop = check(open_desktop("Default", 0, False, 0x41))
    try:
        return snapshot(desktop)
    finally:
        close_desktop(desktop)


def outside_session_hosts(events):
    import pywintypes

    result = set()
    deadline = monotonic() + 2
    while monotonic() < deadline:
        try:
            event = events.NextEvent(350)
        except pywintypes.com_error as exc:
            codes = [exc.hresult]
            if exc.excepinfo and type(exc.excepinfo[-1]) is int:
                codes.append(exc.excepinfo[-1])
            if any(code & 0xFFFFFFFF == 0x80043001 for code in codes):
                return result
            raise
        if type(event.SessionID) is not int or type(event.ProcessID) is not int:
            raise ProtocolError("console_host_event_identity_invalid")
        if event.SessionID != 0:
            result.add((event.ProcessID, event.SessionID))
    raise ProtocolError("console_host_trace_did_not_drain")


def measure_console(evidence_root, installation, watcher, service_sid, invoke):
    import pythoncom
    import win32com.client

    root = checked_path(evidence_root / "watch-handoff", directory=True)
    heartbeat = root / f"{installation}.watch.json"
    log = checked_path(root / f"{installation}.watch.log", directory=False)
    if not watcher_active(watcher, heartbeat):
        raise ProtocolError("pilot_watcher_unavailable")
    first = log.stat()
    from .windows_watch import ticks

    pythoncom.CoInitialize()
    events = None
    try:
        events = win32com.client.GetObject(r"winmgmts:!\\.\root\cimv2").ExecNotificationQuery(_QUERY)
        visible = active_snapshot()
        raw = invoke()
        result = validate_report(raw["parent"], raw["new_console"], service_sid)
        completed = ticks()
        tick = monotonic() + 2
        while load_policy(heartbeat)["completed_tick_ms"] <= completed:
            if monotonic() >= tick or not watcher_active(watcher, heartbeat):
                raise ProtocolError("pilot_watcher_unavailable")
            sleep(0.05)
        hosts = outside_session_hosts(events)
        new_windows = len(active_snapshot() - visible)
    finally:
        del events
        pythoncom.CoUninitialize()
    observed = log.stat()
    if ((observed.st_ino, observed.st_dev) != (first.st_ino, first.st_dev) or observed.st_size < first.st_size
            or not watcher_active(watcher, heartbeat)):
        raise ProtocolError("pilot_watcher_unavailable")
    with log.open("rb") as stream:
        stream.seek(first.st_size)
        changes = stream.read(65537)
    if len(changes) > 65536:
        raise ProtocolError("pilot_watcher_log_exceeds_bound")
    return {**result, "observer_active": True, "new_default_windows": new_windows,
            "new_watcher_lines": len(changes.splitlines()), "new_console_hosts_outside_session0": len(hosts)}
