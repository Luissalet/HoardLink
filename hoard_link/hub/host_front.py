"""One small process that keeps the port of every hosted app and loads each app when somebody uses it.

Run by path by ``app_host.py`` with the Hub's interpreter; standard library only (``psutil`` when it is there), and nothing
of the package is imported, so it stays small and an update of the Hub does not touch it.

For each app the front listens on the app's own address. While the app is asleep it answers the health check and the tool
list itself; any other request loads the app (``host_worker.py``, one process per app, with the app's own interpreter) and
waits for it, so the caller only notices a slower first answer. Traffic is then passed on byte by byte (streams and
WebSockets included). An app that nobody has used for its idle time, with no open request, no work of its own and no child
process, is closed and its memory is free again.

A request with the header ``X-Hoard-Passive`` is a look (the Hub gathering every app's agenda), not use: it does not keep the
app loaded, and the same look at a sleeping app gets the last answer while its data, its code and the date are the same.

One app per process: one that hangs or crashes takes nobody with it. A load that fails is tried again with the library the
app vendors, and then the app is started exactly as on its own, on its port.

Control (loopback): ``GET /status`` and ``POST /open | /close | /load | /sleep | /quit`` with JSON. The same port takes the
line each worker opens (its first byte is ``{``).
"""

import argparse
import base64
import collections
import contextlib
import json
import logging
import os
import pathlib
import re
import selectors
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if __package__:
    from .._process import popen_hidden, run_hidden
else:                           # run by path: only that file of the package, which has no imports of its own
    sys.path.insert(0, os.path.dirname(HERE))
    from _process import popen_hidden, run_hidden
    del sys.path[0]

SERVICE = "hoard-app-host"
WINDOWS = os.name == "nt"
REQUEST = re.compile(rb"^(GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS|CONNECT|TRACE) (\S+) HTTP/1\.[01]\r\n")
PORT_TAKEN = re.compile(r"10048|10013|address already in use|EADDRINUSE", re.I)
HEAD_MAX = 256 * 1024
FIRST_BYTE_S = 60.0
CHECK_S = 5.0
CRASHES, CRASH_WINDOW_S = 3, 600.0
CPU_IDLE = 0.01                 # an app that used more than 1 % of a core since the last look is working
LIBRARIES = ("hub", "own", "alone")
TOOLS_PATH = "/api/agent/tools"
PASSIVE = b"x-hoard-passive"
PASSIVE_LOADS = 3               # apps loaded at the same time by looks; a person's request never waits for a turn
REPLAYS, REPLAY_MAX = 12, 1024 * 1024
EMPTY_S = 60.0                  # a front with no app left ends
JOIN_S = 8.0                    # what a loaded app may take to join a new front
log = logging.getLogger("front")

try:
    import psutil
except ImportError:
    psutil = None


def hidden(**kwargs):
    if WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP       # popen_hidden adds «no console window»
    else:
        kwargs["start_new_session"] = True
    return kwargs


def listener(host, port):
    """Listen on an app's address. Exclusive on Windows, where another program could otherwise share the port."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    last = None
    for exclusive in ((True, False) if WINDOWS else (False,)):
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            if exclusive:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            elif not WINDOWS:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
            sock.listen(128)
            sock.setblocking(False)
            return sock
        except OSError as exc:          # exclusive is also refused while old connections of the port are closing
            sock.close()
            last = exc
    raise last


def ask(port, path, headers=None, timeout=3.0, public=None):
    """``(status, content type, body)`` of a loaded app, straight to its own port; ``(None, "", b"")`` without answer. It
    is told its ``public`` address, which some apps compare with the one they know."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    headers = {**(headers or {}), "Host": f"127.0.0.1:{public or port}"}
    try:
        with opener.open(urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers), timeout=timeout) as r:
            return r.status, r.headers.get("Content-Type", "application/json"), r.read()
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, "", b""
    except Exception:  # noqa: BLE001 - no answer is an answer
        return None, "", b""


def reply(conn, status, body, content_type="application/json; charset=utf-8", head_only=False, extra=()):
    if not isinstance(body, bytes):
        body = json.dumps(body, ensure_ascii=False).encode("utf-8")
    text = {200: "OK", 307: "Temporary Redirect", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
            409: "Conflict", 503: "Service Unavailable"}.get(status, "OK")
    lines = [f"HTTP/1.1 {status} {text}", f"Content-Type: {content_type}", f"Content-Length: {len(body)}",
             "Cache-Control: no-store", "Connection: close", *extra]
    conn.sendall("\r\n".join(lines).encode("latin-1") + b"\r\n\r\n" + (b"" if head_only else body))


def read_head(conn):
    """Everything received up to the end of the first request's headers (more may come with it)."""
    data = b""
    conn.settimeout(FIRST_BYTE_S)
    while b"\r\n\r\n" not in data and len(data) < HEAD_MAX:
        chunk = conn.recv(65536)
        if not chunk:
            break
        data += chunk
        if not data[:1].isalpha():
            break
    conn.settimeout(None)
    return data


def header(head, name):
    for line in head.split(b"\r\n\r\n", 1)[0].split(b"\r\n")[1:]:
        key, _, value = line.partition(b":")
        if key.strip().lower() == name:
            return value.strip().decode("latin-1")
    return ""


def tail(path, lines=25):
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 16384))
            return [row[:300] for row in fh.read().decode("utf-8", "replace").splitlines()[-lines:]]
    except OSError:
        return []


def code_signature(spec):
    """Changes when the app's code does: what was learnt from an older version (its tools, a failed load) no longer holds."""
    newest = 0
    for folder in (spec["app_dir"], *spec.get("code_dirs", ())):
        try:
            with os.scandir(folder) as rows:
                newest = max([newest, *(r.stat().st_mtime_ns for r in rows if r.name.endswith((".py", ".json", ".toml", ".js", ".mjs")))])
        except OSError:
            pass
    for name in ("HEAD", os.path.join("logs", "HEAD")):
        try:
            newest = max(newest, os.stat(os.path.join(spec["app_dir"], ".git", name)).st_mtime_ns)
        except OSError:
            pass
    return newest


def data_signature(folder):
    """Changes when a file of the app's data does (two levels are enough for its databases)."""
    newest, count, folders = 0, 0, [(folder, 0)]
    while folders and count < 2000:
        here, depth = folders.pop()
        try:
            with os.scandir(here) as rows:
                for row in rows:
                    count += 1
                    if row.is_dir(follow_symlinks=False):
                        if depth == 0:
                            folders.append((row.path, 1))
                    else:
                        newest = max(newest, row.stat(follow_symlinks=False).st_mtime_ns)
        except OSError:
            pass
    return [newest, count]


class App:
    def __init__(self, front, spec):
        self.front, self.spec, self.id = front, spec, spec["id"]
        self.lock = threading.RLock()
        self.sockets = []
        self.state = "asleep"               # asleep | loading | loaded | stopping | alone | closed
        self.run = 0
        self.proc = self.pid = self.control = self.internal = None
        self.ready = threading.Event()
        self.ended = threading.Event()
        self.ended.set()
        self.active = 0                     # connections with a real request on them
        self.last_used = time.monotonic()
        self.settled = threading.Event()        # not being put to sleep at this moment
        self.settled.set()
        self.cpu = None
        self.weight = (None, 0.0, None)     # pid, when, memory: reading it is not free and pages ask every second
        self.loads = 0
        self.load_ms = None
        self.waiting = {}                   # connections held until the load ends: socket -> (method, target)
        self.crashes = collections.deque(maxlen=CRASHES)
        self.error = ""
        self.retry_at = 0.0
        self.replays = collections.OrderedDict()        # (target, authorization) -> the raw answer to a look
        self.saved = self._read_saved()
        self.previous = self.saved.get("running")       # [pid, start time] left loaded by an earlier front

    def _previous_alive(self):
        """Whether the process an earlier front left is still there: it joins this one in a moment."""
        if self.previous is None:
            return False
        alive = False
        if psutil is not None:
            try:
                alive = abs(psutil.Process(self.previous[0]).create_time() - self.previous[1]) < 1
            except (psutil.Error, TypeError, IndexError):
                pass
        if not alive or self.state == "loaded":
            self.previous = None
        return self.previous is not None

    def _await_previous(self):
        """Never two copies of an app over the same data: wait for the one already running, and end it if it does not join."""
        deadline = time.monotonic() + JOIN_S
        while self._previous_alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        if self._previous_alive():
            log.warning("%s: the process left by the previous front does not answer; ending it", self.id)
            kill_tree(self.previous[0])
            self.previous = None

    # -- what is remembered between loads ------------------------------------------------------------------------------
    @property
    def _file(self):
        return os.path.join(self.front.folder, "apps", self.id + ".json")

    def _read_saved(self):
        try:
            with open(self._file, encoding="utf-8") as fh:
                saved = json.load(fh)
        except (OSError, ValueError):
            saved = {}
        if saved.get("code") != code_signature(self.spec):
            saved = {"host": saved.get("host", "127.0.0.1"), "running": saved.get("running")}
        return saved

    def _save(self, **values):
        self.saved = {**self.saved, "code": code_signature(self.spec), **values}
        try:
            os.makedirs(os.path.dirname(self._file), exist_ok=True)
            with open(self._file + ".part", "w", encoding="utf-8") as fh:
                json.dump(self.saved, fh)
            swap(self._file + ".part", self._file)
        except OSError as exc:
            log.warning("%s: could not save its state: %s", self.id, exc)

    @property
    def library(self):
        return self.saved.get("library") if self.saved.get("library") in LIBRARIES else "hub"

    @property
    def log_path(self):
        return os.path.join(self.spec["logs_dir"], self.id + ".log")

    # -- the port ------------------------------------------------------------------------------------------------------
    def listen(self):
        with self.lock:
            if self.sockets or self.state == "alone":
                return
            self.sockets = [listener(self.saved.get("host") or "127.0.0.1", self.spec["port"])]
        self.front.wake()

    def unlisten(self):
        with self.lock:
            gone, self.sockets = self.sockets, []
        self.front.wake(gone)

    # -- loading -------------------------------------------------------------------------------------------------------
    def load(self, passive=False):
        """Load the app and wait until it accepts connections. ``None``, or why it could not be. One loaded for a look goes
        back to sleep as soon as the look is over."""
        if self.previous is not None:
            self._await_previous()
        with self.lock:
            if self.state in ("loaded", "alone"):
                return None
            if self.state == "closed":
                return "the app is closed"
            starter = self.state != "loading"
            if starter:
                while self.state == "stopping":
                    self.lock.release()
                    try:
                        self.settled.wait(20)
                    finally:
                        self.lock.acquire()
                    if not self.ended.is_set():
                        return "the previous run has not ended"
                if self.saved.get("code") not in (None, code_signature(self.spec)):
                    self.saved = {"host": self.saved.get("host", "127.0.0.1")}      # its code changed: start over
                self.state, self.error = "loading", ""
                self.replays = self._kept()
                self.ready.clear()
        if not starter:
            self.ready.wait(self.spec["timeout"] * 3)
            return None if self.state in ("loaded", "alone") else self.error or "it did not load"
        why = ""
        for library in LIBRARIES[LIBRARIES.index(self.library):]:
            started = time.monotonic()
            why = self._alone() if library == "alone" else self._spawn(library)
            if why is not None and library == "hub" and self.spec.get("base_python") and not self.saved.get("launcher"):
                # The short way to the environment's interpreter did not work here: through its own python.exe, then.
                self._save(launcher=True)
                again = self._spawn(library)
                if again is not None:
                    self._save(launcher=False)
                why = again
            if why is None:
                self.loads += 1
                self.load_ms = round((time.monotonic() - started) * 1000)
                self._save(library=library, running=[self.pid, start_time(self.pid)])
                log.info("%s: loaded in %s ms (pid %s, library %s)", self.id, self.load_ms, self.pid, library)
                break
            log.warning("%s: did not load with library %s: %s", self.id, library, why)
            if self.state == "closed":
                break
        with self.lock:
            self.error = why or ""
            if why is not None:
                self.state = "asleep" if self.state != "closed" else "closed"
            self.last_used = time.monotonic() - (self.spec["idle_s"] if passive else 0)
        self.ready.set()
        return why

    def _spawn(self, library):
        spec = self.spec
        self.run += 1
        self.internal, self.control, self.cpu = None, None, None
        listening = self._listening = threading.Event()
        started = time.time()
        payload = {"id": self.id, "run": self.run, "control": self.front.port, "front_file": self.front.file,
                   "library": library, "library_dir": spec["library_dir"], "app_dir": spec["app_dir"], "port": spec["port"],
                   "argv": spec["argv"], "started": started}
        env = {**os.environ, "PYTHONUNBUFFERED": "1", **{k: v for k, v in spec["env"].items() if v is not None},
               "HOARD_HOST_SPEC": json.dumps(payload)}
        for key in [k for k, v in spec["env"].items() if v is None]:
            env.pop(key, None)
        python = spec["python"]
        if spec.get("base_python") and not self.saved.get("launcher"):      # Windows: a venv's python.exe only starts the real one; go straight to it
            env["__PYVENV_LAUNCHER__"], python = python, spec["base_python"]
        if spec.get("kind") == "node":
            worker = pathlib.Path(HERE, "host_worker.mjs").as_uri()
            command = [python, *spec["flags"], "--import", worker, *spec["argv"]]
        else:
            command = [python, *spec["flags"], os.path.join(HERE, "host_worker.py")]
        roll(self.log_path)
        try:
            with open(self.log_path, "ab") as out:
                out.write(f"\n--- app host load {time.strftime('%Y-%m-%d %H:%M:%S')}: {' '.join(spec['argv'])} "
                          f"(library {library})\n".encode("utf-8"))
                out.flush()
                self.proc = popen_hidden(command, cwd=spec["cwd"], env=env, stdin=subprocess.DEVNULL, stdout=out,
                                         stderr=subprocess.STDOUT, close_fds=True, **hidden())
        except OSError as exc:
            return f"could not start: {exc}"
        self.pid = self.proc.pid
        self.ended.clear()
        threading.Thread(target=self._wait, args=(self.proc, self.run), daemon=True).start()
        deadline = time.monotonic() + spec["timeout"]
        while time.monotonic() < deadline:
            if listening.wait(0.05):
                with self.lock:
                    if self.state == "loading":
                        self.state = "loaded"
                return None
            if self.ended.is_set():
                rows = [row for row in tail(self.log_path) if row.strip()]
                return f"it ended while loading: {rows[-1] if rows else 'no output'}"
        self._kill()
        return f"not ready after {spec['timeout']:.0f} s"

    def _alone(self):
        """The last resort: free the port and start the app exactly as on its own."""
        self.unlisten()
        spec = self.spec
        env = {**os.environ, "PYTHONUNBUFFERED": "1", **{k: v for k, v in spec["env"].items() if v is not None}}
        for key in [k for k, v in spec["env"].items() if v is None]:
            env.pop(key, None)
        deadline = time.monotonic() + spec["timeout"]
        for attempt in range(2):
            if attempt:
                # Windows may refuse the port while a connection accepted on it is open: let the callers come back.
                for conn, (method, target) in list(self.waiting.items()):
                    self.waiting.pop(conn, None)
                    try:
                        if method in (b"GET", b"HEAD"):
                            reply(conn, 307, b"", extra=("Location: " + target.decode("latin-1"), "Retry-After: 1"))
                        else:
                            reply(conn, 503, {"ok": False, "error": f"{spec['name']}: starting"}, extra=("Retry-After: 2",))
                        conn.close()
                    except OSError:
                        pass
            try:
                with open(self.log_path, "ab") as out:
                    self.proc = popen_hidden([spec["python"], *spec["flags"], *spec["argv"]], cwd=spec["cwd"], env=env,
                                             stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                             close_fds=True, **hidden())
            except OSError as exc:
                return f"could not start: {exc}"
            self.run += 1
            self.pid, self.internal = self.proc.pid, spec["port"]
            self.ended.clear()
            threading.Thread(target=self._wait, args=(self.proc, self.run), daemon=True).start()
            while time.monotonic() < deadline and not self.ended.is_set():
                if ask(spec["port"], spec["health"], timeout=1.0)[0] is not None:
                    with self.lock:
                        self.state = "alone"
                    return None
                time.sleep(0.1)
            if not self.ended.is_set():
                self._kill()
                break
            if not PORT_TAKEN.search("\n".join(tail(self.log_path))):
                break
            time.sleep(1.0)
        with self.lock:
            self.state = "asleep"
        try:
            self.listen()
        except OSError as exc:
            log.warning("%s: its port could not be taken back: %s", self.id, exc)
        rows = [row for row in tail(self.log_path) if row.strip()]
        return f"it does not start on its own either: {rows[-1] if rows else 'no output'}"

    def _wait(self, proc, run):
        code = proc.wait()
        self._gone(run, code)

    def _gone(self, run, code):
        """The process of run ``run`` ended."""
        with self.lock:
            if run != self.run or self.ended.is_set():
                return
            before, self.internal, self.control, self.proc = self.state, None, None, None
            self.ended.set()
            if before in ("loading", "closed") or before == "stopping" and not self.settled.is_set():
                return                          # whoever asked for it goes on from here
            self.state = "asleep"
            fault = before in ("loaded", "alone")
            if fault:
                self.crashes.append(time.monotonic())
                self.error = f"it ended by itself (code {code})"
                often = len(self.crashes) == CRASHES and self.crashes[-1] - self.crashes[0] < CRASH_WINDOW_S
                if often and self.library != "alone" and before == "loaded":
                    # It keeps falling: leave the shared library out of it, then the host.
                    self._save(library=LIBRARIES[LIBRARIES.index(self.library) + 1])
                    self.crashes.clear()
                self.retry_at = time.monotonic() + min(1800, 2 ** len(self.crashes))
        if fault:
            log.warning("%s: ended by itself with code %s", self.id, code)
        try:
            self.listen()
        except OSError as exc:
            log.warning("%s: its port could not be taken back: %s", self.id, exc)

    def _kill(self):
        kill_tree(self.pid)
        self.ended.wait(5)

    # -- unloading -----------------------------------------------------------------------------------------------------
    def unload(self, state="asleep"):
        """Ask the app to finish, wait, insist. The port stays with the front unless ``state`` is ``closed``."""
        with self.lock:
            running = self.state in ("loaded", "alone", "loading", "stopping") and not self.ended.is_set()
            control, was = self.control, self.state
            self.state = "stopping" if running and state != "closed" else state
            self.settled.clear()
        try:
            return self._unload(state, running, control, was)
        finally:
            self.settled.set()

    def _unload(self, state, running, control, was):
        if state == "closed":
            self.unlisten()
        if running:
            asked = False
            if control is not None:
                try:
                    control.sendall(b'{"stop": true}\n')
                    asked = True
                except OSError:
                    pass
            if not asked or not self.ended.wait(12):
                kill_tree(self.pid)
                self.ended.wait(5)
            log.info("%s: %s", self.id, "closed" if state == "closed" else "asleep")
        if running and self.ended.is_set():     # before it counts as asleep: what changes from then on makes the answers old
            self._save(data=data_signature(self.spec["data_dir"]), replays=[
                [*key, day, base64.b64encode(raw).decode("ascii")] for key, (day, raw) in self.replays.items()])
        with self.lock:
            if self.state == "stopping" and self.ended.is_set():
                self.state = "asleep"
        if state != "closed" and was == "alone":
            self.listen()
        return self.ended.is_set()

    def _kept(self):
        """The answers to looks that still hold: nothing they can depend on has changed since the app went to sleep."""
        rows, today = self.saved.get("replays") or [], time.strftime("%Y-%m-%d")
        if not rows or self.saved.get("code") != code_signature(self.spec) or \
                self.saved.get("data") != data_signature(self.spec["data_dir"]):
            return collections.OrderedDict()
        return collections.OrderedDict(((row[0], row[1]), (row[2], base64.b64decode(row[3]))) for row in rows if row[2] == today)

    def replay(self, key):
        return self._kept().get(key, (None, None))[1]

    def keep_replay(self, key, raw):
        head, _, body = raw.partition(b"\r\n\r\n")
        length = header(head + b"\r\n\r\n", b"content-length")
        if not re.match(rb"HTTP/1\.[01] [2-4]\d\d ", head) or length and int(length) != len(body):
            return
        with self.lock:
            self.replays[key] = (time.strftime("%Y-%m-%d"), raw)
            while len(self.replays) > REPLAYS:
                self.replays.popitem(last=False)

    def remember(self):
        """Keep the health answer and the tool list to give while asleep."""
        token = ""
        try:
            with open(self.spec["token_file"], encoding="utf-8") as fh:
                token = fh.read().strip()
        except OSError:
            pass
        values, port = {}, self.spec["port"]
        status, kind, body = ask(self.internal, self.spec["health"], public=port)
        if status == 200:
            values["health"] = [kind, body.decode("utf-8", "replace")]
        status, kind, body = ask(self.internal, TOOLS_PATH, timeout=10, public=port)
        for_all = status == 200
        if not for_all and token:
            status, kind, body = ask(self.internal, TOOLS_PATH, {"Authorization": "Bearer " + token}, timeout=10, public=port)
        if status == 200:
            values["tools"] = [kind, body.decode("utf-8", "replace"), "" if for_all else token]
        self._save(**values)

    def asleep_reply(self, path, head):
        """``(content type, body)`` for a request that must not load the app, or None."""
        if path == self.spec["health"]:
            try:
                body = json.loads(self.saved["health"][1])
            except (KeyError, ValueError, IndexError, TypeError):
                body = {"ok": True}
            if not isinstance(body, dict):
                body = {"ok": True}
            if self.spec.get("service"):
                body["service"] = self.spec["service"]
            body["hosted"] = {"loaded": False, "state": self.state}
            return "application/json; charset=utf-8", json.dumps(body, ensure_ascii=False).encode("utf-8")
        tools = self.saved.get("tools")
        if path == TOOLS_PATH and tools and self.saved.get("code") == code_signature(self.spec):
            if not tools[2] or header(head, b"authorization") == "Bearer " + tools[2]:
                return tools[0], tools[1].encode("utf-8")
        return None

    def touch(self):
        self.last_used = time.monotonic()

    def working(self):
        """Why the app must not be put to sleep now, or an empty string."""
        if self.active:
            return "open requests"
        status, _kind, body = ask(self.internal, self.spec["health"], public=self.spec["port"])
        try:
            busy = json.loads(body).get("busy") if status == 200 else None
        except (ValueError, AttributeError):
            busy = None
        if busy is True or isinstance(busy, dict) and busy.get("working"):
            return "it says it is busy"
        if busy is False:                   # it knows: an engine it keeps beside it, for one, is not work
            return ""
        if psutil is None:
            return "its activity cannot be read"
        try:
            process = psutil.Process(self.pid)
            if programs(process):
                return "child processes"
            if self._talking(process):
                return "it is waiting for another program"
            times, now = process.cpu_times(), time.monotonic()
        except psutil.Error:
            return ""
        used, before = times.user + times.system, self.cpu
        self.cpu = (now, used)
        if before is None or now - before[0] < CHECK_S / 2:
            return "first look"
        return "it is computing" if (used - before[1]) / (now - before[0]) > CPU_IDLE else ""

    def _talking(self, process):
        """An open connection to somebody else (a model that is answering, a download) or a second port it serves. The line to
        the front, its own port and the pairs a process opens with itself (every event loop on Windows has one) do not
        count."""
        rows = getattr(process, "net_connections", process.connections)("tcp")
        if any(c.status == psutil.CONN_LISTEN and c.laddr.port != self.internal for c in rows):
            return True
        rows = [c for c in rows if c.status == psutil.CONN_ESTABLISHED and c.raddr]
        mine = {c.laddr.port for c in rows}
        return any(c.laddr.port != self.internal and c.raddr.port != self.front.port and c.raddr.port not in mine for c in rows)

    def check(self):
        """Called every few seconds: sleep, or for an app that never sleeps, load again after a fall."""
        now = time.monotonic()
        if self.state == "loaded" and self.spec["sleep"]:
            if now - self.last_used < self.spec["idle_s"]:
                self.cpu = None
                return
            if self.working():
                return
            self.remember()
            if self.active == 0 and now - self.last_used >= self.spec["idle_s"]:
                self.unload()
        elif self.state == "asleep" and not self.spec["sleep"] and now >= self.retry_at:
            if self.load() is not None:
                self.retry_at = time.monotonic() + 60

    def learn(self):
        """Load an app whose code is new here once, to know its health answer and its tools, and let it sleep again. Whoever
        asks every app for its tools then finds them all, without loading twenty apps at once."""
        code = code_signature(self.spec)
        if self.state != "asleep" or not self.spec["sleep"] or self._previous_alive() or self.saved.get("code") == code and (
                "health" in self.saved or self.saved.get("unknown")):
            return
        used = self.last_used
        if self.load(passive=True) is not None:
            self._save(unknown=True)
            return
        self.remember()
        if self.active == 0 and self.last_used <= used + self.spec["idle_s"] and time.monotonic() - self.last_used >= self.spec["idle_s"]:
            self.unload()

    def row(self):
        out = {"id": self.id, "port": self.spec["port"], "state": self.state, "sleep": self.spec["sleep"],
               "idle_s": self.spec["idle_s"], "library": self.library, "loads": self.loads, "load_ms": self.load_ms,
               "open_requests": self.active, "unused_s": round(time.monotonic() - self.last_used), "error": self.error}
        if self.state in ("loaded", "alone", "loading") and self.pid:
            out["pid"] = self.pid
            if psutil is not None:
                try:
                    process, now = psutil.Process(self.pid), time.monotonic()
                    if self.weight[0] != self.pid or now - self.weight[1] > 10:
                        self.weight = (self.pid, now, round(memory(process), 1))
                    out["memory_mb"] = self.weight[2]
                    out["created_at"] = process.create_time()
                except psutil.Error:
                    pass
        return out


def programs(process):
    """What the app has started. Windows gives every console program a ``conhost.exe`` of its own, which is not work."""
    out = []
    for child in process.children(recursive=True):
        try:
            if child.name().lower() not in ("conhost.exe", "openconsole.exe"):
                out.append(child)
        except psutil.NoSuchProcess:
            pass
        except psutil.Error:
            out.append(child)
    return out


def memory(process):
    """Memory only this process uses, in MB (private bytes on Windows)."""
    info = process.memory_info()
    if WINDOWS:
        return getattr(info, "private", info.rss) / 1048576
    try:
        return process.memory_full_info().uss / 1048576
    except psutil.Error:
        return info.rss / 1048576


def start_time(pid):
    try:
        return psutil.Process(pid).create_time() if psutil is not None else None
    except psutil.Error:
        return None


def swap(new, path):
    """Put a file in place of another. Windows refuses while somebody reads the old one: it is a matter of moments."""
    for left in range(40, -1, -1):
        try:
            return os.replace(new, path)
        except PermissionError:
            if not left:
                raise
            time.sleep(0.05)


def roll(path, limit=5 * 1048576):
    try:
        if os.path.getsize(path) > limit:
            os.replace(path, path + ".1")
    except OSError:
        pass


def kill_tree(pid):
    if not pid:
        return
    if psutil is None:
        if WINDOWS:
            run_hidden(["taskkill", "/PID", str(pid), "/T", "/F"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        else:
            try:
                os.killpg(pid, 9)
            except OSError:
                pass
        return
    try:
        root = psutil.Process(pid)
        family = [*root.children(recursive=True), root]
    except psutil.Error:
        return
    for process in family:
        try:
            process.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(family, timeout=5)


class Front:
    def __init__(self, port, folder):
        self.port, self.folder = port, folder
        self.file = os.path.join(folder, "front.json")
        self.apps, self.orphans = {}, {}
        self.lock = threading.RLock()
        self.started = time.time()
        self.quitting = threading.Event()
        self.looks = threading.BoundedSemaphore(PASSIVE_LOADS)
        self.empty_since = time.monotonic()
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_r.setblocking(False)
        self._changed, self._gone = True, []

    def wake(self, gone=()):
        """The listener set changed. Sockets are closed by the accepting thread, never under its ``select``."""
        with self.lock:
            self._gone.extend(gone)
            self._changed = True
        self._wake_w.send(b"x")
        for _ in range(200 if gone else 0):         # callers that free a port need it free on return
            if all(sock.fileno() == -1 for sock in gone):
                break
            time.sleep(0.005)

    # -- accepting -----------------------------------------------------------------------------------------------------
    def serve(self):
        control = listener("127.0.0.1", self.port)      # one front per port: the second one ends here
        os.makedirs(self.folder, exist_ok=True)
        with open(self.file + ".part", "w", encoding="utf-8") as fh:
            json.dump({"port": self.port, "pid": os.getpid(), "started": self.started}, fh)
        swap(self.file + ".part", self.file)
        threading.Thread(target=self._checks, daemon=True).start()
        log.info("app host on port %s (pid %s)", self.port, os.getpid())
        selector = selectors.DefaultSelector()
        selector.register(control, selectors.EVENT_READ, None)
        selector.register(self._wake_r, selectors.EVENT_READ, None)
        while not self.quitting.is_set():
            if self._changed:
                with self.lock:
                    self._changed = False
                    wanted = {sock: app for app in self.apps.values() for sock in app.sockets}
                    for key in list(selector.get_map().values()):
                        if key.fileobj not in (control, self._wake_r) and key.fileobj not in wanted:
                            selector.unregister(key.fileobj)
                    for sock, app in wanted.items():
                        if sock not in selector.get_map():
                            selector.register(sock, selectors.EVENT_READ, app)
                    for sock in self._gone:
                        sock.close()
                    self._gone = []
            for key, _events in selector.select(5.0):
                sock, app = key.fileobj, key.data
                if sock is self._wake_r:
                    try:
                        self._wake_r.recv(4096)
                    except OSError:
                        pass
                    continue
                try:
                    conn, _ = sock.accept()
                except BlockingIOError:
                    continue
                except OSError:
                    time.sleep(0.01)
                    continue
                conn.setblocking(True)
                target, args = (self._control, (conn,)) if app is None else (self._client, (app, conn))
                threading.Thread(target=self._guard, args=(target, conn, *args), daemon=True).start()
        control.close()

    @staticmethod
    def _guard(target, conn, *args):
        try:
            target(*args)
        except (OSError, ValueError):
            pass
        except Exception:  # noqa: BLE001 - one connection never ends the front
            log.exception("connection failed")
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _checks(self):
        while not self.quitting.wait(CHECK_S):
            for app in list(self.apps.values()):
                try:
                    app.check()
                    app.learn()
                except Exception:  # noqa: BLE001
                    log.exception("%s: check failed", app.id)
            if self.apps or self.orphans:
                self.empty_since = time.monotonic()
            elif time.monotonic() - self.empty_since > EMPTY_S:
                self._end()

    # -- one client of an app ------------------------------------------------------------------------------------------
    def _client(self, app, conn):
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        head = read_head(conn)
        if not head:
            return
        match = REQUEST.match(head)
        method, path = (match[1], match[2].partition(b"?")[0].decode("latin-1")) if match else (b"", "")
        look = bool(header(head, PASSIVE))
        key = ((match[2].decode("latin-1"), header(head, b"authorization"))
               if look and method == b"GET" and path != app.spec["health"] else None)
        if app.state != "loaded":
            if method in (b"GET", b"HEAD") and (given := app.asleep_reply(path, head)) is not None:
                return reply(conn, 200, given[1], given[0], method == b"HEAD")
            if key and (raw := app.replay(key)) is not None:
                return conn.sendall(raw)
            app.waiting[conn] = (method, match[2] if match else b"/")
            with self.looks if look else contextlib.nullcontext():
                why = app.load(look)
            if app.waiting.pop(conn, None) is None:
                return None                             # already answered: come back in a moment
            if why is not None:
                log.warning("%s: %s %s refused: %s", app.id, method.decode(), path, why)
                return reply(conn, 503, {"ok": False, "error": f"{app.spec['name']}: {why}"}, extra=("Retry-After: 5",))
        upstream = None
        for attempt in range(2):
            port = app.internal
            try:
                if port is None:
                    raise OSError("not loaded")
                upstream = socket.create_connection(("127.0.0.1", port), timeout=10)
                break
            except OSError:                             # it ended a moment ago: nothing was sent yet, load it again
                if attempt or app.load() is not None:
                    return reply(conn, 503, {"ok": False, "error": f"{app.spec['name']}: no answer"}, extra=("Retry-After: 2",))
                time.sleep(0.2)
        upstream.settimeout(None)
        upstream.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        counted, used, answer = [False], [False], []

        def sent(chunk):
            """A request that is not the health check holds the app while its connection is open, and counts as use unless it
            is a look."""
            found = REQUEST.match(chunk)
            if not found or found[2].partition(b"?")[0].decode("latin-1") == app.spec["health"]:
                return
            if not counted[0]:
                counted[0] = True
                with app.lock:
                    app.active += 1
            if not header(chunk, PASSIVE):
                used[0] = True
                app.touch()
            if used[0] or found[1] != b"GET":
                app.replays.clear()                     # the app may have changed: looks ask it again

        def received(chunk):
            if answer is not None and sum(map(len, answer)) < REPLAY_MAX:
                answer.append(chunk)

        def back():
            try:
                pump(upstream, conn, received if key else None)
                if key and header(head, b"connection").lower() == "close" and sum(map(len, answer)) < REPLAY_MAX:
                    app.keep_replay(key, b"".join(answer))
            except OSError:
                pass
            finally:
                for sock in (conn, upstream):           # the answer is complete: unblock the other direction
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
        try:
            sent(head)
            thread = threading.Thread(target=back, daemon=True)
            thread.start()
            try:
                upstream.sendall(head)
                pump(conn, upstream, sent)
                upstream.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            thread.join()
        finally:
            upstream.close()
            if counted[0]:
                if used[0]:
                    app.touch()
                with app.lock:
                    app.active -= 1

    # -- control -------------------------------------------------------------------------------------------------------
    def _control(self, conn):
        head = read_head(conn)
        if head[:1] == b"{":
            return self._worker(conn, head)
        match = REQUEST.match(head)
        if not match:
            return None
        if header(head, b"origin") or header(head, b"sec-fetch-site") not in ("", "none"):
            return reply(conn, 403, {"ok": False, "error": "not for web pages"})
        method, path = match[1], match[2].decode("latin-1")
        if method == b"GET" and path in ("/status", "/api/health"):
            return reply(conn, 200, self.status(full=path == "/status"))
        if method != b"POST":
            return reply(conn, 404, {"ok": False, "error": "unknown route"})
        length, body = int(header(head, b"content-length") or 0), head.split(b"\r\n\r\n", 1)[1]
        while len(body) < length:
            chunk = conn.recv(65536)
            if not chunk:
                break
            body += chunk
        data = json.loads(body or b"{}")
        action = {"/open": self.open, "/close": self.close, "/load": self.load, "/sleep": self.sleep, "/quit": self.quit}.get(path)
        if action is None:
            return reply(conn, 404, {"ok": False, "error": "unknown route"})
        result = action(data)
        return reply(conn, 200 if result.get("ok") else 409, result)

    def _worker(self, conn, first):
        """The line of a worker: its first message names it, a later one says where it listens."""
        app, run, buffer = None, None, first
        while True:
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                message = json.loads(line)
                if "hello" in message:
                    app, run = self.apps.get(message["hello"]), message["run"]
                    if app is None or app.run != run or app.pid != message["pid"] and not self._same(app, message):
                        if "listening" not in message:
                            return None
                        # An app loaded by the previous front: it keeps running, and joins when it is opened here.
                        with self.lock:
                            self.orphans[message["hello"]] = (conn, message)
                            app = self.apps.get(message["hello"])
                        if app is None or not app_adopt(app, conn, message):
                            app = None
                        else:
                            run = app.run
                    else:
                        app.control = conn
                        if psutil is None or app.pid != message["pid"]:
                            app.pid = message["pid"]        # a venv launcher started it: this is the real process
                if app is not None and message.get("listening"):
                    self._listening(app, message["listening"])
            try:
                chunk = conn.recv(65536)
            except OSError:                                 # how the end of a process looks on Windows
                chunk = b""
            if not chunk:
                break
            buffer += chunk
        with self.lock:
            self.orphans = {k: v for k, v in self.orphans.items() if v[0] is not conn}
        app = next((a for a in self.apps.values() if a.control is conn), None)
        if app is not None and app.proc is None:            # adopted: nobody waits for the process, its line ending is the end
            app._gone(app.run, None)
        return None

    @staticmethod
    def _same(app, message):
        """A venv's ``python.exe`` starts another process, whose pid is the one that says hello."""
        return app.proc is not None and app.state == "loading" and message["run"] == app.run

    @staticmethod
    def _listening(app, where):
        app.internal = where["port"]
        host = where["host"] or "0.0.0.0"
        if host not in ("localhost", app.saved.get("host") or "127.0.0.1"):
            app._save(host=host)                            # it serves other machines too: so does the front
            app.unlisten()
            app.listen()
        getattr(app, "_listening", threading.Event()).set()

    def open(self, data):
        spec = {"sleep": True, "idle_s": 600, "timeout": 30, "flags": [], "env": {}, "code_dirs": [], "service": None,
                "base_python": None, "token_file": "", "health": "/api/health", **data["app"]}
        spec.setdefault("name", spec["id"])
        spec.setdefault("data_dir", os.path.join(spec["app_dir"], "data"))
        with self.lock:
            app = self.apps.get(spec["id"])
            if app is not None and app.state != "closed":
                if app.spec["port"] != spec["port"]:
                    return {"ok": False, "error": "it is open on another port"}
                app.spec = spec
                fresh = False
            else:
                app, fresh = App(self, spec), True
        if fresh:
            try:
                app.listen()
            except OSError as exc:
                return {"ok": False, "app": app.id, "busy": True, "error": f"port {spec['port']} is in use: {exc}"}
            with self.lock:
                self.apps[app.id] = app
                waiting = self.orphans.get(app.id)
            if waiting is not None:
                app_adopt(app, *waiting)
            self.wake()
        return {"ok": True, "app": app.id, "state": app.state}

    def _app(self, data):
        return self.apps.get(str(data.get("id") or ""))

    def close(self, data):
        app = self._app(data)
        if app is None:
            return {"ok": True, "detail": "not open"}
        pid = app.pid if app.state in ("loaded", "alone") else None
        ended = app.unload("closed")
        with self.lock:
            self.apps.pop(app.id, None)
        return {"ok": ended, "app": app.id, "pid": pid, **({} if ended else {"error": "the process has not ended"})}

    def load(self, data):
        app = self._app(data)
        if app is None:
            return {"ok": False, "error": "not open"}
        already = app.state in ("loaded", "alone")
        why = app.load()
        app.touch()
        return {"ok": why is None, "app": app.id, "already": already, "pid": app.pid, "state": app.state, "library": app.library,
                "ms": app.load_ms, **({"error": why, "log_tail": tail(app.log_path)} if why else {})}

    def sleep(self, data):
        app = self._app(data)
        if app is None:
            return {"ok": False, "error": "not open"}
        if app.state == "loaded":
            app.remember()
        return {"ok": app.unload(), "app": app.id, "state": app.state}

    def quit(self, _data=None):
        """End the front. ``keep`` leaves the loaded apps running for the next front to pick up."""
        if not (_data or {}).get("keep"):
            threads = [threading.Thread(target=app.unload, args=("closed",)) for app in list(self.apps.values())]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        threading.Timer(0.3, self._end).start()
        return {"ok": True}

    def _end(self):
        self.quitting.set()
        self.wake()

    def status(self, full=True):
        out = {"ok": True, "service": SERVICE, "pid": os.getpid(), "port": self.port, "started": self.started,
               "code": code_time()}
        if full:
            out["apps"] = [app.row() for app in sorted(self.apps.values(), key=lambda a: a.id)]
            if psutil is not None:
                out["memory_mb"] = round(memory(psutil.Process()), 1)
        return out


def app_adopt(app, conn, message):
    """An app loaded by an earlier front keeps running under this one."""
    with app.lock:
        if app.state != "asleep":
            return False
        app.run, app.pid, app.proc, app.control = message["run"], message["pid"], None, conn
        app.internal, app.state, app.previous = message["listening"]["port"], "loaded", None
        app.saved["library"] = message.get("library", "hub")
        app.ended.clear()
        app.ready.set()
        app.touch()
    log.info("%s: picked up already loaded (pid %s)", app.id, app.pid)
    return True


CODE_TIME = max(os.stat(os.path.join(HERE, name)).st_mtime_ns for name in ("host_front.py", "host_worker.py", "host_worker.mjs"))


def code_time():
    return CODE_TIME


def pump(source, target, seen=None):
    while True:
        chunk = source.recv(65536)
        if not chunk:
            return
        if seen is not None:
            seen(chunk)
        target.sendall(chunk)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--folder", required=True, help="where its state lives (<hub data>/host)")
    parser.add_argument("--check-every", type=float, default=CHECK_S, help=argparse.SUPPRESS)
    args = parser.parse_args()
    globals()["CHECK_S"] = args.check_every
    os.environ.pop("__PYVENV_LAUNCHER__", None)     # said which environment this process is; the apps have their own
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if sys.path and os.path.abspath(sys.path[0] or ".") == HERE:
        del sys.path[0]
    try:
        Front(args.port, os.path.abspath(args.folder)).serve()
    except OSError as exc:
        log.error("cannot listen on port %s: %s", args.port, exc)
        return 2
    logging.shutdown()
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
