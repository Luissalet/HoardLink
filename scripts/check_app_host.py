#!/usr/bin/env python3
"""Check on this machine that the hosted apps behave the same under the app host as on their own.

    python scripts/check_app_host.py                     # every app beside this repository that declares x-family.hosted
    python scripts/check_app_host.py --apps drucker atlas
    python scripts/check_app_host.py --enable            # and turn hosting on in <data>/app-host.json for the ones that pass

Each app runs twice with its own empty data in a temporary folder and on free ports: first exactly as on its own, then under
the host. In both runs its page, the files the page loads, its routes without parameters and its read-only tools without
required arguments are asked, and the answers compared. Under the host it is also put to sleep, woken by a request, killed
and woken again, and a neighbour is watched meanwhile. Nothing of the installed apps, their data or the running Hub is
touched. Exit code 1 when an app fails.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import psutil  # noqa: E402

from hoard_link.hub import app_host, drift, procs, registry  # noqa: E402
from hoard_link.hub.host_front import memory  # noqa: E402

VOLATILE = re.compile(r"(^now|^ts|_at|_ts|last_run|time|date|uptime|elapsed|duration|ms|pid|port|url|started|session|token|path|dir|root|hosted|(free|used)(_[mg]i?b|_bytes)?|percent|seconds|_s|id|nonce|_code|version)$", re.I)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def ask(url: str, *, body: Any = None, token: str = "", timeout: float = 30.0) -> tuple[Optional[int], str, bytes]:
    headers = {"Accept": "*/*", **({"Authorization": "Bearer " + token} if token else {}),
               **({"Content-Type": "application/json"} if body is not None else {})}
    request = urllib.request.Request(url, headers=headers, data=None if body is None else json.dumps(body).encode("utf-8"))
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as answer:
            return answer.status, answer.headers.get("Content-Type", ""), answer.read()
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.headers.get("Content-Type", ""), exc.read()
    except Exception as exc:  # noqa: BLE001
        return None, type(exc).__name__, b""


def shape(value: Any, depth: int = 0) -> Any:
    """What two runs must share: structure and plain values, not clocks, paths or identifiers."""
    if isinstance(value, dict):
        return {k: "…" if VOLATILE.search(k) else shape(v, depth + 1) for k, v in sorted(value.items())} if depth < 6 else "…"
    if isinstance(value, list):
        return [shape(v, depth + 1) for v in value[:50]] if depth < 6 else len(value)
    if isinstance(value, (int, float)) and (1.6e9 < value < 2.2e9 or 1.6e12 < value < 2.2e12):
        return "…"                          # a moment
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, str) and re.fullmatch(r"(?=.*\d)(?=.*[a-z])(?=.*[A-Z])[\w-]{10,}", value):
        return "…"                          # a random code
    if isinstance(value, str) and (len(value) > 400 or re.search(r"\d{4}-\d\d-\d\d|[0-9a-f]{12}|\d+\.\d+\.\d+\.\d+", value)):
        return "…"
    return value


def summary(answer: tuple[Optional[int], str, bytes], replace: dict[str, str]) -> Any:
    status, kind, body = answer
    text = body.decode("utf-8", "replace")
    for old, new in replace.items():
        text = text.replace(old, new)
    try:
        return [status, kind.split(";")[0], shape(json.loads(text))]
    except ValueError:
        return [status, kind.split(";")[0], len(re.sub(r"[0-9a-zA-Z_-]{20,}", "", text)) if "html" in kind else len(body)]


def visit(base: str, app: registry.App, token: str, replace: dict[str, str]) -> dict[str, Any]:
    """Ask the app what its page, its routes and its tools answer."""
    seen: dict[str, Any] = {}

    def get(path: str) -> bytes:
        answer = ask(base + path, token=token)
        seen["GET " + path] = summary(answer, replace)
        return answer[2]
    page = get("/").decode("utf-8", "replace")
    for name in sorted({m for m in re.findall(r"""(?:src|href)=["'](/?[\w./-]+\.(?:js|css|png|svg|ico|woff2|json))["']""", page)}):
        get("/" + name.lstrip("/"))
    get(app.health_path)
    try:
        paths = json.loads(ask(base + "/openapi.json")[2])["paths"]
    except (ValueError, KeyError, TypeError):
        paths = {}
    for path, methods in sorted(paths.items()):
        operation = methods.get("get")
        if operation is None or "{" in path or any(p.get("required") for p in operation.get("parameters") or []):
            continue
        if re.search(r"stream|events|/open|launch|quit|shutdown", path):
            continue                        # an endless answer, or one that acts on the desktop
        get(path)
    try:
        tools = json.loads(ask(base + "/api/agent/tools", token=token)[2])
        tools = tools.get("tools") if isinstance(tools, dict) else tools
    except ValueError:
        tools = []
    seen["tools"] = sorted(t["name"] for t in tools or [])
    for tool in tools or []:
        schema = tool.get("inputSchema") or tool.get("input_schema") or tool.get("parameters") or {}
        if (tool.get("annotations") or {}).get("readOnlyHint") is not True or schema.get("required"):
            continue
        answer = ask(base + "/api/agent/call", token=token,
                     body={"name": tool["name"], "tool": tool["name"], "arguments": {}, "caller": "hub"})
        seen["tool " + tool["name"]] = summary(answer, replace)
    return seen


def same(key: str, before: Any, after: Any, *, current: bool) -> bool:
    """Whether two answers are the same. An app whose vendored copy is behind the Hub's serves other shared files under the
    host (that is what it is for): then new answers and other sizes are fine, and the rest still has to match."""
    if before == after:
        return True
    if before is None:
        return not current
    if key == "tools":
        return not current and set(before) <= set(after or ())
    if not current and isinstance(before[0], int) and before[0] >= 400 and after and after[0] == 200:
        return True                         # a route that only the newer shared library has
    if after is None or before[:2] != after[:2]:
        return False
    if key == "GET /api/agent/tools" and not current:
        return True                         # the shared library brings tools of its own; "tools" compares the names
    return "random" in key or not current and isinstance(before[2], int) and isinstance(after[2], int)


def difference(before: Any, after: Any, where: str = "") -> str:
    """The first place where two answers differ."""
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted({*before, *after}):
            if before.get(key) != after.get(key):
                return difference(before.get(key), after.get(key), f"{where}.{key}")
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        for index, (one, other) in enumerate(zip(before, after)):
            if one != other:
                return difference(one, other, f"{where}[{index}]")
    return f"{where or 'answer'}: {str(before)[:160]} / {str(after)[:160]}"


def tree(pid: int) -> dict[str, Any]:
    root = psutil.Process(pid)
    family = [root, *root.children(recursive=True)]
    return {"processes": len(family), "memory_mb": round(sum(memory(p) for p in family), 1)}


def visible_consoles(pids: set[int]) -> int:
    """Windows: console windows on the screen that belong to these processes."""
    if os.name != "nt":
        return 0
    import ctypes
    from ctypes import wintypes
    user, found = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(window, _):
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(window, ctypes.byref(pid))
        if pid.value in pids and user.IsWindowVisible(window):
            found.append(window)
        return True
    user.EnumWindows(each, 0)
    return len(found)


class Run:
    """One app in one folder of its own, with the variables and arguments its manifest declares for a separate copy."""

    def __init__(self, app: registry.App, folder: Path, port: int):
        self.app, self.folder, self.port = app, folder, port
        descriptor = app.family.get("isolated_instance") or {}
        self.data = folder / "data"
        self.data.mkdir(parents=True)
        values = {"PORT": str(port), "DATA_DIR": str(self.data / descriptor.get("data_subdir", "")).rstrip("/\\"),
                  "INSTANCE_DIR": str(folder), "TOKEN_FILE": str(self.data / "mcp-token")}
        Path(values["DATA_DIR"]).mkdir(parents=True, exist_ok=True)
        argv = descriptor.get("argv") or []
        argv = argv.split() if isinstance(argv, str) else argv
        argv = argv or [*app.launch.argv, *([app.launch.port_argument, "{PORT}"] if app.launch.port_argument else [])]
        self.argv = [re.sub(r"\{([A-Z_]+)\}", lambda m: values.get(m[1], m[0]), str(a)) for a in argv]
        self.token_file = Path(values["DATA_DIR"]) / "mcp-token"
        self.env = {**app.launch.env, "HOARD_HUB_URL": "http://127.0.0.1:9", "HOARD_HUB_AUTOSTART": "0", "HOARD_SKILLS": "0",
                    "HOARD_APP_URL": f"http://127.0.0.1:{port}"}
        for key, value in (("data_env", values["DATA_DIR"]), ("port_env", str(port)), ("token_env", str(self.token_file))):
            if descriptor.get(key):
                self.env[descriptor[key]] = value
        for key, value in (descriptor.get("env") or {}).items():
            self.env[key] = re.sub(r"\{([A-Z_]+)\}", lambda m: values.get(m[1], m[0]), str(value))
        self.ok = bool(descriptor) and not descriptor.get("unsupported")

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def token(self) -> str:
        try:
            return self.token_file.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def environment(self) -> dict[str, str]:
        out = {**os.environ, "PYTHONUNBUFFERED": "1"}
        for key, value in self.env.items():
            out.pop(key, None) if value is None else out.update({key: str(value)})
        return out

    def wait(self, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            status, _, body = ask(self.base + self.app.health_path, timeout=2)
            if status is not None and status < 500:
                return True
            time.sleep(0.02)
        return False


def alone(app: registry.App, folder: Path, port: int) -> dict[str, Any]:
    run = Run(app, folder, port)
    if not run.ok:
        raise RuntimeError("its manifest has no x-family.isolated_instance: it cannot run with data of its own")
    with open(folder / "app.log", "wb") as log:
        started = time.monotonic()
        proc = subprocess.Popen([app.launch.executable, *run.argv], cwd=app.launch.cwd, env=run.environment(),
                                stdin=subprocess.DEVNULL, stdout=log, stderr=log, **procs._detached_kwargs())
        try:
            if not run.wait(app.launch.readiness_timeout_s + 20):
                raise RuntimeError("it does not start on its own: " + (folder / "app.log").read_text("utf-8", "replace")[-400:])
            ready = round((time.monotonic() - started) * 1000)
            answers = visit(run.base, app, run.token, {str(folder): "", folder.as_posix(): "", json.dumps(str(folder))[1:-1]: ""})
            return {"ready_ms": ready, **tree(proc.pid), "answers": answers}
        finally:
            procs.terminate_tree(proc.pid)


class Host:
    def __init__(self, folder: Path):
        self.port, self.folder = free_port(), folder
        folder.mkdir(parents=True)
        with open(folder / "front.log", "ab") as log:
            self.proc = subprocess.Popen([sys.executable, str(REPO / "hoard_link/hub/host_front.py"), "--port", str(self.port),
                                          "--folder", str(folder / "host")], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                         **procs._detached_kwargs())
        for _ in range(200):
            if ask(f"http://127.0.0.1:{self.port}/api/health", timeout=1)[0] == 200:
                return
            time.sleep(0.05)
        raise RuntimeError("the front does not answer: " + (folder / "front.log").read_text("utf-8", "replace")[-600:])

    def call(self, path: str, body: Any = None) -> dict[str, Any]:
        return json.loads(ask(f"http://127.0.0.1:{self.port}{path}", body=body, timeout=120)[2] or b"{}")

    def row(self, app_id: str) -> dict[str, Any]:
        return next((r for r in self.call("/status").get("apps", []) if r["id"] == app_id), {})

    def open(self, run: Run) -> dict[str, Any]:
        app = run.app
        command = app_host.app_command(app.launch.executable, run.argv)
        return self.call("/open", {"app": {
            "id": app.id, "name": app.name, "port": run.port, "cwd": app.launch.cwd, "app_dir": app.folder,
            **command, **app_host.shared_code(app, command["kind"]), "python": app.launch.executable,
            "base_python": app_host.base_python(app.launch.executable) if command["kind"] == "python" else None, "env": run.env,
            "logs_dir": str(run.folder), "token_file": str(run.token_file),
            "data_dir": str(run.data), "service": app.expect_service, "health": app.health_path, "sleep": True, "idle_s": 3600,
            "timeout": app.launch.readiness_timeout_s + 20}})

    def close(self) -> None:
        try:
            self.call("/quit", {})
            self.proc.wait(30)
        except Exception:  # noqa: BLE001
            procs.terminate_tree(self.proc.pid)


def hosted(host: Host, app: registry.App, folder: Path, port: int, before: dict[str, Any]) -> dict[str, Any]:
    run, problems = Run(app, folder, port), []

    def expect(what: str, true: Any) -> None:
        if not true:
            problems.append(what)
    opened = host.open(run)
    if not opened.get("ok"):
        return {"problems": ["its port could not be opened: " + str(opened.get("error"))]}
    asleep = json.loads(ask(run.base + app.health_path)[2] or b"{}")
    expect("the health check of a sleeping app does not name it", asleep.get("service") == app.expect_service or not app.expect_service)
    expect("a health check loaded the app", host.row(app.id).get("state") == "asleep")
    started = time.monotonic()
    first = ask(run.base + "/")
    ready = round((time.monotonic() - started) * 1000)
    expect(f"its first page answered {first[0]}", first[0] == before["answers"]["GET /"][0])
    row = host.row(app.id)
    if row.get("state") != "loaded":
        return {"problems": problems + [f"it did not load under the host ({row.get('state')}): {row.get('error')}"],
                "log": (folder / f"{app.id}.log").read_text("utf-8", "replace")[-1500:]}
    expect(f"it needed its own copy of the shared library: {row.get('error')}", row.get("library") == "hub")
    answers = visit(run.base, app, run.token, {str(folder): "", folder.as_posix(): "", json.dumps(str(folder))[1:-1]: ""})
    behind = sum(len(part) for copy in drift.find_vendored(app.folder, app_host.LIBRARY) for part in drift.plan_tree(app_host.LIBRARY, copy))
    behind += bool(drift.vendored_js_stale(app.folder, app_host.LIBRARY_JS / "hoard-link.js"))
    behind += sum(map(len, drift.vendored_js_commons_plan(app.folder, app_host.LIBRARY_JS / "hoard-commons") or ()))
    different = [k for k in sorted(set(answers) | set(before["answers"]))
                 if not same(k, before["answers"].get(k), answers.get(k), current=not behind)]
    use = tree(row["pid"])
    expect("a console window is on the screen", not visible_consoles({row["pid"], *[p.pid for p in psutil.Process(row["pid"]).children(recursive=True)]}))
    # sleep and wake
    expect("it could not be put to sleep", host.call("/sleep", {"id": app.id}).get("ok") and not psutil.pid_exists(row["pid"]))
    tools = ask(run.base + "/api/agent/tools", token=run.token)
    expect("the tool list of the sleeping app is not given",
           not before["answers"]["tools"] or tools[0] == 200 and host.row(app.id).get("state") == "asleep")
    started = time.monotonic()
    with ThreadPoolExecutor(8) as pool:                      # several callers at once find it asleep
        codes = list(pool.map(lambda _: ask(run.base + "/")[0], range(8)))
    woken = round((time.monotonic() - started) * 1000)
    expect(f"eight simultaneous callers of the sleeping app got {codes}", set(codes) == {first[0]})
    # its process dies: the next request finds it again
    pid = host.row(app.id).get("pid")
    psutil.Process(pid).kill()
    time.sleep(0.3)
    expect("it did not come back after its process died", ask(run.base + "/")[0] == first[0] and host.row(app.id).get("pid") != pid)
    closed = host.call("/close", {"id": app.id})
    expect("it did not close", closed.get("ok"))
    with socket.socket() as sock:
        try:
            if os.name != "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)      # what a server does there
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            problems.append(f"its port is not free after closing: {exc}")
    return {"ready_ms": ready, "wake_ms": woken, **use, "different": different, "copy_behind": behind,
            "answers": len(answers), "changed": {k: difference(before["answers"].get(k), answers.get(k)) for k in different},
            "problems": problems + ([f"{len(different)} answer(s) differ: " + ", ".join(different[:6])] if different else [])}


def candidates(roots: list[str], wanted: list[str]) -> list[registry.App]:
    out = []
    for app in registry.scan(roots):
        if (app.id in wanted) if wanted else app_host.declared(app)["ok"]:
            out.append(app)
    return out


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--roots", nargs="*", default=[str(REPO.parent)])
    parser.add_argument("--apps", nargs="*", default=[])
    parser.add_argument("--keep", action="store_true", help="keep the temporary folder")
    parser.add_argument("--json", metavar="FILE", help="write the whole result here")
    parser.add_argument("--enable", action="store_true", help="turn hosting on in this Hub's data for the apps that pass, off for the rest")
    parser.add_argument("--data-dir", default=str(REPO / "data"))
    args = parser.parse_args(argv)
    apps = candidates(args.roots, args.apps)
    if not apps:
        print("no hosted app found")
        return 1
    folder, results, host = Path(tempfile.mkdtemp(prefix="app-host-check-")), {}, None
    try:
        host = Host(folder / "front")
        front_mb = host.call("/status").get("memory_mb")
        for app in apps:
            port, row = free_port(), {}
            try:
                if not app.launchable:
                    raise RuntimeError(app.launch_reason)
                row["alone"] = alone(app, folder / app.id / "alone", port)
                if host.call("/status").get("ok") is not True:      # a front with nothing to serve ends within a minute, and some apps take longer to look at
                    host.close()
                    host = Host(folder / f"front-{app.id}")
                row["hosted"] = hosted(host, app, folder / app.id / "hosted", port, row["alone"])
                row["problems"] = row["hosted"]["problems"]
            except Exception as exc:  # noqa: BLE001 - one app never stops the check of the rest
                row["problems"] = [f"{type(exc).__name__}: {exc}"]
            results[app.id] = row
            a, h = row.get("alone", {}), row.get("hosted", {})
            print(f"{'ok  ' if not row['problems'] else 'FAIL'} {app.id:12} own process {a.get('ready_ms', '-')} ms, "
                  f"{a.get('memory_mb', '-')} MB, {a.get('processes', '-')} process(es) | hosted {h.get('ready_ms', '-')} ms, "
                  f"{h.get('memory_mb', '-')} MB, {h.get('processes', '-')} process(es), 0 MB asleep | {h.get('answers', 0)} answers compared"
                  + (f", its copy is {h['copy_behind']} files behind" if h.get("copy_behind") else "")
                  + "".join(f"\n       {p}" for p in row["problems"]), flush=True)
        print(f"front: {front_mb} MB")
    finally:
        if host is not None:
            host.close()
        if not args.keep:
            shutil.rmtree(folder, ignore_errors=True)
    failed = sorted(i for i, r in results.items() if r["problems"])
    if args.json:
        Path(args.json).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.enable and len(failed) < len(results):
        path = Path(args.data_dir) / app_host.FILE_NAME
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            settings = {}
        off = set(settings.get("off") or []) - set(results) | set(failed)
        settings.update(enabled=True, off=sorted(off))
        path.write_text(json.dumps(settings, indent=1), encoding="utf-8")
        print(f"hosting is on for {len(results) - len(failed)} app(s) after the Hub restarts" + (f"; left out: {', '.join(failed)}" if failed else ""))
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
