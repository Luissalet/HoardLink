"""Focal placement fault injection. No live SSH, systemd, Git or Hub."""
import builtins
import io
import json
import os
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoard_link.hub import placement as mod
from hoard_link.hub import placement_remote as remote


NODE = {"name": "qa", "ssh": "qa.invalid"}


def placement_at(tmp_path, monkeypatch, location):
    hub = SimpleNamespace(
        config=SimpleNamespace(data_dir=tmp_path / "hub"),
        invalidate_snapshot=lambda: None,
        emit=lambda *_args: None,
    )
    placement = mod.Placement(hub)
    placement._update(location=location, node=NODE)
    dirs = {app: tmp_path / app for app in mod.APPS}
    monkeypatch.setattr(placement, "local_dirs", lambda: dirs)
    monkeypatch.setattr(placement, "_upload_helper", lambda: None)
    monkeypatch.setattr(placement, "_pairs", lambda _dirs: [])
    monkeypatch.setattr(placement, "_mail", lambda *_args, **_kw: None)
    monkeypatch.setattr(placement.link, "poke", lambda: None)
    return placement


def switch_and_wait(placement, destination):
    assert placement.switch(destination)["started"]
    placement._thread.join(timeout=5)
    assert not placement._thread.is_alive()
    return placement.state()


def test_refresh_preserves_active_tree_on_archive_failure(tmp_path, monkeypatch):
    placement = placement_at(tmp_path, monkeypatch, "sparks")
    spark_code = tmp_path / "active.py"
    spark_code.write_bytes(b"old running release")
    deployed = {"hermes": "old|"}
    head = "new"

    def git(args, **_kwargs):
        if args[1] == "rev-parse":
            return subprocess.CompletedProcess(args, 0, stdout=head)
        return subprocess.CompletedProcess(args, 1, stderr=b"object read error")

    def start_stream(command):
        if "-exec rm -rf" in command:
            spark_code.unlink(missing_ok=True)
        return SimpleNamespace(kill=lambda: None)

    monkeypatch.setattr(mod, "run_hidden", git)
    monkeypatch.setattr(placement, "_stream", start_stream)
    monkeypatch.setattr(placement, "_remote", lambda _args: {"revision": "old|"})
    with pytest.raises(mod.PlacementError, match="git archive"):
        placement._deploy_code("hermes", tmp_path, deployed)
    assert deployed == {"hermes": "old|"}
    head = "old"
    placement._deploy_code("hermes", tmp_path, deployed)
    assert spark_code.is_file(), "old stamp and directory survived, so retry skipped a missing active file"


def test_return_checks_actual_remote_stop_before_copying(tmp_path, monkeypatch, capsys):
    placement = placement_at(tmp_path, monkeypatch, "sparks")
    active = {"spark": True, "pc": False}
    copied_while_spark_running = []

    def systemctl(args, **_kwargs):
        status = {"is-enabled": "enabled", "is-active": "active"}
        failed = args[2] == "stop"
        return subprocess.CompletedProcess(args, int(failed), stdout=status.get(args[2], ""),
                                           stderr="stop failed" if failed else "")

    def call_remote(args):
        rc = remote.main(["placement_remote.py", *args.split()])
        payload = json.loads(capsys.readouterr().out)
        if rc:
            raise mod.PlacementError(payload["error"])
        return payload

    empty_copy_receipt = {"copied": 0, "bytes": 0, "removed": 0}

    def pull(*_args):
        copied_while_spark_running.append(active["spark"])
        return empty_copy_receipt

    monkeypatch.setattr(remote, "run_hidden", systemctl)
    monkeypatch.setattr(placement, "_remote", call_remote)
    monkeypatch.setattr(placement, "_pairs", lambda _dirs: [("hermes", tmp_path, "qa", [])])
    monkeypatch.setattr(placement, "_pull_dir", pull)
    monkeypatch.setattr(placement, "_start_local", lambda: active.update(pc=True))
    end = switch_and_wait(placement, "pc")
    assert (end["location"], end["job"]["ok"], copied_while_spark_running, active["pc"]) == (
        "sparks", False, [], False
    ), "failed systemctl stop was ignored and the active Spark was copied to an active PC"
    assert "stop failed" in end["job"]["error"]


def test_spark_link_loss_requires_confirmed_stop_before_pc_restart(tmp_path, monkeypatch):
    placement = placement_at(tmp_path, monkeypatch, "pc")
    active = {"spark": False, "pc": True}
    rollback_actions = []
    for name in ("_check_node", "_ensure_node", "_ensure_node_runtime", "_deploy_code", "_ensure_runtime",
                 "_stop_local_whatsapp", "_remote_patch", "_upload_mail_helper"):
        monkeypatch.setattr(placement, name, lambda *_args: None)

    def call_remote(args):
        action = args.split()[1]
        if action == "restart":
            active.update(spark=True)
        if action in ("stop", "disable"):
            rollback_actions.append(action)
            raise mod.PlacementError("connection reset")
        return {"rc": "0", "error": ""}

    def lost_health():
        raise mod.PlacementError("connection reset after restart")

    monkeypatch.setattr(placement, "_stop_local", lambda: active.update(pc=False))
    monkeypatch.setattr(placement, "_start_local", lambda: active.update(pc=True))
    monkeypatch.setattr(placement, "_spark_mail_policy", lambda: {})
    monkeypatch.setattr(placement, "_remote", call_remote)
    monkeypatch.setattr(placement, "_wait_remote_health", lost_health)
    end = switch_and_wait(placement, "sparks")
    assert end["job"]["ok"] is False
    assert active == {"spark": True, "pc": False}
    assert sorted(rollback_actions) == ["disable", "stop"]
    assert end["location"] == "sparks"
    assert placement.local_block("faustus")
    assert (tmp_path / "faustus/data/runtime/placement.json").is_file()


def test_return_reports_failed_local_starts(tmp_path, monkeypatch):
    placement = placement_at(tmp_path, monkeypatch, "sparks")
    replies = {"ok": False, "error": "did not start"}
    actions = []
    notices = []

    def call_remote(args):
        action = args.split()[1]
        if action == "snapshot":
            return {app: {"enabled": "enabled", "active": "active"} for app in mod.APPS}
        actions.append(action)
        return {"rc": "0", "error": ""}

    monkeypatch.setattr(placement, "_remote", call_remote)
    monkeypatch.setattr(placement, "_mail", lambda *args, **kwargs: notices.append(args))
    placement.hub.faustus_start = lambda: replies
    placement.hub.start = lambda _app, **_kwargs: replies
    end = switch_and_wait(placement, "pc")
    assert end["location"] == "pc" and end["job"]["ok"] is False
    assert all(f"{app}: did not start" in end["job"]["error"] for app in mod.APPS)
    assert notices == []

    replies = {"ok": True}
    end = switch_and_wait(placement, "pc")
    assert end["location"] == "pc" and end["job"]["ok"] is True
    assert actions == ["stop", "disable"]
    assert len(notices) == 1


class StreamBuffer(io.BytesIO):
    def close(self):
        pass


class PushStream:
    def __init__(self, target, deleted):
        self.body = self.stdin = StreamBuffer()
        self.target = target
        self.deleted = deleted
        self.returncode = 0

    def communicate(self, **_kwargs):
        self.body.seek(0)
        receipt = remote.apply_from(str(self.target), self.body, self.deleted)
        return json.dumps(receipt).encode(), b""

    def kill(self):
        self.returncode = 1

    def wait(self):
        return self.returncode


def simulate_push(placement, target, monkeypatch):
    metadata = {}
    monkeypatch.setattr(placement, "_put_text", lambda path, text: metadata.update({Path(path).name: json.loads(text)}))
    monkeypatch.setattr(placement, "_remote", lambda _args: remote.manifest(str(target), []))
    monkeypatch.setattr(placement, "_stream", lambda _cmd: PushStream(target, metadata["deleted.json"]))


def test_push_reports_unreadable_source_file_as_copied(tmp_path, monkeypatch):
    placement = placement_at(tmp_path, monkeypatch, "pc")
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    subject = source / "state.bin"
    subject.write_bytes(b"new")
    (target / subject.name).write_bytes(b"old data")
    (source / "readable.txt").write_bytes(b"second file")
    def locked_open(path, *args, **kwargs):
        if Path(path) == subject:
            raise PermissionError("test fixture simulates a sharing violation")
        return builtins.open(path, *args, **kwargs)

    simulate_push(placement, target, monkeypatch)
    with monkeypatch.context() as blocked:
        blocked.setattr(remote, "open", locked_open, raising=False)
        with pytest.raises(mod.PlacementError, match="sharing violation"):
            placement._push_dir(source, str(target), [])
    assert placement._push_dir(source, str(target), [])["copied"] >= 1
    assert (target / subject.name).read_bytes() == b"new"


@pytest.mark.parametrize("mtime_difference", [0, 1_000_000_000])
def test_push_copies_same_size_sqlite_update_within_two_seconds(tmp_path, monkeypatch, mtime_difference):
    placement = placement_at(tmp_path, monkeypatch, "pc")
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    db = source / "state.sqlite"
    with sqlite3.connect(db) as con:
        con.execute("create table state (value text)")
        con.execute("insert into state values ('old')")
    con.close()
    copy = target / db.name
    copy.write_bytes(db.read_bytes())
    with sqlite3.connect(db) as con:
        con.execute("update state set value = 'new'")
    con.close()
    time_before = 1_700_000_000_000_000_000
    os.utime(copy, ns=(time_before, time_before))
    os.utime(db, ns=(time_before + mtime_difference,) * 2)
    assert db.stat().st_size == copy.stat().st_size
    assert db.read_bytes() != copy.read_bytes()
    simulate_push(placement, target, monkeypatch)
    receipt = placement._push_dir(source, str(target), [])
    with sqlite3.connect(copy) as con:
        value = con.execute("select value from state").fetchone()[0]
    con.close()
    assert value == "new" and receipt["copied"] == 1
    assert placement._push_dir(source, str(target), [])["copied"] == 0


def test_return_restores_spark_after_local_patch_failure(tmp_path, monkeypatch):
    placement = placement_at(tmp_path, monkeypatch, "sparks")
    settings = tmp_path / "prometheus" / "data" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"recipes_dir": "spark-recipes"}', encoding="utf-8")
    placement._update(saved_paths={"prometheus": {"recipes_dir": "pc-recipes"}})
    simulation = {"running": True, "enabled": True}
    real_replace = os.replace

    def call_remote(args):
        action = args.split()[1]
        if action == "snapshot":
            return {app: {"enabled": "enabled" if simulation["enabled"] else "disabled",
                          "active": "active" if simulation["running"] else "inactive"} for app in mod.APPS}
        if action in ("stop", "start"):
            simulation["running"] = action == "start"
        if action in ("disable", "enable"):
            simulation["enabled"] = action == "enable"
        return {"rc": "0", "error": ""}

    def locked_settings(source, destination):
        if Path(destination) == settings:
            raise PermissionError("test fixture simulates a locked settings file")
        return real_replace(source, destination)

    monkeypatch.setattr(placement, "_remote", call_remote)
    monkeypatch.setattr(os, "replace", locked_settings)
    end = switch_and_wait(placement, "pc")
    assert end["location"] == "sparks" and not end["job"]["ok"]
    assert "locked settings file" in end["job"]["error"]
    assert simulation == {"running": True, "enabled": True}, (
        f"failed return still recorded as Spark, with source state {simulation}"
    )


@pytest.mark.parametrize("direction", ["push", "pull"])
def test_locked_destination_rejects_incomplete_copy_then_retries(tmp_path, monkeypatch, direction):
    placement = placement_at(tmp_path, monkeypatch, "pc")
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    target.mkdir()
    for name in ("extra-one.txt", "extra-two.txt"):
        (source / name).write_text("control")
    (source / "state.bin").write_bytes(b"new")
    locked = target / "state.bin"
    locked.write_bytes(b"old data")
    real_replace = os.replace

    def lock_state(src, dest):
        if Path(dest) == locked:
            raise PermissionError("locked destination")
        return real_replace(src, dest)

    if direction == "push":
        simulate_push(placement, target, monkeypatch)

        def copy():
            return placement._push_dir(source, str(target), [])
    else:
        def prep_tar(_args, **_kwargs):
            payload = io.BytesIO()
            remote.pack_to(str(source), requested, payload)
            payload.seek(0)
            return SimpleNamespace(stdout=payload, returncode=0, communicate=lambda **_kw: (b"", b""))

        requested = []

        def record_files(path, text):
            if path.endswith("/files.json"):
                requested[:] = json.loads(text)

        monkeypatch.setattr(placement, "_remote", lambda _args: remote.manifest(str(source), []))
        monkeypatch.setattr(placement, "_put_text", record_files)
        monkeypatch.setattr(mod, "popen_hidden", prep_tar)

        def copy():
            return placement._pull_dir("state", target, str(source), [], tmp_path / "trash")

    with monkeypatch.context() as blocked:
        blocked.setattr(os, "replace", lock_state)
        with pytest.raises(mod.PlacementError, match=r"incomplete transfer .*state\.bin"):
            copy()
    assert locked.read_bytes() == b"old data"
    assert copy()["copied"] == 1
    assert locked.read_bytes() == b"new"


@pytest.mark.parametrize("fail", [False, True])
def test_install_code_preserves_runtime_and_rolls_back_failed_promotion(tmp_path, monkeypatch, fail):
    active, stage = tmp_path / "active", tmp_path / "stage"
    incoming = stage / "next"
    for folder in (active / "data", active / "venv", incoming / "data", incoming / "venv"):
        folder.mkdir(parents=True)
        (folder / "keep").write_text("active" if active in folder.parents else "staged")
    (active / "common.py").write_text("old common")
    (incoming / "common.py").write_text("new common")
    (active / "old.py").write_text("old")
    (incoming / "z-new.py").write_text("new")
    (active / remote.CODE_REVISION).write_text("old|")
    (incoming / remote.CODE_REVISION).write_text("new|")
    real_replace = os.replace

    def refuse_new_code(source, destination):
        if Path(source) == incoming / "z-new.py":
            raise PermissionError("publication denied")
        return real_replace(source, destination)

    if fail:
        monkeypatch.setattr(os, "replace", refuse_new_code)
        with pytest.raises(PermissionError, match="publication denied"):
            remote.install_code(str(active), str(stage))
        assert (active / "old.py").read_text() == "old"
        assert not (active / "z-new.py").exists()
        assert (active / "common.py").read_text() == "old common"
        assert (active / remote.CODE_REVISION).read_text() == "old|"
    else:
        remote.install_code(str(active), str(stage))
        assert not (active / "old.py").exists()
        assert (active / "z-new.py").read_text() == "new"
        assert (active / "common.py").read_text() == "new common"
        assert (active / remote.CODE_REVISION).read_text() == "new|"
    assert (active / "data/keep").read_text() == "active"
    assert (active / "venv/keep").read_text() == "active"
    assert not stage.exists()


def test_refresh_preserves_active_tree_when_archive_upload_drops(tmp_path, monkeypatch):
    placement = placement_at(tmp_path, monkeypatch, "sparks")
    deployed = {"hermes": "old|"}
    active = tmp_path / "active"
    active.mkdir()
    (active / "old.py").write_text("old")
    issued = []

    def git(args, **_kwargs):
        data = {"stdout": "new"} if args[1] == "rev-parse" else {"stdout": b"synthetic archive"}
        return subprocess.CompletedProcess(args, 0, **data)

    def transfer(command):
        assert f"{mod.STACK}/hermes" not in command
        issued.append(command)
        return SimpleNamespace(communicate=lambda *_a, **_kw: (b"", b"connection reset"), returncode=255)

    def no_promotion(args):
        assert args.startswith("reconcile-code "), "incomplete code archive was promoted"
        return {"revision": "old|"}

    monkeypatch.setattr(mod, "run_hidden", git)
    monkeypatch.setattr(placement, "_stream", transfer)
    monkeypatch.setattr(placement, "_ssh_step", lambda command, **kwargs: issued.append(command))
    monkeypatch.setattr(placement, "_remote", no_promotion)
    with pytest.raises(mod.PlacementError, match="connection reset"):
        placement._deploy_code("hermes", tmp_path, deployed)
    assert (active / "old.py").read_text() == "old"
    assert deployed == {"hermes": "old|"}
    assert len(issued) == 2 and issued[1].startswith(f"rm -rf {mod.STACK}/.hermes-code-")
