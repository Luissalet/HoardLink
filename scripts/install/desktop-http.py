"""QA adapter for the installed HTTP lifecycle, backed by owned fixture jobs."""

from dataclasses import replace
import json
import os
from pathlib import Path
from threading import local
from time import monotonic, sleep

from hoard_link.hub import contract, isolated_apps
from hoard_link.hub.core import Hub
from hoard_link.hub.isolation import passive_error


def install(file):
    profile = Path(file).resolve(strict=True)
    fixtures = json.loads(profile.read_text(encoding="utf-8"))
    pending = local()
    port_selector = "free_loopback_ports" if hasattr(isolated_apps, "free_loopback_ports") else "_free_ports"
    free_ports = getattr(isolated_apps, port_selector)
    start, stop, tools = Hub.start, Hub.stop, Hub.app_tools

    def fixture(hub, app_id):
        row = fixtures.get(app_id)
        if not row or not hub.config.isolated or hub.config.validate_isolation() != profile.parent:
            return None
        app = hub.get(app_id)
        if not app or Path(app.folder).resolve() != profile.parent / "apps" / app_id:
            return None
        return app, row

    def ports(count, *, exclude=()):
        port = getattr(pending, "port", None)
        if port is None:
            return free_ports(count, exclude=exclude)
        if (count != 1 or port in exclude or not 1024 <= port <= 65535
                or port in {8810, 5253, 5191, 5232, 5220, 8815, 59018}):
            raise ValueError("Invalid HTTP fixture port")
        return (port,)

    def active(hub, app_id):
        manager = hub.facet("instances").isolated
        with manager._lock:
            ident = next((key for key, row in manager._rows.items()
                          if row.app.id == app_id and manager._describe(key, row)["state"] == "running"), None)
            return manager, ident, manager._rows.get(ident)

    def external(app, settings):
        data = profile.parent / "retained-app"
        return replace(app, url=f"http://127.0.0.1:{settings['port']}", token_file=str(data / "mcp-token"))

    def start_fixture(hub, app_id, wait=True, *, automatic=False):
        match = fixture(hub, app_id)
        if not match:
            return start(hub, app_id, wait=wait, automatic=automatic)
        if automatic or not wait:
            return passive_error()
        app, port = match
        if isinstance(port, dict):
            marker = profile.parent / "retained-start"
            if marker.exists():
                return {"ok": False, "error": "The retained fixture must never be restarted"}
            marker.touch(exist_ok=False)
            probe = contract.call_app(external(app, port), "installation_revision", {}, shared_only=True)
            return {"ok": probe["ok"], "pid": probe.get("result", {}).get("pid")}
        fault = profile.parent / "fail-after-patch"
        if app_id == "cyrano" and fault.is_file():
            fault.rename(profile.parent / "fault-triggered")
            (profile.parent / "fault-pid").write_text(str(os.getpid()), encoding="ascii")
            os._exit(93)
        manager, ident, row = active(hub, app_id)
        if row is None:
            pending.port = port
            try:
                result = manager.manage({"action": "start", "app": app_id, "worktree": app.folder})
            finally:
                del pending.port
            if not result.get("ok"):
                return result
            ident = result["instance"]["id"]
            row = manager._rows[ident]
        end = monotonic() + 15
        while row.process.running() and monotonic() < end:
            if contract.read_token(row.app.token_file):
                answer = contract.call_app(row.app, "installation_revision", {}, timeout=0.5, shared_only=True)
                if answer.get("ok"):
                    return {"ok": True, "app": app_id, "pid": answer["result"]["pid"], "ready": True}
            sleep(0.1)
        manager.manage({"action": "stop", "instance_id": ident})
        return {"ok": False, "app": app_id, "error": "Fixture did not become ready"}

    def stop_fixture(hub, app_id):
        match = fixture(hub, app_id)
        if not match:
            return stop(hub, app_id)
        if isinstance(match[1], dict):
            return {"ok": False, "error": "The retained fixture must never be stopped by the installer"}
        manager, ident, row = active(hub, app_id)
        if not row:
            return {"ok": True, "app": app_id, "detail": "not running"}
        return manager.manage({"action": "stop", "instance_id": ident})

    def fixture_tools(hub, app_id):
        match = fixture(hub, app_id)
        if not match:
            return tools(hub, app_id)
        if isinstance(match[1], dict):
            return contract.app_tools(external(*match))
        _, _, row = active(hub, app_id)
        if not row:
            return {"ok": False, "app": app_id, "error": "Fixture not running"}
        return contract.app_tools(row.app)

    setattr(isolated_apps, port_selector, ports)
    Hub.start, Hub.stop, Hub.app_tools = start_fixture, stop_fixture, fixture_tools
