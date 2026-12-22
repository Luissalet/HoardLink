"""The house outside its windows: its settings, what was chosen in another program, the buttons of a notice, and the helper
that asks the system, with a desk that is not there."""
from __future__ import annotations

import importlib.util
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoard_link.hub import first_window, outside as outside_module
from hoard_link.hub.facets import Reply, Request
from hoard_link.hub.outside import OutsideFacet, keys_of
from hoard_link.hub.tray import TrayFacet

HELPER = Path(__file__).resolve().parents[2] / "shell" / "win" / "helper.py"


def _helper():
    spec = importlib.util.spec_from_file_location("hoard_shell_helper", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def outside(tmp_path):
    sent, done = [], []
    facets = {
        "materials": SimpleNamespace(one=lambda uri: {"thing": {"title": "Consejo", "type": "deck"}}),
        "summaries": SimpleNamespace(act=lambda ids, action, until=None: done.append((ids, action, until)) or {"ok": True, "action": action, "url": "http://127.0.0.1:8810/#hub/orders"}),
        "waiting": SimpleNamespace(act=lambda id, action, value=None: done.append((id, action, value)) or {"ok": True}),
        "open_uri": SimpleNamespace(open=lambda uri, start: done.append((uri, start)) or {"ok": True}),
    }
    hub = SimpleNamespace(apps=[], config=SimpleNamespace(data_dir=str(tmp_path), url="http://127.0.0.1:8810"), events=SimpleNamespace(emit=lambda kind, data, source: sent.append((kind, data))), facet=facets.get)
    tray = facets["tray"] = TrayFacet(hub)
    facet = OutsideFacet(hub)
    facet.sent, facet.done = sent, done
    yield facet
    tray.close()


def _request(path, method="GET", body=None, caller="ui"):
    return Request(method, path, {}, body or {}, lambda: caller, lambda: False, {})


@pytest.mark.parametrize("said,keys", [("ctrl + alt + k", "Ctrl+Alt+K"), ("Win+Espacio", "Super+Space"), ("mayús+ctrl+f9", "Ctrl+Shift+F9"), ("F8", "F8"), ("Ctrl++", "Ctrl+Plus"), ("", ""),
                                       ("k", None), ("Shift+K", None), ("Ctrl+Alt", None), ("Hyper+K", None), ("Ctrl+hola", None)])
def test_a_shortcut_as_a_person_writes_it(said, keys):
    assert keys_of(said) == keys


def test_settings_are_a_file_that_keeps_what_others_put_in_it(outside, tmp_path):
    (tmp_path / "outside.json").write_text(json.dumps({"capture_keys": "Ctrl+Alt+G", "edge": "left"}), encoding="utf-8")
    got = outside.post(_request("/api/outside", "POST", {"keys": "ctrl+alt+j", "notices": False}))
    assert got["settings"] == {"keys": "Ctrl+Alt+J", "edge": "left", "notices": False, "glass": "auto", "theme": "system", "capture_keys": "Ctrl+Alt+G"}
    assert json.loads((tmp_path / "outside.json").read_text(encoding="utf-8"))["keys"] == "Ctrl+Alt+J"
    assert outside.sent == [("outside.changed", {"changed": ["keys", "notices"]})]
    for bad in ({"keys": "k"}, {"edge": "middle"}, {}, {"other": 1}):
        assert outside.change(bad)["ok"] is False
    assert outside.post(_request("/api/outside", "POST", {"edge": "off"}, caller="kafka"))["status"] == 403
    assert outside.get(_request("/api/outside", caller=None))["status"] == 401


def test_the_key_works_from_the_start_of_a_hub_without_a_window_unless_all_is_off(outside, monkeypatch):
    started = []
    monkeypatch.setattr(first_window, "at_once", lambda argv, beside=False: started.append((argv, beside)) or object())
    monkeypatch.setattr(outside_module, "on_a_desk", lambda: False)
    assert outside.stand_by(["--no-window"]) is False and started == []                 # no desk here: a server
    monkeypatch.setattr(outside_module, "on_a_desk", lambda: True)
    outside.change({"keys": "", "edge": "off", "notices": False})
    assert outside.stand_by(["--no-window"]) is False and started == []
    outside.change({"glass": "off"})
    assert started == []
    outside.change({"edge": "right"})
    assert started == [(["--no-window"], True)]
    outside.now({"keys": "Ctrl+Alt+K"})
    outside.change({"keys": "F9"})                                                      # it is there and reads the file by itself
    assert len(started) == 1


def test_a_hub_that_opened_its_window_needs_no_other(outside, monkeypatch):
    monkeypatch.setattr(outside_module, "on_a_desk", lambda: True)
    monkeypatch.setattr(first_window, "at_once", lambda *a, **k: pytest.fail("the window is there"))
    outside.change({"keys": "", "edge": "off", "notices": False})
    outside.change({"edge": "right"})


def test_what_was_chosen_comes_as_things_with_a_look(outside, tmp_path):
    piece, folder = tmp_path / "pieza ñ.stl", tmp_path / "carpeta"
    piece.write_bytes(b"solid x")
    folder.mkdir()
    got = outside.look({"paths": [str(piece), str(folder), "relativo.txt", str(tmp_path / "no.txt")]})
    thing = got["things"][0]
    assert (len(got["things"]), got["folders"], thing["title"], thing["type"], thing["preview"]["blocks"][0]["as"]) == (1, 1, "pieza ñ.stl", "mesh/stl", "mesh")
    served = outside.get(_request(thing["preview"]["blocks"][0]["src"]))
    assert isinstance(served, Reply) and served.body == b"solid x"
    assert outside.get(_request("/api/outside/file/otro"))["status"] == 404
    assert outside.look({"text": "hoard://cicero/deck/7"})["things"] == [{"uri": "hoard://cicero/deck/7", "title": "Consejo", "type": "deck"}]
    assert outside.look({"text": " https://example.org/a "})["things"][0]["type"] == "link/url"
    assert outside.look({"text": "dos\nlíneas"})["things"][0]["title"] == "dos líneas"
    assert outside.look({"url": "https://example.org/a", "title": "Un artículo"})["things"][0]["title"] == "Un artículo"
    assert outside.look({"url": "file:///c:/x"})["things"] == []


def test_showing_says_whether_a_window_did(outside, monkeypatch):
    monkeypatch.setattr("hoard_link.hub.outside.SHOWN_S", 0.05)
    assert outside.show({"what": "palette"})["status"] == 409
    monkeypatch.setattr("hoard_link.hub.outside.SHOWN_S", 3)
    threading.Timer(0.1, lambda: outside.now({"shown": outside.sent[-1][1]["key"]})).start()
    assert outside.show({"what": "palette", "things": [{"uri": "hoard://cicero/deck/7"}]}) == {"ok": True, "shown": "palette"}
    assert outside.show({"what": "all"})["ok"] is False
    outside.now({"keys": "Ctrl+Alt+J", "taken": ["Ctrl+Alt+K"], "other": 1})
    assert outside.view()["window"]["taken"] == ["Ctrl+Alt+K"] and "other" not in outside.view()["window"]


def test_a_button_of_a_notice_does_what_it_says(outside):
    assert outside.act({"uri": "hoard://hub/notice/41?do=snooze&until=tomorrow"})["ok"]
    threading.Timer(0.1, lambda: outside.now({"shown": outside.sent[-1][1]["key"]})).start()
    assert outside.act({"uri": "hoard://hub/notice/41?do=open"})["opened"] and outside.sent[-1][0] == "outside.open"
    outside.act({"uri": "hoard://hub/waiting?id=proposal%3Acicero%2F01KD&do=keep"})
    outside.act({"uri": "hoard://cicero/deck/7"})
    assert outside.done == [("41", "snooze", "tomorrow"), ("41", "open", None), ("proposal:cicero/01KD", "keep", None), ("hoard://cicero/deck/7", True)]
    assert outside.act({"uri": "https://example.org"})["ok"] is False


def test_the_pages_are_served_with_their_own_script(outside):
    page = outside.get(_request("/outside/palette", caller=None))
    assert b"/ui/outside_palette.js" in page.body and outside.get(_request("/outside/other")) is None


# ---- the helper beside the window
def test_only_something_dragged_to_a_zone_calls_the_tray():
    watch = _helper().Watch()
    watch.zones = [{"id": "low", "rect": [500, 1000, 1400, 1032], "dwell": 0.1}]

    def path(*steps, moving=lambda: False):
        out = []
        for x, y, down, at in steps:
            event = watch.look(x, y, down, at, moving)
            if event:
                out.append(event["event"])
        watch.look(0, 0, False, 99)
        return out

    drag = [(300, 300, True, 0), (420, 600, True, .1), (900, 1010, True, .3), (900, 1010, True, .45), (905, 1012, True, .5)]
    assert path(*drag, (900, 500, True, .7), (900, 1010, True, .8), (900, 1010, True, 1.0), (900, 1010, False, 1.1)) == ["near", "far", "near", "free"]
    assert path(*[(x, y, False, at) for x, y, _d, at in drag]) == []                                       # nobody drags
    assert path((900, 1010, True, 0), (960, 1012, True, .3), (900, 1010, True, .6)) == []                  # it began there: a click on the edge
    assert path(*drag, moving=lambda: True) == []                                                         # a window on its way
    assert path((300, 300, True, 0), (900, 1010, True, .3), (900, 700, True, .35)) == []                   # it only went by


def test_the_helper_says_who_is_in_front_before_asking_what_is_chosen():
    module = _helper()
    said = []

    class Desk(module.Desk):
        def front(self):
            return {"window": 7, "kind": ""}

        def chosen(self, front, focused, limit):
            time.sleep(0.05)
            return {"text": "ñandú"[:limit]}

        def back(self, front):
            return front.get("window") == 7

    out = SimpleNamespace(write=lambda line: said.append(json.loads(line)), flush=lambda: None)
    orders = [json.dumps(o) for o in ({"id": 1, "do": "grab"}, {"id": 2, "do": "ping"})]

    def lines():
        yield "no es json"
        yield from orders
        time.sleep(0.2)
        yield json.dumps({"id": 3, "do": "back"})

    assert module.Helper(Desk(), out).run(lines()) == 0
    mine = [m for m in said if m.get("id") == 1]
    assert "front" in mine[0] and mine[1]["chosen"] == {"text": "ñandú"}
    assert said.index(mine[0]) < said.index(mine[1]) and {"id": 2, "ok": True} in said and {"id": 3, "ok": True} in said


# ---- the notices of Windows
def test_a_toast_can_be_answered_from_the_toast(outside):
    hub = outside.hub
    hub.config.language = "es"
    keep = {"id": "keep", "label": {"es": "Conservar", "en": "Keep"}}
    hub.facet("waiting").rows = lambda: [{"id": "proposal:cicero/01KD", "kind": "proposal", "uri": "hoard://cicero/deck/7", "open": None,
                                          "actions": [keep, {"id": "change", "label": {"es": "Así no", "en": "Not so"}, "ask": {"arg": "why"}}]}]
    got = outside.toast({"id": 41, "thing": "hoard://cicero/deck/7"})
    assert got["buttons"] == [("Conservar", "hoard://hub/waiting?id=proposal%3Acicero%2F01KD&do=keep")] and got["opens"] == "hoard://hub/notice/41?do=open"
    assert [b[0] for b in outside.toast({"id": 42, "expires": 1.0})["buttons"]] == ["Hecho", "Mañana"]
    assert [b[0] for b in outside.toast({"id": 44, "topic": "flight", "url": "https://example.org"})["buttons"]] == ["Registrarse", "Hecho", "Mañana"]
    assert outside.toast({"id": 43, "topic": "outage"})["buttons"][0] == ("Luego", "hoard://hub/notice/43?do=snooze&until=%2B3h")
    outside.act({"uri": outside.toast({"id": 43, "topic": "outage"})["buttons"][0][1]})
    outside.act({"uri": got["buttons"][0][1]})
    assert outside.done == [("43", "snooze", "+3h"), ("proposal:cicero/01KD", "keep", None)]
    assert outside.toast({"id": 0}) == {}
    hub.config.isolated = True
    assert outside.toast({"id": 41}) == {}                               # a copy for tests never touches the person's Windows


def test_the_buttons_go_in_the_toast_and_the_protocol_is_registered_once():
    from hoard_link.notify_channels import build_toast_ps1
    from xml.etree import ElementTree

    plain = build_toast_ps1("t", "b", "http://127.0.0.1:1/z")
    assert "<actions>" not in plain and "Classes\\hoard'" not in plain
    script = build_toast_ps1("Vence & sube", "b", "http://127.0.0.1:1/z", app_id="Hoard.kafka", display_name="Kafka", handler='"C:\\py\\pythonw.exe" "E:\\hub\\relaunch.py" --uri "%1"',
                             buttons=[("Hecho", "hoard://hub/notice/4?do=done"), ("Mañana", "hoard://hub/notice/4?do=snooze&until=tomorrow"), ("No", "https://example.org")],
                             opens="hoard://hub/notice/4?do=open")
    toast = ElementTree.fromstring(script.split("$xml = @'\n")[1].split("\n'@")[0])
    assert toast.get("launch") == "hoard://hub/notice/4?do=open" and toast.get("activationType") == "protocol"
    assert [(a.get("content"), a.get("arguments"), a.get("activationType")) for a in toast.iter("action")] == [
        ("Hecho", "hoard://hub/notice/4?do=done", "protocol"), ("Mañana", "hoard://hub/notice/4?do=snooze&until=tomorrow", "protocol")]
    assert "'\"C:\\py\\pythonw.exe\" \"E:\\hub\\relaunch.py\" --uri \"%1\"'" in script and "if ($now -ne $c)" in script
    assert "AppUserModelId\\Hoard.kafka" in script


def test_a_window_comes_forward_only_when_it_is_asked_for_or_from_another_of_the_family():
    module = _helper()
    said, brought = [], []

    class Desk(module.Desk):
        def bring(self, window):
            brought.append(window)
            return True

        def kin(self, window):
            return window == 8

    out = SimpleNamespace(write=lambda line: said.append(json.loads(line)), flush=lambda: None)
    helper = module.Helper(Desk(), out)
    for order in ({"id": 1, "do": "bring", "window": 7}, {"id": 2, "do": "bring", "window": 7, "kin": True}, {"id": 3, "do": "bring", "window": 8, "kin": True}):
        helper.order(order)
    assert brought == [7, 8] and [m["ok"] for m in said] == [True, False, True]


def test_the_house_is_asked_to_bring_a_window(outside):
    assert outside.post(_request("/api/outside/front", "POST", {"window": 66048}, caller="hub")) == {"ok": True}
    assert outside.sent == [("outside.front", {"window": 66048})]
    assert outside.front({"window": "x"})["ok"] is False


@pytest.mark.parametrize("own_start,own_edge,told", [(False, False, True), (False, True, True), (True, True, False), (True, False, True)])
def test_a_drag_between_windows_of_the_family_is_left_to_their_own_tray(own_start, own_edge, told):
    module = _helper()
    module.IDLE_S = module.DRAG_S = 0.005
    said = []
    began = time.monotonic()

    class Desk(module.Desk):
        def pointer(self):                                               # still, then pressed at the top, then at the edge
            t = time.monotonic() - began
            return (300, 300, t > 0.1) if t < 0.3 else (900, 1010, True)

        def over(self, x, y, program):
            return program == "electron" and (own_edge if y > 1000 else own_start)

    def lines():
        yield json.dumps({"id": 1, "do": "watch", "own": "electron", "zones": [{"id": "low", "rect": [500, 1000, 1400, 1032], "dwell": 0.05}]})
        time.sleep(0.7)

    module.Helper(Desk(), SimpleNamespace(write=lambda line: said.append(json.loads(line)), flush=lambda: None)).run(lines())
    assert any(m.get("event") == "near" for m in said) is told
