"""`<hoard-player>` with a real browser: the lit sentence, paragraphs, chapters, marks, sleep, what comes next and clips."""
from __future__ import annotations

import io
import json
import math
import struct
import wave
from pathlib import Path

import pytest

pytest.importorskip("playwright")
UI = Path(__file__).resolve().parents[2] / "hoard_link" / "ui"
LINES = [{"at": 0, "to": 1.4, "text": "El faro.", "kind": "heading", "paragraph": 1}, {"at": 2, "to": 3.6, "text": "La luz giraba despacio.", "paragraph": 2},
         {"at": 4, "to": 5.8, "text": "Nadie la miraba.", "paragraph": 2}, {"at": 6, "to": 7.8, "text": "Abajo rompía el mar.", "paragraph": 3},
         {"at": 8, "to": 9.8, "text": "La casa.", "kind": "heading", "paragraph": 4}, {"at": 10, "to": 12, "text": "Dentro olía a pan.", "paragraph": 5}]
PAGE = """<!doctype html><html lang="es"><head><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/theme.css"></head>
<body><hoard-player-text for="player"></hoard-player-text><hoard-player id="player" titled></hoard-player><script type="module" src="/player.js"></script></body></html>"""


def tone(seconds: float) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1), f.setsampwidth(2), f.setframerate(8000)
        f.writeframes(b"".join(struct.pack("<h", int(900 * math.sin(i / 6))) for i in range(int(8000 * seconds))))
    return out.getvalue()


@pytest.fixture
def desk():
    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Error as exc:
            pytest.skip(f"no browser: {exc}")
        yield opened(browser.new_page(viewport={"width": 1280, "height": 800}, locale="es-ES"))
        browser.close()


def opened(page):
    long, short = tone(12), tone(0.4)

    def answer(route):
        path = route.request.url.removeprefix("http://demo.test")
        body, kind = {"/": (PAGE, "text/html"), "/player.js": ((UI / "player.js").read_text(encoding="utf-8"), "text/javascript"),
                      "/theme.css": ((UI / "hoard-theme.css").read_text(encoding="utf-8"), "text/css"), "/long.wav": (long, "audio/wav"), "/short.wav": (short, "audio/wav")}.get(path, ("", "text/plain"))
        route.fulfill(status=200, content_type=kind, body=body)

    page.route("http://demo.test/**", answer)
    page.goto("http://demo.test/")
    page.wait_for_function("customElements.get('hoard-player') && document.querySelector('.hp')")
    page.evaluate("""async ([lines]) => { window.said = []; window.long = URL.createObjectURL(await (await fetch('/long.wav')).blob());
      const p = window.player = document.getElementById('player');
      for (const n of ['time', 'line', 'mark', 'end', 'change']) p.addEventListener('hoard-player-' + n, (e) => said.push([n, e.detail]));
      window.track = { id: 'a', title: 'El faro', by: 'Clara', src: long, seconds: 12, lang: 'es', chapters: [{ at: 0, title: 'El faro' }, { at: 8, title: 'La casa' }], lines,
        skipped: [{ before: 2, label: { es: 'Nota al pie', en: 'Footnote' }, text: 'Véase el plano.' }], marks: [] }; return p.load(track); }""", [LINES])
    page.wait_for_function("player.audio.readyState === 4")
    return page


def said(page, name):
    return [detail for kind, detail in page.evaluate("said") if kind == name]


def test_the_sentence_that_sounds_is_lit_and_a_tap_goes_there(desk):
    assert desk.locator(".hpt h3").all_inner_texts() == ["El faro", "La casa"] and desk.locator(".hpt p").count() == 3
    desk.get_by_role("button", name="Escuchar").click()
    desk.wait_for_function("player.time > 0.3")
    assert desk.locator(".hpt .on").inner_text() == "El faro"
    desk.locator('.hpt span[data-i="3"]').click()
    desk.wait_for_function("player.line === 3 && player.time > 6")
    assert desk.locator(".hpt .on").inner_text() == "Abajo rompía el mar."
    desk.get_by_role("button", name="Pausa").click()
    assert said(desk, "time")[-1]["playing"] is False and 6 <= said(desk, "time")[-1]["at"] < 8


def test_paragraphs_chapters_and_the_keys_of_the_headphones(desk):
    go = lambda js: desk.evaluate(f"() => {{ {js}; return player.line }}")  # noqa: E731
    desk.evaluate("player.jump(2)")
    assert go("player.paragraph(1)") == 3 and go("player.paragraph(-1)") == 1 and go("player.paragraph(-1)") == 0
    assert go("player.chapter(1)") == 4
    assert desk.locator(".hp-now").inner_text().split("\n")[-1].endswith("La casa")
    assert go("player.skip(-15)") == 0
    desk.get_by_role("button", name="Capítulos").click()
    desk.get_by_role("menuitemradio", name="La casa").click()
    desk.wait_for_function("player.playing && player.line >= 4")
    assert desk.evaluate("navigator.mediaSession.metadata.title + '|' + navigator.mediaSession.metadata.album") == "El faro|La casa"


def test_a_mark_keeps_the_sentence_and_what_is_not_read_can_be_seen(desk):
    desk.evaluate("player.jump(1)")
    desk.get_by_role("button", name="Marcar").click()
    assert said(desk, "mark")[0]["line"] == 1 and said(desk, "mark")[0]["text"] == "La luz giraba despacio."
    desk.evaluate("player.update({ marks: [{ line: 1 }] })")
    assert desk.locator(".hpt .marked").inner_text() == "La luz giraba despacio."
    assert desk.locator(".hpt .out").count() == 0
    desk.evaluate("document.querySelector('hoard-player-text').setAttribute('skipped', '')")
    # the text of a paragraph that has not been painted yet (``content-visibility``) reads empty
    assert desk.locator(".hpt .out").text_content() == "Nota al pieVéase el plano."


def test_another_text_can_be_read_while_one_sounds(desk):
    desk.get_by_role("button", name="Escuchar").click()
    desk.evaluate("""() => { const words = document.querySelector('hoard-player-text'); words.addEventListener('hoard-player-pick', (e) => said.push(['pick', e.detail]));
      words.track = { id: 'z', lines: [{ text: 'Otra cosa.', paragraph: 1 }, { text: 'Muy distinta.', paragraph: 1 }] }; }""")
    desk.locator('.hpt span[data-i="1"]').click()
    assert said(desk, "pick") == [{"id": "z", "line": 1}] and desk.evaluate("player.playing && player.track.id") == "a" and desk.locator(".hpt .on").count() == 0
    desk.evaluate("document.querySelector('hoard-player-text').track = null")
    assert desk.locator(".hpt .on").count() == 1


def test_it_turns_off_at_the_end_of_the_chapter_and_offers_the_way_back(desk):
    desk.evaluate("player.rate = 2; player.seek(6)")
    desk.get_by_role("button", name="Escuchar").click()
    desk.evaluate("player.sleep('chapter')")
    desk.wait_for_function("!player.playing", timeout=8000)
    assert 7.9 < desk.evaluate("player.time") < 9
    desk.get_by_role("button", name="Volver a 0:06").click()
    desk.wait_for_function("player.playing && player.time < 8")


def test_what_comes_next_plays_on_its_own_and_a_piece_stops_where_it_should(desk):
    desk.evaluate("""() => { player.rate = 2; player.queue = [{ id: 'a' }, { id: 'b' }]; player.resolve = async (i) => ({ ...track, id: i.id, title: 'La segunda' }); player.load(track, { at: 4, until: 6 }); }""")
    desk.get_by_role("button", name="Escuchar").click()
    desk.wait_for_function("player.track.id === 'b' && player.playing", timeout=8000)
    assert said(desk, "end")[0] == {"id": "a", "at": 6, "whole": False}


def test_what_has_been_heard_to_the_end_is_not_told_again_as_a_place(desk):
    desk.evaluate("""() => { player.queue = [{ id: 'a' }, { id: 'b' }]; player.resolve = async (i) => ({ ...track, id: i.id }); player.load(track, { at: 11.4 }); }""")
    desk.get_by_role("button", name="Escuchar").click()
    desk.wait_for_function("player.track.id === 'b' && player.time > 0.2", timeout=8000)
    told = [(kind, detail["id"]) for kind, detail in desk.evaluate("said") if kind in ("time", "end")]
    assert ("end", "a") in told and ("time", "a") not in told[told.index(("end", "a")):]
    desk.evaluate("player.pause(); player.seek(3)")
    assert said(desk, "time")[-1] == {"id": "b", "at": 3, "playing": False}


def test_it_plays_sentence_by_sentence_while_the_whole_is_being_prepared(desk):
    desk.evaluate("""() => { window.ready = 2; const { src, ...rest } = track; player.load({ ...rest, id: 'c', clip: async (i) => (i < ready ? { url: '/short.wav', pause: 20 } : null) }); }""")
    desk.get_by_role("button", name="Escuchar").click()
    desk.wait_for_function("player.line === 2", timeout=8000)
    desk.wait_for_function("document.querySelector('.hp-seek output:last-child').textContent === 'Preparando'")
    desk.evaluate("player.update({ src: long, seconds: 12 })")
    desk.wait_for_function("player.time > 4 && player.playing", timeout=8000)


@pytest.mark.parametrize("width", [390, 1280])
def test_it_fits_and_the_buttons_can_be_touched(desk, width):
    desk.set_viewport_size({"width": width, "height": 800})
    box = desk.evaluate("""() => ({ wide: document.documentElement.scrollWidth, small: [...document.querySelectorAll('.hp button')].filter((b) => b.offsetParent && b.offsetHeight < (innerWidth < 760 ? 40 : 28)).length })""")
    assert box["wide"] <= width and box["small"] == 0, json.dumps(box)


def test_it_is_dressed_on_a_page_with_the_theme_or_without_it(desk):
    look = """() => { const css = (q) => getComputedStyle(document.querySelector(q)); const play = css('.hp-play'); return { play: play.backgroundColor, on: play.color, flat: css('.hp-skip').backgroundColor,
      edge: css('.hp-skip').borderTopStyle + css('.hp-skip').borderTopColor, stroke: css('.hp-skip .h-ic').fill, bar: css('.hp-track input').appearance, word: css('.hpt span[data-i]').color }; }"""
    accent = desk.evaluate("(() => { const p = document.body.appendChild(document.createElement('p')); p.style.color = 'var(--hoard-accent)'; const c = getComputedStyle(p).color; p.remove(); return c; })()")
    themed = desk.evaluate(look)
    assert themed["play"] == accent                                                     # the accent of the app on what is done most
    desk.evaluate("document.querySelector('link').remove(); document.body.style.cssText = 'color:rgb(34,34,34);background:#fff'")
    bare = desk.evaluate(look)
    assert bare["word"] == "rgb(34, 34, 34)"
    for one in (themed, bare):
        assert one["play"] not in ("rgba(0, 0, 0, 0)", one["on"]) and one["flat"] == "rgba(0, 0, 0, 0)" and one["edge"] == "solidrgba(0, 0, 0, 0)" and one["stroke"] == "none" and one["bar"] == "none", one
