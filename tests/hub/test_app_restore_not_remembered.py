"""``hub_restore_status`` explains every app running now that the Hub does not remember (``not_remembered``)."""
from __future__ import annotations

import sys

from hoard_link.hub import tools
from hoard_link.hub.app_restore import NOT_REMEMBERED
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub

from .conftest import free_port, write_manifest


def _launch(app_id):
    return {"kind": "process", "executable": sys.executable, "argv": ["-c", "pass"], "cwd": f"{{{app_id.upper()}_DIR}}"}


def test_running_apps_outside_the_remembered_set_say_why(tmp_path, monkeypatch):
    root = tmp_path / "apps"
    write_manifest(root / "Baird", "baird", free_port(), launch=_launch("baird"))
    write_manifest(root / "Manual", "manual", free_port(), launch=_launch("manual"),
                   extra={"x-family": {"auto_start": False}})
    write_manifest(root / "Static", "static", free_port())
    write_manifest(root / "Guest", "guest", free_port(), extra={"x-family": {"absorbed_by": {"id": "talos"}}})
    write_manifest(root / "Fresh", "fresh", free_port(), launch=_launch("fresh"))
    write_manifest(root / "Kept", "kept", free_port(), launch=_launch("kept"))
    write_manifest(root / "Stopped", "stopped", free_port(), launch=_launch("stopped"))
    write_manifest(root / "Idle", "idle", free_port(), launch=_launch("idle"))
    hub = Hub(HubConfig(port=free_port(), data_dir=str(tmp_path / "data"), roots=[str(root)], icon_dirs=[],
                        faustus_urls=["http://127.0.0.1:1"], jobs_enabled=False))
    try:
        running = {"baird", "manual", "static", "guest", "fresh", "kept", "stopped"}
        monkeypatch.setattr(hub, "snapshot", lambda: {"apps": [{**a.to_dict(check_icon=False),
                                                                "state": "running" if a.id in running else "down"}
                                                               for a in hub.apps]})
        monkeypatch.setattr(hub.facet("keepalive"), "remembered", lambda: ["kept"])
        monkeypatch.setattr(hub, "automation_blocked", lambda app_id: app_id == "stopped")
        monkeypatch.delenv("HOARD_HUB_KEEP_ALIVE", raising=False)
        status = tools.call(hub, "hub_restore_status", {})
        assert status["remembered"] == ["kept"]
        reasons = {row["app"]: row["reason"] for row in status["not_remembered"]}
        assert reasons == {"baird": "never_builtin", "manual": "manual_only", "static": "not_launchable",
                           "guest": "hosted", "fresh": "not_seen_yet", "stopped": "stopped_by_hand"}
        manual = next(row for row in status["not_remembered"] if row["app"] == "manual")
        assert manual["text"] == {"es": NOT_REMEMBERED["manual_only"][0], "en": NOT_REMEMBERED["manual_only"][1]}
        assert "auto_start: false" in manual["text"]["en"]
        monkeypatch.setenv("HOARD_HUB_KEEP_ALIVE", "0")
        assert {r["app"]: r["reason"] for r in tools.call(hub, "hub_restore_status", {})["not_remembered"]}["fresh"] == "watch_off"
    finally:
        hub.close()