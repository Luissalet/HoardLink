"""Run the documented transaction against an actual isolated Hub and two owned apps."""

import json
import os
from pathlib import Path
import re
import shutil
import socket
import sys
import tempfile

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
            self.response(200, {"tools": [{"name": "installation_revision"}]})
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


def app_checkout(scope, app):
    origin = scope / f"origin-{app}"
    origin.mkdir()
    git(origin, "init", "-b", "fixture")
    descriptor = {
        "schema": 1, "id": app, "name": "Installation exercise " + app, "defaults": {},
        "x-family": {"isolated_instance": {"data_env": "TEST_DATA_DIR", "port_env": "TEST_PORT"}},
        "app": {
            "url_default": "http://127.0.0.1:9",
            "health": {"path": "/api/health", "expect": {"service": "install-fixture-" + app}},
            "launch_hint": {"kind": "process", "executable": str(Path(sys.executable).with_name("pythonw.exe")),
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


def main():
    source, report, desktop = (Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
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
    HubBase, HubTarget = (git(source, "rev-parse", name) for name in ("bbabdfe", "fb501f8"))
    hub = scope / "hub"
    hub_branch = f"install-exercise/{scope.name}"
    git(source, "worktree", "add", "-b", hub_branch, str(hub), HubBase)
    common_dir = git(source, "rev-parse", "--path-format=absolute", "--git-common-dir")
    assert git(hub, "rev-parse", "--path-format=absolute", "--git-common-dir") == common_dir
    support = scope / "desktop-support"
    support.mkdir()
    shutil.copyfile(TOOL_DIR / "desktop-hook.py", support / "sitecustomize.py")
    os.environ["HOARD_INSTALL_FIXTURE_PYTHONPATH"] = str(support) + os.pathsep + str(hub)
    bolt, bolt_base, bolt_target = app_checkout(scope, "cyrano")
    vit, vit_base, vit_target = app_checkout(scope, "vitruvius")
    port = free_port()
    roles = {
        "mode": "isolated",
        "hub": {"repo": str(hub), "data": str(scope / "data"), "port": port,
                "pythonw": str(Path(sys.executable).with_name("pythonw.exe")), "roots": [str(scope / "apps")]},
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

    def action(mode, confirm, shas=(), bootstrap=False):
        call = [*command, "-Accion", mode, "-Confirmacion", confirm]
        for key, value in zip(("-HubSha", "-BoltagonSha", "-VitruviusSha"), shas):
            call.extend((key, value))
        if bootstrap:
            call.append("-PrepararPrueba")
        print(f"{mode} on {port}", flush=True)
        print(run(*call, timeout=360), flush=True)

    try:
        action("Instalar", "INSTALAR", target, True)
        action("Volver", "VOLVER", base)
        states = {}
        for tag, expectation in (("base", "base"), ("instalado", "candidate"), ("vuelta", "base")):
            rows = json.loads((report / f"apps-{tag}.json").read_text(encoding="utf-8"))
            values = [row["tool"]["result"] for row in rows]
            assert {row["app"] for row in values} == {"cyrano", "vitruvius"}
            assert all(row["revision"] == expectation and row["desktop"] == desktop.split("\\")[1] for row in values)
            assert all(row["port"] not in PROTECTED for row in values)
            states[tag] = values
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
    for owned_port in {port, *(row["port"] for phase in states.values() for row in phase)}:
        with socket.socket() as socket_probe:
            assert socket_probe.connect_ex(("127.0.0.1", owned_port)) != 0, owned_port
    PROCESS.write_json(report / "exercise.json", {
        "isolated_port": port, "scope": str(scope), "base": base, "candidate": target,
        "hub_worktree": {"path": str(hub), "branch": hub_branch, "common_git_dir": common_dir},
        "apps": states, "latency": metrics, "scope_closed": True, "git_restored": True,
    })


if __name__ == "__main__":
    main()
