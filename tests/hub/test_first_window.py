"""The Hub's window opens before the Hub is read, and only when this start has one."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from hoard_link.hub import __main__ as hub_main, first_window
from hoard_link.hub.config import HubConfig

SHELL = Path(__file__).resolve().parents[2] / "shell"


@pytest.fixture
def repo(tmp_path):
    """A Hub folder with the shell installed."""
    exe = tmp_path / "shell" / "node_modules" / "electron" / "dist" / "electron.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    (tmp_path / "shell" / "main.cjs").write_text("")
    (tmp_path / "app-icon.png").write_bytes(b"\x89PNG")
    (tmp_path / "data").mkdir()
    return tmp_path


def _plan(repo, *argv, **env):
    return first_window.plan(argv, env, "win32", str(repo))


def test_the_window_of_a_plain_start(repo):
    (repo / "data" / "hub.json").write_text(json.dumps({"window_size": [1500, 900]}), encoding="utf-8")
    got = _plan(repo)
    assert got["url"] == "http://127.0.0.1:8810"
    assert got["cmd"][:2] == [str(repo / "shell" / "node_modules" / "electron" / "dist" / "electron.exe"), str(repo / "shell")]
    assert {"--hoard-id=_hub", "--hoard-name=Hoard Hub", "--hoard-size=1500x900", "--hoard-starting"} <= set(got["cmd"])
    assert f"--user-data-dir={os.path.join(str(repo), 'data', 'profiles', '_hub')}" in got["cmd"]
    line = base64.urlsafe_b64decode(next(a for a in got["cmd"] if a.startswith("--hoard-relaunch=")).split("=", 1)[1]).decode()
    assert line.endswith('relaunch.py"') and "--app" not in line
    assert _plan(repo, "--stay", "--profile", "video") is not None


@pytest.mark.parametrize("argv", [["--no-window"], ["--browser"], ["--native"], ["--install-autostart"], ["--watchdog-status"], ["--port", "9000"], ["--port=9000"], ["--data-dir", "/elsewhere"]])
def test_starts_without_a_window_of_ours(repo, argv):
    assert _plan(repo, *argv) is None


def test_a_start_without_a_window_brings_the_shell_next_to_the_clock(repo):
    got = first_window.plan(["--no-window", "--profile", "video"], {}, "win32", str(repo), beside=True)
    assert "--hoard-hidden" in got["cmd"] and "--hoard-starting" not in got["cmd"]
    assert first_window.plan(["--no-window", "--port", "9000"], {}, "win32", str(repo), beside=True) is None
    assert first_window.plan(["--no-window", "--isolated-unit=x"], {}, "win32", str(repo), beside=True) is None


def test_no_window_without_the_shell_or_when_another_engine_is_chosen(repo):
    assert _plan(repo, HOARD_HUB_WINDOW_ENGINE="chromium") is None
    assert _plan(repo, HOARD_HUB_PORT="9000") is None
    (repo / "data" / "hub.json").write_text('{"window_engine": "chromium"}', encoding="utf-8")
    assert _plan(repo) is None
    (repo / "data" / "hub.json").write_text("not json", encoding="utf-8")
    assert _plan(repo) is not None
    shutil.rmtree(repo / "shell" / "node_modules")
    assert _plan(repo) is None


def test_the_hub_does_not_open_a_second_one(tmp_path, monkeypatch):
    class Opened:
        pid = 4321

    monkeypatch.setattr(first_window, "process", Opened())
    monkeypatch.setattr(hub_main.desktop, "open_window", lambda *a, **k: pytest.fail("there is a window already"))
    assert hub_main._open_own_window(HubConfig(data_dir=str(tmp_path)), "window") == 4321


def test_the_pin_opens_the_window_with_the_standard_library_alone(tmp_path):
    """``relaunch.py`` reads first_window.py by itself: the window does not wait for the package."""
    code = ("import runpy, sys; sys.argv = ['relaunch.py']; ns = runpy.run_path(sys.argv[0] if False else %r); ns['_window_first'](); "
            "import json; print(json.dumps([sorted(m for m in sys.modules if m.startswith('hoard_link')), sys.modules['hoard_link.hub.first_window'].process is None]))"
            % str(Path(first_window.__file__).with_name("relaunch.py")))
    env = {**os.environ, "HOARD_HUB_PORT": "9001"}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60)
    assert json.loads(out.stdout) == [["hoard_link.hub.first_window"], True], out.stderr


def test_window_places_and_glass():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    out = subprocess.run([node, "--test", *map(str, sorted((SHELL / "test").glob("*.test.cjs")))], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert out.returncode == 0, out.stdout[-4000:] + out.stderr[-2000:]
