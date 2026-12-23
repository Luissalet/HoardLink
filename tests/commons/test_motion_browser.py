"""How things move, with a real browser: the last press wins, the keyboard is never held, and nothing moves on its own."""
from __future__ import annotations

import json
from urllib.parse import urlsplit

import pytest

pytest.importorskip("playwright")
from hoard_link import fam_gestures                                               # noqa: E402
from hoard_link.proposals_element import PROPOSALS_JS                             # noqa: E402

THING = "hoard://demo/chapter/7"
TEXTS = ["La luz era vieja y hacía ruido.", "Valdeón lo dijo tristemente y se fue.", "Quedaban once fareros.", "Arriba olía a sal."]
SWAPS = [("era vieja", "llevaba cuarenta años"), (" tristemente", ""), ("once", "diez"), ("a sal", "a gasoil")]
PAGE = ('<!doctype html><html lang="es"><head><title>Demo</title><link rel="stylesheet" href="/api/family/theme.css"></head><body class="h">'
        '<ul>' + "".join(f'<li tabindex="0" data-hoard-thing="hoard://demo/paper/{n}"><hoard-preview small uri="hoard://demo/paper/{n}" style="width:120px"></hoard-preview>Papel {n}</li>' for n in (1, 2, 3)) + '</ul>'
        '<button class="h-btn" id="key">Guardar</button><div class="h-seg"><button aria-pressed="true">Uno</button><button aria-pressed="false">Dos</button></div>'
        + "".join(f'<p><hoard-proposal-text uri="{THING}" path="p/{n}"></hoard-proposal-text></p>' for n in range(4)) +
        '<script type="module">import "/api/family/proposals.js"; const read = async () => { const d = await (await fetch("/doc")).json(); document.querySelectorAll("hoard-proposal-text").forEach((e, i) => e.setAttribute("text", d[i])); };'
        'document.addEventListener("hoard-proposal-applied", read); read();</script><script type="module" src="/api/family/gestures.js"></script></body></html>')


class World:
    """A page with three things, a key, a track and four texts with a change each; the app answers when it is let."""

    def __init__(self, page):
        self.page, self.sent, self.held, self.refuse = page, [], [], False
        self.changes = [{"id": f"c{n}", "uri": THING, "op": "set", "path": f"p/{n}", "label": f"p{n}", "before": a, "after": b, "status": "pending", "undoable": True, "depends_on": [],
                         "anchor": {"quote": a, "prefix": t[:t.index(a)], "suffix": t[t.index(a) + len(a):], "start": t.index(a)}} for n, (t, (a, b)) in enumerate(zip(TEXTS, SWAPS))]
        self.hold = False
        page.route("http://demo.test/**", self.answer)

    def open(self):
        self.page.goto("http://demo.test/")
        self.page.wait_for_function("window.hoardGestures?.motion && document.querySelector('hoard-gestures') && document.querySelectorAll('hoard-proposal-text')[3].shadowRoot?.querySelector('.change')")

    def proposal(self):
        n = {k: sum(c["status"] == k for c in self.changes) for k in ("pending", "kept", "discarded", "stale")}
        return {"id": "p1", "uri": THING, "status": "ready", "agent": "x", "request": "", "counts": {"total": 4, **n}, "changes": self.changes}

    def answer(self, route):
        path, method = urlsplit(route.request.url).path, route.request.method
        send = lambda body, kind="application/json", status=200: route.fulfill(status=status, content_type=kind, body=body if isinstance(body, (str, bytes)) else json.dumps(body))  # noqa: E731
        if path == "/":
            return send(PAGE, "text/html")
        if path == "/doc":
            return send([t.replace(a, b) if c["status"] == "kept" else t for t, (a, b), c in zip(TEXTS, SWAPS, self.changes)])
        if path == "/api/family/proposals.js":
            return send(PROPOSALS_JS, "text/javascript")
        if path == "/api/family/proposals":
            return send({"ok": True, "proposals": [{"id": "p1"}]})
        if path == "/api/family/proposals/p1":
            return send(self.proposal())
        if path.endswith(("/decide", "/undo")) and method == "POST":
            if self.hold:
                self.held.append(route)
                return None
            return self.decide(route)
        if path == fam_gestures.INFO_PATH:
            return send(fam_gestures.describe({}, "demo", "Demo"))
        if packed := fam_gestures.serve_file(path):
            return send(packed[0], packed[1])
        if path.endswith("/api/things/preview"):
            return send({"ok": True, "uri": route.request.url.split("uri=")[1].replace("%3A", ":").replace("%2F", "/"), "type": "text", "blocks": [{"as": "text", "text": "# Un papel", "format": "markdown"}]})
        return send({"ok": True, "items": [], "things": [], "routes": [], "apps": []})

    def decide(self, route):
        body = route.request.post_data_json or {}
        self.sent.append(body)
        if self.refuse:
            return route.fulfill(status=409, content_type="application/json", body=json.dumps({"error": "Ya no encaja", "code": "conflict"}))
        for key, status in (("keep", "kept"), ("discard", "discarded"), ("changes", "pending")):
            for c in self.changes:
                if c["id"] in (body.get(key) or []):
                    c["status"] = status
        return route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "kept": body.get("keep") or [], "undone": body.get("changes") or []}))

    def text(self, n):
        return self.page.evaluate(f"document.querySelectorAll('hoard-proposal-text')[{n}].shadowRoot.querySelector('.text').textContent")


def _worlds(motion):
    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Error as exc:
            pytest.skip(f"no browser: {exc}")
        world = World(browser.new_context(viewport={"width": 1000, "height": 800}, locale="es-ES", reduced_motion=motion).new_page())
        yield world
        browser.close()


@pytest.fixture
def world():
    yield from _worlds("no-preference")


@pytest.fixture
def quiet():
    yield from _worlds("reduce")


LOOKS = "document.querySelector('hoard-gestures').shadowRoot.querySelectorAll('dialog:modal').length"
MOVING = "document.getAnimations().filter((a) => a.playState === 'running').length"


def test_the_keyboard_is_the_pages_again_while_the_look_is_still_seen_going(world):
    world.open()
    page = world.page
    page.focus("li >> nth=0")
    page.keyboard.press("Space")
    assert page.evaluate(LOOKS) == 1
    page.keyboard.press("Space")                                    # before it has finished opening: the second one wins
    assert page.evaluate(LOOKS) == 0
    assert page.evaluate("document.activeElement.textContent").endswith("Papel 1")
    page.keyboard.press("Tab")                                      # and what is typed now is for the page
    assert page.evaluate("document.activeElement.textContent").endswith("Papel 2")
    page.wait_for_function("!document.querySelector('hoard-gestures').shadowRoot.querySelector('dialog')")
    assert page.evaluate("document.querySelector('hoard-gestures').shadowRoot.querySelectorAll('[data-hoard-vuela]').length") == 0


def test_the_picture_of_the_thing_is_what_opens_with_no_question_asked(world):
    world.open()
    page = world.page
    page.wait_for_function("document.querySelector('hoard-preview')?.shadowRoot?.querySelector('.hoja')")
    page.focus("li >> nth=0")
    page.keyboard.press("Space")
    flying = page.evaluate("(() => { const s = document.querySelector('hoard-gestures').shadowRoot; return {copy: s.querySelectorAll('[data-hoard-vuela]').length, sheet: Boolean(s.querySelector('.ver > div')?.shadowRoot?.querySelector('.hoja')), names: s.querySelectorAll('[data-hoard-vuela] [data-hoard-thing]').length}; })()")
    assert flying == {"copy": 1, "sheet": True, "names": 0}         # painted from what the page already showed


def test_four_quick_decisions_are_four_and_go_out_in_order(world):
    world.open()
    page = world.page
    page.keyboard.press("j")
    world.hold = True
    for key in ("a", "a", "x", "a"):
        page.keyboard.press(key)
    page.wait_for_timeout(700)                                      # nobody has answered yet: the page already says it
    assert [world.text(n) for n in range(4)] == ["La luz llevaba cuarenta años y hacía ruido.", "Valdeón lo dijo y se fue.", "Quedaban once fareros.", "Arriba olía a gasoil."]
    world.hold = False
    while world.held:
        world.decide(world.held.pop(0))
        page.wait_for_timeout(120)
    assert world.sent == [{"keep": ["c0"]}, {"keep": ["c1"]}, {"discard": ["c2"]}, {"keep": ["c3"]}]
    assert page.evaluate("document.querySelectorAll('hoard-proposal-text')[0].shadowRoot.querySelectorAll('.change').length") == 0


def test_a_decision_the_app_does_not_take_comes_back_with_its_reason(world):
    world.open()
    page = world.page
    world.refuse = True
    page.keyboard.press("j")
    page.keyboard.press("a")
    page.wait_for_function("window.hoardProposals.store('%s').error" % THING)
    page.wait_for_timeout(600)
    assert world.page.evaluate("window.hoardProposals.store('%s').changes[0].status" % THING) == "pending"
    assert "era vieja" in world.text(0) and "Conservar" in world.text(0)


def test_undo_brings_the_change_back_and_chooses_it(world):
    world.open()
    page = world.page
    page.keyboard.press("j")
    page.keyboard.press("x")
    page.wait_for_function("document.querySelectorAll('hoard-proposal-text')[0].shadowRoot.querySelectorAll('.change').length === 0")
    page.keyboard.press("z")
    page.wait_for_function("document.querySelectorAll('hoard-proposal-text')[0].shadowRoot.querySelector('.change[aria-current=true]')")
    assert world.sent[-1] == {} or world.sent[-1] == {"changes": ["c0"]}


def test_a_key_goes_down_when_it_is_pressed_with_the_keyboard(world):
    world.open()
    page = world.page
    page.evaluate("window.downs = []; new MutationObserver(() => downs.push(key.hasAttribute('data-hundida'))).observe(key, {attributes: true, attributeFilter: ['data-hundida']})")
    page.focus("#key")
    page.keyboard.press("Enter")
    page.wait_for_function("downs.length === 2")
    assert page.evaluate("downs") == [True, False]
    busy = page.evaluate("(async () => { const m = hoardGestures.motion; let end; const p = m.working(key, new Promise((ok) => { end = ok; })); const during = key.getAttribute('aria-busy'); end(7); return [during, await p, key.getAttribute('aria-busy')]; })()")
    assert busy == ["true", 7, None]


def test_what_changes_place_slides_and_nothing_moves_at_rest(world):
    world.open()
    page = world.page
    page.wait_for_timeout(900)
    assert page.evaluate(MOVING) == 0
    page.evaluate("(() => { const [a, b] = document.querySelectorAll('.h-seg button'); a.setAttribute('aria-pressed', 'false'); b.setAttribute('aria-pressed', 'true'); })()")
    page.wait_for_timeout(300)
    assert page.evaluate(MOVING) == 0                                                    # another one chosen: it lights where it is
    was, first, moving = page.evaluate("""(() => { const seg = document.querySelector('.h-seg'), left = (n) => n.getBoundingClientRect().left; const b = seg.children[1], was = left(b);
      hoardGestures.motion.flip(() => seg.children, () => seg.prepend(b)); return [was, left(b), %s]; })()""" % MOVING)
    assert moving == 2 and abs(first - was) < 2                                           # the page has changed, and it is drawn leaving from where it was
    page.wait_for_function(MOVING + " === 0")
    assert page.evaluate("(() => { const [b, a] = document.querySelector('.h-seg').children; return [b.textContent, b.getBoundingClientRect().left < a.getBoundingClientRect().left]; })()") == ["Dos", True]


def test_patch_touches_only_what_is_different(world):
    world.open()
    out = world.page.evaluate("""(() => { const m = hoardGestures.motion; const d = document.createElement('div'); document.body.append(d);
      m.patch(d, '<b data-key="a">uno</b><b data-key="b">dos</b><i style="--v:.2"></i>'); const [a, b, i] = d.children;
      m.patch(d, '<b data-key="b" class="x">dos</b><i style="--v:.6"></i><u>tres</u>');
      return [d.innerHTML, d.children[0] === b, d.children[1] === i, a.isConnected]; })()""")
    assert out == ['<b data-key="b" class="x">dos</b><i style="--v:.6"></i><u>tres</u>', True, True, False]


def test_a_decided_row_is_out_at_once_and_what_was_kept_lands_where_it_lives(world):
    world.open()
    page = world.page
    out = page.evaluate("""(async () => { const m = hoardGestures.motion; document.body.insertAdjacentHTML('afterbegin', `<div id="rows"><div class="r" style="height:40px"><canvas width="60" height="40" style="width:60px;height:40px"></canvas>uno</div><div class="r" style="height:40px">dos</div></div>
        <div id="place" style="position:relative;width:200px;height:140px"><p>antes</p></div>`);
      const [one, two] = document.querySelectorAll('.r'), place = document.querySelector('#place'); m.leave(one, 'keep', { to: () => place });
      const now = [one.isConnected, two.getAnimations().length, document.querySelectorAll('[data-hoard-vuela]').length];
      await new Promise((ok) => setTimeout(ok, 420)); const held = Boolean(place.querySelector('[data-queda]')); place.firstElementChild.textContent = 'x'; place.firstElementChild.append('despues');
      await new Promise((ok) => setTimeout(ok, 500)); return [...now, held, place.children.length, document.querySelectorAll('[data-hoard-vuela]').length]; })()""")
    assert out == [False, 1, 2, True, 1, 0]


def test_what_is_made_starts_where_it_was_being_made(world):
    world.open()
    assert world.page.evaluate("""(() => { const m = hoardGestures.motion; const d = document.createElement('div'); document.body.prepend(d); d.innerHTML = '<p>a</p><p>b</p><p>job</p>';
      m.flip(() => d.children, () => { d.lastChild.remove(); d.insertAdjacentHTML('afterbegin', '<p>made</p>'); }, { key: (n) => n.textContent, was: (n) => (n.textContent === 'made' ? 'job' : null) });
      return d.firstChild.getAnimations().length === 1 && parseFloat(getComputedStyle(d.firstChild).translate.split(' ')[1]) > 20; })()""")


def test_rows_never_cross_and_nothing_repeats_by_itself(world):
    world.open()
    kinds = world.page.evaluate("""(() => { const m = hoardGestures.motion; const d = document.createElement('div'); d.style.cssText = 'display:grid;grid-template-columns:200px 200px'; document.body.prepend(d); d.innerHTML = '<p>a</p><p>b</p><p>c</p><p>d</p>';
      m.leave(d.firstChild, 'discard'); return [...d.children].map((n) => n.getAnimations().map((a) => ('translate' in a.effect.getKeyframes()[0] ? 'goes' : 'comes out')).join()); })()""")
    assert kinds == ["goes", "comes out", "goes"]      # b, one place to the left; c, up a line and over; d, to the left
    world.page.wait_for_function(MOVING + " === 0")


def test_a_working_key_stays_lit_when_the_page_is_written_again(world):
    world.open()
    assert world.page.evaluate("""(async () => { const m = hoardGestures.motion; const d = document.createElement('div'); document.body.append(d); const html = '<button class="h-btn">Encargar</button>'; m.patch(d, html); let end; const key = d.firstChild;
      const done = m.working(key, new Promise((ok) => { end = ok; })); m.patch(d, html); const lit = key.getAttribute('aria-busy'); end(7); const said = await done; m.patch(d, html); return [lit, said, key.hasAttribute('aria-busy')]; })()""") == ["true", 7, False]


def test_opening_in_its_app_says_so_only_when_it_takes_long(world):
    world.open()
    page, held = world.page, []
    page.context.route("http://demo.test/**/api/open", lambda route: held.append(route))
    page.route("**/api/open", lambda route: held.append(route))
    page.evaluate("(hoardGestures.openThing || hoardGestures.openThings)({ uri: 'hoard://other/paper/9', title: 'Papel 9' }); 0")
    toast = "[...document.querySelector('hoard-gestures').shadowRoot.querySelectorAll('.h-toast')].map((n) => n.querySelector('span').textContent).join()"
    page.wait_for_timeout(200)
    assert page.evaluate(toast) == ""
    page.wait_for_function(toast + " === 'Abriendo «Papel 9»'")
    held[0].fulfill(status=200, content_type="application/json", body='{"ok": true, "opened": true}')
    page.wait_for_function(toast + " === ''")


def test_with_less_motion_everything_happens_and_nothing_moves(quiet):
    quiet.open()
    page = quiet.page
    page.focus("li >> nth=0")
    page.keyboard.press("Space")
    assert page.evaluate(LOOKS) == 1 and page.evaluate("document.querySelector('hoard-gestures').shadowRoot.querySelectorAll('[data-hoard-vuela]').length") == 0
    page.keyboard.press("Space")
    assert page.evaluate("document.querySelector('hoard-gestures').shadowRoot.querySelector('dialog')") is None
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("j")
    page.keyboard.press("a")
    page.wait_for_function("document.querySelectorAll('hoard-proposal-text')[0].shadowRoot.querySelector('.text').textContent === 'La luz llevaba cuarenta años y hacía ruido.'")
