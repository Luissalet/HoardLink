"""Login autostart (Windows Startup folder, a temporary APPDATA here) and
``--profile`` on startup."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest

from hoard_link.hub import __main__ as cli
from hoard_link.hub import autostart, procs
from hoard_link.hub.server import make_server


@pytest.fixture
def windows(monkeypatch, tmp_path):
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    return tmp_path / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def test_install_status_uninstall(windows):
    res = autostart.install("video", repo_dir="C:/apps/Hoard Link", executable="C:/py/python.exe")
    assert res["ok"] and Path(res["path"]) == windows / "Hoard Hub.cmd"
    text = (windows / "Hoard Hub.cmd").read_bytes().decode("utf-8")
    assert text.startswith("@echo off\r\n") and autostart.MARKER in text   # CRLF for cmd.exe
    assert 'cd /d "C:/apps/Hoard Link"' in text
    exe = str(Path("C:/py/python.exe"))                  # C:\py\python.exe on Windows
    assert f'start "" {exe} -m hoard_link.hub --no-window --profile video\r\n' in text
    st = autostart.status()
    assert st["installed"] and st["ours"] and st["profile"] == "video" and st["window"] is False
    assert "installed, headless, profile video" in autostart.describe(st)
    gone = autostart.uninstall()
    assert gone["removed"] and not (windows / "Hoard Hub.cmd").exists()
    assert autostart.uninstall()["removed"] is False
    assert autostart.status()["installed"] is False


def test_pythonw_is_preferred(tmp_path):
    (tmp_path / "python.exe").write_text("")
    (tmp_path / "pythonw.exe").write_text("")
    assert autostart.pythonw(str(tmp_path / "python.exe")).endswith("pythonw.exe")
    (tmp_path / "pythonw.exe").unlink()
    assert autostart.pythonw(str(tmp_path / "python.exe")).endswith("python.exe")


def test_window_mode_and_quoting(windows):
    autostart.install("my profile", window=True, repo_dir="C:/r", executable="C:/Program Files/Py/python.exe")
    text = (windows / "Hoard Hub.cmd").read_bytes().decode("utf-8")
    exe = str(Path("C:/Program Files/Py/python.exe"))
    assert f'start "" "{exe}" -m hoard_link.hub --stay --profile "my profile"\r\n' in text
    assert "\n" not in text.replace("\r\n", "")          # CRLF only
    st = autostart.status()
    assert st["window"] is True and st["profile"] == "my profile"


def test_foreign_startup_file_is_left_alone(windows):
    windows.mkdir(parents=True)
    (windows / "Hoard Hub.cmd").write_text("@echo off\r\necho mine\r\n", encoding="utf-8")
    res = autostart.uninstall()
    assert res["ok"] is False and (windows / "Hoard Hub.cmd").exists()


def test_percent_paths_are_literal_batch_arguments():
    text = autostart.render('C:/literal %TEMP% folder', 'C:/python.exe', ['--data-dir','C:/literal %TEMP% data'])
    assert '%%TEMP%%' in text and 'DisableDelayedExpansion' in text and 'chcp.com" 65001' in text
    with pytest.raises(ValueError):
        autostart.render('C:/bad\npath','python',[])


@pytest.mark.skipif(not sys.platform.startswith('win'), reason='actual Windows batch semantics')
def test_windows_batch_preserves_percent_and_unicode_paths(tmp_path):
    import json, subprocess, time
    folder=tmp_path/'literal %TEMP% á'; folder.mkdir()
    probe=folder/'probe.py'
    probe.write_text("import json,sys\nfrom pathlib import Path\nPath(__file__).with_suffix('.json').write_text(json.dumps(sys.argv[1:]),encoding='utf-8')\n",encoding='utf-8')
    script=tmp_path/'probe.cmd'
    script.write_bytes(autostart.render(str(folder),autostart.pythonw(),[str(probe),'literal %TEMP% á']).encode('utf-8'))
    subprocess.run(['cmd.exe','/d','/c',str(script)],check=True,creationflags=subprocess.CREATE_NO_WINDOW,
                   stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
    for _ in range(100):
        if probe.with_suffix('.json').exists(): break
        time.sleep(.05)
    assert json.loads(probe.with_suffix('.json').read_text(encoding='utf-8')) == ['literal %TEMP% á']


def test_cli_on_windows(windows, capsys, tmp_path, monkeypatch):
    from hoard_link.hub import config

    # Exercise installed-mode command rendering with a fixture repository and Startup folder.
    monkeypatch.setattr(config, "REPO_DIR", tmp_path)
    data_dir = str(tmp_path / "data")
    assert cli.main(["--install-autostart", "--profile", "video", "--data-dir", data_dir]) == 1
    assert not (windows / "Hoard Hub.cmd").exists()
    config.HubConfig(data_dir=data_dir, profiles={"video": {"apps": ["a"]}}).save()
    assert cli.main(["--install-autostart", "--profile", "video", "--data-dir", data_dir]) == 0
    out = capsys.readouterr().out
    assert "installed" in out and "unknown profile" in out
    text = (windows / "Hoard Hub.cmd").read_text(encoding="utf-8")
    assert "--data-dir" in text and "--profile video" in text
    assert cli.main(["--autostart-status", "--data-dir", data_dir]) == 0 and "profile video" in capsys.readouterr().out
    assert cli.main(["--uninstall-autostart", "--data-dir", data_dir]) == 0 and "removed" in capsys.readouterr().out


def test_cli_elsewhere_is_a_clear_no_op(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(autostart, "_is_windows", lambda: False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert cli.main(["--install-autostart"]) == 1
    out = capsys.readouterr().out
    assert "only automated on Windows" in out and "--no-window" in out
    assert not any(tmp_path.iterdir())
    assert cli.main(["--autostart-status"]) == 0
    assert cli.main(["--uninstall-autostart"]) == 0


def test_profile_on_startup(hub, monkeypatch):
    hub.config.profiles = {"p": {"apps": ["launch"]}}
    res = cli._start_profile(hub, "p")
    assert res["ok"], res
    assert cli._start_profile(hub, "nope")["ok"] is False
    hub.stop("launch")


def test_profile_on_second_launch_goes_to_the_running_hub(hub):
    hub.config.profiles = {"p": {"apps": ["launch"]}}
    server = make_server(hub, port=hub.config.port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert cli._start_profile_remote(hub.config.url, "p")["ok"]
        assert cli._start_profile_remote(hub.config.url, "nope")["ok"] is False
    finally:
        server.shutdown()
        hub.stop("launch")


@pytest.mark.parametrize("remote", [False, True], ids=["cold-hub", "running-hub"])
@pytest.mark.parametrize("stopped", ["launch", "profile:p"], ids=["member", "profile"])
def test_startup_profile_preserves_manual_stops(hub, monkeypatch, remote, stopped):
    hub.config.profiles = {"p": {"apps": ["launch"], "commands": [{"name": "worker", "cmd": ["python", "-V"]}]}}
    hub._manual_stop([stopped])
    attempted = []
    commands = []
    monkeypatch.setattr(hub.ports, "prepare", lambda app, *_: attempted.append(app.id) or {"ok": False})
    monkeypatch.setattr(hub.commands, "start", lambda cmd: commands.append(cmd.id) or {"ok": True})

    if remote:
        with make_server(hub, port=hub.config.port) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                result = cli._start_profile_remote(hub.config.url, "p")
            finally:
                server.shutdown()
                thread.join()
    else:
        result = cli._start_profile(hub, "p")

    assert attempted == [] and commands == []
    assert not result["ok"] and "manually stopped" in result["error"]
    assert hub.automation_blocked(stopped)
    stops = Path(hub.config.data_dir, "manual-stops.json")
    assert json.loads(stops.read_text(encoding="utf-8"))["stopped"] == [stopped]

    hub.profile_start("p")
    assert attempted == ["launch"] and commands == ["p--worker"]
    assert not hub.automation_blocked(stopped)
    assert json.loads(stops.read_text(encoding="utf-8"))["stopped"] == []


def test_manifest_opt_out_preserves_explicit_start(hub):
    app = hub.get("launch")
    app.family["auto_start"] = False
    hub.config.profiles = {"p": {"apps": ["launch"]}}
    assert not hub.start("launch", automatic=True)["ok"]
    assert cli._start_profile(hub, "p")["apps"] == []
    assert not any(result.get("app") == "launch" for result in hub.start_all()["results"])
    server = make_server(hub, port=hub.config.port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert cli._start_profile_remote(hub.config.url, "p")["apps"] == []
        assert hub.start("launch")["ok"]
        assert hub.restart("launch", automatic=True)["skipped"]
        assert procs.health(app).state == "healthy"
    finally:
        server.shutdown()
        hub.stop("launch")
