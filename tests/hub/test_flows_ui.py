"""Resume a stored errand through the Hub page and inspect the same result over stdio MCP."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hoard_link.hub import open_uri
from ._hub_fakes import make_hub, serve, ui_url
from .test_flows import Receiver


def _mcp(hub, name, arguments):
    env = dict(os.environ, HOARD_HUB_URL=hub.config.url, HOARD_HUB_AUTOSTART="0",
               HOARD_HUB_TOKEN_FILE=str(Path(hub.config.data_dir) / "mcp-token"))
    messages = [
        {"id": 1, "jsonrpc": "2.0", "method": "initialize",
         "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"id": 2, "jsonrpc": "2.0", "method": "tools/call", "params": {"name": name, "arguments": arguments}},
    ]
    reply = subprocess.run([sys.executable, "-m", "hoard_link.hub.mcp"], env=env, capture_output=True,
                           input="".join(json.dumps(msg) + "\n" for msg in messages).encode(), timeout=30, check=True)
    response = json.loads(reply.stdout.splitlines()[-1])["result"]
    result = json.loads(response["content"][0]["text"])
    assert not response.get("isError"), result
    return result.get("reply", result)


@pytest.mark.parametrize("width", [1440, 390])
def test_hoard_flow_in_today(tmp_path, width, monkeypatch):
    pw = pytest.importorskip("playwright.sync_api")
    a = Receiver("baird", "clip", "recording")
    b = Receiver("writers", "draft", "chapter", delivery=False)
    hub = make_hub(tmp_path, [a.app, b.app])
    hub.get("writers").family["open"] = [{"uri": "hoard://writers/chapter/{id}", "path": "/read/{id}"}]
    shown = []
    monkeypatch.setattr(open_uri, "open_window",
                        lambda url, app_id, *args, **kw: shown.append((app_id, url)) or {"ok": True, "mode": "window"})
    server = serve(hub)
    try:
        # The second receiver wrote but its answer was lost, and it has no receipt lookup.
        origin = {"hash": "#hub/search?q=guion&sel=hoard%3A%2F%2Fbaird%2Frecording%2F1", "view": "search", "label": "guion"}
        steps = [{"id": "clip", "app": "baird", "tool": "clip"},
                 {"id": "draft", "app": "writers", "tool": "draft", "arguments": {"from": {"$result": "clip"}}}]
        b.app.handlers["draft"] = lambda args: (500, {"error": "invalid response after writing"})
        result = _mcp(hub, "hub_flow_begin", {"flow_id": "draft-1", "origin": origin, "steps": steps})
        assert result["completed"] == 1 and result["state"] == "paused", result
        b.app.handlers["draft"] = b.deliver
        with pw.sync_playwright() as p:
            with p.chromium.launch(channel="chrome", headless=True) as browser:
                page = browser.new_page(viewport={"width": width, "height": 900}, locale="es-ES")
                page.set_default_timeout(10000)
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.goto(ui_url(hub, "/#hub/work"))
                panel = page.locator(".hf-panel")
                summary = panel.locator(".hf-summary")
                summary.click()
                panel.locator(".hf-resume").click()
                resend = panel.get_by_role("button", name="Reenviar…")
                resend.click()
                panel.locator(".hf-cancel").click()
                assert len(b.sends("draft")) == 1
                resend.click()
                assert panel.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
                if os.environ.get("HUB_FLOW_SHOTS"):
                    panel.screenshot(path=str(Path(os.environ["HUB_FLOW_SHOTS"]) / f"errands-{width}.png"))
                panel.locator(".hf-confirm").click()
                panel.get_by_text("Encargo completado.").wait_for()
                assert len(b.sends("draft")) == 2 and len(a.sends("clip")) == 1
                assert b.sends("draft")[-1]["arguments"]["from"]["uri"] == "hoard://baird/recording/1"
                panel.get_by_role("button", name="Abrir resultado").last.click()
                page.wait_for_function("() => document.querySelector('hoard-gestures')?.shadowRoot.textContent.includes('Abierto')")
                assert shown[-1][0] == "writers" and shown[-1][1].endswith("/read/1")
                panel.locator(".hf-back").click()
                page.wait_for_function("() => document.querySelector('.sr-q')?.value === 'guion'")
                assert "sel=hoard%3A%2F%2Fbaird" in page.url
                assert not errors
        assert _mcp(hub, "hub_flow_get", {"unfinished": True})["total"] == 0
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        a.app.stop()
        b.app.stop()
