"""What an ambient view may cost, measured in a browser: it is on all day on a monitor of the person's, so it paints only
when something has changed, asks nothing of the GPU, can be read from two metres, gives little light and leaves no pixel
lit the whole day. Every view in ``ui/ambient`` is tried; a new one adds what it reads to ``SAMPLES``."""

from __future__ import annotations

import io
import json
import re
import threading
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from PIL import Image, ImageChops, ImageDraw

from hoard_link.hub import screens
from hoard_link.hub.server import make_server

from .test_screens import hub  # noqa: F401
from .test_screens_browser import browser  # noqa: F401

VIEWS = sorted(p.stem for p in (Path(screens.UI_DIR) / "ambient").glob("*.js") if p.stem not in ("frame", "nombre", "negro"))
NOON = datetime(2026, 12, 22, 12, 0).timestamp()
SIZES = {"flat": (1920, 1032), "tall": (1080, 1872), "half": (960, 1032), "small": (960, 516)}
ARC = 2.12                      # a 24 inch monitor of 1920 pixels at two metres


def line(section, title, app, until=None):
    return {"section": section, "title": title, "app": app, "app_id": "", "until": until, "detail": "", "n": 1}


THINGS = [{"uri": f"hoard://vulcan/model/{n}", "title": t, "app": a, "type": "mesh", "kind": {}, "summary": "61 g", "at": NOON - 600 * (n + 1) ** 2, "aspect": s, "revision": "r", "stale": n == 3}
          for n, (t, a, s) in enumerate([("Soporte del casco, versión 3", "Vulcan", 1.5), ("Capítulo 12. La casa del puerto", "Writer", .7), ("Consejo de enero", "Cicero", 1.78),
                                         ("Factura de la luz", "Kafka", None), ("Mapa de la costa", "Gulliver", None), ("Entrevista del martes", "Baird", None)])]
HOUSE = [[["writer", "cicero", "drucker"], ["boltagon", "hyde", "dorian"]], [["prospero", "daguerre", "baird", "kinect"], ["vulcan", "phidias", "nikias", "seurat"]],
         [["mopple", "links", "magellan", "atlas"], ["nightingale", "dantzig", "maxwell", "shannon"]], [["hypatia", "darwin", "coase"], ["home", "cook", "people"]],
         [["kafka", "ledger", "mercator"], ["hermes", "jobhunter"]], [["gamer", "silver"], ["vitruvius", "gargantua", "talos", "pygmalion", "prometheus"]]]
MAP = {"ok": True, "floors": HOUSE, "names": {a: a.title() for floor in HOUSE for wing in floor for a in wing}, "agents": 2, "waits": 3, "last": None,
       "say": {"es": "Faustus os atiende a ti y a Hermes. Vulcan está con «Render de la carcasa del sensor de la terraza» y Talos trabaja. Ledger está cerrada y la siguen llamando.", "en": "Busy."},
       "working": [{"app": a, "name": a.title(), "text": {"es": "Una tarea con un título bastante largo para caber", "en": "A task"}, "p": .4} for a in ("vulcan", "talos", "cicero", "hermes")],
       "lit": ["vulcan", "talos", "cicero", "hermes", "prometheus"], "down": ["drucker", "kinect", "ledger", "gamer"], "wrong": [{"app": "ledger", "text": {"es": "Cerrada: Kafka la ha llamado 20 veces", "en": "Closed"}}],
       "model": {"name": "Un modelo de nombre largo", "state": "on", "who": [{"who": "hermes", "name": {"es": "Hermes", "en": "Hermes"}, "share": .8}, {"who": "you", "name": {"es": "ti", "en": "you"}, "share": .2}], "now": ["hermes", "you"], "for": {"es": "atiende a ti y a Hermes", "en": "working for you and Hermes"}},
       "machines": [{"id": "pc", "on": True, "lost": False, "busy": False}, {"id": "spark1", "on": True, "lost": False, "busy": True}, {"id": "spark2", "on": False, "lost": True, "busy": False}],
       "waiting": [{"app": "kafka", "x": "Seguro del hogar, renovación de enero", "sub": {}}], "way": []}
#: What each route answers: ``path?view=…`` first, then the path.
SAMPLES = {
    "/api/map/now": MAP,
    "/api/screens/feed?view=dia": {"ok": True, "due": [line("due", "Recoger el paquete en la tienda de la esquina antes de que cierren", "Phileas", NOON + 5400), line("due", "Pagar el seguro", "Kafka", NOON + 40000)],
                                   "events": [{"title": f"Cita {n} con un nombre bastante largo", "at": NOON + 3600 * n, "tomorrow": n > 4, "until": NOON + 3600 if n == 1 else None, "app": "Home"} for n in range(1, 7)],
                                   "rest": [line("news", f"Novedad número {n} de una app", "Tantalus") for n in range(6)], "more": 9},
    "/api/screens/feed?view=faustus": {"ok": True, "up": True, "more": 2, "asks": 1,
                                       "turns": [{"id": str(n), "title": f"Corregir el capítulo {n} con las notas del viernes", "since": NOON - 700 * n, "phase": "writing", "queued": 0, "helpers": n} for n in range(1, 6)],
                                       "jobs": [{"title": f"Renderizar la escena {n}", "app": "Prospero", "app_id": "prospero", "since": NOON - 4000, "progress": n / 7, "state": "running"} for n in range(1, 7)]},
    "/api/screens/feed?view=sparks": {"ok": True, "up": True, "tps": 45, "running": 2, "alerts": [{"name": "Spark 4", "kind": "node", "since": NOON}], "jobs": ["Descargando un modelo"],
                                      "nodes": [{"id": f"s{n}", "name": f"Spark {n}", "online": n < 4, "power": "on", "memory": n / 4, "gpu": 90, "temp": 78, "level": "slow", "loaded": ["DeepSeek V4"], "starting": False} for n in range(1, 5)]},
    "/api/screens/feed?view=mesa": {"ok": True, "waiting": 2, "waits": [{"title": "Memoria del proyecto", "from": "night", "expires": NOON + 9000}, {"title": "Carta al casero", "from": "proposal", "expires": None}], "things": THINGS},
    "/api/screens/feed?view=camara": {"ok": True, "up": True, "live": True, "state": "running", "name": "Portátil"},
    "/api/screens/feed?view=cosa": {"ok": True, "found": True, "title": "Escaleta del capítulo 13", "type": "text", "app": "writer",
                                    "blocks": [{"as": "text", "format": "markdown", "text": "\n\n".join(["Irene vuelve al puerto de noche. La casa tiene luz en el desván y nadie debería estar dentro. " * 3] * 9)}]},
}


def picture(w, h, paper):
    image = Image.new("RGB", (w, h), "#f8f6f0" if paper else "#6a7078")
    pen = ImageDraw.Draw(image)
    for y in range(60, h - 60, 26):
        pen.rectangle((70, y, w - 90, y + 7), fill="#444")
    out = io.BytesIO()
    image.save(out, "JPEG")
    return out.getvalue()


@pytest.fixture
def view_page(hub, browser):  # noqa: F811
    server = make_server(hub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    pages = []

    def answer(route):
        url = urlsplit(route.request.url)
        view = re.search(r"view=\w+", url.query)
        if url.path in ("/api/things/thumb", "/api/screens/camera.jpg"):
            return route.fulfill(body=picture(700, 1000, True), content_type="image/jpeg")
        sample = SAMPLES.get(f"{url.path}?{view.group()}" if view else url.path, SAMPLES.get(url.path))
        if url.path == "/api/screens/panel":
            if "seq=" in url.query:
                return None                               # nothing new: the request waits, as the real one does
            sample = {"ok": True, "here": True, "arc": ARC, "distance_cm": 200, "light": {"level": 1, "night": 0, "why": "day"}, "hold": False, "lang": "es", "seq": 1, "since": 1, "fresh": False, "monitor": "m1"}
        return route.fulfill(body=json.dumps(sample), content_type="application/json") if sample is not None else route.continue_()

    def open_(view, size, *, preview=True):
        page = browser.new_page(viewport={"width": size[0], "height": size[1]}, timezone_id="Europe/Madrid")
        page.errors = []
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        page.clock.install(time=datetime.fromtimestamp(NOON))
        page.route("**/api/**", answer)
        page.add_init_script("""window.asked = {gl: 0, frames: 0};
            const context = HTMLCanvasElement.prototype.getContext;
            HTMLCanvasElement.prototype.getContext = function (kind, ...rest) { if (/webgl|webgpu/.test(kind)) asked.gl += 1; return context.call(this, kind, ...rest); };
            const frame = window.requestAnimationFrame; window.requestAnimationFrame = fn => { asked.frames += 1; return frame(fn); };""")
        page.goto(f"{hub.config.url}/ambient/{view}?key=m1.0&lang=es&arc={ARC}&uri=hoard%3A%2F%2Fwriter%2Fchapter%2F1" + ("&preview=1" if preview else ""))
        page.wait_for_function("document.documentElement.dataset.ready === '1'")
        page.wait_for_timeout(300)
        pages.append(page)
        return page

    yield open_
    for page in pages:
        assert page.errors == []
        page.close()
    server.shutdown()
    server.server_close()


def shot(page):
    return Image.open(io.BytesIO(page.screenshot(type="jpeg", quality=92))).convert("L")


@pytest.mark.parametrize("view", VIEWS)
@pytest.mark.parametrize("size", SIZES)
def test_it_can_be_read_from_afar_and_nothing_is_cut(view_page, view, size):
    page = view_page(view, SIZES[size])
    seen = page.evaluate("""() => { const root = document.getElementById('view'), out = {over: [root.scrollWidth - root.clientWidth, root.scrollHeight - root.clientHeight], small: [], halved: [], animations: document.getAnimations().length, text: root.innerText.length + root.querySelectorAll('img, canvas, svg').length};
        const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
        while (walk.nextNode()) { const e = walk.currentNode.parentElement; if (walk.currentNode.data.trim() && e.getClientRects().length) { const px = parseFloat(getComputedStyle(e).fontSize); if (px < Math.min(%f, innerWidth / 190, innerHeight / 150) * 12) out.small.push([walk.currentNode.data.slice(0, 30), px]); } }
        for (const e of root.querySelectorAll('.una, .dos')) { const lines = e.clientHeight / parseFloat(getComputedStyle(e).lineHeight); if (Math.abs(lines - Math.round(lines)) > .1) out.halved.push([e.innerText.slice(0, 30), lines]); }
        return out; }""" % ARC)
    assert seen["over"][0] <= 1 and seen["over"][1] <= 1 and seen["small"] == [] and seen["halved"] == [] and seen["animations"] == 0 and seen["text"] > 0


@pytest.mark.parametrize("view", VIEWS)
def test_it_costs_nothing_while_nothing_happens(view_page, view):
    page = view_page(view, SIZES["flat"], preview=False)
    first, turns = int(page.evaluate("document.documentElement.dataset.painted")), page.evaluate(f"import('/ui/ambient/{view}.js').then(m => m.default.turn || 0)")
    page.evaluate("asked.frames = 0")
    for _ in range(30):
        page.clock.fast_forward(60_000)
        page.wait_for_timeout(30)                      # half an hour: it has looked many times and has found the same
    painted = int(page.evaluate("document.documentElement.dataset.painted")) - first
    assert painted <= (1800 // turns + 1 if turns else 0)
    assert page.evaluate("asked") == {"gl": 0, "frames": 0}


@pytest.mark.parametrize("view", VIEWS)
def test_it_gives_little_light_and_wears_no_pixel(view_page, view):
    page = view_page(view, SIZES["flat"], preview=False)
    first = shot(page)
    levels = first.histogram()
    total = first.width * first.height
    luminance = sum(n * (level / 255) ** 2.2 for level, n in enumerate(levels)) / total
    assert luminance < .2 and sum(levels[225:]) / total < .001            # 225 is three quarters of the light of white
    if view == "camara":
        return                                                             # a live picture is not ours to move
    steps, slot, lit = 30, 0, Image.new("L", first.size, 0)
    for n in range(steps):
        lit = ImageChops.add(lit, shot(page).point(lambda v: 8 if v > 110 else 0))
        # An odd number of ten minutes on (a view may alternate with them) and another step of the drift.
        slot += 1 + 2 * (n * 7 % 5)
        page.clock.set_system_time(datetime.fromtimestamp(NOON + slot * 600 + n * 3 % 5 * 120 - 61))
        page.clock.fast_forward(61_000)
        page.wait_for_timeout(60)
    most = lit.getextrema()[1] / 8 / steps
    assert most <= .75, f"a pixel is lit {most:.0%} of the time"
