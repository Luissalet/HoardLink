"""The monitors and windows of a Windows computer (:class:`screens_layer.Layer`) with nothing but ``ctypes``.

Three things Windows makes difficult are solved here and nowhere else: which monitor is which (each one says maker, product
and serial in its EDID, which the registry keeps by connector; ``DISPLAY1`` is only a number of today), scales that differ
between monitors (each call runs with the thread aware of them, so every number is a real pixel), and the invisible border
around a window (a window placed at 0 is seen at 7). Nothing here gives a window the focus.
"""

from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
from contextlib import contextmanager
from ctypes import wintypes as w
from typing import Any, Callable, Iterator, Optional

from .screens_layer import MAX, MIN, NORMAL, Layer, Monitor, Rect, Window, parse_edid, parse_keys

logger = logging.getLogger("hoard_hub.screens")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32")


def _optional(name: str) -> Any:
    try:
        return ctypes.WinDLL(name)
    except OSError:
        return None


dwmapi, shcore = _optional("dwmapi"), _optional("shcore")
LRESULT = ctypes.c_ssize_t
MONITORENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HMONITOR, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT), ("dwFlags", w.DWORD), ("szDevice", w.WCHAR * 32)]


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("DeviceName", w.WCHAR * 32), ("DeviceString", w.WCHAR * 128), ("StateFlags", w.DWORD),
                ("DeviceID", w.WCHAR * 128), ("DeviceKey", w.WCHAR * 128)]


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [("length", w.UINT), ("flags", w.UINT), ("showCmd", w.UINT), ("ptMinPosition", w.POINT), ("ptMaxPosition", w.POINT),
                ("rcNormalPosition", w.RECT)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.UINT), ("dwTime", w.DWORD)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE),
                ("hIcon", w.HICON), ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR)]


def _sign(lib: Any, name: str, result: Any, *args: Any) -> Any:
    fn = getattr(lib, name, None)
    if fn is not None:
        fn.restype, fn.argtypes = result, list(args)
    return fn


_EnumDisplayMonitors = _sign(user32, "EnumDisplayMonitors", w.BOOL, w.HDC, ctypes.POINTER(w.RECT), MONITORENUMPROC, w.LPARAM)
_GetMonitorInfo = _sign(user32, "GetMonitorInfoW", w.BOOL, w.HMONITOR, ctypes.POINTER(MONITORINFOEXW))
_EnumDisplayDevices = _sign(user32, "EnumDisplayDevicesW", w.BOOL, w.LPCWSTR, w.DWORD, ctypes.POINTER(DISPLAY_DEVICEW), w.DWORD)
_EnumWindows = _sign(user32, "EnumWindows", w.BOOL, WNDENUMPROC, w.LPARAM)
_IsWindow = _sign(user32, "IsWindow", w.BOOL, w.HWND)
_IsWindowVisible = _sign(user32, "IsWindowVisible", w.BOOL, w.HWND)
_IsHung = _sign(user32, "IsHungAppWindow", w.BOOL, w.HWND)
_GetWindow = _sign(user32, "GetWindow", w.HWND, w.HWND, w.UINT)
_GetWindowLong = _sign(user32, "GetWindowLongW", w.LONG, w.HWND, ctypes.c_int)
_GetWindowText = _sign(user32, "GetWindowTextW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int)
_GetClassName = _sign(user32, "GetClassNameW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int)
_GetWindowRect = _sign(user32, "GetWindowRect", w.BOOL, w.HWND, ctypes.POINTER(w.RECT))
_GetPlacement = _sign(user32, "GetWindowPlacement", w.BOOL, w.HWND, ctypes.POINTER(WINDOWPLACEMENT))
_SetWindowPos = _sign(user32, "SetWindowPos", w.BOOL, w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT)
_ShowWindow = _sign(user32, "ShowWindow", w.BOOL, w.HWND, ctypes.c_int)
_ThreadProcessId = _sign(user32, "GetWindowThreadProcessId", w.DWORD, w.HWND, ctypes.POINTER(w.DWORD))
_GetForeground = _sign(user32, "GetForegroundWindow", w.HWND)
_SetForeground = _sign(user32, "SetForegroundWindow", w.BOOL, w.HWND)
_GetMetric = _sign(user32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
_GetLastInput = _sign(user32, "GetLastInputInfo", w.BOOL, ctypes.POINTER(LASTINPUTINFO))
_SetAwareness = _sign(user32, "SetThreadDpiAwarenessContext", ctypes.c_void_p, ctypes.c_void_p)
_DefWindowProc = _sign(user32, "DefWindowProcW", LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_RegisterClass = _sign(user32, "RegisterClassW", w.ATOM, ctypes.POINTER(WNDCLASSW))
_UnregisterClass = _sign(user32, "UnregisterClassW", w.BOOL, w.LPCWSTR, w.HINSTANCE)
_CreateWindow = _sign(user32, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                      w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
_DestroyWindow = _sign(user32, "DestroyWindow", w.BOOL, w.HWND)
_PostMessage = _sign(user32, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_PostQuit = _sign(user32, "PostQuitMessage", None, ctypes.c_int)
_GetMessage = _sign(user32, "GetMessageW", ctypes.c_int, ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
_DispatchMessage = _sign(user32, "DispatchMessageW", LRESULT, ctypes.POINTER(w.MSG))
_RegisterHotKey = _sign(user32, "RegisterHotKey", w.BOOL, w.HWND, ctypes.c_int, w.UINT, w.UINT)
_UnregisterHotKey = _sign(user32, "UnregisterHotKey", w.BOOL, w.HWND, ctypes.c_int)
_OpenProcess = _sign(kernel32, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
_CloseHandle = _sign(kernel32, "CloseHandle", w.BOOL, w.HANDLE)
_ImageName = _sign(kernel32, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD))
_TickCount = _sign(kernel32, "GetTickCount", w.DWORD)
_TickCount64 = _sign(kernel32, "GetTickCount64", ctypes.c_uint64)
_ModuleHandle = _sign(kernel32, "GetModuleHandleW", w.HMODULE, w.LPCWSTR)
_NotificationState = _sign(shell32, "SHQueryUserNotificationState", ctypes.c_long, ctypes.POINTER(ctypes.c_int))
_DwmAttribute = _sign(dwmapi, "DwmGetWindowAttribute", ctypes.c_long, w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD) if dwmapi else None
_DpiForMonitor = (_sign(shcore, "GetDpiForMonitor", ctypes.c_long, w.HMONITOR, ctypes.c_int, ctypes.POINTER(w.UINT), ctypes.POINTER(w.UINT))
                  if shcore else None)

GW_OWNER, GWL_EXSTYLE, WS_EX_TOOLWINDOW = 4, -20, 0x80
SW_SHOWNOACTIVATE, SW_MAXIMIZE, SW_SHOWMINNOACTIVE = 4, 3, 7
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_NOOWNERZORDER = 1, 2, 4, 0x10, 0x200
HWND_BOTTOM = 1
DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
WM_DESTROY, WM_CLOSE, WM_HOTKEY = 2, 0x10, 0x312
#: The desktop itself, the taskbars and the drop zones of the system: windows nobody calls a window.
_SHELL = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow", "NotifyIconOverflowWindow",
          "XamlExplorerHostIslandWindow", "TopLevelWindowForOverflowXamlIsland"}


@contextmanager
def _real_pixels() -> Iterator[None]:
    """Per-monitor awareness for this thread only; the rest of the process stays as it was."""
    before = _SetAwareness(ctypes.c_void_p(-4)) if _SetAwareness else None
    try:
        yield
    finally:
        if before:
            _SetAwareness(before)


def _rect(r: w.RECT) -> Rect:
    return r.left, r.top, r.right - r.left, r.bottom - r.top


# -- which monitor is which --------------------------------------------------------------------------------------------
def _edid(interface: str) -> dict[str, Any]:
    r"""``\\?\DISPLAY#GSM5BBF#5&1a2b&0&UID4357#{…}`` → what the registry keeps of the monitor on that connector."""
    parts = interface.split("#")
    if len(parts) < 3:
        return {}
    out: dict[str, Any] = {"port": parts[2], "pnp": parts[1]}
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Enum\DISPLAY\{parts[1]}\{parts[2]}\Device Parameters") as key:
            out.update(parse_edid(bytes(winreg.QueryValueEx(key, "EDID")[0])))
    except OSError:
        pass
    return out


class Win32Layer(Layer):
    name = "windows"
    available = True

    def __init__(self) -> None:
        self._edids: dict[str, dict[str, Any]] = {}
        self._exes: dict[int, tuple[float, str]] = {}

    # -- reading
    def monitors(self) -> list[Monitor]:
        with _real_pixels():
            found: list[tuple[int, MONITORINFOEXW]] = []

            def each(handle: int, _dc: int, _rect: Any, _data: int) -> int:
                info = MONITORINFOEXW(cbSize=ctypes.sizeof(MONITORINFOEXW))
                if _GetMonitorInfo(handle, ctypes.byref(info)):
                    found.append((handle, info))
                return 1

            callback = MONITORENUMPROC(each)
            _EnumDisplayMonitors(None, None, callback, 0)
            return [self._monitor(handle, info) for handle, info in found]

    def _monitor(self, handle: int, info: MONITORINFOEXW) -> Monitor:
        device, label = DISPLAY_DEVICEW(cb=ctypes.sizeof(DISPLAY_DEVICEW)), ""
        says: dict[str, Any] = {}
        n = 0
        while _EnumDisplayDevices(info.szDevice, n, ctypes.byref(device), 1):
            n += 1
            if not device.StateFlags & 1 or not device.DeviceID:
                continue
            label = device.DeviceString
            says = self._edids.get(device.DeviceID) or _edid(device.DeviceID)
            if says.get("id"):
                self._edids[device.DeviceID] = says
            break
        rect = _rect(info.rcMonitor)
        mm = says.get("mm") or (0, 0)
        if (rect[2] < rect[3]) != (mm[0] < mm[1]):     # the EDID knows how it was built, not how it hangs
            mm = (mm[1], mm[0])
        x, y = w.UINT(96), w.UINT(96)
        if _DpiForMonitor:
            _DpiForMonitor(handle, 0, ctypes.byref(x), ctypes.byref(y))
        return Monitor(handle=info.szDevice, edid=says.get("id") or says.get("pnp") or "", port=says.get("port") or "",
                       label=says.get("name") or (label if "PnP" not in label else "") or info.szDevice.lstrip("\\.").title(),
                       rect=rect, work=_rect(info.rcWork), scale=round((x.value or 96) / 96, 2), mm=tuple(mm), primary=bool(info.dwFlags & 1))

    def _exe(self, pid: int) -> str:
        known = self._exes.get(pid)
        now = time.monotonic()
        if known and now - known[0] < 300:
            return known[1]
        name = ""
        process = _OpenProcess(0x1000, False, pid)
        if process:
            try:
                size = w.DWORD(1024)
                buffer = ctypes.create_unicode_buffer(size.value)
                if _ImageName(process, 0, buffer, ctypes.byref(size)):
                    name = buffer.value.lower()
            finally:
                _CloseHandle(process)
        if len(self._exes) > 400:
            self._exes.clear()
        self._exes[pid] = (now, name)
        return name

    @staticmethod
    def _seen(handle: int) -> Rect:
        """The rectangle that is seen."""
        r = w.RECT()
        if _DwmAttribute and _DwmAttribute(handle, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) == 0 and r.right > r.left:
            return _rect(r)
        _GetWindowRect(handle, ctypes.byref(r))
        return _rect(r)

    @staticmethod
    def _outer(handle: int) -> Rect:
        r = w.RECT()
        _GetWindowRect(handle, ctypes.byref(r))
        return _rect(r)

    @staticmethod
    def _state(handle: int) -> tuple[str, Rect]:
        p = WINDOWPLACEMENT(length=ctypes.sizeof(WINDOWPLACEMENT))
        _GetPlacement(handle, ctypes.byref(p))
        return {2: MIN, 6: MIN, 7: MIN, 3: MAX}.get(p.showCmd, NORMAL), _rect(p.rcNormalPosition)

    def _is_window(self, handle: int) -> bool:
        if not _IsWindowVisible(handle) or _GetWindow(handle, GW_OWNER) or _GetWindowLong(handle, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return False
        name = ctypes.create_unicode_buffer(80)
        _GetClassName(handle, name, 80)
        if name.value in _SHELL:
            return False
        hidden = w.DWORD(0)                             # on another virtual desktop, or a store app that sleeps
        if _DwmAttribute and _DwmAttribute(handle, DWMWA_CLOAKED, ctypes.byref(hidden), 4) == 0 and hidden.value:
            return False
        return True

    def windows(self) -> list[Window]:
        out: list[Window] = []
        with _real_pixels():
            handles: list[int] = []

            def each(handle: int, _data: int) -> int:
                handles.append(handle)
                return 1

            callback = WNDENUMPROC(each)
            _EnumWindows(callback, 0)
            for handle in handles:                      # from the front to the back
                if not self._is_window(handle):
                    continue
                pid, title = w.DWORD(0), ctypes.create_unicode_buffer(256)
                _ThreadProcessId(handle, ctypes.byref(pid))
                _GetWindowText(handle, title, 256)
                if not title.value:
                    continue
                state, normal = self._state(handle)
                rect = normal if state == MIN else self._seen(handle)
                if rect[2] > 1 and rect[3] > 1:
                    path = self._exe(pid.value)
                    out.append(Window(handle, pid.value, os.path.basename(path), title.value, rect, state, path))
        return out

    # -- doing
    def place(self, handle: int, rect: Rect, *, state: str = NORMAL, bottom: bool = False) -> bool:
        if not _IsWindow(handle) or (_IsHung and _IsHung(handle)):
            return False                                # a program that does not answer would keep the Hub waiting
        with _real_pixels():
            front = _GetForeground()
            now, _normal = self._state(handle)
            if now != NORMAL:
                _ShowWindow(handle, SW_SHOWNOACTIVATE)
            flags = SWP_NOACTIVATE | SWP_NOOWNERZORDER | (0 if bottom else SWP_NOZORDER)
            for _ in range(3):                          # crossing to a monitor with another scale, the window changes its own size
                outer, seen = self._outer(handle), self._seen(handle)
                left, top = seen[0] - outer[0], seen[1] - outer[1]
                extra = (outer[2] - seen[2], outer[3] - seen[3])
                if not _SetWindowPos(handle, HWND_BOTTOM if bottom else None, rect[0] - left, rect[1] - top, rect[2] + extra[0], rect[3] + extra[1], flags):
                    return False
                if all(abs(a - b) <= 1 for a, b in zip(self._seen(handle), rect)):
                    break
            if state == MAX:
                _ShowWindow(handle, SW_MAXIMIZE)
                if front and front != handle and _GetForeground() == handle:
                    _SetForeground(front)
            elif state == MIN:
                _ShowWindow(handle, SW_SHOWMINNOACTIVE)
            return True

    def minimize(self, handle: int) -> bool:
        if not _IsWindow(handle) or (_IsHung and _IsHung(handle)):
            return False
        _ShowWindow(handle, SW_SHOWMINNOACTIVE)
        return True

    # -- the person
    def idle_s(self) -> float:
        info = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))
        if not _GetLastInput(ctypes.byref(info)):
            return 0.0
        return ((_TickCount() - info.dwTime) & 0xFFFFFFFF) / 1000

    def full_screen(self) -> bool:
        state = ctypes.c_int(0)
        return _NotificationState(ctypes.byref(state)) == 0 and state.value in (2, 3, 4)

    def remote(self) -> bool:
        return bool(_GetMetric(0x1000))

    def boot(self) -> float:
        return time.time() - _TickCount64() / 1000

    def hotkeys(self, keys: dict[str, str], pressed: Callable[[str], None]) -> tuple[Callable[[], None], list[str]]:
        names = {n: (name, parse_keys(combo)) for n, (name, combo) in enumerate(keys.items(), 1)}
        taken = [name for name, combo in names.values() if combo is None]
        ready, handle = threading.Event(), [0]

        def listen() -> None:
            # A window belongs to the thread that made it, and only that thread hears its keys.
            def proc(hwnd: int, message: int, wparam: int, lparam: int) -> int:
                if message == WM_HOTKEY and wparam in names:
                    threading.Thread(target=pressed, args=(names[wparam][0],), name="hoard-hub-key", daemon=True).start()
                    return 0
                if message == WM_CLOSE:
                    _DestroyWindow(hwnd)
                    return 0
                if message == WM_DESTROY:
                    _PostQuit(0)
                    return 0
                return _DefWindowProc(hwnd, message, wparam, lparam)

            callback = WNDPROC(proc)
            module = _ModuleHandle(None)
            name = f"HoardHubKeys{threading.get_ident()}"      # its own class: one shared would keep the procedure of a thread that ended
            cls = WNDCLASSW(lpfnWndProc=callback, hInstance=module, lpszClassName=name)
            _RegisterClass(ctypes.byref(cls))
            hwnd = _CreateWindow(0, name, name, 0, 0, 0, 0, 0, None, None, module, None)
            for n, (key, combo) in names.items():
                if combo and not _RegisterHotKey(hwnd, n, combo[0] | 0x4000, combo[1]):
                    taken.append(key)
            handle[0] = hwnd
            ready.set()
            message = w.MSG()
            while _GetMessage(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == WM_HOTKEY and message.hWnd == hwnd:
                    proc(hwnd, WM_HOTKEY, message.wParam, message.lParam)
                    continue
                _DispatchMessage(ctypes.byref(message))
            _UnregisterClass(name, module)

        thread = threading.Thread(target=listen, name="hoard-hub-keys", daemon=True)
        thread.start()
        ready.wait(5)

        def stop() -> None:
            if handle[0]:
                _PostMessage(handle[0], WM_CLOSE, 0, 0)
                thread.join(3)

        return stop, taken


__all__ = ["Win32Layer"]
