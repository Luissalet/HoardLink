from __future__ import annotations

import io
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from hoard_link.hub import SERVICE
from hoard_link.hub import procs, tools
from hoard_link.hub.server import make_server


def _http(url: str, body=None, headers=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method or ("POST" if data is not None else "GET"),
                                 headers={"Content-Type": "application/json", **(headers or {})})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"null")


def _observed_app(url, path):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        status, body = _http(url + path)
        if status != 200 or body.get("status_checked_at") is not None:
            return status, body
        time.sleep(0.05)
    pytest.fail(f"No app status sample published for {path}")


@pytest.fixture
def served(hub):
    server = make_server(hub, port=hub.config.port)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield hub, hub.config.url
    server.shutdown()


# ---- core ------------------------------------------------------------------

def test_snapshot_states(hub):
    snap = hub.snapshot()
    by = {a["id"]: a for a in snap["apps"]}
    assert by["fake"]["state"] == "running" and by["fake"]["health"]["service"] == "fake-hoard"
    assert by["dead"]["state"] == "down" and by["dead"]["process"] is None
    assert by["launch"]["state"] == "down"
    assert snap["counts"]["running"] == 1
    assert snap["faustus"]["reachable"] is False


def test_foreign_port_is_not_ours(hub, family, tmp_path):
    from .conftest import write_manifest
    # A manifest claiming the fake server's port under another service name.
    write_manifest(family["root"] / "Impostor", "impostor", family["fake_port"], service="other-hoard")
    hub.rescan()
    st = hub.app_status(hub.get("impostor"))
    assert st["state"] == "foreign" and st["stoppable"] is False
    assert hub.stop("impostor")["ok"] is False


def test_start_stop_launchable(hub, family):
    res = hub.start("launch")
    assert res["ok"] and res.get("ready"), res
    st = hub.app_status(hub.get("launch"))
    assert st["state"] == "running" and st["process"]["pid"]
    again = hub.start("launch")
    assert again.get("already")
    log = hub.log_tail("launch")
    assert log["ok"] and any("hoard-hub start" in line for line in log["lines"])
    stopped = hub.stop("launch")
    assert stopped["ok"] and st["process"]["pid"] in stopped["stopped"]
    time.sleep(0.3)
    assert hub.app_status(hub.get("launch"))["state"] == "down"
    assert hub.stop("launch")["detail"] == "not running"


@pytest.mark.parametrize("app_id", ["launch-env", "writer"])
def test_started_app_gets_hub_url_without_master_credentials(hub, family, tmp_path, monkeypatch, app_id):
    from hoard_link.hub import registry

    from .conftest import free_port, write_manifest

    script = tmp_path / "capture_launch_env.py"
    script.write_text(
        "import json, os, pathlib, sys\n"
        "env = {key.upper(): value for key, value in os.environ.items()}\n"
        "destination = pathlib.Path(sys.argv[1])\n"
        "temp = destination.with_suffix('.tmp')\n"
        "temp.write_text(json.dumps({\n"
        "    'url': env.get('HOARD_HUB_URL'), 'hub_data': env.get('HOARD_HUB_DATA_DIR'),\n"
        "    'writer_url': env.get('WRITER_HUB_URL'),\n"
        "    'master_file': 'HOARD_HUB_TOKEN_FILE' in env, 'master_value': 'HOARD_HUB_TOKEN' in env,\n"
        "    'app_token_file': env.get('QA_APP_TOKEN_FILE'),\n"
        "}), encoding='utf-8')\n"
        "temp.replace(destination)\n",
        encoding="utf-8",
    )
    captured = tmp_path / "env.json"
    own_token_file = str(tmp_path / "app-token")
    monkeypatch.setenv("HOARD_HUB_URL", "http://127.0.0.1:9")
    monkeypatch.delenv("WRITER_HUB_URL", raising=False)
    monkeypatch.setenv("HOARD_HUB_TOKEN_FILE", hub.config.token_file)
    monkeypatch.setenv("HOARD_HUB_TOKEN", "synthetic-inherited-token")
    monkeypatch.setenv("HOARD_HUB_DATA_DIR", str(tmp_path / "inherited"))
    folder = family["root"] / app_id
    if app_id == "writer":
        # Use a disposable executable in place of the Writer source launcher.
        monkeypatch.setattr(registry, "_writer_source", lambda app: Path(app.folder) == folder)
        monkeypatch.delenv("WH_AIBRIDGE_PORT", raising=False)
        monkeypatch.setenv("WH_USER_DATA_DIR", str(tmp_path / "writer-profile"))
    write_manifest(folder, app_id, free_port(), launch={
        "kind": "process", "executable": sys.executable,
        "argv": [str(script), str(captured)], "cwd": str(folder),
        "env": {"QA_APP_TOKEN_FILE": own_token_file,
                "hoard_hub_token_file": "synthetic-manifest-master-path"},
    })
    hub.rescan()

    result = hub.start(app_id, wait=False)
    assert result["ok"], result
    deadline = time.monotonic() + 10
    while not captured.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert json.loads(captured.read_text(encoding="utf-8")) == {
        "url": hub.config.url,
        "writer_url": hub.config.url if app_id == "writer" else None,
        "hub_data": hub.config.data_dir if app_id == "writer" else str(tmp_path / "inherited"),
        "master_file": False,
        "master_value": False,
        "app_token_file": own_token_file,
    }


def test_start_refuses_unlaunchable_and_unknown(hub):
    assert hub.start("dead")["ok"] is False
    assert "unknown app" in hub.start("nope")["error"]
    assert hub.open("dead")["ok"] is False


def test_terminate_tree_protects_itself():
    import os
    assert procs.terminate_tree(os.getpid())["ok"] is False


def test_tool_catalogue_first_lines_are_short():
    for tool in tools.catalogue():
        first = tool["description"].splitlines()[0]
        assert len(first) <= 110, (tool["name"], len(first))
        assert tool["inputSchema"]["type"] == "object"


def test_tools_call_roundtrip(hub):
    out = tools.call(hub, "hub_list_apps", {})
    assert {a["id"] for a in out["apps"]} == {"fake", "dead", "launch"}
    assert tools.call(hub, "hub_app_status", {"app": "fake"})["state"] == "running"
    assert tools.call(hub, "nope", {})["ok"] is False
    assert tools.call(hub, "hub_rescan", {})["ok"]


# ---- http ------------------------------------------------------------------

def test_health_and_ui(served):
    hub, url = served
    status, body = _http(url + "/api/health")
    assert status == 200 and body["service"] == SERVICE
    req = urllib.request.Request(url + "/")
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as resp:
        html = resp.read().decode()
    assert "Hoard Hub" in html and "/ui/shell.js" in html
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url + "/ui/shell.js", timeout=5) as resp:
        assert "'app.js'" in resp.read().decode()  # the page loads the other screens when they are asked for
    req = urllib.request.Request(url + "/api/apps/fake/icon")
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as resp:
        assert resp.headers["Content-Type"].startswith("image/png")
    req = urllib.request.Request(url + "/api/apps/dead/icon")  # has an icon too; a missing one falls back
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as resp:
        assert resp.status == 200


def test_replaced_icon_gets_revision_and_removed_icon_serves_fallback(served):
    hub, url = served
    app = hub.get("fake")
    icon = Path(app.icon_path)
    old_revision = app.to_dict()["icon_revision"]
    before = icon.stat()
    replacement = b"replacement png payload"
    icon.write_bytes(replacement)
    os.utime(icon, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
    new_revision = app.to_dict()["icon_revision"]
    assert new_revision and new_revision != old_revision
    req = urllib.request.Request(url + f"/api/apps/fake/icon?available=1&revision={new_revision}")
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as response:
        assert response.status == 200 and response.read() == replacement
        assert response.headers["Cache-Control"] == "max-age=3600"

    icon.unlink()
    assert app.to_dict()["icon_revision"] is None and app.to_dict()["has_icon"] is False
    req = urllib.request.Request(url + "/api/apps/fake/icon?available=0&revision=missing")
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as response:
        assert response.status == 200 and b"<svg" in response.read()


def test_app_icon_thumbnail_preserves_the_original_and_revalidates_its_revision(served):
    image = pytest.importorskip("PIL.Image")
    hub, url = served
    app = hub.get("fake")
    icon = Path(app.icon_path)
    image.new("RGBA", (512, 256), (220, 100, 40, 120)).save(icon)
    original = icon.read_bytes()
    route = url + "/api/apps/fake/icon"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(route, timeout=5) as response:
        assert response.read() == original
    thumb = route + "?size=128&revision=" + app.icon_revision
    with opener.open(thumb, timeout=5) as response:
        etag = response.headers["ETag"]
        assert "immutable" in response.headers["Cache-Control"]
        with image.open(io.BytesIO(response.read())) as resized:
            assert resized.size == (128, 64) and resized.getpixel((0, 0))[-1] == 120
    with pytest.raises(urllib.error.HTTPError) as unchanged:
        opener.open(urllib.request.Request(thumb, headers={"If-None-Match": etag}), timeout=5)
    assert unchanged.value.code == 304
    unchanged.value.close()
    before = icon.stat()
    image.new("RGB", (512, 256), "blue").save(icon)
    os.utime(icon, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
    with opener.open(route + "?size=128", timeout=5) as response:
        assert response.headers["ETag"] != etag
        with image.open(io.BytesIO(response.read())) as resized:
            assert resized.getpixel((0, 0)) == (0, 0, 255)


def test_api_apps_and_actions(served):
    hub, url = served
    status, snap = _http(url + "/api/apps")
    assert status == 200 and {a["id"] for a in snap["apps"]} == {"fake", "dead", "launch"}
    status, one = _observed_app(url, "/api/apps/fake")
    assert status == 200 and one["state"] == "running"
    assert _http(url + "/api/apps/nope")[0] == 404
    status, res = _http(url + "/api/apps/launch/start", {})
    assert status == 200 and res["ok"], res
    status, res = _http(url + "/api/apps/launch/log?lines=5")
    assert status == 200 and res["lines"]
    status, res = _http(url + "/api/apps/launch/stop", {})
    assert status == 200 and res["ok"]
    status, res = _http(url + "/api/apps/dead/start", {})
    assert status == 409 and res["ok"] is False
    status, res = _http(url + "/api/apps/fake/bogus", {})
    assert status == 404


def test_cross_site_and_agent_token(served):
    hub, url = served
    status, _ = _http(url + "/api/apps/launch/start", {}, headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors"})
    assert status == 403
    status, _ = _http(url + "/api/apps", headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors"})
    assert status == 403
    status, _ = _http(url + "/api/agent/tools")
    assert status == 401
    status, body = _http(url + "/api/agent/tools", headers={"Authorization": "Bearer " + hub.token})
    assert status == 200 and any(t["name"] == "hub_list_apps" for t in body["tools"])
    status, body = _http(url + "/api/agent/call", {"tool": "hub_list_apps", "arguments": {}},
                         headers={"Authorization": "Bearer " + hub.token})
    assert status == 200 and body["ok"] and body["result"]["counts"]["total"] == 3
    status, body = _http(url + "/api/agent/call", {"tool": "hub_start_app", "arguments": {"app": "dead"}},
                         headers={"Authorization": "Bearer " + hub.token})
    assert status == 400 and body["ok"] is False


def test_token_persists(hub):
    from hoard_link.hub.core import Hub
    other = Hub(hub.config)
    assert other.token == hub.token


def test_config_roundtrip(tmp_path):
    from hoard_link.hub.config import HubConfig
    cfg = HubConfig(data_dir=str(tmp_path), roots=["/a"], browser="chrome", port=1234)
    cfg.save()
    loaded = HubConfig.load(env={"HOARD_HUB_DATA_DIR": str(tmp_path), "HOARD_HUB_PORT": "4321"})
    assert loaded.browser == "chrome" and loaded.port == 4321 and loaded.data_dir == str(tmp_path)
    loaded = HubConfig.load(env={"HOARD_HUB_DATA_DIR": str(tmp_path), "HOARD_HUB_ROOTS": "/x;/y"})
    assert [r.replace("\\", "/")[-2:] for r in loaded.roots] == ["/x", "/y"]
