"""Screens: a monitor is known by itself, a mode places its scene, what the person moved stays, and what was on a monitor
that disappears comes back with it. The monitors are the simulated layer; the Hub is a real one."""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from hoard_link.hub import screens_plan as sp
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub
from hoard_link.hub.screens import ScreensFacet
from hoard_link.hub.screens_layer import MAX, MIN, Layer, Monitor, SimLayer, parse_edid, parse_keys
from hoard_link.hub.screens_views import day, desk as desk_view
from hoard_link.hub.server import make_server
from hoard_link.hub.waiting import row

from ._hub_fakes import ui_headers
from .conftest import free_port, write_manifest
from .test_hub_and_server import _http


def mon(handle, edid, port, rect, *, primary=False, mm=(527, 296), label="Modelo", bar=48):
    return Monitor(handle, edid, port, label, rect, (rect[0], rect[1], rect[2], rect[3] - bar), 1.0, mm, primary)


def desk():
    """Two rows of two and an upright one at each side, two of them the same model."""
    return [mon("D5", "AAA-0001-11", "p49", (-1080, -968, 1080, 1920), mm=(296, 527), label="Vertical A"),
            mon("D2", "BBB-0002-21", "p54", (0, -1080, 1920, 1080)),
            mon("D3", "CCC-0003", "p58", (0, 0, 1920, 1080), primary=True, label="Central"),
            mon("D4", "BBB-0002-22", "p56", (1920, -1080, 1920, 1080)),
            mon("D1", "DDD-0004", "p52", (1920, 0, 1920, 1080), label="Ancha"),
            mon("D6", "EEE-0005", "p20", (3840, -968, 1080, 1920), mm=(296, 527), label="Vertical B")]


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr("hoard_link.hub.screens.system_layer", Layer)          # its own facet does not look at the monitors of this computer
    for app_id in ("writer", "vulcan", "kafka", "baird"):
        write_manifest(tmp_path / "apps" / app_id, app_id, free_port())
    h = Hub(HubConfig(port=free_port(), data_dir=str(tmp_path / "data"), roots=[str(tmp_path / "apps")], icon_dirs=[], faustus_urls=["http://127.0.0.1:1"],
                      jobs_enabled=False, language="es"))
    yield h
    h.close()


class Desk:
    """The facet over a simulated desk, with a clock moved by hand."""

    def __init__(self, hub, monitors=None):
        self.hub, self.now = hub, datetime(2026, 12, 22, 12, 0).timestamp()
        self.layer = SimLayer(monitors or desk())
        self.f = ScreensFacet(hub, layer=self.layer, clock=lambda: self.now)
        self.f._see()
        self.f.turned_on()
        self.id = {m["label"]: m["id"] for m in self.f.monitors()}

    def pass_(self, seconds):
        for _ in range(int(seconds / 2) or 1):
            self.now += 2
            self.f.tick()

    def rect(self, what):
        return self.f._own(self.layer.windows())[what].rect

    def handle(self, what):
        return self.f._own(self.layer.windows())[what].handle

    def by(self, words):
        return self.f.find_monitor(words)[0]["id"]


# -- which monitor is which
def test_a_monitor_is_known_by_itself_and_not_by_its_number():
    known = {}
    ids = sp.identify(desk(), known)
    known = {ids[m.handle]: {"edid": m.edid, "port": m.port, "rect": list(m.rect)} for m in desk()}
    # another day: other numbers, another place, and the two equal ones on each other's cable
    later = [replace(m, handle=f"X{n}", rect=(m.rect[0] + 100, *m.rect[1:]), port={"p54": "p56", "p56": "p54"}.get(m.port, m.port)) for n, m in enumerate(reversed(desk()))]
    again = sp.identify(later, known)
    assert {m.edid: again[m.handle] for m in later} == {m.edid: ids[m.handle] for m in desk()}


def test_equal_monitors_without_a_serial_are_told_apart_by_their_cable():
    a, b = mon("D1", "BBB-0002", "p1", (0, 0, 1920, 1080)), mon("D2", "BBB-0002", "p2", (1920, 0, 1920, 1080))
    known = {"m1": {"edid": "BBB-0002", "port": "p1", "rect": [0, 0, 1920, 1080]}, "m2": {"edid": "BBB-0002", "port": "p2", "rect": [1920, 0, 1920, 1080]}}
    assert sp.identify([replace(b, handle="D1"), replace(a, handle="D2")], known) == {"D1": "m2", "D2": "m1"}
    assert sp.identify([replace(b, handle="D9")], known) == {"D9": "m2"}
    assert sp.identify([a, b, mon("D3", "BBB-0002", "p3", (3840, 0, 1920, 1080))], known)["D3"] == "m3"


def test_a_person_points_at_a_monitor(hub):
    d = Desk(hub)
    assert [m["place"]["es"] for m in d.f.monitors()] == ["Vertical izquierda", "Arriba izquierda", "Abajo izquierda", "Arriba derecha", "Abajo derecha", "Vertical derecha"]
    assert d.by("la vertical de la derecha") == d.id["Vertical B"] and d.by("arriba a la izquierda") == "m2" and d.by("principal") == d.id["Central"]
    assert d.f.save_monitor({"id": "m2", "name": "La del café"})["monitor"]["name"] == "La del café" and d.by("la del cafe") == "m2"
    several = d.f.find_monitor("izquierda")[1]
    assert several["status"] == 409 and len(several["monitors"]) == 3
    assert d.f.find_monitor("cocina")[1]["status"] == 404


def test_edid_and_keys():
    raw = bytearray(128)
    raw[:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
    raw[8:10] = ((7 << 10) | (19 << 5) | 13).to_bytes(2, "big")
    raw[10:12], raw[21], raw[22] = (0x5BBF).to_bytes(2, "little"), 60, 34
    raw[54], raw[66], raw[67], raw[68] = 1, 597 & 255, 336 & 255, (597 >> 8) << 4 | (336 >> 8)
    raw[75], raw[77:90] = 0xFC, b"ULTRAGEAR\n   "
    raw[93], raw[95:108] = 0xFF, b"105NTAB1C\n   "
    assert parse_edid(bytes(raw)) == {"id": "GSM-5BBF-105NTAB1C", "serial": "105NTAB1C", "name": "ULTRAGEAR", "mm": (597, 336)}
    assert parse_edid(b"") == {}
    assert parse_keys("Ctrl+Alt+P") == (3, 80) and parse_keys("P") is None and parse_keys("Ctrl+ñ") is None and parse_keys("win+F13") == (8, 0x7C)


# -- scenes
def test_a_mode_changes_only_the_monitors_it_names(hub):
    d = Desk(hub)
    assert d.f.save({"mode": "todo", "monitors": {"m1": ["dia"], "m2": ["mapa"], "m4": ["sparks"]}, "wait": True})["saved"] == "todo"
    assert d.f.save({"mode": "escribir", "monitors": {"m2": ["negro"], "m3": [{"what": "app:writer"}]}})["ok"]
    assert {p["monitor"]: p["view"] for p in d.f.panels()} == {"m1": "dia", "m2": "mapa", "m4": "sparks"}
    assert {k: [i["what"] for i in v] for k, v in d.f.held("escribir").items()} == {"m1": ["dia"], "m2": ["negro"], "m4": ["sparks"], "m3": ["app:writer"]}
    assert d.f.save({"mode": "escribir", "monitors": {"m2": None}})["ok"] and "m2" not in d.f._state["scenes"]["escribir"]
    assert d.f.save({"mode": "nadie", "monitors": {}})["status"] == 404
    assert "unknown" in d.f.save({"mode": "todo", "monitors": {"m1": ["tostadora"]}})["error"]
    again = ScreensFacet(hub, layer=d.layer)
    assert again._state["scenes"] == d.f._state["scenes"] and len(again._state["monitors"]) == 6


def test_entering_a_mode_opens_and_places_its_windows_and_leaving_brings_the_rest_back(hub):
    d = Desk(hub)
    d.f.save({"mode": "todo", "monitors": {"m5": [{"what": "app:kafka", "area": "left"}, {"what": "app:vulcan", "area": "right"}], "m1": ["dia"]}, "wait": True})
    assert d.rect("app:kafka") == (1920, 0, 960, 1032) and d.rect("app:vulcan") == (2880, 0, 960, 1032)
    d.f.save({"mode": "escribir", "monitors": {"m5": [{"what": "app:writer"}]}})
    res = d.f.place("escribir", wait=True)
    assert res["last"]["opened"] == ["app:writer"] and sorted(res["last"]["minimized"]) == ["app:kafka", "app:vulcan"] and res["last"]["errors"] == []
    assert d.rect("app:writer") == (1920, 0, 1920, 1032)
    res = d.f.place("todo", wait=True)
    assert sorted(res["last"]["moved"]) == ["app:kafka", "app:vulcan"] and res["last"]["minimized"] == ["app:writer"]


def test_the_mode_facet_moves_the_screens(hub):
    d = Desk(hub)
    d.f._thread = threading.current_thread()
    d.f.save({"mode": "trabajo", "monitors": {"m1": ["dia"]}})
    off = hub.events.subscribe(d.f._on_event)
    try:
        assert d.f.panels() == []
        d.f._mode = lambda: "trabajo"
        hub.events.emit("hub.mode.changed", {"from": "todo", "to": "trabajo", "by": "person"})
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not d.f.panels():
            time.sleep(.02)
        assert [p["view"] for p in d.f.panels()] == ["dia"]
    finally:
        off()


# -- the person's hand
def test_a_window_moved_by_hand_stays_until_it_is_asked_back(hub):
    d = Desk(hub)
    d.f.save({"mode": "todo", "monitors": {"m2": [{"what": "app:kafka"}]}, "wait": True})
    d.pass_(6)
    d.layer.drag(d.handle("app:kafka"), (300, 300, 900, 600))
    d.pass_(6)
    step = d.f.plan()["steps"][0]
    assert step["do"] == "stay" and step["why"] == "hand"
    d.f.place(wait=True, by="mode")
    assert d.rect("app:kafka") == (300, 300, 900, 600)
    d.f.place(wait=True, force=True)
    assert d.rect("app:kafka") == (0, -1080, 1920, 1032)
    d.pass_(6)
    assert d.f._state["hand"] == {}
    # maximised in its own monitor is its own place; closed and opened again, it goes to it
    d.layer.drag(d.handle("app:kafka"), (0, -1080, 1920, 1032), MAX)
    d.pass_(6)
    assert d.f._state["hand"] == {} and d.f.plan()["steps"][0]["do"] == "keep"


def test_how_it_is_now_can_be_kept(hub):
    d = Desk(hub)
    d.f.save({"mode": "todo", "monitors": {"m1": ["dia"], "m2": [{"what": "app:kafka"}]}, "wait": True})
    d.pass_(6)
    d.layer.drag(d.handle("app:kafka"), (1920, 516, 1920, 516))
    d.layer.open("blender.exe", "Pieza", rect=(3840, -968, 1080, 936))
    d.pass_(6)
    d.f.save({"mode": "todo", "now": True, "programs": True, "wait": True})
    assert d.f._state["scenes"]["todo"] == {"m1": [{"what": "dia", "as": "ambient", "area": "full"}], "m5": [{"what": "app:kafka", "as": "window", "area": "bottom"}],
                                           "m6": [{"what": "programa:blender.exe", "as": "window", "area": "top"}]}
    assert d.f._state["hand"] == {} and [s["do"] for s in d.f.plan()["steps"]] == ["show", "keep", "keep"]


def test_undo_puts_every_window_where_it_was(hub):
    d = Desk(hub)
    kafka, blender = d.layer.open("hoard:kafka", "Kafka", rect=(100, 100, 800, 600)), d.layer.open("blender.exe", "Pieza", rect=(50, 50, 640, 480))
    d.f.show({"what": "Kafka", "monitor": "vertical derecha", "wait": True})
    assert d.rect("app:kafka") == (3840, -968, 1080, 1872) and d.f.view()["monitors"][5]["from"] == "now"
    assert d.f.undo()["moved"] == 1
    assert {w.handle: w.rect for w in d.layer.windows()} == {kafka: (100, 100, 800, 600), blender: (50, 50, 640, 480)}
    assert d.f.held() == {} and d.f.undo()["status"] == 409


def test_what_is_put_for_a_while_ends_with_the_mode(hub):
    d = Desk(hub)
    d.f.save({"mode": "todo", "monitors": {"m1": ["dia"]}, "wait": True})
    d.f.show({"what": "mapa", "monitor": "m1", "wait": True})
    assert [p["view"] for p in d.f.panels()] == ["mapa"]
    d.f.show({"what": "sparks", "monitor": "m1", "area": "bottom", "wait": True})
    d.f.show({"what": "dia", "monitor": "m1", "area": "top", "wait": True})
    assert [(p["view"], tuple(p["rect"])) for p in d.f.panels()] == [("sparks", (-1080, -32, 1080, 936)), ("dia", (-1080, -968, 1080, 936))]
    d.f._on_event({"id": 1, "type": "hub.mode.changed", "data": {}})
    assert d.f.held() == {"m1": [{"what": "dia", "as": "ambient", "area": "full"}]}


# -- monitors that go and come
def test_nothing_is_lost_when_a_monitor_disappears(hub):
    d = Desk(hub)
    d.f.save({"mode": "todo", "monitors": {"m2": [{"what": "app:kafka"}], "m6": ["mapa"]}, "wait": True})
    pieza = d.layer.open("blender.exe", "Pieza", rect=(3900, -900, 900, 700))
    grande = d.layer.open("code.exe", "Código", rect=(0, -1080, 1920, 1032))
    d.layer.drag(grande, (0, -1080, 1920, 1032), MAX)
    d.pass_(8)
    up, side = d.layer.unplug("D2"), d.layer.unplug("D6")
    d.pass_(10)
    assert [p["monitor"] for p in d.f.panels()] == []                       # its view waits with it
    waits = {m["label"]: [w["title"] for w in m["waiting"]] for m in d.f.view()["monitors"] if m["waiting"]}
    assert waits == {"Modelo": ["Kafka's Hoard", "Código"], "Vertical B": ["Pieza"]}
    assert all(any(sp.overlap(w.rect, m.rect) for m in d.layer.monitors()) for w in d.layer.windows())
    assert d.f._state["hand"] == {}                                          # Windows moved it, not the person
    d.layer.plug(replace(side, handle="D9"))
    d.pass_(10)
    assert next(w for w in d.layer.windows() if w.handle == pieza).rect == (3900, -900, 900, 700)
    assert [p["view"] for p in d.f.panels()] == ["mapa"]
    d.layer.plug(replace(up, handle="D7"))
    d.pass_(10)
    back = next(w for w in d.layer.windows() if w.handle == grande)
    assert back.state == MAX and d.rect("app:kafka") == (0, -1080, 1920, 1032) and d.f._state["waiting"] == {}


def test_a_window_taken_elsewhere_while_its_monitor_was_off_stays_there(hub):
    d = Desk(hub)
    pieza = d.layer.open("blender.exe", "Pieza", rect=(3900, -900, 900, 700))
    d.pass_(8)
    side = d.layer.unplug("D6")
    d.pass_(10)
    d.layer.drag(pieza, (2000, 100, 1000, 800))
    d.pass_(8)
    d.layer.plug(side)
    d.pass_(10)
    assert next(w for w in d.layer.windows() if w.handle == pieza).rect == (2000, 100, 1000, 800)


def test_the_whole_desk_asleep_and_awake(hub):
    """Monitors on DisplayPort disappear one by one when they sleep, and each time the system piles up the windows."""
    d = Desk(hub)
    rects = {d.layer.open("a.exe", "A", rect=(3900, -900, 900, 700)): (3900, -900, 900, 700), d.layer.open("b.exe", "B", rect=(2000, 100, 1000, 800)): (2000, 100, 1000, 800),
             d.layer.open("c.exe", "C", rect=(100, 100, 1000, 800)): (100, 100, 1000, 800)}
    d.pass_(8)
    gone = [d.layer.unplug(h) for h in ("D6", "D1", "D4", "D2", "D5")]
    d.pass_(10)
    for m in gone[::-1]:
        d.layer.plug(m)
        d.pass_(2)
    d.pass_(10)
    assert {w.handle: w.rect for w in d.layer.windows()} == rects


def test_a_monitor_that_turns_or_moves_takes_its_windows_along(hub):
    d = Desk(hub)
    d.f.save({"mode": "todo", "monitors": {"m1": [{"what": "app:kafka", "area": "top"}]}, "wait": True})
    loose = d.layer.open("a.exe", "A", rect=(100, 100, 800, 600))
    d.pass_(8)
    # the upright one lies down, and another monitor becomes the main one: every coordinate changes
    d.layer._monitors = [replace(m, rect=(m.rect[0] - 1920, *m.rect[1:]), work=(m.work[0] - 1920, *m.work[1:]), primary=m.handle == "D1") for m in d.layer._monitors]
    turned = next(m for m in d.layer._monitors if m.handle == "D5")
    d.layer._monitors[d.layer._monitors.index(turned)] = replace(turned, rect=(-3840, -968, 1920, 1080), work=(-3840, -968, 1920, 1032))
    d.pass_(14)
    assert d.rect("app:kafka") == (-3840, -968, 1920, 516) and d.f._state["hand"] == {}
    assert next(w for w in d.layer.windows() if w.handle == loose).rect == (-1820, 100, 800, 600)


def test_another_computers_monitors_are_left_alone(hub):
    d = Desk(hub)
    d.f.save({"mode": "todo", "monitors": {"m2": [{"what": "app:kafka"}]}, "wait": True})
    before = d.f._state["monitors"]
    d.layer.is_remote = True
    d.layer._monitors = [mon("R", "", "", (0, 0, 1366, 768), primary=True)]
    d.layer.moves.clear()
    d.pass_(20)
    assert d.f.place(wait=True)["last"]["errors"] == [{"what": "", "why": "remote"}] and d.layer.moves == [] and set(d.f._state["monitors"]) == set(before)


# -- turning on
def test_turning_on_places_everything_and_a_restart_of_the_hub_moves_nothing(hub):
    d = Desk(hub)
    d.f.save({"mode": "todo", "monitors": {"m1": ["dia"], "m2": [{"what": "app:kafka"}], "m5": [{"what": "camara", "as": "window"}]}, "wait": True})
    d.pass_(6)
    d.layer.drag(d.handle("app:kafka"), (300, 300, 900, 600))
    d.pass_(6)
    second = ScreensFacet(hub, layer=d.layer, clock=lambda: d.now)
    second._see()
    second.turned_on()
    time.sleep(.2)
    assert d.rect("app:kafka") == (300, 300, 900, 600) and "app:kafka" in second._state["hand"] and [p["view"] for p in second.panels()] == ["dia"]
    # the computer has been off: other windows, none open
    d.layer.booted += 9000
    for w in d.layer.windows():
        d.layer.shut(w.handle)
    third = ScreensFacet(hub, layer=d.layer, clock=lambda: d.now)
    third._see()
    third.turned_on()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and (third._applying or not third._last):
        time.sleep(.02)
    assert third._last["opened"] == ["app:kafka"] and third._last["stay"] == [{"what": "camara", "monitor": "m5", "why": "by_hand"}]   # its device is only opened by the person


def test_without_scenes_nothing_happens(hub):
    d = Desk(hub)
    d.layer.open("a.exe", "A")
    d.f._on_event({"id": 1, "type": "hub.mode.changed", "data": {}})
    d.pass_(10)
    assert d.layer.moves == [] and d.f.panels() == []
    d.f._keys()
    pressed = []
    d.f._pressed = pressed.append
    d.layer.press("place")
    assert pressed == []                                                       # no key is taken before there is something to place
    d.f.save({"mode": "todo", "monitors": {"m1": ["dia"]}, "wait": True})
    d.layer.press("place")
    assert pressed == ["place"]


# -- light
def test_the_light_follows_the_night_and_who_is_there(hub):
    s = sp.DEFAULTS
    at = lambda h, m, idle=0: sp.light(datetime(2026, 12, 22, h, m), idle, s)
    assert at(12, 0)["level"] == 1 and at(12, 0, 3600) == {"level": .5, "night": 0, "why": "away"}
    assert at(22, 45)["level"] == pytest.approx(.68, abs=.01) and at(3, 0) == {"level": .35, "night": 1, "why": "night"}
    assert at(3, 0, 900) == {"level": 0, "night": 1, "why": "nobody"} and at(7, 45)["why"] == "night" and at(8, 0)["level"] == 1
    d = Desk(hub)
    seq = d.f._seq
    d.pass_(10)
    assert d.f._seq == seq                                                     # nothing new, nobody is woken
    d.f.dark()
    assert d.f.panel("m1.0")["light"]["level"] == 0 and d.f._seq > seq
    d.f.dark()
    d.f.save_monitor({"id": "m1", "dim": False})
    d.now = datetime(2026, 12, 23, 3, 0).timestamp()
    d.f.tick()
    assert d.f.panel("m1.0")["light"]["level"] == 1 and d.f.panel("m2.0")["light"]["level"] == .35


def test_letters_are_measured_in_minutes_of_arc():
    small, big = {"rect": [0, 0, 1920, 1080], "mm": [527, 296]}, {"rect": [0, 0, 3840, 2160], "mm": [1210, 680]}
    assert sp.minute_of_arc(small, 200) == pytest.approx(2.12, abs=.01) and sp.minute_of_arc(small, 70) == pytest.approx(.74, abs=.01)
    assert sp.minute_of_arc(big, 300) == pytest.approx(2.77, abs=.01) and sp.minute_of_arc({"rect": [0, 0, 1920, 1080], "mm": [0, 0]}, 200) > 1.5


# -- HTTP and tools
def test_over_http_and_with_the_tools(hub):
    d = Desk(hub)
    hub.facets = [d.f if f.id == "screens" else f for f in hub.facets]
    hub._facets_by_id["screens"] = d.f
    server = make_server(hub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = hub.config.url
    try:
        assert _http(url + "/api/screens")[0] == 401
        ui = ui_headers(hub)
        status, body = _http(url + "/api/screens/save", {"mode": "todo", "monitors": {"vertical izquierda": ["dia"]}, "wait": True}, headers=ui)
        assert status == 200 and body["monitors"][0]["items"][0]["name"] == "El día"
        status, panel = _http(url + "/api/screens/panel?key=m1.0", headers=ui)
        assert panel["here"] and panel["view"] == "dia" and panel["lang"] == "es" and panel["arc"] > 1
        # a page waits without asking again, and is told when something it cares for goes through the bus
        got = []
        waiter = threading.Thread(target=lambda: got.append(_http(f"{url}/api/screens/panel?key=m1.0&seq={panel['seq']}&since={panel['since'] or 1}&wait=20&events=kafka.*", headers=ui)))
        waiter.start()
        time.sleep(.3)
        d.f._on_event({"id": 10 ** 6, "type": "links.saved"})
        time.sleep(.2)
        assert not got
        d.f._on_event({"id": 10 ** 6 + 1, "type": "kafka.document.changed"})
        waiter.join(5)
        assert got and got[0][1]["fresh"] is True
        assert _http(url + "/api/screens/plan?mode=todo", headers=ui)[1]["steps"][0]["do"] == "show"
        assert _http(url + "/api/screens/suggest", headers=ui)[1]["monitors"]["m1"][0]["what"] == "dia"
        assert _http(url + "/api/screens/settings", {"night": {"start": "25:00"}}, headers=ui)[0] == 400
        assert _http(url + "/api/screens/settings", {"night": {"start": "23:00"}, "shortcuts": {"dark": ""}}, headers=ui)[1]["settings"]["night"]["start"] == "23:00"
    finally:
        server.shutdown()
        server.server_close()
    tools = d.f.handlers()
    assert {t["name"] for t in ScreensFacet.tools()} == set(tools)
    shown = tools["hub_screens_show"]({"monitor": "arriba derecha", "what": "Kafka"})
    assert shown["ok"] and shown["item"] == {"what": "app:kafka", "as": "window", "area": "full"} and d.rect("app:kafka")[0] == 1920
    assert tools["hub_screens_show"]({"monitor": "arriba", "what": "mapa"})["status"] == 409
    assert tools["hub_screens_place"]({"dry_run": True})["steps"] and tools["hub_screens_place"]({"undo": True})["ok"]
    assert tools["hub_screens_save"]({"monitor": {"id": "m4", "name": "Taller", "distance_cm": 120}})["monitor"]["distance_cm"] == 120
    assert tools["hub_screens_show"]({"monitor": "taller", "what": "negro", "save": True})["scenes"]["todo"]["m4"][0]["what"] == "negro"
    assert tools["hub_screens_show"]({"monitor": "taller", "clear": True, "save": True})["scenes"]["todo"].get("m4", []) == []
    assert MIN and tools["hub_screens"]({})["mode"] == "todo"


def test_a_view_goes_to_its_place_and_below_the_rest_once(hub, monkeypatch):
    d = Desk(hub)
    main = d.id["Central"]
    d.f.save({"mode": "todo", "monitors": {main: ["dia"]}, "wait": True})
    panel = d.f.panels()[0]
    d.layer.open("hoard:_panels", panel["title"])
    view = next(w.handle for w in d.layer.windows() if w.title == panel["title"])
    asked = []
    real = d.f._panel_windows
    monkeypatch.setattr(d.f, "_panel_windows", lambda windows: asked.append(1) or real(windows))
    d.pass_(8)
    assert d.layer._bottom == [view] and next(w for w in d.layer.windows() if w.handle == view).rect == tuple(panel["rect"])
    before = len(asked)
    d.pass_(40)
    assert len(asked) == before                                       # still, it asks Windows for nothing else
    d.layer.place(view, (10, 10, 400, 300))
    d.pass_(8)
    assert next(w for w in d.layer.windows() if w.handle == view).rect == tuple(panel["rect"]) and d.layer._bottom == [view, view]


def test_the_day_shows_what_goes_on_now_and_tomorrow_with_its_hour(hub):
    book = hub.facet("today").book
    now = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)

    def at(hours, title, lasts=None, **more):
        start = now + timedelta(hours=hours)
        book.create({"title": title, "start": start.isoformat(), **({"end": (start + timedelta(hours=lasts)).isoformat()} if lasts else {}), **more})

    at(-2, "Taller", 3)
    at(-2, "Terminada", 1)
    at(-.25, "Llamada")
    at(-1, "Paseo")
    at(3, "Dentista", 1)
    at(21, "Tren", 2)
    book.create({"title": "Fiesta", "start": (now.date() - timedelta(days=1)).isoformat(), "end": (now.date() + timedelta(days=1)).isoformat(), "all_day": True})
    events = {e["title"]: e for e in day(hub, {}, now.timestamp())["events"]}
    assert list(events) == ["Fiesta", "Taller", "Llamada", "Dentista", "Tren"]
    assert events["Fiesta"]["at"] is None and not events["Fiesta"]["tomorrow"]
    assert events["Taller"]["until"] == (now + timedelta(hours=1)).timestamp() and events["Dentista"]["until"] is None
    assert events["Tren"]["tomorrow"] and events["Tren"]["at"] == (now + timedelta(hours=21)).timestamp()


def test_the_desk_from_afar_counts_what_waits_as_the_hub_does(hub, monkeypatch):
    waiting = hub.facet("waiting")
    monkeypatch.setattr(waiting, "sources", lambda: {"night": lambda: [row("night:1", "night", "Memoria", at=5), row("q:2", "question", {"es": "¿Qué papel?", "en": "Which paper?"}, expires=time.time() + 600)]})
    seen = desk_view(hub, {}, time.time())
    assert seen["waiting"] == 2 == waiting.list()["counts"]["total"]
    assert [(w["title"], w["from"]) for w in seen["waits"]] == [("¿Qué papel?", "question"), ("Memoria", "night")] and seen["waits"][0]["expires"]
