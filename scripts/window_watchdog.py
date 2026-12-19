"""Hide visible windows owned by explicitly scoped Windows process trees."""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import lru_cache
import json
import ntpath
from pathlib import Path
import re
import sys
import tempfile
import threading
import time

import psutil


INTERVAL = 1.5  # Allow enumeration time inside the two-second response budget.
SW_HIDE = 0
WRAPPER = re.compile(r"w-[0-9a-f]{10}\.ps1", re.IGNORECASE)
NW_PYTHON = str(Path(sys.executable).with_name("pythonw.exe"))
NW_SCRIPT = str(Path(__file__).resolve().with_name("lanza-nw.pyw"))


@dataclass(frozen=True)
class Process:
    pid: int
    parent: int
    born: int
    name: str

    @property
    def identity(self):
        return self.pid, self.born


class ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("usage", wintypes.DWORD),
        ("pid", wintypes.DWORD),
        ("heap", ctypes.c_size_t),
        ("module", wintypes.DWORD),
        ("threads", wintypes.DWORD),
        ("parent", wintypes.DWORD),
        ("priority", wintypes.LONG),
        ("flags", wintypes.DWORD),
        ("name", wintypes.WCHAR * 260),
    ]


def process_snapshot():
    # Reading ppid() one PID at a time on Windows rebuilds the process table
    # repeatedly. Enumerate it once, then take the birth time of each identity.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    take = kernel.CreateToolhelp32Snapshot
    take.argtypes = (wintypes.DWORD, wintypes.DWORD)
    take.restype = wintypes.HANDLE
    first = kernel.Process32FirstW
    following = kernel.Process32NextW
    for fn in (first, following):
        fn.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
        fn.restype = wintypes.BOOL
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL

    before = time.time_ns() // 100 + 116444736000000000
    handle = take(2, 0)  # TH32CS_SNAPPROCESS
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    result = {}
    entry = ProcessEntry(size=ctypes.sizeof(ProcessEntry))
    try:
        found = first(handle, ctypes.byref(entry))
        while found:
            if entry.pid:
                born = birth_time(entry.pid)
                # Skip a PID recycled after the snapshot started.
                if born is not None and born <= before:
                    result[entry.pid] = Process(entry.pid, entry.parent, born, entry.name)
            found = following(handle, ctypes.byref(entry))
    finally:
        close(handle)
    return result


@lru_cache(maxsize=1)
def birth_api():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel.OpenProcess
    open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    open_process.restype = wintypes.HANDLE
    times = kernel.GetProcessTimes
    times.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    times.restype = wintypes.BOOL
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    return open_process, times, close


def birth_time(pid):
    open_process, times, close = birth_api()
    handle = open_process(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        clocks = [wintypes.FILETIME() for _ in range(4)]
        if times(handle, *(ctypes.byref(clock) for clock in clocks)):
            return (clocks[0].dwHighDateTime << 32) | clocks[0].dwLowDateTime
    finally:
        close(handle)
    return None


def current(identity):
    pid, born = identity
    return birth_time(pid) == born


def process_command(proc):
    if current(proc.identity):
        try:
            argv = tuple(psutil.Process(proc.pid).cmdline())
            if current(proc.identity):
                return argv
        except psutil.Error:
            pass
    return ()


def ancestry(proc, snapshot):
    seen = set()
    while proc.pid not in seen:
        seen.add(proc.pid)
        yield proc
        parent = snapshot.get(proc.parent)
        # A process can outlive its parent. A younger process at that PID isn't its parent.
        if parent is None or parent.born > proc.born:
            break
        proc = parent


def wrapper_process(proc, argv, directories):
    if proc.name.casefold() == "pythonw.exe":
        # The WMI launcher is outside the Hub tree and starts this exact command.
        return (ntpath.normcase(ntpath.dirname(NW_SCRIPT)) in directories
                and len(argv) >= 4 and bool(argv[2]) and bool(argv[3])
                and ntpath.normcase(argv[0]) == ntpath.normcase(NW_PYTHON)
                and ntpath.normcase(argv[1]) == ntpath.normcase(NW_SCRIPT))

    if proc.name.casefold() != "powershell.exe" or not argv:
        return False
    args = tuple(arg.casefold() for arg in argv[1:])
    template = ("-noprofile", "-noninteractive", "-windowstyle", "hidden", "-executionpolicy", "bypass", "-file")
    if len(args) != len(template) + 1 or args[:-1] != template:
        return False
    script = ntpath.normcase(ntpath.normpath(argv[-1]))
    return ntpath.dirname(script) in directories and WRAPPER.fullmatch(ntpath.basename(script)) is not None


class Scope:
    """Roots are configured identities, approved wrappers, or Agora Codex workers."""

    def __init__(self, root_ids=(), hub_ids=(), launcher_directories=()):
        self.root_ids = frozenset(root_ids)
        self.hub_ids = frozenset(hub_ids)
        self.launcher_directories = frozenset(
            ntpath.normcase(ntpath.normpath(str(path))) for path in launcher_directories
        )
        self.known = {}
        self.wrapper_checks = {}

    def resolve(self, snapshot, command, handoffs=None):
        self.known = {identity: trail for identity, trail in self.known.items()
                      if identity[0] in snapshot and snapshot[identity[0]].identity == identity}
        if handoffs:
            self.known.update(handoffs)
        self.wrapper_checks = {identity: matches for identity, matches in self.wrapper_checks.items()
                               if identity[0] in snapshot and snapshot[identity[0]].identity == identity}
        roots = {}
        chains = {}
        for proc in snapshot.values():
            trail = self.known.get(proc.identity)
            if trail:
                roots[proc.pid] = trail
            elif proc.identity in self.root_ids:
                roots[proc.pid] = (proc,)
            elif self.launcher_directories and proc.name.casefold() in {"powershell.exe", "pythonw.exe"}:
                matches = self.wrapper_checks.get(proc.identity)
                if matches is None:
                    argv = command(proc)
                    matches = wrapper_process(proc, argv, self.launcher_directories)
                    if argv:
                        self.wrapper_checks[proc.identity] = matches
                if matches:
                    roots[proc.pid] = (proc,)
            elif proc.name.casefold() == "codex.exe" and self.hub_ids:
                chain = tuple(ancestry(proc, snapshot))
                chains[proc.pid] = chain
                if any(parent.identity in self.hub_ids for parent in chain[1:]) and tuple(command(proc)[1:2]) == ("exec",):
                    roots[proc.pid] = chain

        owned = {}
        for proc in snapshot.values():
            # Explicitly authorized identities only propagate down live parent links.
            chain = chains.get(proc.pid)
            if chain is None:
                chain = tuple(ancestry(proc, snapshot))
            for index, ancestor in enumerate(chain):
                trail = roots.get(ancestor.pid)
                if trail:
                    owned[proc.identity] = chain[:index] + trail
                    break
        self.known.update(owned)
        return owned


def write_handoff(directory, trail):
    directory.mkdir(parents=True, exist_ok=True)
    pid, born = trail[0].identity
    if not current((pid, born)):
        raise ValueError("The process exited before its handoff could be recorded")
    source = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, suffix=".tmp", mode="w",
                                         encoding="utf-8", delete=False) as temporary:
            source = Path(temporary.name)
            json.dump([asdict(proc) for proc in trail], temporary, ensure_ascii=True)
        source.replace(directory / f"{pid}-{born}.json")
    finally:
        if source is not None:
            source.unlink(missing_ok=True)


def read_handoffs(directory, snapshot):
    if directory is None:
        return {}
    try:
        names = tuple(directory.iterdir())
    except OSError:
        return {}
    result = {}
    for name in names:
        match = re.fullmatch(r"(\d+)-(\d+)\.json", name.name)
        if not match:
            continue
        pid, born = map(int, match.groups())
        proc = snapshot.get(pid)
        if proc is None or proc.born != born:
            continue
        try:
            if name.is_symlink():
                continue
            with name.open(encoding="utf-8") as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                continue
            data = json.loads(raw)
            if not isinstance(data, list) or not data or len(data) > 128:
                continue
            if not all(isinstance(row, dict)
                       and all(type(row.get(k)) is int and row[k] >= 0 for k in ("pid", "parent", "born"))
                       and isinstance(row.get("name"), str) for row in data):
                continue
            trail = tuple(Process(row["pid"], row["parent"], row["born"], row["name"]) for row in data)
            if (trail[0] == proc
                    and len({row.pid for row in trail}) == len(trail)
                    and all(child.parent == parent.pid and child.born >= parent.born
                            for child, parent in zip(trail, trail[1:]))):
                result[proc.identity] = trail
        except (OSError, ValueError):
            continue
    return result


def read_membership(directory, proc):
    try:
        record = directory / f"member-{proc.pid}-{proc.born}.json"
        if record.is_symlink():
            return None
        with record.open(encoding="utf-8") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            return None
        row = json.loads(raw)
        if (not isinstance(row, dict) or type(row.get("pid")) is not int
                or type(row.get("born")) is not int or (row["pid"], row["born"]) != proc.identity):
            return None
        root = row.get("root")
        if not isinstance(root, dict):
            return None
        pid, born, command = root.get("pid"), root.get("born"), root.get("command")
        if (type(pid) is int and 0 < pid != proc.pid and type(born) is int and 0 < born <= proc.born
                and isinstance(command, list) and command and all(isinstance(arg, str) for arg in command)):
            return {"pid": pid, "born": born, "command": safe_command(command)}
    except (OSError, ValueError):
        pass
    return None


def safe_command(argv):
    """Preserve the record shape without keeping arguments, paths or prompts."""
    return ["[redacted]"] if argv else []


class Windows:
    def __init__(self, desktop=None):
        self.desktop = desktop
        self.api = ctypes.WinDLL("user32", use_last_error=True)
        self.callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self.api.EnumWindows.argtypes = (self.callback_type, wintypes.LPARAM)
        self.api.EnumWindows.restype = wintypes.BOOL
        self.api.EnumDesktopWindows.argtypes = (wintypes.HANDLE, self.callback_type, wintypes.LPARAM)
        self.api.EnumDesktopWindows.restype = wintypes.BOOL
        self.api.IsWindowVisible.argtypes = (wintypes.HWND,)
        self.api.IsWindowVisible.restype = wintypes.BOOL
        self.api.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        self.api.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.api.ShowWindowAsync.argtypes = (wintypes.HWND, ctypes.c_int)
        self.api.ShowWindowAsync.restype = wintypes.BOOL

    def visible_pid(self, hwnd):
        if not self.api.IsWindowVisible(hwnd):
            return None
        pid = wintypes.DWORD()
        if self.api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
            return pid.value
        return None

    def visible(self):
        windows = []

        @self.callback_type
        def visit(hwnd, _):
            pid = self.visible_pid(hwnd)
            if pid:
                windows.append((hwnd, pid))
            return True

        if self.desktop is None:
            ok = self.api.EnumWindows(visit, 0)
        else:
            ok = self.api.EnumDesktopWindows(self.desktop, visit, 0)
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        return windows

    def hide(self, hwnd, pid):
        if self.visible_pid(hwnd) != pid:
            return None
        return bool(self.api.ShowWindowAsync(hwnd, SW_HIDE))


def sweep(scope, windows, snapshot, command, identity_is_current, report, *, handoffs=None,
          membership_dir=None):
    commands = {}

    def cached(proc):
        if proc.identity not in commands:
            commands[proc.identity] = command(proc)
        return commands[proc.identity]

    # Persist owned lifetimes before enumerating windows, including hidden children.
    owned = scope.resolve(snapshot, cached, handoffs)
    for hwnd, pid in windows.visible():
        proc = snapshot.get(pid)
        if proc is None:
            continue
        trail = owned.get(proc.identity)
        launcher = None
        if not trail and membership_dir is not None:
            launcher = read_membership(membership_dir, proc)
            if launcher:
                trail = tuple(ancestry(proc, snapshot))
        if not trail or not identity_is_current(proc.identity):
            continue
        result = windows.hide(hwnd, pid)
        if result is None:
            continue
        record = {
            "pid": pid,
            "hwnd": hwnd,
            "ancestors": [{"pid": item.pid, "name": item.name, "born": item.born} for item in trail],
            "hide_requested": result,
        }
        if launcher:
            record["launcher"] = launcher
        report(record)


def append(log, message):
    with log.open("a", encoding="utf-8") as stream:
        stream.write(f"{datetime.now().astimezone().isoformat(timespec='milliseconds')} {message}\n")


def run(scope, windows, log, *, once=False, stop=None, handoff_dir=None, membership_dir=None):
    append(log, "vigia de ventanas propias iniciado")
    stop = stop if stop is not None else threading.Event()
    next_scan = time.monotonic()
    next_heartbeat = next_scan + 600
    while not stop.is_set():
        try:
            snapshot = process_snapshot()
            sweep(scope, windows, snapshot, process_command, current,
                  lambda data: append(log, "VENTANA: " + json.dumps(data, ensure_ascii=True)),
                  handoffs=read_handoffs(handoff_dir, snapshot), membership_dir=membership_dir)
        except OSError as exc:
            append(log, f"ERROR vigia: {exc.__class__.__name__} ({exc.errno})")
            if once:
                raise
        if once:
            return
        now = time.monotonic()
        if now >= next_heartbeat:
            append(log, "vivo")
            next_heartbeat = now + 600
        next_scan = max(now, next_scan + INTERVAL)
        stop.wait(max(0, next_scan - time.monotonic()))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path)
    parser.add_argument("--hub-pid", action="append", default=[], type=int)
    parser.add_argument("--root-pid", action="append", default=[], type=int)
    parser.add_argument("--launcher-directory", action="append", type=Path, default=[])
    parser.add_argument("--handoff-dir", type=Path)
    parser.add_argument("--nw-membership-dir", type=Path)
    parser.add_argument("--handoff-pid", type=int)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        parser.error("Windows is required")
    if not (args.hub_pid or args.root_pid or args.launcher_directory or args.nw_membership_dir or args.handoff_dir):
        parser.error("An explicit worker scope is required")
    snapshot = process_snapshot()

    def identify(pids):
        try:
            return [snapshot[pid].identity for pid in pids]
        except KeyError as exc:
            parser.error(f"configured PID is unavailable: {exc.args[0]}")

    launcher_dirs = args.launcher_directory
    scope = Scope(identify(args.root_pid), identify(args.hub_pid), [path.absolute() for path in launcher_dirs])
    if args.handoff_pid is not None:
        if args.handoff_dir is None:
            parser.error("--handoff-pid requires --handoff-dir")
        proc = snapshot.get(args.handoff_pid)
        trail = scope.resolve(snapshot, process_command).get(proc.identity) if proc else None
        if not trail:
            parser.error("handoff PID is not in an authorized process tree")
        try:
            write_handoff(args.handoff_dir, trail)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        return
    if args.log is None:
        parser.error("--log is required in watch mode")
    # Keep descendants seen in the initial registration snapshot even if a root now exits.
    scope.resolve(snapshot, process_command)
    run(scope, Windows(), args.log, once=args.once, handoff_dir=args.handoff_dir,
        membership_dir=args.nw_membership_dir)


if __name__ == "__main__":
    main()
