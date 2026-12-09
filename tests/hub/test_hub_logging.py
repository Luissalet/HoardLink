"""The Hub's log stays small: no per-request lines from the HTTP clients, hub.log rotates by size without losing the
log found at start, and app logs roll between runs."""
from __future__ import annotations

import logging
import os

from hoard_link.hub import hub_logging
from hoard_link.hub.hub_logging import compact, configure, hub_file_handler, quiet_http_clients, roll_if_large

NOISE = "2026-12-09 17:09:58,799 INFO httpx: HTTP Request: GET http://10.0.0.5:30001/v1/models \"HTTP/1.1 401\"\n"
REAL = "2026-12-09 17:10:00,000 WARNING hoard_hub.app_restore: something worth keeping {}\n"


def _old_log(path, lines=400):
    with open(path, "w", encoding="utf-8") as fh:
        for i in range(lines):
            fh.write(NOISE)
            if i % 50 == 0:
                fh.write(REAL.format(i))


def test_http_clients_log_warnings_only():
    for name in hub_logging.QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)
    quiet_http_clients()
    assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)
    assert logging.getLogger("httpx").isEnabledFor(logging.WARNING)
    assert not logging.getLogger("httpcore").isEnabledFor(logging.INFO)


def test_an_oversized_log_is_kept_aside_and_compacted(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    _old_log(logs / "hub.log")
    size = (logs / "hub.log").stat().st_size
    handler = hub_file_handler(str(logs), max_bytes=4000, backups=3, background=False)
    try:
        kept = (logs / "hub.log.1").read_text(encoding="utf-8")
        assert "INFO httpx" not in kept and kept.count("something worth keeping") == 8      # nothing real lost
        assert (logs / "hub.log.1").stat().st_size < size
        logger = logging.getLogger("hoard_hub.test_rotation")
        logger.propagate = False
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        for i in range(400):
            logger.info("line %d %s", i, "x" * 60)
        names = sorted(os.listdir(logs))
        assert names == ["hub.log", "hub.log.1", "hub.log.2", "hub.log.3"]          # at most 1 + backups files
        assert all((logs / n).stat().st_size <= 4000 + 200 for n in names)
    finally:
        handler.close()
        logging.getLogger("hoard_hub.test_rotation").handlers.clear()


def test_compaction_keeps_the_newest_part(tmp_path):
    path = tmp_path / "old.log"
    with open(path, "w", encoding="utf-8") as fh:
        for i in range(2000):
            fh.write(REAL.format(i))
    assert compact(str(path), keep_bytes=5000) <= 5000 + 100
    text = path.read_text(encoding="utf-8")
    assert text.startswith("[older lines dropped") and "keeping 1999" in text and "keeping 0\n" not in text


def test_a_small_log_is_left_alone_and_app_logs_roll_between_runs(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "hub.log").write_text(REAL.format(1), encoding="utf-8")
    hub_file_handler(str(logs), max_bytes=4000, backups=2, background=False).close()
    assert os.listdir(logs) == ["hub.log"]
    app_log = logs / "cassandra.log"
    app_log.write_text("x" * 50, encoding="utf-8")
    assert roll_if_large(str(app_log), max_bytes=100, backups=2) is False
    app_log.write_text("y" * 150, encoding="utf-8")
    assert roll_if_large(str(app_log), max_bytes=100, backups=2) is True
    assert not app_log.exists() and (logs / "cassandra.log.1").read_text(encoding="utf-8") == "y" * 150
    app_log.write_text("z" * 150, encoding="utf-8")
    roll_if_large(str(app_log), max_bytes=100, backups=2)
    app_log.write_text("w" * 150, encoding="utf-8")
    roll_if_large(str(app_log), max_bytes=100, backups=2)
    assert sorted(os.listdir(logs)) == ["cassandra.log.1", "cassandra.log.2", "hub.log"]
    assert (logs / "cassandra.log.2").read_text(encoding="utf-8") == "z" * 150


def test_configure_writes_a_rotating_hub_log(tmp_path, monkeypatch):
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    handler = configure(logging.INFO, str(tmp_path / "logs"), to_file=True)
    try:
        assert root.handlers == [handler] and handler.maxBytes == hub_logging.HUB_LOG_MAX_BYTES
        assert handler.backupCount == hub_logging.HUB_LOG_BACKUPS
        assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)
    finally:
        handler.close()


def test_the_hub_rolls_an_app_log_before_starting_it(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from hoard_link.hub import procs
    rolled = []
    monkeypatch.setattr(hub_logging, "roll_if_large", lambda path, *a, **k: rolled.append(path) or False)
    monkeypatch.setattr(procs, "health", lambda app, *a, **k: procs.Health("down"))
    monkeypatch.setattr(procs, "spawn_detached", lambda *a, **k: (_ for _ in ()).throw(OSError("not here")))
    launch = SimpleNamespace(executable="nothing", argv=[], env={}, cwd=str(tmp_path), readiness_url="",
                             readiness_timeout_s=1)
    app = SimpleNamespace(id="toy", launchable=True, launch=launch, launch_reason="", kind="app")
    res = procs.start_app(app, str(tmp_path / "logs"), wait=False)
    assert res["ok"] is False and rolled == [os.path.join(str(tmp_path / "logs"), "toy.log")]