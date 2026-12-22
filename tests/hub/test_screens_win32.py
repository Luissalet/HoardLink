"""The windows layer of «Pantallas» on a real Windows desktop: windows of its own, placed and read back. Nothing of the
person's is touched, but windows do appear for a few seconds, so it only runs where nobody is looking (``HOARD_DESKTOP_TESTS=1``)."""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

if os.name != "nt" or not os.environ.get("HOARD_DESKTOP_TESTS"):
    pytest.skip("needs a Windows desktop of its own (HOARD_DESKTOP_TESTS=1)", allow_module_level=True)

import ctypes
import threading

from hoard_link._process import popen_hidden
from hoard_link.hub import desktop, screens_plan as sp
from hoard_link.hub.screens import ScreensFacet
from hoard_link.hub.screens_layer import MAX, MIN, NORMAL
from hoard_link.hub.screens_win32 import Win32Layer
from hoard_link.hub.server import make_server

from .test_screens import hub  # noqa: F401

user32 = ctypes.WinDLL("user32")
user32.GetForegroundWindow.restype = ctypes.c_void_p
#: An ordinary window with its borders; with ``hang`` it stops answering, as a program that is stuck.
WINDOW = r"""
import ctypes, sys, time
from ctypes import wintypes as w
u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
k.GetModuleHandleW.restype = w.HMODULE
u.CreateWindowExW.restype = w.HWND
u.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD] + [ctypes.c_int] * 4 + [w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
u.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
h = u.CreateWindowExW(0, "STATIC", sys.argv[1], 0x10CF0000, 60, 60, 640, 420, None, None, k.GetModuleHandleW(None), None)
u.ShowWindow(w.HWND(h), 1); u.UpdateWindow(w.HWND(h))
if len(sys.argv) > 2: time.sleep(60)
m = w.MSG()
while u.GetMessageW(ctypes.byref(m), None, 0, 0) > 0: u.TranslateMessage(ctypes.byref(m)); u.DispatchMessageW(ctypes.byref(m))
"""


@pytest.fixture(scope="module")
def layer():
    return Win32Layer()


@pytest.fixture
def window(layer):
    opened = []

    def open_(title, *more):
        process = subprocess.Popen([sys.executable, "-c", WINDOW, title, *more], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        opened.append(process)
        assert until(lambda: find(layer, title)), [w.title for w in layer.windows()]
        time.sleep(.3)
        return find(layer, title)

    yield open_
    for process in opened:
        process.kill()


def find(layer, title):
    return next((w for w in layer.windows() if w.title == title), None)


def until(check, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(.05)
    return bool(check())


def test_the_monitors(layer):
    monitors = layer.monitors()
    assert monitors and sum(m.primary for m in monitors) == 1
    for m in monitors:
        assert m.rect[2] > 0 and m.scale >= 1 and sp.into(m.work, m.rect) == m.work and m.label
    assert sp.signature(monitors) == sp.signature(layer.monitors())
    assert 0 <= layer.idle_s() < 10 ** 7 and layer.boot() < time.time() and layer.full_screen() in (True, False)


def test_a_window_goes_exactly_where_it_is_told_and_takes_no_focus(layer, window):
    front, one = window("Pantallas A"), window("Pantallas B")
    user32.SetForegroundWindow(ctypes.c_void_p(front.handle))
    time.sleep(.2)
    focus = user32.GetForegroundWindow()
    main = next(m for m in layer.monitors() if m.primary)
    for area in ("left", "right", "top", "full", [.1, .2, .5, .4]):
        want = sp.area_rect(main.work, area)
        assert layer.place(one.handle, want)
        assert sp.near(find(layer, "Pantallas B").rect, want, 1), (area, want, find(layer, "Pantallas B").rect)
    assert layer.place(one.handle, main.work, state=MAX) and until(lambda: find(layer, "Pantallas B").state == MAX)
    assert layer.place(one.handle, sp.area_rect(main.work, "left")) and find(layer, "Pantallas B").state == NORMAL
    assert sp.near(find(layer, "Pantallas B").rect, sp.area_rect(main.work, "left"), 1)
    assert layer.minimize(one.handle) and until(lambda: find(layer, "Pantallas B").state == MIN)
    assert layer.place(one.handle, sp.area_rect(main.work, "right"), bottom=True) and find(layer, "Pantallas B").state == NORMAL
    names = [w.title for w in layer.windows() if w.title.startswith("Pantallas")]
    assert names == ["Pantallas A", "Pantallas B"]                    # from the front to the back
    assert user32.GetForegroundWindow() == focus


def test_a_program_that_is_stuck_does_not_stop_the_hub(layer, window):
    stuck = window("Pantallas C", "hang")
    time.sleep(6)                                                      # Windows calls it stuck after five seconds
    start = time.monotonic()
    layer.place(stuck.handle, (0, 0, 300, 300))
    layer.windows()
    assert time.monotonic() - start < 2


def test_the_keys_are_heard_anywhere_and_given_back(layer):
    heard = []
    stop, taken = layer.hotkeys({"place": "Ctrl+Alt+Shift+F9", "bad": "F9"}, heard.append)
    other, also = layer.hotkeys({"again": "Ctrl+Alt+Shift+F9"}, heard.append)
    try:
        assert taken == ["bad"] and also == ["again"]
        for code, up in ((0x11, 0), (0x12, 0), (0x10, 0), (0x78, 0), (0x78, 2), (0x10, 2), (0x12, 2), (0x11, 2)):
            user32.keybd_event(code, 0, up, 0)
        assert until(lambda: heard == ["place"], 5)
    finally:
        stop()
        other()
    free, none = layer.hotkeys({"again": "Ctrl+Alt+Shift+F9"}, heard.append)
    free()
    assert none == []


def test_the_views_and_the_windows_of_a_scene(hub, layer, window, monkeypatch):  # noqa: F811
    """The whole way: the Hub starts the shell, the view lies under every window and takes no focus, and the Hub's own
    window opens and goes to its half."""
    if desktop.find_shell() is None:
        pytest.skip("install the window shell (npm ci in shell/)")
    monkeypatch.setattr(desktop, "popen_hidden", popen_hidden)          # the suite opens no window; this one does, on a desktop of its own, and closes it
    front = window("Pantallas D")
    user32.SetForegroundWindow(ctypes.c_void_p(front.handle))
    time.sleep(.2)
    focus = user32.GetForegroundWindow()
    f = ScreensFacet(hub, layer=layer)
    hub.facets = [f if x.id == "screens" else x for x in hub.facets]
    hub._facets_by_id["screens"] = f
    server = make_server(hub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        f._see()
        main = next(m["id"] for m in f.monitors() if m["primary"])
        f.save({"mode": "todo", "monitors": {main: ["dia"]}, "wait": True})
        panel = f.panels()[0]
        assert until(lambda: panel["title"] in f._panel_windows(layer.windows()), 60), (f._shell_error, [(w.title, w.pid) for w in layer.windows()])
        assert until(lambda: f._sink(layer.windows()) or f._sunk, 5)
        view = f._panel_windows(layer.windows())[panel["title"]]
        assert sp.near(view.rect, tuple(panel["rect"]), 1), (view.rect, panel["rect"])
        order = [w.title for w in layer.windows() if w.title in ("Pantallas D", panel["title"])]
        assert order == ["Pantallas D", panel["title"]]
        assert user32.GetForegroundWindow() == focus and user32.GetWindowLongW(ctypes.c_void_p(view.handle), -20) & 0x08000000
        res = f.show({"what": "mesa", "as": "window", "monitor": main, "area": "left", "wait": True})
        assert res["last"]["errors"] == [] and res["last"]["opened"] == ["mesa"], res["last"]
        rect = sp.area_rect(next(m for m in layer.monitors() if m.primary).work, "left")
        assert sp.near(f._own(layer.windows())["mesa"].rect, rect, 2), (f._own(layer.windows())["mesa"].rect, rect)
        # moved by the hand of a person, it stays there when the mode is placed again
        f._sampled = 0
        f.tick()
        assert layer.place(f._own(layer.windows())["mesa"].handle, (40, 40, 800, 520))
        f._sampled = 0
        f.tick()
        assert f.plan()["steps"][0]["do"] == "stay"
        f.dark(True)
        f.clear({"monitor": main, "wait": True})
        assert until(lambda: not f._panel_windows(layer.windows()), 20)
    finally:
        f.close()
        server.shutdown()
        server.server_close()
        for app in ("_hub", "_panels"):
            desktop.close_windows(app, hub.config.profiles_dir)
