"""The palette and the tray of the window shell over another program, for real: Electron on a display of its own (Xvfb), the
keys and the pointer from ``xdotool``, something dragged with ``shell/test/xdnd.py``. Runs with ``HOARD_WINDOW_TEST_ELECTRON`` set
to an Electron and a display that nobody is using."""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub
from hoard_link.hub.server import make_server

from .conftest import free_port

SHELL = Path(__file__).resolve().parents[2] / "shell"
ELECTRON = os.environ.get("HOARD_WINDOW_TEST_ELECTRON", "")

pytestmark = [
    pytest.mark.skipif(not (sys.platform.startswith("linux") and ELECTRON and os.environ.get("DISPLAY")), reason="needs an Electron and a display of its own"),
    pytest.mark.skipif(not all(map(shutil.which, ("xdotool", "xclip"))), reason="needs xdotool and xclip"),
]


def until(what, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = what()
        if got:
            return got
        time.sleep(0.05)
    raise AssertionError(f"it did not happen in {seconds} s")


def x(*args) -> str:
    return subprocess.run(["xdotool", *map(str, args)], capture_output=True, text=True).stdout.strip()


def seen() -> list[tuple[int, int]]:
    """The sizes of the small windows that are on the screen."""
    out = []
    for window in x("search", "--onlyvisible", "--name", "^Hoard$").split():
        lines = x("getwindowgeometry", window).splitlines()
        if len(lines) == 3:
            out.append(tuple(int(n) for n in lines[2].split(":")[1].split("x")))
    return out


def shows(width: int) -> bool:
    """One as wide as that is on the screen; without a compositor, X11 counts its shadow too."""
    return any(width <= w < width + 80 for w, _h in seen())


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """A Hub, its window in the background, and another program with the keyboard."""
    monkeypatch.setenv("HOARD_NOTIFY_DRY_RUN", "1")
    data, port = tmp_path / "data", free_port()
    hub = Hub(HubConfig(port=port, data_dir=str(data), roots=[str(tmp_path)], icon_dirs=[], faustus_urls=["http://127.0.0.1:1"], jobs_enabled=False, language="es"))
    server = make_server(hub, port=port)
    threading.Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True).start()
    said = tmp_path / "desk.json"
    said.write_text("{}", encoding="utf-8")
    relaunch = base64.urlsafe_b64encode(f'"{sys.executable}" "{tmp_path / "none.py"}"'.encode()).decode().rstrip("=")
    env = {**os.environ, "HOARD_DESK": str(SHELL / "test" / "desk_x11.py"), "HOARD_DESK_SAYS": str(said), "LC_ALL": "C.UTF-8"}
    log = open(tmp_path / "shell.log", "wb")
    window = subprocess.Popen([ELECTRON, "--no-sandbox", str(SHELL), f"--hoard-url=http://127.0.0.1:{port}", "--hoard-id=_hub", "--hoard-name=Hoard Hub", "--hoard-hidden",
                               f"--user-data-dir={data / 'profiles' / '_hub'}", f"--hoard-relaunch={relaunch}", f"--hoard-icon={SHELL.parent / 'app-icon.png'}", "--lang=es"],
                              env=env, stdout=log, stderr=log)
    other = subprocess.Popen([ELECTRON, "--no-sandbox", str(SHELL / "test" / "other"), f"--user-data-dir={tmp_path / 'other'}"], env=env, stdout=log, stderr=log)
    facet = hub.facet("outside")
    try:
        until(lambda: facet.view()["window"] and x("search", "--onlyvisible", "--name", "^Otro programa$"), 40)
        time.sleep(1.5)                                        # its pages, hidden, take a moment more than its word
        x("search", "--name", "^Otro programa$", "windowactivate", "--sync")
        yield hub, said
    finally:
        for program in (window, other):
            program.terminate()
        for program in (window, other):
            try:
                program.wait(10)
            except subprocess.TimeoutExpired:
                program.kill()
        server.shutdown()
        hub.close()
        log.close()


def in_front() -> str:
    return x("getactivewindow", "getwindowname")


def test_the_key_opens_the_palette_with_what_is_chosen_and_escape_gives_the_keyboard_back(desk):
    hub, said = desk
    said.write_text(json.dumps({"chosen": {"text": "Llamar al taller por la ITV"}}), encoding="utf-8")
    assert in_front() == "Otro programa"
    x("key", "ctrl+alt+k")
    until(lambda: in_front() == "Hoard" and shows(768))
    x("key", "Escape")
    until(lambda: in_front() == "Otro programa" and not seen())
    x("key", "ctrl+alt+k")
    until(lambda: in_front() == "Hoard")
    time.sleep(1.0)
    x("type", "apuntar")
    time.sleep(0.6)
    x("key", "Return")
    entry = until(lambda: next(iter(hub.facet("capture").db.query("SELECT text, source FROM entries")), None))
    assert (entry["text"], entry["source"]) == ("Llamar al taller por la ITV", "shortcut")
    until(lambda: in_front() == "Otro programa")


def test_what_is_dragged_to_the_edge_stays_in_the_tray(desk, tmp_path):
    pytest.importorskip("Xlib")
    sys.path.insert(0, str(SHELL / "test"))
    from xdnd import Drag
    hub, _said = desk
    piece = tmp_path / "pieza ñ.stl"
    piece.write_bytes(b"solid x")
    width, height = map(int, x("getdisplaygeometry").split())
    drag = Drag(os.environ["DISPLAY"])
    x("mousemove", 20, height // 2)
    drag.start({"text/uri-list": (piece.as_uri() + "\r\n").encode()})
    time.sleep(0.15)
    for i in range(1, 21):
        drag.move(20 + (width // 2 - 20) * i // 20, height // 2 + (height // 2 - 10) * i // 20)
    for i in range(24):
        drag.move(width // 2 + i % 3, height - 12)
    assert shows(620)
    for i in range(6):
        drag.move(width // 2 - 30 + i, height - 60)
    assert drag.drop()
    item = until(lambda: next(iter(hub.facet("tray").items()["items"]), None))
    assert (Path(item["path"]).name, item["type"], Path(item["path"]).read_bytes()) == (piece.name, "mesh/stl", b"solid x")
    x("mousemove", 20, 20)
    until(lambda: not seen())


def test_an_agent_can_open_what_waits_when_it_is_asked_for(desk):
    hub, _said = desk
    hub.facet("capture").add({"text": "Una cosa que decidir", "wait": 5})
    assert hub.facet("outside").show({"what": "waiting"}) == {"ok": True, "shown": "waiting"}
    until(lambda: shows(440))
    x("key", "Escape")
    until(lambda: not seen())
