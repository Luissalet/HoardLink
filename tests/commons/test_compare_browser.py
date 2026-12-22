"""<hoard-compare> in a real browser: from code, from the look and from the palette, chosen piece by piece with the keyboard."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright")
from .test_gestures_browser import world                                           # noqa: E402, F401 - the page and its made-up Hub

BEFORE = "Marta llegó al faro cuando ya era de noche. La puerta estaba abierta.\n\nNadie contestó."
AFTER = "Marta llegó al faro de noche. La puerta estaba abierta.\n\nNadie contestó. No había llave."
SHOW = """(how) => new Promise((done) => { const n = document.createElement('hoard-compare'); window.pair = n; n.addEventListener('hoard-compare', (e) => done(e.detail.error || e.detail.result.summary.es)); setTimeout(() => done(null), 8000);
  const [a, b, choose] = how; if (choose) n.setAttribute('choose', ''); document.body.append(n); n.before = a; n.after = b; })"""


def test_the_two_versions_are_given_as_properties_and_the_methods_of_that_name_stay(world):  # noqa: F811
    page = world.page
    assert page.evaluate(SHOW, [{"edad": 34}, {"edad": 35}, False]) == "Edad: 34 → 35"
    assert page.evaluate("() => { const n = document.createElement('hoard-compare'); document.body.append(n); n.before('uno'); n.after('dos'); return [n.previousSibling.data, n.nextSibling.data]; }") == ["uno", "dos"]


def test_the_changes_are_walked_and_chosen_with_the_keyboard(world):  # noqa: F811
    page = world.page
    assert page.evaluate(SHOW, [BEFORE, AFTER, True]) == "Una frase más corta, una frase nueva"
    page.evaluate("pair.shadowRoot.querySelector('.cmp').focus()")
    foot = lambda: page.evaluate("pair.shadowRoot.querySelector('.que').textContent")  # noqa: E731
    page.keyboard.press("j")
    assert foot() == "Párrafo 1, frase 1"
    page.keyboard.press("x")                                                       # it is not kept, and on to the next one
    assert foot() == "Párrafo 2, frase 2: se añade"
    assert page.evaluate("pair.merged") == BEFORE + " No había llave."


def test_an_earlier_version_is_compared_from_the_look_and_only_part_of_it_taken(world):  # noqa: F811
    page = world.page
    blocks = lambda text: {"ok": True, "uri": "hoard://demo/paper/1", "type": "text", "title": "La casa", "blocks": [{"as": "text", "text": text, "format": "plain"}]}  # noqa: E731
    page.route("**/api/things/versions*", lambda r: r.fulfill(json={"ok": True, "versions": [{"revision": "r2", "now": True, "since": "2026-12-22T10:00:00Z"}, {"revision": "r1", "now": False, "since": "2026-12-20T18:00:00Z", "title": "La casa"}]}))
    page.route("**/api/things/preview*", lambda r: r.fulfill(json={**blocks(BEFORE), "revision": "r1", "asked": "r1"} if "revision=r1" in r.request.url else blocks(AFTER)))
    page.locator("li").first.focus()
    page.keyboard.press("Space")
    inside = lambda find: f"document.querySelector('hoard-gestures').shadowRoot.{find}"  # noqa: E731
    page.wait_for_function(inside("querySelector('.ficha')?.textContent.includes('Versiones anteriores')"))
    page.evaluate("() => { const s = document.querySelector('hoard-gestures').shadowRoot; [...s.querySelectorAll('.ficha h3')].find((n) => n.textContent === 'Versiones anteriores').nextElementSibling.click(); }")
    page.wait_for_function(inside("querySelector('hoard-compare')?.result"))
    assert page.evaluate(inside("querySelector('hoard-compare').result.summary.es")) == "Una frase más corta, una frase nueva"
    page.keyboard.press("Escape")
    page.wait_for_function("!" + inside("querySelector('hoard-compare')"))
    page.evaluate("""([a, b]) => { hoardGestures.compare(a, b, { apply: (merged, chosen) => { window.taken = [merged, chosen.kept, chosen.discarded]; } }).then(async (w) => {
        while (!w.element.result) await new Promise((r) => setTimeout(r, 30)); w.element.discard(['c1']); window.ready = 1; }); }""", [BEFORE, AFTER])
    page.wait_for_function("window.ready")
    page.keyboard.press("Control+Enter")
    page.wait_for_function("window.taken")
    assert page.evaluate("window.taken") == [BEFORE + " No había llave.", ["c2"], ["c1"]]


def test_two_things_are_compared_from_the_palette(world):  # noqa: F811
    page = world.page
    page.evaluate("() => { for (const n of [...document.querySelectorAll('li')].slice(0, 2)) n.setAttribute('aria-selected', 'true'); }")
    page.keyboard.press("Control+k")
    page.wait_for_function("document.querySelector('hoard-gestures').shadowRoot.querySelector('.pal-l')?.textContent.includes('Comparar')")
    row = page.evaluate("[...document.querySelector('hoard-gestures').shadowRoot.querySelectorAll('.pal-l .h-fila')].find((n) => n.textContent.includes('Comparar')).textContent")
    assert row.startswith("CompararLa casa, Las cuentas")


def test_two_of_the_same_kind_offer_the_comparison_first(world):  # noqa: F811
    page = world.page
    page.evaluate("() => { for (const n of [...document.querySelectorAll('li')].slice(0, 2)) { n.dataset.hoardType = 'text'; n.setAttribute('aria-selected', 'true'); } }")
    page.keyboard.press("Control+k")
    page.wait_for_function("document.querySelector('hoard-gestures').shadowRoot.querySelector('.pal-l .h-fila')?.textContent.startsWith('Comparar')")
    assert page.evaluate("document.querySelector('hoard-gestures').shadowRoot.querySelector('.pal-l h4').textContent") == "Con las dos"


SOLID = """(count) => { const n = Math.ceil(Math.sqrt(count / 2)); const make = (tall) => { const at = (i, j) => { const u = 0.001 + (i / n) * 3.139, v = (j / n) * 6.28318; const r = 20 + (u < 0.4 ? tall : 0); return [r * Math.sin(u) * Math.cos(v), r * Math.sin(u) * Math.sin(v), r * Math.cos(u)]; };
  const bytes = new DataView(new ArrayBuffer(84 + n * n * 2 * 50)); bytes.setUint32(80, n * n * 2, true); let o = 84; for (let i = 0; i < n; i += 1) for (let j = 0; j < n; j += 1) { const [a, b, c, d] = [at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)]; for (const face of [[a, b, c], [a, c, d]]) { face.flat().forEach((v, k) => bytes.setFloat32(o + 12 + k * 4, v, true)); o += 50; } }
  return URL.createObjectURL(new Blob([bytes])); }; return [make(0), make(2)]; }"""


def test_a_big_solid_is_seen_while_it_is_measured_and_everything_fits_under_a_new_title(world):  # noqa: F811
    page = world.page
    if not page.evaluate("Boolean(document.createElement('canvas').getContext('webgl'))"):
        pytest.skip("no WebGL here")
    view = "(name, src) => ({ type: 'mesh', title: name, blocks: [{ as: 'mesh', src, format: 'stl' }] })"
    page.evaluate(f"""() => {{ const [a, b] = ({SOLID})(40000); const view = {view}; const n = document.createElement('hoard-compare'); window.pair = n; n.style.height = '520px'; n.style.width = '900px';
        const look = () => {{ const said = n.shadowRoot?.querySelector('.mi'); if (said) {{ window.meanwhile = said.textContent; window.two = n.shadowRoot.querySelectorAll('canvas').length; }} else if (!n.result) setTimeout(look, 15); }}; look();
        n.data = {{ before: view('Faro', a), after: view('Faro alto', b) }}; document.body.append(n); }}""")
    page.wait_for_function("pair.result", timeout=60000)
    assert page.evaluate("[meanwhile, two]") == ["Midiendo la distancia", 2]
    assert "2 mm más alta" in page.evaluate("pair.result.summary.es")
    boxes = page.evaluate("""() => { const s = pair.shadowRoot; const foot = s.querySelector('.pi').getBoundingClientRect(); const body = s.querySelector('.cu'); return [body.scrollHeight - body.clientHeight, s.querySelectorAll('.mi').length, foot.top - s.querySelector('.ley').getBoundingClientRect().bottom, foot.top - s.querySelector('.vi').getBoundingClientRect().bottom]; }""")
    assert boxes[0] <= 1 and boxes[1] == 0 and boxes[2] > 0 and boxes[3] > 0
