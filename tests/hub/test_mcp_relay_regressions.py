"""Deterministic relay lifecycle checks using synthetic sessions and process doubles."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
import io
import json
from pathlib import Path
import queue
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from hoard_link.hub.config import HubConfig
from hoard_link.hub import mcp_relay as relay


class Process:
    def __init__(self):
        self.stdin = io.StringIO()
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        self.returncode = None

    def wait(self, timeout=None):
        self.returncode = 0

    def poll(self):
        return self.returncode


class Init:
    command = "POST"
    path = relay.PREFIX + "fixture/mcp"

    def __init__(self, client):
        self.headers = {}
        self.body = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"clientInfo": {"name": client}}}
        self.wfile = io.BytesIO()
        self.status = self.payload = None

    def _agent_ok(self):
        return True

    def _read_body(self, limit):
        return self.body

    def _json(self, payload, status):
        self.payload, self.status = payload, status

    def send_response(self, status):
        self.status = status

    def send_header(self, key, value):
        pass

    def end_headers(self):
        pass


class RelayRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="relay3-"))
        self.app = SimpleNamespace(id="fixture", folder=Path(self.tmp))
        self.config = HubConfig(port=0, data_dir=str(Path(self.tmp) / "hub"))
        events = SimpleNamespace(subscribe=lambda callback: lambda: None)
        self.hub = SimpleNamespace(config=self.config, events=events, get=lambda name: self.app)
        self.enterContext(patch.object(relay.proc, "popen", side_effect=lambda *a, **k: Process()))
        self.killed = self.enterContext(patch.object(relay.proc, "kill_tree", side_effect=self.kill))
        start = threading.Thread.start

        def start_except_pipe_readers(thread):
            if thread.name not in {"mcp-relay-fixture", "mcp-stderr-fixture"}:
                start(thread)

        self.enterContext(patch.object(relay.threading.Thread, "start", start_except_pipe_readers))
        self.facet = relay.McpRelayFacet(self.hub)
        self.addCleanup(self.facet.close)

    @staticmethod
    def kill(process, **_):
        process.returncode = 0
        return True

    def session(self):
        return relay.Session("fixture", [], {}, self.app.folder, "a" * 40, -1,
                             self.facet._expire_notice, self.facet._forget_session)

    def test_close_reaches_process_cleanup_while_writer_lock_is_held(self):
        session = self.session()
        done = threading.Event()

        def close():
            session.close()
            done.set()

        session._write_lock.acquire()
        try:
            with patch.object(relay, "BRIDGE_EOF_GRACE_S", .01):
                closer = threading.Thread(target=close, daemon=True)
                closer.start()
                completed = done.wait(1)
                stopped = session.process.poll() is not None
        finally:
            session._write_lock.release()
        closer.join(2)
        self.assertTrue(completed, "close waited for the blocked writer")
        self.assertTrue(stopped)
        self.killed.assert_called_once()

    def test_symbolic_branch_checkout_resolves_loose_and_packed_references(self):
        git = Path(self.tmp) / ".git"
        heads = git / "refs" / "heads"
        heads.mkdir(parents=True)
        (git / "HEAD").write_text("ref: refs/heads/alias\n", encoding="ascii")
        (heads / "alias").write_text("ref: refs/heads/main\n", encoding="ascii")
        commit = "b" * 40
        (heads / "main").write_text(commit + "\n", encoding="ascii")
        with self.subTest(format="loose"):
            self.assertEqual(relay._checkout_version(git.parent), commit)
        (heads / "main").unlink()
        (git / "packed-refs").write_text(f"{commit} refs/heads/main\n", encoding="ascii")
        with self.subTest(format="packed"):
            self.assertEqual(relay._checkout_version(git.parent), commit)
        (heads / "main").write_text("ref: refs/heads/alias\n", encoding="ascii")
        with self.subTest(format="cycle"):
            self.assertIsNone(relay._checkout_version(git.parent))

    def test_sweep_delivers_final_notice_if_clock_and_timer_cannot_start(self):
        session = self.session()
        self.facet._sessions[session.id] = session
        with (
            patch.object(self.facet, "_start_catalog_worker", return_value=None),
            patch.object(relay.threading.Timer, "start", side_effect=RuntimeError("fixture timer unavailable")),
        ):
            self.facet._app_started({"type": "hub.app.started", "data": {"app": "fixture", "ready": False}})
            first = session.next_event(timeout=.1)
            self.facet._finish_notice(session, first, True)
            self.assertEqual(first["method"], "notifications/tools/list_changed")
            self.assertIsNone(self.facet._catalog_workers[1])
            self.assertIsNone(session._notice_timer)
            self.facet.sweep(now=session._notice_deadline + .01)
            try:
                trailing = session.next_event(timeout=.1)
            except queue.Empty:
                self.fail("the trailing notification was lost after the window expired")
            self.assertEqual(trailing, first)

    def test_relay_shutdown_waits_for_bridge_already_closing_by_delete(self):
        self.check_shutdown_waits_for_cleanup("DELETE")

    def test_relay_shutdown_waits_for_bridge_already_closing_by_eof(self):
        self.check_shutdown_waits_for_cleanup("EOF")

    def check_shutdown_waits_for_cleanup(self, command):
        session = self.session()
        self.facet._sessions[session.id] = session
        in_eof = threading.Event()
        finish_eof = threading.Event()
        shutdown_started = threading.Event()

        def wait_for_eof(timeout=None):
            in_eof.set()
            if not finish_eof.wait(5):
                raise AssertionError("EOF gate timed out")
            session.process.returncode = 0

        def shutdown():
            shutdown_started.set()
            self.facet.close()
            return session.process.poll()

        deletion = Init("fixture")
        deletion.command = "DELETE"
        deletion.headers["Mcp-Session-Id"] = session.id
        with (
            patch.object(session.process, "wait", side_effect=wait_for_eof),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            if command == "DELETE":
                cleanup = pool.submit(self.facet.handle, deletion)
            else:
                cleanup = pool.submit(session.close)
            try:
                self.assertTrue(in_eof.wait(2))
                closure = pool.submit(shutdown)
                self.assertTrue(shutdown_started.wait(2))
                try:
                    closure.result(timeout=.5)
                except TimeoutError:
                    early = False
                else:
                    early = True
            finally:
                finish_eof.set()
            cleanup.result(timeout=3)
            status = closure.result(timeout=3)
        self.assertFalse(early, "relay shutdown returned while the child still waited for EOF")
        self.assertEqual(status, 0)

    def test_sweep_rechecks_activity_before_closing(self):
        session = self.session()
        self.facet._sessions[session.id] = session
        ping = Init("fixture")
        ping.headers["Mcp-Session-Id"] = session.id
        ping.body = {"jsonrpc": "2.0", "id": 2, "method": "ping"}
        now = session.last_active + relay.IDLE_CLOSE_S + 1
        selected = threading.Event()
        begin_close = threading.Event()
        in_flight = threading.Event()
        finish_ping = threading.Event()
        scan = self.facet._idle_sessions

        def gated_scan(clock):
            sessions = scan(clock)
            if clock == now:
                self.assertIn(session, sessions)
                selected.set()
                if not begin_close.wait(5):
                    raise AssertionError("idle scan gate timed out")
            return sessions

        def respond(message):
            in_flight.set()
            if not finish_ping.wait(5):
                raise AssertionError("ping gate timed out")
            if session._closed:
                raise OSError("MCP bridge closed")
            return {"jsonrpc": "2.0", "id": message["id"], "result": {}}

        with (
            patch.object(self.facet, "_idle_sessions", side_effect=gated_scan),
            patch.object(session, "request", side_effect=respond),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            swept = pool.submit(self.facet.sweep, now=now)
            try:
                self.assertTrue(selected.wait(2))
                posted = pool.submit(self.facet.handle, ping)
                self.assertTrue(in_flight.wait(2))
                begin_close.set()
                closed = swept.result(timeout=3)
            finally:
                begin_close.set()
                finish_ping.set()
            posted.result(timeout=3)
        self.assertEqual(closed, 0)
        self.assertEqual(json.loads(ping.wfile.getvalue())["result"], {})
        self.assertIsNone(session.process.poll())

    def check_parallel_capacity(self, limit, names):
        entered = threading.Event()
        release = threading.Event()

        def read_checkout(folder):
            entered.set()
            release.wait(5)
            return "a" * 40

        with (
            patch.object(relay, limit, 1),
            patch.object(relay, "launch_spec", return_value=([], {})),
            patch.object(relay, "placed_app", return_value=False),
            patch.object(self.facet, "_session_reference", side_effect=read_checkout),
            patch.object(relay.Session, "request", return_value={"jsonrpc": "2.0", "id": 1, "result": {}}),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            first, second = map(Init, names)
            first_task = pool.submit(self.facet.handle, first)
            try:
                self.assertTrue(entered.wait(2), "first checkout never started")
                second_task = pool.submit(self.facet.handle, second)
                try:
                    second_task.result(timeout=1)
                except TimeoutError:
                    pass
            finally:
                release.set()
            first_task.result(timeout=5)
            second_task.result(timeout=5)

        self.assertEqual(self.facet.session_count(), 1, (first.status, second.status))
        self.assertEqual((first.status, second.status), (200, 503))

    def test_parallel_initializes_reserve_app_capacity(self):
        self.check_parallel_capacity("MAX_SESSIONS_PER_APP", ("one", "two"))

    def test_parallel_initializes_reserve_client_capacity(self):
        self.check_parallel_capacity("MAX_SESSIONS_PER_CLIENT", ("same", "same"))

    def test_busy_client_is_refused_at_its_own_limit(self):
        def initialize(handler):
            self.facet.handle(handler)
            return handler.status

        with (
            patch.object(relay, "MAX_SESSIONS_PER_APP", 4),
            patch.object(relay, "MAX_SESSIONS_PER_CLIENT", 1),
            patch.object(relay, "launch_spec", return_value=([], {})),
            patch.object(relay, "placed_app", return_value=False),
            patch.object(self.facet, "_session_reference", return_value="a" * 40),
            patch.object(relay.Session, "request", return_value={"jsonrpc": "2.0", "id": 1, "result": {}}),
        ):
            self.assertEqual(initialize(Init("same")), 200)
            active, = self.facet._sessions.values()
            active.begin_use()
            try:
                second_status = initialize(Init("same"))
                live = sum(s.process.poll() is None for s in self.facet._sessions.values())
            finally:
                active.end_use()

        self.assertEqual((second_status, live, active.process.poll()), (503, 1, None))

    def test_failed_bridge_start_releases_its_session_slot(self):
        failed_process = Process()
        failed, retry = Init("same"), Init("same")
        start = threading.Thread.start

        def fail_reader(thread):
            if thread.name == "mcp-relay-fixture":
                raise RuntimeError("no bridge reader available")
            start(thread)

        with (
            patch.object(relay, "MAX_SESSIONS_PER_APP", 1),
            patch.object(relay, "MAX_SESSIONS_PER_CLIENT", 1),
            patch.object(relay, "launch_spec", return_value=([], {})),
            patch.object(relay, "placed_app", return_value=False),
            patch.object(self.facet, "_session_reference", return_value="a" * 40),
            patch.object(relay.Session, "request", return_value={"jsonrpc": "2.0", "id": 1, "result": {}}),
        ):
            with (
                patch.object(relay.proc, "popen", return_value=failed_process),
                patch.object(threading.Thread, "start", fail_reader),
            ):
                self.facet.handle(failed)
            self.assertEqual(failed.status, 422)
            self.assertEqual(failed_process.poll(), 0)
            self.assertEqual(self.facet.session_count(), 0)
            self.facet.handle(retry)
        self.assertEqual(retry.status, 200)
        self.assertEqual(self.facet.session_count(), 1)
