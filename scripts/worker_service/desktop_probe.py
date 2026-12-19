"""Windows smoke probe. The new-console canary requires a noninteractive Session 0."""
from contextlib import ExitStack
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from time import monotonic, sleep
from traceback import format_exc

KERNEL = c.WinDLL("kernel32", use_last_error=True)
USER = c.WinDLL("user32", use_last_error=True)
ADVAPI = c.WinDLL("advapi32", use_last_error=True)
CALLBACK = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
SCRIPT = Path(__file__).resolve()


def bind(library, name, result, *args):
    function = getattr(library, name)
    function.restype, function.argtypes = result, args
    return function


def check(result):
    if not result:
        raise c.WinError(c.get_last_error())
    return result


desktop_info = bind(USER, "GetUserObjectInformationW", w.BOOL, w.HANDLE, c.c_int,
                    c.c_void_p, w.DWORD, c.c_void_p)
get_station = bind(USER, "GetProcessWindowStation", w.HANDLE)
get_desktop = bind(USER, "GetThreadDesktop", w.HANDLE, w.DWORD)
get_tid = bind(KERNEL, "GetCurrentThreadId", w.DWORD)
get_session = bind(KERNEL, "ProcessIdToSessionId", w.BOOL, w.DWORD, c.POINTER(w.DWORD))
console_window = bind(KERNEL, "GetConsoleWindow", w.HWND)
console_processes = bind(KERNEL, "GetConsoleProcessList", w.DWORD, c.POINTER(w.DWORD), w.DWORD)
visible = bind(USER, "IsWindowVisible", w.BOOL, w.HWND)


def object_name(handle):
    name = c.create_unicode_buffer(256)
    check(desktop_info(handle, 2, name, c.sizeof(name), None))
    return name.value


def session_id():
    session = w.DWORD()
    check(get_session(os.getpid(), c.byref(session)))
    return session.value


def process_token_record(info_class, process=None):
    current = bind(KERNEL, "GetCurrentProcess", w.HANDLE)
    close = bind(KERNEL, "CloseHandle", w.BOOL, w.HANDLE)
    open_token = bind(ADVAPI, "OpenProcessToken", w.BOOL, w.HANDLE, w.DWORD, c.POINTER(w.HANDLE))
    token_info = bind(ADVAPI, "GetTokenInformation", w.BOOL, w.HANDLE, c.c_int, c.c_void_p,
                      w.DWORD, c.POINTER(w.DWORD))
    token = w.HANDLE()
    check(open_token(current() if process is None else process, 0x0008, c.byref(token)))  # TOKEN_QUERY
    try:
        size = w.DWORD()
        if token_info(token, info_class, None, 0, c.byref(size)) or c.get_last_error() != 122:
            raise RuntimeError("Could not size the token record")
        record = c.create_string_buffer(size.value)
        check(token_info(token, info_class, record, len(record), c.byref(size)))
        return record
    finally:
        close(token)


def sid_string(sid):
    convert = bind(ADVAPI, "ConvertSidToStringSidW", w.BOOL, w.HANDLE, c.POINTER(w.LPWSTR))
    local_free = bind(KERNEL, "LocalFree", w.HANDLE, w.HANDLE)
    text = w.LPWSTR()
    check(convert(sid, c.byref(text)))
    try:
        return text.value
    finally:
        local_free(c.cast(text, w.HANDLE))


def effective_user_sid(process=None):
    user = process_token_record(1, process)  # TokenUser
    return sid_string(c.cast(user, c.POINTER(w.HANDLE))[0])  # TOKEN_USER.User.Sid


class AccessAce(c.Structure):
    # ACCESS_ALLOWED_ACE and ACCESS_DENIED_ACE have the same layout.
    _fields_ = [("type", c.c_ubyte), ("flags", c.c_ubyte), ("size", w.WORD),
                ("mask", w.DWORD), ("sid_start", w.DWORD)]


def verify_job_default_dacl(expected_user_sid, expected_job_sid):
    identity = session_zero(expected_user_sid)
    # Deny WRITE_DAC | WRITE_OWNER to OWNER RIGHTS. Allow generic read, write
    # and execute to the service and this job, and GENERIC_ALL to recovery principals.
    expected = {
        (1, "S-1-3-4"): 0x000C0000,
        (0, "S-1-5-18"): 0x10000000,
        (0, "S-1-5-32-544"): 0x10000000,
        (0, expected_user_sid): 0xE0000000,
        (0, expected_job_sid): 0xE0000000,
    }
    if len(expected) != 5 or expected_job_sid == "S-1-3-4":
        raise RuntimeError("Job SID must be distinct from the other ACL principals")
    record = process_token_record(6)  # TokenDefaultDacl
    acl = c.cast(record, c.POINTER(w.HANDLE))[0]
    if not acl:
        raise RuntimeError("Missing default DACL for the job token")
    acl_info = bind(ADVAPI, "GetAclInformation", w.BOOL, w.HANDLE, c.c_void_p, w.DWORD, c.c_int)
    get_ace = bind(ADVAPI, "GetAce", w.BOOL, w.HANDLE, w.DWORD, c.POINTER(w.HANDLE))
    size_info = (w.DWORD * 3)()
    check(acl_info(acl, size_info, c.sizeof(size_info), 2))  # AclSizeInformation
    if size_info[0] != len(expected):
        raise RuntimeError("Unexpected number of default ACL entries")
    for index in range(size_info[0]):
        address = w.HANDLE()
        check(get_ace(acl, index, c.byref(address)))
        entry = AccessAce.from_address(address.value)
        if entry.type not in (0, 1) or entry.flags or entry.size < c.sizeof(AccessAce):
            raise RuntimeError("Expected a plain, non-inheritable default ACL entry")
        key = (entry.type, sid_string(address.value + AccessAce.sid_start.offset))
        if (index == 0) != (key == (1, "S-1-3-4")) or expected.pop(key, None) != entry.mask:
            raise RuntimeError("Unexpected default ACL trustee, rights, or deny order")
    print(json.dumps({"pid": identity["pid"], "user_sid": identity["user_sid"],
                      "job_sid": expected_job_sid, "default_dacl_verified": True}), flush=True)


def require_user_sid(expected_sid):
    sid = effective_user_sid()
    if sid != expected_sid:
        raise RuntimeError("Unexpected user SID in process token")
    return sid


def console():
    pids = (w.DWORD * 64)()
    length = console_processes(pids, len(pids))
    if length > len(pids):
        raise RuntimeError("Unexpected console population")
    return {"console_pids": list(pids[:length]), "console_visible": bool(visible(console_window()))}


def visible_windows(desktop):
    windows = set()

    @CALLBACK
    def collect(hwnd, _):
        if visible(hwnd):
            windows.add(int(hwnd))
        return True

    c.set_last_error(0)
    enumerate_windows = bind(USER, "EnumDesktopWindows", w.BOOL, w.HANDLE, CALLBACK, w.LPARAM)
    if not enumerate_windows(desktop, collect, 0) and c.get_last_error():
        raise c.WinError(c.get_last_error())
    return windows


def window_details(windows):
    class_name = bind(USER, "GetClassNameW", c.c_int, w.HWND, w.LPWSTR, c.c_int)
    rectangle = bind(USER, "GetWindowRect", w.BOOL, w.HWND, c.POINTER(w.RECT))
    window_pid = bind(USER, "GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
    details = []
    for hwnd in sorted(windows):
        name = c.create_unicode_buffer(256)
        rect = w.RECT()
        pid = w.DWORD()
        class_name(hwnd, name, len(name))
        rectangle(hwnd, c.byref(rect))
        window_pid(hwnd, c.byref(pid))
        details.append({"handle": hwnd, "class": name.value, "pid": pid.value,
                        "rect": (rect.left, rect.top, rect.right, rect.bottom)})
    return details


def session_zero(expected_sid):
    session = session_id()
    if session != 0:
        raise SystemExit(f"Session 0 probe refused: session {session}, expected 0")
    station = get_station()
    flags = (w.DWORD * 3)()
    check(desktop_info(station, 1, flags, c.sizeof(flags), None))
    name = object_name(station)
    if flags[2] & 1 or not name.casefold().startswith("service-"):
        raise SystemExit(f"Session 0 probe refused: unexpected window station {name}")
    sid = require_user_sid(expected_sid)
    return {"pid": os.getpid(), "session": session, "station": name, "user_sid": sid,
            "desktop": object_name(get_desktop(get_tid())), **console()}


def canary(expected_sid):
    parent = session_zero(expected_sid)
    child = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), "session0-child", expected_sid],
        capture_output=True, text=True, check=True, timeout=10,
        creationflags=subprocess.CREATE_NEW_CONSOLE | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
    )
    observed = json.loads(child.stdout)
    if observed["user_sid"] != expected_sid:
        raise RuntimeError("New console child returned an unexpected user SID")
    if observed["session"] != 0 or observed["station"] != parent["station"]:
        raise RuntimeError("New console changed session or station")
    if observed["pid"] not in observed["console_pids"] or parent["pid"] in observed["console_pids"]:
        raise RuntimeError("Child did not receive its own console")
    print(json.dumps({"parent": parent, "new_console": observed}), flush=True)


def private_worker(desktop_name, result_path, expected_sid, dependencies):
    require_user_sid(expected_sid)
    observed = console()
    if object_name(get_desktop(get_tid())) != desktop_name or observed["console_visible"]:
        raise RuntimeError("Worker is not on the expected private desktop with a hidden console")
    if os.getpid() not in observed["console_pids"]:
        raise RuntimeError("Worker has no observable console")
    subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), "inherited-child", str(os.getpid()), desktop_name, expected_sid],
        cwd=result_path.parent, check=True, timeout=5,
    )
    observed.update(pid=os.getpid(), session=session_id(), desktop=desktop_name,
                    inherited_console=True, same_user_sid=True)
    for variable in ("AGORA_PROBE_GIT", "AGORA_PROBE_NODE"):
        executable = os.environ.get(variable)
        if executable:
            if not Path(executable).is_absolute() or Path(executable).suffix.casefold() != ".exe":
                raise RuntimeError(f"{variable} must be an absolute executable")
            version = subprocess.run([executable, "--version"], cwd=result_path.parent, check=True,
                                     capture_output=True, text=True, timeout=5)
            observed[variable.removeprefix("AGORA_PROBE_").casefold()] = version.stdout.strip()
    if dependencies:
        sys.path.insert(0, str(dependencies))
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright, playwright.chromium.launch(
            channel="chrome", headless=True, args=["--disable-gpu", "--disable-background-networking"]
        ) as browser:
            page = browser.new_page(offline=True)
            page.set_content("<main>Private desktop smoke test</main>")
            if page.locator("main").inner_text() != "Private desktop smoke test":
                raise RuntimeError("Offline browser failed")
            observed["offline_chrome"] = browser.version
    with result_path.open("x", encoding="utf-8") as stream:
        json.dump(observed, stream)


def private_smoke(result_path, dependencies):
    # Share the production fixture's process layout, job and Win32 handle bindings.
    sys.path.insert(0, str(SCRIPT.parents[2]))
    from hoard_link.hub import windows_job as jobs

    create_desktop = bind(USER, "CreateDesktopW", w.HANDLE, w.LPCWSTR, w.LPCWSTR,
                          c.c_void_p, w.DWORD, w.DWORD, c.c_void_p)
    open_desktop = bind(USER, "OpenDesktopW", w.HANDLE, w.LPCWSTR, w.DWORD, w.BOOL, w.DWORD)
    close_desktop = bind(USER, "CloseDesktop", w.BOOL, w.HANDLE)
    wait = bind(KERNEL, "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
    resume = bind(KERNEL, "ResumeThread", w.DWORD, w.HANDLE)
    assign = bind(KERNEL, "AssignProcessToJobObject", w.BOOL, w.HANDLE, w.HANDLE)
    terminate = bind(KERNEL, "TerminateProcess", w.BOOL, w.HANDLE, w.UINT)
    exit_code = bind(KERNEL, "GetExitCodeProcess", w.BOOL, w.HANDLE, c.POINTER(w.DWORD))
    name = "HoardAgoraProbe_" + secrets.token_hex(8)
    station = object_name(get_station())
    with ExitStack() as resources:
        default = check(open_desktop("Default", 0, False, 0x41))
        resources.callback(close_desktop, default)
        original_windows = visible_windows(default)
        desktop = check(create_desktop(name, None, None, 0, 0x43, None))
        resources.callback(close_desktop, desktop)
        job = jobs._Job()
        resources.callback(job.close)
        startup = jobs._StartupEx()
        startup.info.size = c.sizeof(jobs._Startup)
        startup.info.desktop = f"{station}\\{name}"
        process = jobs._ProcessInfo()
        argv = [sys.executable, "-I", "-B", str(SCRIPT), "private-child", name, str(result_path),
                effective_user_sid()]
        if dependencies:
            argv.append(str(dependencies))
        command = c.create_unicode_buffer(subprocess.list2cmdline(argv))
        suspended = 0x4
        flags = suspended | subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
        check(jobs._create_process(sys.executable, command, None, None, False, flags, None,
                                   str(result_path.parent), c.byref(startup), c.byref(process)))
        resources.callback(jobs._close, process.process)
        resources.callback(jobs._close, process.thread)
        try:
            check(assign(job.handle, process.process))
        except OSError:
            check(terminate(process.process, 1))
            wait(process.process, 5000)
            raise
        if resume(process.thread) != 1:
            raise RuntimeError("Could not resume the suspended worker")
        deadline = monotonic() + 45
        samples = 0
        private_overlays = {}
        while True:
            state = wait(process.process, 40)
            private_windows = window_details(visible_windows(desktop))
            default_windows = visible_windows(default) - original_windows
            for window in private_windows:
                left, top, right, bottom = window["rect"]
                input_indicator = window["class"] in {"UAC_InputIndicatorOverlayWnd", "UAC Input Indicator"}
                if input_indicator and left == right and top == bottom:
                    private_overlays[window["handle"]] = window
                else:
                    raise RuntimeError(f"New window on private desktop: {window}")
            if default_windows:
                raise RuntimeError(f"New window on Default: {window_details(default_windows)}")
            samples += 1
            if state == 0:
                break
            if state != 258 or monotonic() >= deadline:
                raise RuntimeError(f"Worker wait failed ({state})")
        code = w.DWORD()
        check(exit_code(process.process, c.byref(code)))
        if code.value or not result_path.is_file():
            raise RuntimeError(f"Worker failed ({code.value})")
        observed = json.loads(result_path.read_text(encoding="utf-8"))
        if observed["pid"] != process.pid or observed["session"] != session_id():
            raise RuntimeError("Unexpected worker identity")
        print(json.dumps({"ordinary_launch": observed, "window_samples": samples, "new_default_windows": 0,
                          "private_zero_area_input_overlays": list(private_overlays.values())}))


def main():
    if os.environ.get("HOARD_HUB_URL") != "http://127.0.0.1:9":
        raise SystemExit("Set the closed QA environment first")
    mode, *args = sys.argv[1:]
    if mode == "session0":
        canary(*args)
    elif mode == "session0-child":
        receipt = session_zero(*args)
        sleep(3)
        print(json.dumps(receipt), flush=True)
    elif mode == "check-job-default-dacl":
        verify_job_default_dacl(*args)
    elif mode == "ordinary":
        result, *dependencies = map(Path, args)
        private_smoke(result.resolve(), dependencies[0].resolve() if dependencies else None)
    elif mode == "private-child":
        desktop, result, sid, *dependencies = args
        try:
            private_worker(desktop, Path(result), sid, Path(dependencies[0]) if dependencies else None)
        except Exception:
            Path(result).with_suffix(".error.txt").write_text(format_exc(), encoding="utf-8")
            raise
    elif mode == "inherited-child":
        parent, desktop, sid = args
        require_user_sid(sid)
        if object_name(get_desktop(get_tid())) != desktop or not {int(parent), os.getpid()}.issubset(
            console()["console_pids"]
        ):
            raise SystemExit("Child failed to inherit the desktop and console")
    else:
        raise SystemExit("Use ordinary <new-receipt.json> [dependencies], session0 <service-sid>, "
                         "or check-job-default-dacl <service-sid> <job-sid>")


if __name__ == "__main__":
    main()
