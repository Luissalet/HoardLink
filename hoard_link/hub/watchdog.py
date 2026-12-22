"""Bring the Hub back when it falls (Windows Task Scheduler), from ``python -m hoard_link.hub``:

    --install-watchdog [--port N] [--data-dir DIR] [--roots ...]
    --uninstall-watchdog
    --watchdog-status

The keep-alive list looks after the apps; nothing looked after the Hub itself. The task runs ``pythonw -m
hoard_link.hub.watchdog`` at logon and every :data:`EVERY_MIN` minutes: it asks the Hub for its health and, when
nothing listens on its port, starts it headless the way the login autostart does. ``pythonw`` has no console, so no
window ever appears, and installing again only replaces the same task.

What it never does:

* stop anything: a Hub that holds its port and does not answer (a long operation, a saturated PC) is written down
  in the state file and left alone;
* start a second Hub: one start per fall, and the next look waits :data:`STARTING_S` for it;
* undo the person: a Hub stopped by closing its own window stays stopped until the next logon or manual start
  (:func:`mark_closed`).

A Hub that falls three times in a row right after an update goes back to the version of the photo (:mod:`rollback`), if
there is one and the new version had never worked: nobody else could do it, because the Hub does it for the other apps.

State in ``<data>/watchdog.json`` (last look, last starts), one line per start in ``<data>/logs/watchdog.log``.
"""

from __future__ import annotations

import argparse
import getpass
import itertools
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Optional
from xml.sax.saxutils import escape

from . import DEFAULT_PORT, SERVICE, autostart, procs
from .._process import run_hidden
from ..atomic import read_json, write_json_atomic
from ..net import can_listen
from .config import REPO_DIR, HubConfig

TASK_NAME = "Hoard Hub Watchdog"
EVERY_MIN = 2
HEALTH_TIMEOUT_S = 8.0
STARTING_S = 120.0
WAIT_UP_S = 60.0
STATE_FILE = "watchdog.json"
CLOSED_FILE = "hub-closed.json"
KEEP_STARTS = 20
BAD_STARTS = 3
UNSUPPORTED = "the watchdog is only automated on Windows; elsewhere use a systemd user unit with Restart=always"


def _is_windows() -> bool:
    return sys.platform.startswith("win")


def task_name(port: int = DEFAULT_PORT) -> str:
    return TASK_NAME if port == DEFAULT_PORT else f"{TASK_NAME} {port}"


# -- the look ------------------------------------------------------------------------------------------------------------
def _answers(url: str) -> bool:
    status, body = procs.fetch_json(url.rstrip("/") + "/api/health", timeout=HEALTH_TIMEOUT_S)
    return status is not None and isinstance(body, dict) and body.get("service") == SERVICE


def _listening(port: int) -> bool:
    """Whether some process holds the port. A refused connection is not enough to say no: Windows also refuses when
    the listen queue of a saturated Hub is full, so the port itself is asked."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=3.0):
            return True
    except OSError:
        return not can_listen(port)


def mark_closed(data_dir: str) -> None:
    """The person closed the Hub's own window: it must not come back by itself in this Windows session."""
    write_json_atomic(os.path.join(data_dir, CLOSED_FILE), {"ts": time.time()})


def clear_closed(data_dir: str) -> None:
    try:
        os.remove(os.path.join(data_dir, CLOSED_FILE))
    except OSError:
        pass


def _boot_time() -> float:
    ps = procs._psutil()
    try:
        return float(ps.boot_time()) if ps is not None else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def closed_by_person(data_dir: str) -> bool:
    raw = read_json(os.path.join(data_dir, CLOSED_FILE))
    ts = raw.get("ts") if isinstance(raw, dict) else None
    return isinstance(ts, (int, float)) and ts > _boot_time()


def _cut_half_way() -> bool:
    """Whether what closed the Hub was a change of its version whose program is gone: starting it puts it right."""
    try:
        from . import rollback, rollback_apps

        photo = rollback.Photo.here()
        return photo is not None and any(j["phase"] in rollback.LIVE and not rollback_apps.still_at_it(j.get("by")) for j in photo.jobs("hub"))
    except Exception:  # noqa: BLE001 - then the person closed it
        return False


def _spawn(extra: list[str]) -> int:
    process = procs.spawn_detached([autostart.pythonw(), *autostart.hub_args(extra=extra)], cwd=str(REPO_DIR),
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   **procs._detached_kwargs(service=True))
    return process.pid


def check(cfg: HubConfig, extra: Optional[list[str]] = None, *, answers: Callable[[str], bool] = _answers,
          listening: Callable[[int], bool] = _listening, spawn: Callable[[list[str]], int] = _spawn,
          clock: Callable[[], float] = time.time, wait_s: float = WAIT_UP_S) -> dict[str, Any]:
    """One look. ``state``: ``up`` | ``busy`` (holds its port, no answer) | ``closed`` | ``starting`` | ``started`` |
    ``failed``."""
    path = os.path.join(cfg.data_dir, STATE_FILE)
    raw = read_json(path)
    state: dict[str, Any] = raw if isinstance(raw, dict) else {}
    starts = [row for row in state.get("starts") or [] if isinstance(row, dict)]
    now = clock()

    def result(name: str, **more: Any) -> dict[str, Any]:
        since = state.get("since") if state.get("state") == name else now
        out = {"state": name, "since": since or now, "checked": clock(), "starts": starts[-KEEP_STARTS:], **more}
        write_json_atomic(path, out)
        return {"ok": name != "failed", **out}

    if answers(cfg.url):
        return result("up")
    if listening(cfg.port):
        return result("busy")
    if closed_by_person(cfg.data_dir) and not _cut_half_way():
        return result("closed")
    last = float((starts[-1] if starts else {}).get("ts") or 0)
    if state.get("state") not in ("up", "started") and 0 <= now - last < STARTING_S:
        return result("starting")          # that start has not been seen to work yet
    row: dict[str, Any] = {"ts": now}
    try:
        row["pid"] = spawn(list(extra or []))
    except (OSError, ValueError) as exc:
        row["error"] = str(exc)[:300]
    starts.append(row)
    _log(cfg, f"hub down on port {cfg.port}: " + (f"started pid {row['pid']}" if "pid" in row else row["error"]))
    if "error" in row:
        return result("failed", error=row["error"])
    result("starting")
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if answers(cfg.url):
            row["up_s"] = round(clock() - now, 1)
            return result("started")
        time.sleep(0.5)
    if sum(1 for _ in itertools.takewhile(lambda r: "up_s" not in r, reversed(starts))) >= BAD_STARTS and back_to_yesterday(cfg):
        starts.clear()
        return result("yesterday")
    return result("failed", error=f"the Hub did not answer within {wait_s:.0f} s")


def back_to_yesterday(cfg: HubConfig) -> bool:
    """Hand the Hub over to the program the photo carries. False when there is no photo, the version is the same, or this
    one already worked: then it is not the update's fault."""
    try:
        from . import rollback, rollback_apps

        photo = rollback.Photo.here()
        rec = photo.app("hub") if photo is not None else None
        if rec is None or rec.get("state") not in ("whole", "partial") or photo.standing("hub") or not rec.get("code"):
            return False
        now = rollback_apps.head_of(rec["sheet"]["folder"]) or {}
        if any(j["what"] == "back" and j["why"] == "auto" and ((j.get("code") or {}).get("from") or now).get("commit") == now.get("commit") for j in photo.jobs("hub")):
            return False                    # tried once with this version: it did not help, or the person undid it
        worked = ((read_json(os.path.join(cfg.data_dir, "yesterday.json")) or {}).get("worked") or {}).get("hub")
        if now.get("commit") == rec["code"]["commit"] or worked and time.time() - worked["since"] > 600:
            return False
        why = rollback.cause(rollback_apps.tail(os.path.join(cfg.logs_dir, "hub.log")))
        python = os.path.join(os.path.dirname(sys.executable), "python.exe") if _is_windows() else sys.executable
        procs.spawn_detached([python if os.path.isfile(python) else sys.executable, str(photo.root / "run.py"), "back", "hub", "--why", "auto",
                              "--leave", "up", "--reason", why or "it did not start", "--json"], cwd=str(photo.root), stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **procs._detached_kwargs())
        _log(cfg, f"three starts in a row failed: back to the version of the photo in {photo.root}")
        return True
    except Exception as exc:  # noqa: BLE001 - the watch goes on
        _log(cfg, f"could not go back to the version of the photo: {type(exc).__name__}: {exc}")
        return False


def _log(cfg: HubConfig, line: str) -> None:
    try:
        os.makedirs(cfg.logs_dir, exist_ok=True)
        with open(os.path.join(cfg.logs_dir, "watchdog.log"), "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
    except OSError:
        pass


# -- the scheduled task --------------------------------------------------------------------------------------------------
def render_task(python: str, arguments: str, repo_dir: str, user: str) -> str:
    """The task as Task Scheduler imports it: at logon and every few minutes, hidden, at normal priority (the default
    of a task is below normal, and the Hub it starts would keep it), never two at once."""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Starts the Hoard Hub again when it is not running (python -m hoard_link.hub --uninstall-watchdog removes it).</Description></RegistrationInfo>
  <Triggers>
    <LogonTrigger><Enabled>true</Enabled><UserId>{escape(user)}</UserId><Delay>PT30S</Delay></LogonTrigger>
    <TimeTrigger><Enabled>true</Enabled><StartBoundary>2026-01-01T00:00:00</StartBoundary><Repetition><Interval>PT{EVERY_MIN}M</Interval><StopAtDurationEnd>false</StopAtDurationEnd></Repetition></TimeTrigger>
  </Triggers>
  <Principals><Principal id="Author"><UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>false</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>true</Hidden>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>5</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(python)}</Command><Arguments>{escape(arguments)}</Arguments><WorkingDirectory>{escape(repo_dir)}</WorkingDirectory></Exec></Actions>
</Task>
"""


def _schtasks(*args: str) -> tuple[int, str]:
    res = run_hidden(["schtasks", *args], capture_output=True, timeout=30)
    text = (res.stdout or b"") + (res.stderr or b"")
    return res.returncode, text.decode("mbcs" if _is_windows() else "utf-8", "replace").strip()


def _user() -> str:
    domain, name = os.environ.get("USERDOMAIN"), os.environ.get("USERNAME") or getpass.getuser()
    return f"{domain}\\{name}" if domain else name


def install(port: int = DEFAULT_PORT, extra: Optional[list[str]] = None, *,
            run: Callable[..., tuple[int, str]] = _schtasks) -> dict[str, Any]:
    """Create the task, or replace it when it is there."""
    if not _is_windows():
        return {"ok": False, "supported": False, "error": UNSUPPORTED}
    python = autostart.pythonw()
    arguments = subprocess.list2cmdline(["-m", "hoard_link.hub.watchdog", *(extra or [])])
    folder = tempfile.mkdtemp(prefix="hoard-watchdog-")
    path = os.path.join(folder, "task.xml")
    try:
        with open(path, "w", encoding="utf-16") as fh:
            fh.write(render_task(python, arguments, str(REPO_DIR), _user()))
        code, text = run("/Create", "/TN", task_name(port), "/XML", path, "/F")
    except (OSError, subprocess.SubprocessError) as exc:
        code, text = 1, str(exc)
    finally:
        for step in (lambda: os.remove(path), lambda: os.rmdir(folder)):
            try:
                step()
            except OSError:
                pass
    if code:
        return {"ok": False, "supported": True, "error": text[:400] or f"schtasks exited with {code}"}
    return {"ok": True, "supported": True, "installed": True, "task": task_name(port), "every_min": EVERY_MIN,
            "command": f"{python} {arguments}"}


def uninstall(port: int = DEFAULT_PORT, *, run: Callable[..., tuple[int, str]] = _schtasks) -> dict[str, Any]:
    if not _is_windows():
        return {"ok": True, "supported": False, "removed": False, "detail": UNSUPPORTED}
    if not status(port, run=run)["installed"]:
        return {"ok": True, "supported": True, "removed": False, "detail": "not installed"}
    code, text = run("/Delete", "/TN", task_name(port), "/F")
    return ({"ok": True, "supported": True, "removed": True, "task": task_name(port)} if not code
            else {"ok": False, "supported": True, "error": text[:400]})


def status(port: int = DEFAULT_PORT, data_dir: Optional[str] = None, *,
           run: Callable[..., tuple[int, str]] = _schtasks) -> dict[str, Any]:
    """Whether the task is there, and what it saw last."""
    out: dict[str, Any] = {"ok": True, "supported": _is_windows(), "installed": False, "enabled": False, "task": task_name(port),
                           "every_min": EVERY_MIN}
    if _is_windows():
        try:
            code, text = run("/Query", "/TN", task_name(port), "/XML")
            out["installed"] = code == 0
            # The person can leave the task there and switched off; its triggers have an «Enabled» of their own.
            settings = re.search(r"<Settings>(.*?)</Settings>", text, re.DOTALL)
            out["enabled"] = code == 0 and not (settings and re.search(r"<Enabled>\s*false", settings[1], re.IGNORECASE))
        except (OSError, subprocess.SubprocessError) as exc:
            out["error"] = str(exc)[:200]
    else:
        out["detail"] = UNSUPPORTED
    if data_dir:
        last = read_json(os.path.join(data_dir, STATE_FILE))
        out["last"] = last if isinstance(last, dict) else None
    return out


def describe(res: dict[str, Any]) -> str:
    if not res.get("ok"):
        return "watchdog: " + str(res.get("error"))
    if "removed" in res:
        return f"watchdog: removed {res['task']}" if res["removed"] else f"watchdog: {res.get('detail')}"
    if not res.get("installed"):
        return "watchdog: " + str(res.get("detail") or "not installed")
    last = res.get("last") or {}
    seen = f", last look: {last.get('state')}" if last else ""
    if res.get("enabled") is False:
        return f"watchdog: '{res['task']}' is there but switched off{seen}"
    return f"watchdog: '{res['task']}' looks at the Hub every {res['every_min']} min{seen}"


def extra_args(port: Optional[int], data_dir: Optional[str], roots: Optional[str]) -> list[str]:
    """The options a Hub of its own needs to come back as it was."""
    return ((["--port", str(port)] if port else []) + (["--data-dir", os.path.abspath(data_dir)] if data_dir else [])
            + (["--roots", roots] if roots else []))


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="hoard-hub-watchdog", description="Start the Hub again when it is down.")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--roots", default=None)
    args = parser.parse_args(argv)
    env = dict(os.environ)
    for key, value in (("HOARD_HUB_PORT", args.port), ("HOARD_HUB_DATA_DIR", args.data_dir), ("HOARD_HUB_ROOTS", args.roots)):
        if value:
            env[key] = str(value)
    res = check(HubConfig.load(env=env), extra_args(args.port, args.data_dir, args.roots))
    if sys.stdout is not None:
        print(f"watchdog: {res['state']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
