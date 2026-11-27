"""Run the documented transaction against an actual isolated Hub and two owned apps."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from threading import Event, Thread
from time import monotonic, sleep
from urllib.request import urlopen

from importlib.util import module_from_spec, spec_from_file_location


TOOL_DIR = Path(__file__).resolve().parent
SPEC = spec_from_file_location("install_process", TOOL_DIR / "win-process.py")
PROCESS = module_from_spec(SPEC)
SPEC.loader.exec_module(PROCESS)
PROTECTED = {8810, 5253, 5191, 5232, 5220, 8815, 59018}
USER = ["-c", "user.name=Luissalet", "-c", "user.email=luissalet@users.noreply.github.com"]

FIXTURE = r"""
import ctypes as ct
from ctypes import wintypes as wt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, os, secrets
from pathlib import Path

port = int(os.environ["TEST_PORT"])
assert port not in {8810,5253,5191,5232,5220,8815,59018}
kernel = ct.WinDLL("kernel32")
user = ct.WinDLL("user32")
kernel.GetConsoleWindow.restype = wt.HWND
assert not kernel.GetConsoleWindow()
user.GetThreadDesktop.argtypes = (wt.DWORD,)
user.GetThreadDesktop.restype = wt.HANDLE
handle = user.GetThreadDesktop(kernel.GetCurrentThreadId())
name = ct.create_unicode_buffer(256)
user.GetUserObjectInformationW.argtypes = (wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.c_void_p)
assert user.GetUserObjectInformationW(handle, 2, name, ct.sizeof(name), None)
assert name.value.startswith("HoardInstall-"), name.value
data = Path(os.environ["TEST_DATA_DIR"])
data.mkdir(parents=True, exist_ok=True)
token = secrets.token_urlsafe()
(data / "mcp-token").write_text(token, encoding="ascii")
app = Path("app-id.txt").read_text(encoding="ascii")
receipt = {"revision": Path("revision.txt").read_text(encoding="ascii"),
           "pid": os.getpid(), "port": port, "desktop": name.value, "app": app}

class Handler(BaseHTTPRequestHandler):
    def response(self, status, value):
        body = json.dumps(value).encode("ascii")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/health":
            self.response(200, {"service": "install-fixture-" + app, "ok": True, "pid": receipt["pid"]})
        elif self.path == "/api/agent/tools":
            if self.headers.get("Authorization") != "Bearer " + token:
                self.response(401, {"error": "unauthorized"})
            else:
                self.response(200, {"tools": [{"name": "installation_revision", "description": receipt["revision"]}]})
        else:
            self.response(404, {"error": "not found"})

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("Authorization") != "Bearer " + token:
            self.response(401, {"error": "unauthorized"})
        elif self.path != "/api/agent/call" or request.get("tool") != "installation_revision":
            self.response(404, {"error": "not found"})
        else:
            self.response(200, {"ok": True, "tool": "installation_revision", "result": receipt})

with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
    server.serve_forever()
"""


def run(*argv, cwd=None, timeout=180):
    executable = shutil.which(argv[0])
    result = PROCESS.console({"argv": [executable, *argv[1:]], "cwd": cwd or os.getcwd(),
                              "desktop": os.environ["HOARD_INSTALL_TEST_DESKTOP"], "timeout": timeout})
    if result["exit"]:
        raise RuntimeError(f"{Path(argv[0]).name} exited {result['exit']}\n{result['out']}{result['err']}")
    return result["out"].strip()


def git(path, *args):
    return run("git.exe", *USER, "-c", "core.hooksPath=NUL", "-c", "core.fsmonitor=false",
               "-c", "submodule.recurse=false", "-C", str(path), *args)


def free_port():
    while True:
        with socket.socket() as participant:
            participant.bind(("127.0.0.1", 0))
            port = participant.getsockname()[1]
        if port not in PROTECTED:
            return port


def app_checkout(scope, app, pythonw):
    origin = scope / f"origin-{app}"
    origin.mkdir()
    git(origin, "init", "-b", "fixture")
    descriptor = {
        "schema": 1, "id": app, "name": "Installation exercise " + app, "defaults": {},
        "x-family": {"isolated_instance": {"data_env": "TEST_DATA_DIR", "port_env": "TEST_PORT"}},
        "app": {
            "url_default": "http://127.0.0.1:9",
            "health": {"path": "/api/health", "expect": {"service": "install-fixture-" + app}},
            "launch_hint": {"kind": "process", "executable": str(pythonw),
                            "argv": ["-B", "fixture.py"], "cwd": "{APP_DIR}"},
        },
    }
    (origin / "faustus-plugin.json").write_text(json.dumps(descriptor), encoding="utf-8")
    (origin / "fixture.py").write_text(FIXTURE, encoding="utf-8")
    (origin / "app-id.txt").write_text(app, encoding="ascii")
    (origin / "revision.txt").write_text("base", encoding="ascii")
    (origin / "protected.txt").write_text("base", encoding="ascii")
    git(origin, "add", ".")
    git(origin, "commit", "-m", "Create isolated app fixture")
    base = git(origin, "rev-parse", "HEAD")
    (origin / "revision.txt").write_text("candidate", encoding="ascii")
    git(origin, "commit", "-am", "Advance isolated app fixture")
    target = git(origin, "rev-parse", "HEAD")
    worktree = scope / "apps" / app
    git(origin, "worktree", "add", "-b", "install-exercise", str(worktree), base)
    (worktree / "protected.txt").write_text("local edit", encoding="ascii")
    return {"id": app, "repo": str(worktree), "allowed_status": [" M protected.txt"]}, base, target


def browser_smoke(port, report):
    import asyncio
    from unittest.mock import patch

    from playwright.sync_api import sync_playwright

    spawn = asyncio.create_subprocess_exec

    def windowless_driver(*argv, **kwargs):
        # Playwright hides its Node driver's console by default. Omit the console itself.
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
        return spawn(*argv, **kwargs)

    url = f"http://127.0.0.1:{port}"
    with patch.object(asyncio, "create_subprocess_exec", windowless_driver), sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True, args=["--disable-gpu"])
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url + "/")
                       else route.abort())
            response = page.goto(url + "/")
            assert response.ok
            page.wait_for_function("document.body.innerText.includes('Hoard Hub')")
            page.screenshot(path=report / "hub-browser.png")
            return {"status": response.status, "title": page.title(), "url": page.url}
        finally:
            browser.close()


def check_tools(hub, port, data, expected, apps):
    env = {**os.environ, "HOARD_HUB_URL": f"http://127.0.0.1:{port}", "HOARD_HUB_DATA_DIR": str(data),
           "HOARD_HUB_TOKEN_FILE": str(data / "mcp-token")}
    python = Path(sys.executable).with_name("python.exe")

    def call(arguments):
        request = {"jsonrpc": "2.0", "method": "tools/call", "id": 1,
                   "params": {"name": "hub_isolated_app", "arguments": arguments}}
        completed = subprocess.run([str(python), "-B", "-m", "hoard_link.hub.mcp"],
                                   input=json.dumps(request) + "\n", capture_output=True, encoding="utf-8",
                                   creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
                                   cwd=hub, env=env, timeout=20, check=True)
        reply = json.loads(completed.stdout)["result"]
        assert not reply["isError"], reply
        answer = json.loads(reply["content"][0]["text"])
        assert answer["ok"], answer
        return answer

    result = {}
    for row in call({"action": "list"})["instances"]:
        if row["state"] != "running":
            continue
        answer = call({"action": "call", "instance_id": row["id"],
                       "tool": "installation_revision", "arguments": {}})
        receipt = answer["result"]
        assert receipt["revision"] == expected
        result[row["app"]] = receipt
    assert set(result) == apps
    return result


def retained_fixture(scope, role):
    """Model an installed app whose lifetime is independent of the Hub."""
    with (scope / "retained.log").open("wb") as output:
        return subprocess.Popen([sys.executable, "-B", "fixture.py"], cwd=role["repo"],
                                env={**os.environ, "TEST_PORT": str(role["port"]),
                                     "TEST_DATA_DIR": str(scope / "retained-app")},
                                stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)


def retained_pid(role):
    with urlopen(f"http://127.0.0.1:{role['port']}/api/health", timeout=1) as response:
        state = json.load(response)
    assert state["ok"] and state["service"] == "install-fixture-" + role["id"]
    return state["pid"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("desktop")
    parser.add_argument("launcher", choices=("direct", "venv"))
    parser.add_argument("--base", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--dependencies", type=Path)
    parser.add_argument("--config-change", action="store_true")
    parser.add_argument("--failure-after-patch", action="store_true")
    parser.add_argument("--browse", action="store_true")
    args = parser.parse_args()
    if args.failure_after_patch and not args.config_change:
        parser.error("--failure-after-patch requires --config-change")
    source, report, desktop = args.source, args.report, args.desktop
    assert re.fullmatch(r"WinSta0\\HoardInstall-[a-f0-9]+", desktop)
    assert PROCESS.desktop_name() == desktop.split("\\")[-1]
    os.environ["HOARD_INSTALL_TEST_DESKTOP"] = desktop
    assert os.environ["HOARD_HUB_URL"] == "http://127.0.0.1:9"
    assert os.environ["HOARD_HUB_AUTOSTART"] == "0"
    scope = Path(tempfile.mkdtemp(prefix="hoard-install-4149-")).resolve()
    print(f"Fixture root: {scope}", flush=True)
    for name in ("data", "faustus", "apps"):
        (scope / name).mkdir()
    os.environ["FAUSTUS_DIR"] = str(scope / "faustus")
    HubBase, HubTarget = (git(source, "rev-parse", "--verify", "--end-of-options", name + "^{commit}")
                          for name in (args.base, args.target))
    hub = scope / "hub"
    hub_branch = f"install-exercise/{scope.name}"
    git(source, "worktree", "add", "-b", hub_branch, str(hub), HubBase)
    common_dir = git(source, "rev-parse", "--path-format=absolute", "--git-common-dir")
    assert git(hub, "rev-parse", "--path-format=absolute", "--git-common-dir") == common_dir
    support = scope / "desktop-support"
    support.mkdir()
    shutil.copyfile(TOOL_DIR / "desktop-hook.py", support / "sitecustomize.py")
    shutil.copyfile(TOOL_DIR / "desktop-http.py", support / "desktop_http.py")
    import_paths = [str(support), str(hub)]
    if args.dependencies:
        deps = shutil.copytree(args.dependencies, scope / "dependencies",
                               ignore=shutil.ignore_patterns("playwright", "greenlet", "bin", "Scripts"))
        import_paths.append(str(deps))
    os.environ["HOARD_INSTALL_FIXTURE_PYTHONPATH"] = os.pathsep.join(import_paths)
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if args.launcher == "venv":
        import psutil

        venv = scope / "venv"
        run(str(pythonw.with_name("python.exe")), "-m", "venv", "--without-pip", str(venv))
        shutil.copytree(Path(psutil.__file__).parent, venv / "Lib" / "site-packages" / "psutil")
        pythonw = venv / "Scripts" / "pythonw.exe"
    bolt, bolt_base, bolt_target = app_checkout(scope, "cyrano", pythonw)
    vit, vit_base, vit_target = app_checkout(scope, "vitruvius", pythonw)
    ports = set()
    while len(ports) < 3:
        ports.add(free_port())
    port, bolt["port"], vit["port"] = sorted(ports)
    fixtures = {row["id"]: row["port"] for row in (bolt, vit)}
    if args.config_change:
        fixtures["vitruvius"] = {"port": vit["port"]}
        vit_target = vit_base
    PROCESS.write_json(scope / "http-fixtures.json", fixtures)
    roles = {
        "mode": "isolated",
        "app_control": "http",
        "hub": {"repo": str(hub), "data": str(scope / "data"), "port": port,
                "pythonw": str(pythonw), "roots": [str(scope / "apps")]},
        "boltagon": bolt,
        "vitruvius": vit,
        "latency_ms": 50,
    }
    hub_config = scope / "data" / "hub.json"
    original = {"roots": [str(scope / "apps")], "launch_overrides": {}, "language": "es"}
    if args.config_change:
        roots = [scope / f"root-{index:02}" for index in range(1, 17)]
        for root in roots:
            root.mkdir()
        original["roots"] += [str(root) for root in roots[:14]]
        original["launch_overrides"] = {"fixture-before": {"cwd": str(roots[0]), "argv": ["--base"]}}
        after = {"roots": original["roots"] + [str(root) for root in roots[14:]],
                 "launch_overrides": {**original["launch_overrides"],
                                      "fixture-alpha": {"cwd": str(roots[14]), "argv": ["--alpha"]},
                                      "fixture-beta": {"cwd": str(roots[15]), "argv": ["--beta"]}}}
        patch = scope / "hub-patch.json"
        PROCESS.write_json(patch, after)
        patch_bytes = patch.read_bytes()
        roles["hub"].pop("roots")
        roles["hub"]["config_change"] = {
            "before": {key: original[key] for key in ("roots", "launch_overrides")},
            "patch_file": str(patch), "patch_sha256": hashlib.sha256(patch_bytes).hexdigest(),
        }
        roles["skip_unchanged_apps"] = True
    config = report / "config.json"
    PROCESS.write_json(config, roles)
    PROCESS.write_json(hub_config, original)
    original_bytes = hub_config.read_bytes()
    base = [HubBase, bolt_base, vit_base]
    target = [HubTarget, bolt_target, vit_target]
    powershell = str(Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
    command = [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(TOOL_DIR / "Install-Hoard.ps1"), "-Configuracion", str(config)]

    elapsed = {}

    def action(mode, confirm=None, shas=(), bootstrap=False, receipt=report):
        call = [*command, "-Accion", mode, "-Registro", str(receipt)]
        if confirm:
            call.extend(("-Confirmacion", confirm))
        for key, value in zip(("-HubSha", "-BoltagonSha", "-VitruviusSha"), shas):
            call.extend((key, value))
        if bootstrap:
            call.append("-PrepararPrueba")
        print(f"{mode} on {port}", flush=True)
        started = monotonic()
        print(run(*call, timeout=360), flush=True)
        elapsed[mode] = monotonic() - started

    retained = None
    stop_sampling = Event()
    samples = []
    monitor = None
    fault = None
    mcp_apps = {"cyrano"} if args.config_change else {"cyrano", "vitruvius"}
    try:
        if args.config_change:
            retained = retained_fixture(scope, vit)
            until = monotonic() + 10
            while True:
                try:
                    assert retained_pid(vit) == retained.pid
                    break
                except OSError:
                    if monotonic() >= until or retained.poll() is not None:
                        raise
                    sleep(0.1)

            def sample_retained():
                while not stop_sampling.is_set():
                    try:
                        samples.append(retained_pid(vit))
                    except (OSError, ValueError, AssertionError):
                        samples.append(None)
                    stop_sampling.wait(0.1)

            monitor = Thread(target=sample_retained)
            monitor.start()
            action("Previo", shas=target, bootstrap=True, receipt=report / "previo")
            previo = json.loads((report / "previo" / "plan.json").read_text(encoding="utf-8"))
            assert previo["hub_config"]["patch_sha256"].lower() == hashlib.sha256(patch_bytes).hexdigest()
            assert hub_config.read_bytes() == original_bytes
            patch.write_bytes(patch_bytes + b"\n")
            try:
                action("Instalar", "INSTALAR", target, receipt=report / "parche-rechazado")
            except RuntimeError as error:
                assert "SHA-256 del parche no coincide" in str(error), error
                (report / "parche-rechazado.log").write_text(str(error), encoding="utf-8")
            else:
                raise AssertionError("The installer accepted a patch with a different SHA-256")
            finally:
                patch.write_bytes(patch_bytes)
            assert hub_config.read_bytes() == original_bytes and git(hub, "rev-parse", "HEAD") == HubBase

        if args.failure_after_patch:
            (scope / "fail-after-patch").touch(exist_ok=False)
            try:
                action("Instalar", "INSTALAR", target)
            except RuntimeError as error:
                assert (scope / "fault-triggered").is_file(), error
                (report / "post-patch-failure.log").write_text(str(error), encoding="utf-8")
            else:
                raise AssertionError("The installer did not report the induced failure")
            failed_pid = int((scope / "fault-pid").read_text(encoding="ascii"))
            installed = json.loads((report / "hub-instalado.json").read_text(encoding="utf-8"))
            assert installed["process"]["pid"] == failed_pid, installed
            assert not (report / "instalacion.json").exists()
            assert git(hub, "rev-parse", "HEAD") == HubTarget
            assert git(Path(bolt["repo"]), "rev-parse", "HEAD") == bolt_target
            for failed_port in (port, bolt["port"]):
                with socket.socket() as probe:
                    probe.settimeout(2)
                    assert probe.connect_ex(("127.0.0.1", failed_port)) != 0, failed_port
            assert retained_pid(vit) == retained.pid
            fault = {"hub_pid": failed_pid, "hub_port_closed": True, "changed_app_port_closed": True,
                     "candidate_sha": HubTarget, "retained_pid": retained.pid,
                     "candidate_config_sha256": hashlib.sha256(hub_config.read_bytes()).hexdigest()}
        else:
            action("Instalar", "INSTALAR", target, not args.config_change)
        if args.config_change:
            assert json.loads(hub_config.read_text(encoding="utf-8")) == {**original, **after}
        candidate_tools = {} if fault else check_tools(hub, port, scope / "data", "candidate", mcp_apps)
        browser = browser_smoke(port, report) if args.browse and not fault else None
        action("Volver", "VOLVER", base)
        base_tools = check_tools(hub, port, scope / "data", "base", mcp_apps)
        assert hub_config.read_bytes() == original_bytes
        states = {}
        processes = {}
        for tag, expectation in (("base", "base"), ("instalado", "candidate"), ("vuelta", "base")):
            directory = report / "previo" if args.config_change and tag == "base" else report
            if fault and tag == "instalado":
                rows = []
            else:
                rows = json.loads((directory / f"apps-{tag}.json").read_text(encoding="utf-8"))
                assert {row["id"] for row in rows} == {"cyrano", "vitruvius"}
            for row in rows:
                expected = "base" if args.config_change and row["id"] == "vitruvius" else expectation
                assert row["catalog"]["tools"][0]["description"] == expected
            states[tag] = rows
            process = json.loads((directory / f"hub-{tag}.json").read_text(encoding="utf-8"))
            owner, launch = process["process"], process["launch"]
            assert Path(owner["argv"][0]) == pythonw and owner["desktop"] == desktop
            if args.launcher == "venv":
                assert owner["pid"] != launch["pid"] == owner["launcher_pid"]
                assert launch["helper_pid"] != launch["helper_launcher_pid"]
            else:
                assert owner["pid"] == launch["pid"] and not owner.get("launcher_pid")
                assert launch["helper_launcher_pid"] is None
            processes[tag] = process
            if args.config_change:
                change = after if tag == "instalado" else original
                proof = process["health"]["config_proof"]
                assert proof["roots"] == change["roots"]
                assert proof["override_ids"] == sorted(change["launch_overrides"])
        for app in ("cyrano", "vitruvius"):
            pids = [next(row["pid"] for row in states[tag] if row["id"] == app)
                    for tag in ("base", "instalado", "vuelta") if states[tag]]
            if args.config_change and app == "vitruvius":
                assert pids == [retained.pid] * (2 if fault else 3)
                continue
            if fault:
                assert len(set(pids)) == 2 and base_tools[app]["pid"] == pids[-1]
                continue
            assert len(set(pids)) == 3
            assert candidate_tools[app]["pid"] == pids[1] and base_tools[app]["pid"] == pids[2]
            assert all(receipt[app]["desktop"] == desktop.split("\\")[-1]
                       for receipt in (candidate_tools, base_tools))
        assert processes["instalado"]["hub_cut_ms"] > 0
        if not fault:
            assert processes["vuelta"]["hub_cut_ms"] > 0
        for current, old in zip((hub, Path(bolt["repo"]), Path(vit["repo"])), base):
            assert git(current, "rev-parse", "HEAD") == old
        assert (Path(bolt["repo"]) / "protected.txt").read_text(encoding="ascii") == "local edit"
        assert (Path(vit["repo"]) / "protected.txt").read_text(encoding="ascii") == "local edit"
        metrics = {tag: json.loads((report / f"latencia-{tag}.json").read_text(encoding="utf-8"))
                   for tag in ("antes", "instalado", "vuelta") if not (fault and tag == "instalado")}
        assert all(len(row["samples_ms"]) == 5 and max(row["samples_ms"]) <= 50 for row in metrics.values())
    finally:
        stop_sampling.set()
        if monitor:
            monitor.join()
        if retained:
            if retained.poll() is None:
                retained.terminate()
            retained.wait(timeout=10)
        action("CerrarPrueba", "CERRAR-PRUEBA")
    # Closing is part of the exercise. Probe only the expressly assigned ports.
    for owned_port in ports:
        with socket.socket() as socket_probe:
            assert socket_probe.connect_ex(("127.0.0.1", owned_port)) != 0, owned_port
    PROCESS.write_json(report / "exercise.json", {
        "isolated_port": port, "scope": str(scope), "base": base, "candidate": target,
        "hub_worktree": {"path": str(hub), "branch": hub_branch, "common_git_dir": common_dir},
        "launcher": args.launcher, "hub_processes": processes, "operation_seconds": elapsed,
        "apps": states, "agent_calls": {"instalado": candidate_tools, "vuelta": base_tools},
        "app_ports": {"cyrano": bolt["port"], "vitruvius": vit["port"]},
        "browser": browser, "latency": metrics, "scope_closed": True, "git_restored": True,
        "retained": {"samples": len(samples), "failures": samples.count(None), "pids": sorted(set(samples) - {None})},
        "hub_json_restored_exactly": hub_config.read_bytes() == original_bytes,
        "post_patch_failure": fault,
    })
    if args.config_change:
        assert len(samples) > 20 and set(samples) == {retained.pid}


if __name__ == "__main__":
    main()
