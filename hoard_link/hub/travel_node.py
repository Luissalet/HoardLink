"""The half of the travel mode that runs on the Spark: ``python3 ~/hoard-travel/bin/travel_node.py <command>``.

The Hub of the PC uploads this file and the ones next to it, and runs the commands over SSH. Standard library only. Each
command prints one JSON line when it ends (long ones print ``{"say": …}`` lines meanwhile); ``take`` and ``give`` talk the
protocol of ``travel_carry.py`` over the pipe instead.

    hello                    machine, memory, disk, private network, record and services
    tools                    uv, Python and Node.js under ~/hoard-travel/tools (only what is missing)
    code <app>               the app's code from a tar on stdin, put in place whole or not at all
    install <app>            its packages for this machine; stdin: what it needs
    probe <app>              start it with empty data, look at it, measure its memory, stop it; stdin: how to start it
    take <app> / give <app>  receive / send the app's data
    arrive <app>             check its databases and write its own paths for this machine; stdin: paths
    configure                settings of the Hub, the door and the services; stdin
    activate                 the data is ours from here on: record it and start; stdin: number of the handover
    begin-return, renew, cancel-return, commit-return    the way back, decided here while this side holds the data
    adopt <from>             this Spark has a copy of ~/hoard-travel of one that died: go on with the trip here
    yield <epoch> <to>       this Spark is back and another one went on with the trip: step aside, keep what is here
    drop <app>               put a copy that no longer counts aside
    bundle <name>, paths <app>, read <file>    small things in and out
    retire                   stop everything and close the private network's ports
    status, log <service>, may-run, serve
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import os
import platform
import pwd
import re
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Iterator, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import placement_remote as pr                                                              # noqa: E402
import travel_carry as carry                                                               # noqa: E402
import travel_paths as paths                                                               # noqa: E402
from travel_state import HOME_ENV, HUB, LEASE_S, Record                                    # noqa: E402

PROTOCOL = 1
HOME = Path(os.environ.get(HOME_ENV) or Path(__file__).resolve().parents[1]).expanduser()
APPS, HUB_DIR = HOME / "apps", HOME / "hub"
RECORD = Record.of_node(HOME)
KEPT_WITH_CODE = {"data", "venv", "node_modules", "extra", ".travel-ready"}
os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
os.environ[HOME_ENV] = str(HOME)


def settings() -> dict[str, Any]:
    return {"units": "hoard-travel", "hub_port": 8810, "link_port": 8811, "runtime_units": False, "serve": True,
            **(carry.read_json(HOME / "node.json", {}) or {})}


def say(text: str, **more: Any) -> None:
    print(json.dumps({"say": text, **more}, ensure_ascii=False), flush=True)


def run(args: list[str], *, timeout: float = 60, **kwargs: Any) -> subprocess.CompletedProcess:
    return subprocess.run(args, stdin=kwargs.pop("stdin", subprocess.DEVNULL), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace", timeout=timeout, **kwargs)


@contextlib.contextmanager
def lock() -> Iterator[None]:
    HOME.mkdir(parents=True, exist_ok=True)
    with open(HOME / "state.lock", "a+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def app_dir(app: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", app):
        raise ValueError(f"unexpected app id: {app}")
    return HUB_DIR if app == HUB else APPS / app


# ============================================================================================ this machine
def memory() -> dict[str, int]:
    rows = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines() if ":" in line)
    return {"total_mb": int(rows["MemTotal"].split()[0]) // 1024, "available_mb": int(rows["MemAvailable"].split()[0]) // 1024}


def tailnet() -> dict[str, Any]:
    if not shutil.which("tailscale"):
        return {"state": "missing"}
    try:
        data = json.loads(run(["tailscale", "status", "--json"], timeout=10).stdout or "{}")
    except (ValueError, subprocess.TimeoutExpired):
        return {"state": "off"}
    name = str((data.get("Self") or {}).get("DNSName") or "").rstrip(".")
    devices = [{"name": str(p.get("DNSName") or p.get("HostName") or "").split(".")[0], "os": p.get("OS"), "online": bool(p.get("Online")),
                "seen": p.get("LastSeen")} for p in (data.get("Peer") or {}).values()]
    return {"state": "ready" if data.get("BackendState") == "Running" and name else "off", "name": name, "devices": devices}


def busiest() -> list[dict[str, Any]]:
    """The programs that hold most memory, so a machine that is full can say of what."""
    rows = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            text = Path(f"/proc/{pid}/status").read_text()
            rss = re.search(r"VmRSS:\s+(\d+)", text)
            if rss and int(rss[1]) > 1 << 20:
                rows.append({"name": re.search(r"Name:\s+(.+)", text)[1], "mb": int(rss[1]) // 1024})
        except OSError:
            continue
    return sorted(rows, key=lambda r: -r["mb"])[:5]


def stack_mb() -> int:
    """What Faustus, Hermes and Prometheus hold here: they are at home on this machine and share it with the trip."""
    total = 0
    for name in ("faustus", "hermes", "prometheus"):
        text = systemctl("show", "-p", "MemoryCurrent", "--value", f"{name}.service", timeout=10).stdout.strip()
        total += int(text) >> 20 if text.isdigit() and int(text) < 1 << 40 else 0
    return total


def hello() -> dict[str, Any]:
    HOME.mkdir(parents=True, exist_ok=True)
    user_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    return {"ok": True, "protocol": PROTOCOL, "host": platform.node(), "arch": platform.machine(), "home": str(HOME), "memory": memory(),
            "busiest": busiest(), "disk_free": shutil.disk_usage(HOME).free, "tailnet": tailnet(), "record": RECORD.read(), "services": services(),
            "stack": (user_home / "faustus-stack" / "faustus").is_dir(), "stack_mb": stack_mb(), "user_home": str(user_home), "ready": ready(),
            "linger": linger()}


def linger() -> bool:
    return Path(f"/var/lib/systemd/linger/{pwd.getpwuid(os.getuid()).pw_name}").exists()


def ready() -> dict[str, Any]:
    out = {}
    for folder in [HUB_DIR, *(sorted(APPS.iterdir()) if APPS.is_dir() else [])]:
        row = carry.read_json(folder / ".travel-ready")
        if isinstance(row, dict):
            code = folder / pr.CODE_REVISION
            out[HUB if folder == HUB_DIR else folder.name] = {**row, "code": code.read_text() if code.is_file() else "",
                                                              "data": (folder / "data").is_dir()}
    return out


# ============================================================================================ tools and packages
def tool_env() -> dict[str, str]:
    tools = HOME / "tools"
    return {**{k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")},
            "PATH": f"{tools}/node/bin:{tools}/bin:{os.environ.get('PATH', '/usr/bin:/bin')}",
            "UV_PYTHON_INSTALL_DIR": str(tools / "python"), "UV_CACHE_DIR": str(tools / "cache-uv"), "npm_config_cache": str(tools / "cache-npm"),
            "PLAYWRIGHT_BROWSERS_PATH": str(tools / "browsers"), "ELECTRON_CACHE": str(tools / "cache-electron")}


def tools(python: str = "3.13", node: str = "22") -> dict[str, Any]:
    folder = HOME / "tools"
    (folder / "bin").mkdir(parents=True, exist_ok=True)
    uv = folder / "bin" / "uv"
    if not uv.is_file():
        say("uv")
        done = run(["python3", "-m", "venv", str(folder / "setup")], timeout=180)
        if done.returncode == 0:
            done = run([str(folder / "setup/bin/pip"), "install", "-q", "uv"], timeout=600)
        if done.returncode == 0 and (folder / "setup/bin/uv").is_file():
            shutil.copy2(folder / "setup/bin/uv", uv)
        elif found := shutil.which("uv"):
            shutil.copy2(found, uv)
        else:
            raise RuntimeError("uv: " + done.stdout.strip()[-300:])
    if not run([str(uv), "python", "find", "--managed-python", python], env=tool_env()).stdout.strip().startswith("/"):
        say(f"Python {python}")
        done = run([str(uv), "python", "install", python], timeout=900, env=tool_env())
        if done.returncode:
            raise RuntimeError(f"Python {python}: {done.stdout.strip()[-300:]}")
    binary = folder / "node" / "bin" / "node"
    if not binary.is_file():
        say(f"Node.js {node}")
        arch = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "x64"}[platform.machine()]
        base = f"https://nodejs.org/dist/latest-v{node}.x/"
        with urllib.request.urlopen(base + "SHASUMS256.txt", timeout=30) as answer:
            listing = answer.read().decode()
        digest, name = next(line.split() for line in listing.splitlines() if line.endswith(f"linux-{arch}.tar.xz"))
        file = folder / name
        with urllib.request.urlopen(base + name, timeout=60) as answer, open(file, "wb") as fh:
            shutil.copyfileobj(answer, fh)
        import hashlib
        if hashlib.sha256(file.read_bytes()).hexdigest() != digest:
            raise RuntimeError("Node.js: the download does not match its checksum")
        shutil.rmtree(folder / "node.new", ignore_errors=True)
        (folder / "node.new").mkdir()
        with tarfile.open(file) as tar:
            tar.extractall(folder / "node.new", filter="tar")
        shutil.rmtree(folder / "node", ignore_errors=True)
        next((folder / "node.new").iterdir()).rename(folder / "node")
        shutil.rmtree(folder / "node.new", ignore_errors=True)
        file.unlink()
    return {"ok": True, "uv": run([str(uv), "--version"]).stdout.strip(), "node": run([str(binary), "--version"]).stdout.strip()}


def bundle(name: str) -> dict[str, Any]:
    """A folder of small files from the tar on stdin, whole or not at all."""
    if name not in ("icons", "at-home"):
        raise ValueError(f"unexpected bundle: {name}")
    new = HOME / f".{name}.new"
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as tar:
        tar.extractall(new, filter="data")
    shutil.rmtree(HOME / name, ignore_errors=True)
    new.rename(HOME / name)
    return {"ok": True}


def read(rel: str) -> dict[str, Any]:
    path = (HOME / rel).resolve()
    if HOME.resolve() not in path.parents or path.suffix != ".json":
        raise ValueError(f"unexpected file: {rel}")
    return {"ok": True, "json": carry.read_json(path)}


def code(app: str, revision: str, keep: str = "") -> dict[str, Any]:
    """Unpack the tar on stdin next to the code in use, then change one for the other in one go. ``keep``: folders of the app's
    data that live next to its code."""
    active = app_dir(app)
    active.parent.mkdir(parents=True, exist_ok=True)
    pr.CODE_PRESERVED = pr.CODE_PRESERVED | KEPT_WITH_CODE | {name for name in keep.split(",") if name}
    pr.reconcile_code(str(active))
    stage = active.parent / f".{active.name}-code-{uuid.uuid4().hex}"
    incoming = stage / "next"
    incoming.mkdir(parents=True)
    try:
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as tar:
            tar.extractall(incoming, filter="tar")
        (incoming / pr.CODE_REVISION).write_text(revision, encoding="utf-8")
        pr.install_code(str(active), str(stage))
    finally:
        if stage.is_dir() and not (stage / pr.CODE_PLAN).exists():
            shutil.rmtree(stage, ignore_errors=True)
    return {"ok": True, "revision": revision}


def _last(text: str, n: int = 400) -> str:
    return "\n".join(line for line in text.strip().splitlines() if line.strip())[-n:]


def _why(text: str, n: int = 300) -> str:
    """The line that says what went wrong, out of what a program wrote before it stopped."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    said = [line for line in lines if re.search(r"^(\w+\.)*\w*(Error|Exception)\b.*:|^npm (error|ERR!) (?!code|A complete log)|cannot find|not found", line, re.I)]
    return said[-1 if said and lines and lines[0].startswith("Traceback") else 0][:n] if said else _last(text, n)


def install(app: str, spec: dict[str, Any]) -> dict[str, Any]:
    """``spec``: ``{key, kind: python | node | none, python, requirements, project, extras, skip, npm, after}``."""
    folder, env, left = app_dir(app), tool_env(), []
    if spec["kind"] in ("python", "both"):
        uv, python = str(HOME / "tools/bin/uv"), str(folder / "venv/bin/python")
        if not Path(python).is_file():
            done = run([uv, "venv", "-q", "--managed-python", "-p", spec.get("python") or "3.13", str(folder / "venv")], timeout=300, env=env, cwd=folder)
            if done.returncode:
                raise RuntimeError(_last(done.stdout))
        pip = [uv, "pip", "install", "-q", "-p", python]
        wanted = [r for r in spec.get("requirements") or []]
        if wanted:
            say("paquetes de Python", app=app)
            done = run([*pip, *wanted], timeout=2400, env=env, cwd=folder)
            if done.returncode:                     # one package without a build for this machine must not stop the rest
                for one in wanted:
                    done = run([*pip, one], timeout=1200, env=env, cwd=folder)
                    if done.returncode:
                        left.append({"package": one, "why": _last(done.stdout, 200)})
        if spec.get("project"):
            done = run([*pip, "--no-deps", "-e", "."], timeout=600, env=env, cwd=folder)
            if done.returncode:                     # no build settings: the folder itself on the path does the same
                site = next((folder / "venv/lib").glob("python*/site-packages"))
                (site / "travel-app.pth").write_text(str(folder) + "\n")
    if spec["kind"] in ("node", "both"):
        say("paquetes de Node", app=app)
        for where in spec.get("folders") or ["."]:
            locked = (folder / where / "package-lock.json").is_file()
            done = run(["npm", "ci" if locked else "install", *(spec.get("npm") or ["--omit=dev"]), "--no-audit", "--no-fund"], timeout=2400,
                       env=env, cwd=folder / where)
            if done.returncode:
                raise RuntimeError(_why(done.stdout))
    for step in spec.get("after") or []:
        say(" ".join(step)[:80], app=app)
        done = run(step, timeout=2400, env=env, cwd=folder)
        if done.returncode:
            left.append({"package": " ".join(step)[:120], "why": _last(done.stdout, 200)})
    row = {**(carry.read_json(folder / ".travel-ready") or {}), "key": spec["key"], "left": left, "at": time.time()}
    carry.write_json(folder / ".travel-ready", row)
    return {"ok": True, "left": left}


# ============================================================================================ does it run here?
def _family(pid: int) -> list[int]:
    children: dict[int, list[int]] = {}
    for other in filter(str.isdigit, os.listdir("/proc")):
        with contextlib.suppress(OSError, IndexError, ValueError):
            children.setdefault(int(Path(f"/proc/{other}/stat").read_text().rsplit(")", 1)[1].split()[1]), []).append(int(other))
    out, queue = [], [pid]
    while queue:
        one = queue.pop()
        out.append(one)
        queue += children.get(one, [])
    return out


def _mb(pids: list[int]) -> float:
    total = 0
    for pid in pids:
        with contextlib.suppress(OSError, AttributeError):
            total += int(re.search(r"Pss:\s+(\d+)", Path(f"/proc/{pid}/smaps_rollup").read_text())[1])
    return round(total / 1024, 1)


def _ask(url: str, timeout: float = 3.0, **headers: str) -> tuple[Optional[int], bytes, str]:
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(urllib.request.Request(url, headers=headers), timeout=timeout) as answer:
            return answer.status, answer.read(1 << 20), answer.headers.get("Content-Type") or ""
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(4096), ""
    except (OSError, ValueError):
        return None, b"", ""


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def probe(app: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Start the app as it will run here, with data of its own that is thrown away: does it answer, what does it weigh?"""
    folder, port = app_dir(app), free_port()
    data = HOME / "probe" / app
    shutil.rmtree(data, ignore_errors=True)
    (data / "home").mkdir(parents=True)
    fill = {"{PORT}": str(port), "{DATA_DIR}": str(data / "data"), "{INSTANCE_DIR}": str(data), "{TOKEN_FILE}": str(data / "data" / "mcp-token"),
            "{HOME}": str(HOME)}

    def expand(text: str) -> str:
        for name, value in fill.items():
            text = text.replace(name, value)
        return text
    (data / "data").mkdir()
    env = {**tool_env(), "HOME": str(data / "home"), "PORT_STRICT": "1", "HOARD_NO_BROWSER": "1", "HOARD_EVENTS": "0", "HOARD_HUB_URL": "http://127.0.0.1:9",
           "HOARD_FAUSTUS_URL": "http://127.0.0.1:9", **{k: expand(str(v)) for k, v in (spec.get("env") or {}).items()}}
    env.pop(HOME_ENV, None)
    log, started = data / "log.txt", time.monotonic()
    with open(log, "wb") as out:
        process = subprocess.Popen([expand(a) for a in [spec["executable"], *spec["argv"]]], cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                   stdout=out, stderr=out, start_new_session=True)
    try:
        url, limit, status = f"http://127.0.0.1:{port}", started + float(spec.get("timeout_s") or 60) + 30, None
        while time.monotonic() < limit:
            status, body, _ = _ask(url + (spec.get("health") or "/api/health"), 2.0)
            if status is not None and status < 500:
                break
            if process.poll() is not None:
                return {"ok": False, "error": _why(log.read_text(errors="replace")) or f"exit {process.returncode}"}
            time.sleep(0.3)
        else:
            return {"ok": False, "error": _why(log.read_text(errors="replace")) or "no answer"}
        ready_s = round(time.monotonic() - started, 1)
        page, html, kind = _ask(url + "/", 10.0, Accept="text/html")
        time.sleep(float(spec.get("rest_s") or 6))
        weight = _mb(_family(process.pid))
        out = {"ok": True, "ready_s": ready_s, "memory_mb": weight, "page": bool(page == 200 and b"<" in html[:200] and "html" in kind)}
        carry.write_json(folder / ".travel-ready", {**(carry.read_json(folder / ".travel-ready") or {}), "probe": {**out, "at": time.time()}})
        return out
    finally:
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGTERM)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(10)
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
        shutil.rmtree(data, ignore_errors=True)


# ============================================================================================ data
def take(app: str) -> None:
    """The app's data arrives. Never over data that counts here."""
    source, out = sys.stdin.buffer, sys.stdout.buffer
    try:
        ask = carry.get_message(source)
        if RECORD.where(app) == "node":
            raise carry.CarryError(f"{app}: the Spark holds newer data of this app / la Spark tiene datos vigentes de esta app")
        root = app_dir(app) / ask.get("into", "data")
        carry.take(root, ask["patterns"], source, out, aside=HOME / "aside" / f"{app}-{int(time.time())}" / root.name)
    except BaseException as exc:
        with contextlib.suppress(Exception):
            carry.put_message(out, {"error": str(exc) or type(exc).__name__})
        raise SystemExit(1) from None


def give(app: str) -> None:
    """The app's data leaves. Files only this machine's paths have touched are shown as they came (``exact`` turns that off)."""
    source, out = sys.stdin.buffer, sys.stdout.buffer
    try:
        ask = carry.get_message(source)
        root = app_dir(app) / ask.get("into", "data")
        real = carry.manifest(root, ask["patterns"])
        shown = real if ask.get("exact") or ask.get("into", "data") != "data" else paths.as_it_left(real, root, record_of(app))
        _give(root, ask["patterns"], source, out, real, shown)
    except BaseException as exc:
        with contextlib.suppress(Exception):
            carry.put_message(out, {"error": str(exc) or type(exc).__name__})
        raise SystemExit(1) from None


def _give(root: Path, patterns: list[str], source: Any, out: Any, real: dict, shown: dict) -> None:
    carry.put_message(out, {"manifest": shown})
    files = carry.get_message(source)["send"]
    dressed = [rel for rel in files if shown[rel] != real.get(rel)]
    if dressed:
        raise carry.CarryError("ask again for the exact files / hay que pedir los ficheros exactos: " + ", ".join(dressed[:5]))
    carry.send_files(root, files, out)
    moved = carry.differences(real, carry.manifest(root, patterns, known=real))
    carry.put_message(out, {"moved": moved[:20]})
    if moved:
        raise carry.CarryError("changed during the copy / cambió durante la copia: " + ", ".join(moved[:5]))
    carry.get_message(source)


def record_of(app: str) -> dict[str, Any]:
    return carry.read_json(HOME / "paths" / f"{app}.json", {}) or {}


def arrive(app: str, spec: dict[str, Any]) -> dict[str, Any]:
    root = app_dir(app) / "data"
    bad = carry.check_databases(root, patterns=spec.get("patterns") or [])
    if set(bad) - set(spec.get("accept") or []):
        return {"ok": False, "bad": bad, "error": f"damaged databases: {bad} / bases de datos dañadas: {bad}"}
    done = paths.write_out(root, spec.get("pairs") or [], spec.get("patterns") or [])
    (HOME / "paths").mkdir(exist_ok=True)
    carry.write_json(HOME / "paths" / f"{app}.json", done)
    bad = carry.check_databases(root, only=[rel for rel in done["files"] if carry.database_of(rel)])
    return {"ok": not bad, "bad": bad, "changed": {rel: len(row.get("values") or [1]) for rel, row in done["files"].items()}}


def drop(app: str) -> dict[str, Any]:
    """The copy here no longer counts: out of the way of the next trip, not deleted yet."""
    if RECORD.where(app) == "node":
        return {"ok": False, "error": f"{app}: the Spark holds the data of this app"}
    folder = app_dir(app) / "data"
    if folder.is_dir():
        target = HOME / "aside" / f"{app}-{int(time.time())}"
        target.parent.mkdir(parents=True, exist_ok=True)
        folder.rename(target)
    return {"ok": True}


# ============================================================================================ services
UNIT = """[Unit]
Description={desc}
After=network-online.target

[Service]
WorkingDirectory={cwd}
{condition}ExecStart={command}
Environment={home_env}={home}
Environment=PYTHONUNBUFFERED=1
{env}Restart={restart}
RestartSec=5
TimeoutStopSec=60
KillMode=control-group
OOMScoreAdjust=800
{limits}
[Install]
WantedBy=default.target
"""


def unit_dir() -> Path:
    if settings()["runtime_units"]:
        return Path(os.environ["XDG_RUNTIME_DIR"]) / "systemd" / "user"
    return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".config" / "systemd" / "user"


def unit(which: str) -> str:
    return f"{settings()['units']}-{which}.service"


def systemctl(*args: str, timeout: float = 90) -> subprocess.CompletedProcess:
    return run(["systemctl", "--user", *args], timeout=timeout)


def services() -> dict[str, str]:
    return {which: systemctl("is-active", unit(which)).stdout.strip() or "unknown" for which in ("front", "hub")}


def restarts(which: str) -> int:
    """How many times systemd has had to start it again: a Hub that falls over and over will not answer by waiting."""
    text = systemctl("show", "-p", "NRestarts", "--value", unit(which), timeout=10).stdout.strip()
    return int(text) if text.isdigit() else 0


def write_units(env: dict[str, str], memory_max_mb: int = 0) -> None:
    """The Hub starts again whatever ended it, «Stop Hub» on the phone included: away from home nobody else could start it.
    ``ExecCondition`` keeps it from doing so when this machine is not in charge."""
    folder = unit_dir()
    folder.mkdir(parents=True, exist_ok=True)
    me = f"/usr/bin/python3 {HOME}/bin/travel_node.py"
    lines = "".join(f'Environment="{k}={v}"\n' for k, v in env.items())
    texts = {
        "front": UNIT.format(desc="Hoard travel: door", cwd=HOME, condition="", command=f"{me} serve", home_env=HOME_ENV, home=HOME, env="",
                             restart="always", limits="MemoryMax=512M\n"),
        "hub": UNIT.format(desc="Hoard travel: Hub and apps", cwd=HUB_DIR, condition=f"ExecCondition={me} may-run\n",
                           command=f"{HUB_DIR}/venv/bin/python -m hoard_link.hub --no-window", home_env=HOME_ENV, home=HOME, env=lines, restart="always",
                           limits=f"MemoryMax={memory_max_mb}M\n" if memory_max_mb else ""),
    }
    changed = False
    for which, text in texts.items():
        path = folder / unit(which)
        if not path.is_file() or path.read_text() != text:
            path.write_text(text)
            changed = True
    if changed:
        systemctl("daemon-reload")


def _stay() -> None:
    """The services of a person end with their last session unless the machine is told to keep them, as the Sparks of the family's
    services already are. Asked before the handover: without it the trip would end when the PC's connection closes."""
    if settings()["runtime_units"] or linger():
        return
    user = pwd.getpwuid(os.getuid()).pw_name
    if run(["loginctl", "enable-linger"], timeout=15).returncode or not linger():
        run(["sudo", "-n", "loginctl", "enable-linger", user], timeout=15)
    if not linger():
        raise RuntimeError("this Spark would stop everything when nobody has a session on it / esta Spark lo pararía todo en cuanto nadie tuviera una sesión abierta")


def configure(spec: dict[str, Any]) -> dict[str, Any]:
    """``{files: {path under ~/hoard-travel: text or JSON}, gone: [paths], front, env, memory_max_mb, node}``."""
    if RECORD.away():
        return {"ok": False, "error": "a trip is on / hay un viaje en marcha"}
    if spec.get("node"):
        carry.write_json(HOME / "node.json", {**(carry.read_json(HOME / "node.json", {}) or {}), **spec["node"]})
    _stay()
    for rel in spec.get("gone") or []:
        target = (HOME / rel).resolve()
        if HOME.resolve() in target.parents:
            shutil.rmtree(target, ignore_errors=True) if target.is_dir() else target.unlink(missing_ok=True)
    for rel, value in (spec.get("files") or {}).items():
        target = (HOME / rel).resolve()
        if HOME.resolve() not in target.parents:
            raise ValueError(f"outside the travel folder: {rel}")
        if isinstance(value, str):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(value, encoding="utf-8")
        else:
            carry.write_json(target, value)
    if spec.get("front") is not None:
        carry.write_json(HOME / "front.json", spec["front"])
    if spec.get("env") is not None:
        units = {"env": spec["env"], "memory_max_mb": int(spec.get("memory_max_mb") or 0)}
        carry.write_json(HOME / "units.json", units)
        write_units(**units)
    return {"ok": True}


def _enable(which: str) -> None:
    options = ["--runtime"] if settings()["runtime_units"] else []
    systemctl("enable", *options, unit(which))


def _disable(which: str) -> None:
    options = ["--runtime"] if settings()["runtime_units"] else []
    systemctl("disable", *options, unit(which))


def activate(spec: dict[str, Any]) -> dict[str, Any]:
    """From here on this side writes. Asked twice with the same number, it only makes sure that everything is up."""
    with lock():
        data = RECORD.read()
        if data[HUB] == "node" and data.get("trip") != spec["trip"]:
            return {"ok": False, "error": "another trip is on here / aquí hay otro viaje en marcha"}
        if int(spec["epoch"]) <= int(data.get("refused") or 0):
            return {"ok": False, "error": "that handover was called off / ese relevo se anuló"}
        RECORD.write({**data, "epoch": int(spec["epoch"]), "trip": spec["trip"], HUB: "node", "phase": "active", "pass": "", "since": time.time(),
                      "apps": {**data["apps"], **{app: "node" for app in spec["apps"]}}})
    for which in ("front", "hub"):
        _enable(which)
    systemctl("reset-failed", unit("hub"))
    systemctl("restart", unit("front"))
    started = systemctl("start", unit("hub"))
    return {"ok": started.returncode == 0, "error": started.stdout.strip()[-300:], "services": services()}


def begin_return(epoch: int) -> dict[str, Any]:
    """Stop writing, keep holding: until ``commit-return`` this side has the data and can go on with it."""
    with lock():
        data = RECORD.read()
        if data[HUB] != "node" and "node" not in data["apps"].values():
            RECORD.write({**data, "refused": max(int(epoch), int(data.get("refused") or 0))})      # a late start cannot take over now
            return {"ok": True, "home": True, "record": data}
        if data.get("phase") == "moved":
            return {"ok": False, "code": "moved", "error": f"{data.get('to')} went on with the trip / {data.get('to')} siguió con el viaje", "record": data}
        if int(data["epoch"]) != int(epoch):
            return {"ok": False, "code": "epoch", "error": "the handover numbers do not match / los relevos no coinciden", "record": data}
        ticket = uuid.uuid4().hex
        RECORD.write({**data, "phase": "returning", "pass": ticket, "lease": time.time() + LEASE_S})
    stopped = systemctl("stop", unit("hub"), timeout=150)
    if stopped.returncode or systemctl("is-active", unit("hub")).stdout.strip() in ("active", "activating", "deactivating"):
        cancel_return(ticket)
        return {"ok": False, "error": "the Hub did not stop on the Spark / el Hub no se ha parado en la Spark: " + stopped.stdout.strip()[-200:]}
    held = {app: carry.in_use(app_dir(app) / "data")[:3] for app in [HUB, *(a for a, where in data["apps"].items() if where == "node")]}
    held = {app: names for app, names in held.items() if names}
    if held:
        cancel_return(ticket)
        return {"ok": False, "error": "still open on the Spark / siguen abiertos en la Spark: " + json.dumps(held)}
    refused = {app: carry.fold_journals(app_dir(app) / "data") for app in [HUB, *data["apps"]]}
    return {"ok": True, "pass": ticket, "record": RECORD.read(), "journals": {a: r for a, r in refused.items() if r}}


def renew(ticket: str) -> dict[str, Any]:
    with lock():
        data = RECORD.read()
        if data.get("phase") != "returning" or data.get("pass") != ticket:
            return {"ok": False, "code": "pass", "error": "this return is no longer the one under way / esta vuelta ya no es la que está en marcha"}
        RECORD.write({**data, "lease": time.time() + LEASE_S})
    return {"ok": True}


def cancel_return(ticket: str = "") -> dict[str, Any]:
    """Carry on here with what we had."""
    with lock():
        data = RECORD.read()
        if data.get("phase") != "returning" or (ticket and data.get("pass") != ticket):
            return {"ok": False, "error": "no return under way / no hay ninguna vuelta en marcha"}
        RECORD.write({**data, "phase": "active", "pass": ""})
    if data[HUB] == "node":
        systemctl("start", unit("hub"))
    return {"ok": True, "services": services()}


def commit_return(ticket: str, spec: dict[str, Any]) -> dict[str, Any]:
    """The PC has checked its copy. This write is the handover. Asked again with the same pass, it answers the same."""
    with lock():
        data = RECORD.read()
        if data.get("done") == ticket and ticket:
            return {"ok": True, "epoch": data["epoch"], "already": True}
        if data.get("phase") != "returning" or data.get("pass") != ticket:
            return {"ok": False, "code": "pass", "error": "this return is no longer the one under way / esta vuelta ya no es la que está en marcha"}
        hub = bool(spec.get("hub"))
        data = RECORD.hand_over("pc", list(spec["apps"]), hub=hub, phase="home" if hub else "active", **{"pass": "", "done": ticket})
    return {"ok": True, "epoch": data["epoch"]}


def adopt(dead: str) -> dict[str, Any]:
    """Another Spark had the trip and is gone; its folder was copied here. The number goes up by more than any return can add,
    so whoever compares the two sees which one went on."""
    with lock():
        data = RECORD.read()
        if data[HUB] != "node":
            return {"ok": False, "error": "this copy was not on a trip / esta copia no estaba de viaje"}
        data = RECORD.write({**data, "epoch": int(data["epoch"]) + 1000, "phase": "active", "pass": "", "adopted": {"from": dead, "at": time.time()}})
    write_units(**(carry.read_json(HOME / "units.json", {}) or {"env": {}}))
    (HOME / "published.json").unlink(missing_ok=True)
    for which in ("front", "hub"):
        _enable(which)
    systemctl("restart", unit("front"))
    started = systemctl("start", unit("hub"))
    return {"ok": started.returncode == 0, "epoch": data["epoch"], "error": started.stdout.strip()[-300:], "services": services(), "published": publish()}


def yield_to(epoch: int, other: str) -> dict[str, Any]:
    with lock():
        data = RECORD.read()
        if int(epoch) <= int(data["epoch"]):
            return {"ok": False, "error": "the other one does not have a higher number / la otra no tiene un número más alto"}
        RECORD.write({**data, "phase": "moved", "pass": "", "to": other, "to_epoch": int(epoch)})
    for which in ("hub", "front"):
        systemctl("stop", unit(which), timeout=150)
        _disable(which)
    unpublish()
    return {"ok": True, "services": services()}


def may_run() -> int:
    """Asked by the service before it starts the Hub. ``witness`` is a program that whoever watches several Sparks may leave here."""
    data = RECORD.read()
    if data[HUB] != "node" or data.get("phase") != "active":
        return 1
    witness = HOME / "witness"
    if witness.is_file() and os.access(witness, os.X_OK):
        try:
            return min(run([str(witness), str(data["epoch"])], timeout=75).returncode, 254)
        except (OSError, subprocess.TimeoutExpired):
            return 1
    return 0


def retire() -> dict[str, Any]:
    if RECORD.away():
        return {"ok": False, "error": "the Hub's data is still here / los datos del Hub siguen aquí"}
    for which in ("hub", "front"):
        systemctl("stop", unit(which))
        _disable(which)
    unpublish()
    return {"ok": True, "services": services()}


# ============================================================================================ private network
def _serve(*args: str) -> subprocess.CompletedProcess:
    done = run(["tailscale", "serve", *args], timeout=25)
    if done.returncode:
        done = run(["sudo", "-n", "tailscale", "serve", *args], timeout=25)
    return done


def _served() -> dict[int, str]:
    try:
        web = json.loads(run(["tailscale", "serve", "status", "--json"], timeout=10).stdout or "{}").get("Web") or {}
    except ValueError:
        return {}
    out = {}
    for host, site in web.items():
        port = str(host).rpartition(":")[2]
        out[int(port) if port.isdigit() else 443] = str(((site.get("Handlers") or {}).get("/") or {}).get("Proxy") or "")
    return out


def publish() -> dict[str, Any]:
    """Open each port of the door on this machine's private name. A port somebody else uses is left alone and named."""
    if not settings()["serve"]:
        return {"ok": True, "open": [], "taken": []}
    front, open_now, taken, mine = carry.read_json(HOME / "front.json", {}) or {}, _served(), [], []
    for route in front.get("routes") or []:
        port, target = int(route["public"].rpartition(":")[2]), f"http://127.0.0.1:{route['listen']}"
        if open_now.get(port) not in (None, target) and not re.search(r":2\d{4}$", open_now[port]):
            taken.append({"app": route["app"], "port": port, "by": open_now[port]})
            continue
        if open_now.get(port) != target:
            done = _serve("--bg", f"--https={port}", target)
            if done.returncode:
                taken.append({"app": route["app"], "port": port, "by": done.stdout.strip()[-200:]})
                continue
        mine.append(port)
    carry.write_json(HOME / "published.json", sorted(mine))
    return {"ok": True, "open": mine, "taken": taken}


def unpublish() -> None:
    if not settings()["serve"]:
        return
    now = _served()
    for port in carry.read_json(HOME / "published.json", []) or []:
        if re.search(r"127\.0\.0\.1:2\d{4}$", now.get(port, "")):
            _serve(f"--https={port}", "off")
    (HOME / "published.json").unlink(missing_ok=True)


# ============================================================================================ looks
def hub_health() -> Optional[dict[str, Any]]:
    status, body, _ = _ask(f"http://127.0.0.1:{settings()['hub_port']}/api/health", 3.0)
    try:
        return json.loads(body) if status == 200 else None
    except ValueError:
        return None


def status() -> dict[str, Any]:
    return {"ok": True, "record": RECORD.read(), "services": services(), "restarts": restarts("hub"), "hub": hub_health(), "memory": memory(), "now": time.time(),
            "disk_free": shutil.disk_usage(HOME).free}


def log(which: str, lines: int = 40) -> dict[str, Any]:
    if which in ("front", "hub"):
        text = ""
        with contextlib.suppress(subprocess.TimeoutExpired, OSError):
            text = run(["journalctl", "--user", "-u", unit(which), "-n", str(lines), "--no-pager", "-o", "cat"], timeout=15).stdout
    else:
        path = HUB_DIR / "data" / "logs" / f"{which}.log"
        text = path.read_text(errors="replace")[-6000:] if path.is_file() else ""
    return {"ok": True, "lines": text.splitlines()[-lines:]}


# ============================================================================================ the service: door and keeper
def _keep(stop: threading.Event) -> None:
    """A return the PC has forgotten (it lost power, or the network) does not leave the person without their apps."""
    while not stop.wait(5.0):
        with contextlib.suppress(Exception):
            data = RECORD.read()
            if data.get("phase") == "returning" and time.time() > float(data.get("lease") or 0):
                print("return without news of the PC: carrying on here", flush=True)
                cancel_return(str(data.get("pass") or ""))


def serve() -> None:
    import travel_front

    stop, quiet = asyncio.Event(), threading.Event()
    threading.Thread(target=_keep, args=(quiet,), daemon=True).start()

    async def main() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        await travel_front.run(lambda: carry.read_json(HOME / "front.json", {}) or {}, RECORD.read, stop)
    asyncio.run(main())
    quiet.set()


def main(argv: list[str]) -> int:
    command, rest = (argv[1] if len(argv) > 1 else ""), argv[2:]

    def body() -> dict[str, Any]:
        raw = sys.stdin.buffer.read()
        return json.loads(raw) if raw.strip() else {}
    if command in ("take", "give"):
        (take if command == "take" else give)(rest[0])
        return 0
    if command == "serve":
        serve()
        return 0
    if command == "may-run":
        return may_run()
    commands: dict[str, Any] = {
        "adopt": lambda: adopt(*rest), "yield": lambda: yield_to(int(rest[0]), rest[1]),
        "hello": hello, "status": status, "tools": lambda: tools(*rest), "code": lambda: code(*rest), "bundle": lambda: bundle(rest[0]),
        "read": lambda: read(rest[0]), "paths": lambda: {"ok": True, "paths": record_of(rest[0])}, "install": lambda: install(rest[0], body()),
        "probe": lambda: probe(rest[0], body()), "arrive": lambda: arrive(rest[0], body()), "drop": lambda: drop(rest[0]), "configure": lambda: configure(body()),
        "activate": lambda: activate(body()), "begin-return": lambda: begin_return(int(rest[0])), "renew": lambda: renew(rest[0]),
        "cancel-return": lambda: cancel_return(*rest), "commit-return": lambda: commit_return(rest[0], body()), "retire": retire, "publish": publish,
        "log": lambda: log(rest[0]), "protocol": lambda: {"ok": True, "protocol": PROTOCOL},
    }
    if command not in commands:
        print(__doc__)
        return 2
    try:
        answer = commands[command]()
    except Exception as exc:  # noqa: BLE001 - the PC reads the reason
        answer = {"ok": False, "error": f"{exc}" or type(exc).__name__}
    print(json.dumps(answer, ensure_ascii=False), flush=True)
    return 0 if answer.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
