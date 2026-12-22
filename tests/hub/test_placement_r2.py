"""Placement recovery after interruptions, using synthetic data and transport doubles."""

import io
import json
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoard_link.hub import placement as mod
from hoard_link.hub import placement_remote as remote


@pytest.fixture
def placement(tmp_path, monkeypatch):
    def no_external(*_args, **_kwargs):
        pytest.fail("unexpected external process")

    hub = SimpleNamespace(config=SimpleNamespace(data_dir=tmp_path / "hub"),
                          invalidate_snapshot=lambda: None, emit=lambda *_args: None)
    place = mod.Placement(hub, runner=no_external)
    place._update(location="pc", node={"name": "QA", "ssh": "qa.invalid"})
    for method in ("_upload_helper", "_check_relay", "_mail"):
        monkeypatch.setattr(place, method, lambda *_args, **_kwargs: None)
    monkeypatch.setattr(place.link, "poke", lambda: None)
    monkeypatch.setattr(mod, "popen_hidden", no_external)
    monkeypatch.setattr(remote, "run_hidden", no_external)
    monkeypatch.setattr(place, "local_dirs", lambda: {app: tmp_path / app for app in mod.APPS})
    monkeypatch.setattr(place, "_pairs", lambda _dirs: [])
    return place


def test_failed_remote_health_keeps_new_data_authoritative_until_return(placement, monkeypatch):
    pc, spark, starts = ["before"], ["before"], []

    def step(command):
        action = command.split()[1]
        if action == "restart":
            spark.append("remote write")
        if action == "snapshot":
            return {app: {"enabled": "disabled", "active": "inactive"} for app in mod.APPS}
        return {"rc": "0", "error": ""}

    def failed_health():
        raise mod.PlacementError("health check failed")

    for name in ("_check_node", "_ensure_node", "_ensure_node_runtime", "_deploy_code", "_ensure_runtime",
                 "_stop_local", "_stop_local_whatsapp", "_remote_patch", "_upload_mail_helper"):
        monkeypatch.setattr(placement, name, lambda *_args: None)
    monkeypatch.setattr(placement, "_read_local_paths", lambda _dirs: {})
    monkeypatch.setattr(placement, "_spark_mail_policy", lambda: {})
    monkeypatch.setattr(placement, "_remote", step)
    monkeypatch.setattr(placement, "_wait_remote_health", failed_health)
    monkeypatch.setattr(placement, "_start_local", lambda: starts.append(list(pc)))

    placement._run_switch("sparks")
    end = placement.state()
    assert end["location"] == "sparks"
    assert not end["job"]["ok"] and "copia" in end["job"]["error"]
    assert starts == [] and spark == ["before", "remote write"]
    assert placement.local_block("faustus")

    def pull(*_args):
        pc[:] = spark
        return {"copied": 1, "bytes": 1, "removed": 0}

    monkeypatch.setattr(placement, "_pairs", lambda _dirs: [("synthetic", Path("."), "remote", [])])
    monkeypatch.setattr(placement, "_pull_dir", pull)
    placement._run_switch("pc")
    assert placement.state()["location"] == "pc"
    assert placement.state()["job"]["ok"]
    assert starts == [["before", "remote write"]]


class MemoryStream(io.BytesIO):
    def close(self):
        pass


@pytest.mark.parametrize("direction", ["push", "pull"])
def test_wal_checkpoint_between_main_and_wal_never_gets_a_stale_receipt(placement, tmp_path, monkeypatch, direction):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    target.mkdir()
    db = source / "state.sqlite"
    metadata = {}
    checkpointed = []
    real_add = tarfile.TarFile.addfile

    def checkpoint_after_main(archive, member, fileobj=None):
        real_add(archive, member, fileobj)
        if member.name == db.name and not checkpointed:
            result = writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            assert result[0] == 0
            checkpointed.append(result)

    class Push:
        def __init__(self):
            self.body = self.stdin = MemoryStream()
            self.returncode = 0

        def communicate(self, **_kwargs):
            self.body.seek(0)
            receipt = remote.apply_from(str(target), self.body, metadata["deleted.json"])
            return json.dumps(receipt).encode(), b""

        def kill(self):
            self.returncode = 1

        def wait(self):
            return self.returncode

    def save_control(path, value):
        control = tmp_path / Path(path).name
        control.write_text(value, encoding="utf-8")
        metadata[control.name] = json.loads(value)

    def fake_pull_stream(_command, **_kwargs):
        payload = io.BytesIO()
        control = tmp_path / "files.json"
        saved = tmp_path / "incoming.tar"
        try:
            remote.main(["placement_remote.py", "pack", str(source), str(control), str(saved)])
        except OSError as err:
            stderr = str(err).encode()
            return SimpleNamespace(stdout=payload, returncode=1,
                                   communicate=lambda **_kw: (b"", stderr))
        return SimpleNamespace(stdout=io.BytesIO(saved.read_bytes()), returncode=0,
                               communicate=lambda **_kw: (b"", b""))

    with closing(sqlite3.connect(db)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE state (value TEXT)")
        writer.execute("INSERT INTO state VALUES ('old')")
        writer.commit()
        assert writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
        writer.execute("UPDATE state SET value='new'")
        writer.commit()
        assert db.with_name("state.sqlite-wal").stat().st_size > 0
        monkeypatch.setattr(tarfile.TarFile, "addfile", checkpoint_after_main)
        monkeypatch.setattr(placement, "_put_text", save_control)
        monkeypatch.setattr(placement, "_remote",
                            lambda _: remote.manifest(str(target if direction == "push" else source), []))
        monkeypatch.setattr(placement, "_stream", lambda *_args: Push())
        monkeypatch.setattr(mod, "popen_hidden", fake_pull_stream)

        def transfer():
            if direction == "push":
                return placement._push_dir(source, str(target), [])
            return placement._pull_dir("state", target, str(source), [], tmp_path / "trash")

        try:
            receipt = transfer()
        except mod.PlacementError as exc:
            assert "SQLite" in str(exc)
            receipt = transfer()
        assert len(checkpointed) == 1 and receipt["copied"] > 0
        with closing(sqlite3.connect(target / db.name)) as received:
            assert received.execute("SELECT value FROM state").fetchone()[0] == "new"
            assert received.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


@pytest.mark.parametrize("direction", ["push", "pull"])
def test_wal_commit_during_later_directory_blocks_placement_handoff(placement, tmp_path, monkeypatch, direction):
    source = {name: tmp_path / f"source-{name}" for name in ("first", "second")}
    target = {name: tmp_path / f"target-{name}" for name in source}
    for folder in (*source.values(), *target.values()):
        folder.mkdir()
    before, after = ("pc", "sparks") if direction == "push" else ("sparks", "pc")
    placement._update(location=before)
    local, remote_paths = (source, target) if direction == "push" else (target, source)
    pairs = [(name, local[name], name, [f"{name}.ignore"]) for name in source]
    monkeypatch.setattr(placement, "_pairs", lambda _dirs: pairs)
    for name in ("_check_node", "_ensure_node", "_ensure_node_runtime", "_deploy_code", "_ensure_runtime",
                 "_stop_local", "_stop_local_whatsapp", "_remote_patch", "_upload_mail_helper"):
        monkeypatch.setattr(placement, name, lambda *_args: None)
    monkeypatch.setattr(placement, "_read_local_paths", lambda _dirs: {})
    monkeypatch.setattr(placement, "_spark_mail_policy", lambda: {})
    monkeypatch.setattr(placement, "_wait_remote_health", lambda: dict.fromkeys(mod.APPS, True))
    monkeypatch.setattr(placement, "_tailnet_urls", lambda: {})
    starts, actions = [], []
    monkeypatch.setattr(placement, "_start_local", lambda: starts.append("pc"))
    controls = {}
    monkeypatch.setattr(placement, "_put_text", lambda path, value: controls.update({Path(path).name: json.loads(value)}))

    def stream(command):
        body = MemoryStream()

        def finish(**_kwargs):
            body.seek(0)
            result = remote.apply_from(str(target[command.split()[3]]), body, controls["deleted.json"])
            return json.dumps(result).encode(), b""

        return SimpleNamespace(stdin=body, returncode=0, communicate=finish)

    def pack(args, **_kwargs):
        payload = io.BytesIO()
        remote.pack_to(str(source[args[-1].split()[3]]), controls["files.json"], payload)
        payload.seek(0)
        return SimpleNamespace(stdout=payload, returncode=0, communicate=lambda **_kw: (b"", b""))

    monkeypatch.setattr(placement, "_stream", stream)
    monkeypatch.setattr(mod, "popen_hidden", pack)
    db = source["first"] / "state.sqlite"
    (source["second"] / "notes.txt").write_text("forces a second transfer")
    source_updated = False
    with closing(sqlite3.connect(db)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE state (value TEXT)")
        writer.execute("INSERT INTO state VALUES ('old')")
        writer.commit()
        assert writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
        for path in source["first"].iterdir():
            shutil.copy2(path, target["first"] / path.name)

        def step(command, **_kwargs):
            nonlocal source_updated
            operation, name, *_ = command.split()
            if operation == "svc":
                actions.append(name)
                if name == "snapshot":
                    return {app: {"enabled": "disabled", "active": "inactive"} for app in mod.APPS}
                return {"rc": "0", "error": ""}
            assert operation == "manifest", command
            assert controls["excludes.json"] == [f"{name}.ignore"]
            result = remote.manifest(str(remote_paths[name]), controls["excludes.json"])
            if name == "second" and not source_updated:
                writer.execute("UPDATE state SET value='new'")
                writer.commit()
                source_updated = True
            return result

        monkeypatch.setattr(placement, "_remote", step)
        placement._run_switch(after)
        state = placement.state()
        assert writer.execute("SELECT value FROM state").fetchone()[0] == "new"
        assert (target["second"] / "notes.txt").is_file()
        assert not state["job"]["ok"] and "SQLite" in state["job"]["error"]
        assert state["location"] == before
        assert "restart" not in actions
        assert starts == (["pc"] if before == "pc" else [])


@pytest.mark.parametrize("direction", ["push", "pull"])
@pytest.mark.parametrize("other_file", [False, True])
def test_wal_commit_after_equal_manifests_blocks_transfer_receipt(
    placement, tmp_path, monkeypatch, direction, other_file,
):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    target.mkdir()
    db = source / "state.sqlite"
    controls = {}
    committed = []
    real_manifest = remote.manifest

    def update_source():
        if not committed:
            writer.execute("UPDATE state SET value='new'")
            writer.commit()
            committed.append(True)

    def manifest(root, excludes):
        result = real_manifest(root, excludes)
        if Path(root) == target:
            update_source()
        return result

    def save_control(path, value):
        controls[Path(path).name] = json.loads(value)

    def apply(**_kwargs):
        body.seek(0)
        return json.dumps(remote.apply_from(str(target), body, controls["deleted.json"])).encode(), b""

    def pack(*_args, **_kwargs):
        payload = io.BytesIO()
        remote.pack_to(str(source), controls["files.json"], payload)
        payload.seek(0)
        return SimpleNamespace(stdout=payload, returncode=0, communicate=lambda **_kw: (b"", b""))

    body = MemoryStream()
    sender = SimpleNamespace(stdin=body, returncode=0, communicate=apply)
    with closing(sqlite3.connect(db)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE state (value TEXT)")
        writer.execute("INSERT INTO state VALUES ('old')")
        writer.commit()
        assert writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
        assert (source / "state.sqlite-wal").is_file()
        for path in source.iterdir():
            shutil.copy2(path, target / path.name)
        if other_file:
            (source / "notes.txt").write_text("forces transfer")
        monkeypatch.setattr(placement, "_put_text", save_control)
        monkeypatch.setattr(placement, "_remote",
                            lambda _: manifest(str(target if direction == "push" else source), []))
        monkeypatch.setattr(remote, "manifest", manifest)
        monkeypatch.setattr(placement, "_stream", lambda *_args: sender)
        monkeypatch.setattr(mod, "popen_hidden", pack)

        with pytest.raises(mod.PlacementError, match="SQLite"):
            if direction == "push":
                placement._push_dir(source, str(target), [])
            else:
                placement._pull_dir("state", target, str(source), [], tmp_path / "trash")
        assert committed == [True]


def test_repeated_upload_interruptions_reclaim_only_this_apps_stages(placement, tmp_path, monkeypatch):
    active = tmp_path / "hermes"
    active.mkdir()
    (active / "old.py").write_text("old")
    unrelated = tmp_path / (".faustus-code-" + "0" * 32)
    unrelated.mkdir()
    stages = []
    phase = 0

    def git(command, **_kwargs):
        return subprocess.CompletedProcess(command, 0,
                                           stdout="new" if command[1] == "rev-parse" else b"tar")

    def stream(command):
        stage_id = re.search(r"\.hermes-code-[a-f0-9]+", command).group()
        stage = tmp_path / stage_id
        incoming = stage / "next"
        incoming.mkdir(parents=True)
        (incoming / "new.py").write_text("complete" if phase else "partial")
        stages.append(stage)
        return SimpleNamespace(returncode=255 if phase == 0 else 0,
                               communicate=lambda *a, **k: (b"", b"connection reset"))

    def step(command, **_kwargs):
        assert str(command).startswith("rm -rf ")
        raise mod.PlacementError("connection reset during cleanup")

    def put(_path, stamp):
        (stages[-1] / "next" / remote.CODE_REVISION).write_text(stamp)

    def helper(command):
        action = command.split()[0]
        if action == "reconcile-code":
            return remote.reconcile_code(str(active))
        assert action == "install-code"
        if phase == 1:
            raise mod.PlacementError("connection reset before promotion")
        remote.install_code(str(active), str(stages[-1]))
        return {"installed": True}

    monkeypatch.setattr(mod, "run_hidden", git)
    monkeypatch.setattr(placement, "_stream", stream)
    monkeypatch.setattr(placement, "_put_text", put)
    monkeypatch.setattr(placement, "_ssh_step", step)
    monkeypatch.setattr(placement, "_remote", helper)

    deployed = {}
    for phase in range(2):
        with pytest.raises(mod.PlacementError, match="connection reset"):
            placement._deploy_code("hermes", tmp_path, deployed)
        assert (active / "old.py").read_text() == "old"
    phase = 2
    placement._deploy_code("hermes", tmp_path, deployed)
    assert (active / "new.py").read_text() == "complete"
    assert not [stage for stage in stages if stage.exists()]
    assert unrelated.is_dir()


def test_interrupted_promotion_restores_previous_code_before_retry(tmp_path, monkeypatch):
    active = tmp_path / "hermes"
    stage = tmp_path / (".hermes-code-" + "0" * 32)
    incoming = stage / "next"
    active.mkdir()
    incoming.mkdir(parents=True)
    (active / "common.py").write_text("old")
    (active / remote.CODE_REVISION).write_text("old|")
    (active / "data").mkdir()
    (active / "data" / "keep").write_text("active data")
    (incoming / "a-new.py").write_text("new only")
    (incoming / "common.py").write_text("new")
    (incoming / "z-stop.py").write_text("last")
    (incoming / remote.CODE_REVISION).write_text("new|")
    replace = remote.os.replace

    class HardCut(BaseException):
        pass

    def interrupt(source, dest):
        if Path(source) == incoming / "z-stop.py":
            raise HardCut
        return replace(source, dest)

    with monkeypatch.context() as cut:
        cut.setattr(remote.os, "replace", interrupt)
        with pytest.raises(HardCut):
            remote.install_code(str(active), str(stage))
    assert (stage / "previous" / "common.py").read_text() == "old"
    remote.main(["placement_remote.py", "reconcile-code", str(active)])
    assert (active / "common.py").read_text() == "old"
    assert (active / remote.CODE_REVISION).read_text() == "old|"
    assert not (active / "a-new.py").exists()
    assert (active / "data" / "keep").read_text() == "active data"
    assert not stage.exists()


@pytest.mark.parametrize("failure", ["stop", "disable"])
def test_failed_return_preserves_units_disabled_before_return(placement, monkeypatch, capsys, failure):
    placement._update(location="sparks")
    units = {app: {"enabled": "enabled", "active": "active"} for app in mod.APPS}
    if failure == "disable":
        units["faustus"]["enabled"] = "enabled-runtime"
    units["hermes"]["enabled"] = "disabled"  # manually started without enabling at login
    units["prometheus"] = {"enabled": "disabled", "active": "inactive"}
    before = {app: state.copy() for app, state in units.items()}
    actions = []

    def systemctl(command, **_kwargs):
        action, *names = command[2:]
        if action == "--runtime":
            action, names = names[0] + "-runtime", names[1:]
        apps = [name.removesuffix(".service") for name in names]
        actions.append((action, apps))
        out, err = "", ""
        if action == "is-enabled":
            out = units[apps[0]]["enabled"]
        elif action == "is-active":
            out = units[apps[0]]["active"]
        elif action == "stop":
            for app in ["hermes"] if failure == "stop" else apps:
                units[app]["active"] = "inactive"
            if failure == "stop":
                err = "failed after stopping one unit"
        elif action == "disable":
            units["faustus"]["enabled"] = "disabled"
            err = "failed after disabling one unit"
        elif action in ("enable", "enable-runtime"):
            for app in apps:
                units[app]["enabled"] = "enabled-runtime" if action == "enable-runtime" else "enabled"
        elif action == "start":
            for app in apps:
                units[app]["active"] = "active"
        else:
            pytest.fail(f"unexpected systemctl action {action}")
        return subprocess.CompletedProcess(command, int(bool(err)), stdout=out, stderr=err)

    def call_remote(args):
        assert remote.main(["placement_remote.py", *args.split()]) == 0
        return json.loads(capsys.readouterr().out)

    monkeypatch.setattr(remote, "run_hidden", systemctl)
    monkeypatch.setattr(placement, "_remote", call_remote)
    monkeypatch.setattr(placement, "_start_local", lambda: pytest.fail("PC started after a failed remote stop"))
    placement._run_switch("pc")
    assert not placement.state()["job"]["ok"]
    assert "failed after " in placement.state()["job"]["error"]
    assert placement.state()["location"] == "sparks"
    assert units == before
    expected = [("stop", list(mod.APPS))]
    if failure == "stop":
        expected.append(("start", ["hermes"]))
    else:
        expected += [("disable", ["faustus"]), ("enable-runtime", ["faustus"]),
                     ("start", [app for app in mod.APPS if before[app]["active"] == "active"])]
    assert [action for action in actions if not action[0].startswith("is-")] == expected


@pytest.mark.parametrize("copy_fails", [False, True])
def test_failed_inactive_unit_does_not_block_return_or_lose_its_state(placement, monkeypatch, copy_fails):
    placement._update(location="sparks")
    units = {app: {"enabled": "disabled", "active": "inactive"} for app in mod.APPS}
    units["hermes"]["active"] = "failed"
    units["faustus"] = {"enabled": "enabled", "active": "active"}
    before = {name: unit.copy() for name, unit in units.items()}
    starts = []

    def step(command, **_kwargs):
        _, action, *names = command.split()
        if action == "snapshot":
            return {name: unit.copy() for name, unit in units.items()}
        for name in names:
            if action in ("stop", "start"):
                units[name]["active"] = "inactive" if action == "stop" else "active"
            else:
                units[name]["enabled"] = "enabled" if action == "enable" else "disabled"
        return {"rc": "0", "error": ""}

    def pull(*_args):
        if copy_fails:
            raise mod.PlacementError("synthetic transfer failure")
        return {"copied": 1, "bytes": 1, "removed": 0}

    monkeypatch.setattr(placement, "_remote", step)
    monkeypatch.setattr(placement, "_pairs", lambda _dirs: [("synthetic", Path("."), "remote", [])])
    monkeypatch.setattr(placement, "_pull_dir", pull)
    monkeypatch.setattr(placement, "_start_local", lambda: starts.append("pc"))
    placement._run_switch("pc")
    state = placement.state()
    assert state["job"]["ok"] is not copy_fails, state["job"]
    assert units["hermes"] == before["hermes"]
    if copy_fails:
        assert units == before and not starts and state["location"] == "sparks"
    else:
        assert starts == ["pc"] and state["location"] == "pc"


def test_incomplete_helper_upload_preserves_the_published_file(placement, tmp_path, monkeypatch):
    dest = tmp_path / "placement_process.py"
    dest.write_bytes(b"working helper")

    def ssh(command, *, input=None, **_kwargs):
        if command.startswith("mkdir "):
            return ""
        if command.startswith("cat >"):
            dest.write_bytes(input.encode("utf-8")[:-1])
            raise mod.PlacementError("incomplete helper upload")
        argv = shlex.split(command)
        assert argv[:2] == ["python3", "-c"]
        with monkeypatch.context() as remote_env:
            remote_env.setattr(sys, "argv", ["-c", str(dest), argv[-1]])
            remote_env.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(input.encode("utf-8")[:-1])))
            with pytest.raises(SystemExit, match="incomplete helper upload"):
                exec(argv[2], {})
        raise mod.PlacementError("incomplete helper upload")

    monkeypatch.setattr(placement, "_ssh_step", ssh)
    with pytest.raises(mod.PlacementError, match="incomplete helper upload"):
        mod.Placement._upload_helper(placement)
    assert dest.read_bytes() == b"working helper"
    assert set(tmp_path.iterdir()) == {dest, tmp_path / "hub"}


def test_helper_protocol_is_checked_before_remote_work(placement, tmp_path, monkeypatch, capsys):
    uploaded = []
    probes = []

    def ssh(command, *, input=None, **_kwargs):
        if command.startswith("mkdir "):
            return ""
        argv = shlex.split(command)
        if argv[:2] == ["cat", ">"]:
            dest = tmp_path / Path(argv[2]).name
            dest.write_text(input, encoding="utf-8")
            return ""
        assert argv[:2] == ["python3", "-c"]
        dest = tmp_path / Path(argv[3]).name
        with monkeypatch.context() as remote_env:
            remote_env.setattr(sys, "argv", ["-c", str(dest), argv[-1]])
            remote_env.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(input.encode("utf-8"))))
            exec(argv[2], {})
        assert dest.read_bytes() == input.encode("utf-8")
        uploaded.append(dest.name)
        return ""

    def probe(command, **_kwargs):
        probes.append(command)
        if len(probes) == 1:
            return {"protocol": 0}
        assert remote.main(["placement_remote.py", command]) == 0
        return json.loads(capsys.readouterr().out)

    monkeypatch.setattr(placement, "_ssh_step", ssh)
    monkeypatch.setattr(placement, "_remote", probe)
    with pytest.raises(mod.PlacementError, match="incompatible remote helper"):
        mod.Placement._upload_helper(placement)
    mod.Placement._upload_helper(placement)
    assert uploaded == ["placement_process.py", "placement_remote.py"] * 2
    assert probes == ["version", "version"]
