"""Proof that the watchdog acts only on life-scoped, owned process trees."""
import json
from pathlib import Path
import os
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts.window_watchdog import (
    NW_PYTHON, NW_SCRIPT, Process, Scope, main, read_handoffs, run, safe_command, sweep, write_handoff,
)


class DesktopDouble:
    def __init__(self, *windows):
        self.windows = windows
        self.hidden = []

    def visible(self):
        return self.windows

    def hide(self, hwnd, pid):
        self.hidden.append((hwnd, pid))
        return True


class ScopeTests(unittest.TestCase):
    def test_registered_windows_and_reused_pid(self):
        root = Process(10, 1, 1, "pythonw.exe")
        child = Process(11, 10, 2, "pythonw.exe")
        unrelated = Process(12, 1, 3, "pythonw.exe")
        stale = Process(13, 10, 2, "pythonw.exe")
        windows = DesktopDouble((111, 11), (112, 12), (113, 13))
        records = []
        scope = Scope(root_ids=[root.identity])
        sweep(scope, windows, {proc.pid: proc for proc in (root, child, unrelated, stale)},
              lambda proc: ("pythonw", "script.py", "--token", "sample-secret"),
              lambda identity: identity == child.identity, records.append)

        self.assertEqual(windows.hidden, [(111, 11)])
        self.assertEqual([row["pid"] for row in records[0]["ancestors"]], [11, 10])
        self.assertNotIn("command", records[0])
        self.assertNotIn("title", records[0])
        self.assertNotIn("sample-secret", json.dumps(records))

    def test_explicit_scope_required_before_snapshot(self):
        with patch("scripts.window_watchdog.sys.platform", "win32"), \
                patch("scripts.window_watchdog.process_snapshot") as snapshot:
            with self.assertRaises(SystemExit):
                main(["--log", "unused", "--once"])
            snapshot.assert_not_called()

    def test_detects_live_wrappers_and_retains_proven_children(self):
        shell = Process(10, 1, 1, "PowerShell.EXE")
        browser = Process(11, 10, 2, "chrome.exe")
        unrelated = Process(20, 1, 1, "powershell.exe")
        directory = r"C:\QA\lanzar-oculto"
        args = ("powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                "-ExecutionPolicy", "Bypass", "-File")
        scope = Scope(launcher_directories=[directory])
        owned = scope.resolve({10: shell, 11: browser, 20: unrelated}, lambda proc: (
            *args, directory + r"\w-0123456789.ps1") if proc.pid == 10 else (
            *args, r"C:\Other\lanzar-oculto\w-0123456789.ps1"))
        self.assertEqual(set(owned), {shell.identity, browser.identity})
        self.assertIn(browser.identity, scope.resolve({11: browser}, lambda _: ()))

    def test_current_launcher_cli_hides_and_logs_only_its_descendant(self):
        hub = Process(10, 1, 1, "python.exe")
        wmi = Process(20, 1, 2, "WmiPrvSE.exe")
        launcher = Process(21, 20, 3, "PythonW.EXE")
        shell = Process(22, 21, 4, "powershell.exe")
        owned = Process(23, 22, 5, "pythonw.exe")
        other_launcher = Process(30, 20, 3, "pythonw.exe")
        other = Process(31, 30, 6, "pythonw.exe")
        processes = {proc.pid: proc for proc in (hub, wmi, launcher, shell, owned, other_launcher, other)}
        tail = (r"E:\QA\run.log", "powershell.exe", "-NoProfile", "-File", r"E:\QA\run.ps1")
        commands = {
            launcher.pid: (NW_PYTHON, NW_SCRIPT.upper(), *tail),
            other_launcher.pid: (NW_PYTHON, r"E:\Private\lanza-nw.pyw", *tail),
        }
        desk = DesktopDouble((123, owned.pid), (131, other.pid))
        with TemporaryDirectory() as folder:
            log = Path(folder) / "vigia-ventanas.log"
            with patch("scripts.window_watchdog.process_snapshot", return_value=processes), \
                 patch("scripts.window_watchdog.process_command",
                       side_effect=lambda proc: commands.get(proc.pid, ("pythonw", "window.py"))), \
                 patch("scripts.window_watchdog.current", return_value=True), \
                 patch("scripts.window_watchdog.Windows", return_value=desk), \
                 patch("scripts.window_watchdog.sys.platform", "win32"):
                main(["--hub-pid", str(hub.pid), "--log", str(log), "--once",
                      "--launcher-directory", str(Path(NW_SCRIPT).parent),
                      "--nw-membership-dir", str(Path(folder) / "membership")])

            self.assertEqual(desk.hidden, [(123, owned.pid)])
            rows = [json.loads(line.split(" VENTANA: ", 1)[1])
                    for line in log.read_text(encoding="utf-8").splitlines() if " VENTANA: " in line]
            self.assertEqual([row["pid"] for row in rows], [owned.pid])
            self.assertEqual([proc["pid"] for proc in rows[0]["ancestors"]], [23, 22, 21])
            self.assertTrue(rows[0]["hide_requested"])

    def test_current_launcher_rejects_lookalike_commands(self):
        proc = Process(21, 20, 3, "pythonw.exe")
        child = Process(22, 21, 4, "pythonw.exe")
        snapshot = {proc.pid: proc, child.pid: child}
        for args in (
            (NW_PYTHON, NW_SCRIPT, "log"),
            (NW_PYTHON, NW_SCRIPT, "", "child.exe"),
            (NW_PYTHON, NW_SCRIPT, "log", ""),
            (NW_PYTHON, "personal.pyw", "log", NW_SCRIPT),
            (NW_PYTHON, "lanza-nw.pyw", "log", "child.exe"),
            (r"C:\Other\pythonw.exe", NW_SCRIPT, "log", "child.exe"),
        ):
            with self.subTest(args=args):
                scope = Scope(launcher_directories=[Path(NW_SCRIPT).parent])
                self.assertEqual(scope.resolve(snapshot, lambda who: args if who == proc else ()), {})
        scope = Scope(launcher_directories=[Path(NW_SCRIPT).parent])
        valid = (NW_PYTHON, NW_SCRIPT, "log", "child.exe")
        self.assertNotIn(child.identity, Scope().resolve(snapshot, lambda who: valid if who == proc else ()))
        self.assertIn(child.identity, scope.resolve(snapshot, lambda who: valid if who == proc else ()))
        self.assertIn(child.identity, scope.resolve({child.pid: child}, lambda _: ()))

    def test_parent_pid_reuse_does_not_authorize_older_child(self):
        original = Process(10, 1, 1, "python.exe")
        reused = Process(10, 1, 5, "python.exe")
        older = Process(11, 10, 3, "python.exe")
        scope = Scope(root_ids=[original.identity])
        self.assertEqual(scope.resolve({10: reused, 11: older}, lambda _: ()), {})
        scoped_to_new = Scope(root_ids=[reused.identity])
        self.assertNotIn(older.identity, scoped_to_new.resolve({10: reused, 11: older}, lambda _: ()))

    def test_only_codex_worker_tree_under_registered_hub(self):
        hub = Process(10, 1, 1, "python.exe")
        worker = Process(11, 10, 2, "codex.exe")
        test = Process(12, 11, 3, "python.exe")
        app = Process(13, 10, 4, "chrome.exe")
        personal_codex = Process(14, 1, 5, "codex.exe")
        processes = {proc.pid: proc for proc in (hub, worker, test, app, personal_codex)}
        scope = Scope(hub_ids=[hub.identity])
        owned = scope.resolve(processes, lambda _: ("codex.exe", "exec"))
        self.assertEqual(set(owned), {worker.identity, test.identity})
        self.assertEqual([proc.pid for proc in owned[test.identity]], [12, 11, 10])

    def test_profile_named_exec_is_not_a_worker(self):
        hub = Process(10, 1, 1, "pythonw.exe")
        child = Process(11, 10, 2, "codex.exe")
        processes = {10: hub, 11: child}
        for args in (["codex.exe", "--profile", "exec"], ["codex.exe", "login", "--profile", "exec"]):
            with self.subTest(args=args):
                scope = Scope(hub_ids=[hub.identity])
                self.assertEqual(scope.resolve(processes, lambda _: args), {})

    def test_a_hub_worker_does_not_authorize_its_launcher_siblings(self):
        hub = Process(10, 1, 1, "python.exe")
        relay = Process(20, 10, 2, "cmd.exe")
        worker = Process(11, 20, 3, "codex.exe")
        unrelated = Process(12, 20, 4, "chrome.exe")
        processes = {proc.pid: proc for proc in (hub, relay, worker, unrelated)}
        scope = Scope(hub_ids=[hub.identity])
        command = lambda _: ("codex.exe", "exec")
        self.assertIn(worker.identity, scope.resolve(processes, command))
        del processes[worker.pid]
        self.assertNotIn(unrelated.identity, scope.resolve(processes, command))


    def test_records_a_hidden_descendant_before_its_root_exits(self):
        root = Process(10, 1, 100, "pythonw.exe")
        bridge = Process(11, 10, 200, "pythonw.exe")
        child = Process(12, 11, 300, "pythonw.exe")
        outsider = Process(13, 1, 400, "pythonw.exe")
        snapshot = {proc.pid: proc for proc in (root, bridge, child, outsider)}
        scope = Scope(root_ids=[root.identity])
        records = []
        sweep(scope, DesktopDouble(), snapshot, lambda _: (), lambda _: True, records.append)
        self.assertEqual(records, [])

        reused = Process(10, 1, 500, "pythonw.exe")
        after_exit = {proc.pid: proc for proc in (reused, child, outsider)}
        desk = DesktopDouble((112, 12), (113, 13), (110, 10))
        sweep(scope, desk, after_exit, lambda _: (), lambda _: True, records.append)

        self.assertEqual(desk.hidden, [(112, 12)])
        self.assertEqual([item["pid"] for item in records[0]["ancestors"]], [12, 11, 10])

    def test_launch_registration_covers_the_gap_and_ignores_a_copied_legacy_token(self):
        reused_root = Process(40, 1, 900, "pythonw.exe")
        reused_bridge = Process(41, 1, 910, "python.exe")
        owned = Process(42, 41, 210, "pythonw.exe")
        outsider = Process(43, 99, 220, "pythonw.exe")
        stale = Process(44, 98, 220, "pythonw.exe")
        wrong = Process(45, 97, 220, "pythonw.exe")
        desk = DesktopDouble((142, 42), (143, 43), (144, 44), (145, 45))
        snapshot = {proc.pid: proc for proc in (reused_root, reused_bridge, owned, outsider, stale, wrong)}
        register = {"pid": 40, "born": 100, "command": ["pythonw.exe", "lanza-nw.pyw"]}
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            def record(file, pid, born):
                (directory / file).write_text(json.dumps({"pid": pid, "born": born, "root": register}),
                                              encoding="utf-8")

            record("member-42-210.json", 42, 210)
            record("member-44-219.json", 44, 219)
            record("member-45-220.json", 42, 210)
            token = "a" * 32
            (directory / f"{token}.json").write_text(json.dumps(register), encoding="utf-8")
            reports = []
            with patch.dict(os.environ, {"HOARD_NW_MEMBERSHIP": token}), \
                 patch("scripts.window_watchdog.psutil.Process") as inspect:
                sweep(Scope(), desk, snapshot, lambda _: (), lambda _: True, reports.append,
                      membership_dir=directory)
            inspect.assert_not_called()
            self.assertEqual(desk.hidden, [(142, 42)])
            self.assertEqual(reports[0]["launcher"], {**register, "command": ["[redacted]"]})
            self.assertEqual([row["pid"] for row in reports[0]["ancestors"]], [42])

    def test_launcher_records_its_job_members_by_exact_identity_without_changing_popen(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "lanza-nw.pyw"
        kernel = Mock()
        kernel.GetCurrentProcess.return_value = 42
        kernel.CreateJobObjectW.return_value = 500

        def times(handle, created, *_):
            created._obj.dwHighDateTime = 3
            created._obj.dwLowDateTime = handle
            return True

        def ids(handle, kind, output, *_):
            self.assertEqual((handle, kind), (500, 3))
            output._obj.assigned = output._obj.count = 2
            output._obj.pids[0] = 81
            output._obj.pids[1] = 82
            return True

        def belongs(handle, job, result):
            self.assertEqual(job, 500)
            result._obj.value = handle == 81
            return True

        kernel.GetProcessTimes.side_effect = times
        kernel.QueryInformationJobObject.side_effect = ids
        kernel.OpenProcess.side_effect = lambda _access, _inherit, pid: pid
        kernel.IsProcessInJob.side_effect = belongs
        with TemporaryDirectory() as folder:
            directory = Path(folder) / "membership"
            log = str(Path(folder) / "launch.log")
            command = ["child.exe", "--token", "sample"]
            helper = ["pythonw.exe", str(script), log, *command]
            child = Mock(pid=81)
            child.wait.return_value = 0
            root = {"pid": os.getpid(), "born": (3 << 32) | 42,
                    "command": ["[redacted]"]}

            def start(argv, **kwargs):
                self.assertEqual(argv, command)
                self.assertEqual(kwargs["creationflags"], 0x08004000)
                self.assertTrue(kwargs["close_fds"])
                self.assertEqual(kwargs["stdout"].name, log)
                record = directory / f'root-{root["pid"]}-{root["born"]}.json'
                self.assertEqual(json.loads(record.read_text(encoding="utf-8")), root)
                return child

            with patch("ctypes.WinDLL", return_value=kernel, create=True), \
                 patch("subprocess.Popen", side_effect=start) as launch, \
                 patch.dict(os.environ, {"HOARD_NW_MEMBERSHIP_DIR": str(directory)}), \
                 patch.object(sys, "argv", helper[1:]), patch.object(sys, "orig_argv", helper):
                runpy.run_path(str(script), run_name="__main__")
            launch.assert_called_once()
            child.wait.assert_called_once()
            born = (3 << 32) | 81
            record = directory / f"member-81-{born}.json"
            self.assertEqual(json.loads(record.read_text(encoding="utf-8")),
                             {"pid": 81, "born": born, "root": root})
            self.assertFalse(tuple(directory.glob("member-82-*.json")))
            kernel.AssignProcessToJobObject.assert_called_once_with(500, 42)
            self.assertEqual(json.loads(Path(log + ".pid").read_text(encoding="ascii"))["pid"], 81)
            self.assertIn("LANZADOR EXIT 0", Path(log).read_text(encoding="ascii"))

    def test_handoff_preserves_a_verified_lifetime_across_an_entire_gap(self):
        root = Process(20, 1, 100, "pythonw.exe")
        child = Process(21, 20, 200, "pythonw.exe")
        outsider = Process(22, 1, 300, "pythonw.exe")
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            approved = Scope(root_ids=[root.identity]).resolve(
                {20: root, 21: child, 22: outsider}, lambda _: ())
            self.assertNotIn(outsider.identity, approved)
            with patch("scripts.window_watchdog.current", return_value=True):
                write_handoff(directory, approved[child.identity])
            self.assertEqual(len(list(directory.iterdir())), 1)

            pending = {child.pid: child, outsider.pid: outsider}
            saved = read_handoffs(directory, pending)
            self.assertEqual(saved, {child.identity: (child, root)})
            desk = DesktopDouble((121, 21), (122, 22))
            sweep(Scope(), desk, pending, lambda _: (), lambda _: True, lambda _: None, handoffs=saved)
            self.assertEqual(desk.hidden, [(121, 21)])

            reused = Process(child.pid, 1, 400, child.name)
            self.assertEqual(read_handoffs(directory, {reused.pid: reused}), {})
            wrong = Process(child.pid, 99, child.born, child.name)
            self.assertEqual(read_handoffs(directory, {wrong.pid: wrong}), {})


    def test_periodic_scan_keeps_hidden_ancestry_with_no_windows(self):
        root = Process(30, 1, 100, "pythonw.exe")
        child = Process(31, 30, 200, "pythonw.exe")
        parent_alive = {root.pid: root, child.pid: child}
        scope = Scope(root_ids=[root.identity])
        desk = DesktopDouble((131, child.pid), (132, root.pid))
        with TemporaryDirectory() as folder:
            log = Path(folder) / "vigia-ventanas.log"
            with patch("scripts.window_watchdog.process_snapshot", side_effect=[
                    parent_alive, {child.pid: child, root.pid: Process(30, 1, 300, root.name)}]), \
                 patch("scripts.window_watchdog.process_command", return_value=()), \
                 patch("scripts.window_watchdog.current", return_value=True):
                run(scope, DesktopDouble(), log, once=True)
                run(scope, desk, log, once=True)

            self.assertEqual(desk.hidden, [(131, child.pid)])
            self.assertEqual(log.read_text(encoding="utf-8").count("VENTANA:"), 1)


    def test_sensitive_arguments_are_redacted_in_log(self):
        self.assertEqual(safe_command(["--api-key=secret", "Authorization=Bearer abc", "Bearer xyz",
                                      "ordinary", "--token", "sample"]),
                         ["[redacted]"])


if __name__ == "__main__":
    unittest.main()
