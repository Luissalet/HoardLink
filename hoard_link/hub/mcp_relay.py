"""Serve an app's declared stdio MCP over the existing authenticated Hub link.

Each HTTP session owns its child. Requests reuse that child until DELETE,
process exit, idle expiry, eviction by the per-app cap or Hub shutdown. JSON-RPC is forwarded intact, including skills,
prompts, resources, notifications and requests from the server to its client.
Connecting starts only the MCP bridge. A closed app is opened by the Hub, and only when its bridge ends without it.
"""
from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
from heapq import heappop, heappush
import hashlib
from itertools import count
import json
import os
from pathlib import Path, PurePosixPath
import queue
import re
import shlex
import subprocess
import threading
import time
import uuid
from urllib.parse import unquote, urlsplit

from .. import proc
from . import contract, procs, registry
from .config import REPO_DIR
from .facets import Facet, Reply

PREFIX = "/api/mcp/apps/"
NOTICE_WINDOW = 2.0
CHECKOUT_TIMEOUT = 0.25
INITIAL_CHECKOUT_LIMIT = 4
# Bridges are child processes: a session nobody uses any more must not keep one alive.
# A session with no request in flight and no open event stream is closed after IDLE_CLOSE_S
# (DETACHED_CLOSE_S once a client that had opened the stream has gone), and an app never
# keeps more than MAX_SESSIONS_PER_APP bridges: a new session evicts the least recently used.
IDLE_CLOSE_S = float(os.environ.get("HOARD_MCP_RELAY_IDLE_S") or 300)
DETACHED_CLOSE_S = float(os.environ.get("HOARD_MCP_RELAY_DETACHED_S") or 60)
DEFAULT_REQUEST_TIMEOUT_S = 1800.0
try:
    REQUEST_TIMEOUT_S = float(os.environ.get("HOARD_MCP_RELAY_REQUEST_TIMEOUT_S") or DEFAULT_REQUEST_TIMEOUT_S)
except ValueError:
    REQUEST_TIMEOUT_S = DEFAULT_REQUEST_TIMEOUT_S
if not 0 < REQUEST_TIMEOUT_S <= threading.TIMEOUT_MAX:
    REQUEST_TIMEOUT_S = DEFAULT_REQUEST_TIMEOUT_S
SSE_KEEPALIVE_S = 10.0
MAX_EVENT_RETRIES = 128
MAX_SESSIONS_PER_APP = max(1, int(os.environ.get("HOARD_MCP_RELAY_MAX_PER_APP") or 8))
# A client that restarts opens its sessions again: one client (same credential owner and
# same declared client name) keeps at most this many sessions per app, the older ones close.
MAX_SESSIONS_PER_CLIENT = max(1, int(os.environ.get("HOARD_MCP_RELAY_MAX_PER_CLIENT") or 2))
# Closing a bridge first ends its stdin and waits this long, so a remote server reached over
# ssh sees end of input and exits on its own machine before the local ssh is stopped.
BRIDGE_EOF_GRACE_S = 3.0
SWEEP_S = 15.0
_TOOLS_NOTICE = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
_COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def _checkout_version(folder):
    """Resolve the nearest Git HEAD on disk without running Git."""
    try:
        root = Path(folder).absolute()
        for parent in (root, *root.parents):
            marker = parent / ".git"
            if marker.is_dir():
                git_dir = marker
                break
            if marker.is_file():
                pointer = marker.read_text(encoding="utf-8").strip()
                if not pointer.startswith("gitdir: ") or not pointer[8:]:
                    return None
                git_dir = parent / pointer[8:]
                break
        else:
            return None
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if _COMMIT.fullmatch(head):
            return head
        try:
            common = git_dir / (git_dir / "commondir").read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            common = git_dir
        dirs = (git_dir,) if common == git_dir else (git_dir, common)
        visited = set()
        while head.startswith("ref: refs/"):
            name = head[5:]
            ref = PurePosixPath(name)
            if ref in visited or ".." in ref.parts or "\\" in name or ":" in name:
                return None
            visited.add(ref)
            for directory in dirs:
                try:
                    head = directory.joinpath(*ref.parts).read_text(encoding="utf-8").strip()
                    break
                except FileNotFoundError:
                    continue
            else:
                break  # Only the final reference needs a packed lookup.
            if _COMMIT.fullmatch(head):
                return head
        else:
            return None
        for directory in dirs:
            try:
                with (directory / "packed-refs").open(encoding="utf-8") as packed:
                    for line in packed:
                        commit, _, packed_ref = line.strip().partition(" ")
                        if packed_ref == name and _COMMIT.fullmatch(commit):
                            return commit
            except FileNotFoundError:
                continue
    except (OSError, ValueError):
        return None
    return None


REMOTE_HEALTH = '''import json, pathlib, sys, urllib.request, urllib.error
token = pathlib.Path(sys.argv[2])
headers = {"Accept": "application/json"}
if token.is_file():
    headers["Authorization"] = "Bearer " + token.read_text(encoding="utf-8-sig").strip()
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    try:
        response = opener.open(urllib.request.Request(sys.argv[1], headers=headers), timeout=2)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        code, raw = response.code, response.read()
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    print(json.dumps([code, body]))
except OSError:
    print(json.dumps([None, None]))
'''


def placed_app(hub, app):
    from .placement import APPS, NO_NODE
    placement = getattr(hub, "placement", None)
    if placement is None or app.id not in APPS:
        return None
    state = placement.state()
    if (state.get("job") or {}).get("running"):
        raise ValueError("app placement is moving; reconnect after the move finishes")
    if state.get("location") != "sparks":
        return None
    if not state.get("node"):
        raise ValueError(NO_NODE)
    return state


def remote_values(app, manifest):
    from .placement import SPARK_STACK, PORTS
    folder = SPARK_STACK + "/" + app.id
    values = {"PYTHON": folder + "/venv/bin/python", "FAUSTUS_DIR": SPARK_STACK + "/faustus",
              "FAUSTUS_PYTHON": SPARK_STACK + "/faustus/venv/bin/python",
              "APP_URL": f"http://127.0.0.1:{PORTS[app.id]}"}
    missing = set()
    values["TOKEN_FILE"] = registry.resolve_placeholders(
        str((manifest.get("defaults") or {}).get("TOKEN_FILE") or folder + "/data/mcp-token"),
        folder=folder, defaults=manifest.get("defaults") or {}, extra=values, missing=missing)
    if missing:
        raise ValueError("unresolved MCP placeholders: " + ", ".join(sorted(missing)))
    return folder, values


_BRIDGE_VARIABLE = re.compile(r"([A-Z][A-Z0-9_]*?)_(?:DATA_DIR|TOKEN_FILE|TOKEN|URL|PORT)")


def _bridge_prefixes(app_id, manifest):
    """The prefixes an app's bridge may read its own variables under: its id, its canonical id and the ones its
    manifest already uses."""
    family = manifest.get("x-family") if isinstance(manifest.get("x-family"), dict) else {}
    names = {re.sub(r"[^A-Z0-9]+", "_", str(name).upper()).strip("_") for name in (app_id, family.get("canonical_id")) if name}
    bridge = manifest.get("mcp") or {}
    for key in [*(bridge.get("env") or {}), *(bridge.get("optional_env") or [])]:
        found = _BRIDGE_VARIABLE.fullmatch(str(key))
        if found:
            names.add(found.group(1))
    return sorted(names)


def launch_spec(hub, app, *, local=False):
    """Resolve the installed manifest on the machine where its files live."""
    with open(app.manifest_path, encoding="utf-8-sig") as source:
        manifest = json.load(source)
    bridge = manifest.get("mcp") or {}
    if bridge.get("transport", "stdio") != "stdio" or not bridge.get("command"):
        raise ValueError("app has no stdio MCP server")
    values = registry._hub_values(app.folder, hub.config.faustus_dir, hub.config.faustus_python)
    values.update(APP_URL=app.url, TOKEN_FILE=app.token_file)
    placed = None if local else placed_app(hub, app)
    folder = app.folder
    if placed:
        # Placement installs a native venv and carries the app's data with it.
        # Expand the same declared bridge using paths on its current machine.
        folder, values = remote_values(app, manifest)
    missing = set()

    def fill(value):
        return registry.expand_env(registry.resolve_placeholders(
            str(value), folder=folder, defaults=manifest.get("defaults") or {}, extra=values, missing=missing))

    command = fill(bridge["command"])
    args = [fill(arg) for arg in bridge.get("args") or []]
    declared_env = {key: fill(value) for key, value in (bridge.get("env") or {}).items()}
    if missing:
        raise ValueError("unresolved MCP placeholders: " + ", ".join(sorted(missing)))
    # Connecting a bridge reads what an app offers; starting the app is the Hub's own action.
    declared_env = {**{prefix + "_BRIDGE_AUTOSTART": "0" for prefix in _bridge_prefixes(app.id, manifest)}, **declared_env}
    if placed:
        from .placement import SSH_OPTS
        remote = "cd " + shlex.quote(folder) + " && exec " + shlex.join(
            ["env", *(key + "=" + value for key, value in declared_env.items()), command, *args])
        return ["ssh", *SSH_OPTS, "-T", placed["node"]["ssh"], remote], dict(os.environ)
    return [command, *args], {**os.environ, **declared_env}


class Session:
    def __init__(self, app_id, argv, env, cwd, ref, ref_seq, expire_notice, on_close):
        self.id = uuid.uuid4().hex
        self.app_id = app_id
        self.ref = ref  # Owned by the relay's checkout coordinator.
        self.ref_seq = ref_seq
        self.events = queue.Queue()
        self._event_retries = deque(maxlen=MAX_EVENT_RETRIES)
        self._pending = {}
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._closed = False
        self._close_done = threading.Event()
        self._revision = self._notified_revision = 0
        self._notice_queued = self._force_notice = False
        self._notice_inflight = None
        self._notice_deadline = self._notice_timer = None
        self._notice_timers = set()
        self._expire_notice = expire_notice
        self._on_close = on_close
        self.last_active = time.monotonic()
        self.streams = self.inflight = 0
        self.had_stream = False
        self.client_key = None
        self.process = proc.popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
        try:
            threading.Thread(target=self._read, daemon=True, name="mcp-relay-" + app_id).start()
            threading.Thread(target=self._stderr, daemon=True, name="mcp-stderr-" + app_id).start()
        except RuntimeError as exc:
            self.close()
            raise OSError("MCP bridge reader could not start") from exc

    def _stderr(self):
        for _ in self.process.stderr:
            pass

    def _read(self):
        try:
            for line in self.process.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue  # tolerate a bridge's non-protocol startup line
                if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
                    continue
                if "method" in message:
                    self.events.put(message)
                    continue
                with self._lock:
                    pending = self._pending.get(json.dumps(message.get("id")))
                    # A reply arriving after its POST timed out has no waiting client.
                    if pending is not None:
                        pending.put(message)
        finally:
            self.close()

    def send(self, message):
        with self._write_lock:
            if self._closed:
                raise OSError("MCP bridge closed")
            self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            self.process.stdin.flush()

    def _queue_notice(self, message):
        if self._notice_queued or self._notice_inflight is not None:
            return False
        self._notice_queued = True
        self.events.put(message)
        return True

    def _open_notice_window(self):
        self._notice_deadline = time.monotonic() + NOTICE_WINDOW
        self._arm_notice_timer()

    def _arm_notice_timer(self):
        if self._notice_timer is not None:
            return
        delay = max(0.0, self._notice_deadline - time.monotonic())
        self._notice_timers = {timer for timer in self._notice_timers if timer.is_alive()}
        timer = threading.Timer(delay, self._expire_notice, args=(self,))
        timer.daemon = True
        timer.name = "mcp-notice-" + self.app_id
        try:
            timer.start()
        except RuntimeError:
            # The deadline still applies. Delivery can retry and the relay
            # clock can expire a window that never gets a timer.
            return
        self._notice_timers.add(timer)
        self._notice_timer = timer

    def notice_window_elapsed(self):
        with self._lock:
            self._notice_deadline = self._notice_timer = None
            self._send_trailing_notice()

    def expire_unarmed_notice(self, now):
        with self._lock:
            if self._closed or self._notice_timer is not None:
                return None
            if self._notice_deadline is not None and self._notice_deadline <= now:
                self.notice_window_elapsed()
            return self._notice_deadline if self._notice_timer is None else None

    def _send_trailing_notice(self):
        if self._closed or self._notice_deadline is not None or self._notice_inflight is not None:
            return
        if self._force_notice or self._revision > self._notified_revision:
            self._force_notice = False
            # A notice still in the queue covers the latest session revision when sent.
            if self._queue_notice(_TOOLS_NOTICE):
                self._open_notice_window()

    def checkout_changed(self, *, ready):
        with self._lock:
            if self._closed:
                return
            self._revision += 1
            self._force_notice |= not ready
            if self._notice_deadline is not None:
                self._arm_notice_timer()
            elif self._notice_inflight is None:
                self._queue_notice(_TOOLS_NOTICE)
                self._open_notice_window()

    def next_event(self, timeout):
        with self._lock:
            if self._event_retries:
                return self._event_retries.popleft()
        message = self.events.get(timeout=timeout)
        if message is _TOOLS_NOTICE:
            with self._lock:
                self._notice_queued = False
                # Changes after this point need their own delivery, even if flush is slow.
                self._notice_inflight = self._revision
        return message

    def retry_event(self, message):
        with self._lock:
            if not self._closed:
                self._event_retries.appendleft(message)

    def finish_notice(self, message, delivered):
        with self._lock:
            revision, self._notice_inflight = self._notice_inflight, None
            if self._closed:
                return
            if delivered:
                self._notified_revision = revision
            else:
                self._queue_notice(message)
            if self._notice_deadline is not None:
                self._arm_notice_timer()
            self._send_trailing_notice()

    def request(self, message):
        key = json.dumps(message["id"])
        pending = queue.Queue()
        with self._lock:
            if self._closed:
                raise OSError("MCP bridge closed")
            if key in self._pending:
                raise ValueError("duplicate in-flight JSON-RPC id")
            self._pending[key] = pending
        try:
            self.send(message)
            result = pending.get(timeout=REQUEST_TIMEOUT_S)
            if result is None:
                raise OSError("MCP bridge exited before responding")
            return result
        finally:
            with self._lock:
                self._pending.pop(key, None)

    def begin_use(self, *, stream=False):
        with self._lock:
            if self._closed:
                return False
            self.last_active = time.monotonic()
            if stream:
                self.streams += 1
                self.had_stream = True
            else:
                self.inflight += 1
            return True

    def end_use(self, *, stream=False):
        with self._lock:
            self.last_active = time.monotonic()
            if stream:
                self.streams -= 1
            else:
                self.inflight -= 1

    def idle_for(self, now):
        """Seconds without use, or None while a request or an event stream is open."""
        with self._lock:
            if self._closed or self.streams or self.inflight:
                return None
            return now - self.last_active

    def close(self, *, idle_at=None):
        with self._lock:
            if idle_at is not None:
                idle = self.idle_for(idle_at)
                threshold = DETACHED_CLOSE_S if self.had_stream else IDLE_CLOSE_S
                if idle is None or idle < threshold:
                    return False
            timers = tuple(self._notice_timers)
            closing = not self._closed
            if closing:
                self._closed = True
                for timer in timers:
                    timer.cancel()
                for pending in self._pending.values():
                    pending.put(None)
                self._event_retries.clear()
                self.events.put(None)
        try:
            for timer in timers:
                timer.join()
            if not closing:
                self._close_done.wait()
                return False
            with self._lock:
                self._notice_timers.clear()
                self._notice_deadline = self._notice_timer = None
            # End of input first: a bridge (or the server behind an ssh bridge, on its own
            # machine) exits on EOF. Only a bridge that does not is stopped by force.
            deadline = time.monotonic() + BRIDGE_EOF_GRACE_S
            if self._write_lock.acquire(timeout=BRIDGE_EOF_GRACE_S):
                try:
                    self.process.stdin.close()
                except OSError:
                    pass
                finally:
                    self._write_lock.release()
                try:
                    self.process.wait(timeout=max(0.0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    pass
            # Kill only this session's process tree, including interpreter launchers.
            proc.kill_tree(self.process, grace_s=1)
            for pipe in (self.process.stdin, self.process.stdout, self.process.stderr):
                try:
                    pipe.close()
                except OSError:
                    pass
        finally:
            if closing:
                try:
                    self._on_close(self)
                finally:
                    self._close_done.set()
        return True


@dataclass
class _ResolvedStart:
    seq: int
    version: str | None
    counted: bool


@dataclass
class _Catalog:
    generation: int = 0
    version: str | None = None
    version_order: int = -1
    last_start: _ResolvedStart | None = None
    preceding_change_seq: int = -1
    unready_seq: int = -1


@dataclass(frozen=True)
class _CheckoutStart:
    seq: int
    expires_at: float
    ready: bool


@dataclass
class _CheckoutJob:
    """One app slot, with starts arriving during a read deferred to its next turn."""

    folder: str
    pending: deque[_CheckoutStart] = field(default_factory=deque)
    reading: deque[_CheckoutStart] = field(default_factory=deque)
    refresh_order: int | None = None
    latest_order: int = -1


class McpRelayFacet(Facet):
    id = "mcp_relay"

    def __init__(self, hub):
        super().__init__(hub)
        self._lock = threading.Lock()
        self._sessions = {}
        self._closing_sessions = set()
        self._starting_sessions = Counter()
        self._catalogs = {}
        self._catalog_jobs = {}
        self._catalog_queue = []
        self._checkout_sequence = count()
        self._catalog_changed = threading.Condition(self._lock)
        self._catalog_workers = (None, None)
        self._initial_checkout_slots = threading.BoundedSemaphore(INITIAL_CHECKOUT_LIMIT)
        self._closed = False
        # The Hub intentionally omits itself from its app cards.
        self._own_app = registry.read_manifest(REPO_DIR / "faustus-plugin.json",
            faustus_dir=hub.config.faustus_dir, faustus_python=hub.config.faustus_python)
        self._own_app.url = hub.config.url
        self._own_app.token_file = hub.config.token_file
        self._unsubscribe = hub.events.subscribe(self._app_started)
        self._sweep_stop = threading.Event()
        self._sweeper = threading.Thread(target=self._sweep_loop, daemon=True, name="mcp-relay-sweeper")
        self._sweeper.start()

    def _app(self, app_id):
        return self._own_app if app_id == self._own_app.id else self.hub.get(app_id)

    def _idle_sessions(self, now):
        with self._lock:
            sessions = tuple(self._sessions.values())
        expired = []
        for session in sessions:
            idle = session.idle_for(now)
            if idle is not None and idle >= (DETACHED_CLOSE_S if session.had_stream else IDLE_CLOSE_S):
                expired.append(session)
        return expired

    def sweep(self, now=None):
        """Close sessions nobody is using; returns how many were closed."""
        now = time.monotonic() if now is None else now
        with self._lock:
            for session in self._sessions.values():
                session.expire_unarmed_notice(now)
        return sum(session.close(idle_at=now) for session in self._idle_sessions(now))

    def _sweep_loop(self):
        while not self._sweep_stop.wait(SWEEP_S):
            try:
                self.sweep()
            except Exception:  # noqa: BLE001 - the sweeper must outlive one bad close
                pass

    def _reserve_session(self, app_id, client_key):
        """Reserve capacity before checkout or process creation."""
        slot = (app_id, client_key)
        with self._lock:
            if self._closed:
                raise OSError("MCP relay closed")
            active = [s for s in self._sessions.values() if s.app_id == app_id]
            closing = [s for s in self._closing_sessions if s.app_id == app_id]
            opening = sum(count for (app, _), count in self._starting_sessions.items() if app == app_id)
            client_count = self._starting_sessions[slot]
            client_count += sum(s.client_key == client_key for s in (*active, *closing))
            client_full = client_count >= MAX_SESSIONS_PER_CLIENT
            victim = None
            if client_full or len(active) + len(closing) + opening >= MAX_SESSIONS_PER_APP:
                candidates = []
                for session in active:
                    if client_full and session.client_key != client_key:
                        continue
                    with session._lock:
                        if not session._closed and not session.inflight:
                            candidates.append((session.streams > 0, session.last_active, session))
                if not candidates:
                    return False
                _, _, victim = min(candidates, key=lambda item: item[:2])
                del self._sessions[victim.id]
                self._closing_sessions.add(victim)
            self._starting_sessions[slot] += 1
        if victim is not None:
            # The replacement cannot spawn until the child's cleanup completes.
            try:
                self._close_session(victim)
            except BaseException:
                with self._lock:
                    self._release_session_slot(slot)
                raise
        return True

    def _release_session_slot(self, slot):
        """Release one reservation while holding the facet lock."""
        self._starting_sessions[slot] -= 1
        if not self._starting_sessions[slot]:
            del self._starting_sessions[slot]

    def _begin_session_use(self, session, *, stream=False):
        with self._lock:
            return self._sessions.get(session.id) is session and session.begin_use(stream=stream)

    def session_count(self, app_id=None):
        with self._lock:
            return sum(1 for s in self._sessions.values() if app_id is None or s.app_id == app_id)

    def close(self):
        self._unsubscribe()
        self._sweep_stop.set()
        with self._catalog_changed:
            self._closed = True
            sessions = (*self._sessions.values(), *self._closing_sessions)
            self._sessions.clear()
            self._catalog_jobs.clear()
            self._catalog_queue.clear()
            self._catalog_changed.notify_all()
        for session in sessions:
            session.close()
        reader, clock = self._catalog_workers
        if clock is not None:
            clock.join()
        if reader is not None:
            # A native file read cannot be cancelled. It has no publisher after close.
            reader.join(timeout=CHECKOUT_TIMEOUT)
        if self._sweeper is not threading.current_thread():
            self._sweeper.join(timeout=SWEEP_S + 1)

    def _close_session(self, session):
        with self._lock:
            if self._sessions.get(session.id) is session:
                del self._sessions[session.id]
                self._closing_sessions.add(session)
        try:
            session.close()
        finally:
            with self._lock:
                self._closing_sessions.discard(session)

    def _queue_checkout(self, app, start):
        job = self._catalog_jobs.get(app.id)
        if job is None:
            job = self._catalog_jobs[app.id] = _CheckoutJob(app.folder)
            heappush(self._catalog_queue, (start.seq, app.id))
        job.folder = app.folder
        if job.refresh_order is None:
            job.refresh_order = start.seq
        job.latest_order = start.seq
        job.pending.append(start)
        reader, clock = self._catalog_workers
        if clock is None:
            clock = self._start_catalog_worker(self._expire_checkouts, "mcp-checkout-clock")
        if reader is None:
            reader = self._start_catalog_worker(self._read_checkouts, "mcp-checkout-read")
        self._catalog_workers = reader, clock
        if clock is None:
            # Without a deadline worker, conservatively account for these starts now.
            self._expire_checkout(app.id, job, float("inf"))
        self._catalog_changed.notify_all()

    @staticmethod
    def _start_catalog_worker(target, name):
        worker = threading.Thread(target=target, daemon=True, name=name)
        try:
            worker.start()
        except RuntimeError:
            return None
        return worker

    def _catalog(self, app, placed):
        with self._lock:
            state = self._catalogs.get(app.id)
            if state is None:
                return 0, None
            return state.generation, None if placed else state.version

    def _remember_version(self, app_id, version, order):
        if version is not None:
            state = self._catalogs.setdefault(app_id, _Catalog())
            if order > state.version_order:
                state.version, state.version_order = version, order

    def _session_reference(self, folder):
        """Read before spawning the bridge, with a deadline local to initialize."""
        deadline = time.monotonic() + CHECKOUT_TIMEOUT
        slots = self._initial_checkout_slots
        if not slots.acquire(blocking=False):
            return None
        result = queue.Queue(maxsize=1)

        def read():
            try:
                try:
                    version = _checkout_version(folder)
                except (OSError, ValueError):
                    version = None
                result.put_nowait((time.monotonic(), version))
            finally:
                slots.release()

        # Native filesystem reads are not cancellable. Bound these separate
        # readers and give each result only to its waiting initialize request.
        reader = threading.Thread(target=read, daemon=True, name="mcp-session-head")
        try:
            reader.start()
        except RuntimeError:
            slots.release()
            return None
        try:
            completed, version = result.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            return None
        return version if completed <= deadline else None

    def _app_started(self, event):
        if event["type"] != "hub.app.started":
            return
        data = event["data"]
        app_id = data.get("app")
        app = self._app(app_id) if isinstance(app_id, str) else None
        if app is None:
            return
        with self._catalog_changed:
            if self._closed:
                return
            start = _CheckoutStart(next(self._checkout_sequence),
                                   time.monotonic() + CHECKOUT_TIMEOUT, data.get("ready") is True)
            self._queue_checkout(app, start)

    def _read_checkouts(self):
        while True:
            with self._catalog_changed:
                self._catalog_changed.wait_for(lambda: self._closed or self._catalog_queue)
                if self._closed:
                    return
                _, app_id = heappop(self._catalog_queue)
                job = self._catalog_jobs[app_id]
                folder, order = job.folder, job.latest_order
                job.reading, job.pending = job.pending, deque()
                job.refresh_order = None
            version = _checkout_version(folder)
            with self._catalog_changed:
                if self._closed:
                    return
                self._expire_checkout(app_id, job, time.monotonic())
                if job.reading:
                    self._advance_catalog(app_id, version, job.reading)
                if job.reading or job.refresh_order is None:
                    # A current late result may refresh the descriptor only.
                    self._remember_version(app_id, version, order)
                job.reading.clear()
                if job.refresh_order is not None:
                    heappush(self._catalog_queue, (job.refresh_order, app_id))
                else:
                    del self._catalog_jobs[app_id]
                self._catalog_changed.notify_all()

    def _expire_checkout(self, app_id, job, now):
        expired = []
        for starts in (job.reading, job.pending):
            while starts and starts[0].expires_at <= now:
                expired.append(starts.popleft())
        if expired:
            self._advance_catalog(app_id, None, expired)

    def _expire_checkouts(self):
        with self._catalog_changed:
            while not self._closed:
                now = time.monotonic()
                deadline = float("inf")
                for app_id, job in self._catalog_jobs.items():
                    self._expire_checkout(app_id, job, now)
                    for starts in (job.reading, job.pending):
                        if starts:
                            deadline = min(deadline, starts[0].expires_at)
                for session in self._sessions.values():
                    notice_deadline = session.expire_unarmed_notice(now)
                    if notice_deadline is not None:
                        deadline = min(deadline, notice_deadline)
                wait = None if deadline == float("inf") else max(0, deadline - time.monotonic())
                self._catalog_changed.wait(wait)

    def _advance_catalog(self, app_id, version, starts):
        changed = False
        for session in self._sessions.values():
            if session.app_id != app_id or session._closed:
                continue
            applicable = [start for start in starts if start.seq > session.ref_seq]
            if not applicable:
                continue
            # A shared native read may cover starts on both sides of initialize.
            session.ref_seq = applicable[-1].seq
            if version is None or version != session.ref:
                if version is not None:
                    session.ref = version
                session.checkout_changed(ready=all(start.ready for start in applicable))
                changed = True
        state = self._catalogs.setdefault(app_id, _Catalog())
        previous = state.last_start
        seq = starts[-1].seq
        if previous is not None and previous.version != version:
            state.preceding_change_seq = previous.seq
        for start in starts:
            if not start.ready:
                state.unready_seq = start.seq
        counted = version is None or changed
        state.last_start = _ResolvedStart(seq, version, counted)
        if counted:
            # A shared read sees one commit. Unknown versions count per start.
            state.generation += len(starts) if version is None else 1

    def _reconcile_session(self, session):
        state = self._catalogs.get(session.app_id)
        if state is None or state.last_start is None:
            return
        start = state.last_start
        ref_seq = session.ref_seq
        if start.seq <= ref_seq:
            return
        # The checkout may have changed and returned to the sampled SHA before
        # the bridge was published. Keep that debt without retaining a history.
        changed = (start.version is None or start.version != session.ref
                   or state.preceding_change_seq > ref_seq)
        session.ref, session.ref_seq = start.version, start.seq
        if changed:
            session.checkout_changed(ready=state.unready_seq <= ref_seq)
            if not start.counted:
                state.generation += 1
                start.counted = True

    def _forget_session(self, session):
        with self._lock:
            if self._sessions.get(session.id) is session:
                del self._sessions[session.id]

    def _expire_notice(self, session):
        with self._catalog_changed:
            if not self._closed and self._sessions.get(session.id) is session:
                session.notice_window_elapsed()
                self._catalog_changed.notify_all()

    def _finish_notice(self, session, message, delivered):
        with self._catalog_changed:
            if not self._closed and self._sessions.get(session.id) is session:
                session.finish_notice(message, delivered)
                self._catalog_changed.notify_all()

    def describe(self, app_id, *, check=False):
        app = self._app(app_id)
        if app is None:
            raise KeyError(app_id)
        launch_spec(self.hub, app)
        placed = placed_app(self.hub, app)
        generation, version = self._catalog(app, placed)
        result = {"id": app.id, "name": app.name, "app_url": app.url, "folder": str(app.folder or ""),
                  "transport": "http", "mcp_path": PREFIX + app.id + "/mcp",
                  "tools_generation": generation, "version": version[:12] if version else None}
        if placed:
            result.update(location="sparks", app_url=str((placed.get("urls") or {}).get(app.id) or "").rstrip("/"),
                          where=placed["node"]["name"])
        if check:
            started = time.monotonic()
            if placed:
                with open(app.manifest_path, encoding="utf-8-sig") as source:
                    _, values = remote_values(app, json.load(source))
                command = shlex.join([values["PYTHON"], "-c", REMOTE_HEALTH,
                                      values["APP_URL"] + app.health_path, values["TOKEN_FILE"]])
                try:
                    code, body = json.loads(self.hub.placement._ssh(command, timeout=12))
                except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired):
                    code, body = None, None
            else:
                code, body = contract._get(app.health_url(), contract.read_token(app.token_file), 2)
            result["health"] = {"reachable": code is not None, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                "latency_ms": int((time.monotonic() - started) * 1000), "status_code": code,
                                "body": body if isinstance(body, dict) else None,
                                "detail": "" if code == 200 else "app health answered " + str(code)}
        return result

    def list_apps(self):
        apps = []
        for app in [*self.hub.apps, self._own_app]:
            try:
                apps.append(self.describe(app.id))
            except (OSError, ValueError):
                pass
        return {"apps": apps}

    def get(self, req):
        if req.path != PREFIX.rstrip("/") and not req.path.startswith(PREFIX):
            return None
        if not req.agent():
            return Reply({"ok": False, "error": "Hub bearer token required"}, 401)
        if req.path == PREFIX.rstrip("/"):
            return self.list_apps()
        try:
            return self.describe(unquote(req.path[len(PREFIX):]), check=req.q_bool("check"))
        except KeyError:
            return Reply({"ok": False, "error": "unknown family app"}, 404)
        except (OSError, ValueError) as exc:
            return Reply({"ok": False, "error": str(exc)}, 422)

    def post(self, req):
        if req.path != "/api/mcp/resolve":
            return None
        if not req.agent():
            return Reply({"ok": False, "error": "Hub bearer token required"}, 401)
        # Old MCP rows may predate the connector sidecar. Match their actual
        # declared program on the PC, without accepting executable overrides.
        argv = [req.body.get("command") or "", *(req.body.get("args") or [])]
        wanted = [os.path.normcase(os.path.normpath(str(arg))) for arg in argv]
        for app in [*self.hub.apps, self._own_app]:
            try:
                declared, _ = launch_spec(self.hub, app, local=True)
            except (OSError, ValueError):
                continue
            if wanted == [os.path.normcase(os.path.normpath(arg)) for arg in declared]:
                try:
                    return {"app": self.describe(app.id)}
                except (OSError, ValueError) as exc:
                    return Reply({"ok": False, "error": str(exc)}, 422)
        return {"app": None}

    @classmethod
    def tools(cls):
        return [{"name": "hub_mcp_apps", "description": "Family apps reachable through the Hub's MCP relay, with optional app health. Does not start apps or bridges.",
                 "annotations": {"readOnlyHint": True}, "inputSchema": {"type": "object", "properties": {
                     "app": {"type": "string"}, "check": {"type": "boolean", "default": False}}}}]

    def handlers(self):
        def describe(arguments):
            if arguments.get("app"):
                return self.describe(str(arguments["app"]), check=bool(arguments.get("check")))
            return self.list_apps()
        return {"hub_mcp_apps": describe}

    def _open(self, app_id):
        """Start a closed app whose bridge has nothing to say without it; True once it is up."""
        app = self._app(app_id)
        blocked = getattr(self.hub, "automation_blocked", None)
        if app is None or app is self._own_app or placed_app(self.hub, app) or not hasattr(self.hub, "start"):
            return False
        if (blocked is not None and blocked(app_id)) or procs.health(app).state != "down":
            return False
        return bool((self.hub.start(app_id, wait=True) or {}).get("ok"))

    def handle(self, handler, *, message=None):
        """Streamable HTTP, handled before the ordinary JSON API body reader. ``message``: one already read, tried
        once more with its app open."""
        again, message = message is None, message or {}
        if handler.command == "POST" and again:
            # Drain each message before returning an HTTP error. Closing a
            # socket with unread POST data can reset even the error response.
            message = handler._read_body(limit=int(handler.headers.get("Content-Length") or 0))
        if not handler._agent_ok():
            return
        if handler.command == "POST" and message.get("jsonrpc") != "2.0":
            return handler._json({"error": "expected a JSON-RPC message"}, 400)
        app_id = unquote(urlsplit(handler.path).path[len(PREFIX):-len("/mcp")])
        session_id = handler.headers.get("Mcp-Session-Id")
        with self._lock:
            session = self._sessions.get(session_id)
        if session is not None and session.app_id != app_id:
            return handler._json({"error": "session belongs to another app"}, 404)
        if handler.command == "DELETE":
            if session is None:
                return handler._json({"error": "unknown MCP session"}, 404)
            self._close_session(session)
            return handler._json({}, 200)
        if handler.command == "GET":
            if session is None or session._closed:
                return handler._json({"error": "unknown MCP session"}, 404)
            return self._stream(handler, session)
        if handler.command != "POST":
            return handler._json({"error": "method not allowed"}, 405)
        created = False
        slot = None
        try:
            if session is None:
                if session_id or message.get("method") != "initialize" or "id" not in message:
                    return handler._json({"error": "unknown MCP session"}, 404)
                app = self._app(app_id)
                if app is None:
                    return handler._json({"error": "unknown family app"}, 404)
                client_info = (message.get("params") or {}).get("clientInfo") or {}
                client_key = (hashlib.sha256(handler.headers.get("Authorization", "").encode()).hexdigest()[:16],
                              str(client_info.get("name") or ""))
                if not self._reserve_session(app_id, client_key):
                    return handler._json({"jsonrpc": "2.0", "id": message.get("id"), "error": {
                        "code": -32000, "message": "too many busy MCP sessions for this app"}}, 503)
                slot = (app_id, client_key)
                argv, env = launch_spec(self.hub, app)
                placed = placed_app(self.hub, app)
                with self._lock:
                    if self._closed:
                        raise OSError("MCP relay closed")
                    ref_seq = next(self._checkout_sequence)
                ref = None if placed else self._session_reference(app.folder)
                session = Session(app_id, argv, env, app.folder, ref, ref_seq,
                                  self._expire_notice, self._forget_session)
                session.client_key = client_key
                with self._catalog_changed:
                    if self._closed:
                        raise OSError("MCP relay closed")
                    if not session.begin_use():
                        raise OSError("MCP bridge exited before initialize")
                    self._remember_version(app_id, ref, ref_seq)
                    self._sessions[session.id] = session
                    self._release_session_slot(slot)
                    slot = None
                    self._reconcile_session(session)
                    self._catalog_changed.notify_all()
                created = True
            elif not self._begin_session_use(session):
                return handler._json({"error": "unknown MCP session"}, 404)
            try:
                if "method" in message and "id" in message:
                    result, status = session.request(message), 200
                else:
                    session.send(message)
                    result, status = None, 202
            finally:
                session.end_use()
            if created and "error" in result:
                self._close_session(session)
        except queue.Empty:
            result = {"jsonrpc": "2.0", "id": message["id"],
                      "error": {"code": -32000, "message": "MCP bridge response timed out"}}
            status = 200
        except (OSError, ValueError) as exc:
            if session is not None:
                self._close_session(session)
            if created and again and self._open(app_id):
                return self.handle(handler, message=message)
            return handler._json({"jsonrpc": "2.0", "id": message.get("id"),
                                  "error": {"code": -32000, "message": str(exc)}}, 200 if session else 422)
        finally:
            if slot is not None:
                with self._lock:
                    self._release_session_slot(slot)
        try:
            return self._reply(handler, result, status, session.id)
        except ConnectionError:
            # The HTTP peer is gone. Other calls can still use this bridge.
            handler.close_connection = True

    @staticmethod
    def _reply(handler, payload, status, session_id):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else b""
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Mcp-Session-Id", session_id)
        handler.end_headers()
        handler.wfile.write(body)

    def _stream(self, handler, session):
        if not self._begin_session_use(session, stream=True):
            return handler._json({"error": "unknown MCP session"}, 404)
        try:
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("Connection", "close")
            handler.end_headers()
            handler.close_connection = True
            while not session._closed:
                now = time.monotonic()
                deadline = session.expire_unarmed_notice(now)
                timeout = SSE_KEEPALIVE_S if deadline is None else min(SSE_KEEPALIVE_S, deadline - now)
                try:
                    message = session.next_event(timeout=timeout)
                except queue.Empty:
                    if deadline is not None and time.monotonic() >= deadline:
                        continue
                    handler.wfile.write(b": keepalive\n\n")
                    handler.wfile.flush()
                    continue
                if message is None:
                    return
                delivered = False
                try:
                    handler.wfile.write(("event: message\ndata: " + json.dumps(message, ensure_ascii=False) + "\n\n").encode("utf-8"))
                    handler.wfile.flush()
                    delivered = True
                except OSError:
                    if message is not _TOOLS_NOTICE:
                        session.retry_event(message)
                    raise
                finally:
                    if message is _TOOLS_NOTICE:
                        self._finish_notice(session, message, delivered)
        except OSError:
            return
        finally:
            session.end_use(stream=True)
