"""The Hub side of going back to yesterday's version (hoard_link/hub/yesterday.py): the page's routes, an app that does not start,
the last look at its data before a new version, and the apps of a Spark."""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoard_link.hub import facets, watchdog
from hoard_link.hub import rollback as rb
from hoard_link.hub import rollback_apps as apps
from hoard_link.hub import rollback_remote as remote
from hoard_link.hub import yesterday as module
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub
from hoard_link.hub.placement import PlacementError
from hoard_link.hub.rollback_selftest import Toy
from hoard_link.hub.server import make_server

from .conftest import free_port

pytest.importorskip("psutil")


def until(what, seconds: float = 60.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        got = what()
        if got:
            return got
        time.sleep(0.1)
    raise AssertionError("it did not happen in time")


class Family:
    """A Hub that serves, with the toy app and its photo."""

    def __init__(self, base: Path):
        self.toy = Toy(base / "Apps")
        self.photo = rb.Photo(base / "photo")
        self.hub = Hub(HubConfig(port=free_port(), data_dir=str(base / "hub"), roots=[str(base / "Apps")], icon_dirs=[], faustus_urls=[],
                                 jobs_enabled=False), gpu_fn=lambda: [])
        self.server = make_server(self.hub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.facet = self.hub.facet("yesterday")
        self.notices: list[tuple] = []
        self.hub.facet("notify").send = lambda *a, **k: self.notices.append((a, k)) or {"ok": True}

    def ask(self, path: str, body=None):
        token = Path(self.hub.config.token_file).read_text(encoding="utf-8").strip()
        req = urllib.request.Request(self.hub.config.url + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=40) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return {"http": exc.code, **json.loads(exc.read() or b"{}")}

    def take(self) -> None:
        assert self.hub.start("toy")["ok"]
        self.toy.add("Factura de la luz")
        assert rb.take(self.photo, [self.toy.sheet], reserve=0, say=lambda _t: None)["ok"]

    def load(self, version: str = "next", migration: str | None = None, extra: str = "") -> None:
        """New code in the folder, with the app closed as an update leaves it."""
        from hoard_link.hub.rollback_selftest import NEXT
        assert self.hub.stop("toy")["ok"]
        self.hub._manual_stop(["toy"], False)
        self.toy.version(version, NEXT if migration is None else migration, extra)
        self.toy.build("today")

    def ended(self, job: str) -> dict:
        return until(lambda: (j := self.ask(f"/api/yesterday/job?id={job}")["job"])["phase"] in ("done", "failed", "cut") and j)

    def close(self) -> None:
        try:
            until(lambda: not any(j["phase"] in rb.LIVE and apps.still_at_it(j.get("by")) for j in self.photo.jobs("toy")), 30)
            self.hub.stop("toy")
            self.toy.stop()
        finally:
            self.server.shutdown()
            self.hub.close()
            self.server.server_close()


@pytest.fixture
def family(tmp_path, monkeypatch):
    monkeypatch.setenv("HOARD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HOARD_ROLLBACK_STEADY", "0.2")
    monkeypatch.delenv("HOARD_ROLLBACK_DIR", raising=False)
    monkeypatch.setattr(apps, "STEADY_S", 0.2)
    monkeypatch.setattr(module, "RETRY_S", 0.05)
    monkeypatch.setattr(facets, "start_all", lambda *_: None)
    f = Family(tmp_path)
    try:
        yield f
    finally:
        f.close()


def test_without_a_photo_there_is_nothing_to_offer(family):
    assert family.ask("/api/yesterday") == {"ok": True, "photo": None, "apps": [], "news": []}
    assert family.ask("/api/yesterday/app?id=toy")["code"] == "none"
    assert family.ask("/api/yesterday/back", {"app": "toy"})["code"] == "none"
    assert family.hub.start("toy")["ok"] and family.hub.stop("toy")["ok"]


def test_the_page_goes_back_and_returns_through_the_hub(family):
    family.take()
    family.load()
    assert family.hub.start("toy")["ok"]
    family.toy.add("Contrato de alquiler")
    assert any("hub/apps?versions=1" in str(p) for p in family.ask("/api/can?q=deshacer+la+actualizacion").get("plans") or [])
    row = family.ask("/api/yesterday?fresh=1")["apps"][0]
    assert row["id"] == "toy" and row["changed"] and not row["on_yesterday"] and row["then"]["subject"] == "Version first"
    seen = family.ask("/api/yesterday/app?id=toy&wait=20")
    assert not seen["lost"]["fits"] and any("Contrato de alquiler" in line for line in seen["lost"]["lines"]["es"])

    asked = family.ask("/api/yesterday/back", {"app": "toy"})
    assert asked["ok"], asked
    assert family.ended(asked["job"])["phase"] == "done"
    assert family.toy.ask("/api/health")["version"] == "first" and family.toy.ask()["documents"] == ["Factura de la luz"]
    row = family.ask("/api/yesterday?fresh=1")["apps"][0]
    assert row["on_yesterday"] and row["standing"]["lost"]["total"] >= 1
    assert family.ask("/api/yesterday/app?id=toy&wait=20")["lost"]["lines"] == {"es": [], "en": []}         # nothing was done on it yet
    family.toy.add("Hecho en la de ayer")
    family.facet.forget()
    assert family.ask("/api/yesterday/app?id=toy&wait=20")["lost"]["lines"]["es"] == ["documentos: 1 nuevo: Hecho en la de ayer"]
    assert family.ask("/api/yesterday/back", {"app": "toy"})["already"]

    asked = family.ask("/api/yesterday/undo", {"app": "toy"})
    assert family.ended(asked["job"])["phase"] == "done"
    assert family.toy.ask()["documents"] == ["Factura de la luz", "Contrato de alquiler"] and family.toy.ask("/api/health")["version"] == "next"
    assert family.ask("/api/yesterday/undo", {"app": "toy"})["code"] == "not_back"
    assert family.ask("/api/yesterday/delete", {})["code"] == "confirm"
    assert family.ask("/api/yesterday/delete", {"confirm": True})["ok"] and not family.photo.root.exists()


def test_an_app_that_fails_three_times_goes_back_by_itself_and_says_it_once(family):
    family.take()
    family.load("broken", "", "import a_module_that_is_not_there")
    before = time.time()
    assert not family.hub.start("toy")["ok"]                        # the person opens it: the rest happens alone
    until(lambda: family.notices)
    assert family.toy.ask("/api/health")["version"] == "first" and family.toy.ask()["documents"] == ["Factura de la luz"]
    news = family.facet.state["news"]
    assert len(news) == 1 and news[0]["what"] == "back" and "a_module_that_is_not_there" in news[0]["cause"] and news[0]["at"] >= before
    assert len(family.notices) == 1 and "a_module_that_is_not_there" in family.notices[0][0][1]
    item = family.hub.facet("today_home")._attention(lambda: (None, {}), [])["items"][0]
    assert (item["kind"], item["app"], item["href"]) == ("version", "toy", "#hub/apps?version=toy") and "versión de ayer" in item["text"]["es"]
    job = family.photo.standing("toy")
    assert job["why"] == "auto" and job["parts"] == ["code"]         # the tables were the same: its data is not touched

    asked = family.ask("/api/yesterday/undo", {"app": "toy"})       # the new one still does not start: it stays on yesterday's
    done = family.ended(asked["job"])
    assert done["phase"] == "failed" and "a_module_that_is_not_there" in done["error"]["es"]
    assert family.toy.ask("/api/health")["version"] == "first" and len(family.facet.state["news"]) == 1
    assert family.ask("/api/yesterday/seen", {"id": "toy"})["ok"] and not family.facet.attention()


def test_the_data_goes_too_when_the_new_version_already_changed_it(family):
    from hoard_link.hub.rollback_selftest import NEXT
    family.take()
    family.load("broken", NEXT + "\nraise RuntimeError('half way')")
    family.hub.start("toy")
    until(lambda: family.facet.state["news"])
    assert family.toy.ask("/api/health") == {"service": "toy", "version": "first", "columns": ["id", "title"]}
    assert family.photo.standing("toy")["parts"] == ["code", "data"] and family.facet.state["news"][0]["what"] == "back"


def test_an_app_that_already_worked_is_not_put_back_without_asking(family):
    family.take()
    family.load()
    assert family.hub.start("toy")["ok"] and "toy" in family.facet.state["worked"]
    family.facet.state["worked"]["toy"]["since"] -= module.GOOD_S + 1
    family.hub.stop("toy")
    family.toy.write("server.py", "raise RuntimeError('worn out')")
    family.hub.start("toy")
    until(lambda: family.facet.state["news"])
    assert family.facet.state["news"][0]["what"] == "asks" and family.photo.standing("toy") is None
    row = next(r for r in family.ask("/api/waiting")["waiting"] if r["app"] == "toy")
    assert row["title"] == {"es": "Toy no arranca", "en": "Toy does not start"} and [x["id"] for x in row["actions"]] == ["back", "leave"]
    done = family.ask("/api/waiting/act", {"id": row["id"], "action": "back"})
    assert done["ok"], done
    until(lambda: family.photo.standing("toy"))
    assert family.toy.ask("/api/health")["version"] == "first" and not family.facet.waiting()


def test_the_photo_of_an_app_that_stays_on_its_version_is_brought_up_to_date_when_it_changes(family):
    family.take()
    family.toy.add("Escrito días después, aún con la versión de siempre")
    assert family.hub.start("toy")["ok"] and family.photo.closed("toy") is None        # the same version: its photo is still open
    family.toy.version("next", __import__("hoard_link.hub.rollback_selftest", fromlist=["NEXT"]).NEXT)
    assert family.hub.start("toy")["already"] and family.photo.closed("toy") is None   # the code is new, what runs is not
    assert "toy" not in family.facet.state["worked"]
    family.hub.stop("toy")
    assert family.hub.start("toy")["ok"] and family.photo.closed("toy") and family.photo.app("toy")["passes"] == 2
    assert family.toy.ask("/api/health")["version"] == "next" and "toy" in family.facet.state["worked"]
    assert rb.change(family.photo, "toy")["ok"]
    assert family.toy.ask()["documents"] == ["Factura de la luz", "Escrito días después, aún con la versión de siempre"]


def test_a_change_cut_by_a_power_failure_is_undone_before_opening_the_app(family):
    from hoard_link.hub.rollback_selftest import crash_at
    family.take()
    family.load()
    assert family.hub.start("toy")["ok"]
    today = family.toy.ask()
    assert crash_at(family.toy, family.photo, "moving:2") == 9
    assert family.photo.jobs("toy")[-1]["phase"] == "moving"
    assert family.hub.start("toy")["ok"] and family.toy.ask() == today
    assert family.photo.jobs("toy")[-1]["phase"] == "failed" and not family.facet.state["news"]


def test_after_an_update_every_app_is_opened_once_and_left_as_it_was(family):
    family.take()
    family.load()
    said = family.ask("/api/yesterday/check", {})
    assert said["ok"]
    check = until(lambda: not family.facet._check["running"] and family.facet._check)
    assert [(r["app"], r["result"]) for r in check["done"]] == [("toy", "ok")]
    assert not family.toy.control.up(family.toy.sheet) and not family.hub.automation_blocked("toy")


def test_an_app_open_since_before_the_update_is_only_opened_again_when_it_is_named(family):
    family.take()
    family.toy.version("next", __import__("hoard_link.hub.rollback_selftest", fromlist=["NEXT"]).NEXT)
    family.facet.check()
    check = until(lambda: not family.facet._check["running"] and family.facet._check)
    assert check["done"][0]["result"] == "older" and family.toy.ask("/api/health")["version"] == "first"
    family.facet.check(["toy"])
    check = until(lambda: not family.facet._check["running"] and family.facet._check)
    assert check["done"][0]["result"] == "ok" and family.toy.ask("/api/health")["version"] == "next" and family.photo.closed("toy")


def test_the_one_that_fails_in_the_check_goes_back(family):
    family.take()
    family.load()
    family.toy.write("server.py", "raise RuntimeError('no')")
    family.facet.state["worked"].clear()
    family.facet.check(["toy"])
    check = until(lambda: not family.facet._check["running"] and family.facet._check)
    assert check["done"][0]["result"] == "back" and "RuntimeError: no" in check["done"][0]["cause"]


@pytest.fixture
def hosted(family, monkeypatch):
    """The same with the toy living under the app host, which opens it when somebody asks for its address."""
    from hoard_link.hub import procs
    manifest = json.loads((family.toy.folder / "faustus-plugin.json").read_text(encoding="utf-8"))
    family.toy.write("faustus-plugin.json", json.dumps({**manifest, "x-family": {"hosted": True}}))
    family.toy.git("commit", "-qam", "Let it be hosted")
    family.hub.rescan()
    host = family.hub.facet("app_host")
    host.port, host._active = free_port(), True
    monkeypatch.setattr(procs, "hosted_process", host.process)
    monkeypatch.setattr(procs, "host_pid", lambda: (host.status() or {}).get("pid"))
    try:
        yield family, host
    finally:
        host._call("/quit", {}, timeout=30)


def test_a_hosted_app_goes_back_and_returns(hosted):
    family, host = hosted
    assert host.sync() == ["toy"]
    family.take()
    assert family.hub.app_status(family.hub.get("toy"))["hosted"]["state"] == "loaded"
    family.load()
    family.facet.before_hosting([family.hub.get("toy")])
    assert family.photo.closed("toy") and host.sync() == ["toy"]
    family.toy.add("Contrato de alquiler")                          # whoever asks for its address loads it, without the Hub
    assert family.toy.ask("/api/health")["version"] == "next"
    asked = family.ask("/api/yesterday/back", {"app": "toy"})
    assert family.ended(asked["job"])["phase"] == "done"
    assert family.toy.ask("/api/health")["version"] == "first" and family.toy.ask()["documents"] == ["Factura de la luz"]
    asked = family.ask("/api/yesterday/undo", {"app": "toy"})
    assert family.ended(asked["job"])["phase"] == "done"
    assert family.toy.ask()["documents"] == ["Factura de la luz", "Contrato de alquiler"]
    assert host.hosts(family.hub.get("toy")) and family.hub.app_status(family.hub.get("toy"))["hosted"]["state"] == "loaded"


def test_a_hosted_app_that_nobody_can_load_goes_back(hosted):
    family, host = hosted
    host.sync()
    family.take()
    family.load("broken", "", "import a_module_that_is_not_there")
    family.facet.before_hosting([family.hub.get("toy")])
    host.sync()
    assert "documents" not in family.toy.ask()                      # the first request finds that it does not load
    until(lambda: family.facet.hosted((host.status(fresh=True) or {}).get("apps") or []) or family.notices)
    assert family.toy.ask("/api/health")["version"] == "first" and family.facet.state["news"][0]["what"] == "back"


# ------------------------------------------------------------------------------------------------------------ the apps of a Spark

@pytest.fixture
def placed(tmp_path, monkeypatch):
    """A Hub whose Hermes lives on a Spark, and what was asked to that Spark."""
    monkeypatch.setenv("HOARD_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(facets, "start_all", lambda *_: None)
    hub = Hub(HubConfig(port=free_port(), data_dir=str(tmp_path / "hub"), roots=[], icon_dirs=[], faustus_urls=[], jobs_enabled=False), gpu_fn=lambda: [])
    photo = rb.Photo(tmp_path / "photo")
    photo.write_info(taken=time.time(), expires=time.time() + 1000, elsewhere={
        "hermes": {"ssh": "Spark9", "root": "~/hoard-photo", "name": "Hermes's Hoard", "state": "missing"}})
    rb.write_json_atomic(rb.pointer(), {"root": str(photo.root)})
    asked: list[tuple] = []
    answers: dict[str, dict] = {}

    def run(host, root, command, *args, **_k):
        asked.append((command, *args))
        got = answers.get(command, {"ok": True})
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(remote, "run", run)
    monkeypatch.setattr(remote, "send", lambda *a, **k: None)
    monkeypatch.setattr(remote, "ssh", lambda *a, **k: "ValueError: no such column: state\n")
    try:
        yield SimpleNamespace(hub=hub, photo=photo, facet=hub.facet("yesterday"), asked=asked, answers=answers)
    finally:
        hub.close()


def test_the_photo_that_a_spark_could_not_give_is_taken_before_sending_new_code(placed):
    said: list[str] = []
    placed.answers["photo"] = remote.Unreachable("Spark9: No route to host")
    with pytest.raises(rb.Refused) as refused:
        placed.facet.before_deploy("hermes", "Spark9", said.append)
    assert "No envío el código nuevo" in refused.value.es
    placed.answers["photo"] = {"ok": True, "apps": {"hermes": "whole"}}
    placed.facet.before_deploy("hermes", "Spark9", said.append)
    place = remote.where(placed.photo, "hermes")
    assert place["state"] == "whole" and place["closed"] and len([a for a in placed.asked if a[0] == "photo"]) == 2
    placed.facet.before_deploy("hermes", "Spark9", said.append)             # once: after this the data is of the new version
    placed.facet.before_deploy("hermes", "Another", said.append)
    placed.facet._note_away(placed.photo, "hermes", closed=None)
    placed.answers["photo"] = {"ok": True, "apps": {}}                      # another version was put there without the Hub: nothing to take
    placed.facet.before_deploy("hermes", "Spark9", said.append)
    assert remote.where(placed.photo, "hermes")["closed"] and len(placed.asked) == 3
    placed.facet.before_deploy("faustus", "Spark9", said.append)
    assert len([a for a in placed.asked if a[0] == "photo"]) == 3


def test_new_code_is_not_sent_without_a_photo_nor_over_yesterdays_version(placed, tmp_path, monkeypatch):
    placement = placed.hub.placement
    (tmp_path / "repo").mkdir()
    apps.git(str(tmp_path / "repo"), "init", "-q")
    apps.git(str(tmp_path / "repo"), "-c", "user.name=x", "-c", "user.email=x@example.invalid", "commit", "-q", "--allow-empty", "-m", "x")
    monkeypatch.setattr(placement, "_remote", lambda command: {"revision": ""})
    monkeypatch.setattr(placement, "_node", lambda: "Spark9")
    monkeypatch.setattr(placement, "_log", lambda *a, **k: None)
    monkeypatch.setattr(placement, "_stream", lambda *_a: pytest.fail("the code was sent"))
    placed.answers["photo"] = remote.Unreachable("Spark9: No route to host")
    with pytest.raises(PlacementError, match="No envío el código nuevo"):
        placement._deploy_code("hermes", tmp_path / "repo", {})
    placed.facet._note_away(placed.photo, "hermes", state="whole", standing=True)
    placement._deploy_code("hermes", tmp_path / "repo", {})
    assert placed.facet.holds("hermes")


def test_a_spark_that_goes_off_half_way_is_asked_again_and_believed(placed, monkeypatch):
    monkeypatch.setattr(module, "ASK_AGAIN_S", 0.05)
    placed.facet._note_away(placed.photo, "hermes", state="whole")
    placed.answers.update(back=remote.Unreachable("Spark9: Broken pipe", True), lost=remote.Unreachable("Spark9: No route to host"))
    asked = placed.facet.change("hermes", "back")
    job = until(lambda: (j := placed.facet.job(asked["job"])["job"])["phase"] != "running" and j)
    assert job["phase"] == "failed" and "mira cómo ha quedado" in job["error"]["es"]
    until(lambda: len([a for a in placed.asked if a[0] == "lost"]) > 1)
    assert placed.facet.overview(fresh=True)["apps"][0]["unsure"]
    placed.answers["lost"] = {"ok": True, "on_yesterday": True, "row": {"changed": True}}
    until(lambda: remote.where(placed.photo, "hermes").get("standing"))
    assert placed.facet.holds("hermes") and not placed.facet.overview(fresh=True)["apps"][0]["unsure"]


def test_a_service_that_falls_with_the_new_code_goes_back_once(placed):
    placed.facet._note_away(placed.photo, "hermes", state="whole", closed=1.0)
    placed.answers.update(lost={"ok": True, "fits": False}, back={"ok": True})
    assert placed.facet.placed_failed("hermes", lambda _t: None)
    back = [a for a in placed.asked if a[0] == "back"]
    assert len(back) == 1 and "--only" not in back[0] and placed.facet.holds("hermes")
    assert placed.facet.state["news"][0]["name"] == "Hermes" and "no such column" in placed.facet.state["news"][0]["cause"]
    assert not placed.facet.placed_failed("hermes", lambda _t: None)


def test_a_hub_with_a_copy_of_the_app_leaves_the_photo_alone(family, tmp_path):
    family.take()
    copy = Hub(HubConfig(port=free_port(), data_dir=str(tmp_path / "other"), roots=[str(tmp_path / "Copies")], icon_dirs=[], faustus_urls=[],
                         jobs_enabled=False), gpu_fn=lambda: [])
    try:
        toy = Toy(tmp_path / "Copies")
        toy.version("next", "")
        copy.rescan()
        assert copy.start("toy")["ok"] and family.photo.closed("toy") is None
        assert copy.facet("yesterday").details("toy")["code"] == "unknown"
        copy.stop("toy")
    finally:
        copy.close()


# ------------------------------------------------------------------------------------------------------------------- the Hub itself

def test_a_hub_cut_while_its_own_version_was_changing_is_put_right_before_it_opens(tmp_path, monkeypatch):
    from hoard_link.hub import __main__ as entry
    from hoard_link.hub.rollback_selftest import crash_at
    monkeypatch.setenv("HOARD_HOME", str(tmp_path / "home"))
    toy = Toy(tmp_path / "Apps", "Hoard Hub", app_id="hub")
    toy.control.start(toy.sheet)
    toy.stop()
    photo = rb.Photo(tmp_path / "photo")
    sheet = {**toy.sheet, "kind": "app", "fixed": True}
    rb.take(photo, [sheet], reserve=0, say=lambda _t: None)
    toy.version("next", "")
    (toy.data / "settings.json").write_text('{"written": "by the new one"}', encoding="utf-8")
    still = lambda: {k: v for k, v in toy.everything().items() if not k.endswith("hub-closed.json")}  # noqa: E731 - the Hub removes it when it opens
    before = still()
    assert crash_at(toy, photo, "moving:2") == 9 and still() != before
    entry._mend(HubConfig(port=free_port(), data_dir=str(tmp_path / "another")))
    assert still() != before                                        # that Hub is not this one
    entry._mend(HubConfig(port=free_port(), data_dir=str(toy.data)))
    assert still() == before

def test_a_hub_that_never_worked_with_the_new_version_is_put_back_by_its_watchdog(tmp_path, monkeypatch):
    monkeypatch.setenv("HOARD_HOME", str(tmp_path / "home"))
    toy = Toy(tmp_path / "Apps", "Hoard Hub")
    cfg = HubConfig(port=free_port(), data_dir=str(tmp_path / "hub"), roots=[])
    started: list[list[str]] = []
    monkeypatch.setattr(watchdog.procs, "spawn_detached", lambda command, **_k: started.append(command))
    assert not watchdog.back_to_yesterday(cfg)                      # no photo
    photo = rb.Photo(tmp_path / "photo")
    rb.take(photo, [{**toy.sheet, "id": "hub"}], reserve=0, say=lambda _t: None)
    assert not watchdog.back_to_yesterday(cfg)                      # the same version
    toy.version("next", "")
    assert watchdog.back_to_yesterday(cfg) and started[0][1:4] == [str(photo.root / "run.py"), "back", "hub"]
    os.makedirs(cfg.data_dir, exist_ok=True)
    rb.write_json_atomic(os.path.join(cfg.data_dir, "yesterday.json"), {"worked": {"hub": {"since": time.time() - 3600}}})
    assert not watchdog.back_to_yesterday(cfg)                      # it worked for an hour: it is not the update

    look = lambda: watchdog.check(cfg, answers=lambda _u: False, listening=lambda _p: False, spawn=lambda _e: 1, wait_s=0.0)["state"]  # noqa: E731
    watchdog.mark_closed(cfg.data_dir)
    assert look() == "closed"
    photo.write_job({"id": "hub-1", "app": "hub", "what": "back", "why": "person", "phase": "moving", "at": time.time(), "by": apps.process_mark()})
    assert look() == "closed"                                       # its version is changing now
    photo.write_job({"id": "hub-1", "app": "hub", "what": "back", "why": "person", "phase": "moving", "at": time.time(), "by": [999999999, 1.0]})
    assert look() == "failed"                                       # whoever was changing it is gone: it is started (and here never answers)
