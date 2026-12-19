"""Snapshot summaries come from a persisted index, so a manifest is parsed once per version."""
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from hoard_link.hub import backup
from hoard_link.hub.backup import BackupStore


def _manifest(path, sid, files):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"id": sid, "ts": 1.0, "apps": {"writer": {}}, "totals": {"files": files, "bytes": 10}}, fh)


def test_list_snapshots_parses_each_manifest_once(tmp_path, monkeypatch):
    store = BackupStore(str(tmp_path))
    os.makedirs(store.snapshots_dir)
    _manifest(os.path.join(store.snapshots_dir, "a.json"), "a", 1)
    assert [s["id"] for s in store.list_snapshots()] == ["a"]
    assert os.path.isfile(os.path.join(str(tmp_path), "snapshot-index.json"))

    calls = []
    real = backup.json.load
    monkeypatch.setattr(backup.json, "load", lambda fh: calls.append(1) or real(fh))
    fresh = BackupStore(str(tmp_path))  # a restarted hub reads the index from disk
    assert fresh.list_snapshots()[0]["files"] == 1
    assert len(calls) == 1  # the index itself, not the manifest

    _manifest(os.path.join(store.snapshots_dir, "b.json"), "b", 2)
    assert [s["id"] for s in fresh.list_snapshots()] == ["a", "b"]
    os.remove(os.path.join(store.snapshots_dir, "a.json"))
    assert [s["id"] for s in fresh.list_snapshots()] == ["b"]


def test_changed_manifest_is_reread(tmp_path):
    store = BackupStore(str(tmp_path))
    os.makedirs(store.snapshots_dir)
    path = os.path.join(store.snapshots_dir, "a.json")
    _manifest(path, "a", 1)
    assert store.list_snapshots()[0]["files"] == 1
    _manifest(path, "a", 22)
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert store.list_snapshots()[0]["files"] == 22


def test_store_totals_survive_restart_and_recount_after_change(tmp_path):
    store = BackupStore(str(tmp_path), background=False)
    os.makedirs(os.path.join(store.objects_dir, "ab"))
    with open(os.path.join(store.objects_dir, "ab", "abc"), "wb") as fh:
        fh.write(b"12345")
    assert store._store_totals() == (5, 1)
    with open(os.path.join(store.objects_dir, "ab", "abd"), "wb") as fh:
        fh.write(b"123")
    assert store._store_totals() == (5, 1)  # fresh figures are reused, not recounted on every read
    again = BackupStore(str(tmp_path), background=False)
    assert again._store_totals() == (5, 1)  # read back from the index after a restart
    again._store_cache = (0.0, *again._store_cache[1:])  # what a run or prune leaves behind
    assert again._store_totals() == (8, 2)


def test_sqlite_has_its_own_size_limit_and_an_omission_changes_the_result(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "ordinary.bin").write_bytes(bytes(2 << 20))
    with closing(sqlite3.connect(data / "large.sqlite")) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE sample (body)")
        db.execute("INSERT INTO sample VALUES (zeroblob(2097152))")
        db.commit()
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.execute("INSERT INTO sample VALUES (zeroblob(16))")
        db.commit()
        store = BackupStore(str(tmp_path / "backups"), max_file_mb=1)
        assert store.status()["max_sqlite_mb"] == 8192
        copied = store.snapshot({"sample": str(data)})
        assert copied["ok"] and copied["sqlite_omitted"] == 0
        manifest = store.load_snapshot(copied["snapshot"])
        files = manifest["apps"]["sample"]["files"]
        assert [(f["path"], f["kind"]) for f in files] == [("large.sqlite", "sqlite")]
        with closing(sqlite3.connect(store._object_path(files[0]["sha"]))) as restored:
            assert restored.execute("SELECT length(body) FROM sample ORDER BY rowid").fetchall() == [(2097152,), (16,)]
        limited = BackupStore(store.root, max_file_mb=1, max_sqlite_mb=1)
        omitted = limited.snapshot({"sample": str(data)})
        assert not omitted["ok"] and omitted["sqlite_omitted"] == 1
        assert limited.list_snapshots()[-1]["sqlite_omitted"] == 1
        assert limited.verify(omitted["snapshot"])["sqlite_omitted"] == 1


def test_exclusively_locked_sqlite_is_visible(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    store = BackupStore(str(tmp_path / "backups"))
    monkeypatch.setattr(backup, "SQLITE_BUSY_TIMEOUT_S", .01)
    with closing(sqlite3.connect(data / "sample.db")) as db:
        db.execute("CREATE TABLE sample (id)")
        db.commit()
        db.execute("BEGIN EXCLUSIVE")
        result = store.snapshot({"sample": str(data)})
    assert not result["ok"] and result["sqlite_omitted"] == 1
    skipped = store.load_snapshot(result["snapshot"])["apps"]["sample"]["skipped"]
    assert skipped == [{"path": "sample.db", "kind": "sqlite", "why": "locked by the app (in use)"}]


def test_full_snapshots_of_one_source_keep_the_requested_history(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    store = BackupStore(str(tmp_path / "backups"))
    ids = []
    for i in range(3):
        (source / "doc").write_text(str(i))
        ids.append(store.snapshot({"sample": str(source)}, full=True)["snapshot"])
    assert store.prune(keep=14)["kept"] == 3
    assert all(store.verify(sid)["ok"] for sid in ids)


def test_custom_sqlite_suffix_preserves_committed_wal_and_limits_restored_size(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    store = BackupStore(str(tmp_path / "backups"), max_sqlite_mb=1)
    with closing(sqlite3.connect(source / "session.data")) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("CREATE TABLE sample(body)")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.execute("INSERT INTO sample VALUES (42)")
        db.commit()
        sid = store.snapshot({"sample": str(source)}, full=True)["snapshot"]
        dest = tmp_path / "copy"
        assert store.restore(sid, "sample", dest=str(dest))["ok"]
        with closing(sqlite3.connect(dest / "session.data")) as restored:
            assert restored.execute("SELECT body FROM sample").fetchall() == [(42,)]
        db.execute("INSERT INTO sample VALUES (zeroblob(2097152))")
        db.commit()
        omitted = store.snapshot({"sample": str(source)}, full=True)
        assert not omitted["ok"] and omitted["sqlite_omitted"] == 1


def test_prune_keeps_complete_snapshots_and_latest_per_app(tmp_path):
    sources = {}
    for app in ("hub", "a", "b"):
        folder = tmp_path / app
        folder.mkdir()
        sources[app] = str(folder)
    clock = 1_800_000_000.0
    store = BackupStore(str(tmp_path / "backups"), now=lambda: clock)
    full = []
    for i in range(3):
        (tmp_path / "hub" / "state.json").write_text(str(i), encoding="utf-8")
        full.append(store.snapshot(sources, label="nightly", full=True)["snapshot"])
        clock += 1
    expected = set(full[-2:])
    for app in ("a", "b"):
        for i in range(10):
            (tmp_path / app / "state.json").write_text(str(i), encoding="utf-8")
            scoped = store.snapshot({app: sources[app]}, label="nightly")
        expected.add(scoped["snapshot"])
    result = store.prune(keep=2)
    assert result["ok"] and result["kept"] == 4 and len(result["dropped_snapshots"]) == 19
    summaries = store.list_snapshots()
    assert {s["id"] for s in summaries} == expected
    assert {s["id"] for s in summaries if store.is_full(s)} == set(full[-2:])
    assert all(store.verify(sid)["ok"] for sid in expected)


def test_prune_keeps_ambiguous_history_and_stops_before_touching_an_unreadable_manifest(tmp_path):
    store = BackupStore(str(tmp_path / "backups"))
    sid = store.snapshot({})["snapshot"]
    folder = Path(store.snapshots_dir)
    history = folder / "history.json"
    history.write_text('{"apps": {"hub": {}, "a": {}}}', encoding="utf-8")
    broken = folder / "broken.json"
    broken.write_text("{", encoding="utf-8")
    assert not store.prune(keep=1)["ok"]
    assert (folder / f"{sid}.json").exists()
    for invalid in ("{}", '{"apps":null}', '{"apps":{"hub":{"files":[{"sha":"bad"}]}}}'):
        broken.write_text(invalid, encoding="utf-8")
        assert not store.prune(keep=1)["ok"]
        assert broken.exists() and (folder / f"{sid}.json").exists()
    broken.unlink()
    assert store.prune(keep=1)["ok"] and history.exists()


def test_legacy_full_history_is_recognised_by_inventory_and_displays_omitted_databases(tmp_path):
    store = BackupStore(str(tmp_path), full_sources=lambda: {"hub", "a", "b"})
    folder = Path(store.snapshots_dir)
    folder.mkdir()
    for i, apps in enumerate((
        {"hub": {}, "a": {}, "b": {"skipped": [{"path": "old.db", "why": "> 512 MB"}]}},
        {"hub": {}, "a": {}, "b": {}},
        {"hub": {}, "a": {}, "b": {}},
        {"a": {}},
        {"hub": {}, "a": {}},
    )):
        (folder / f"{i}.json").write_text(json.dumps({"ts": i, "apps": apps, "totals": {}}), encoding="utf-8")
    assert store.list_snapshots()[0]["sqlite_omitted"] == 1
    assert not store.load_snapshot("0")["ok"]
    result = store.prune(keep=1)
    assert result["ok"] and result["dropped_snapshots"] == ["0", "1", "3"]
    assert [s["id"] for s in store.list_snapshots()] == ["2", "4"]


def test_full_attempt_with_missing_sources_cannot_displace_a_complete_backup(tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    store = BackupStore(str(tmp_path / "backups"), now=lambda: 1_800_000_000)
    sources = {"a": str(a), "b": str(b)}
    full = store.snapshot(sources, full=True)["snapshot"]
    b.rmdir()
    for _ in range(3):
        incomplete = store.snapshot(sources, full=True)["snapshot"]
    assert store.prune(keep=1)["kept"] == 2
    assert [s["id"] for s in store.list_snapshots()] == [full, incomplete]


def test_prune_does_not_remove_objects_when_snapshot_directory_is_missing(tmp_path):
    store = BackupStore(str(tmp_path))
    folder = Path(store.objects_dir) / "ab"
    folder.mkdir(parents=True)
    instance = folder / "abc"
    instance.write_text("data", encoding="utf-8")
    assert not store.prune()["ok"]
    assert instance.is_file()


def test_nested_apps_are_walked_once_and_remain_individually_restorable(tmp_path, monkeypatch):
    host = tmp_path / "host"
    child = host / "modules" / "child" / "data"
    for rel in ("profile.json", ".venv/libs/code.py", "runtime/site-packages/code.py", "package.whl",
                "models/model.gguf", "models--download/blobs/weights", "models/original.obj"):
        target = child / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rel, encoding="utf-8")
    visited = []
    walk = os.walk

    def track(*args, **kwargs):
        for root, dirs, names in walk(*args, **kwargs):
            visited.append(Path(root))
            yield root, dirs, names

    monkeypatch.setattr(backup.os, "walk", track)
    store = BackupStore(str(tmp_path / "backups"))
    res = store.snapshot({"host": str(host), "child": str(child)}, full=True)
    assert res["ok"] and res["totals"]["files"] == 2 and visited.count(child) == 1
    assert child / ".venv" not in visited and child / "models--download" not in visited
    for app in ("host", "child"):
        out = tmp_path / ("restore-" + app)
        assert store.restore(res["snapshot"], app, dest=str(out))["ok"]
        restored = out / (child.relative_to(host) if app == "host" else Path("."))
        assert (restored / "profile.json").is_file() and (restored / "models" / "original.obj").is_file()
        assert sorted(p.name for p in restored.rglob("*") if p.is_file()) == ["original.obj", "profile.json"]
