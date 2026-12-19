"""Publish a pilot heartbeat from the same process that observes Default."""

from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
from time import monotonic, sleep

from .pipe_windows import api, check
from .windows_launch import USER, created_filetime, identity

CALLBACK = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
open_desktop = api("OpenDesktopW", w.HANDLE, w.LPCWSTR, w.DWORD, w.BOOL, w.DWORD, library=USER)
close_desktop = api("CloseDesktop", w.BOOL, w.HANDLE, library=USER)
enum_windows = api("EnumDesktopWindows", w.BOOL, w.HANDLE, CALLBACK, w.LPARAM, library=USER)
is_visible = api("IsWindowVisible", w.BOOL, w.HWND, library=USER)
owner_pid = api("GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD), library=USER)
active_console = api("WTSGetActiveConsoleSessionId", w.DWORD)
ticks = api("GetTickCount64", c.c_uint64)


def snapshot(desktop):
    windows = set()

    @CALLBACK
    def collect(hwnd, _context):
        if is_visible(hwnd):
            pid = w.DWORD()
            owner_pid(hwnd, c.byref(pid))
            windows.add((int(hwnd), pid.value))
        return True

    check(enum_windows(desktop, collect, 0))
    return windows


def write_json(path, value):
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def watch_default(root, install_id, *, max_seconds=3600):
    if len(install_id) != 32 or any(char not in "0123456789abcdef" for char in install_id):
        raise ValueError("invalid_installation_id")
    observed = identity()
    if observed["session"] == 0 or observed["session"] != active_console() or observed["station"].casefold() != "winsta0":
        raise OSError("watcher_must_be_in_the_active_console_session")
    root = Path(root).resolve(strict=True)
    heartbeat = root / (install_id + ".watch.json")
    events = root / (install_id + ".watch.log")
    stop = root / (install_id + ".watch-stop")
    desktop = check(open_desktop("Default", 0, False, 0x41))
    try:
        before = snapshot(desktop)
        deadline = monotonic() + max_seconds
        with events.open("x", encoding="utf-8") as log:
            while not stop.exists() and monotonic() < deadline:
                visible = snapshot(desktop)
                for hwnd, pid in sorted(visible - before):
                    log.write(f"VENTANA {observed['session']} {pid} {hwnd}\n")
                before = visible
                log.flush()
                os.fsync(log.fileno())
                write_json(heartbeat, {"pid": os.getpid(), "created_filetime": created_filetime(-1),
                                       "completed_tick_ms": ticks()})
                sleep(0.25)
    finally:
        close_desktop(desktop)
