"""Windows helpers for the installer. Requests and replies live in its receipt folder."""

import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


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


def console(request):
    exe, *args = request["argv"]
    if Path(exe).suffix.lower() != ".exe":
        raise ValueError("Only direct Windows executables can use the console runner")
    proc = subprocess.run(
        [exe, *args], cwd=request["cwd"], stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
    )
    return {"exit": proc.returncode, "out": proc.stdout.decode("utf-8", "replace"),
            "err": proc.stderr.decode("utf-8", "replace")}


def inspect(request):
    import psutil

    process = psutil.Process(request["pid"])
    env = process.environ()
    serial = json.dumps(env, sort_keys=True, separators=(",", ":")).encode("ascii")
    meta = {"pid": process.pid, "created": process.create_time(), "cwd": process.cwd(),
            "argv": process.cmdline(), "environment_sha256": hashlib.sha256(serial).hexdigest()}
    if request.get("seal"):
        Path(request["seal"]).write_bytes(dpapi(json.dumps(env, ensure_ascii=True).encode("ascii")))
    return meta


def launch(request):
    exe, *args = request["argv"]
    if Path(exe).name.lower() != "pythonw.exe" or args[:2] != ["-m", "hoard_link.hub"]:
        raise ValueError("The Hub requires the direct pythonw executable and module")
    if "--no-window" not in args or {"--browser", "--native", "--window"} & set(args):
        raise ValueError("The Hub must start without a window")
    if request.get("seal"):
        env = json.loads(dpapi(Path(request["seal"]).read_bytes(), decrypt=True))
    else:
        env = request["env"]
    child = subprocess.Popen(
        [exe, *args], cwd=request["cwd"], env=env, stdin=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
        close_fds=True,
    )
    return {"helper_pid": os.getpid(), "pid": child.pid}


def main():
    operation, source, destination = sys.argv[1:]
    try:
        request = json.loads(Path(source).read_text(encoding="utf-8-sig"))
        function = {"console": console, "inspect": inspect, "launch": launch}[operation]
        answer = {"ok": True, **function(request)}
    except Exception as exc:
        # Process environments and command arguments may contain credentials.
        answer = {"ok": False, "type": type(exc).__name__, "winerror": getattr(exc, "winerror", None)}
    write_json(destination, answer)


if __name__ == "__main__":
    main()
