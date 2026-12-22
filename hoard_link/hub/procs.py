"""What is running, and starting or stopping it.

Three questions per app, answered separately so a card can show exactly
what is known:

* **health** — ``GET <url><health.path>`` answered, and did it say the
  ``service`` the manifest expects? ``healthy`` when it did, ``foreign``
  when something else answers on that port (the hub will never stop that
  process: it is not the app), ``down`` when nothing answers.
* **process** — which pid listens on the port (psutil, or ``netstat`` /
  ``ss`` when psutil is missing), with name, memory, uptime and command
  line when psutil is there.
* **actions** — ``start`` spawns the manifest's launch hint detached from
  the hub (closing the hub does not close the apps; their output goes to
  ``<data>/logs/<id>.log``) and waits for readiness; ``stop`` terminates
  the listener's process tree, and only when the health check says the
  listener really is that app. Every stop refuses this process and its
  ancestors, whatever the caller says.

Nothing here raises to the caller: results are dicts with ``ok`` and a
human-readable ``error``/``detail``, because the callers are a JSON API
and an MCP tool.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Optional

from .._process import popen_hidden, run_hidden
from .registry import App

#: A look the Hub takes on its own (a health check, a catalogue, an agenda, a search over every app) is not somebody using
#: the app. The app host answers it from what it remembers of a sleeping app when it can, and otherwise loads the app and
#: lets it sleep again right after.
PASSIVE_HEADER = "X-Hoard-Passive"
HEALTH_TIMEOUT_S = 1.5
STOP_GRACE_S = 4.0
NORMAL_PRIORITY_CLASS = getattr(subprocess, "NORMAL_PRIORITY_CLASS", 0x00000020)
BELOW_NORMAL_PRIORITY_CLASS = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
IS_WINDOWS = sys.platform.startswith("win")
log = logging.getLogger(__name__)


def _psutil():
    try:
        import psutil  # type: ignore
        return psutil
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# health
# ---------------------------------------------------------------------------

class _LazyHTTPSHandler(urllib.request.HTTPSHandler):
    """Load Windows certificates only when a request actually uses HTTPS."""

    def __init__(self):
        urllib.request.AbstractHTTPHandler.__init__(self)

    def https_open(self, req):
        return urllib.request.HTTPSHandler().https_open(req)


@dataclass
class Health:
    state: str                       # healthy | foreign | down
    status: Optional[int] = None
    service: Optional[str] = None
    detail: str = ""
    body: Any = None

    @property
    def asleep(self) -> bool:
        """The app host answers for an app that is not loaded: it is available and loads with the first real request."""
        hosted = self.body.get("hosted") if isinstance(self.body, dict) else None
        return self.state == "healthy" and isinstance(hosted, dict) and hosted.get("loaded") is False

    def to_dict(self) -> dict[str, Any]:
        return {"state": self.state, "status": self.status, "service": self.service, "detail": self.detail}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_json(url: str, timeout: float = HEALTH_TIMEOUT_S, *, follow_redirects: bool = True,
               max_bytes: Optional[int] = None) -> tuple[Optional[int], Any]:
    """``(status, json-or-None)``; ``(None, None)`` when nothing answered.
    Ignores proxies: this is loopback, and a system proxy would otherwise
    swallow every probe."""
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "hoard-hub", PASSIVE_HEADER: "1"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _LazyHTTPSHandler(),
                                         *([] if follow_redirects else [_NoRedirect()]))
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read() if max_bytes is None else resp.read(max_bytes + 1)
            status = resp.status
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read() if max_bytes is None else exc.read(max_bytes + 1)
        except Exception:  # noqa: BLE001
            raw = b""
        status = exc.code
    except Exception:  # noqa: BLE001
        return None, None
    if max_bytes is not None and len(raw) > max_bytes:
        return status, None
    try:
        return status, json.loads(raw.decode("utf-8", "replace")) if raw else None
    except ValueError:
        return status, None


def fetch_json_post(url: str, body: Any, timeout: float = 120.0, *,
                    headers: Optional[dict[str, str]] = None,
                    follow_redirects: bool = True) -> tuple[Optional[int], Any]:
    """POST JSON to a loopback URL; same contract as :func:`fetch_json`."""
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "hoard-hub", **(headers or {})})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _LazyHTTPSHandler(),
                                         *([] if follow_redirects else [_NoRedirect()]))
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw, status = resp.read(), resp.status
    except urllib.error.HTTPError as exc:
        raw, status = exc.read(), exc.code
    except Exception:  # noqa: BLE001
        return None, None
    try:
        return status, json.loads(raw.decode("utf-8", "replace")) if raw else None
    except ValueError:
        return status, None


def health(app: App, listeners: Optional[dict[int, int]] = None) -> Health:
    """``listeners`` (from :func:`listening_pids`) short-circuits the HTTP
    probe when nothing listens on the port at all: on Windows a connection
    to a closed loopback port can take the whole timeout to fail."""
    if not app.url:
        return Health("down", detail=app.launch_reason)
    if listeners is not None and app.port is not None and app.port not in listeners:
        return Health("down", detail=f"nothing listens on port {app.port}")
    status, body = fetch_json(app.health_url())
    if status is None:
        return Health("down", detail="no answer on " + app.url)
    service = None
    if isinstance(body, dict):
        service = body.get("service") or body.get("app") or body.get("name")
    if app.expect_service:
        if isinstance(service, str) and service.lower() == app.expect_service.lower():
            return Health("healthy", status, service, "", body)
        if status < 500 and service is None and body is None:
            # Answers, but not with JSON — some other server on the port.
            return Health("foreign", status, None, f"port {app.port} answers but not as {app.expect_service}", body)
        return Health("foreign", status, service if isinstance(service, str) else None,
                      f"port {app.port} answers as {service or 'unknown'}, expected {app.expect_service}", body)
    return Health("healthy" if status < 500 else "down", status, service if isinstance(service, str) else None, "", body)


# ---------------------------------------------------------------------------
# processes
# ---------------------------------------------------------------------------

@dataclass
class ProcInfo:
    pid: int
    name: str = ""
    exe: str = ""
    cmdline: str = ""
    cwd: str = ""
    rss_mb: Optional[float] = None
    created_at: Optional[float] = None
    uptime_s: Optional[int] = None
    children: int = 0
    ports: list[int] = field(default_factory=list)
    protected: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "pid": self.pid, "name": self.name, "exe": self.exe, "cmdline": self.cmdline, "cwd": self.cwd,
            "rss_mb": self.rss_mb, "created_at": self.created_at, "uptime_s": self.uptime_s,
            "children": self.children, "ports": list(self.ports), "protected": self.protected,
        }


_PROTECTED: Optional[set[int]] = None
_PROTECTED_LOCK = threading.Lock()


def _protected_pids() -> set[int]:
    """This process and its ancestors — fixed for our lifetime, so computed
    once (walking parents costs ~0.2s on Windows), under a lock so parallel
    callers do not all pay for it."""
    global _PROTECTED
    if _PROTECTED is not None:
        return _PROTECTED
    with _PROTECTED_LOCK:
        if _PROTECTED is not None:
            return _PROTECTED
        _PROTECTED = _compute_protected()
        return _PROTECTED


def _compute_protected() -> set[int]:
    pids = {os.getpid()}
    ps = _psutil()
    if ps is not None:
        try:
            for parent in ps.Process(os.getpid()).parents():
                pids.add(parent.pid)
        except Exception:  # noqa: BLE001
            pass
    return pids


# Who listens where is asked by the snapshot, the agenda, the keep-alive and the ports at the same moment: they share
# one look at the machine. Each caller gets its own dict.
_LISTENERS_TTL_S = 1.0
_listeners: tuple[float, dict[int, int]] = (-1e9, {})
_listeners_lock = threading.Lock()
_owners: dict[int, int] = {}                   # Linux: socket inode -> pid, which never changes
_unowned: dict[int, int] = {}                  # inode -> how many looks have not found whose it is


def forget_listeners() -> None:
    """After a start or a stop the next question looks at the machine again."""
    global _listeners
    with _listeners_lock:
        _listeners = (-1e9, {})


def listening_pids() -> dict[int, int]:
    """``{port: pid}`` for every TCP listener on this machine. An answer up to a second old serves everybody."""
    global _listeners
    with _listeners_lock:
        if time.monotonic() - _listeners[0] > _LISTENERS_TTL_S:
            _listeners = (time.monotonic(), _look_at_listeners())
        return dict(_listeners[1])


def _linux_listeners() -> Optional[dict[int, int]]:
    """The listeners from ``/proc/net/tcp``; only a socket never seen before makes it look for its owner. psutil reads
    every open file of every process each time, seconds on a machine with thousands of them."""
    found: dict[int, int] = {}
    others: set[int] = set()
    for name in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(name, encoding="ascii") as rows:
                next(rows, None)
                for row in rows:
                    part = row.split()
                    if part[3] == "0A":                 # LISTEN
                        found.setdefault(int(part[1].rsplit(":", 1)[1], 16), int(part[9]))
                        if int(part[7]) != os.getuid():
                            others.add(int(part[9]))
        except (OSError, ValueError, IndexError):
            if name.endswith("tcp"):
                return None
    for gone in (set(_owners) | set(_unowned)) - set(found.values()):
        _owners.pop(gone, None)
        _unowned.pop(gone, None)
    wanted = {inode for inode in found.values() if inode not in _owners}
    if wanted:
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit():
                continue
            try:
                items = list(os.scandir(f"/proc/{entry.name}/fd"))
            except OSError:
                continue
            for item in items:
                try:
                    link = os.readlink(item.path)
                except OSError:                         # closed since: the ones after it still count
                    continue
                if link.startswith("socket:[") and int(link[8:-1]) in wanted:
                    _owners.setdefault(int(link[8:-1]), int(entry.name))
        for inode in wanted - set(_owners):             # of another user, or of a process that was only just starting
            _unowned[inode] = _unowned.get(inode, 0) + 1
            if inode in others or _unowned[inode] >= 5:
                _owners[inode] = 0                      # its owner is not readable, do not look again
    return {port: _owners[inode] for port, inode in found.items() if _owners.get(inode)}


def _look_at_listeners() -> dict[int, int]:
    if sys.platform.startswith("linux") and (known := _linux_listeners()) is not None:
        return known
    ps = _psutil()
    out: dict[int, int] = {}
    if ps is not None:
        try:
            for conn in ps.net_connections(kind="tcp"):
                if conn.status == ps.CONN_LISTEN and conn.laddr and conn.pid:
                    out.setdefault(conn.laddr.port, conn.pid)
            return out
        except Exception:  # noqa: BLE001
            pass
    return _listening_pids_cli()


def _listening_pids_cli() -> dict[int, int]:
    out: dict[int, int] = {}
    try:
        if sys.platform.startswith("win"):
            text = run_hidden(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, timeout=10).stdout
            for line in text.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
                    m = re.search(r":(\d+)$", parts[1])
                    if m:
                        out.setdefault(int(m.group(1)), int(parts[4]))
        else:
            text = run_hidden(["ss", "-ltnp"], capture_output=True, text=True, timeout=10).stdout
            for line in text.splitlines():
                m = re.search(r":(\d+)\s.*pid=(\d+)", line)
                if m:
                    out.setdefault(int(m.group(1)), int(m.group(2)))
    except Exception:  # noqa: BLE001
        pass
    return out


# Static facts of a process (name, exe, command line, cwd) never change for one (pid, start time) and are
# expensive to read on Windows: they are read once. The child count moves slowly and needs the parent of every
# process of the machine, so one table of parents serves every app for a short while.
_STATIC_TTL_S = 600.0
_static_cache: dict[tuple[int, float], tuple[float, dict[str, Any]]] = {}
_static_lock = threading.Lock()
_PARENTS_TTL_S = 10.0
_parents: tuple[float, dict[int, list[int]], dict[int, int]] = (0.0, {}, {})
_parents_lock = threading.Lock()


def process_rows() -> Optional[dict[int, tuple[int, str]]]:
    """``{pid: (parent pid, program)}`` of every process from one system snapshot; None off Windows or when it fails.
    Asking psutil for the name of each one opens every process, seconds of work on a PC with hundreds of them."""
    if not IS_WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    try:
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        api.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        for step in (api.Process32FirstW, api.Process32NextW):
            step.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
        api.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = api.CreateToolhelp32Snapshot(0x2, 0)            # TH32CS_SNAPPROCESS
        if handle in (None, wintypes.HANDLE(-1).value):
            return None
        rows: dict[int, tuple[int, str]] = {}
        try:
            entry = Entry()
            entry.dwSize = ctypes.sizeof(Entry)
            more = api.Process32FirstW(handle, ctypes.byref(entry))
            while more:
                rows[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
                more = api.Process32NextW(handle, ctypes.byref(entry))
        finally:
            api.CloseHandle(handle)
        return rows or None
    except (OSError, AttributeError, ValueError):
        return None


_ROWS_TTL_S = 3.0
_rows: tuple[float, Optional[dict[int, tuple[int, str]]]] = (0.0, None)
_rows_lock = threading.Lock()


def recent_process_rows() -> Optional[dict[int, tuple[int, str]]]:
    """:func:`process_rows`, one snapshot for every caller of the same moment."""
    global _rows
    with _rows_lock:
        if _rows[1] is None or time.monotonic() - _rows[0] > _ROWS_TTL_S:
            _rows = (time.monotonic(), process_rows())
        return _rows[1]


def forget_process_rows() -> None:
    """The next reader takes a new snapshot: a process that must be seen has just been started."""
    global _rows
    with _rows_lock:
        _rows = (0.0, None)


def _children_table(ps: Any) -> Optional[dict[int, list[int]]]:
    """``{parent pid: [child pid, ...]}`` of the machine, a few seconds old at most; None when psutil cannot say."""
    return _process_tree(ps)[1] if getattr(ps, "_ppid_map", None) is not None else None


def parent_pid(process: Any) -> Optional[int]:
    """The parent of a psutil process, from the shared table when it is there (each ``ppid()`` lists every process)."""
    ps = _psutil()
    if ps is not None and getattr(ps, "_ppid_map", None) is not None:
        known = _process_tree(ps)[2].get(process.pid)
        if known is not None:
            return known
    return process.ppid()


def _process_tree(ps: Any) -> tuple[float, dict[int, list[int]], dict[int, int]]:
    global _parents
    with _parents_lock:
        if not _parents[1] or time.monotonic() - _parents[0] > _PARENTS_TTL_S:
            rows = recent_process_rows()
            parent_of = {pid: row[0] for pid, row in rows.items()} if rows else dict(ps._ppid_map())
            table: dict[int, list[int]] = {}
            for child, parent in parent_of.items():
                if child != parent:
                    table.setdefault(parent, []).append(child)
            _parents = (time.monotonic(), table, parent_of)
        return _parents


def _count_descendants(ps: Any, process: Any) -> int:
    table = _children_table(ps)
    if table is None:
        return len(process.children(recursive=True))
    seen, queue = {process.pid}, list(table.get(process.pid, ()))
    while queue:
        pid = queue.pop()
        if pid not in seen:
            seen.add(pid)
            queue.extend(table.get(pid, ()))
    return len(seen) - 1


def proc_info(pid: int, ports: Optional[list[int]] = None) -> ProcInfo:
    info = ProcInfo(pid=pid, ports=list(ports or []), protected=pid in _protected_pids())
    ps = _psutil()
    if ps is None:
        return info
    try:
        p = ps.Process(pid)
        with p.oneshot():
            info.created_at = p.create_time()
            info.uptime_s = int(time.time() - info.created_at)
            info.rss_mb = round(p.memory_info().rss / (1024 * 1024), 1)
            key, now = (pid, info.created_at), time.monotonic()
            with _static_lock:
                hit = _static_cache.get(key)
            if hit is None or now - hit[0] > _STATIC_TTL_S:
                facts: dict[str, Any] = {"name": p.name(), "exe": "", "cmdline": "", "cwd": ""}
                for attr, read in (("exe", p.exe), ("cmdline", lambda: " ".join(p.cmdline())), ("cwd", p.cwd)):
                    try:
                        facts[attr] = read()
                    except Exception:  # noqa: BLE001
                        pass
                with _static_lock:
                    if len(_static_cache) > 512:
                        _static_cache.clear()
                    _static_cache[key] = (now, facts)
            else:
                facts = hit[1]
            info.name, info.exe, info.cmdline, info.cwd = facts["name"], facts["exe"], facts["cmdline"], facts["cwd"]
            info.children = _count_descendants(ps, p)
    except Exception:  # noqa: BLE001
        pass
    return info


def pid_running(pid: int) -> bool:
    """Is ``pid`` a live (non-zombie) process? Unknown counts as running."""
    ps = _psutil()
    if ps is not None:
        try:
            return ps.Process(pid).status() != getattr(ps, "STATUS_ZOMBIE", "zombie")
        except Exception:  # noqa: BLE001  (NoSuchProcess, AccessDenied)
            return ps.pid_exists(pid)
    if sys.platform.startswith("win"):
        return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


#: Set by the app host (``app_host.py``) while it serves. A hosted app's port belongs to the host's front, so its process
#: is found through the front: ``hosted_process(port)`` gives ``(True, pid or None when asleep)``, or None for any other port.
hosted_process: Optional[Any] = None
#: The front's own pid. Stopping it would take every hosted app down, so ``terminate_tree`` refuses.
host_pid: Optional[Any] = None


def find_app_process(app: App, listeners: Optional[dict[int, int]] = None) -> Optional[ProcInfo]:
    port = app.port
    if port is None:
        return None
    hosted = hosted_process(port) if hosted_process is not None else None
    if hosted is not None:
        return proc_info(hosted[1], [port]) if hosted[1] else None
    listeners = listeners if listeners is not None else listening_pids()
    pid = listeners.get(port)
    if not pid:
        return None
    return proc_info(pid, [port])


def terminate_tree(pid: int, grace_s: float = STOP_GRACE_S, *, created_at: Optional[float] = None,
                   exact_identity: bool = False) -> dict[str, Any]:
    """Terminate ``pid`` and its descendants. Refuses protected pids and a
    pid whose creation time no longer matches ``created_at`` (recycled).
    Use ``exact_identity`` with an OS timestamp from an explicit confirmation."""
    if pid in _protected_pids():
        return {"ok": False, "error": "refusing to stop the hub itself or one of its ancestors"}
    if host_pid is not None and pid == host_pid():
        return {"ok": False, "error": "refusing: that process keeps the port of every hosted app; stop the app itself"}
    ps = _psutil()
    if ps is None:
        return {"ok": False, "error": "psutil is not installed: the hub cannot stop processes without it (pip install psutil)"}
    try:
        root = ps.Process(pid)
    except ps.NoSuchProcess:
        return {"ok": True, "stopped": [], "detail": "already gone"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    if created_at is not None:
        try:
            tolerance = 0 if exact_identity else 2.0
            if abs(root.create_time() - created_at) > tolerance:
                return {"ok": False, "error": "pid was recycled since it was listed; refresh and try again"}
        except Exception:  # noqa: BLE001
            if exact_identity:
                return {"ok": False, "error": "could not verify the process start time"}
    family = [root]
    try:
        family += root.children(recursive=True)
    except Exception:  # noqa: BLE001
        pass
    for p in family:
        try:
            p.terminate()
        except Exception:  # noqa: BLE001
            pass
    gone, alive = ps.wait_procs(family, timeout=grace_s)
    for p in alive:
        try:
            p.kill()
        except Exception:  # noqa: BLE001
            pass
    if alive:
        _, remaining = ps.wait_procs(alive, timeout=2.0)
    else:
        remaining = []
    return {"ok": not remaining, "stopped": [p.pid for p in family if p not in remaining],
            "killed": [p.pid for p in alive],
            **({"error": "processes still running after stop", "remaining": [p.pid for p in remaining]} if remaining else {})}


# ---------------------------------------------------------------------------
# start
# ---------------------------------------------------------------------------

def set_tree_priority(pid: int, created_at: Optional[float], priority: int) -> None:
    """Correct the class of a verified Windows process and its existing descendants."""
    if not IS_WINDOWS or created_at is None:
        return

    def correct(process):
        process_pid = None
        try:
            process_pid = process.pid
            if process_pid not in protected and process.is_running() and process.nice() != priority:
                process.nice(priority)
        except Exception as exc:  # noqa: BLE001 - adjustment must not interrupt readoption
            log.warning("Could not correct priority for process %s in tree %d: %s", process_pid, pid, exc)

    try:
        ps = _psutil()
        if ps is None:
            return
        protected = _protected_pids()
        if pid in protected:
            return
        root = ps.Process(pid)
        if root.create_time() != created_at or not root.is_running():
            return
        correct(root)  # New children can inherit the class before the tree is enumerated.
        for child in root.children(recursive=True):
            correct(child)
    except Exception as exc:  # noqa: BLE001 - tree inspection is also best effort
        log.warning("Could not inspect process %d for priority correction: %s", pid, exc)


def _detached_kwargs(*, service: bool = False) -> dict[str, Any]:
    if IS_WINDOWS:
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if service:
            flags |= NORMAL_PRIORITY_CLASS
        return {"creationflags": flags}
    return {"start_new_session": True}


CREATE_BREAKAWAY_FROM_JOB = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
ERROR_ACCESS_DENIED = 5


def spawn_detached(cmd: list[str], **kwargs: Any) -> subprocess.Popen:
    """``Popen`` for an app that must outlive the Hub. On Windows it never gets a console window
    (``CREATE_NO_WINDOW``, never ``CREATE_NEW_CONSOLE`` / ``DETACHED_PROCESS``) and it first tries to leave the Hub's
    job object, so a tool that ends the Hub's job when it restarts the Hub does not take the apps down with it; a job
    that forbids that is answered with access denied, and the app then starts inside it as before."""
    if not IS_WINDOWS:
        return popen_hidden(cmd, **kwargs)
    flags = int(kwargs.pop("creationflags", 0))
    try:
        return popen_hidden(cmd, creationflags=flags | CREATE_BREAKAWAY_FROM_JOB, **kwargs)
    except OSError as exc:
        if getattr(exc, "winerror", None) != ERROR_ACCESS_DENIED:
            raise
    return popen_hidden(cmd, creationflags=flags, **kwargs)


def app_launch_env(
    env: dict[str, Optional[str]], hub_url: str, *, app_id: str,
) -> dict[str, Optional[str]]:
    """Point a child at its Hub without passing on the Hub's credentials."""
    overrides = {"HOARD_HUB_URL": hub_url, "HOARD_HUB_TOKEN_FILE": None, "HOARD_HUB_TOKEN": None}
    if app_id == "writer":
        # The publishing bridge reads its own URL variable before importing routes.
        overrides["WRITER_HUB_URL"] = hub_url
    # A differently cased environment name is the same variable on Windows.
    shared = {key: value for key, value in env.items() if key.upper() not in overrides}
    return {**shared, **overrides}


def start_app(app: App, logs_dir: str, *, wait: bool = True) -> dict[str, Any]:
    """Spawn the manifest's launch hint and (optionally) wait for its
    readiness URL. The child is detached and its output appended to
    ``<logs_dir>/<id>.log``."""
    if not app.launchable or app.launch is None:
        return {"ok": False, "error": app.launch_reason or "not launchable"}
    current = health(app)
    if current.state == "healthy":
        return {"ok": True, "already": True, "detail": "already running", "health": current.to_dict()}
    if current.state == "foreign":
        return {"ok": False, "error": current.detail}
    os.makedirs(logs_dir, exist_ok=True)
    log_path = os.path.join(logs_dir, f"{app.id}.log")
    from .hub_logging import roll_if_large
    roll_if_large(log_path)        # between runs: the process about to start opens a fresh file
    spec = app.launch
    env = dict(os.environ)
    for key, value in spec.env.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    env.setdefault("PYTHONUNBUFFERED", "1")
    cmd = [spec.executable] + list(spec.argv)
    try:
        with open(log_path, "ab") as log:
            log.write(f"\n--- hoard-hub start {time.strftime('%Y-%m-%d %H:%M:%S')}: {' '.join(cmd)}\n".encode("utf-8"))
            log.flush()
            proc = spawn_detached(
                cmd, cwd=spec.cwd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                close_fds=True, **_detached_kwargs(service=app.kind == "app"),
            )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"could not start: {exc}", "log": log_path}
    spawned_created = proc_info(proc.pid).created_at if proc.poll() is None else None
    result: dict[str, Any] = {"ok": True, "pid": proc.pid, "log": log_path, "command": cmd}
    if not wait or not spec.readiness_url:
        return result
    deadline = time.time() + max(1.0, spec.readiness_timeout_s)
    while time.time() < deadline:
        if proc.poll() is not None and app.kind != "window-app":
            result.update(ok=False, error=f"process exited with code {proc.returncode} before becoming ready", exit_code=proc.returncode)
            result["log_tail"] = tail(log_path, 30)
            return result
        status, _ = fetch_json(spec.readiness_url, timeout=1.0)
        if status is not None and status < 500:
            observed = health(app)
            if observed.state == "healthy":
                result["ready"] = True
                result["health"] = observed.to_dict()
                return result
            if observed.state == "foreign":
                # Stop only the child we just spawned, never the listener
                # whose identity failed the readiness check.
                cleanup = (terminate_tree(proc.pid, created_at=spawned_created)
                           if spawned_created is not None else
                           {"ok": False, "error": "spawned child identity unavailable; no process terminated"})
                result.update(ok=False, ready=False, error=observed.detail, cleanup=cleanup,
                              health=observed.to_dict())
                return result
        time.sleep(0.5)
    result.update(ready=False, detail=f"not ready after {spec.readiness_timeout_s:.0f}s (still starting?)")
    result["log_tail"] = tail(log_path, 30)
    return result


def tail(path: str, lines: int = 60, width: int = 400) -> list[str]:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 64 * 1024))
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return []
    return [line[:width] for line in text.splitlines()[-lines:]]
