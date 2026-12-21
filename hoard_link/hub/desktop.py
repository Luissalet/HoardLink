"""Desktop windows for web apps, without packaging anything.

Every app in the family is a local web server with a UI. Its "desktop
version" is that UI in a window of its own — no tabs, no address bar, its
own taskbar entry and icon — which any installed Chromium (Edge, Chrome,
Chromium, Brave) provides with ``--app=<url>``. The hub gives each app its
own ``--user-data-dir`` under ``<data>/profiles/<id>``: that is what makes
the window a separate process the hub can find again later (by that
directory in the command line) and close, instead of a tab handed to
whatever browser was already open. The first launch of a profile is a
little slower; afterwards the profile remembers the window size.

When the Hoard Window shell is installed (``<repo>/shell``, one
``npm install`` there), windows open in it instead: an Electron window
with an integrated 36 px title bar in the app's own colours and the native
caption buttons drawn over it — the same chrome Writer's Hoard has. The
shell is found by ``find_shell``; the hub's ``window_engine`` setting
(``auto`` | ``shell`` | ``chromium``) picks between the two routes. Both
carry the same ``--user-data-dir=<data>/profiles/<id>`` flag, so finding
and closing windows works the same way for either.

``pywebview`` is used for the hub's own window when it is installed
(``pip install hoard-link[desktop]``); the app windows always use the
Chromium ``--app`` route, because a pywebview window has to live on the
main thread of the process that created it, which the hub cannot offer to
every app at once.
"""

from __future__ import annotations

import base64
import functools
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Optional

from .._process import popen_hidden
from ..net import open_in_browser as open_browser_tab
from .procs import _psutil, forget_process_rows, parent_pid, proc_info, recent_process_rows, terminate_tree

_WINDOWS_CANDIDATES = {
    "edge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
    "chrome": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Google\Chrome\Application\chrome.exe"),
    ],
    "brave": [r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"],
    "chromium": [],
}
_UNIX_CANDIDATES = {
    "edge": ["microsoft-edge", "microsoft-edge-stable"],
    "chrome": ["google-chrome", "google-chrome-stable"],
    "chromium": ["chromium", "chromium-browser"],
    "brave": ["brave-browser", "brave"],
}
_MAC_CANDIDATES = {
    "edge": ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"],
    "chrome": ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"],
    "chromium": ["/Applications/Chromium.app/Contents/MacOS/Chromium"],
    "brave": ["/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"],
}
_ORDER = ("edge", "chrome", "chromium", "brave")
_BROWSER_NAMES = ("msedge", "chrome", "chromium", "brave", "electron")

#: The Hoard Window shell: ``<repo>/shell`` next to the ``hoard_link`` package.
SHELL_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "shell")


def find_shell(shell_dir: Optional[str] = None) -> Optional[tuple[str, str]]:
    """``(electron_exe, shell_dir)`` when the Hoard Window shell is
    installed, else None. ``HOARD_WINDOW_SHELL`` overrides the folder."""
    folder = shell_dir or os.environ.get("HOARD_WINDOW_SHELL") or SHELL_DIR
    if not os.path.isfile(os.path.join(folder, "main.cjs")):
        return None
    dist = os.path.join(folder, "node_modules", "electron", "dist")
    if sys.platform.startswith("win"):
        exe = os.path.join(dist, "electron.exe")
    elif sys.platform == "darwin":
        exe = os.path.join(dist, "Electron.app", "Contents", "MacOS", "Electron")
    else:
        exe = os.path.join(dist, "electron")
    return (exe, folder) if os.path.isfile(exe) else None


def window_engine(preference: str = "auto") -> str:
    """Which route ``open_window`` takes: ``shell`` or ``chromium``."""
    pref = (preference or "auto").strip().lower()
    if pref == "chromium":
        return "chromium"
    return "shell" if find_shell() else "chromium"


def find_browser(preference: str = "auto") -> Optional[str]:
    """Path to a Chromium-based browser executable, or None. ``preference``
    is ``auto``, one of edge/chrome/chromium/brave, or an explicit path."""
    pref = (preference or "auto").strip()
    if pref not in ("auto", *_ORDER):
        return pref if os.path.isfile(pref) or shutil.which(pref) else None
    names = [pref] if pref != "auto" else list(_ORDER)
    if sys.platform.startswith("win"):
        table = _WINDOWS_CANDIDATES
    elif sys.platform == "darwin":
        table = _MAC_CANDIDATES
    else:
        table = _UNIX_CANDIDATES
    for name in names:
        for candidate in table.get(name, []):
            if candidate and os.path.isfile(candidate):
                return candidate
            found = shutil.which(candidate) if candidate and os.sep not in candidate else None
            if found:
                return found
    return None


def profile_dir(profiles_root: str, app_id: str) -> str:
    return os.path.join(os.path.abspath(profiles_root), app_id)


def open_window(
    url: str, app_id: str, profiles_root: str, *, browser: str = "auto", size: tuple[int, int] = (1280, 860),
    engine: str = "auto", name: str = "", icon: Optional[str] = None, browser_url: Optional[Callable[[], str]] = None,
) -> dict[str, Any]:
    """Open ``url`` as a desktop window with its own profile: the Hoard
    Window shell when installed (``engine`` auto/shell), else a Chromium
    ``--app`` window. Falls back to the default browser (a tab) when
    neither exists."""
    if window_engine(engine) == "shell":
        res = _open_shell_window(url, app_id, profiles_root, size=size, name=name, icon=icon)
        if res.get("ok"):
            return res
    if browser_url is not None:
        url = browser_url()
    exe = find_browser(browser)
    if exe is None:
        opened = open_browser_tab(url)
        return {"ok": bool(opened), "mode": "browser-tab", "detail": "no Chromium-based browser found; opened a tab instead"}
    profile = profile_dir(profiles_root, app_id)
    _prepare_profile(profile)
    cmd = [
        exe, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
        "--disable-sync", "--disable-features=" + ",".join(_DISABLED_FEATURES), f"--window-size={size[0]},{size[1]}",
    ]
    kwargs: dict[str, Any] = {}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    try:
        proc = popen_hidden(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"could not open the window: {exc}"}
    _forget_window_owner(proc.pid)
    return {"ok": True, "mode": "app-window", "pid": proc.pid, "browser": exe, "profile": profile}


HUB_WINDOW_ID = "_hub"


def relaunch_command(app_id: str, python: Optional[str] = None) -> str:
    """The command a pinned taskbar button of this window runs (Windows):
    ``relaunch.py`` under the console-less interpreter, so the pin brings
    back the Hub or the app and not a bare window shell."""
    from . import autostart

    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "relaunch.py")
    line = f'"{autostart.pythonw(python)}" "{script}"'
    if app_id and app_id != HUB_WINDOW_ID:
        line += f' --app "{app_id}"'
    return line


def _open_shell_window(url: str, app_id: str, profiles_root: str, *, size: tuple[int, int], name: str,
                       icon: Optional[str]) -> dict[str, Any]:
    found = find_shell()
    if found is None:
        return {"ok": False, "error": "Hoard Window shell not installed"}
    exe, folder = found
    profile = profile_dir(profiles_root, app_id)
    os.makedirs(profile, exist_ok=True)
    cmd = [exe, folder, f"--hoard-url={url}", f"--hoard-id={app_id}", f"--hoard-name={name or app_id}",
           f"--hoard-size={size[0]}x{size[1]}", f"--user-data-dir={profile}"]
    if icon and os.path.isfile(icon) and icon.lower().endswith((".png", ".ico", ".jpg", ".jpeg")):
        cmd.append(f"--hoard-icon={icon}")
    kwargs: dict[str, Any] = {}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        # Quotes do not survive a command line inside a command line: the shell decodes this.
        cmd.append("--hoard-relaunch=" + base64.urlsafe_b64encode(relaunch_command(app_id).encode("utf-8")).decode("ascii"))
    else:
        kwargs["start_new_session"] = True
    env = dict(os.environ)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    try:
        proc = popen_hidden(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env=env, **kwargs)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"could not open the window: {exc}"}
    return {"ok": True, "mode": "app-window", "engine": "shell", "pid": proc.pid, "browser": exe, "profile": profile}


#: Chromium/Edge features that only get in the way of an app window: the
#: welcome page, the "sign in to sync" sheet, translate bubbles, sidebars.
_DISABLED_FEATURES = (
    "Translate", "TranslateUI", "msEdgeWelcomePage", "msHubApps", "msImplicitSignin", "msEdgeSyncPromo",
    "msSidebar", "msHubSidebar", "msEdgeShoppingUI", "msEdgeMouseGestureDefaultEnabled",
)

_PROFILE_PREFS = {
    "translate": {"enabled": False},
    "translate_blocked_languages": ["es", "en"],
    "browser": {"has_seen_welcome_page": True, "show_hub_apps_tower": False, "show_home_button": False},
    "sync_promo": {"user_skipped": True, "show_on_first_run_allowed": False},
    "intl": {"accept_languages": "es,en"},
}


def _prepare_profile(profile: str) -> None:
    """Create the profile with a Preferences file that already says no to
    the first-run nuisances (translate bubble, sync sheet, welcome page).
    Only on first use: once Chromium owns the file it is left alone."""
    default = os.path.join(profile, "Default")
    prefs = os.path.join(default, "Preferences")
    if os.path.exists(prefs):
        return
    try:
        os.makedirs(default, exist_ok=True)
        with open(prefs, "w", encoding="utf-8") as fh:
            json.dump(_PROFILE_PREFS, fh)
        with open(os.path.join(profile, "First Run"), "w", encoding="utf-8") as fh:
            fh.write("")
    except OSError:
        pass


#: Which app's window each process is (``None`` = not one of ours). A process never changes its name or its command
#: line, and reading them from every browser process on each poll took most of a core on a busy PC, so the answer is
#: kept per process and read again after a while (a process id can be given to another program).
_WINDOW_OWNER_TTL_S = 600.0
_window_owner: dict[tuple[str, int], tuple[float, Optional[str]]] = {}
_window_owner_lock = threading.Lock()


def _forget_window_owner(pid: int) -> None:
    """``pid`` has just been given to a window of ours: drop what was known of an earlier process with that id."""
    forget_process_rows()
    with _window_owner_lock:
        for key in [key for key in _window_owner if key[1] == pid]:
            del _window_owner[key]


def _browser_name(name: Optional[str]) -> bool:
    return any(b in (name or "").lower() for b in _BROWSER_NAMES)


def _name_of(process: Any) -> str:
    try:
        return process.name()
    except Exception:  # noqa: BLE001 - it ended while the list was being read
        return ""


def _browsers(ps: Any) -> dict[int, Callable[[], Any]]:
    """Every browser process of the machine, by id, opened only when something is asked of it."""
    rows = recent_process_rows()
    if rows is None:
        return {p.pid: (lambda p=p: p) for p in ps.process_iter() if _browser_name(_name_of(p))}
    return {pid: functools.lru_cache(1)(lambda pid=pid: ps.Process(pid)) for pid, (_parent, name) in rows.items()
            if _browser_name(name)}


def _browser_child(p: Any, browsers: dict[int, Callable[[], Any]]) -> bool:
    """A renderer or helper: its parent is an older browser process. A window of ours is the root of its tree."""
    parent = browsers.get(parent_pid(p) or 0)
    return parent is not None and parent().create_time() <= p.create_time()


def _window_app(p: Any, needle: str, browsers: dict[int, Callable[[], Any]]) -> Optional[str]:
    """The app whose profile folder ``p`` was started with, or None."""
    # Command lines are expensive to read (very much so on Windows): only browsers can carry our profile flag, and a
    # browser has dozens of helpers, so look at the roots alone.
    if _browser_child(p, browsers):
        return None
    for arg in p.cmdline() or []:
        a = str(arg).lower()
        if a.startswith("--user-data-dir=") and a[len("--user-data-dir="):].startswith(needle):
            return a[len("--user-data-dir=") + len(needle):].split("\\")[0].split("/")[0]
    return None


def list_windows(profiles_root: str) -> dict[str, list[dict[str, Any]]]:
    """``{app_id: [process, ...]}`` for every Chromium process whose command
    line carries one of the hub's profile folders. Only the root of each
    browser tree is listed (renderers share the flag)."""
    ps = _psutil()
    out: dict[str, list[dict[str, Any]]] = {}
    if ps is None:
        return out
    root = os.path.abspath(profiles_root).lower().rstrip("\\/")
    needle = root + ("\\" if sys.platform.startswith("win") else "/")
    found: list[tuple[str, Any]] = []
    with _window_owner_lock:      # one sweep at a time: a second caller finds the answers already there
        now, known = time.monotonic(), {}
        browsers = _browsers(ps)
        for pid, process in browsers.items():
            key = (needle, pid)
            hit = _window_owner.get(key)
            try:
                if hit is None or now >= hit[0]:
                    # Spread out, so the whole table is never read again in one go.
                    hit = (now + _WINDOW_OWNER_TTL_S * (0.5 + (pid // 4 % 64) / 128), _window_app(process(), needle, browsers))
                if hit[1] is not None:
                    if not process().is_running():
                        continue
                    found.append((hit[1], process()))
            except Exception:  # noqa: BLE001 - gone, or not ours to read
                hit = (now + _WINDOW_OWNER_TTL_S / 10, None)
            known[key] = hit
        for key in [key for key in _window_owner if key[0] == needle and key not in known]:
            del _window_owner[key]
        _window_owner.update(known)
    pids = {p.pid for _, p in found}
    for app_id, p in found:
        try:
            if parent_pid(p) in pids:
                continue  # a renderer/gpu child of a window we already list
        except Exception:  # noqa: BLE001
            pass
        out.setdefault(app_id, []).append(proc_info(p.pid).to_dict())
    return out


def close_windows(app_id: str, profiles_root: str) -> dict[str, Any]:
    wins = list_windows(profiles_root).get(app_id, [])
    if not wins:
        return {"ok": True, "closed": [], "detail": "no window open"}
    closed: list[int] = []
    errors: list[str] = []
    for w in wins:
        res = terminate_tree(int(w["pid"]), grace_s=3.0, created_at=w.get("created_at"))
        if res.get("ok"):
            closed.append(int(w["pid"]))
        else:
            errors.append(str(res.get("error")))
    return {"ok": not errors, "closed": closed, "errors": errors}


def open_in_browser(url: str) -> dict[str, Any]:
    try:
        return {"ok": open_browser_tab(url), "mode": "browser-tab"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def open_folder(path: str) -> dict[str, Any]:
    if not os.path.isdir(path):
        return {"ok": False, "error": "folder not found"}
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            popen_hidden(["open", path])
        else:
            popen_hidden(["xdg-open", path])
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def hub_window_native_available() -> bool:
    try:
        import webview  # type: ignore # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False
