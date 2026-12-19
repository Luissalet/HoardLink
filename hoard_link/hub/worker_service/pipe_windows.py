"""Local, bounded Win32 named pipe transport for worker-service messages."""

from __future__ import annotations

from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
import re

from .protocol import FRAME_LIMIT, ProtocolError

PIPE = r"\\.\pipe\HoardAgoraWorker.v1"
FIXTURE_PIPE = re.compile(r"\\\\\.\\pipe\\HoardAgoraWorkerProbe-[0-9a-f]{32}\Z")
MAX_WAIT_MS = 2500
INVALID_HANDLE = c.c_void_p(-1).value
KERNEL = c.WinDLL("kernel32", use_last_error=True)


class SecurityAttributes(c.Structure):
    _fields_ = [("length", w.DWORD), ("descriptor", c.c_void_p), ("inherit", w.BOOL)]


class Overlapped(c.Structure):
    _fields_ = [("internal", c.c_size_t), ("high", c.c_size_t), ("offset", w.DWORD),
                ("offset_high", w.DWORD), ("event", w.HANDLE)]


def api(name, result, *args, library=KERNEL):
    method = getattr(library, name)
    method.restype, method.argtypes = result, args
    return method


create_pipe = api("CreateNamedPipeW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.DWORD,
                  w.DWORD, c.POINTER(SecurityAttributes))
connect = api("ConnectNamedPipe", w.BOOL, w.HANDLE, c.POINTER(Overlapped))
disconnect = api("DisconnectNamedPipe", w.BOOL, w.HANDLE)
close = api("CloseHandle", w.BOOL, w.HANDLE)
create_event = api("CreateEventW", w.HANDLE, c.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR)
wait = api("WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
create_file = api("CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE)
wait_pipe = api("WaitNamedPipeW", w.BOOL, w.LPCWSTR, w.DWORD)
set_state = api("SetNamedPipeHandleState", w.BOOL, w.HANDLE, c.POINTER(w.DWORD), c.c_void_p, c.c_void_p)
pipe_pid = api("GetNamedPipeServerProcessId", w.BOOL, w.HANDLE, c.POINTER(w.DWORD))
read_file = api("ReadFile", w.BOOL, w.HANDLE, c.c_void_p, w.DWORD, c.c_void_p, c.POINTER(Overlapped))
write_file = api("WriteFile", w.BOOL, w.HANDLE, c.c_void_p, w.DWORD, c.c_void_p, c.POINTER(Overlapped))
get_result = api("GetOverlappedResult", w.BOOL, w.HANDLE, c.POINTER(Overlapped), c.POINTER(w.DWORD), w.BOOL)
cancel = api("CancelIoEx", w.BOOL, w.HANDLE, c.POINTER(Overlapped))
free = api("LocalFree", w.HANDLE, w.HANDLE)
convert_sddl = api("ConvertStringSecurityDescriptorToSecurityDescriptorW", w.BOOL, w.LPCWSTR, w.DWORD,
                   c.POINTER(c.c_void_p), c.c_void_p, library=c.WinDLL("advapi32", use_last_error=True))
SID = re.compile(r"S-1-(?:[0-9]+-)+[0-9]+\Z")


def check(result):
    if not result or result == INVALID_HANDLE:
        raise c.WinError(c.get_last_error())
    return result


def _transfer(handle, issue, *, timeout=MAX_WAIT_MS, connecting=False):
    event = check(create_event(None, True, False, None))
    pending = Overlapped(event=event)
    received = w.DWORD()
    try:
        if not issue(c.byref(pending)):
            error = c.get_last_error()
            if connecting and error == 535:  # ERROR_PIPE_CONNECTED
                return 0
            if error != 997:  # ERROR_IO_PENDING
                raise c.WinError(error)
            outcome = wait(event, timeout)
            if outcome != 0:
                cancel(handle, c.byref(pending))
                # CancelIoEx is asynchronous. Keep the OVERLAPPED and buffer alive until completion.
                get_result(handle, c.byref(pending), c.byref(received), True)
                if outcome == 258:
                    raise TimeoutError("worker_service_pipe_timeout")
                raise OSError("could_not_wait_for_worker_service_pipe")
        check(get_result(handle, c.byref(pending), c.byref(received), False))
        return received.value
    finally:
        close(event)


class Channel:
    def __init__(self, handle):
        self.handle = handle
        self.receive_timeout = MAX_WAIT_MS

    def receive(self):
        buffer = c.create_string_buffer(FRAME_LIMIT)
        count = _transfer(self.handle, lambda operation: read_file(
            self.handle, buffer, len(buffer), None, operation), timeout=self.receive_timeout)
        return buffer.raw[:count]

    def send(self, data):
        if not 0 < len(data) <= FRAME_LIMIT:
            raise ProtocolError("invalid_frame_size")
        buffer = c.create_string_buffer(data)
        if _transfer(self.handle, lambda operation: write_file(
                self.handle, buffer, len(data), None, operation)) != len(data):
            raise OSError("short_pipe_write")


def verify_name(name, fixture):
    if (not fixture and name != PIPE) or (fixture and FIXTURE_PIPE.fullmatch(name) is None):
        raise ProtocolError("invalid_pipe_name")


@contextmanager
def server(name, service_sid, hub_sid, *, fixture=False):
    verify_name(name, fixture)
    if not all(isinstance(sid, str) and SID.fullmatch(sid) for sid in (service_sid, hub_sid)):
        raise ProtocolError("invalid_pipe_principal")
    if not fixture and service_sid == hub_sid:
        raise ProtocolError("service_and_hub_must_be_distinct")
    # Read/write data, FILE_WRITE_ATTRIBUTES for message mode, and SYNCHRONIZE.
    descriptor = c.c_void_p()
    attrs = None
    if not fixture:
        check(convert_sddl(f"D:P(A;;GA;;;SY)(A;;GA;;;{service_sid})(A;;0x100103;;;{hub_sid})", 1,
                           c.byref(descriptor), None))
        attrs = SecurityAttributes(c.sizeof(SecurityAttributes), descriptor, False)
    try:
        handle = check(create_pipe(name, 0x40080003, 0x0000000E, 1, FRAME_LIMIT, FRAME_LIMIT,
                                   MAX_WAIT_MS, c.byref(attrs) if attrs else None))
    finally:
        if descriptor:
            free(descriptor)
    try:
        yield handle
    finally:
        close(handle)


@contextmanager
def connection(handle):
    try:
        _transfer(handle, lambda operation: connect(handle, operation), connecting=True, timeout=350)
        yield Channel(handle)
    finally:
        disconnect(handle)


@contextmanager
def client(name, expected_server_pid, *, fixture=False):
    verify_name(name, fixture)
    if type(expected_server_pid) is not int or expected_server_pid <= 0:
        raise ProtocolError("missing_verified_pipe_server_pid")
    check(wait_pipe(name, MAX_WAIT_MS))
    handle = check(create_file(name, 0x100103, 0, None, 3, 0x40110000, None))
    try:
        pid = w.DWORD()
        check(pipe_pid(handle, c.byref(pid)))
        if pid.value != expected_server_pid:
            raise ProtocolError("wrong_worker_service_pipe_server")
        mode = w.DWORD(2)  # PIPE_READMODE_MESSAGE
        check(set_state(handle, c.byref(mode), None, None))
        yield Channel(handle)
    finally:
        close(handle)
