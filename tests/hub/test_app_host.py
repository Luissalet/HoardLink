"""The app host: a sleeping app answers its health check, loads with the first request, runs the Hub's shared library, goes
back to sleep, and comes back when its process dies (host_front.py, host_worker.py, app_host.py)."""
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import textwrap
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import hoard_link
from hoard_link.hub import app_host, procs, registry
from hoard_link.hub.core import Hub

HUB_DIR = Path(app_host.__file__).parent
APP = '''
import argparse, json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .hoard_link import __file__ as library, _install, skills
parser = argparse.ArgumentParser(); parser.add_argument("--port", type=int); args = parser.parse_args()
hits = []

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, body, status=200):
        raw = json.dumps(body).encode(); self.send_response(status); self.send_header("Content-Length", str(len(raw)))
        self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(raw)
    def do_GET(self):
        hits.append(self.path)
        if self.headers["Host"] != f"127.0.0.1:{self.server.server_port}": return self.send({"error": "host"}, 403)
        if self.path == "/api/health": return self.send({"service": "toy", "version": "3", **({"busy": True} if os.path.exists("busy") else {})})
        if self.path == "/api/agent/tools": return self.send({"tools": [{"name": "toy_hello"}]})
        if self.path == "/die": os._exit(3)
        if self.path.startswith("/ask/"):                   # a job that waits for an answer of another program
            import socket
            line = socket.create_connection(("127.0.0.1", int(self.path.rsplit("/", 1)[1])))
            threading.Thread(target=line.recv, args=(1,), daemon=True).start(); globals().update(line=line)
        if self.path == "/slow":
            self.send_response(200); self.end_headers()
            for n in range(3): self.wfile.write(f"{n}\\n".encode()); self.wfile.flush(); time.sleep(.3)
            return
        self.send({"pid": os.getpid(), "library": library, "app": str(_install.app_folder()), "manifest": str(skills.own_manifest()),
                   "port": self.server.server_port, "argv": sys.argv[1:], "cwd": os.getcwd(), "hits": len(hits),
                   "exe": sys.executable, "path0": sys.path[0], "path": self.path})
    def do_POST(self):
        self.send({"got": self.rfile.read(int(self.headers["Content-Length"])).decode()})

if os.path.exists("broken"): raise SystemExit("broken on purpose")
if os.path.exists("only-alone") and "hoard-host" in [t.name for t in threading.enumerate()]: raise SystemExit("not here")
import socket
with socket.socket() as probe:                              # is another copy there? is the port free?
    assert probe.connect_ex(("127.0.0.1", args.port)) != 0
with socket.socket() as probe:
    if os.name != "nt": probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    probe.bind(("127.0.0.1", args.port))
try:
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
except KeyboardInterrupt:
    open("ended", "w").close()
'''


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def get(port, path="/", headers=None, body=None, timeout=20):
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {}, data=body)
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as answer:
            return answer.status, json.loads(answer.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"null")


def until(condition, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("it never happened")


@pytest.fixture
def toy(tmp_path):
    """An app with a vendored library of an older version."""
    folder = tmp_path / "toy"
    vendored = folder / "toy" / "hoard_link"
    vendored.mkdir(parents=True)
    (folder / "toy" / "__init__.py").write_text("")
    (folder / "toy" / "__main__.py").write_text(APP)
    (vendored / "__init__.py").write_text("OLD = True\n")
    (vendored / "VENDORED.txt").write_text("old")
    (vendored / "_install.py").write_text("def app_folder(): return 'vendored'\n")
    (vendored / "skills.py").write_text("def own_manifest(): return 'vendored'\n")
    port = free_port()
    (folder / "faustus-plugin.json").write_text(json.dumps({
        "schema": 1, "id": "toy", "name": "Toy", "defaults": {"PYTHON": sys.executable, "APP_URL": f"http://127.0.0.1:{port}"},
        "app": {"url_default": f"http://127.0.0.1:{port}", "health": {"path": "/api/health", "expect": {"service": "toy"}},
                "launch_hint": {"kind": "process", "executable": "{PYTHON}", "argv": ["-m", "toy", "--port", str(port)],
                                "cwd": str(folder), "readiness": {"url": "{APP_URL}/api/health", "timeout_s": 15}}},
        "x-family": {"hosted": True}}))
    return folder, port


class Front:
    def __init__(self, folder):
        self.port, self.folder = free_port(), folder
        self.start()

    def start(self):
        self.proc = subprocess.Popen([sys.executable, str(HUB_DIR / "host_front.py"), "--port", str(self.port), "--folder",
                                      str(self.folder / "host"), "--check-every", "0.2"],
                                     stdout=open(self.folder / "front.log", "ab"), stderr=subprocess.STDOUT)
        until(lambda: self.alive())

    def alive(self):
        try:
            return get(self.port, "/api/health")[0] == 200
        except OSError:
            return False

    def post(self, path, **body):
        return get(self.port, path, body=json.dumps(body).encode(), timeout=60)[1]

    def open(self, toy, **more):
        folder, port = toy
        return self.post("/open", app={
            "id": "toy", "name": "Toy", "port": port, "cwd": str(folder), "app_dir": str(folder), "code_dirs": [str(folder / "toy")],
            "python": sys.executable, "argv": ["-m", "toy", "--port", str(port)], "library_dir": str(Path(hoard_link.__file__).parent),
            "logs_dir": str(folder.parent), "service": "toy", "data_dir": str(folder / "data"), "timeout": 15, **more})

    def row(self):
        return next(iter(get(self.port, "/status")[1]["apps"]), {})


@pytest.fixture
def front(tmp_path):
    front = Front(tmp_path)
    yield front
    if front.proc.poll() is None:
        front.post("/quit")
        front.proc.wait(20)


def test_sleeping_app_answers_and_loads_with_the_hubs_library(front, toy):
    folder, port = toy
    assert front.open(toy)["state"] == "asleep"
    assert get(port, "/api/health")[1]["hosted"] == {"loaded": False, "state": "asleep"}
    assert front.row()["loads"] == 0
    with ThreadPoolExecutor(6) as pool:                     # all of them find it asleep
        answers = [body for _, body in pool.map(lambda _: get(port, "/hello?a=1"), range(6))]
    assert len({a["pid"] for a in answers}) == 1 and front.row()["loads"] == 1
    seen = answers[0]
    assert Path(seen["library"]).parent == Path(hoard_link.__file__).parent
    assert Path(seen["app"]) == folder and Path(seen["manifest"]) == folder / "faustus-plugin.json"
    assert seen["port"] == port and seen["argv"] == ["--port", str(port)] and seen["cwd"] == str(folder) == seen["path0"]
    assert get(port, "/save", body=b"x" * 300_000)[1]["got"] == "x" * 300_000
    assert get(port, "/api/health")[1]["service"] == "toy"


def test_it_sleeps_when_unused_and_answers_looks_from_memory(front, toy):
    folder, port = toy
    front.open(toy, idle_s=0.6)
    look = {"X-Hoard-Passive": "1", "Connection": "close"}
    pid = get(port, "/agenda", look)[1]["pid"]
    until(lambda: front.row()["state"] == "asleep")
    assert (folder / "ended").exists()                      # it closed as with Ctrl+C
    assert get(port, "/api/health")[1]["version"] == "3"
    assert get(port, "/api/agent/tools")[1]["tools"][0]["name"] == "toy_hello"
    assert get(port, "/agenda", look)[1]["pid"] == pid and front.row()["loads"] == 1       # the same look, the same answer
    get(port, "/other", look)                               # another look loads it, and the first answer still holds
    until(lambda: front.row()["loads"] == 2 and front.row()["state"] == "asleep")
    assert get(port, "/agenda", look)[1]["pid"] == pid and front.row()["loads"] == 2
    (folder / "data").mkdir()
    (folder / "data" / "x.db").write_text("changed")
    assert get(port, "/agenda", look)[1]["pid"] != pid and front.row()["loads"] == 3       # its data changed: ask again
    get(port, "/use")
    (folder / "busy").write_text("")
    time.sleep(2)
    assert front.row()["state"] == "loaded"                 # it says it is working
    (folder / "busy").unlink()
    until(lambda: front.row()["state"] == "asleep")


def test_a_new_app_is_loaded_once_to_know_its_tools(front, toy):
    _, port = toy
    front.open(toy)
    until(lambda: front.row()["loads"] == 1 and front.row()["state"] == "asleep")
    assert get(port, "/api/agent/tools")[1]["tools"][0]["name"] == "toy_hello" and front.row()["loads"] == 1
    front.post("/quit")
    front.proc.wait(10)
    front.start()
    front.open(toy)
    time.sleep(1)
    assert front.row()["loads"] == 0 and get(port, "/api/health")[1]["version"] == "3"      # already known


def test_a_job_waiting_for_another_program_keeps_the_app_loaded(front, toy):
    _, port = toy
    front.open(toy, idle_s=0.3)
    with socket.create_server(("127.0.0.1", 0)) as model:
        get(port, f"/ask/{model.getsockname()[1]}")
        line, _ = model.accept()
        time.sleep(2)
        assert front.row()["state"] == "loaded"
        line.close()
    until(lambda: front.row()["state"] == "asleep")


def test_streams_arrive_as_they_are_sent_and_hold_the_app(front, toy):
    _, port = toy
    front.open(toy, idle_s=0.1)
    with socket.create_connection(("127.0.0.1", port)) as sock:
        sock.sendall(f"GET /slow HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
        times, data = [], b""
        while chunk := sock.recv(4096):
            data += chunk
            times.append(time.monotonic())
    assert data.endswith(b"0\n1\n2\n") and times[-1] - times[0] > 0.4


def test_it_comes_back_after_its_process_dies_and_leaves_the_shared_library_if_it_keeps_dying(front, toy):
    _, port = toy
    front.open(toy)
    pids = set()
    for _ in range(3):
        pids.add(get(port)[1]["pid"])
        with pytest.raises(Exception):
            get(port, "/die")
        until(lambda: front.row()["state"] == "asleep")
    assert len(pids) == 3 and front.row()["library"] == "own"
    assert get(port)[1]["app"] == "vendored"


def test_a_load_that_fails_says_why_and_the_port_stays(front, toy):
    folder, port = toy
    front.open(toy)
    (folder / "broken").write_text("")
    status, body = get(port)
    assert status == 503 and "broken on purpose" in body["error"]
    (folder / "broken").unlink()
    assert get(port)[0] == 200


def test_the_last_resort_is_the_app_on_its_own(front, toy):
    folder, port = toy
    front.open(toy)
    (folder / "only-alone").write_text("")
    status, body = get(port)
    assert status == 200 and body["port"] == port and front.row()["state"] == "alone"
    assert front.post("/close", id="toy")["ok"]
    with pytest.raises(OSError):
        get(port, timeout=2)


def test_a_new_front_picks_up_the_loaded_apps(front, toy):
    _, port = toy
    front.open(toy)
    pid = get(port)[1]["pid"]
    front.post("/quit", keep=True)
    front.proc.wait(10)
    front.start()
    front.open(toy)
    assert get(port)[1]["pid"] == pid                       # asked at once: it waits for it instead of loading another
    assert front.row()["loads"] == 0
    assert front.post("/close", id="toy")["ok"]
    until(lambda: not procs.pid_running(pid))


def test_the_end_of_a_picked_up_app_is_noticed_even_when_its_line_breaks(front, toy):
    program = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with program, socket.create_connection(("127.0.0.1", front.port)) as line:
        line.sendall(json.dumps({"hello": "toy", "run": 7, "pid": program.pid, "library": "hub", "started": time.time(),
                                 "listening": {"port": free_port(), "host": "127.0.0.1"}}).encode() + b"\n")
        until(lambda: front.open(toy)["state"] == "loaded")
        line.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh" if os.name == "nt" else "ii", 1, 0))
        program.kill()
    until(lambda: front.row()["state"] == "asleep")         # a reset, which is what the end of a process is on Windows


def test_the_console_of_a_windows_program_is_not_work():
    class Child:
        def __init__(self, name): self._name = name
        def name(self): return self._name

    class Process:
        def children(self, recursive): return [Child("conhost.exe"), Child("ffmpeg.exe")]
    from hoard_link.hub import host_front
    assert [c.name() for c in host_front.programs(Process())] == ["ffmpeg.exe"]


NODE_APP = '''
import fs from "node:fs"; import http from "node:http"; import net from "node:net"; import path from "node:path";
import { FAMILY_VERSION } from "./hoard-link.js";
import { freePort } from "./hoard-commons/server.js";
const port = Number(process.env.TOY_PORT);
const refused = await new Promise((done) => net.connect(port, "127.0.0.1").on("connect", () => done("")).on("error", (e) => done(e.code)));
await new Promise((done, fail) => { const probe = net.createServer().on("error", fail).listen(port, "127.0.0.1", () => probe.close(done)); });
const itself = () => fetch(`http://127.0.0.1:${port}/api/health`).then((r) => r.json());
const server = http.createServer(async (req, res) => {
  if (req.headers.host !== `127.0.0.1:${port}`) return res.writeHead(403).end("{}");
  if (req.url === "/die") process.exit(3);
  const say = (body) => res.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify(body));
  if (req.url === "/api/health") return say({ service: "toy", version: "3" });
  if (req.url === "/api/agent/tools") return say({ tools: [{ name: "toy_hello" }] });
  return say({ pid: process.pid, version: FAMILY_VERSION, refused, itself: await itself(), port: server.address().port, probe: typeof freePort,
    argv: process.argv.slice(2), exec: process.execArgv, spec: "HOARD_HOST_SPEC" in process.env, cwd: process.cwd() });
});
server.listen({ port, host: "127.0.0.1" });
process.on("SIGINT", () => server.close(() => { fs.writeFileSync("ended", ""); process.exit(0); }) && server.closeAllConnections());
'''


def node():
    found = shutil.which("node")
    return found if found and subprocess.run([found, "-e", "process.exit(require('node:module').registerHooks ? 0 : 1)"]).returncode == 0 else None


@pytest.mark.skipif(node() is None, reason="needs Node 22.15 or later")
def test_a_node_app_runs_with_the_hubs_library_and_its_own_port(front, tmp_path):
    folder, port = tmp_path / "toy", free_port()
    commons = folder / "server" / "hoard-commons"
    commons.mkdir(parents=True)
    (folder / "package.json").write_text('{"type": "module"}')
    (folder / "server" / "index.js").write_text(NODE_APP)
    (folder / "server" / "hoard-link.js").write_text('export const FAMILY_VERSION = "old";')
    (commons / "server.js").write_text("export const freePort = 1;")
    spec = {"kind": "node", "python": node(), "argv": ["server/index.js", "--x"], "flags": ["--no-warnings"], "env": {"TOY_PORT": str(port)},
            "library_dir": str(app_host.LIBRARY_JS), "code_dirs": [str(folder / "server")]}
    front.open((folder, port), **spec, idle_s=0.5)
    seen = get(port)[1]
    from hoard_link import __version__
    assert seen["version"] == __version__ and seen["probe"] == "function" and front.row()["library"] == "hub"
    assert seen["port"] == port and seen["refused"] == "ECONNREFUSED" and seen["itself"]["service"] == "toy"
    assert seen["argv"] == ["--x"] and seen["exec"] == ["--no-warnings"] and not seen["spec"] and seen["cwd"] == str(folder)
    until(lambda: front.row()["state"] == "asleep")
    assert (folder / "ended").exists() and get(port, "/api/agent/tools")[1]["tools"][0]["name"] == "toy_hello"
    with ThreadPoolExecutor(4) as pool:
        assert len({body["pid"] for _, body in pool.map(lambda _: get(port, "/x"), range(4))} - {seen["pid"]}) == 1
    with pytest.raises(Exception):
        get(port, "/die")
    assert get(port)[0] == 200                              # it comes back
    front.post("/quit", keep=True)                          # and it joins the next front
    pid = seen["pid"]
    front.proc.wait(10)
    front.start()
    front.open((folder, port), **spec)
    again = get(port)[1]["pid"]
    assert front.row()["loads"] == 0 and again != pid


def test_web_pages_cannot_drive_the_front(front):
    assert get(front.port, "/quit", {"Origin": "http://evil.example"}, body=b"{}")[0] == 403


def test_no_module_of_the_hub_folder_hides_one_of_python():
    names = {p.stem for p in HUB_DIR.glob("*.py")} - {"__init__", "__main__"}
    assert not names & sys.stdlib_module_names


def test_commands_and_declarations():
    assert app_host.python_command(["-I", "-X", "utf8", "-m", "pkg", "-m"]) == (["-I", "-X", "utf8"], ["-m", "pkg", "-m"])
    assert app_host.python_command(["app.py", "--port", "1"]) == ([], ["app.py", "--port", "1"])
    assert app_host.node_command(["--import", "./x.mjs", "--no-warnings", "server/index.js", "-p"]) == (
        ["--import", "./x.mjs", "--no-warnings"], ["server/index.js", "-p"])
    assert app_host.node_command(["-e", "1"]) is None and app_host.app_command("npm.cmd", ["start"]) is None
    assert app_host.app_command(r"C:/node/node.exe", ["a.mjs"]) == {"kind": "node", "flags": [], "argv": ["a.mjs"]}
    assert app_host.python_command(["-c", "x"]) is None and app_host.python_command(["server.js"]) is None
    app = registry.App("a", "A", "", "", "http://127.0.0.1:1", "/", None)
    assert not app_host.declared(app)["ok"]
    app.family = {"hosted": {"ok": False, "why": "x"}}
    assert app_host.declared(app)["why"]["es"] == "x" and not app_host.declared(app)["ok"]
    app.family = {"hosted": {"sleep": False}}
    assert app_host.declared(app)["ok"] and not app_host.declared(app)["sleep"]


@pytest.fixture
def hub(tmp_path, toy, monkeypatch):
    from hoard_link.hub.config import HubConfig
    config = HubConfig(port=free_port(), data_dir=str(tmp_path / "hub"), roots=[str(tmp_path)], jobs_enabled=False)
    monkeypatch.setattr(procs, "hosted_process", None)
    monkeypatch.setattr(procs, "host_pid", None)
    hub = Hub(config)
    facet = hub.facet("app_host")
    facet.port = free_port()
    facet._active = True
    procs.hosted_process, procs.host_pid = facet.process, lambda: (facet.status() or {}).get("pid")
    yield hub
    seen = facet.status(fresh=True)
    if seen:
        facet._call("/quit", {}, timeout=30)
    hub.close()


def test_the_hub_opens_loads_shows_and_stops_a_hosted_app(hub, toy):
    _, port = toy
    facet, app = hub.facet("app_host"), hub.get("toy")
    assert facet.sync() == ["toy"]
    status = hub.app_status(app)
    assert status["state"] == "running" and status["asleep"] and status["process"] is None and status["stoppable"]
    assert "toy" not in hub.facet("keepalive").remembered()
    started = hub.start("toy")
    assert started["ok"] and started["hosted"] and started["ready"]
    status = hub.app_status(app)
    assert status["process"]["pid"] == started["pid"] and not status["asleep"] and status["hosted"]["state"] == "loaded"
    front_pid = procs.listening_pids()[port]
    assert front_pid == facet.status()["pid"] and not procs.terminate_tree(front_pid)["ok"]
    restarted = hub.restart("toy")
    assert restarted["ok"] and restarted["pid"] != started["pid"]
    assert facet.change({"app": "toy", "action": "sleep"})["asleep"] == 1
    assert hub.stop("toy")["ok"] and hub.app_status(app)["state"] == "down"
    assert facet.sync() == []                               # a stop on purpose holds
    assert hub.start("toy")["ok"]
    assert facet.change({"app": "toy", "hosted": False})["apps"][0]["hosted"] is False
    alone = hub.start("toy")
    assert alone["ok"] and "hosted" not in alone and get(port)[1]["app"] == "vendored"
    assert facet.change({"app": "toy", "hosted": True})["ok"]       # and back, from its own process to the host
    assert Path(get(port)[1]["app"]) == toy[0] and hub.stop("toy")["ok"]
