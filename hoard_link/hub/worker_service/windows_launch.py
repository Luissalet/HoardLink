"""Windows launch primitives shared by the SCM host and the ordinary fixture."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
import ctypes as c
from ctypes import wintypes as w
import os
from subprocess import BELOW_NORMAL_PRIORITY_CLASS, CREATE_NO_WINDOW, list2cmdline
from time import monotonic, sleep
import uuid

import pywintypes
import win32api
import win32security

from .. import windows_job as win
from .pipe_windows import SecurityAttributes, api, check, convert_sddl, free
from .protocol import ProtocolError

ADVAPI = c.WinDLL("advapi32", use_last_error=True)
USER = c.WinDLL("user32", use_last_error=True)
station_handle = api("GetProcessWindowStation", w.HANDLE, library=USER)
thread_desktop = api("GetThreadDesktop", w.HANDLE, w.DWORD, library=USER)
thread_id = api("GetCurrentThreadId", w.DWORD)
console_window = api("GetConsoleWindow", w.HWND)
user_info = api("GetUserObjectInformationW", w.BOOL, w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.c_void_p,
                library=USER)
session_id = api("ProcessIdToSessionId", w.BOOL, w.DWORD, c.POINTER(w.DWORD))
file_times = api("GetProcessTimes", w.BOOL, w.HANDLE, *(c.POINTER(w.FILETIME),) * 4)
wait = api("WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
resume = api("ResumeThread", w.DWORD, w.HANDLE)
exit_code = api("GetExitCodeProcess", w.BOOL, w.HANDLE, c.POINTER(w.DWORD))
new_desktop = api("CreateDesktopW", w.HANDLE, w.LPCWSTR, w.LPCWSTR, c.c_void_p, w.DWORD, w.DWORD,
                  c.POINTER(SecurityAttributes), library=USER)
close_desktop = api("CloseDesktop", w.BOOL, w.HANDLE, library=USER)
set_kernel_security = api("SetKernelObjectSecurity", w.BOOL, w.HANDLE, w.DWORD, c.c_void_p, library=ADVAPI)
create_as_user = api("CreateProcessAsUserW", w.BOOL, w.HANDLE, w.LPCWSTR, w.LPWSTR,
                     c.POINTER(SecurityAttributes), c.POINTER(SecurityAttributes), w.BOOL, w.DWORD, c.c_void_p,
                     w.LPCWSTR, c.POINTER(win._StartupEx), c.POINTER(win._ProcessInfo), library=ADVAPI)


def created_filetime(handle):
    values = [w.FILETIME() for _ in range(4)]
    check(file_times(handle, *(c.byref(value) for value in values)))
    return values[0].dwHighDateTime << 32 | values[0].dwLowDateTime


def token_sid(token):
    return win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token, win32security.TokenUser)[0])


def token_privileges(token):
    return sorted(win32security.LookupPrivilegeName(None, luid)
                  for luid, _ in win32security.GetTokenInformation(token, win32security.TokenPrivileges))


@contextmanager
def process_token(handle, access):
    token = win32security.OpenProcessToken(handle, access)
    try:
        yield token
    finally:
        token.Close()


def identity():
    with process_token(win32api.GetCurrentProcess(), 8) as token:
        sid, privileges = token_sid(token), token_privileges(token)
    session = w.DWORD()
    check(session_id(os.getpid(), c.byref(session)))
    station = check(station_handle())
    flags = (w.DWORD * 3)()
    check(user_info(station, 1, flags, c.sizeof(flags), None))
    name = c.create_unicode_buffer(256)
    desktop = c.create_unicode_buffer(256)
    check(user_info(station, 2, name, c.sizeof(name), None))
    check(user_info(check(thread_desktop(thread_id())), 2, desktop, c.sizeof(desktop), None))
    return {"pid": os.getpid(), "user_sid": sid, "session": session.value, "station": name.value,
            "desktop": desktop.value, "has_console_window": bool(console_window()),
            "station_visible": bool(flags[2] & 1), "privileges": privileges, "created_filetime": created_filetime(-1)}


def require_service_identity(expected_sid):
    found = identity()
    if (found["user_sid"] != expected_sid or found["session"] != 0 or found["station_visible"]
            or not found["station"].casefold().startswith("service-")
            or found["privileges"] != ["SeChangeNotifyPrivilege", "SeIncreaseQuotaPrivilege"]):
        raise ProtocolError("worker_service_identity_mismatch")
    return found


@contextmanager
def security(sddl):
    descriptor = c.c_void_p()
    check(convert_sddl(sddl, 1, c.byref(descriptor), None))
    try:
        yield SecurityAttributes(c.sizeof(SecurityAttributes), descriptor, False)
    finally:
        free(descriptor)


def worker_aces(service_sid, job_sid):
    return [(1, 0xC0000, "S-1-3-4"),
            (0, 0x10000000, "S-1-5-18"), (0, 0x10000000, "S-1-5-32-544"),
            (0, 0xE0000000, service_sid), (0, 0xE0000000, job_sid)]


def restricted_token(service_sid, job_sid, runtime_sid):
    if job_sid in {service_sid, runtime_sid}:
        raise ProtocolError("invalid_job_sid")
    restriction = [(win32security.ConvertStringSidToSid(sid), 0) for sid in (job_sid, runtime_sid)]
    with process_token(win32api.GetCurrentProcess(), 0x008F) as parent:
        token = win32security.CreateRestrictedToken(parent, 1, None, None, restriction)
    try:
        acl = win32security.ACL()
        principal = win32security.ConvertStringSidToSid
        for ace_type, mask, sid in worker_aces(service_sid, job_sid):
            add_ace = acl.AddAccessDeniedAce if ace_type == 1 else acl.AddAccessAllowedAce
            add_ace(2, mask, principal(sid))
        win32security.SetTokenInformation(token, win32security.TokenDefaultDacl, acl)
        return token
    except BaseException:
        token.Close()
        raise


class WorkerProcess:
    def __init__(self, info, job, desktop):
        self.pid = info.pid
        self.handle = info.process
        self.job = job
        self.desktop = desktop

    def poll(self):
        state = wait(self.handle, 0)
        if state == 258:
            return None
        if state != 0:
            raise OSError("worker_process_wait_failed")
        if self.job.running():
            return None
        code = w.DWORD()
        check(exit_code(self.handle, c.byref(code)))
        return code.value

    def terminate(self):
        if self.job.running():
            check(win._terminate_job(self.job.handle, 125))
            deadline = monotonic() + 5
            while self.job.running():
                if monotonic() >= deadline:
                    raise TimeoutError("worker_job_not_drained")
                sleep(0.02)

    def close(self):
        self.job.close()
        win._close(self.handle)
        if self.desktop:
            close_desktop(self.desktop)


def _checked_child(handle, service_sid, job_sid, runtime_sid):
    with process_token(int(handle), 8) as child:
        restrictions = {win32security.ConvertSidToStringSid(sid)
                        for sid, _ in win32security.GetTokenInformation(child, win32security.TokenRestrictedSids)}
        acl = win32security.GetTokenInformation(child, win32security.TokenDefaultDacl)
        actual_aces = []
        for index in range(acl.GetAceCount()):
            header, mask, sid = acl.GetAce(index)
            if header[1] != 0:
                raise ProtocolError("worker_token_ace_flags_mismatch")
            actual_aces.append((header[0], mask & 0xFFFFFFFF, win32security.ConvertSidToStringSid(sid)))
        if (token_sid(child) != service_sid or restrictions != {job_sid, runtime_sid}
                or set(token_privileges(child)) - {"SeChangeNotifyPrivilege"}
                or win32security.GetTokenInformation(child, win32security.TokenSessionId) != 0
                or actual_aces != worker_aces(service_sid, job_sid)):
            raise ProtocolError("worker_token_mismatch")
        return [list(ace) for ace in actual_aces]


def launch(argv, *, cwd, env, log, job_sid, policy, fixture):
    service_sid, runtime_sid = policy["service_sid"], policy.get("runtime_sid")
    desktop = None
    info = win._ProcessInfo()
    job = win._Job()
    try:
        with ExitStack() as resources:
            descriptor = None
            station = identity()["station"]
            token = None
            name = "HoardAgora-" + uuid.uuid4().hex
            if not fixture:
                token = restricted_token(service_sid, job_sid, runtime_sid)
                resources.callback(token.Close)
                descriptor = resources.enter_context(security(
                    f"D:P(D;;WDWO;;;OW)(A;;GA;;;SY)(A;;GRGWGX;;;{service_sid})(A;;GRGWGX;;;{job_sid})"))
            desktop = check(new_desktop(name, None, None, 0, 0x1FF, c.byref(descriptor) if descriptor else None))
            null = resources.enter_context(open(os.devnull, "rb"))
            stdin, output = win._inherit(null, resources), win._inherit(log, resources)
            handles = (w.HANDLE * 2)(stdin, output)
            jobs = (w.HANDLE * 1)(job.handle)
            size = c.c_size_t()
            win._init_attrs(None, 2, 0, c.byref(size))
            attributes = c.create_string_buffer(size.value)
            check(win._init_attrs(attributes, 2, 0, c.byref(size)))
            resources.callback(win._delete_attrs, attributes)
            check(win._update_attrs(attributes, 0, win._HANDLE_LIST, handles, c.sizeof(handles), None, None))
            check(win._update_attrs(attributes, 0, win._JOB_LIST, jobs, c.sizeof(jobs), None, None))
            start = win._StartupEx()
            start.info.size = c.sizeof(start)
            start.info.flags = 0x100
            start.info.desktop = f"{station}\\{name}"
            start.info.stdin, start.info.stdout, start.info.stderr = stdin, output, output
            start.attributes = c.cast(attributes, c.c_void_p)
            values = {"SystemRoot": os.environ["SystemRoot"], "WINDIR": os.environ["SystemRoot"], **env}
            environment = c.create_unicode_buffer("\0".join(f"{k}={v}" for k, v in
                                                               sorted(values.items(), key=lambda x: x[0].upper())) + "\0")
            cmd = c.create_unicode_buffer(list2cmdline(argv))
            flags = win._EXTENDED_STARTUPINFO | win._UNICODE_ENVIRONMENT | CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS | 4
            args = (argv[0], cmd, None, None, True, flags, environment, str(cwd), c.byref(start), c.byref(info))
            if fixture:
                check(win._create_process(*args))
            else:
                attributes_ptr = c.byref(descriptor)
                check(create_as_user(int(token), argv[0], cmd, attributes_ptr, attributes_ptr, True, flags, environment,
                                     str(cwd), c.byref(start), c.byref(info)))
                # TokenDefaultDacl governs future objects. Set the separate DACL on this token object too.
                with process_token(info.process, 0x40008) as child, security(
                    f"D:P(D;;WDWO;;;OW)(A;;GA;;;SY)(A;;0x20008;;;{service_sid})(A;;0x8;;;{job_sid})"
                ) as token_acl:
                    check(set_kernel_security(int(child), 4, token_acl.descriptor))
                _checked_child(info.process, service_sid, job_sid, runtime_sid)
            if resume(info.thread) != 1:
                raise ProtocolError("worker_resume_failed")
        win._close(info.thread)
        return WorkerProcess(info, job, desktop)
    except (OSError, ProtocolError, pywintypes.error):
        job.close()
        if info.thread:
            win._close(info.thread)
        if info.process:
            win._close(info.process)
        if desktop:
            close_desktop(desktop)
        raise ProtocolError("worker_launch_failed") from None
