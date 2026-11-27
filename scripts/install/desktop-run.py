"""Run an installer exercise on an owned Windows desktop without switching to it."""

import argparse
import ctypes as ct
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic
from uuid import uuid4


class Startup(ct.Structure):
    _fields_ = [
        ("cb", wt.DWORD), ("reserved", wt.LPWSTR), ("desktop", wt.LPWSTR),
        ("title", wt.LPWSTR), ("x", wt.DWORD), ("y", wt.DWORD), ("xs", wt.DWORD),
        ("ys", wt.DWORD), ("cx", wt.DWORD), ("cy", wt.DWORD), ("fill", wt.DWORD),
        ("flags", wt.DWORD), ("show", wt.WORD), ("size", wt.WORD), ("buffer", ct.c_void_p),
        ("stdin", wt.HANDLE), ("stdout", wt.HANDLE), ("stderr", wt.HANDLE),
    ]


class Process(ct.Structure):
    _fields_ = [("process", wt.HANDLE), ("thread", wt.HANDLE), ("pid", wt.DWORD), ("tid", wt.DWORD)]


def bind(dll, name, result, *types):
    function = getattr(dll, name)
    function.restype, function.argtypes = result, types
    return function


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--launcher", choices=("direct", "venv"), default="direct")
    parser.add_argument("--base", default="bbabdfe")
    parser.add_argument("--target", default="fb501f8")
    parser.add_argument("--dependencies", type=Path)
    parser.add_argument("--config-change", action="store_true")
    parser.add_argument("--failure-after-patch", action="store_true")
    parser.add_argument("--browse", action="store_true")
    args = parser.parse_args()
    folder = args.evidence.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "desktop.json").exists():
        raise SystemExit("Use a new evidence folder")

    user = ct.WinDLL("user32", use_last_error=True)
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    private = "HoardInstall-" + uuid4().hex[:12]
    desktop_path = "WinSta0\\" + private
    handle = bind(user, "CreateDesktopW", wt.HANDLE, wt.LPCWSTR, wt.LPCWSTR, ct.c_void_p,
                  wt.DWORD, wt.DWORD, ct.c_void_p)(private, None, None, 0, 0x01FF, None)
    if not handle:
        raise ct.WinError(ct.get_last_error())
    close_desktop = bind(user, "CloseDesktop", wt.BOOL, wt.HANDLE)
    close_handle = bind(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)
    current = bind(kernel, "GetCurrentProcess", wt.HANDLE)()
    set_priority = bind(kernel, "SetPriorityClass", wt.BOOL, wt.HANDLE, wt.DWORD)
    if not set_priority(current, 0x4000):
        raise ct.WinError(ct.get_last_error())
    create = bind(kernel, "CreateProcessW", wt.BOOL, wt.LPCWSTR, wt.LPWSTR, ct.c_void_p,
                  ct.c_void_p, wt.BOOL, wt.DWORD, ct.c_void_p, wt.LPCWSTR,
                  ct.POINTER(Startup), ct.POINTER(Process))
    wait = bind(kernel, "WaitForSingleObject", wt.DWORD, wt.HANDLE, wt.DWORD)
    check_exit = bind(kernel, "GetExitCodeProcess", wt.BOOL, wt.HANDLE, ct.POINTER(wt.DWORD))
    callback_type = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    enum = bind(user, "EnumDesktopWindows", wt.BOOL, wt.HANDLE, callback_type, wt.LPARAM)
    visible = bind(user, "IsWindowVisible", wt.BOOL, wt.HWND)
    owner = bind(user, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ct.POINTER(wt.DWORD))
    classname = bind(user, "GetClassNameW", ct.c_int, wt.HWND, wt.LPWSTR, ct.c_int)
    counts = {"desktop": desktop_path, "samples": 0, "visible_windows": [], "console_windows": []}

    @callback_type
    def collect(window, _):
        pid = wt.DWORD()
        owner(window, ct.byref(pid))
        name = ct.create_unicode_buffer(128)
        classname(window, name, len(name))
        info = {"pid": pid.value, "class": name.value}
        if visible(window) and info not in counts["visible_windows"]:
            counts["visible_windows"].append(info)
        if name.value in {"ConsoleWindowClass", "PseudoConsoleWindow", "CASCADIA_HOSTING_WINDOW_CLASS"}:
            if info not in counts["console_windows"]:
                counts["console_windows"].append(info)
        return True

    def sample():
        ct.set_last_error(0)
        if not enum(handle, collect, 0) and ct.get_last_error():
            raise ct.WinError(ct.get_last_error())
        counts["samples"] += 1

    proc = Process()
    try:
        import msvcrt

        with (folder / "exercise.log").open("wb") as log, open(os.devnull, "rb") as empty:
            io = [msvcrt.get_osfhandle(stream.fileno()) for stream in (empty, log)]
            for fd in io:
                os.set_handle_inheritable(fd, True)
            start = Startup(cb=ct.sizeof(Startup), desktop=desktop_path, flags=0x100,
                            stdin=io[0], stdout=io[1], stderr=io[1])
            command = [sys.executable, "-B", "-u", str(Path(__file__).with_name("exercise.py")),
                       str(args.source.resolve()), str(folder), desktop_path, args.launcher,
                       "--base", args.base, "--target", args.target]
            if args.dependencies:
                command.extend(("--dependencies", str(args.dependencies.resolve(strict=True))))
            if args.browse:
                command.append("--browse")
            if args.config_change:
                command.append("--config-change")
            if args.failure_after_patch:
                command.append("--failure-after-patch")
            args_ptr = ct.create_unicode_buffer(subprocess.list2cmdline(command))
            if not create(sys.executable, args_ptr, None, None, True, 0x08004000, None,
                          str(folder), ct.byref(start), ct.byref(proc)):
                raise ct.WinError(ct.get_last_error())
            counts["driver_pid"] = proc.pid
            end = monotonic() + 900
            while True:
                sample()
                status = wait(proc.process, 75)
                if status == 0:
                    break
                if status != 258 or monotonic() > end:
                    raise TimeoutError(f"Exercise did not exit. Verify the owned driver PID {proc.pid}")
            sample()
            code = wt.DWORD()
            if not check_exit(proc.process, ct.byref(code)):
                raise ct.WinError(ct.get_last_error())
            counts["exit"] = code.value
    finally:
        if proc.thread:
            close_handle(proc.thread)
        if proc.process:
            close_handle(proc.process)
        close_desktop(handle)
        (folder / "desktop.json").write_text(json.dumps(counts, indent=2), encoding="utf-8")
    print(json.dumps(counts))
    return int(bool(counts["exit"] or counts["visible_windows"] or counts["console_windows"]))


if __name__ == "__main__":
    raise SystemExit(main())
