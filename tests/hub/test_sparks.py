"""The Sparks one by one: who says what when one is off, which carries Faustus after another went on with it, and how Home shows it."""

from __future__ import annotations

import subprocess
import time

import pytest

from hoard_link.hub import sparks as mod
from hoard_link.hub.placement import Placement

from ._hub_fakes import make_hub, serve, ui_url

NAMES = ("Spark1", "Spark2", "Spark3", "Spark4")
HOSTS = {"Spark1": "192.0.2.1", "Spark2": "192.0.2.2", "Spark3": "192.0.2.3", "Spark4Asus": "192.0.2.4"}
URLS = {"faustus": "https://spark3.example.invalid", "hermes": "https://spark3.example.invalid:5221/products/", "prometheus": "https://spark3.example.invalid:5205/"}
UP = {"faustus": "active 200", "hermes": "active 200", "prometheus": "active 200"}
GB = 2 ** 30


def post(me, role, holder, n=5, **term):
    return {"me": me, "role": role, "term": {"n": n, "holder": holder, "since": time.time() - 900, "why": "off", "ready": 1.0, "door": {"ok": False, "url": ""}, **term}}


class House:
    """Four Sparks and what each voice says of them: ``posts`` by address, ``ssh`` by alias (None: no answer), Prometheus' ``told``."""

    def __init__(self, hub, monkeypatch):
        self.hub, self.posts, self.told, self.calls = hub, {}, None, []
        self.ssh = {alias: {} for alias in HOSTS}
        shop, self.facet = hub.facet("workshop"), hub.facet("sparks")
        monkeypatch.setattr(shop.shell, "sparks", lambda: [{"id": n.lower(), "name": n, "ssh": "Spark4Asus" if n == "Spark4" else n} for n in NAMES])
        monkeypatch.setattr(shop, "status", lambda: self.told)
        self.facet._ask = lambda host, timeout=0: self.posts.get(host)
        hub.placement._run = self.run
        hub.placement._update(location="sparks", node={"name": "Spark3", "ssh": "Spark3"}, urls=URLS)

    def run(self, argv, **kw):
        self.calls.append(argv)
        if argv[1] == "-G":
            return subprocess.CompletedProcess(argv, 0, f"user me\nhostname {HOSTS[argv[2]]}\n".encode(), b"")
        alias, command = argv[-2], argv[-1]
        there = self.ssh[alias]
        if there is None:
            return subprocess.CompletedProcess(argv, 255, b"", b"connect timed out")
        if "nvidia-smi" in command:
            return subprocess.CompletedProcess(argv, 0, f"gpu 41, 7, [N/A]\nmem {128 * GB} {120 * GB}\n".encode(), b"")
        return subprocess.CompletedProcess(argv, 0, "\n".join(f"{app} {said}" for app, said in there.items() if f"echo {app} " in command).encode(), b"")

    def read(self):
        self.hub.placement._refresh_remote_health()
        self.facet._seen = self.facet.read()
        return {s["id"]: s for s in self.facet.view()["sparks"]}


@pytest.fixture
def house(tmp_path, monkeypatch):
    hub = make_hub(tmp_path, extra_apps=["hermes", "prometheus"])
    yield House(hub, monkeypatch)
    hub.close()


def test_every_spark_with_what_prometheus_measures(house):
    house.ssh["Spark3"] = dict(UP)
    house.told = {"sparks": [{"id": n.lower(), "name": n, "online": n != "Spark4", "mode": "workshop" if n == "Spark1" else "free", "temp_c": 40.0, "gpu": 3.0, "cpu": 1.0, "power_w": 5.0, "agents": 2,
                              "model": {"title": "DeepSeek"} if n == "Spark2" else None, "memory": {"used": 5 * GB, "total": 128 * GB}} for n in NAMES]}
    seen = house.read()
    assert [s["on"] for s in seen.values()] == [True, True, True, False]
    assert seen["spark1"]["mode"] == "workshop" and seen["spark1"]["agents"] == 2 and seen["spark2"]["model"] == "DeepSeek" and seen["spark3"]["memory"]["used"] == 5 * GB
    assert seen["spark3"]["carries"] == ["Faustus", "Hermes", "Prometheus"] and seen["spark1"]["carries"] == []
    assert not any("nvidia-smi" in c[-1] for c in house.calls)                     # nobody is asked twice


def test_another_spark_went_on_while_theirs_is_off(house):
    house.ssh.update(Spark3=None, Spark2={"faustus": "inactive 200", "hermes": "inactive 200"})
    house.posts = {HOSTS["Spark1"]: post("Spark1", "stand", "Spark1", n=4), HOSTS["Spark2"]: post("Spark2", "stand", "Spark2"), HOSTS["Spark4Asus"]: post("Spark4", "witness", "Spark2")}
    monkey = house.hub.facet("workshop")
    monkey.status = lambda: pytest.fail("Prometheus lives on the Spark that is off: it is not waited for")
    seen = house.read()
    assert [s["on"] for s in seen.values()] == [True, True, False, True]
    assert seen["spark2"]["carries"] == ["Faustus", "Hermes"] and seen["spark3"]["carries"] == []
    assert seen["spark2"]["temp_c"] == 41 and seen["spark2"]["gpu"] == 7 and "power_w" not in seen["spark2"] and seen["spark2"]["memory"] == {"used": 8 * GB, "total": 128 * GB}
    faustus, prometheus = house.hub.placement.remote_app("faustus"), house.hub.placement.remote_app("prometheus")
    assert faustus["state"] == "running" and faustus["where"] == "Spark2"
    assert prometheus["state"] == "down" and prometheus["where"] == "Spark3"
    relay = house.hub.placement.remote_health()["relay"]
    assert relay["holder"] == "Spark2" and relay["home"] == "Spark3" and relay["home_on"] is False and "ssh" not in relay
    snapshot = house.hub.snapshot()
    assert snapshot["faustus"]["where"] == "Spark2" and snapshot["faustus"]["remote_state"] == "running" and len(snapshot["sparks"]["sparks"]) == 4


def test_its_own_spark_is_back_and_passes_on_what_arrives(house):
    house.ssh.update(Spark3={"faustus": "inactive 200", "hermes": "inactive 200", "prometheus": "active 200"}, Spark2={"faustus": "inactive 200", "hermes": "inactive 200"})
    door = {"ok": True, "url": "https://spark2.example.invalid"}
    house.posts = {HOSTS["Spark3"]: post("Spark3", "home", "Spark2", door=door), HOSTS["Spark2"]: post("Spark2", "stand", "Spark2", door=door)}
    seen = house.read()
    assert seen["spark2"]["carries"] == ["Faustus", "Hermes"] and seen["spark3"]["carries"] == ["Prometheus"]
    assert house.hub.placement.remote_app("hermes")["url"] == URLS["hermes"]                       # the usual address works again
    assert house.hub.placement.remote_health()["relay"]["home_on"] is True
    house.ssh["Spark3"] = None
    house.posts.pop(HOSTS["Spark3"])
    house.read()
    assert house.hub.placement.remote_app("hermes")["url"] == "https://spark2.example.invalid:5221/products/"      # off: the one that went on has its own
    assert house.hub.placement.remote_app("faustus")["url"] == "https://spark2.example.invalid"


@pytest.mark.parametrize(("term", "answer", "state"), [
    ({"ready": None}, "inactive 000", "starting"), ({}, "inactive 000", "down"), ({"failed": True, "ready": None}, "inactive 000", "down")])
def test_what_is_said_while_it_does_not_answer_there(house, term, answer, state):
    house.ssh.update(Spark3=None, Spark2={"faustus": answer, "hermes": answer})
    house.posts = {HOSTS["Spark2"]: post("Spark2", "stand", "Spark2", **term)}
    house.read()
    assert house.hub.placement.remote_app("faustus")["state"] == state


@pytest.mark.parametrize("holder", ["Spark3", "-"])
def test_nothing_changes_while_its_own_is_in_charge_or_the_relay_rests(house, holder):
    house.ssh["Spark3"] = dict(UP)
    house.posts = {HOSTS["Spark3"]: post("Spark3", "home", holder)}
    house.read()
    assert "relay" not in house.hub.placement.remote_health()
    assert house.hub.placement.remote_app("faustus")["where"] == "Spark3" and house.hub.placement.remote_app("faustus")["state"] == "running"


def test_a_hub_without_sparks_asks_nobody(tmp_path, monkeypatch):
    hub = make_hub(tmp_path)
    try:
        monkeypatch.setattr(hub.facet("workshop").shell, "sparks", lambda: [])
        monkeypatch.setattr(mod.threading, "Thread", lambda *a, **k: pytest.fail("nobody to ask"))
        assert hub.facet("sparks").view() == {"ok": True, "checked": None, "sparks": []}
    finally:
        hub.close()


def test_the_answers_are_read_as_they_come():
    assert mod.parse_measure("gpu [N/A], 5, 12.5\nmem 100 40\n") == {"gpu": 5.0, "power_w": 12.5, "memory": {"used": 60.0, "total": 100.0}}
    assert mod.parse_measure("") == {}
    assert Placement._parse_health("faustus inactive 200", ("faustus",))["faustus"]["healthy"] is True
    assert mod.SparksFacet.key("Spark 3") == mod.SparksFacet.key("spark-3") == "spark3"


pytest.importorskip("playwright")
from .test_waiting_browser import page                                             # noqa: E402,F401 - the fixture


def test_home_shows_a_line_for_each_spark_and_where_faustus_is(house, page, tmp_path):  # noqa: F811
    house.ssh.update(Spark3=None, Spark2={"faustus": "inactive 200", "hermes": "inactive 200"})
    house.posts = {HOSTS[a]: post(a, "stand", "Spark2") for a in ("Spark1", "Spark2")}
    house.read()
    house.hub.placement._refresh_remote_health = lambda: None
    house.facet._refresh = lambda: None
    server = serve(house.hub)
    try:
        page.goto(ui_url(house.hub, "/#hub/home"))
        home = page.locator(".hub-home-status:not(.hub-system-overview)")
        rows = home.locator(".hub-tile-sparks .hub-spark")
        rows.nth(3).wait_for()
        assert rows.count() == 4 and home.locator(".hub-tile-sparks .hub-tile-state").inner_text() == "3 de 4 encendidas"
        says = rows.locator(".hub-spark-says").all_inner_texts()
        assert says == ["Libre", "Faustus y Hermes", "Apagada o sin red", "Libre"]
        assert "41 °C" in rows.nth(1).inner_text() and "8/128 GiB" in rows.nth(1).inner_text() and "°C" not in rows.nth(2).inner_text()
        tile = home.locator(".hub-tile-faustus")
        assert "En marcha en Spark 2" in tile.inner_text() and "Faustus y Hermes están en la Spark 2 desde las" in tile.inner_text() and "La Spark 3 está apagada: para abrirlos desde aquí hay que encenderla." in tile.inner_text()
        assert tile.get_by_role("link", name="Abrir").count() == 0 and "spark3.example" not in tile.inner_text()          # an address that answers nobody is not offered
        assert home.locator(".hub-tile-faustus.is-running").count() == 1
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            home.screenshot(path=str(tmp_path / f"sparks-{width}.png"))
        assert page.problems == []
    finally:
        server.shutdown()
        server.server_close()


def test_the_workshop_is_in_the_menu_of_who_has_sparks(house, page, monkeypatch):  # noqa: F811
    house.facet._refresh = lambda: None
    house.hub.placement._refresh_remote_health = lambda: None
    server = serve(house.hub)
    try:
        page.goto(ui_url(house.hub, "/#hub/home"))
        item = page.locator('#hub-navigation a[href="#hub/workshop"]')
        item.wait_for()
        assert item.inner_text().strip() == "Taller"
        item.click()
        page.locator("#tab-workshop").wait_for()
        assert page.locator("#hub-page-title").inner_text() == "Taller" and item.get_attribute("aria-current") == "page"
        assert page.locator("#hub-breadcrumb").is_hidden() and page.locator("#hub-context-tools").is_hidden()
        page.reload()                                                     # at once, without waiting for the first reading
        item.wait_for()
        page.locator('#hub-navigation a[href="#hub/system"]').click()
        page.locator(".hub-local-nav").wait_for()
        assert page.locator('.hub-local-nav a[href="#hub/workshop"]').count() == 0          # it is in one place
        monkeypatch.setattr(house.hub.facet("workshop").shell, "sparks", lambda: [])
        house.hub.placement._update(location="pc", node=None)
        monkeypatch.setattr(house.hub.placement, "_placement_nodes", lambda current: {})
        house.hub.invalidate_snapshot()
        page.reload()
        item.wait_for(state="detached", timeout=20000)
        page.locator('.hub-local-nav a[href="#hub/workshop"]').wait_for()                    # without Sparks its page is still reached from System
        assert page.problems == []
    finally:
        server.shutdown()
        server.server_close()


def test_the_card_says_what_each_workshop_is_on(house, page):  # noqa: F811
    def work(pieces, late=False, waiting=40.0):
        return {"pieces": pieces, "running": 0, "queued": 0, "last": None, "waiting_s": waiting, "late": late}

    house.ssh["Spark3"] = dict(UP)
    house.told = {"sparks": [{"id": n.lower(), "name": n, "online": True, "mode": m, "temp_c": 45.0, "gpu": 0.0, "cpu": c, "power_w": 5.0, "agents": a, "model": None,
                              "memory": {"used": 5 * GB, "total": 128 * GB}, "work": w} for n, m, c, a, w in (
        ("Spark1", "workshop", 0.4, 0, work(["Aurora"], True, 1500.0)), ("Spark2", "workshop", 41.2, 1, work(["Boomer", "Sandy"])), ("Spark3", "free", 3.0, 0, work([])), ("Spark4", "workshop", 1.0, 0, None))]}
    house.read()
    house.hub.placement._refresh_remote_health = lambda: None
    house.facet._refresh = lambda: None
    server = serve(house.hub)
    try:
        page.goto(ui_url(house.hub, "/#hub/home"))
        rows = page.locator(".hub-home-status:not(.hub-system-overview) .hub-tile-sparks .hub-spark")
        rows.nth(3).wait_for()
        says = rows.locator(".hub-spark-says").all_inner_texts()
        assert [s.split("Prometheus")[-1].strip(" ·") for s in says] == ["Taller · 25 min sin trabajo", "Taller · 1 agente · Boomer, Sandy", "", "Taller"]
        assert rows.locator(".is-late").count() == 1 and "CPU 41 %" in rows.nth(1).inner_text() and "GPU 0 %" in rows.nth(1).inner_text()
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate("document.documentElement.scrollWidth") <= width
        assert page.problems == []
    finally:
        server.shutdown()
        server.server_close()
