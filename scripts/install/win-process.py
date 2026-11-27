"""Windows helpers for the installer. Requests and replies live in its receipt folder."""

import ctypes
from ctypes import wintypes
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import tempfile


class Startup(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("reserved", wintypes.LPWSTR),
                ("desktop", wintypes.LPWSTR), ("title", wintypes.LPWSTR),
                ("dimensions", wintypes.DWORD * 7), ("flags", wintypes.DWORD),
                ("show", wintypes.WORD), ("reserved_size", wintypes.WORD),
                ("reserved_data", ctypes.c_void_p), ("stdin", wintypes.HANDLE),
                ("stdout", wintypes.HANDLE), ("stderr", wintypes.HANDLE)]


class Child(ctypes.Structure):
    _fields_ = [("process", wintypes.HANDLE), ("thread", wintypes.HANDLE),
                ("pid", wintypes.DWORD), ("tid", wintypes.DWORD)]


def bind(library, name, result, *args):
    api = getattr(library, name)
    api.restype, api.argtypes = result, args
    return api


def desktop_name():
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    tid = bind(kernel, "GetCurrentThreadId", wintypes.DWORD)()
    desktop = bind(user, "GetThreadDesktop", wintypes.HANDLE, wintypes.DWORD)(tid)
    query = bind(user, "GetUserObjectInformationW", wintypes.BOOL, wintypes.HANDLE,
                 ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p)
    name = ctypes.create_unicode_buffer(256)
    if not query(desktop, 2, name, ctypes.sizeof(name), None):
        raise ctypes.WinError(ctypes.get_last_error())
    return name.value


def attach_desktop(path):
    name = path.split("\\")[-1]
    if desktop_name() == name:
        return
    user = ctypes.WinDLL("user32", use_last_error=True)
    open_desktop = bind(user, "OpenDesktopW", wintypes.HANDLE, wintypes.LPCWSTR,
                        wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    select = bind(user, "SetThreadDesktop", wintypes.BOOL, wintypes.HANDLE)
    handle = open_desktop(name, 0, False, 0x01FF)
    if not handle or not select(handle):
        raise ctypes.WinError(ctypes.get_last_error())
    if desktop_name() != name:
        raise RuntimeError("The WMI helper did not attach to the private desktop")


class Blob(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(payload, decrypt=False):
    """Seal the captured environment for the current Windows account without prompting."""
    storage = (ctypes.c_ubyte * len(payload)).from_buffer_copy(payload)
    source, target = Blob(len(payload), storage), Blob()
    library = ctypes.WinDLL("crypt32", use_last_error=True)
    api = library.CryptUnprotectData if decrypt else library.CryptProtectData
    api.argtypes = (ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob))
    api.restype = wintypes.BOOL
    release = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
    release.argtypes = (ctypes.c_void_p,)
    release.restype = ctypes.c_void_p
    if not api(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target.data, target.length)
    finally:
        release(target.data)


def write_json(path, value):
    path = Path(path)
    draft = path.with_suffix(".pending")
    draft.write_text(json.dumps(value, ensure_ascii=True), encoding="utf-8")
    draft.replace(path)


def config_patch(request):
    snapshots = []
    for key in ("before", "patch"):
        raw = Path(request[key]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != request[key + "_sha256"].lower():
            raise ValueError("The configuration input changed")
        snapshots.append(json.loads(raw.decode("utf-8-sig")))
    current, patch = snapshots
    current.update({key: patch[key] for key in ("roots", "launch_overrides")})
    path = Path(request["after"])
    write_json(path, current)
    return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def console(request):
    exe, *args = request["argv"]
    if Path(exe).suffix.lower() != ".exe":
        raise ValueError("Only direct Windows executables can use the console runner")
    with open(os.devnull, "rb") as empty, tempfile.TemporaryFile("w+b") as out, tempfile.TemporaryFile("w+b") as err:
        handles = [msvcrt.get_osfhandle(stream.fileno()) for stream in (empty, out, err)]
        for handle in handles:
            os.set_handle_inheritable(handle, True)
        status = create_child([exe, *args], request["cwd"], request.get("desktop"), handles=handles,
                              timeout=request.get("timeout", 120))
        for stream in (out, err):
            stream.seek(0)
        return {"exit": status, "out": out.read().decode("utf-8", "replace"),
                "err": err.read().decode("utf-8", "replace")}


def executable_identity(process):
    """Recognize the Windows venv redirector and its immediate interpreter."""
    import psutil

    argv = process.cmdline()
    exe = process.exe()
    cwd = process.cwd()
    created = process.create_time()
    identity = {"pid": process.pid, "created": created, "cwd": cwd, "argv": argv, "exe": exe}
    original = Path(argv[0])
    if not original.is_absolute() or original.name.lower() != "pythonw.exe":
        raise ValueError("An absolute pythonw command is required")
    if os.path.samefile(exe, original):
        return identity

    cfg = original.parent.parent / "pyvenv.cfg"
    if original.parent.name.lower() != "scripts" or not cfg.is_file():
        raise ValueError("The interpreter does not match its command")
    entries = (line.partition("=") for line in cfg.read_text(encoding="utf-8").splitlines())
    home = next((Path(value.strip()) for key, sep, value in entries if sep and key.strip().lower() == "home"), None)
    parent = process.parent()
    if (home is None or not home.is_absolute() or not os.path.samefile(exe, home / original.name)
            or parent is None or not os.path.samefile(parent.exe(), original)
            or parent.cmdline() != argv or not os.path.samefile(parent.cwd(), cwd)):
        raise ValueError("The interpreter does not belong to the recorded venv launcher")
    identity["launcher_pid"] = parent.pid
    identity["launcher_created"] = parent.create_time()
    if identity["launcher_created"] > created or not psutil.pid_exists(parent.pid):
        raise ValueError("The venv launcher is no longer active")
    return identity


def inspect(request):
    import psutil

    process = psutil.Process(request["pid"])
    meta = executable_identity(process)
    env = process.environ()
    serial = json.dumps(env, sort_keys=True, separators=(",", ":")).encode("ascii")
    meta["environment_sha256"] = hashlib.sha256(serial).hexdigest()
    if request.get("seal"):
        roots_args = {"--roo", "--root", "--roots"}
        meta["roots_override"] = bool(env.get("HOARD_HUB_ROOTS")) or any(
            arg.split("=", 1)[0] in roots_args for arg in meta["argv"][3:]
        )
        Path(request["seal"]).write_bytes(dpapi(json.dumps(env, ensure_ascii=True).encode("ascii")))
    return meta


def launch(request):
    helper_launcher = None
    if sys.prefix != sys.base_prefix:
        import psutil

        helper_launcher = executable_identity(psutil.Process()).get("launcher_pid")
    exe, *args = request["argv"]
    if Path(exe).name.lower() != "pythonw.exe" or args[:2] != ["-m", "hoard_link.hub"]:
        raise ValueError("The Hub requires the original pythonw executable and module")
    if "--no-window" not in args or {"--browser", "--native", "--window"} & set(args):
        raise ValueError("The Hub must start without a window")
    if request.get("seal"):
        env = json.loads(dpapi(Path(request["seal"]).read_bytes(), decrypt=True))
    else:
        env = request["env"]
    pid = create_child([exe, *args], request["cwd"], request.get("desktop"), env)
    return {"helper_pid": os.getpid(), "helper_launcher_pid": helper_launcher, "pid": pid}


def create_child(argv, cwd, desktop, env=None, handles=(), timeout=120):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = bind(kernel, "CreateProcessW", wintypes.BOOL, wintypes.LPCWSTR, wintypes.LPWSTR,
                  ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD,
                  ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(Startup), ctypes.POINTER(Child))
    close = bind(kernel, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
    flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS | 0x400
    command = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
    environment = None if env is None else ctypes.create_unicode_buffer(
        "\0".join(f"{key}={env[key]}" for key in sorted(env, key=str.upper)) + "\0"
    )
    start = Startup(size=ctypes.sizeof(Startup), desktop=desktop)
    if handles:
        start.flags = 0x100  # STARTF_USESTDHANDLES
        start.stdin, start.stdout, start.stderr = handles
    child = Child()
    if not create(argv[0], command, None, None, bool(handles), flags, environment, cwd,
                  ctypes.byref(start), ctypes.byref(child)):
        raise ctypes.WinError(ctypes.get_last_error())
    close(child.thread)
    try:
        if not handles:
            return child.pid
        wait = bind(kernel, "WaitForSingleObject", wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)
        status = wait(child.process, int(timeout * 1000))
        if status == 258:
            bind(kernel, "TerminateProcess", wintypes.BOOL, wintypes.HANDLE, wintypes.UINT)(child.process, 1)
            raise TimeoutError(f"Child process {child.pid} exceeded its limit")
        code = wintypes.DWORD()
        get_exit = bind(kernel, "GetExitCodeProcess", wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        if status or not get_exit(child.process, ctypes.byref(code)):
            raise ctypes.WinError(ctypes.get_last_error())
        return code.value
    finally:
        close(child.process)


def main():
    operation, source, destination = sys.argv[1:]
    try:
        request = json.loads(Path(source).read_text(encoding="utf-8-sig"))
        if request.get("desktop"):
            attach_desktop(request["desktop"])
        function = {"console": console, "inspect": inspect, "launch": launch, "config-patch": config_patch}[operation]
        answer = {"ok": True, **function(request)}
    except Exception as exc:
        # Process environments and command arguments may contain credentials.
        answer = {"ok": False, "type": type(exc).__name__, "winerror": getattr(exc, "winerror", None)}
    write_json(destination, answer)


if __name__ == "__main__":
    main()
