"""The living map in a real browser: its windows, opening one and coming back, the timetable, a phone, no WebGL and a quiet house."""

from __future__ import annotations

import pytest

from ._hub_fakes import serve, ui_url
from .test_live_map import house  # noqa: F401 - the fixture
from .test_screens_browser import browser  # noqa: F401

NO_GL = "const g = HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext = function (k, ...a) { return /webgl/.test(k) ? null : g.call(this, k, ...a); };"


@pytest.fixture
def visit(house, browser):  # noqa: F811
    hub, _gate = house
    server, pages = serve(hub), []

    def go(path, width=1280, height=800, *, script="", **more):
        context = browser.new_context(viewport={"width": width, "height": height}, locale="es-ES", **more)
        page = context.new_page()
        page.errors = []
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        if script:
            page.add_init_script(script)
        page.goto(ui_url(hub, path))
        page.wait_for_selector(".v[data-app=pc]", timeout=20000)
        page.wait_for_function("[...document.querySelectorAll('.v-t b')].every(b => b.textContent.trim())")
        pages.append(page)
        return page
    yield hub, go
    for page in pages:
        assert page.errors == []
        page.context.close()
    server.shutdown()
    server.server_close()


def test_open_a_window_come_back_and_unfold_the_day(visit):
    _hub, go = visit
    page = go("/map?screen=1")
    names = page.evaluate("[...document.querySelectorAll('.v')].map(v => v.firstChild.getAttribute('aria-label'))")
    assert any(n.startswith("Kafka") for n in names) and all(names) and page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.focus(".v[data-app=kafka] .v-abre")
    page.keyboard.press("Enter")
    page.wait_for_selector(".v.abierta h2")
    assert page.inner_text(".v.abierta h2") == "Kafka" and "app=kafka" in page.url
    page.keyboard.press("Escape")
    page.wait_for_selector(".v.abierta", state="detached")
    fits = "(() => { const c = document.querySelector('.m-horas canvas'), r = c.getBoundingClientRect(), k = Math.min(2, devicePixelRatio), v = document.querySelector('.v[data-app=pc]').getBoundingClientRect(), s = document.querySelector('.m-casa').getBoundingClientRect(); return Math.abs(c.height - r.height * k) < 2 && Math.abs(c.width - r.width * k) < 2 && (document.querySelector('.mapa.horario') || Math.abs(v.bottom - s.bottom) < 8); })()"
    for _ in range(2):          # unfolded and folded again: nothing is left stretched or squeezed
        page.click("[data-t=tall]")
        page.wait_for_function(fits, timeout=8000)
    page.keyboard.press("Escape")


def test_the_windows_say_how_many_work_and_a_night_that_waits_is_not_under_way(visit, monkeypatch):
    hub, go = visit
    facet, whole = hub.facet("live_map"), hub.facet("live_map").build

    def build(**more):
        shot = whole(**more)
        shot["agents"] = [{"id": f"a{i // 2}", "name": f"agent-{i // 2}", "title": f"Tarea {i}", "since": shot["at"] - 60, "app": "", "space": "s", "task": str(i)} for i in range(4)]
        shot["night"] = {"state": "working", "window": {"start": "01:30", "end": "07:30"}, "enabled": True, "waiting": 0, "waits": "person"}
        shot["places"]["kafka"]["work"] = [{"k": "gpu", "since": shot["at"] - 60, "x": "resident reader", "gpu": 1}]
        shot["places"]["faustus"]["state"] = "running"
        shot["say"] = facet.say(shot)
        return shot
    monkeypatch.setattr(facet, "build", build)
    page = go("/map?screen=1")
    said = lambda app: page.inner_text(f".v[data-app={app}] .v-t")  # noqa: E731
    page.wait_for_function("document.querySelector('.v[data-app=agora] .v-t').innerText.includes('Tarea')")
    assert "2 agentes, 4 tareas" in said("agora") and "Modelo cargado" in said("kafka") and "en marcha" not in said("faustus") and "Turno de noche en espera" in said("faustus")
    assert "Kafka tiene la gráfica ocupada" in page.inner_text(".m-di") and "2 agentes en el Ágora" in page.inner_text(".m-di")


def test_a_phone_and_a_browser_without_webgl(visit):
    _hub, go = visit
    phone = go("/map?screen=1&app=kafka", 390, 844)
    phone.wait_for_selector(".v.abierta h2")
    box = phone.eval_on_selector(".v.abierta [data-in=close]", "e => { const r = e.getBoundingClientRect(); return [r.width, r.height, document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2).closest('button') === e]; }")
    assert min(box[:2]) >= 40 and box[2] and phone.evaluate("document.documentElement.scrollWidth <= innerWidth")
    plain = go("/map?screen=1", script=NO_GL)
    assert plain.evaluate("document.querySelector('.mapa').classList.contains('sin-gl') && hoardMap.light() === null")


def test_a_quiet_house_draws_nothing(visit):
    _hub, go = visit
    page = go("/map?screen=1")
    if page.evaluate("hoardMap.light() === null"):
        pytest.skip("this browser has no WebGL2")
    page.wait_for_timeout(6000)
    before = page.evaluate("hoardMap.light().frames")
    page.wait_for_timeout(3000)
    assert page.evaluate("hoardMap.light().frames") - before <= 3
