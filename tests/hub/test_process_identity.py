import json
from collections import deque
from types import SimpleNamespace

import pytest

from hoard_link import launch, proc
from hoard_link.hub import placement


def ticks(seconds):
    return (11_644_473_600 + seconds) * 10_000_000


class WindowsProcesses:
    """Process handles are distinct from their PIDs, which the test can reuse."""

    def __init__(self):
        self.by_pid = {}
        self.snapshots = deque()
        self.snapshots_taken = 0
        self.closed = []
        self.signals = []
        self.graceful = lambda: None

    def add(self, pid, seconds, *, alive=True):
        handle = SimpleNamespace(pid=pid, created=ticks(seconds), alive=alive)
        self.by_pid[pid] = handle
        return handle

    def open(self, pid):
        try:
            return self.by_pid[pid]
        except KeyError:
            raise ProcessLookupError(pid) from None

    def pid(self, handle):
        return handle.pid

    def close(self, handle):
        self.closed.append(handle)

    def alive(self, handle):
        return handle.alive

    def created(self, handle):
        return handle.created

    def parents(self):
        self.snapshots_taken += 1
        if len(self.snapshots) > 1:
            return self.snapshots.popleft()
        return self.snapshots[0]

    def terminate(self, handle):
        self.signals.append(("force", handle))
        handle.alive = False

    def run(self, command, **kwargs):
        self.signals.append(("polite", command))
        self.graceful()


@pytest.fixture
def windows(monkeypatch):
    processes = WindowsProcesses()
    monkeypatch.setattr(proc, "IS_WIN", True)
    monkeypatch.setattr(proc, "_WindowsProcesses", lambda: processes)
    monkeypatch.setattr(proc, "run_hidden", processes.run)
    now = iter(range(100))
    monkeypatch.setattr(proc, "time", SimpleNamespace(monotonic=lambda: next(now), sleep=lambda _: None))
    return processes


@pytest.mark.parametrize("raw_ticks, recorded", [
    (ticks(20) + 1, 20.0),
    (ticks(20) + 1, 20.0000001),
    (134_406_396_289_472_495, 1_796_166_028.9472504),
    (134_406_396_289_472_495, 1_796_166_028.9472497),
])
def test_native_and_psutil_timestamp_encodings_verify_the_same_handle(windows, raw_ticks, recorded):
    root = windows.add(100, 20)
    root.created = raw_ticks
    windows.snapshots.append({})

    assert proc.kill_tree(100, created_at=recorded, grace_s=0)
    assert windows.signals == [("force", root)]


def test_recycled_root_pid_is_already_gone_without_touching_its_new_family(windows):
    root = windows.add(100, 25)
    child = windows.add(101, 30)
    windows.snapshots.append({101: 100})

    assert proc.kill_tree(100, created_at=20, grace_s=0)
    assert windows.snapshots_taken == 0
    assert windows.signals == []
    assert windows.closed == [root]
    assert root.alive and child.alive


def test_dead_root_does_not_authorize_discovered_orphans(windows):
    root = windows.add(100, 20, alive=False)
    orphan = windows.add(101, 21)
    windows.snapshots.append({101: 100})

    assert proc.kill_tree(100, created_at=20)
    assert windows.snapshots_taken == 0
    assert windows.signals == []
    assert windows.closed == [root]
    assert orphan.alive


def test_dead_popen_does_not_reopen_the_pid(windows):
    current = windows.add(100, 25)
    popen = SimpleNamespace(pid=100, poll=lambda: 0)

    assert proc.kill_tree(popen)
    assert windows.closed == []
    assert windows.signals == []
    assert current.alive


def test_popen_root_is_terminated_through_its_original_handle(windows):
    root = windows.add(100, 25)
    child = windows.add(101, 30)
    windows.snapshots.append({101: 100})
    popen = SimpleNamespace(pid=100, _handle=root, poll=lambda: None if root.alive else 1)

    assert proc.kill_tree(popen, grace_s=0)
    assert windows.signals == [("force", child), ("force", root)]
    assert windows.closed == [child]


def test_popen_pid_must_match_its_handle(windows):
    root = windows.add(100, 25)
    replacement = windows.add(101, 30)
    popen = SimpleNamespace(pid=101, _handle=root, poll=lambda: None)

    assert not proc.kill_tree(popen, grace_s=0)
    assert windows.signals == []
    assert root.alive and replacement.alive


def test_live_pid_without_identity_is_not_stopped(windows):
    root = windows.add(100, 20)
    windows.snapshots.append({})

    assert not proc.kill_tree(100, grace_s=0)
    assert windows.snapshots_taken == 0
    assert windows.signals == []
    assert root.alive


def test_only_strictly_younger_links_to_verified_parents_are_stopped(windows):
    root = windows.add(100, 20)
    older = windows.add(101, 19)
    older_branch = windows.add(102, 24)
    equal = windows.add(103, 20)
    child = windows.add(104, 22)
    grandchild = windows.add(105, 23)
    stale_grandchild = windows.add(106, 21)
    windows.snapshots.append({101: 100, 102: 101, 103: 100, 104: 100, 105: 104, 106: 104})

    assert proc.kill_tree(100, created_at=20, grace_s=0)
    assert windows.signals == [("force", grandchild), ("force", child), ("force", root)]
    assert all(process.alive for process in (older, older_branch, equal, stale_grandchild))


def test_child_recycled_between_snapshot_and_open_has_its_parent_rechecked(windows):
    root = windows.add(100, 20)
    replacement = windows.add(101, 30)
    windows.snapshots.extend(({101: 100}, {101: 999}))

    assert proc.kill_tree(100, created_at=20, grace_s=0)
    assert windows.signals == [("force", root)]
    assert replacement.alive


def test_escalation_keeps_original_handles_after_root_exits(windows):
    root = windows.add(100, 20)
    gone = windows.add(101, 21)
    survivor = windows.add(102, 22)
    windows.snapshots.append({101: 100, 102: 100})

    def graceful():
        root.alive = gone.alive = False
        windows.add(101, 28)

    windows.graceful = graceful

    assert proc.kill_tree(100, created_at=20, grace_s=1)
    assert windows.signals == [
        ("polite", ["taskkill", "/PID", "102", "/PID", "101", "/PID", "100"]),
        ("force", survivor),
    ]
    assert windows.by_pid[101].alive
    assert windows.closed == [survivor, gone, root]


def test_child_born_during_grace(windows):
    root = windows.add(100, 20)
    windows.snapshots.append({})
    children = []

    def graceful():
        children.append(windows.add(101, 21))
        windows.snapshots.clear()
        windows.snapshots.append({101: 100})

    windows.graceful = graceful

    assert proc.kill_tree(100, created_at=20, grace_s=1)
    assert windows.signals == [
        ("polite", ["taskkill", "/PID", "100"]),
        ("force", children[0]),
        ("force", root),
    ]


def test_launcher_passes_recorded_time_to_shared_stop(monkeypatch):
    calls = []

    def stop(pid, **kwargs):
        calls.append((pid, kwargs))
        return True

    monkeypatch.setattr(proc, "kill_tree", stop)

    assert launch._kill_tree(100, created_at=20.25)
    assert calls == [(100, {"created_at": 20.25, "grace_s": 6.0})]



@pytest.fixture
def local_bridge(tmp_path, monkeypatch):
    record = tmp_path / "data" / "whatsapp" / "bridge.json"
    record.parent.mkdir(parents=True)
    facet = object.__new__(placement.Placement)
    facet._log = lambda _: None
    monkeypatch.setattr(placement, "os", SimpleNamespace(name="nt"))

    def write_record(**identity):
        record.write_text(json.dumps(identity), encoding="utf-8")
        return facet, tmp_path

    return write_record


def test_placement_uses_bridge_spawned_at_instead_of_wall_clock(windows, local_bridge):
    root = windows.add(100, 20)
    child = windows.add(101, 22)
    windows.snapshots.append({101: 100})
    facet, folder = local_bridge(pid=100, spawned_at=20, started_at=21)

    facet._stop_local_whatsapp(folder)

    assert windows.signals == [("force", child), ("force", root)]


def test_placement_keeps_legacy_live_bridge_in_place_without_stopping_it(windows, local_bridge):
    root = windows.add(100, 20)
    facet, folder = local_bridge(pid=100, started_at=20)

    with pytest.raises(placement.PlacementError, match="identidad|verificar"):
        facet._stop_local_whatsapp(folder)

    assert windows.snapshots_taken == 0
    assert windows.signals == []
    assert root.alive


def test_placement_ignores_recycled_bridge_pid(windows, local_bridge):
    replacement = windows.add(100, 21)
    facet, folder = local_bridge(pid=100, spawned_at=20)

    facet._stop_local_whatsapp(folder)

    assert windows.signals == []
    assert replacement.alive
