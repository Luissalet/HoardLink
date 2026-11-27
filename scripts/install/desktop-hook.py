"""QA-only startup hook for the isolated Hub's real Windows Job fixture launcher."""

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import sys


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
        ctypes.cast(startup, ctypes.POINTER(windows_job._StartupEx)).contents.info.desktop = desktop
        return original(exe, command, process, thread, inherit, flags | 0x4000, env, cwd, startup, info)

    windows_job._create_process = start
    receipt = Path(__file__).with_name(f"hub-{os.getpid()}.json")
    receipt.write_text(json.dumps({"pid": os.getpid(), "desktop": desktop}), encoding="utf-8")


try:
    install()
except Exception as error:
    Path(__file__).with_name("desktop-hook.error").write_text(repr(error), encoding="utf-8")
    sys.stderr = None
    os._exit(92)
