"""Hold and talk, with a real browser, a recorded voice as its microphone and a made-up Hub behind the page."""
from __future__ import annotations

import base64
import io
import json
import math
import struct
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

pytest.importorskip("playwright")
from hoard_link import fam_gestures                                               # noqa: E402

PAGE = ('<!doctype html><html lang="es"><head><title>Demo</title><meta name="viewport" content="width=device-width,initial-scale=1"></head><body><input id="field" value="Hola"><button id="mic" data-hoard-talk>Hablar</button>'
        '<ul><li tabindex="0" aria-selected="true" data-hoard-thing="hoard://demo/paper/1" data-hoard-type="text">La casa</li></ul>'
        '<script>window.hoardGestures={actions:[{id:"pay",title:{es:"Marcar pagado",en:"Mark as paid"},when:t=>t.length>0,run:t=>{window.paid=t.map(x=>x.id)}}]}</script>'
        '<script type="module" src="/api/family/gestures.js"></script></body></html>')
KEEP = {"n": 1, "do": "keep", "ok": True, "changes_data": True, "waits": True, "icon": "ok", "title": {"es": "Conservar «La casa»", "en": "Keep"}, "detail": {"es": "Writer", "en": "Writer"},
        "with": {"uri": "hoard://demo/paper/1", "title": "La casa"}, "others": [{"uri": "hoard://demo/paper/2", "title": "Las cuentas"}]}
DROP = {**KEEP, "n": 2, "do": "discard", "title": {"es": "Descartar «Carcasa»", "en": "Discard"}, "with": {"uri": "hoard://demo/model/2", "title": "Carcasa"}, "others": []}


def plan(*steps, **more):
    return {"id": "t_1", "text": "…", "lang": "es", "steps": list(steps), "confirm": any(s["changes_data"] for s in steps), "ready": True, "say": "", "ms": 2, **more}


class Hub:
    """The routes of the Hub the window calls, and what they were told. A real server: the audio thread loads its own file."""

    def __init__(self, page, plan_):
        self.told = True                                         # nobody has to be told that the button talks
        self.short = {}                                          # what one thing heard means, when it is not the plan
        self.page, self.plan, self.pieces, self.did, self.asked, self.lose, self.kept, self.away, self.says, self.spoken = page, plan_, [], [], [], 0, [], False, [], []
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                hub.answer(self, None)

            def do_POST(self):
                hub.answer(self, json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}"))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        page.goto(f"http://127.0.0.1:{self.server.server_port}/")
        page.wait_for_function("window.hoardGestures && window.hoardGestures.dictate && document.querySelector('hoard-gestures')")

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def answer(self, request, body):
        path = urlsplit(request.path).path

        def send(data, kind="application/json"):
            data = data if isinstance(data, bytes) else data.encode() if isinstance(data, str) else json.dumps(data).encode()
            request.send_response(200)
            request.send_header("Content-Type", kind)
            request.send_header("Content-Length", str(len(data)))
            request.end_headers()
            request.wfile.write(data)

        if path == "/":
            return send(PAGE, "text/html; charset=utf-8")
        if packed := fam_gestures.serve_file(path):
            return send(packed[0], packed[1])
        if path == fam_gestures.INFO_PATH:
            return send({"ok": True, "app": "demo", "name": "Demo", "hub": "", "things": False, "open": []})
        self.asked.append((path, body))
        if self.away:
            request.close_connection = True
            return request.connection.close()
        if path == "/api/talk/later":
            self.kept.append(body)
            return send({"ok": True, "late": True})
        if path == "/api/talk":
            return send({"ok": True, "listen": {"ready": True}, "speak": {"ready": True}, "told": bool(self.told)})
        if path == "/api/talk/told":
            if self.told is None:
                return request.send_error(403)
            self.told = True
            return send({"ok": True})
        if path == "/api/talk/turn":
            return send({"ok": True, "turn": "a" * 32, "encoding": "adpcm"})
        if path.endswith("/audio"):
            if self.lose:
                self.lose -= 1
                request.close_connection = True
                return request.connection.close()
            self.pieces.append(body)
            heard = (self.says.pop(0) if self.says else "conserva la casa") if body["final"] else "conserva"
            return send({"ok": True, "text": heard, "final": body["final"], "heard_ms": 5, **({"plan": self.short.get(heard, self.plan)} if body["final"] else {})})
        if path == "/api/talk/read":
            return send({"ok": True, "plan": self.plan})
        if path == "/api/talk/do":
            self.did.append(body)
            return send({"ok": True, "results": [], "said": {"es": "Conservado: La casa", "en": "Kept"}, "undo": True})
        if path == "/api/talk/speech":
            self.spoken.append(body["text"])
            sound = io.BytesIO()
            with wave.open(sound, "wb") as out:
                out.setparams((1, 2, 16000, 0, "NONE", ""))
                out.writeframes(b"\0\0" * 3200)
            return send(sound.getvalue(), "audio/wav")
        if path == "/api/talk/ask":
            return send({"ok": True, "said": {"es": "Se lo dejo a Faustus", "en": "Faustus is on it"}})
        if path == "/api/talk/undo":
            self.did.append("undo")
            return send({"ok": True, "said": {"es": "Deshecho", "en": "Undone"}})
        return send({"ok": True, "items": [], "apps": [], "things": [], "groups": [], "routes": []})

    @property
    def window(self):
        return self.page.locator(".voz")


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    from playwright.sync_api import Error, sync_playwright
    sound = tmp_path_factory.mktemp("mic") / "voice.wav"
    with wave.open(str(sound), "wb") as out:                   # a second and a half of voice, then silence, again and again
        out.setparams((1, 2, 48000, 0, "NONE", ""))
        out.writeframes(b"".join(struct.pack("<h", int(12000 * math.sin(i / 20)) if i < 72000 else 0) for i in range(48000 * 4)))
    with sync_playwright() as pw:
        try:
            found = pw.chromium.launch(args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", f"--use-file-for-fake-audio-capture={sound}", "--autoplay-policy=no-user-gesture-required"])
        except Error as exc:
            pytest.skip(f"no browser here: {exc}")
        yield found
        found.close()


@pytest.fixture
def talk(browser):
    pages = []

    def start(plan_, **context):
        page = browser.new_page(permissions=["microphone"], **context)
        pages.append(Hub(page, plan_))
        return pages[-1]

    yield start
    for hub in pages:
        hub.page.close()
        hub.close()


def samples(pieces):
    return sum((len(base64.b64decode(p["data_base64"])) - 4) * 2 for p in pieces if p["data_base64"])


def test_holding_ctrl_k_talks_and_a_yes_does_it(talk):
    hub = talk(plan(KEEP, DROP))
    page = hub.page
    page.locator("li").click()
    page.keyboard.down("Control")
    page.keyboard.down("k")                                     # the palette, at once
    page.locator(".h-paleta").wait_for()
    page.keyboard.down("k")                                     # still down: the key repeats
    hub.window.get_by_text("Suelta para verlo").wait_for()
    page.wait_for_timeout(1300)
    page.keyboard.up("k")
    page.keyboard.up("Control")
    hub.window.get_by_text("Conservar «La casa»").wait_for()
    assert hub.window.locator("textarea").input_value() == "conserva la casa" and hub.did == []
    turn = next(body for path, body in hub.asked if path == "/api/talk/turn")
    assert turn["selected"][0]["uri"] == "hoard://demo/paper/1" and [r["id"] for r in turn["rows"]] == ["app:pay"]
    assert [p["seq"] for p in hub.pieces] == list(range(len(hub.pieces))) and len(hub.pieces) >= 3 and [p["final"] for p in hub.pieces].count(True) == 1
    assert samples(hub.pieces) > 16000
    hub.window.get_by_role("button", name="Las cuentas").click()               # another of the things it could be
    hub.window.get_by_text("Conservar «Las cuentas»").wait_for()
    hub.window.locator("input[type=checkbox]").nth(1).uncheck()                # and only one of the two
    page.keyboard.press("Enter")
    page.get_by_text("Conservado: La casa").wait_for()
    assert hub.did == [{"plan": "t_1", "steps": [1], "choose": {"1": 0}}]
    page.get_by_role("button", name="Deshacer").click()
    page.get_by_text("Deshecho").wait_for()
    assert hub.did[-1] == "undo"


def test_a_tap_listens_until_the_person_stops(talk):
    look = {**KEEP, "do": "answer", "changes_data": False, "waits": False, "title": {"es": "Mañana tienes 1 cosa: Dentista, a las 17:00.", "en": "…"}, "detail": {"es": "", "en": ""}, "others": [],
            "lines": [{"title": "Dentista", "uri": "hoard://people/reminder/7", "detail": {"es": "mañana 17:00", "en": "tomorrow"}}]}
    hub = talk(plan(look))
    hub.page.locator("#mic").click()
    hub.window.get_by_text("Mañana tienes 1 cosa").wait_for(timeout=12000)
    assert hub.window.get_by_role("button", name="Dentista").is_visible() and hub.did == []
    assert not hub.window.get_by_role("button", name="Hacerlo").is_visible()


def test_what_was_misheard_is_corrected_by_typing(talk):
    hub = talk(plan(KEEP))
    hub.page.locator("#mic").click()
    hub.window.get_by_text("Conservar «La casa»").wait_for(timeout=12000)
    with hub.page.expect_response("**/api/talk/read"):
        hub.window.locator("textarea").fill("conserva las cuentas")
    assert ("/api/talk/read", "conserva las cuentas") in [(p, (b or {}).get("text")) for p, b in hub.asked]


def test_a_lost_answer_repeats_the_same_piece(talk):
    hub = talk(plan(KEEP))
    hub.lose = 2
    hub.page.locator("#mic").click()
    hub.window.get_by_text("Conservar «La casa»").wait_for(timeout=15000)
    assert [p["seq"] for p in hub.pieces] == list(range(len(hub.pieces)))


def test_hands_free_asks_aloud_takes_a_yes_and_ends_when_told(talk):
    hub = talk(plan(KEEP, say="Conservar La casa. ¿Lo hago?"))
    hub.says = ["conserva la casa", "vale lo de la casa y las cuentas no", "sí, hazlo", "termina"]        # the second is another order, not a yes
    hub.page.evaluate("window.hoardGestures.handsFree(true)")
    hub.page.get_by_text("Conservado: La casa").first.wait_for(timeout=60000)
    hub.window.wait_for(state="detached", timeout=40000)
    assert hub.did == [{"plan": "t_1", "steps": [1], "choose": {}}] and hub.spoken == ["Conservar La casa. ¿Lo hago?"] * 2 + ["Conservado: La casa"] and hub.says == []


def test_hands_free_keeps_the_question_when_it_hears_nothing(talk):
    hub = talk(plan(KEEP, say="Conservar La casa. ¿Lo hago?"))
    hub.says = ["conserva la casa", "", "Same.", "See.", "termina"]            # nothing, a yes that was not heard as one, and another as it is often written
    hub.short = {"Same.": plan({"n": 1, "do": "ask", "ok": True, "changes_data": False, "waits": False, "icon": "faustus", "title": {"es": "Preguntar a Faustus", "en": "Ask Faustus"}, "detail": {"es": "", "en": ""}, "text": "Same."})}
    hub.page.evaluate("window.hoardGestures.handsFree(true)")
    hub.page.get_by_text("Conservado: La casa").first.wait_for(timeout=60000)
    hub.window.wait_for(state="detached", timeout=40000)
    assert hub.spoken == ["Conservar La casa. ¿Lo hago?", "¿Sí o no?", "Conservado: La casa"] and len(hub.did) == 1 and hub.says == []
    turns = [b.get("answer") for p, b in hub.asked if p == "/api/talk/turn"]
    assert turns[:4] == [None, True, True, True]
    assert samples(hub.pieces) < 16000 * 3.4 * 5                 # the silence before each one stays here


def test_hands_free_leaves_a_question_to_faustus_and_goes_on_listening(talk):
    hub = talk(plan({"n": 1, "do": "ask", "ok": True, "changes_data": False, "waits": False, "icon": "faustus", "title": {"es": "Preguntar a Faustus", "en": "Ask Faustus"}, "detail": {"es": "", "en": ""}, "text": "¿Cuánto he gastado en luz?"}))
    hub.says = ["cuánto he gastado en luz", "termina"]
    hub.page.evaluate("window.hoardGestures.handsFree(true)")
    hub.window.wait_for(state="attached")
    hub.window.wait_for(state="detached", timeout=60000)
    assert [b["text"] for p, b in hub.asked if p == "/api/talk/ask"] == ["¿Cuánto he gastado en luz?"] and hub.spoken == ["Se lo dejo a Faustus"] and hub.says == []


def test_without_a_connection_the_turn_waits_and_leaves_later(talk):
    hub = talk(plan(KEEP))
    hub.page.evaluate("window.hoardGestures.canDictate()")
    hub.away = True
    hub.page.locator("#mic").click()
    hub.window.get_by_text("Sin conexión: se guarda").wait_for(timeout=12000)
    hub.page.get_by_text("Guardado. Se mira al volver la conexión").wait_for(timeout=12000)
    hub.window.wait_for(state="detached")
    assert hub.page.evaluate("window.hoardOffline.waiting().then((w) => w.map((x) => x.url))") == ["/api/talk/later"] and not hub.kept
    hub.away = False
    hub.page.evaluate("window.hoardOffline.flush()")
    hub.page.wait_for_function("window.hoardOffline.waiting().then((w) => !w.length)")
    body, = hub.kept
    assert len(body["pieces"]) == 1 and body["said_at"].endswith("Z") and body["encoding"] == "adpcm" and samples([{"data_base64": p} for p in body["pieces"]]) > 16000
    assert hub.page.evaluate("window.hoardGestures.canDictate()")


def test_dictating_into_a_field(talk):
    hub = talk(plan(KEEP))
    got = hub.page.evaluate("""async () => { const field = document.querySelector('#field'); field.focus(); field.setSelectionRange(4, 4); let inputs = 0; field.addEventListener('input', () => { inputs += 1; });
        const held = window.hoardGestures.dictate(field, {vocabulary: ['Nereida']}); await new Promise((r) => setTimeout(r, 1500)); const text = await held.stop(); return {text, value: field.value, inputs, can: await window.hoardGestures.canDictate()}; }""")
    assert got["text"] == "conserva la casa" and got["value"] == "Hola conserva la casa" and got["inputs"] >= 1 and got["can"]
    turn = next(body for path, body in hub.asked if path == "/api/talk/turn")
    assert turn["dictate"] and turn["selected"][0]["title"] == "Nereida"
    field = hub.page.evaluate("""async () => { const field = document.querySelector('#field'); field.value = 'Hola'; const stop = new AbortController(); const held = window.hoardGestures.dictate(field, {signal: stop.signal});
        await new Promise((r) => setTimeout(r, 1200)); stop.abort(); return held.done.then(() => 'no', (e) => e.name + field.value); }""")
    assert field == "AbortErrorHola"


def test_without_permission_it_says_how_to_give_it(browser):
    page = browser.new_page()
    page.add_init_script("navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException('no', 'NotAllowedError'))")
    hub = Hub(page, plan(KEEP))
    page.locator("#mic").click()
    hub.window.get_by_text("El navegador no deja usar el micrófono").wait_for()
    page.close()
    hub.close()


def test_on_a_phone_the_button_of_faustus_talks_when_it_is_held(talk, browser):
    page = browser.new_page(permissions=["microphone"], viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True)
    page.add_init_script("""addEventListener('DOMContentLoaded', () => { document.querySelector('#mic').remove(); window.opened = 0;
        document.body.insertAdjacentHTML('beforeend', '<button class="hoard-copilot-toggle" style="position:fixed;right:14px;bottom:14px;width:44px;height:44px" onclick="opened++">F</button>'); })""")
    hub = Hub(page, plan(KEEP))
    key = page.locator(".hoard-copilot-toggle")
    page.wait_for_function("document.querySelector('.hoard-copilot-toggle').getAttribute('aria-description')")
    page.wait_for_timeout(1500)
    assert not page.locator(".pista-voz").count()                                                        # it was said before, in some app
    box = key.bounding_box()
    page.mouse.click(box["x"] + 10, box["y"] + 10)
    assert page.evaluate("opened") == 1 and not hub.window.count()                                       # a tap is still Faustus
    page.mouse.move(box["x"] + 10, box["y"] + 10)
    page.mouse.down()
    hub.window.get_by_text("Suelta para verlo").wait_for()
    page.wait_for_timeout(900)
    page.mouse.move(box["x"] + 200, box["y"] - 200)
    hub.window.get_by_text("Suelta para cancelar").wait_for()
    page.mouse.up()
    hub.window.wait_for(state="detached")
    assert not any(p["final"] for p in hub.pieces) and page.evaluate("opened") == 1
    assert page.evaluate("[...document.querySelector('hoard-gestures').shadowRoot.querySelectorAll('*')].filter((n) => getComputedStyle(n).position === 'fixed' && n.offsetHeight > 20 && n.offsetHeight < 60).length") == 0
    page.close()
    hub.close()


PHONE = """addEventListener('DOMContentLoaded', () => { document.querySelector('#mic').remove();
    document.body.insertAdjacentHTML('beforeend', '%s<button class="hoard-copilot-toggle" style="position:fixed;right:14px;bottom:14px;width:44px;height:44px">F</button>'); })"""


@pytest.mark.parametrize("around, place", [
    ("", "above"),
    ('<button style="position:fixed;right:0;bottom:66px;width:390px;height:40px">Escribir</button>', "beside"),
    ('<p style="position:fixed;margin:0;right:0;bottom:66px;width:390px">Lo que se lee aquí debajo ocupa la línea entera de la pantalla</p>', "beside"),
    ('<button style="position:fixed;right:0;bottom:66px;width:390px;height:40px">Todo</button><a href="#x" style="position:fixed;left:0;bottom:20px;width:320px;height:30px">Escribir</a>', None)])
def test_that_the_button_can_be_held_is_said_once_and_where_it_covers_nothing(browser, around, place):
    context = browser.new_context(permissions=["microphone"], viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True, locale="es-ES")
    context.add_init_script(PHONE % around)
    hub = Hub(context.new_page(), plan(KEEP))
    hub.told = False
    hub.page.reload()
    note = hub.page.locator(".pista-voz")
    if place is None:
        hub.page.wait_for_timeout(3000)
        assert not note.count() and hub.told is False                                                    # another page will say it
    else:
        note.get_by_text("Mantén pulsado para hablar").wait_for(timeout=8000)
        seen, key = note.bounding_box(), hub.page.locator(".hoard-copilot-toggle").bounding_box()
        assert seen["y"] + seen["height"] <= key["y"] if place == "above" else seen["x"] + seen["width"] <= key["x"]
        note.wait_for(state="detached", timeout=2600)
        assert hub.told is True
        other = browser.new_context(permissions=["microphone"], viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True, locale="es-ES")
        other.add_init_script(PHONE % "")
        page = other.new_page()                                                                          # another browser: the Hub knows
        page.goto(hub.page.url)
        page.wait_for_function("document.querySelector('.hoard-copilot-toggle')?.getAttribute('aria-description')")
        page.wait_for_timeout(1500)
        assert not page.locator(".pista-voz").count()
        other.close()
    context.close()
    hub.close()


def test_a_page_that_cannot_write_down_that_it_was_said_says_nothing(browser):
    context = browser.new_context(permissions=["microphone"], viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True, locale="es-ES")
    context.add_init_script(PHONE % "")
    hub = Hub(context.new_page(), plan(KEEP))
    hub.told = None                                                                                      # a tab without a session of the Hub
    hub.page.evaluate("document.cookie = 'hoard-told=; path=/; max-age=0'")
    hub.page.reload()
    with hub.page.expect_response("**/api/talk/told", timeout=8000):
        pass
    hub.page.wait_for_timeout(700)
    assert not [n for n in hub.page.locator(".pista-voz").all() if n.is_visible()] and "hoard-told" not in hub.page.evaluate("document.cookie")
    context.close()
    hub.close()


def test_the_key_that_does_it_is_lit_in_a_page_without_the_theme(talk):
    """The windows bring their own look: a page without the theme of the family has it whole."""
    hub = talk(plan(KEEP, DROP))
    hub.page.evaluate("window.hoardGestures.talk({ text: 'conserva la casa y descarta la carcasa' })")
    hub.window.locator(".paso").first.wait_for()
    seen = hub.page.evaluate("""() => { const root = document.querySelector('hoard-gestures').shadowRoot; const box = root.querySelector('.voz .h-cas').getBoundingClientRect();
        return [getComputedStyle(root.querySelector('.voz .h-btn-1')).backgroundColor !== getComputedStyle(root.querySelector('.voz')).backgroundColor, box.width === box.height && box.width <= 20]; }""")
    assert seen == [True, True]
