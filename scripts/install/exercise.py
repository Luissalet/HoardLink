"""Run the documented transaction against an actual isolated Hub and two owned apps."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from time import monotonic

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
            self.response(200, {"service": "install-fixture-" + app, "ok": True})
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


def check_tools(hub, port, data, expected):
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
    assert set(result) == {"cyrano", "vitruvius"}
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("desktop")
    parser.add_argument("launcher", choices=("direct", "venv"))
    parser.add_argument("--base", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--dependencies", type=Path)
    parser.add_argument("--browse", action="store_true")
    args = parser.parse_args()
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
    PROCESS.write_json(scope / "http-fixtures.json", {row["id"]: row["port"] for row in (bolt, vit)})
    roles = {
        "mode": "isolated",
        "app_control": "http",
        "hub": {"repo": str(hub), "data": str(scope / "data"), "port": port,
                "pythonw": str(pythonw), "roots": [str(scope / "apps")]},
        "boltagon": bolt,
        "vitruvius": vit,
        "latency_ms": 50,
    }
    config = report / "config.json"
    PROCESS.write_json(config, roles)
    PROCESS.write_json(scope / "data" / "hub.json", {"roots": [str(scope / "apps")], "launch_overrides": {}})
    base = [HubBase, bolt_base, vit_base]
    target = [HubTarget, bolt_target, vit_target]
    powershell = str(Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
    command = [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(TOOL_DIR / "Install-Hoard.ps1"), "-Configuracion", str(config), "-Registro", str(report)]

    elapsed = {}

    def action(mode, confirm, shas=(), bootstrap=False):
        call = [*command, "-Accion", mode, "-Confirmacion", confirm]
        for key, value in zip(("-HubSha", "-BoltagonSha", "-VitruviusSha"), shas):
            call.extend((key, value))
        if bootstrap:
            call.append("-PrepararPrueba")
        print(f"{mode} on {port}", flush=True)
        started = monotonic()
        print(run(*call, timeout=360), flush=True)
        elapsed[mode] = monotonic() - started

    try:
        action("Instalar", "INSTALAR", target, True)
        candidate_tools = check_tools(hub, port, scope / "data", "candidate")
        browser = browser_smoke(port, report) if args.browse else None
        action("Volver", "VOLVER", base)
        base_tools = check_tools(hub, port, scope / "data", "base")
        states = {}
        processes = {}
        for tag, expectation in (("base", "base"), ("instalado", "candidate"), ("vuelta", "base")):
            rows = json.loads((report / f"apps-{tag}.json").read_text(encoding="utf-8"))
            assert {row["id"] for row in rows} == {"cyrano", "vitruvius"}
            assert all(row["catalog"]["tools"][0]["description"] == expectation for row in rows)
            states[tag] = rows
            process = json.loads((report / f"hub-{tag}.json").read_text(encoding="utf-8"))
            owner, launch = process["process"], process["launch"]
            assert Path(owner["argv"][0]) == pythonw and owner["desktop"] == desktop
            if args.launcher == "venv":
                assert owner["pid"] != launch["pid"] == owner["launcher_pid"]
                assert launch["helper_pid"] != launch["helper_launcher_pid"]
            else:
                assert owner["pid"] == launch["pid"] and not owner.get("launcher_pid")
                assert launch["helper_launcher_pid"] is None
            processes[tag] = process
        for app in ("cyrano", "vitruvius"):
            pids = [next(row["pid"] for row in states[tag] if row["id"] == app)
                    for tag in ("base", "instalado", "vuelta")]
            assert len(set(pids)) == 3
            assert candidate_tools[app]["pid"] == pids[1] and base_tools[app]["pid"] == pids[2]
            assert all(receipt[app]["desktop"] == desktop.split("\\")[-1]
                       for receipt in (candidate_tools, base_tools))
        assert all(processes[tag]["hub_cut_ms"] > 0 for tag in ("instalado", "vuelta"))
        for current, old in zip((hub, Path(bolt["repo"]), Path(vit["repo"])), base):
            assert git(current, "rev-parse", "HEAD") == old
        assert (Path(bolt["repo"]) / "protected.txt").read_text(encoding="ascii") == "local edit"
        assert (Path(vit["repo"]) / "protected.txt").read_text(encoding="ascii") == "local edit"
        metrics = {tag: json.loads((report / f"latencia-{tag}.json").read_text(encoding="utf-8"))
                   for tag in ("antes", "instalado", "vuelta")}
        assert all(len(row["samples_ms"]) == 5 and max(row["samples_ms"]) <= 50 for row in metrics.values())
    finally:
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
    })


if __name__ == "__main__":
    main()
