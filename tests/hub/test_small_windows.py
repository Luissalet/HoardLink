"""The small windows of an app (``--hoard-window``): one process and one session, each with its name, size and place."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler

from hoard_link.hub import desktop

from ._hub_fakes import _QuietServer, free_port, wait_for
from .test_window_shell import SHELL_MAIN, _fake_shell, _native_dependencies

PAGE = """<!doctype html><title>{0}</title><style>body{{margin:0}}.bar{{height:44px;display:flex}}</style>
<body><div class="bar" data-hoard-titlebar><b>{0}</b></div><p>{1}</p>"""


def test_the_command_names_the_window_and_what_a_pin_opens(tmp_path, monkeypatch):
    folder, _exe = _fake_shell(tmp_path)
    monkeypatch.setenv("HOARD_WINDOW_SHELL", str(folder))
    seen = []

    class Proc:
        pid = 1
    monkeypatch.setattr(desktop, "popen_hidden", lambda cmd, **kw: seen.append(cmd) or Proc())
    desktop.open_window("http://127.0.0.1:1/apps/a", "faustus", str(tmp_path), size=(420, 640), name="Lavadoras", window="miniapp-a", uri="hoard://faustus/miniapp/a")
    desktop.open_window("http://127.0.0.1:1/", "faustus", str(tmp_path), name="Faustus")
    from hoard_link.hub.first_window import relaunch_line
    import base64
    small, main = seen
    pins = [base64.urlsafe_b64decode(a.split("=", 1)[1] + "==").decode() for a in small if a.startswith("--hoard-relaunch=")]
    assert "--hoard-window=miniapp-a" in small and "--hoard-size=420x640" in small
    assert pins == ([relaunch_line("") + ' --uri "hoard://faustus/miniapp/a"'] if sys.platform.startswith("win") else [])
    assert not any(a.startswith("--hoard-window") for a in main)
    assert [a for a in small if "user-data-dir" in a] == [a for a in main if "user-data-dir" in a]      # one session for all of them


def test_small_windows_live_in_the_process_of_their_app(tmp_path):
    exe, playwright = _native_dependencies()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # noqa: D102
            pass

        def do_GET(self):  # noqa: N802
            name = {"/apps/a": "Lavadoras", "/apps/b": "Puntos"}.get(self.path.split("?")[0], "Faustus")
            body = PAGE.format(name, self.headers.get("Cookie") or "no session").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            if self.path == "/apps/a":
                self.send_header("Set-Cookie", "session=1; Path=/")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = _QuietServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base, debug, profile = f"http://127.0.0.1:{server.server_address[1]}", free_port(), tmp_path / "profile"
    env = {k: v for k, v in os.environ.items() if k != "ELECTRON_RUN_AS_NODE"}
    start = tmp_path / "start"                    # the shell itself, and somebody who presses the X of the window whose name is written there
    start.mkdir()
    (start / "package.json").write_text('{"main":"start.cjs"}', encoding="utf-8")
    (start / "start.cjs").write_text(f"""const {{ BaseWindow }} = require('electron'), fs = require('node:fs'), path = require('node:path');
setInterval(() => {{ for (const w of BaseWindow.getAllWindows()) {{ const f = path.join({json.dumps(str(tmp_path))}, 'close ' + w.getTitle()); if (fs.existsSync(f)) {{ fs.unlinkSync(f); w.close(); }} }} }}, 100);
require({json.dumps(str(SHELL_MAIN))});""", encoding="utf-8")

    def launch(path, **extra):
        cmd = [exe, "--no-sandbox", f"--remote-debugging-port={debug}", str(start), f"--hoard-url={base}{path}", "--hoard-id=faustus", f"--user-data-dir={profile}"]
        return subprocess.Popen([*cmd, *(f"--hoard-{k}={v}" for k, v in extra.items())], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    first = launch("/apps/a", window="miniapp-a", name="Lavadoras", size="420x640")
    try:
        with playwright.sync_playwright() as pw:
            def connected():
                try:
                    return pw.chromium.connect_over_cdp(f"http://127.0.0.1:{debug}")
                except Exception:  # noqa: BLE001 - still starting
                    return None
            browser = wait_for(connected, 40, .3)
            assert browser, "the window did not start"

            def shown():
                rows = json.loads(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{debug}/json/list", timeout=5).read())
                return sorted(r["url"].replace(base, "") for r in rows if r["url"].startswith(base))
            assert wait_for(lambda: shown() == ["/apps/a"], 20)
            assert launch("/apps/b", window="miniapp-b", name="Puntos", size="400x500").wait(timeout=30) == 0
            assert wait_for(lambda: shown() == ["/apps/a", "/apps/b"], 20)
            assert launch("/apps/b", window="miniapp-b", name="Puntos", size="400x500").wait(timeout=30) == 0      # it is there already
            assert launch("/", name="Faustus", size="900x700").wait(timeout=30) == 0
            assert wait_for(lambda: shown() == ["/", "/apps/a", "/apps/b"], 20)
            browser.close()
            browser = connected()
            pages = {p.url.replace(base, ""): p for c in browser.contexts for p in c.pages if p.url.startswith(base)}
            assert "session=1" in pages["/apps/b"].inner_text("p") and "session=1" in pages["/"].inner_text("p")
            assert wait_for(lambda: pages["/apps/b"].evaluate("document.documentElement.hasAttribute('data-hoard-joined')"), 10)      # its own bar is the title bar
            wide = pages["/apps/b"].evaluate("[innerWidth, innerHeight]")
            assert abs(wide[0] - 400) < 4 and wide[1] <= 500
            (tmp_path / "close Puntos").touch()
            assert wait_for(lambda: "/apps/b" not in shown(), 10) and first.poll() is None                         # closing one leaves the others
            for name in ("Faustus", "Lavadoras"):                                                                  # and the process goes with its last window
                (tmp_path / f"close {name}").touch()
            assert first.wait(timeout=30) == 0
        place = profile / "small" / "miniapp-b" / "hoard-window.json"
        assert not place.is_file() or json.loads(place.read_text(encoding="utf-8"))["last"]["bounds"]["width"] == 400
    finally:
        if first.poll() is None:
            first.kill()
            first.wait(timeout=30)
        server.shutdown()
