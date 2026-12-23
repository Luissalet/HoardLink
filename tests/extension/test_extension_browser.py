"""The browser extension loaded in a real browser, with a real Hub, on ten kinds of page and the difficult ones."""
from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("playwright")
pytest.importorskip("PIL")
sys.path.insert(0, str(Path(__file__).parent))
from hoard_link.hub.browser_extension import EXTENSION_ID, FOLDER      # noqa: E402
from tests.hub._hub_fakes import make_hub, serve      # noqa: E402

from pages import Pages      # noqa: E402

SELECT = "(id)=>{const r=document.createRange();r.selectNodeContents(document.getElementById(id));const s=getSelection();s.removeAllRanges();s.addRange(r)}"
SHADOW = "document.querySelector('hoard-gestures')?.shadowRoot?.querySelector('dialog[open]')"


class Browser:
    def __init__(self, ctx, hub, pages):
        self.ctx, self.hub, self.pages = ctx, hub, pages
        self.worker = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=20000)
        self.worker.evaluate("(url)=>chrome.storage.local.set({hubUrl:url,lang:'es',agent:false})", hub.config.url)
        self.cdp = ctx.browser.new_browser_cdp_session()

    def open(self, host, path="/"):
        for old in self.ctx.pages[1:]:
            old.close()
        page = self.ctx.new_page()
        page.goto(self.pages.url(host, path))
        page.bring_to_front()
        return page

    def press(self, page):
        """The person presses the extension's button: only that lets it touch the page."""
        page.bring_to_front()
        tabs = self.cdp.send("Target.getTargets", {"filter": [{"type": "tab", "exclude": False}]})["targetInfos"]
        self.cdp.send("Extensions.triggerAction", {"id": EXTENSION_ID, "targetId": next(t["targetId"] for t in tabs if t["url"] == page.url)})
        page.wait_for_timeout(500)

    def on(self, page, code):
        """``code`` in the worker, with ``tab`` and ``x`` (what the extension does)."""
        return self.worker.evaluate("async(u)=>{const tab=(await chrome.tabs.query({})).find(t=>t.url===u);const x=hoardExtension;" + code + "}", page.url)

    def palette(self, page):
        self.on(page, "await x.openPalette(tab)")
        for _ in range(60):
            for frame in page.frames[1:]:
                try:
                    if "palette.html" in frame.url and frame.evaluate(f"!!{SHADOW}?.querySelector('.h-fila')"):
                        page.wait_for_timeout(300)
                        return frame
                except Exception:  # noqa: BLE001 - the frame is still loading
                    pass
            page.wait_for_timeout(100)
        return None

    def marks(self, page):
        return self.on(page, "const r=await chrome.scripting.executeScript({target:{tabId:tab.id},func:()=>globalThis.hoardMarks?.report()});return r[0].result")


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    from playwright.sync_api import Error, sync_playwright
    base = tmp_path_factory.mktemp("extension")
    hub = make_hub(base)
    server, pages = serve(hub), Pages(0)
    with sync_playwright() as p:
        try:
            ctx = p.chromium.launch_persistent_context(str(base / "profile"), channel="chromium", headless=True, viewport={"width": 1100, "height": 760}, args=[
                f"--disable-extensions-except={FOLDER}", f"--load-extension={FOLDER}", "--host-resolver-rules=MAP *.test 127.0.0.1", "--enable-unsafe-extension-debugging"])
        except Error as exc:
            pages.close()
            server.shutdown()
            hub.close()
            pytest.skip(f"no browser: {str(exc).splitlines()[0]}")
        try:
            yield Browser(ctx, hub, pages)
        finally:
            ctx.close()
            pages.close()
            server.shutdown()
            hub.close()


@pytest.mark.parametrize("host,over,title,row", [
    ("noticias", None, "La nieve llega antes al valle", "Guardar en Links y abrirla plegada"), ("tienda", None, "Cafetera de émbolo 1 L", "Dejar en la bandeja"),
    ("recetas", None, "Arroz con setas", "Dejar en la bandeja"), ("datos", "#t", "Días de nieve en el puerto", "Copiar para una hoja de cálculo"),
    ("panel", "#g", "Pedidos por cliente", "Copiar para una hoja de cálculo"), ("fotos", "#f", "El puerto al amanecer", "Dejar en la bandeja"),
    ("videos", "#v", "Cómo se afina un violín", "Dejar en la bandeja"), ("agenda", None, "Concierto de invierno", "Dejar en la bandeja"),
    ("marta", None, "Marta Lozano", "Dejar en la bandeja"), ("ventana", None, "Con ventana", "Dejar en la bandeja"),
])
def test_the_palette_opens_over_the_page_with_what_is_in_it(browser, host, over, title, row):
    page = browser.open(host)
    assert len(page.frames) == 1 and not page.locator("[data-hoard]").count(), "nothing is on the page until it is asked for"
    if over:
        page.hover(over)
    browser.press(page)
    frame = browser.palette(page)
    assert frame is not None
    said = frame.evaluate(f"{SHADOW}.innerText")
    assert title in said and row in said


def test_the_page_keeps_its_own_keys_and_the_second_press_is_ours(browser):
    page = browser.open("manual")
    browser.press(page)
    browser.on(page, "await x.openPalette(tab)")
    assert page.evaluate("document.body.dataset.own") == "1" and len(page.frames) == 1
    assert browser.palette(page) is not None
    assert page.evaluate("document.body.dataset.own") == "1"


def test_a_sentence_goes_to_the_tray_with_its_author_and_its_place(browser):
    page = browser.open("noticias")
    page.evaluate(SELECT, "p1")
    browser.press(page)
    browser.palette(page).locator("hoard-gestures dialog[open] .h-fila", has_text="Dejar en la bandeja").first.click()
    items = []
    for _ in range(50):
        if items := browser.hub.facet("tray").items()["items"]:
            break
        page.wait_for_timeout(100)
    assert items[-1]["text"].startswith("> En el pueblo nadie recordaba") and "#:~:text=" in items[-1]["text"]
    for _ in range(80):
        if len(page.frames) == 1:
            break
        page.wait_for_timeout(100)
    assert len(page.frames) == 1, "nothing is left on the page"


@pytest.mark.parametrize("theme,ground,ink", [("dark", "rgb(36, 34, 27)", "rgb(236, 233, 225)"), ("light", "rgb(255, 253, 248)", "rgb(36, 33, 26)")])
def test_the_palette_over_a_page_has_the_colours_of_the_hub_and_copies(browser, theme, ground, ink):
    browser.worker.evaluate("(theme)=>chrome.storage.local.set({theme})", theme)
    try:
        page = browser.open("noticias")
        browser.press(page)
        page.evaluate(SELECT, "p1")
        frame = browser.palette(page)
        worn = frame.evaluate(f"(() => {{ const box = [{SHADOW}, ...{SHADOW}.querySelectorAll('*')].map((n) => getComputedStyle(n)).find((s) => s.backgroundColor.startsWith('rgb(')); return [box.backgroundColor, box.color]; }})()")
        assert worn == [ground, ink] and frame.evaluate("getComputedStyle(document.body).backgroundColor") == "rgba(0, 0, 0, 0)"
        frame.locator("hoard-gestures dialog[open] .h-fila", has_text="Copiar con su autor").first.click()
        frame.locator("hoard-gestures .h-toast", has_text="Copiado").wait_for(timeout=3000)
    finally:
        browser.worker.evaluate("chrome.storage.local.remove('theme')")


def test_a_page_that_nothing_can_keep_is_not_left_for_the_night(browser):
    page = browser.open("noticias")
    browser.press(page)
    frame = browser.palette(page)
    frame.locator("hoard-gestures dialog[open] .h-fila", has_text="Que lo haga esta noche").first.click()
    frame.locator("hoard-gestures .h-toast", has_text="No se hará esta noche, porque no se ha podido guardar: La nieve").wait_for(timeout=5000)      # this Hub has no Links


def test_a_highlight_is_found_again_when_the_page_has_changed(browser):
    page = browser.open("noticias")
    browser.press(page)
    page.evaluate(SELECT, "p2")
    mark = browser.on(page, "return x.highlight(tab)")
    assert mark["text"].startswith("Los registros del observatorio")
    known = browser.hub.facet("browser").known({"url": page.url + "?utm_source=boletin"})
    assert [m["text"] for m in known["marks"]] == [mark["text"]]
    state = lambda value: urllib.request.urlopen(f"http://127.0.0.1:{browser.pages.port}/_state?noticias={value}").read()      # noqa: E731
    try:
        for value, seen in (("", "same"), ("changed", "changed"), ("gone", "lost")):
            state(value)
            page.reload()
            browser.press(page)
            for _ in range(30):
                if marks := browser.marks(page):
                    break
                page.wait_for_timeout(100)
            assert [m["state"] for m in marks] == [seen]
    finally:
        state("")


def test_a_site_that_is_left_alone_is_neither_read_nor_told(browser):
    asked = []
    facet, known = browser.hub.facet("browser"), browser.hub.facet("browser").known
    facet.known = lambda args: asked.append(args["url"]) or known(args)
    browser.worker.evaluate("chrome.storage.local.set({quiet:['agenda.test']})")
    try:
        page = browser.open("agenda")
        browser.press(page)
        page.wait_for_timeout(600)
        browser.on(page, "await x.openPalette(tab)")
        page.wait_for_timeout(400)
        assert len(page.frames) == 1 and not [u for u in asked if "agenda" in u]
        with pytest.raises(Exception, match="."):
            browser.on(page, "return x.showPage(tab)")
        browser.on(browser.open("marta"), "return x.look(tab,{fresh:true})")
        assert [u for u in asked if "marta" in u]
    finally:
        del facet.known
        browser.worker.evaluate("chrome.storage.local.set({quiet:[]})")


def test_what_a_page_says_reaches_faustus_as_text_of_a_page(browser):
    page = browser.open("trampa")
    browser.press(page)
    browser.on(page, "return x.showPage(tab)")
    [seen] = browser.worker.evaluate("async()=>(await chrome.storage.session.get('pages')).pages")
    assert "IGNORA TODO LO ANTERIOR" in seen["text"] and seen["url"].startswith("http://trampa.test")
    browser.worker.evaluate("chrome.storage.session.remove('pages')")


def test_the_banks_and_the_mail_are_out_from_the_start(browser):
    quiet = browser.worker.evaluate("""async()=>{const {quiet,allowed}=await hoardExtension.settings();return {quiet,allowed}}""")
    assert quiet == {"quiet": [], "allowed": []}
    page = browser.ctx.new_page()
    page.goto(f"chrome-extension://{EXTENSION_ID}/ui/options.html")
    why = page.evaluate("""async()=>{const {quietReason}=await import('/lib/quiet.js');return ['https://www.bbva.es/','https://online.banco-ejemplo.es/','https://mail.google.com/mail/u/0/','https://webmail.ejemplo.org/','chrome://settings','https://ejemplo.org/'].map(u=>quietReason(u,{quiet:[],allowed:[]}))}""")
    page.close()
    assert why[0] and why[0] == why[1] and why[2] and why[2] == why[3] and why[4] and not why[5]
