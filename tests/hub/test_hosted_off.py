"""Apps hosted inside another (x-family.absorbed_by): when the host answers that module is switched off, the hosted app
is not running, whatever the host's status code or body says, and «Open by URI» offers the host instead."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hoard_link.hub import tools
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub, hosted_module, module_off
from hoard_link.hub.open_uri import resolve
from hoard_link.hub.procs import Health

from .conftest import free_port, write_manifest


class Host:
    """A host app on one port: its own health, and the module's health under /mod (``module`` decides the answer)."""

    def __init__(self):
        self.module = (200, {"ok": True, "service": "absorbed-guest"})
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D102
                pass

            def do_GET(self):  # noqa: N802
                status, body = outer.module if self.path.startswith("/mod/") else (200, {"service": "host-hoard"})
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.port = free_port()
        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def family(tmp_path):
    host = Host()
    root = tmp_path / "apps"
    write_manifest(root / "Host", "host", host.port)
    guest = write_manifest(root / "Guest", "guest", host.port, service="absorbed-guest", extra={
        "x-family": {"absorbed_by": {"id": "host", "module": "mod", "standalone": False},
                     "open": [{"uri": "hoard://guest/item/{id}", "path": "/items/{id}"}]}})
    raw = json.loads((guest / "faustus-plugin.json").read_text(encoding="utf-8"))
    url = f"http://127.0.0.1:{host.port}/mod"
    raw["app"]["url_default"] = url
    raw["defaults"]["APP_URL"] = url
    (guest / "faustus-plugin.json").write_text(json.dumps(raw), encoding="utf-8")
    hub = Hub(HubConfig(port=free_port(), data_dir=str(tmp_path / "data"), roots=[str(root)], icon_dirs=[],
                        faustus_urls=["http://127.0.0.1:1"], jobs_enabled=False))
    try:
        yield hub, host
    finally:
        hub.close()
        host.stop()


def _states(hub):
    hub.invalidate_snapshot()
    return {a["id"]: a for a in tools.call(hub, "hub_list_apps", {})["apps"]}


@pytest.mark.parametrize("answer", [
    (409, {"error": "module_disabled", "module": "mod"}),
    (409, {"ok": False, "service": "absorbed-guest", "error": "module is off"}),     # names the expected service
    (503, {"error": "Module is off"}),
])
def test_a_switched_off_module_is_not_running(family, answer):
    hub, host = family
    host.module = answer
    status = hub.app_status(hub.get("guest"))
    assert status["state"] == "down" and status["hosted_off"] is True and status["hosted_in"] == "host"
    assert status["module"] == "mod" and status["health"]["state"] == "hosted_off" and not status["stoppable"]
    listed = _states(hub)
    assert listed["guest"]["state"] == "down" and listed["host"]["state"] == "running"
    assert listed["guest"]["hosted_off"] is True and listed["guest"]["hosted_in"] == "host"
    assert "hosted_off" not in listed["host"]


def test_a_module_that_is_on_runs(family):
    hub, host = family
    status = hub.app_status(hub.get("guest"))
    assert status["state"] == "running" and "hosted_off" not in status


def test_open_by_uri_offers_the_host(family):
    hub, host = family
    host.module = (409, {"error": "module_disabled"})
    hub.invalidate_snapshot()
    res = tools.call(hub, "hub_open_uri", {"uri": "hoard://guest/item/7"})
    assert res["reason"] == "module_off" and res["module_off"] and not res["exact"] and res["app"] == "host"
    assert res["action"] == "open" and res["url"] == f"http://127.0.0.1:{host.port}/" and "pattern" not in res
    assert "host" in res["note"]["en"].lower() or "Host" in res["note"]["en"]
    host.module = (200, {"ok": True, "service": "absorbed-guest"})
    hub.invalidate_snapshot()
    res = tools.call(hub, "hub_open_uri", {"uri": "hoard://guest/item/7"})
    assert res["reason"] == "pattern" and res["url"].endswith("/mod/items/7")


def test_knowledge_panel_and_restore_status_see_it(family):
    hub, host = family
    host.module = (409, {"error": "module_disabled"})
    hub.invalidate_snapshot()
    report = hub.facet("knowledge_status").report(fresh=True)
    assert report["hosted"] == [{"id": "guest", "name": "Guest's Hoard", "host": "host", "state": "down",
                                 "module_off": True}]
    not_remembered = hub.facet("app_restore").status()["not_remembered"]
    assert all(row["app"] != "guest" for row in not_remembered)          # not running: nothing to explain


def test_pure_helpers():
    from types import SimpleNamespace
    assert hosted_module(SimpleNamespace(family={"absorbed_by": {"id": "talos", "module": "screen"}})) == ("talos", "screen")
    assert hosted_module(SimpleNamespace(family={"absorbed_by": {"id": "talos"}, "standalone": True})) is None
    assert hosted_module(SimpleNamespace(family={})) is None
    assert module_off(Health("foreign", 409, None, "", {"error": "module_disabled"}))
    assert module_off(Health("healthy", 404, None, "", {"code": "MODULE_OFF"}))
    assert not module_off(Health("healthy", 200, "x", "", {"error": "module is off"}))
    assert not module_off(Health("down"))
    apps = [{"id": "talos", "name": "Talos", "url": "http://t", "state": "running", "launchable": True, "family": {}},
            {"id": "argus", "name": "Argus", "url": "http://t/screen", "state": "down", "hosted_off": True,
             "launchable": False, "family": {"absorbed_by": {"id": "talos", "module": "screen"}}}]
    res = resolve("hoard://argus/shot/1", None, apps)
    assert res["reason"] == "module_off" and res["url"] == "http://t/" and res["action"] == "open"
    apps[0]["state"] = "down"
    assert resolve("hoard://argus/shot/1", None, apps)["action"] == "start"


def test_a_module_follows_its_host_to_the_spark(tmp_path):
    """With the host on a Spark, the module is there too: its calls and its tile use the host's address and its own path."""
    root = tmp_path / "apps"
    write_manifest(root / "Host", "host", free_port())
    write_manifest(root / "Guest", "guest", free_port(), extra={"x-family": {
        "absorbed_by": {"id": "host", "module": "mod", "standalone": False}, "standalone": False}})
    hub = Hub(HubConfig(port=free_port(), data_dir=str(tmp_path / "hubdata"), roots=[str(root)], icon_dirs=[],
                        faustus_urls=["http://127.0.0.1:1"], jobs_enabled=False))
    try:
        guest, host = hub.get("guest"), hub.get("host")
        guest.url = guest.url.rstrip("/") + "/mod"
        assert hub.reachable(guest) is guest                             # here: nothing changes
        hub.placement.remote_app = lambda app_id: ({"state": "running", "where": "Spark3", "detail": "", "checked": 1.0,
                                                    "url": "https://spark.example:5221/products/"} if app_id == "host" else None)
        assert hub.reachable(guest).url == "https://spark.example:5221/mod"
        assert hub.reachable(host).url == "https://spark.example:5221"
        assert hub._on_spark(guest)["where"] == "Spark3" and hub._on_spark(guest)["state"] == "running"
    finally:
        hub.close()
