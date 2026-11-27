"""QA-only startup hook for the isolated Hub's real Windows Job fixture launcher."""

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re


def install():
    desktop = os.environ["HOARD_INSTALL_TEST_DESKTOP"]
    if not re.fullmatch(r"WinSta0\\HoardInstall-[a-f0-9]+", desktop):
        raise RuntimeError("Expected a private installer desktop")
    from hoard_link.hub import windows_job

    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetConsoleWindow.restype = wintypes.HWND
    user.GetThreadDesktop.argtypes = (wintypes.DWORD,)
    user.GetThreadDesktop.restype = wintypes.HANDLE
    handle = user.GetThreadDesktop(kernel.GetCurrentThreadId())
    name = ctypes.create_unicode_buffer(256)
    user.GetUserObjectInformationW.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p
    )
    if (kernel.GetConsoleWindow() or not user.GetUserObjectInformationW(handle, 2, name, ctypes.sizeof(name), None)
            or name.value != desktop.split("\\")[-1]):
        raise RuntimeError("The test Hub is outside the private desktop or has a console")

    original = windows_job._create_process

    def start(exe, command, process, thread, inherit, flags, env, cwd, startup, info):
        # The Hub still owns both Windows jobs, inherited standard handles and its fixture command.
        parameters = ctypes.cast(startup, ctypes.POINTER(windows_job._StartupEx)).contents
        desktop_buffer = ctypes.create_unicode_buffer(desktop)
        parameters.info.desktop = ctypes.cast(desktop_buffer, wintypes.LPWSTR)
        result = original(exe, command, process, thread, inherit, flags | 0x4000, env, cwd, startup, info)
        if result:
            child = ctypes.cast(info, ctypes.POINTER(windows_job._ProcessInfo)).contents
            receipt = Path(__file__).with_name(f"job-{child.pid}.json")
            receipt.write_text(json.dumps({"pid": child.pid, "desktop": desktop}), encoding="utf-8")
        return result

    windows_job._create_process = start
    if profile := os.environ.get("HOARD_INSTALL_HTTP_FIXTURES"):
        from desktop_http import install as install_http
        install_http(profile)
    receipt = Path(__file__).with_name(f"hub-{os.getpid()}.json")
    receipt.write_text(json.dumps({"pid": os.getpid(), "desktop": desktop}), encoding="utf-8")


try:
    install()
except Exception as error:
    Path(__file__).with_name("desktop-hook.error").write_text(repr(error), encoding="utf-8")
    os._exit(92)
