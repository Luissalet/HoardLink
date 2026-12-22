"""The desk of a test on Linux (``HOARD_DESK``): X11 for the pointer, the window in front and the chosen text; the files chosen
in a file manager that is not there come from the JSON file named in ``HOARD_DESK_SAYS`` ({"chosen", "front", "clip"})."""
import ctypes
import json
import os
import subprocess
import time

X = ctypes.CDLL("libX11.so.6")
X.XOpenDisplay.restype = ctypes.c_void_p
X.XDefaultRootWindow.argtypes, X.XDefaultRootWindow.restype = [ctypes.c_void_p], ctypes.c_ulong
X.XQueryPointer.argtypes = [ctypes.c_void_p, ctypes.c_ulong] + [ctypes.POINTER(t) for t in (ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint)]


def run(*args: str) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def said() -> dict:
    try:
        with open(os.environ["HOARD_DESK_SAYS"], encoding="utf-8") as fh:
            return json.load(fh)
    except (KeyError, OSError, ValueError):
        return {}


def desk(base: type):
    class Test(base):
        def __init__(self) -> None:
            self.display = X.XOpenDisplay(None)
            self.root = X.XDefaultRootWindow(self.display)

        def front(self) -> dict:
            window = run("xdotool", "getactivewindow").strip()
            return {"window": int(window), "pid": 0, "exe": "", "title": run("xdotool", "getwindowname", window).strip(), "kind": "", **(said().get("front") or {})} if window else {}

        def chosen(self, front, focused, limit) -> dict:
            if "chosen" in said():
                return said()["chosen"] or {}
            text = run("xclip", "-o", "-selection", "primary")
            return {"text": text[:limit]} if text.strip() else {}

        def back(self, front) -> bool:
            return bool(front.get("window")) and self.bring(front["window"])

        def bring(self, window) -> bool:
            run("xdotool", "windowactivate", str(window))
            return True

        def pointer(self):
            out = [ctypes.c_ulong(), ctypes.c_ulong(), *(ctypes.c_int() for _ in range(4)), ctypes.c_uint()]
            X.XQueryPointer(self.display, self.root, *(ctypes.byref(o) for o in out))
            return out[2].value, out[3].value, bool(out[6].value & 256)

        def copies(self) -> int:
            return hash(json.dumps(said().get("clip"))) if said().get("clip") else 0

        def clip(self) -> dict:
            return said().get("clip") or {}

        def full(self) -> bool:
            return bool(said().get("full"))

    time.sleep(0)
    return Test()
