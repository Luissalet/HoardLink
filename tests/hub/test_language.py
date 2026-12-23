"""One language for the whole Hub: what is chosen is kept in it and holds in every browser (language.py)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hoard_link.hub import config
from ._hub_fakes import http, serve, ui_headers, ui_url


@pytest.fixture
def page_server(hub):
    server = serve(hub)
    yield hub
    server.shutdown()
    server.server_close()


def _script(hub):
    import urllib.request
    with urllib.request.urlopen(hub.config.url.rstrip("/") + "/ui/browser-session.js", timeout=10) as reply:
        return reply.read().decode("utf-8").split("\n")[0], reply.headers["Cache-Control"]


def test_the_choice_is_kept_and_without_one_the_computer_says(page_server, monkeypatch):
    hub, base = page_server, page_server.config.url.rstrip("/")
    assert http(base + "/api/language", headers=ui_headers(hub))[1] == {"ok": True, "language": None, "chosen": False, "choice": "auto"}
    assert _script(hub)[0].startswith("/*")                                                            # nobody says: the browser does
    monkeypatch.setattr(config, "_windows_languages", lambda: ["es-ES", "en-US"])
    line, cache = _script(hub)
    assert "if(!localStorage.getItem('hub.lang'))localStorage.setItem('hub.lang','es')" in line and cache == "no-store"
    said = http(base + "/api/language", {"language": "en"}, ui_headers(hub))[1]
    assert said["language"] == "en" and said["chosen"] and json.loads((Path(hub.config.data_dir) / "hub.json").read_text(encoding="utf-8"))["language"] == "en"
    assert _script(hub)[0].startswith("try{localStorage.setItem('hub.lang','en')")
    assert http(base + "/api/language", {"language": "fr"}, ui_headers(hub))[0] == 400
    assert http(base + "/api/language", {"language": "auto"}, ui_headers(hub))[1]["language"] == "es"


def test_one_browser_chooses_and_another_follows(page_server):
    api, hub = pytest.importorskip("playwright.sync_api"), page_server
    with api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as error:
            pytest.skip(f"no browser: {error}")
        mine, phone = (browser.new_context(locale=l, viewport={"width": 1280, "height": 800}).new_page() for l in ("es-ES", "en-US"))
        for page in (mine, phone):
            page.goto(ui_url(hub, "/#hub/home"))
        mine.get_by_role("heading", name="Inicio", exact=True).wait_for()
        phone.get_by_role("heading", name="Home", exact=True).wait_for()
        mine.locator("#btn-lang").click()                                                              # ES -> EN here
        mine.get_by_role("heading", name="Home", exact=True).wait_for()
        mine.locator("#btn-lang").click()                                                              # and back: the other page takes it too
        mine.get_by_role("heading", name="Inicio", exact=True).wait_for()
        mine.wait_for_function("fetch('/api/language').then(r => r.json()).then(r => r.language === 'es')")
        phone.evaluate("dispatchEvent(new Event('focus'))")                                             # on coming back to it
        phone.get_by_role("heading", name="Inicio", exact=True).wait_for()
        third = browser.new_context(locale="en-US").new_page()
        third.goto(ui_url(hub, "/#hub/home"))
        third.get_by_role("heading", name="Inicio", exact=True).wait_for()
        browser.close()


def test_agents_can_ask_for_it_and_no_facet_fails_to_list_its_tools(caplog):
    from hoard_link.hub import facets

    names = [t["name"] for t in facets.catalogue()]
    assert "hub_language" in names and "tools() failed" not in caplog.text
