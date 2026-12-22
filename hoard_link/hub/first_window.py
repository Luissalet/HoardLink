"""The Hub's window before the Hub.

Loading the Hub takes seconds; the window shell takes a fraction of one. When a person starts the Hub, its window opens
first and says that the Hub is on its way (``--hoard-starting``), and shows the page as soon as it answers. This file is
read before the rest, so it uses nothing but the standard library and nothing of the package.

A Hub that starts without a window (at login) brings the shell too, next to the clock, once it is up (``beside``): the key of
the palette, the edge of the screen and the icon belong to it (``outside.py``).

It does nothing when the Hub is asked for something else (no window, a browser, a task), when it is an isolated copy, or
when the shell is not installed: then the window opens as always, once the Hub is up.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import subprocess
import sys
from typing import Any, Optional, Sequence

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
WINDOW_ID = "_hub"
DEFAULT_PORT = 8810
#: What the Hub can be asked for without a window of its own shell.
WITHOUT = ("--no-window", "--browser", "--native", "--install-autostart", "--uninstall-autostart", "--autostart-status",
           "--install-watchdog", "--uninstall-watchdog", "--watchdog-status", "--isolated-unit", "--version", "--help", "-h")

#: The window opened here, for whoever starts the Hub: it does not open another.
process: Optional[subprocess.Popen] = None


def electron_in(folder: str, platform: str = sys.platform) -> Optional[str]:
    """The Electron installed in a shell folder, or None."""
    dist = os.path.join(folder, "node_modules", "electron", "dist")
    exe = os.path.join(dist, "electron.exe") if platform.startswith("win") else (
        os.path.join(dist, "Electron.app", "Contents", "MacOS", "Electron") if platform == "darwin" else os.path.join(dist, "electron"))
    return exe if os.path.isfile(os.path.join(folder, "main.cjs")) and os.path.isfile(exe) else None


def _option(argv: Sequence[str], name: str) -> str:
    for i, arg in enumerate(argv):
        if arg == name and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith(name + "="):
            return arg[len(name) + 1:]
    return ""


def plan(argv: Sequence[str], env: Optional[dict[str, str]] = None, platform: str = sys.platform, repo: str = REPO,
         beside: bool = False) -> Optional[dict[str, Any]]:
    """What to run (``{cmd, url}``), or None when this start has no window of ours. ``beside``: next to the clock, no window open."""
    env = dict(os.environ) if env is None else env
    if any(a.split("=")[0] in WITHOUT and not (beside and a == "--no-window") for a in argv):
        return None
    data = os.path.abspath(_option(argv, "--data-dir") or env.get("HOARD_HUB_DATA_DIR") or os.path.join(repo, "data"))
    try:
        with open(os.path.join(data, "hub.json"), encoding="utf-8-sig") as fh:
            config = json.load(fh)
    except (OSError, ValueError):
        config = {}
    config = config if isinstance(config, dict) else {}
    try:
        port = int(_option(argv, "--port") or env.get("HOARD_HUB_PORT") or config.get("port") or DEFAULT_PORT)
    except (TypeError, ValueError):
        return None
    if port != DEFAULT_PORT or os.path.normcase(os.path.realpath(data)) != os.path.normcase(os.path.realpath(os.path.join(repo, "data"))) \
            or env.get("HOARD_HUB_ISOLATED_CATALOG") in ("1", "true", "yes", "on"):
        return None                          # an isolated copy (config.py says when) has no window
    if (env.get("HOARD_HUB_WINDOW_ENGINE") or config.get("window_engine") or "auto") == "chromium":
        return None
    folder = env.get("HOARD_WINDOW_SHELL") or os.path.join(repo, "shell")
    exe = electron_in(folder, platform)
    if exe is None:
        return None
    size = config.get("window_size")
    width, height = size if isinstance(size, list) and len(size) == 2 else (1280, 860)
    url, icon = f"http://127.0.0.1:{port}", os.path.join(repo, "app-icon.png")
    cmd = [exe, folder, f"--hoard-url={url}", f"--hoard-id={WINDOW_ID}", "--hoard-name=Hoard Hub", f"--hoard-size={width}x{height}",
           f"--user-data-dir={os.path.join(data, 'profiles', WINDOW_ID)}", "--hoard-hidden" if beside else "--hoard-starting"]
    if os.path.isfile(icon):
        cmd.append(f"--hoard-icon={icon}")
    if platform.startswith("win"):
        cmd.append("--hoard-relaunch=" + encoded(relaunch_line()))
    return {"cmd": cmd, "url": url}


def relaunch_line(app_id: str = "", python: Optional[str] = None) -> str:
    """The command a pinned taskbar button runs: ``relaunch.py`` under the interpreter without console."""
    exe = python or sys.executable
    quiet = os.path.join(os.path.dirname(exe), "pythonw.exe")
    line = f'"{quiet if os.path.isfile(quiet) else exe}" "{os.path.join(HERE, "relaunch.py")}"'
    return line + (f' --app "{app_id}"' if app_id and app_id != WINDOW_ID else "")


def encoded(line: str) -> str:
    """Quotes do not survive a command line inside a command line: the shell decodes this."""
    return base64.urlsafe_b64encode(line.encode("utf-8")).decode("ascii")


def _processes() -> Any:
    """How the family starts a program (``_process.py``), read by itself: the package around it takes longer than the window."""
    spec = importlib.util.spec_from_file_location("hoard_link_process_alone", os.path.join(REPO, "hoard_link", "_process.py"))
    module = importlib.util.module_from_spec(spec)          # type: ignore[arg-type]
    spec.loader.exec_module(module)                         # type: ignore[union-attr]
    return module


def at_once(argv: Sequence[str], beside: bool = False) -> Optional[subprocess.Popen]:
    """Open the window now if this start has one. Never raises: the Hub opens it later if this fails."""
    global process
    try:
        what = plan(argv, beside=beside)
        if what is None:
            return None
        env = {k: v for k, v in os.environ.items() if k != "ELECTRON_RUN_AS_NODE"}
        flags = {"creationflags": 0x00000200} if sys.platform.startswith("win") else {"start_new_session": True}     # its own group
        process = _processes().popen_hidden(what["cmd"], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)
    except Exception:  # noqa: BLE001
        process = None
    return process
