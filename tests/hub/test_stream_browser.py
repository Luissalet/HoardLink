"""One connection of events for every tab of a browser (ui/stream.js): eight tabs of the Hub, all of them alive."""

from __future__ import annotations

import socket
import time

import pytest

pytest.importorskip("playwright")

from ._hub_fakes import make_hub, serve, ui_url                                    # noqa: E402

#: Every stream a page opens, to count those that are still so.
COUNT = "(() => { const Real = window.EventSource; window.__streams = []; window.EventSource = class extends Real { constructor(...a) { super(...a); window.__streams.push(this); } }; })()"
HEAR = """() => { window.__ids = []; hubEvents.on('prueba.uno', e => window.__ids.push(e.data.n)); }"""


class Tabs:
    """A Hub, a browser with several tabs of it, and how many streams are open in the server."""

    def __init__(self, tmp_path, browser):
        self.hub, self.open, self.n = make_hub(tmp_path, []), {}, 0
        self.context, self.pages, self.problems = browser.new_context(locale="es-ES"), [], []
        self.context.add_init_script(COUNT)
        self.serve()

    def serve(self):
        self.server = serve(self.hub)
        kind, real, streams = self.server.RequestHandlerClass, None, self.open
        for name in ("_page_stream", "_sse", "_map_stream"):
            real = getattr(kind, name)
            if getattr(real, "counted", False):
                continue

            def counted(handler, *args, _real=real, **more):
                streams[id(handler)] = handler.connection
                try:
                    return _real(handler, *args, **more)
                finally:
                    streams.pop(id(handler), None)
            counted.counted = True
            setattr(kind, name, counted)

    def restore(self):
        kind = self.server.RequestHandlerClass
        for name in ("_page_stream", "_sse", "_map_stream"):
            if name in vars(kind) and getattr(vars(kind)[name], "counted", False):
                setattr(kind, name, vars(kind)[name].__defaults__[0] if vars(kind)[name].__defaults__ else vars(kind)[name].__kwdefaults__["_real"])

    def cut(self):
        """The Hub goes: nobody accepts and what was open breaks."""
        self.server.shutdown()
        self.server.server_close()
        for sock in list(self.open.values()):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def add(self, path):
        page = self.context.new_page()
        page.on("pageerror", lambda e: self.problems.append(str(e)))
        page.goto(ui_url(self.hub, path), wait_until="domcontentloaded")
        page.wait_for_function("() => window.hubEvents?.live", timeout=20000)
        page.evaluate(HEAR)
        self.pages.append(page)
        return page

    def streams(self):
        """The connections that the tabs hold among them."""
        return sum(p.evaluate("window.__streams.filter(s => s.readyState !== 2).length") for p in self.pages)

    def tell(self, many=1):
        """Some events more; the number of the last one."""
        for _ in range(many):
            self.n += 1
            self.hub.events.emit("prueba.uno", source="hub", data={"n": self.n})
        return self.n

    def heard(self, first=1, within=1.0, pages=None):
        """How long until every tab has heard each event from ``first`` to the last one, once and in order."""
        want, start = list(range(first, self.n + 1)), time.monotonic()
        for page in pages or self.pages:
            while (got := [n for n in page.evaluate("window.__ids") if n >= first]) != want:
                assert time.monotonic() - start < within, (self.pages.index(page), got, want)
                time.sleep(0.02)
        return time.monotonic() - start

    def leader(self):
        found = [p for p in self.pages if p.evaluate("hubEvents.leading")]
        assert len(found) == 1, len(found)
        return found[0]


@pytest.fixture
def tabs(tmp_path):
    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
        except Error as exc:
            pytest.skip(f"no browser: {str(exc)[:80]}")
        made = Tabs(tmp_path, browser)
        yield made
        browser.close()
        made.restore()
        made.cut()
        made.hub.close()


def test_eight_tabs_share_one_connection_and_none_misses_an_event(tabs):
    for path in ("/", "/#hub/home", "/#hub/pending_decisions", "/#hub/map", "/map", "/#hub/today", "/#hub/projects", "/#hub/events"):
        tabs.add(path)
    assert tabs.streams() == 1
    tabs.pages[-1].locator("#events-live", has_text="● en vivo").wait_for(timeout=10000)
    for page in tabs.pages:                                                          # with a connection each, the seventh never answered
        assert page.evaluate("fetch('/api/events?limit=1&n=' + Math.random()).then(r => r.status)") == 200
    tabs.tell()
    assert tabs.heard() < 1
    assert tabs.pages[4].locator(".v").count() == tabs.pages[3].locator(".v").count() > 0        # two maps, over the same connection

    # the one that listens closes while things go on happening
    first = tabs.leader()
    tabs.tell(5)
    tabs.pages.remove(first)
    first.close()
    tabs.tell(5)
    tabs.heard(within=4)
    assert tabs.streams() == 1

    # it is frozen by the browser, and on coming back it hears what went by
    frozen = tabs.leader()
    cdp = tabs.context.new_cdp_session(frozen)
    cdp.send("Page.setWebLifecycleState", {"state": "frozen"})
    tabs.tell(3)
    rest = [p for p in tabs.pages if p is not frozen]
    tabs.heard(within=4, pages=rest)
    cdp.send("Page.setWebLifecycleState", {"state": "active"})
    tabs.tell()
    tabs.heard(within=8)
    assert tabs.streams() == 1

    # the Hub starts again with all of them open
    tabs.cut()
    for page in tabs.pages:
        page.wait_for_function("() => !hubEvents.live", timeout=5000)
    tabs.tell(2)
    tabs.serve()
    tabs.heard(within=10)
    tabs.tell()
    assert tabs.heard(within=2) < 1
    assert tabs.streams() == 1 and tabs.problems == []


def test_a_tab_that_hangs_or_hides_does_not_keep_the_others_waiting(tabs):
    for path in ("/", "/#hub/home", "/#hub/map"):
        tabs.add(path)
    hung = tabs.leader()
    hung.evaluate("setTimeout(() => { const end = Date.now() + 14000; while (Date.now() < end); }, 0)")
    tabs.tell(2)
    rest = [p for p in tabs.pages if p is not hung]
    tabs.heard(within=13, pages=rest)                                               # it said nothing for eight seconds: another one takes it
    tabs.heard(within=10)
    assert len([p for p in tabs.pages if p.evaluate("hubEvents.leading")]) == 1

    # hidden, it leaves the connection to one that is looked at; with none looked at, there is none
    hide = "h => { Object.defineProperty(document, 'hidden', {configurable: true, get: () => h}); document.dispatchEvent(new Event('visibilitychange')); }"
    for page in tabs.pages:
        page.evaluate(hide, True)
    end = time.monotonic() + 12
    while tabs.open and time.monotonic() < end:
        tabs.tell()                                                                  # a stream that nobody reads is noticed when something is said
        time.sleep(0.3)
    assert not tabs.open and tabs.streams() == 0
    tabs.tell(4)
    tabs.pages[1].evaluate(hide, False)
    tabs.heard(within=5, pages=[tabs.pages[1]])
    tabs.pages[0].evaluate(hide, False)
    tabs.heard(within=5, pages=tabs.pages[:2])
    assert tabs.problems == []


def test_the_panels_of_every_monitor_share_it_too(tabs):
    tabs.add("/")
    for n in range(8):
        page = tabs.context.new_page()
        page.on("pageerror", lambda e: tabs.problems.append(str(e)))
        page.goto(f"{tabs.hub.config.url}/ambient/nombre?key=m{n}.0")
        page.wait_for_function("() => document.documentElement.dataset.ready === '1' && hubEvents.live", timeout=20000)
        tabs.pages.append(page)
    assert tabs.streams() == 1
    screens = tabs.hub.facet("screens")
    for dark in (True, False):                                                       # at once, not when a wait runs out
        screens.dark(dark)
        for page in tabs.pages[1:]:
            page.wait_for_function("dark => document.documentElement.hasAttribute('data-off') === dark", arg=dark, timeout=2500)
    assert tabs.problems == []


def test_many_apps_starting_at_once_do_not_leave_the_tabs_without_a_connection(tabs, monkeypatch):
    looks = []

    def slow():                                                                      # nvidia-smi and every process of the computer
        looks.append(time.monotonic())
        time.sleep(1.2)
        return {"ok": True, "gpus": []}
    monkeypatch.setattr(tabs.hub, "gpu_memory", slow)
    for path in ("/", "/#hub/home", "/#hub/pending_decisions", "/#hub/apps", "/#hub/map", "/#hub/today", "/#hub/projects", "/#hub/events"):
        tabs.add(path)
    began, waits = time.monotonic(), []
    while time.monotonic() - began < 6:
        tabs.hub.events.emit("hub.app.started", source="hub", data={"app": f"a{len(waits)}"})
        waits += [page.evaluate("async () => { const t = performance.now(); await (await fetch('/api/events?limit=1&n=' + Math.random())).json(); return performance.now() - t; }") for page in tabs.pages[::3]]
    assert max(waits) < 1500, sorted(waits)[-5:]
    assert len([at for at in looks if at >= began]) <= 3 and tabs.problems == []


def test_when_the_hub_comes_back_with_other_pages_the_open_ones_start_again(tabs, monkeypatch):
    from hoard_link.hub import server
    for path in ("/#hub/today", "/#hub/projects", "/#hub/events", "/#hub/home"):
        tabs.add(path)
    hidden, writing, busy, idle = tabs.pages
    hidden.evaluate("() => { Object.defineProperty(document, 'hidden', {configurable: true, get: () => true}); document.dispatchEvent(new Event('visibilitychange')); }")
    for page in (writing, idle):                                                     # nobody has touched it for more than a minute
        page.evaluate("() => { const real = Date.now, gone = 61000; Date.now = () => real() + gone; }")
    writing.evaluate("() => { const box = document.createElement('textarea'); document.body.append(box); box.value = 'a medias'; }")
    for page in tabs.pages:
        page.evaluate("window.__before = true")

    def again():
        tabs.cut()
        for page in tabs.pages[1:]:
            page.wait_for_function("() => !hubEvents.live", timeout=5000)
        tabs.serve()
        for page in tabs.pages[1:]:
            page.wait_for_function("() => window.hubEvents?.live", timeout=20000)
        time.sleep(3)
        return [page.evaluate("window.__before === true") for page in tabs.pages]

    assert all(again()), "the same pages: nothing to do"
    monkeypatch.setattr(server, "ui_mark", lambda: "another")
    assert again()[1:] == [True, True, False]
    busy.evaluate("async () => { const real = Date.now; Date.now = () => real() + 61000; window.__mic = await navigator.mediaDevices.getUserMedia({audio: true}); }")
    time.sleep(4)
    assert busy.evaluate("window.__before === true"), "somebody is dictating"
    busy.evaluate("window.__mic.getTracks().forEach(t => t.stop())")
    busy.wait_for_function("() => window.__before === undefined && window.hubEvents?.live", timeout=20000)
    assert writing.evaluate("document.body.lastElementChild.value") == "a medias"


def test_without_locks_each_page_has_one_while_it_is_looked_at(tabs):
    tabs.context.add_init_script("Object.defineProperty(Navigator.prototype, 'locks', {get: () => undefined})")
    tabs.add("/#hub/map")
    tabs.add("/#hub/events")
    assert tabs.streams() == 2
    tabs.tell(2)
    assert tabs.heard() < 1 and tabs.problems == []
