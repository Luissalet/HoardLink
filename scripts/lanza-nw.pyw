"""Start a background command without a console and record its process tree."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

CREATE_NO_WINDOW = 0x08000000
BELOW_NORMAL = 0x00004000


def safe_command(argv):
    """Preserve the record shape without keeping arguments, paths or prompts."""
    return ["[redacted]"] if argv else []


def win_api(kernel, name, result, *arguments):
    fn = getattr(kernel, name)
    fn.restype = result
    fn.argtypes = arguments
    return fn


def creation_time(times, process):
    clocks = [wintypes.FILETIME() for _ in range(4)]
    if not times(process, *(ctypes.byref(clock) for clock in clocks)):
        raise ctypes.WinError(ctypes.get_last_error())
    return (clocks[0].dwHighDateTime << 32) | clocks[0].dwLowDateTime


class Membership:
    """Record the process lifetimes Windows associates with our launch."""

    def __init__(self):
        w = wintypes
        handle = w.HANDLE
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        get_current = win_api(kernel, "GetCurrentProcess", handle)
        create = win_api(kernel, "CreateJobObjectW", handle, w.LPVOID, w.LPCWSTR)
        assign = win_api(kernel, "AssignProcessToJobObject", w.BOOL, handle, handle)
        self.close_handle = win_api(kernel, "CloseHandle", w.BOOL, handle)
        self.open_process = win_api(kernel, "OpenProcess", handle, w.DWORD, w.BOOL, w.DWORD)
        self.is_member = win_api(kernel, "IsProcessInJob", w.BOOL, handle, handle, ctypes.POINTER(w.BOOL))
        self.query = win_api(kernel, "QueryInformationJobObject", w.BOOL, handle, w.DWORD, w.LPVOID,
                             w.DWORD, ctypes.POINTER(w.DWORD))
        self.times = win_api(kernel, "GetProcessTimes", w.BOOL, handle, *(ctypes.POINTER(w.FILETIME),) * 4)
        self.directory = Path(os.environ["HOARD_NW_MEMBERSHIP_DIR"])
        self.recorded = set()
        process = get_current()
        self.root = {"pid": os.getpid(), "born": creation_time(self.times, process),
                     "command": safe_command(sys.orig_argv)}
        self.directory.mkdir(parents=True, exist_ok=True)
        self.job = create(None, None)  # Unnamed and without resource or kill-on-close limits.
        if not self.job:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not assign(self.job, process):
                raise ctypes.WinError(ctypes.get_last_error())
            self.write("root", self.root["pid"], self.root["born"], self.root)
        except BaseException:
            self.close()
            raise

    def write(self, kind, pid, born, data):
        staging = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.directory,
                                             suffix=".tmp", delete=False) as stream:
                staging = Path(stream.name)
                json.dump(data, stream, ensure_ascii=True)
            staging.replace(self.directory / f"{kind}-{pid}-{born}.json")
        finally:
            if staging is not None:
                staging.unlink(missing_ok=True)

    def process_ids(self):
        size = 32
        while size <= 16384:
            class Ids(ctypes.Structure):
                _fields_ = (("assigned", wintypes.DWORD), ("count", wintypes.DWORD),
                            ("pids", ctypes.c_size_t * size))
            ids = Ids()
            if self.query(self.job, 3, ctypes.byref(ids), ctypes.sizeof(ids), None):
                return ids.pids[:ids.count]
            failure = ctypes.get_last_error()
            if failure != 234:  # ERROR_MORE_DATA
                raise ctypes.WinError(failure)
            size = max(size * 2, ids.assigned)
        raise OSError("Job membership exceeds the audit limit")

    def capture(self):
        for pid in self.process_ids():
            if pid == self.root["pid"]:
                continue
            process = self.open_process(0x1000, False, pid)
            if not process:
                continue  # It may have exited before its handle was acquired.
            try:
                belongs = wintypes.BOOL()
                if not self.is_member(process, self.job, ctypes.byref(belongs)) or not belongs.value:
                    continue
                born = creation_time(self.times, process)
                if (pid, born) not in self.recorded:
                    self.write("member", pid, born, {"pid": pid, "born": born, "root": self.root})
                    self.recorded.add((pid, born))
            finally:
                self.close_handle(process)

    def close(self):
        self.close_handle(self.job)


def membership_error(out, exc):
    number = getattr(exc, "winerror", None) or exc.errno
    out.write(f"\nLANZADOR REGISTRO ERROR {exc.__class__.__name__} {number}\n".encode())
    out.flush()


def sample_membership(membership, stop, failures):
    while not stop.is_set():
        try:
            membership.capture()
        except OSError as exc:
            if not failures:
                failures.append(exc)
        stop.wait(0.25)


log, exe, args = sys.argv[1], sys.argv[2], sys.argv[3:]
with open(log, "ab") as out:
    membership = None
    try:
        if os.environ.get("HOARD_NW_MEMBERSHIP_DIR"):
            membership = Membership()
    except OSError as exc:
        membership_error(out, exc)
    stop = threading.Event()
    sampler = None
    failures = []
    try:
        proc = subprocess.Popen([exe, *args], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                creationflags=CREATE_NO_WINDOW | BELOW_NORMAL, close_fds=True)
        if membership:
            sampler = threading.Thread(target=sample_membership, args=(membership, stop, failures), daemon=True)
            sampler.start()
        with open(log + ".pid", "w", encoding="ascii") as f:
            json.dump({"pid": proc.pid, "started": time.time()}, f)
        code = proc.wait()
    finally:
        if membership:
            stop.set()
            if sampler is not None:
                sampler.join()
            try:
                # The direct child has exited but other Windows job members can still be alive.
                membership.capture()
            except OSError as exc:
                membership_error(out, exc)
            finally:
                membership.close()
            if failures:
                membership_error(out, failures[0])
    out.write(f"\nLANZADOR EXIT {code}\n".encode())
