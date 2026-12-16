"""The Hub comes back when it falls, and a disk that is filling up is said before it is full."""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from collections import namedtuple
from types import SimpleNamespace

import pytest

from hoard_link.hub import disks, procs, watchdog
from hoard_link.hub.config import HubConfig
from hoard_link.hub.today_home import TodayHomeFacet

Usage = namedtuple("Usage", "total used free")
GB = disks.GB


@pytest.fixture
def look(tmp_path):
    cfg = HubConfig(port=18811, data_dir=str(tmp_path))
    world = SimpleNamespace(up=False, port=False, now=1000.0, started=[], cfg=cfg)

    def spawn(extra):
        world.started.append(extra)
        world.up = world.comes_up
        return 42

    world.comes_up = True
    world.run = lambda extra=None: watchdog.check(cfg, extra, answers=lambda _url: world.up, listening=lambda _port: world.port,
                                                  spawn=spawn, clock=lambda: world.now, wait_s=0.2)
    return world


def test_a_fallen_hub_is_started_once_and_a_healthy_one_is_left_alone(look):
    look.up = True
    assert look.run()["state"] == "up" and look.started == []
    look.up = False
    res = look.run(["--port", "18811"])
    assert res["state"] == "started" and look.started == [["--port", "18811"]] and res["starts"][-1]["pid"] == 42
    assert look.run()["state"] == "up" and len(look.started) == 1
    look.up = False
    assert look.run()["state"] == "started" and len(look.started) == 2     # it fell again: no need to wait
    log = os.path.join(look.cfg.logs_dir, "watchdog.log")
    assert "started pid 42" in open(log, encoding="utf-8").read()


def test_a_hub_that_holds_its_port_without_answering_is_not_touched(look):
    look.port = True
    assert look.run()["state"] == "busy" and look.started == []


def test_a_slow_start_is_waited_for_before_another_try(look):
    look.comes_up = False
    assert look.run()["state"] == "failed" and len(look.started) == 1
    look.now += 60
    assert look.run()["state"] == "starting" and len(look.started) == 1
    look.now += 120
    look.comes_up = True
    assert look.run()["state"] == "started" and len(look.started) == 2


def test_a_hub_the_person_closed_stays_closed_until_the_next_session(look, monkeypatch):
    monkeypatch.setattr(watchdog, "_boot_time", lambda: 0.0)
    watchdog.mark_closed(look.cfg.data_dir)
    assert look.run()["state"] == "closed" and look.started == []
    monkeypatch.setattr(watchdog, "_boot_time", lambda: 9e12)      # the PC was restarted since
    assert look.run()["state"] == "started"
    watchdog.clear_closed(look.cfg.data_dir)
    assert not watchdog.closed_by_person(look.cfg.data_dir)


def test_installing_again_replaces_the_same_hidden_task(monkeypatch):
    monkeypatch.setattr(watchdog, "_is_windows", lambda: True)
    monkeypatch.setattr(watchdog, "_user", lambda: "PC\\A & B")
    calls, tasks = [], {}

    def run(*args):
        calls.append(args)
        name = args[args.index("/TN") + 1]
        if args[0] == "/Create":
            assert "/F" in args
            tasks[name] = open(args[args.index("/XML") + 1], encoding="utf-16").read()
        elif args[0] == "/Delete":
            tasks.pop(name)
        return (0 if name in tasks or args[0] == "/Delete" else 1), ""

    assert watchdog.status(run=run)["installed"] is False
    for _ in range(2):
        assert watchdog.install(run=run)["ok"]
    assert list(tasks) == [watchdog.TASK_NAME] and watchdog.status(run=run)["installed"]
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    root = ET.fromstring(tasks[watchdog.TASK_NAME].split("?>", 1)[1].strip())
    assert root.findtext(".//t:Hidden", namespaces=ns) == "true"
    assert root.findtext(".//t:MultipleInstancesPolicy", namespaces=ns) == "IgnoreNew"
    assert root.findtext(".//t:Repetition/t:Interval", namespaces=ns) == f"PT{watchdog.EVERY_MIN}M"
    assert root.findtext(".//t:Arguments", namespaces=ns) == "-m hoard_link.hub.watchdog"
    assert root.findtext(".//t:Principal/t:UserId", namespaces=ns) == "PC\\A & B"
    assert watchdog.uninstall(run=run)["removed"] and watchdog.uninstall(run=run)["removed"] is False


def test_a_refused_task_says_why(monkeypatch):
    monkeypatch.setattr(watchdog, "_is_windows", lambda: True)
    res = watchdog.install(run=lambda *_a: (1, "ERROR: Access is denied."))
    assert not res["ok"] and "denied" in watchdog.describe(res)


def test_levels_use_a_size_on_big_drives_and_a_share_on_small_ones():
    assert disks.level_of(24 * GB, 4000 * GB) == "low" and disks.level_of(30 * GB, 4000 * GB) == "ok"
    assert disks.level_of(9 * GB, 100 * GB) == "low" and disks.level_of(12 * GB, 100 * GB) == "ok"
    assert disks.level_of(5 * GB, 1000 * GB) == "critical"


def test_a_filling_disk_is_told_once_per_level_and_shows_on_the_front_page(tmp_path):
    free = {"C:\\": 400, "D:\\": 20, "F:\\": 0}
    total = {"C:\\": 1000, "D:\\": 1000, "F:\\": 1}
    told, events = [], []
    notify = SimpleNamespace(_lang=lambda: "es", send=lambda title, body, **kw: told.append((title, body, kw)))
    facets = {"notify": notify}
    hub = SimpleNamespace(config=SimpleNamespace(data_dir=str(tmp_path), jobs_enabled=False), facet=facets.get,
                          _safe_emit=lambda kind, data: events.append((kind, data)), apps=[])
    facet = facets["disks"] = disks.DiskFacet(
        hub, drives=lambda: list(free), usage=lambda m: Usage(total[m] * GB, 0, free[m] * GB))
    for _ in range(3):
        facet.warn()
    assert [t[0] for t in told] == ["El disco D: está casi lleno"] and "20,0 GB de 1000 GB" in told[0][1]
    free["D:\\"] = 2
    facet.warn()
    assert told[-1][0] == "El disco D: está lleno" and told[-1][2]["priority"] == "high"
    free["D:\\"] = 300
    facet.warn()
    free["D:\\"] = 20
    facet.warn()
    assert len(told) == 3 and {e[0] for e in events} == {"hub.disk.low"}
    assert [d["drive"] for d in facet.status()["disks"]] == ["C:", "D:"]

    home = TodayHomeFacet(hub)
    block = home._attention(lambda: (None, {"failed": True}), [])
    assert block["state"] == "ok" and block["items"][0]["name"] == "D:" and block["items"][0]["code"] == "disk_low"
    assert "Quedan 20,0 GB" in block["items"][0]["reason_text"]["es"] and "left of" in block["items"][0]["reason_text"]["en"]


def test_the_real_drives_of_this_pc_can_be_read():
    rows = disks.DiskFacet(SimpleNamespace(facet=lambda _id: None)).list()
    assert procs._psutil() is None or (rows and all(0 < r["free"] <= r["total"] for r in rows))
