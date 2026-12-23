"""Space, Ctrl K, the tray and «ask Faustus», with a real browser and a made-up Hub behind the page."""
from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import pytest

pytest.importorskip("playwright")
from hoard_link import fam_gestures                                               # noqa: E402
from hoard_link.copilot_launcher import LAUNCHER_JS                               # noqa: E402

ROWS = [("hoard://demo/paper/1", "text", "La casa"), ("hoard://demo/paper/2", "table", "Las cuentas"), ("hoard://other/deck/3", "deck", "El consejo")]
PAGE = ('<!doctype html><html lang="es"><head><title>Demo</title><meta name="viewport" content="width=device-width,initial-scale=1"></head><body><input id="field"><ul>' + "".join(
    f'<li tabindex="0" data-hoard-thing="{u}" data-hoard-type="{t}">{n}</li>' for u, t, n in ROWS)
    + '</ul><script>window.hoardGestures={actions:[{id:"pay",title:{es:"Marcar pagado",en:"Mark as paid"},keywords:"abonar",when:t=>t.length>0,run:t=>{window.paid=t.map(x=>x.id)}}]}</script>'
      '<script type="module" src="/api/copilot/launcher.js"></script><script type="module" src="/api/family/gestures.js"></script></body></html>')
PANEL = """class Chat extends HTMLElement{constructor(){super();this.attachShadow({mode:'open'}).innerHTML='<textarea></textarea>'}
  async send(text){window.sent={text,context:await this.contextProvider()}}} customElements.define('faustus-chat',Chat);"""
BLOCKS = {"text": [{"as": "text", "text": "# La casa\n\nUna frase **importante**.", "format": "markdown"}],
          "table": [{"as": "table", "columns": ["Mes", "Importe"], "rows": [["Enero", "12,50"]], "total": 1}], "deck": []}


LINE = "Una tarde larga y sin viento, de esas que no se acaban nunca, Inés dobló la carta en cuatro y la escondió."
FOUND = {"uri": "hoard://other/chapter/7", "app": "other", "kind": "chapter", "type": "text", "title": "Capítulo 7", "summary": "1.940 palabras", "updated": "2026-12-12T10:00:00Z", "score": 0.9,
         "found": {"text": LINE, "marks": [[LINE.index("carta"), LINE.index("carta") + 5]], "at": 0, "before": False, "after": True, "by": ["words"]}}


CHAPTER = [{"as": "text", "text": "Subió despacio la escalera.\n\n" * 60 + LINE + "\n\nDespués no pasó nada." * 60, "format": "markdown"}]


class World:
    """What the page asks for, and what it was told."""

    def __init__(self, page, *, before=None, tray=()):
        self.asked, self.tray, self.page = [], list(tray), page
        self.can = None                                   # (path, body) -> what the Hub says can be done; without it, an older Hub
        if before:
            before(page)
        page.route("http://demo.test/**", self.answer)
        page.goto("http://demo.test/")
        page.wait_for_function("window.hoardGestures && window.hoardGestures.ready && document.querySelector('hoard-gestures')")

    def answer(self, route):
        url, method = urlsplit(route.request.url), route.request.method
        path, query = url.path, {k: v[0] for k, v in parse_qs(url.query).items()}
        send = lambda body, kind="application/json", status=200: route.fulfill(status=status, content_type=kind, body=body if isinstance(body, (str, bytes)) else json.dumps(body))  # noqa: E731
        if path == "/":
            return send(PAGE, "text/html")
        if path == "/api/copilot/launcher.js":
            return send(LAUNCHER_JS, "text/javascript")
        if path == "/api/copilot/panel.js":
            return send(PANEL, "text/javascript")
        if path == "/api/copilot/info":
            return send({"app_id": "demo", "app_name": "Demo", "data_space_id": "s", "panel_url": "/api/copilot/panel.js"})
        if path == fam_gestures.INFO_PATH:
            return send(fam_gestures.describe({}, "demo", "Demo"))
        if packed := fam_gestures.serve_file(path):
            return send(packed[0], packed[1])
        path = path.removeprefix(fam_gestures.HUB_PATH)
        if self.can and path.startswith("/api/can"):
            body = route.request.post_data_json if method == "POST" else query
            self.asked.append((path, body))
            return send(self.can(path, body or {}))
        if method == "POST":
            body = route.request.post_data_json or {}
            self.asked.append((path, body))
            if path == "/api/tray/add":
                self.tray += [{"id": str(len(self.tray)), **item} for item in body["items"]]
            if path == "/api/materials/convert" and body.get("to") == "card" and not body.get("args"):
                return send({"ok": True, "id": None, "state": "needs_input", "route": "r9", "asks": [{"arg": "deck", "label": {"es": "Mazo", "en": "Deck"}, "required": True}]})
            if path == "/api/find":
                return send({"ok": True, "meaning": "ready", "things": [FOUND] if "carta" in body["q"] or "capítulo" in body["q"] else []})
            if path == "/api/materials/convert":
                return send({"ok": True, "id": "m1", "state": "running", "title": "La casa → Presentación"})
            return send({"ok": True, "items": self.tray, "groups": []})
        uri = query.get("uri", "")
        kind = next((t for u, t, _ in ROWS if u == uri), "")
        answers = {
            "/api/things/preview": {"ok": True, "uri": uri, "type": kind, "title": "", "blocks": CHAPTER if uri == FOUND["uri"] else BLOCKS.get(kind, [])},
            "/api/things/one": {"ok": True, "thing": {"uri": uri, "type": kind, "summary": "Un dato", "formats": ["document/pdf"]}},
            "/api/things": {"ok": True, "things": []}, "/api/apps": {"apps": [{"id": "other", "name": "Other's Hoard"}]}, "/api/tray": {"ok": True, "items": self.tray},
            "/api/materials/routes": {"ok": True, "routes": [{"id": "r1", "to": "deck", "to_label": {"es": "Presentación", "en": "Presentation"}, "time": "seconds", "score": 1,
                                                             "does": {"es": "Monta las diapositivas", "en": "Builds the slides"}, "steps": [{"app": "other", "app_name": "Other's Hoard"}]}]},
            "/api/materials/convert": {"ok": True, "id": "m1", "state": "done", "title": "La casa → Presentación", "done": 1, "total": 1, "steps": [], "result": {"uri": "hoard://other/deck/9", "type": "deck", "title": "La casa"}},
        }
        return send(answers.get(path, {"ok": False}), status=200 if path in answers else 404)


@pytest.fixture
def world():
    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Error as exc:
            pytest.skip(f"no browser: {exc}")
        yield World(browser.new_page(viewport={"width": 1280, "height": 800}, locale="es-ES"))
        browser.close()


def test_space_looks_at_the_selection_and_the_arrows_move_on(world):
    page = world.page
    page.focus("li >> nth=0")
    page.keyboard.press("Space")
    look = page.locator("hoard-gestures dialog")
    look.get_by_role("heading", name="La casa").wait_for()
    assert look.locator("b", has_text="importante").count() == 1
    page.keyboard.press("ArrowRight")
    look.get_by_role("cell", name="12,50").wait_for()
    page.keyboard.press("Space")
    look.wait_for(state="detached")
    assert page.evaluate("document.activeElement.textContent") == "Las cuentas"        # back where the person got to
    page.focus("#field")
    page.keyboard.type("a b")
    assert page.input_value("#field") == "a b" and look.count() == 0


def test_the_palette_finds_by_words_in_both_languages_and_runs(world):
    page = world.page
    page.click("li >> nth=0")
    page.keyboard.press("Control+k")
    rows = page.locator("hoard-gestures [role=option]")
    rows.filter(has_text="Presentación").wait_for()
    page.keyboard.type("slides")
    page.wait_for_function("document.querySelector('hoard-gestures').shadowRoot.querySelector('[role=option]').textContent.includes('Presentación')")
    page.keyboard.press("Enter")
    page.locator("hoard-gestures .h-toast", has_text="Abrir").wait_for()
    assert world.asked[-1] == ("/api/materials/convert", {"uri": ROWS[0][0], "to": "deck", "route": "r1", "lang": "es"})
    page.keyboard.press("Control+k")
    page.keyboard.type("abonar")
    page.keyboard.press("Enter")
    assert page.evaluate("window.paid") == ["1"]
    page.evaluate("window.hoardGestures = {actions: [{id: 'late', title: 'Llegó tarde', run: () => {}}]}")      # assigned after the module: added
    page.keyboard.press("Control+k")
    rows.filter(has_text="Llegó tarde").wait_for()


def test_a_conversion_asks_for_what_only_the_person_knows(world):
    page = world.page
    page.evaluate("u => { hoardGestures.convert(u, {to: 'card'}) }", ROWS[0][0])
    page.get_by_label("Mazo").fill("Historia")
    page.keyboard.press("Enter")
    page.locator("hoard-gestures .h-toast", has_text="Abrir").wait_for()
    assert world.asked[-1][1] == {"uri": ROWS[0][0], "to": "card", "route": "r9", "args": {"deck": "Historia"}, "lang": "es"}


def test_the_tray_keeps_what_is_dropped_on_it(world):
    page = world.page
    box = page.locator("li >> nth=1").bounding_box()
    page.mouse.move(box["x"] + 20, box["y"] + 8)
    page.mouse.down()
    page.mouse.move(box["x"] + 60, box["y"] + 40, steps=4)
    page.locator("hoard-gestures .bandeja").wait_for()
    page.wait_for_function("!document.querySelector('hoard-gestures').shadowRoot.querySelector('.bandeja').getAnimations().length")   # it comes up from below
    page.mouse.move(640, 770, steps=6)
    page.mouse.up()
    page.locator("hoard-gestures .pz").wait_for()
    assert world.asked[-1] == ("/api/tray/add", {"items": [{"uri": ROWS[1][0], "title": "Las cuentas", "type": "table"}]})


def test_on_a_phone_a_long_press_looks_and_the_tray_stands_on_the_app_bar(world):
    from playwright.sync_api import expect
    context = world.page.context.browser.new_context(viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True, locale="es-ES")
    world.tray = [{"id": "0", "uri": ROWS[0][0], "title": "La casa", "type": "text"}]
    phone = World(context.new_page(), before=lambda page: page.add_init_script(
        "addEventListener('DOMContentLoaded', () => document.body.insertAdjacentHTML('beforeend', '<nav style=\"position:fixed;inset:auto 0 0;height:60px\">Hoy</nav>'))"), tray=world.tray)
    page = phone.page
    expect(page.locator("hoard-gestures .asa")).to_be_visible()
    page.wait_for_function("getComputedStyle(document.documentElement).getPropertyValue('--hoard-copilot-bottom').trim() === '70px'")   # the button measures the bar first
    page.wait_for_timeout(100)
    box, key = page.locator("hoard-gestures .bandeja").bounding_box(), page.locator(".hoard-copilot-toggle").bounding_box()
    assert round(box["y"] + box["height"]) == round(key["y"] + key["height"]) == 730                                     # both over the bar, which starts at 740
    assert round(key["x"] - box["x"] - box["width"]) == 8 and box["x"] >= 0                                              # and side by side, neither over the other
    spot = page.locator("li >> nth=0").bounding_box()
    cdp = context.new_cdp_session(page)
    page.evaluate("document.querySelector('li').dataset.hoardOwnPress = ''")                                            # a row whose long press the app keeps
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": spot["x"] + 40, "y": spot["y"] + 8}]})
    page.wait_for_timeout(700)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    assert page.locator("hoard-gestures dialog .acc button").count() == 0
    page.evaluate("delete document.querySelector('li').dataset.hoardOwnPress")
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": spot["x"] + 40, "y": spot["y"] + 8}]})
    page.wait_for_timeout(700)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    page.locator("hoard-gestures dialog .acc button", has_text="Convertir en").tap()
    page.locator("hoard-gestures [role=option]", has_text="Presentación").wait_for()
    context.close()


def test_a_thing_dragged_from_another_window_goes_where_it_is_dropped(world):
    page = world.page
    page.evaluate("""() => { window.data = new DataTransfer(); data.setData('application/x-hoard-thing', JSON.stringify([{uri:'hoard://other/deck/3',title:'El consejo',type:'deck'}]));
      window.fire = (type, node) => node.dispatchEvent(new DragEvent(type, {bubbles: true, cancelable: true, composed: true, dataTransfer: data, clientX: 300, clientY: 300}));
      const row = document.querySelector('li'); fire('dragenter', row); fire('dragover', row); }""")
    page.locator("hoard-gestures .pista", has_text="Soltar en La casa").wait_for()
    page.locator("hoard-gestures .bandeja").wait_for()                                     # and the tray offers itself
    page.evaluate("fire('drop', document.querySelector('li'))")
    page.locator("hoard-gestures .h-toast", has_text="Abrir").wait_for()
    assert world.asked[-1][1]["into"] == ROWS[0][0] and world.asked[-1][1]["uri"] == ROWS[2][0]
    assert page.locator("hoard-gestures .pista").count() == 0


def test_faustus_is_asked_with_the_thing_in_front(world):
    page = world.page
    page.click("li >> nth=2")
    page.keyboard.press("Control+k")
    page.keyboard.type("¿qué falta aquí?")
    page.locator("hoard-gestures [role=option]", has_text="Preguntar a Faustus: ").click()
    page.wait_for_function("window.sent")
    sent = page.evaluate("window.sent")
    assert sent["text"] == "¿qué falta aquí?"
    assert {k: sent["context"]["active_objects"][0][k] for k in ("uri", "kind", "object_id", "title")} == {
        "uri": ROWS[2][0], "kind": "deck", "object_id": "3", "title": "El consejo"}
    assert page.locator(".hoard-copilot-asked").inner_text().startswith("El consejo")


def test_what_could_not_be_saved_is_not_said_to_be_done_tonight(world):
    page = world.page
    queued = lambda: [body["uri"] for path, body in world.asked if path == "/api/night/queue"]      # noqa: E731
    page.evaluate("void (hoardGestures.prepare = (thing) => (thing.title === 'Una página' ? { title: 'Una página', url: 'https://ejemplo.org/', type: 'link/url' } : thing))")      # nothing keeps it: it comes back without an address
    page.evaluate("hoardGestures.tonight([{ title: 'Una página', url: 'https://ejemplo.org/', type: 'link/url' }])")
    notes = page.locator("hoard-gestures .h-toast")
    notes.filter(has_text="No se hará esta noche, porque no se ha podido guardar: Una página").wait_for()
    assert queued() == [] and notes.count() == 1
    page.evaluate("u => hoardGestures.tonight([{ title: 'Una página', url: 'https://ejemplo.org/', type: 'link/url' }, { uri: u, title: 'La casa', type: 'text' }])", ROWS[0][0])
    notes.filter(has_text=": La casa").wait_for()          # and of two things, each is told as it is
    assert queued() == [ROWS[0][0]] and notes.filter(has_text="No se hará esta noche").count() >= 1


def test_words_find_a_thing_with_its_passage_and_space_looks_at_it(world):
    page = world.page
    page.keyboard.press("Control+k")
    page.keyboard.type("carta escondida")
    row = page.locator("hoard-gestures .pal-l .h-fila.dos")
    row.wait_for()
    assert "Capítulo 7" in row.inner_text() and row.locator("mark").inner_text() == "carta" and row.locator(".trozo").inner_text().startswith("…")
    assert row.locator("mark").bounding_box()["x"] < row.bounding_box()["x"] + row.bounding_box()["width"] - 60           # in sight, not cut away
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("Space")
    page.locator("hoard-gestures .h-vistazo").wait_for()
    assert page.locator("hoard-gestures .h-vistazo .cab b").inner_text() == "Capítulo 7"
    page.wait_for_function("CSS.highlights.get('hoard-found')?.size === 1")                                             # lit where it is, and in sight
    word = page.evaluate("(() => { const r = [...CSS.highlights.get('hoard-found')][0]; const b = r.getBoundingClientRect(); return [r.toString(), b.top, b.bottom, innerHeight]; })()")
    assert word[0] == "carta" and 0 < word[1] < word[2] < word[3]
    page.keyboard.press("Escape")
    page.keyboard.press("Enter")
    page.wait_for_timeout(400)
    assert ("/api/find/picked", {"q": "carta escondida", "uri": "hoard://other/chapter/7"}) in world.asked


def test_a_thing_leaves_the_page_as_a_file_and_a_dropped_one_stays_where_it_is(world):
    page = world.page
    out = page.evaluate("""async () => {
        const row = document.querySelector('[data-hoard-thing]'), data = new DataTransfer(); row.draggable = true;
        row.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true})); await new Promise((r) => setTimeout(r, 300));
        row.dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer: data})); row.dispatchEvent(new DragEvent('dragend', {bubbles: true}));
        return data.getData('DownloadURL');
    }""")
    assert out.startswith("application/octet-stream:") and ".pdf:http://demo.test/" in out and "type=document%2Fpdf" in out
    page.evaluate("""() => { hoardGestures.pathsOf = (files) => files.map((f) => (f.name === 'a.stl' ? 'E:\\\\piezas\\\\a.stl' : 'C:\\\\Users\\\\example-user\\\\AppData\\\\Local\\\\Temp\\\\b.png'));
        return hoardGestures.tray.addFiles([new File(['x'], 'a.stl'), new File(['y'], 'b.png')]); }""")
    kept = [(path, body) for path, body in world.asked if path.startswith("/api/tray/")]
    assert kept[0] == ("/api/tray/add", {"items": [{"path": "E:\\piezas\\a.stl", "title": "a.stl"}]})
    assert (kept[1][0], kept[1][1]["name"]) == ("/api/tray/file", "b.png")            # lent for the drop: its bytes are kept


def test_the_palette_takes_what_comes_while_it_is_open(world):
    page = world.page
    page.evaluate("() => { window.pal = hoardGestures.palette({things: []}); }")
    page.keyboard.type("pre")
    page.evaluate("u => pal.take([{uri: u}])", ROWS[0][0])
    page.locator("hoard-gestures [role=option]", has_text="Presentación").wait_for()
    assert page.evaluate("pal.input.value") == "pre" and page.evaluate("pal.things().length") == 1
def test_the_palette_goes_to_its_ends_with_control_home_and_end(world):
    page = world.page
    page.click("li >> nth=2")
    page.keyboard.press("Control+k")
    page.locator("hoard-gestures [role=option]").nth(1).wait_for()
    where = """() => { const o = [...document.querySelector('hoard-gestures').shadowRoot.querySelectorAll('[role=option]')];
        return [o.findIndex(x => x.getAttribute('aria-selected') === 'true'), o.length]; }"""
    page.keyboard.press("Control+End")
    at, total = page.evaluate(where)
    assert total > 1 and at == total - 1
    page.keyboard.press("Control+Home")
    assert page.evaluate(where)[0] == 0


def test_space_in_the_empty_palette_looks_at_what_is_in_front(world):
    page = world.page
    page.evaluate("u => { hoardGestures.palette({things: [u]}); }", ROWS[0][0])
    page.keyboard.press("Space")
    page.locator("hoard-gestures dialog .h-vistazo").wait_for()
    page.keyboard.press("Escape")
    page.keyboard.type("a b")
    assert page.evaluate("document.querySelector('hoard-gestures').shadowRoot.querySelector('.h-paleta input').value") == "a b"
