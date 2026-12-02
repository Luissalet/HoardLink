"""Placement recovery after interruptions, using synthetic data and transport doubles."""

import io
import json
import re
import sqlite3
import subprocess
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
    for method in ("_upload_helper", "_mail"):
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
