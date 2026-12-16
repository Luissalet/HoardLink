"""Polling the family must not read the whole process table for each app: the page and dozens of agents ask at once."""
from __future__ import annotations

import os
import threading
import time
from types import SimpleNamespace

from hoard_link.hub import desktop, procs
from hoard_link.hub.today import TodayFacet

ROOT = os.path.abspath("profiles-root")
SEP = "\\" if os.name == "nt" else "/"


class _Process:
    def __init__(self, pid, name, cmdline=(), parent=0):
        self.pid, self._name, self._cmd, self._parent = pid, name, list(cmdline), parent
        self.reads = 0
        self.alive = True

    def name(self):
        return self._name

    def cmdline(self):
        self.reads += 1
        return self._cmd

    def create_time(self):
        return float(self.pid)

    def is_running(self):
        return self.alive

    def ppid(self):
        return self._parent


def _machine(monkeypatch, processes):
    tables = []

    def ppid_map():
        tables.append(1)
        return {p.pid: p._parent for p in processes}

    ps = SimpleNamespace(process_iter=lambda attrs=None: list(processes), _ppid_map=ppid_map)
    monkeypatch.setattr(desktop, "_psutil", lambda: ps)
    monkeypatch.setattr(procs, "_psutil", lambda: ps)
    for module in (desktop, procs):
        monkeypatch.setattr(module, "recent_process_rows", lambda: None)
    monkeypatch.setattr(desktop, "_window_owner", {})
    monkeypatch.setattr(procs, "_parents", (0.0, {}, {}))
    monkeypatch.setattr(desktop, "proc_info", lambda pid: procs.ProcInfo(pid=pid))
    return ps, tables


def test_windows_are_found_without_reading_every_browser_again(monkeypatch):
    flag = f"--user-data-dir={ROOT}{SEP}links"
    window = _Process(10, "msedge.exe", ["msedge.exe", flag])
    renderer = _Process(11, "msedge.exe", ["msedge.exe", "--type=renderer", flag], parent=10)
    others = [_Process(100 + i, "chrome.exe", ["chrome.exe", "--user-data-dir=C:/elsewhere"]) for i in range(30)]
    table = [window, renderer, *others, _Process(5, "python.exe", ["python.exe"])]
    _machine(monkeypatch, table)
    for _ in range(4):
        assert {app: [w["pid"] for w in rows] for app, rows in desktop.list_windows(ROOT).items()} == {"links": [10]}
    assert [p.reads for p in table] == [1, 0] + [1] * 30 + [0]      # nor the helpers of a browser, ever

    late = _Process(200, "msedge.exe", ["msedge.exe", f"--user-data-dir={ROOT}{SEP}kafka"])
    table.append(late)
    window.alive = renderer.alive = False
    assert list(desktop.list_windows(ROOT)) == ["kafka"]


def test_a_window_whose_process_id_was_used_before_is_seen(monkeypatch):
    table = [_Process(10, "chrome.exe", ["chrome.exe"])]
    _machine(monkeypatch, table)
    assert desktop.list_windows(ROOT) == {}
    table[:] = [_Process(10, "msedge.exe", ["msedge.exe", f"--user-data-dir={ROOT}{SEP}links"])]
    desktop._forget_window_owner(10)
    assert list(desktop.list_windows(ROOT)) == ["links"]


def test_one_table_of_parents_counts_the_children_of_every_app(monkeypatch):
    table = [_Process(1, "a"), _Process(2, "b", parent=1), _Process(3, "c", parent=2), _Process(4, "d", parent=9)]
    ps, tables = _machine(monkeypatch, table)
    assert [procs._count_descendants(ps, p) for p in table] == [2, 1, 0, 0]
    assert len(tables) == 1


def test_one_snapshot_names_every_process_and_its_parent():
    rows = procs.process_rows()
    if os.name != "nt":
        assert rows is None
        return
    me = procs._psutil().Process(os.getpid())
    assert rows[me.pid] == (me.ppid(), me.name()) and len(rows) > 20


def test_the_real_count_of_this_process_matches_psutil():
    ps = procs._psutil()
    me = ps.Process(os.getpid())
    assert procs._count_descendants(ps, me) >= 0
    assert procs.parent_pid(me) == me.ppid()


def test_concurrent_readers_of_today_share_one_question_to_the_incident_app(monkeypatch):
    facet = TodayFacet.__new__(TodayFacet)
    facet.clock = time.time
    asked = []

    def read():
        asked.append(1)
        time.sleep(0.05)
        return [{"incident_id": "1"}]

    monkeypatch.setattr(facet, "_cassandra_read", read, raising=False)
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(facet._cassandra_open())) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(asked) == 1 and answers == [[{"incident_id": "1"}]] * 8
