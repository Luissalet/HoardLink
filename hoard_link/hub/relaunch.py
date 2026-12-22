"""What a pinned taskbar button runs.

Windows pins a window by the command that reopens it. A Hoard window is
drawn by the shared window shell, so on its own a pin would start a bare
shell with nothing behind it. The shell gives Windows this script
instead: with no arguments it brings the Hub back (a window on the
running Hub, or the Hub itself when it is not up); with ``--app <id>`` it
makes sure the Hub is up and asks it to open that app, which also starts
the app when it is stopped. ``--headless`` starts the Hub without a window
(what the window itself asks for when it finds no Hub), and ``--uri
hoard://…`` opens that address of the family, or does what a button of a
notification says.

Run it as a file (``pythonw relaunch.py``): it works from any folder.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from typing import Optional
from urllib.parse import quote

REPO_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _wait_for_hub(url: str, seconds: float = 40.0) -> bool:
    from hoard_link.hub.__main__ import _already_running

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if _already_running(url):
            return True
        time.sleep(0.5)
    return False


def _start_hub_headless() -> None:
    from hoard_link._process import popen_hidden
    from hoard_link.hub import autostart

    kwargs: dict = {}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    popen_hidden([autostart.pythonw(), *autostart.hub_args()], cwd=REPO_DIR, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)


def _window_first() -> None:
    """The Hub's window at once: ``first_window.py`` is read by itself, without the package around it."""
    import importlib.util

    name = "hoard_link.hub.first_window"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(os.path.abspath(__file__)), "first_window.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules[name] = module                # the Hub finds this same one, and does not open another window
    sys.modules[name].at_once([])


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="hoard-relaunch")
    parser.add_argument("--app", default="", help="open this app's window instead of the Hub's")
    parser.add_argument("--headless", action="store_true", help="start the Hub without a window")
    parser.add_argument("--uri", default="", help="open this hoard:// address, or do what a notification's button says")
    args = parser.parse_args(argv)

    os.chdir(REPO_DIR)
    if REPO_DIR not in sys.path:
        sys.path.insert(0, REPO_DIR)
    if not (args.app or args.headless or args.uri):
        _window_first()
    from hoard_link.hub import procs
    from hoard_link.hub.__main__ import _already_running, main as hub_main
    from hoard_link.hub.config import HubConfig

    if args.headless:
        return hub_main(["--no-window"])
    if not (args.app or args.uri):
        return hub_main([])

    url = HubConfig.load(env=dict(os.environ)).url
    if not _already_running(url):
        _start_hub_headless()
        if not _wait_for_hub(url):
            return 2
    if args.uri:
        from pathlib import Path
        token = Path(HubConfig.load(env=dict(os.environ)).token_file).read_text(encoding="utf-8").strip()
        status, body = procs.fetch_json_post(url.rstrip("/") + "/api/outside/act", {"uri": args.uri}, headers={"Authorization": "Bearer " + token})
    else:
        status, body = procs.fetch_json_post(url.rstrip("/") + f"/api/apps/{quote(args.app, safe='')}/open", {})
    return 0 if status == 200 and isinstance(body, dict) and body.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
