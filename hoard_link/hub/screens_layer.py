"""Monitors and windows behind one small interface, so that what decides (:mod:`screens`) never sees the system.

:func:`system_layer` gives the one of this computer: Windows through :mod:`screens_win32`, nothing elsewhere.
:class:`SimLayer` is a desk that lives in memory: the tests and a Hub started with ``HOARD_SCREENS_SIM=<file.json>`` use it.

Every rectangle is ``(x, y, width, height)`` in real pixels of the virtual desktop, whatever the scale of each monitor.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass, replace
from typing import Any, Callable, Optional

Rect = tuple[int, int, int, int]
NORMAL, MAX, MIN = "normal", "max", "min"


@dataclass(frozen=True)
class Monitor:
    handle: str                 # its name now ("\\.\DISPLAY1"): another day it can be another monitor
    edid: str                   # maker, product and serial it says of itself; "" when it says nothing
    port: str                   # the connector it hangs from
    label: str
    rect: Rect
    work: Rect                  # without the taskbar
    scale: float = 1.0
    mm: tuple[int, int] = (0, 0)
    primary: bool = False


@dataclass(frozen=True)
class Window:
    handle: int
    pid: int
    exe: str
    title: str
    rect: Rect                  # what is seen of it, without the invisible borders
    state: str = NORMAL
    path: str = ""              # the whole path of its program


def overlap(a: Rect, b: Rect) -> int:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0


class Layer:
    """What a computer lets the Hub know and do. The base is a computer with no monitors of its own."""

    name = "none"
    available = False

    def monitors(self) -> list[Monitor]:
        return []

    def windows(self) -> list[Window]:
        return []

    def place(self, handle: int, rect: Rect, *, state: str = NORMAL, bottom: bool = False) -> bool:
        """Put a window there without giving it the focus. ``bottom``: under every other window."""
        return False

    def minimize(self, handle: int) -> bool:
        return False

    def idle_s(self) -> float:
        """Seconds since the last key or mouse movement."""
        return 0.0

    def full_screen(self) -> bool:
        """A game, a film or a presentation fills a monitor."""
        return False

    def remote(self) -> bool:
        """The session is being seen from another computer: these monitors are not the person's."""
        return False

    def boot(self) -> float:
        """When this computer was turned on."""
        return 0.0

    def hotkeys(self, keys: dict[str, str], pressed: Callable[[str], None]) -> tuple[Callable[[], None], list[str]]:
        """Listen to ``{name: "Ctrl+Alt+P"}`` anywhere. Gives how to stop and the names somebody else already has."""
        return (lambda: None), []


class SimLayer(Layer):
    """Monitors and windows that are not there. ``path`` keeps them in a file another program can edit."""

    name = "sim"
    available = True

    def __init__(self, monitors: list[Monitor] = (), windows: list[Window] = (), *, path: str = ""):
        self._lock = threading.RLock()
        self._monitors = list(monitors)
        self._windows = {w.handle: w for w in windows}
        self._bottom: list[int] = []
        self.path = path
        self._read = 0.0
        self.idle = 0.0
        self.playing = False
        self.is_remote = False
        self.booted = 1000.0
        self.taken: set[str] = set()
        self.moves: list[tuple[int, Rect, str]] = []
        self.press: Callable[[str], None] = lambda name: None
        self._load()

    def _load(self) -> None:
        if not self.path:
            return
        try:
            stamp = os.stat(self.path).st_mtime
            if stamp == self._read:
                return
            with open(self.path, encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            return
        self._read = stamp
        self._monitors = [Monitor(**{**m, "rect": tuple(m["rect"]), "work": tuple(m.get("work") or m["rect"]), "mm": tuple(m.get("mm") or (0, 0))})
                          for m in raw.get("monitors") or []]
        self._windows = {w["handle"]: Window(**{**w, "rect": tuple(w["rect"])}) for w in raw.get("windows") or []}
        self.idle, self.playing = float(raw.get("idle") or 0), bool(raw.get("playing"))

    def _save(self) -> None:
        if self.path:
            with open(self.path, "w", encoding="utf-8") as fh:
                json.dump({"monitors": [asdict(m) for m in self._monitors], "windows": [asdict(w) for w in self._windows.values()],
                           "idle": self.idle, "playing": self.playing}, fh)
            self._read = os.stat(self.path).st_mtime

    # -- what the Hub asks
    def monitors(self) -> list[Monitor]:
        with self._lock:
            self._load()
            return list(self._monitors)

    def windows(self) -> list[Window]:
        with self._lock:
            self._load()
            return list(self._windows.values())

    def place(self, handle: int, rect: Rect, *, state: str = NORMAL, bottom: bool = False) -> bool:
        with self._lock:
            w = self._windows.get(handle)
            if w is None:
                return False
            self._windows[handle] = replace(w, rect=tuple(rect), state=state)
            self.moves.append((handle, tuple(rect), state))
            if bottom:
                self._bottom.append(handle)
            self._save()
            return True

    def minimize(self, handle: int) -> bool:
        with self._lock:
            if handle not in self._windows:
                return False
            self._windows[handle] = replace(self._windows[handle], state=MIN)
            self._save()
            return True

    def idle_s(self) -> float:
        return self.idle

    def full_screen(self) -> bool:
        return self.playing

    def remote(self) -> bool:
        return self.is_remote

    def boot(self) -> float:
        return self.booted

    def hotkeys(self, keys, pressed):
        self.press = lambda name: pressed(name) if name in keys and keys[name] not in self.taken else None
        return (lambda: setattr(self, "press", lambda name: None)), [n for n, k in keys.items() if k in self.taken]

    # -- what a person does
    def open(self, exe: str, title: str, *, pid: int = 0, rect: Rect = (200, 200, 1280, 860)) -> int:
        with self._lock:
            handle = max(self._windows, default=100) + 1
            self._windows[handle] = Window(handle, pid or handle * 10, exe, title, rect)
            self._save()
            return handle

    def drag(self, handle: int, rect: Rect, state: str = NORMAL) -> None:
        with self._lock:
            self._windows[handle] = replace(self._windows[handle], rect=tuple(rect), state=state)
            self._save()

    def shut(self, handle: int) -> None:
        with self._lock:
            self._windows.pop(handle, None)
            self._save()

    def unplug(self, handle: str) -> Monitor:
        """The way Windows does it: what was there goes to the primary monitor."""
        with self._lock:
            gone = next(m for m in self._monitors if m.handle == handle)
            self._monitors.remove(gone)
            if gone.primary and self._monitors:
                self._monitors[0] = replace(self._monitors[0], primary=True)
            main = next((m for m in self._monitors if m.primary), None)
            for w in list(self._windows.values()):
                if main and overlap(w.rect, gone.rect) and not any(overlap(w.rect, m.rect) > overlap(w.rect, gone.rect) for m in self._monitors):
                    size = (min(w.rect[2], main.work[2]), min(w.rect[3], main.work[3]))
                    self._windows[w.handle] = replace(w, rect=(main.work[0] + 40, main.work[1] + 40, *size))
            self._save()
            return gone

    def plug(self, monitor: Monitor) -> None:
        with self._lock:
            self._monitors.append(monitor)
            self._save()


def system_layer(env: Optional[dict[str, str]] = None) -> Layer:
    env = os.environ if env is None else env
    if env.get("HOARD_SCREENS_SIM"):
        return SimLayer(path=env["HOARD_SCREENS_SIM"])
    if os.name == "nt":
        from .screens_win32 import Win32Layer
        return Win32Layer()
    return Layer()


def parse_edid(raw: bytes) -> dict[str, Any]:
    """Maker, product, serial, name and size in millimetres (as it is built: wider than tall) of an EDID."""
    if len(raw) < 128 or raw[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return {}
    maker = int.from_bytes(raw[8:10], "big")
    letters = "".join(chr(64 + ((maker >> shift) & 31)) for shift in (10, 5, 0))
    serial, name = int.from_bytes(raw[12:16], "little"), ""
    serial = str(serial) if serial not in (0, 0x01010101, 0xFFFFFFFF) else ""
    mm = (raw[21] * 10, raw[22] * 10)
    for at in (54, 72, 90, 108):
        block = raw[at:at + 18]
        if block[0] or block[1]:                       # a timing: the first one carries the exact size
            size = (block[12] | (block[14] >> 4) << 8, block[13] | (block[14] & 15) << 8)
            if at == 54 and all(size):
                mm = size
        elif block[3] in (0xFC, 0xFF):
            text = block[5:18].split(b"\n")[0].decode("cp437", "replace").strip()
            if block[3] == 0xFC:
                name = text
            elif text.strip("0"):
                serial = text                          # the written one is the one on the label, and unique more often
    return {"id": f"{letters}-{int.from_bytes(raw[10:12], 'little'):04X}" + (f"-{serial}" if serial else ""), "serial": serial, "name": name, "mm": mm}


_KEYS = {"space": 0x20, "espacio": 0x20, "enter": 0x0D, "intro": 0x0D, "tab": 0x09, "esc": 0x1B, "home": 0x24, "inicio": 0x24, "end": 0x23, "fin": 0x23,
         "pageup": 0x21, "pagedown": 0x22, "insert": 0x2D, "delete": 0x2E, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
         **{f"f{n}": 0x6F + n for n in range(1, 25)}}
_MODS = {"alt": 1, "ctrl": 2, "control": 2, "shift": 4, "mayus": 4, "mayús": 4, "win": 8}


def parse_keys(combo: str) -> Optional[tuple[int, int]]:
    """``Ctrl+Alt+P`` → ``(modifiers, key)``; None when it is not one, or has no modifier."""
    mods, key = 0, 0
    for part in (p.strip().lower() for p in str(combo).split("+")):
        if part in _MODS:
            mods |= _MODS[part]
        elif part in _KEYS:
            key = _KEYS[part]
        elif len(part) == 1 and part.isalnum() and part.isascii():
            key = ord(part.upper())
        else:
            return None
    return (mods, key) if mods and key else None


def to_dict(item: Any) -> dict[str, Any]:
    return asdict(item)


__all__ = ["Layer", "MAX", "MIN", "Monitor", "NORMAL", "Rect", "SimLayer", "Window", "overlap", "parse_edid", "parse_keys", "system_layer", "time", "to_dict"]
