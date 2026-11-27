"""QA-only startup hook for the isolated Hub's real Windows Job fixture launcher."""

import ctypes
import os
from pathlib import Path
import re
import sys


def install():
    desktop = os.environ["HOARD_INSTALL_TEST_DESKTOP"]
    if not re.fullmatch(r"WinSta0\\HoardInstall-[a-f0-9]+", desktop):
        raise RuntimeError("Expected a private installer desktop")
    from hoard_link.hub import windows_job

    original = windows_job._create_process

    def start(exe, command, process, thread, inherit, flags, env, cwd, startup, info):
        # The Hub still owns both Windows jobs, inherited standard handles and its fixture command.
        ctypes.cast(startup, ctypes.POINTER(windows_job._StartupEx)).contents.info.desktop = desktop
        return original(exe, command, process, thread, inherit, flags | 0x4000, env, cwd, startup, info)

    windows_job._create_process = start


try:
    install()
except Exception as error:
    Path(__file__).with_name("desktop-hook.error").write_text(repr(error), encoding="utf-8")
    sys.stderr = None
    os._exit(92)
