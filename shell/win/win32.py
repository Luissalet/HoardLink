"""Windows for ``helper.py``, with nothing but ``ctypes``.

What is chosen is asked, never copied: files through the shell's own windows (the tab in front, or the desktop), text
through UI Automation, the way a screen reader does. The clipboard is only read when it is asked for, and never what a
password manager marks as not to be read.
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import POINTER, byref, wintypes as w
from typing import Any, Optional

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32")
ole32 = ctypes.WinDLL("ole32")
oleaut32 = ctypes.WinDLL("oleaut32")
version = ctypes.WinDLL("version")
try:
    dwmapi: Any = ctypes.WinDLL("dwmapi")
except OSError:
    dwmapi = None
PTR = ctypes.c_void_p
HRESULT = ctypes.c_long


class GUID(ctypes.Structure):
    _fields_ = [("a", w.DWORD), ("b", w.WORD), ("c", w.WORD), ("d", ctypes.c_ubyte * 8)]


class VARIANT(ctypes.Structure):
    _fields_ = [("vt", w.WORD), ("r1", w.WORD), ("r2", w.WORD), ("r3", w.WORD), ("value", PTR), ("more", PTR)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("flags", w.DWORD), ("hwndActive", w.HWND), ("hwndFocus", w.HWND), ("hwndCapture", w.HWND),
                ("hwndMenuOwner", w.HWND), ("hwndMoveSize", w.HWND), ("hwndCaret", w.HWND), ("rcCaret", w.RECT)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD), ("dwFlags", w.DWORD), ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("mi", MOUSEINPUT)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT), ("dwFlags", w.DWORD)]


CHILDPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)


def _sign(lib: Any, name: str, result: Any, *args: Any) -> Any:
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, list(args)
    return fn


_Foreground = _sign(user32, "GetForegroundWindow", w.HWND)
_SetForeground = _sign(user32, "SetForegroundWindow", w.BOOL, w.HWND)
_AllowForeground = _sign(user32, "AllowSetForegroundWindow", w.BOOL, w.DWORD)
_BringToTop = _sign(user32, "BringWindowToTop", w.BOOL, w.HWND)
_IsWindow = _sign(user32, "IsWindow", w.BOOL, w.HWND)
_IsVisible = _sign(user32, "IsWindowVisible", w.BOOL, w.HWND)
_IsIconic = _sign(user32, "IsIconic", w.BOOL, w.HWND)
_ThreadProcess = _sign(user32, "GetWindowThreadProcessId", w.DWORD, w.HWND, POINTER(w.DWORD))
_AttachInput = _sign(user32, "AttachThreadInput", w.BOOL, w.DWORD, w.DWORD, w.BOOL)
_ThreadInfo = _sign(user32, "GetGUIThreadInfo", w.BOOL, w.DWORD, POINTER(GUITHREADINFO))
_Text = _sign(user32, "GetWindowTextW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int)
_Class = _sign(user32, "GetClassNameW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int)
_Ancestor = _sign(user32, "GetAncestor", w.HWND, w.HWND, w.UINT)
_FindChild = _sign(user32, "FindWindowExW", w.HWND, w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR)
_EnumChildren = _sign(user32, "EnumChildWindows", w.BOOL, w.HWND, CHILDPROC, w.LPARAM)
_WindowRect = _sign(user32, "GetWindowRect", w.BOOL, w.HWND, POINTER(w.RECT))
_FromPoint = _sign(user32, "WindowFromPoint", w.HWND, w.POINT)
_CursorPos = _sign(user32, "GetCursorPos", w.BOOL, POINTER(w.POINT))
_KeyState = _sign(user32, "GetAsyncKeyState", ctypes.c_short, ctypes.c_int)
_Metric = _sign(user32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
_SendInput = _sign(user32, "SendInput", w.UINT, w.UINT, POINTER(INPUT), ctypes.c_int)
_MonitorOf = _sign(user32, "MonitorFromWindow", w.HMONITOR, w.HWND, w.DWORD)
_MonitorInfo = _sign(user32, "GetMonitorInfoW", w.BOOL, w.HMONITOR, POINTER(MONITORINFO))
_ClipCount = _sign(user32, "GetClipboardSequenceNumber", w.DWORD)
_OpenClip = _sign(user32, "OpenClipboard", w.BOOL, w.HWND)
_CloseClip = _sign(user32, "CloseClipboard", w.BOOL)
_HasFormat = _sign(user32, "IsClipboardFormatAvailable", w.BOOL, w.UINT)
_FormatNamed = _sign(user32, "RegisterClipboardFormatW", w.UINT, w.LPCWSTR)
_ClipData = _sign(user32, "GetClipboardData", w.HANDLE, w.UINT)
_OpenProcess = _sign(kernel32, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
_CloseHandle = _sign(kernel32, "CloseHandle", w.BOOL, w.HANDLE)
_ImageName = _sign(kernel32, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, POINTER(w.DWORD))
_ThisThread = _sign(kernel32, "GetCurrentThreadId", w.DWORD)
_Lock = _sign(kernel32, "GlobalLock", PTR, w.HANDLE)
_Unlock = _sign(kernel32, "GlobalUnlock", w.BOOL, w.HANDLE)
_Size = _sign(kernel32, "GlobalSize", ctypes.c_size_t, w.HANDLE)
_DropFile = _sign(shell32, "DragQueryFileW", w.UINT, w.HANDLE, w.UINT, w.LPWSTR, w.UINT)
_UserState = _sign(shell32, "SHQueryUserNotificationState", HRESULT, POINTER(ctypes.c_int))
_ItemsOf = _sign(shell32, "SHCreateShellItemArrayFromDataObject", HRESULT, PTR, POINTER(GUID), POINTER(PTR))
_CoInit = _sign(ole32, "CoInitializeEx", HRESULT, PTR, w.DWORD)
_CoEnd = _sign(ole32, "CoUninitialize", None)
_CoCreate = _sign(ole32, "CoCreateInstance", HRESULT, POINTER(GUID), PTR, w.DWORD, POINTER(GUID), POINTER(PTR))
_CoFree = _sign(ole32, "CoTaskMemFree", None, PTR)
_ToGuid = _sign(ole32, "CLSIDFromString", HRESULT, w.LPCWSTR, POINTER(GUID))
_StringLen = _sign(oleaut32, "SysStringLen", w.UINT, PTR)
_StringFree = _sign(oleaut32, "SysFreeString", None, PTR)
_ClearVariant = _sign(oleaut32, "VariantClear", HRESULT, POINTER(VARIANT))
_VersionSize = _sign(version, "GetFileVersionInfoSizeW", w.DWORD, w.LPCWSTR, PTR)
_VersionData = _sign(version, "GetFileVersionInfoW", w.BOOL, w.LPCWSTR, w.DWORD, w.DWORD, PTR)
_VersionValue = _sign(version, "VerQueryValueW", w.BOOL, PTR, w.LPCWSTR, POINTER(PTR), POINTER(w.UINT))


def guid(text: str) -> GUID:
    out = GUID()
    if _ToGuid("{" + text + "}", byref(out)) < 0:
        raise ValueError(text)
    return out


CLSID_UIA, IID_UIA = guid("e22ad333-b25f-460c-83d0-0581107395c9"), guid("34723aff-0c9d-49d0-9896-7ab52df8cd8a")      # CUIAutomation8, IUIAutomation2
IID_TEXT = guid("32eba289-3583-42c9-9c59-3b6d9a1e9b6a")
CLSID_WINDOWS, IID_WINDOWS = guid("9ba05972-f6a8-11cf-a442-00a0c90a8f39"), guid("85cb6900-4d95-11cf-960c-0080c7f4ee85")
IID_SERVICES = guid("6d5140c1-7436-11ce-8034-00aa006009fa")
SID_BROWSER, IID_BROWSER = guid("4c96be40-915c-11cf-99d3-00aa004ae837"), guid("000214e2-0000-0000-c000-000000000046")
IID_DATA, IID_ITEMS = guid("0000010e-0000-0000-c000-000000000046"), guid("b63ea76d-1f85-456f-a19c-48159efa858b")
TEXT_PATTERN, VALUE_PROPERTY, DOCUMENT = 10014, 30045, 50030
VT_I4, VT_BSTR = 3, 8
CF_TEXT, CF_DROP, CF_DIB = 13, 15, 8
EXPLORER = {"CabinetWClass", "ExploreWClass"}
DESKTOP = {"Progman", "WorkerW"}
#: Programs that fill a monitor without being a game: the shortcut goes on working over them.
WATCHED = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe", "vivaldi.exe", "vlc.exe", "mpv.exe", "mpc-hc64.exe", "mpc-be64.exe",
           "potplayermini64.exe", "plex.exe", "kodi.exe", "netflix.exe", "applicationframehost.exe", "powerpnt.exe", "acrobat.exe", "sumatrapdf.exe",
           "electron.exe", "explorer.exe", "code.exe", "blender.exe", "obs64.exe", "mstsc.exe", "windowsterminal.exe"}


class Com:
    """One interface of a COM object, let go with the last reference to it."""

    def __init__(self, pointer: Any):
        self.p = PTR(pointer.value if isinstance(pointer, PTR) else pointer)

    def __del__(self) -> None:
        if self.p:
            p, self.p = self.p, PTR()
            ctypes.WINFUNCTYPE(w.ULONG, PTR)(self._method(p, 2))(p)

    @staticmethod
    def _method(p: PTR, index: int) -> int:
        return ctypes.cast(ctypes.cast(p, POINTER(PTR))[0], POINTER(PTR))[index]       # type: ignore[arg-type,return-value]

    def call(self, index: int, *args: Any, types: tuple[Any, ...] = ()) -> int:
        code = ctypes.WINFUNCTYPE(HRESULT, PTR, *types)(self._method(self.p, index))(self.p, *args)
        if code < 0:
            raise OSError(f"0x{code & 0xFFFFFFFF:08x} in method {index}")
        return code

    def out(self, index: int, *args: Any, types: tuple[Any, ...] = ()) -> Optional["Com"]:
        """A method whose last argument receives an interface."""
        got = PTR()
        self.call(index, *args, byref(got), types=(*types, POINTER(PTR)))
        return Com(got) if got else None

    def value(self, index: int, kind: Any) -> Any:
        got = kind()
        self.call(index, byref(got), types=(POINTER(kind),))
        return got.value

    def text(self, index: int, *args: Any, types: tuple[Any, ...] = ()) -> str:
        got = PTR()
        self.call(index, *args, byref(got), types=(*types, POINTER(PTR)))
        if not got:
            return ""
        try:
            return ctypes.wstring_at(got.value, _StringLen(got))                         # type: ignore[arg-type]
        finally:
            _StringFree(got)

    def query(self, iid: GUID) -> "Com":
        found = self.out(0, byref(iid), types=(POINTER(GUID),))
        assert found is not None
        return found

    @classmethod
    def create(cls, clsid: GUID, iid: GUID, where: int = 1) -> "Com":
        got = PTR()
        code = _CoCreate(byref(clsid), None, where, byref(iid), byref(got))
        if code < 0:
            raise OSError(f"0x{code & 0xFFFFFFFF:08x} creating an object")
        return cls(got)


def apart(work: Any, seconds: float = 3.0) -> Any:
    """``work()`` in a thread as the Explorer wants it (an apartment of its own): it does not tell its window to any other
    (0x8001010d, a call that waits for the input). Only plain values come out: what it used is let go in there."""
    got: list[Any] = []
    fell: list[Exception] = []

    def run() -> None:
        _CoInit(None, 2)
        try:
            got.append(work())
        except Exception as exc:  # noqa: BLE001 - told by whoever asked
            fell.append(exc.with_traceback(None))
        finally:
            _CoEnd()
    thread = threading.Thread(target=run, name="hoard-explorer", daemon=True)
    thread.start()
    thread.join(seconds)
    if fell:
        raise fell[0]
    return got[0] if got else []


def _name(fn: Any, handle: Any, size: int) -> str:
    buffer = ctypes.create_unicode_buffer(size)
    fn(handle, buffer, size)
    return buffer.value


def _path_of(pid: int) -> str:
    process = _OpenProcess(0x1000, False, pid)
    if not process:
        return ""
    try:
        size = w.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        return buffer.value if _ImageName(process, 0, buffer, byref(size)) else ""
    finally:
        _CloseHandle(process)


def _exe(pid: int) -> str:
    return os.path.basename(_path_of(pid)).lower()


_known: dict[str, str] = {}


def _described(path: str) -> str:
    """What a program calls itself (the description in its file), as the system shows it."""
    if path and path not in _known:
        _known[path] = ""
        size = _VersionSize(path, None)
        data = ctypes.create_string_buffer(size) if size else None
        at, length = PTR(), w.UINT(0)
        if data is not None and _VersionData(path, 0, size, data) and _VersionValue(data, "\\VarFileInfo\\Translation", byref(at), byref(length)) and length.value >= 4:
            speech, page = ctypes.cast(at, POINTER(w.WORD))[0], ctypes.cast(at, POINTER(w.WORD))[1]
            if _VersionValue(data, f"\\StringFileInfo\\{speech:04x}{page:04x}\\FileDescription", byref(at), byref(length)) and length.value:
                _known[path] = ctypes.wstring_at(at).strip()[:60]
    return _known.get(path, "")


def _dropped(handle: Any, most: int = 200) -> list[str]:
    out = []
    for i in range(min(_DropFile(handle, 0xFFFFFFFF, None, 0), most)):
        buffer = ctypes.create_unicode_buffer(_DropFile(handle, i, None, 0) + 1)
        _DropFile(handle, i, buffer, len(buffer))
        out.append(buffer.value)
    return out


def desk(base: type) -> Any:                                 # noqa: C901 - one class, made here because helper.py is run as a file
    class Windows(base):                                     # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            try:
                user32.SetProcessDpiAwarenessContext(PTR(-4))      # every number is a real pixel
            except (AttributeError, OSError):
                pass
            self.uia: Optional[Com] = None
            self.button = 2 if _Metric(23) else 1             # the main button of who has them swapped

        def prepare(self) -> None:
            _CoInit(None, 0)
            self.uia = Com.create(CLSID_UIA, IID_UIA)
            # Asking never moves the focus, and a program that does not answer is not waited for.
            for method, value, kind in ((59, 0, w.BOOL), (61, 400, w.DWORD), (63, 400, w.DWORD)):
                try:
                    self.uia.call(method, value, types=(kind,))
                except OSError:
                    pass
            self.uia.out(5)                                   # the first question is the slow one

        # -- the window in front, and what has the focus in it
        def front(self) -> dict[str, Any]:
            window = _Foreground()
            if not window:
                return {}
            pid = w.DWORD(0)
            thread = _ThreadProcess(window, byref(pid))
            info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
            _ThreadInfo(thread, byref(info))
            cls, r = _name(_Class, window, 128), w.RECT()
            _WindowRect(window, byref(r))
            return {"window": window, "pid": pid.value, "exe": _exe(pid.value), "title": _name(_Text, window, 300), "class": cls,
                    "rect": [r.left, r.top, r.right, r.bottom] if not _IsIconic(window) else [],
                    "kind": "files" if cls in EXPLORER else "desktop" if cls in DESKTOP else "", "focus": info.hwndFocus or 0}

        def focus(self, front: dict[str, Any]) -> Any:
            return self.uia.out(8) if self.uia and front.get("kind") == "" else None

        def chosen(self, front: dict[str, Any], focused: Any, limit: int) -> dict[str, Any]:
            if front.get("kind"):
                paths = apart(lambda: self._files(front))
                got = {"paths": paths[:200], "more": len(paths) > 200} if paths else {}
            else:
                got = self._words(front, focused, limit)
            return {**got, "program": _described(_path_of(front["pid"]))} if front.get("pid") else got

        def _words(self, front: dict[str, Any], focused: Any, limit: int) -> dict[str, Any]:
            """The chosen text; in a browser with none, the page that is open (``url`` and ``title`` alone)."""
            if focused is not None and front.get("shell") and focused.value(20, ctypes.c_int) == front["shell"]:
                focused = None                                # that program was slow, and what has the focus by now is our own window
            shows_pages = str(front.get("class") or "").startswith(("Chrome_WidgetWin", "MozillaWindow"))
            for turn in range(3 if shows_pages else 2):
                if turn:
                    # A browser starts telling what it shows the first time somebody asks: ask its page again. Any other program, the
                    # part of it that had the focus.
                    if shows_pages:
                        time.sleep(0.06 + (turn - 1) * 0.12)
                    part = self._page(front["window"]) if shows_pages else front.get("focus")
                    focused = self.uia.out(6, part, types=(w.HWND,)) if part and self.uia else focused
                got = self._text(focused, limit)
                if got:
                    return got
            return self._source(focused) if shows_pages and focused is not None else {}

        @staticmethod
        def _page(window: int) -> int:
            """The window of the page a browser shows, the largest one."""
            found: list[tuple[int, int]] = []

            def each(child: int, _data: int) -> int:
                if _IsVisible(child) and _name(_Class, child, 64) == "Chrome_RenderWidgetHostHWND":
                    r = w.RECT()
                    _WindowRect(child, byref(r))
                    found.append(((r.right - r.left) * (r.bottom - r.top), child))
                return 1

            _EnumChildren(window, CHILDPROC(each), 0)
            return max(found)[1] if found else 0

        def _text(self, element: Any, limit: int) -> dict[str, Any]:
            """The text chosen in an element or in what holds it."""
            walker = None
            for _ in range(8):
                if element is None:
                    return {}
                if element.value(35, w.BOOL):                 # a password
                    return {}
                pattern = element.out(14, TEXT_PATTERN, byref(IID_TEXT), types=(ctypes.c_int, POINTER(GUID)))
                if pattern is not None:
                    ranges = pattern.out(5)
                    parts = []
                    for i in range(min(ranges.value(3, ctypes.c_int), 20) if ranges else 0):
                        piece = ranges.out(4, i, types=(ctypes.c_int,))
                        if piece is not None:
                            parts.append(piece.text(12, limit + 1, types=(ctypes.c_int,)))
                    text = "\n".join(p for p in parts if p.strip()).replace("\r\n", "\n").replace("\r", "\n").replace("\ufffc", "")
                    if text.strip():
                        out: dict[str, Any] = {"text": text[:limit], "more": len(text) > limit}
                        out.update(self._source(element))
                        return out
                walker = walker or (self.uia.out(16) if self.uia else None)
                element = walker.out(3, element.p, types=(PTR,)) if walker else None
            return {}

        def _source(self, element: Any) -> dict[str, Any]:
            """The address and the title of the page a text was chosen in, when it is a page."""
            walker = self.uia.out(16) if self.uia else None
            for _ in range(40):
                if element is None or walker is None:
                    return {}
                if element.value(21, ctypes.c_int) == DOCUMENT:
                    got = VARIANT()
                    element.call(10, VALUE_PROPERTY, byref(got), types=(ctypes.c_int, POINTER(VARIANT)))
                    try:
                        url = ctypes.wstring_at(got.value, _StringLen(PTR(got.value))) if got.vt == VT_BSTR and got.value else ""
                    finally:
                        _ClearVariant(byref(got))
                    return {"url": url[:2000], "title": element.text(23)[:300]} if url.startswith(("http://", "https://")) else {}
                element = walker.out(3, element.p, types=(PTR,))
            return {}

        # -- the files chosen in the Explorer
        def _files(self, front: dict[str, Any]) -> list[str]:
            windows = Com.create(CLSID_WINDOWS, IID_WINDOWS, 21)       # in any server
            if front["kind"] == "desktop":
                where, nothing, handle, got = VARIANT(vt=VT_I4), VARIANT(), ctypes.c_long(), PTR()
                windows.call(15, byref(where), byref(nothing), 8, byref(handle), 1, byref(got),
                             types=(POINTER(VARIANT), POINTER(VARIANT), ctypes.c_int, POINTER(ctypes.c_long), ctypes.c_int, POINTER(PTR)))
                browser = self._browser(Com(got)) if got else None
                return self._items(browser) if browser else []
            tab = _FindChild(front["window"], None, "ShellTabWindowClass", None)      # the first is the one in front
            spare = None
            for i in range(windows.value(7, ctypes.c_long)):
                shown = windows.out(8, VARIANT(vt=VT_I4, value=i), types=(VARIANT,))
                browser = self._browser(shown) if shown else None
                if browser is None:
                    continue
                own = browser.value(3, w.HWND)
                if _Ancestor(own, 2) != front["window"]:
                    continue
                if not tab or own == tab:
                    return self._items(browser)
                spare = spare or browser
            return self._items(spare) if spare else []

        @staticmethod
        def _browser(shown: Com) -> Optional[Com]:
            try:
                return shown.query(IID_SERVICES).out(3, byref(SID_BROWSER), byref(IID_BROWSER), types=(POINTER(GUID), POINTER(GUID)))
            except OSError:                                    # a window that is not a folder
                return None

        @staticmethod
        def _items(browser: Com) -> list[str]:
            view = browser.out(15)
            if view is None:
                return []
            try:
                data = view.out(15, 1, byref(IID_DATA), types=(w.UINT, POINTER(GUID)))
            except OSError:                                    # nothing is chosen
                return []
            got = PTR()
            if data is None or _ItemsOf(data.p, byref(IID_ITEMS), byref(got)) < 0 or not got:
                return []
            items, out = Com(got), []
            for i in range(min(items.value(7, w.DWORD), 200)):
                item, name = items.out(8, i, types=(w.DWORD,)), PTR()
                try:
                    item.call(5, 0x80058000, byref(name), types=(w.DWORD, POINTER(PTR)))      # type: ignore[union-attr]
                except OSError:                                # the bin, a printer: not a file
                    continue
                out.append(ctypes.wstring_at(name.value))      # type: ignore[arg-type]
                _CoFree(name)
            return out

        # -- the focus
        @staticmethod
        def _nudge() -> None:
            """The system lets the last program that had input choose the window in front: an input that moves nothing."""
            nothing = INPUT(type=0)
            _SendInput(1, byref(nothing), ctypes.sizeof(INPUT))

        def back(self, front: dict[str, Any]) -> bool:
            return self.bring(int(front.get("window") or 0))

        def bring(self, window: int) -> bool:
            if not window or not _IsWindow(window) or _IsIconic(window):
                return False
            if _Foreground() == window:
                return True
            for turn in range(3):
                if turn == 1:
                    self._nudge()
                other = _ThreadProcess(_Foreground(), None) if turn == 2 else 0
                me = _ThisThread()
                joined = bool(other) and other != me and _AttachInput(me, other, True)
                try:
                    if joined:
                        _BringToTop(window)
                    _SetForeground(window)
                finally:
                    if joined:
                        _AttachInput(me, other, False)
                if _Foreground() == window:
                    return True
            return False

        def kin(self, window: int) -> bool:
            pids = w.DWORD(0), w.DWORD(0)
            for one, pid in zip((window, _Foreground()), pids):
                _ThreadProcess(one, byref(pid))
            mine, front = (_path_of(p.value) for p in pids)
            return bool(mine) and mine == front

        def allow(self) -> None:
            self._nudge()
            _AllowForeground(0xFFFFFFFF)

        def dress(self, window: int) -> None:
            if dwmapi is not None and window:
                yes = w.BOOL(True)
                dwmapi.DwmSetWindowAttribute(w.HWND(window), 3, byref(yes), 4)       # DWMWA_TRANSITIONS_FORCEDISABLED

        # -- the pointer and the screen
        def pointer(self) -> tuple[int, int, bool]:
            p = w.POINT()
            _CursorPos(byref(p))
            return p.x, p.y, bool(_KeyState(self.button) & 0x8000)

        def moving(self) -> bool:
            info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
            return bool(_ThreadInfo(_ThreadProcess(_Foreground(), None), byref(info)) and info.flags & 2)

        def over(self, x: int, y: int, program: str) -> bool:
            pid = w.DWORD(0)
            _ThreadProcess(_FromPoint(w.POINT(x, y)), byref(pid))
            return os.path.normcase(_path_of(pid.value)) == os.path.normcase(program)

        def full(self) -> bool:
            state = ctypes.c_int(0)
            if _UserState(byref(state)) != 0 or state.value not in (2, 3):
                return False
            if state.value == 3:                              # a game that owns the screen
                return True
            window, pid = _Foreground(), w.DWORD(0)
            _ThreadProcess(window, byref(pid))
            info, r = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO)), w.RECT()
            if not _MonitorInfo(_MonitorOf(window, 2), byref(info)) or not _WindowRect(window, byref(r)):
                return False
            m = info.rcMonitor
            return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom and _exe(pid.value) not in WATCHED

        # -- what was copied
        def copies(self) -> int:
            return int(_ClipCount())

        def clip(self) -> dict[str, Any]:
            if any(_HasFormat(_FormatNamed(name)) for name in ("ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore")):
                return {}
            for _ in range(5):
                if _OpenClip(None):
                    break
                time.sleep(0.02)
            else:
                return {}
            try:
                history = _FormatNamed("CanIncludeInClipboardHistory")
                if _HasFormat(history):
                    handle = _ClipData(history)
                    at = _Lock(handle) if handle and _Size(handle) >= 4 else None
                    if at:
                        allowed = ctypes.cast(at, POINTER(w.DWORD))[0]
                        _Unlock(handle)
                        if not allowed:
                            return {}
                if _HasFormat(CF_DROP):
                    paths = _dropped(_ClipData(CF_DROP))
                    return {"paths": paths} if paths else {}
                if _HasFormat(CF_TEXT):
                    handle = _ClipData(CF_TEXT)
                    at = _Lock(handle) if handle else None
                    if at:
                        try:
                            text = ctypes.wstring_at(at, _Size(handle) // 2).split("\0", 1)[0].replace("\r\n", "\n")
                        finally:
                            _Unlock(handle)
                        return {"text": text[:20000], "more": len(text) > 20000} if text.strip() else {}
                return {"image": True} if _HasFormat(CF_DIB) else {}
            finally:
                _CloseClip()

    return Windows()
