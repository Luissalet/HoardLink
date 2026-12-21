"""«Family links» on the Hub's own pages, in a real browser: the ``hoard://`` addresses written in an Agora message
become links named after the item (``GET /api/open/describe``), open it at its exact place through the Hub's own
``/api/open`` (with the page's session), say so when the app has no exact place, leave code alone, and the script is
the one every app serves, loaded once. ``HUB_FIN_SHOTS=<folder>`` saves screenshots."""
import os
from pathlib import Path

import pytest

from hoard_link.hub import open_uri

from ._hub_fakes import ABSENT_HERE, FakeApp, make_hub, serve, ui_url, wait_for

CARDS = {
    "hoard://kafka/document/7": {"uri": "hoard://kafka/document/7", "title": "Carta del seguro del tejado", "kind": "document", "app": "kafka"},
    "hoard://people/person/7": {"uri": "hoard://people/person/7", "title": "Marta, la perita", "kind": "person", "app": "people"},
}
BODY = ("Para la gotera mira hoard://kafka/document/7#page:2 y habla con hoard://people/person/7.\n"
        "El apunte hoard://ghost/note/1 ya no existe.")


def _memory(asked):
    def get(a):
        asked.append(a["uris"][0])
        return {"ok": True, "items": [CARDS[u] for u in a["uris"] if u in CARDS], "missing": [u for u in a["uris"] if u not in CARDS]}
    tool = lambda name: {"name": name, "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}  # noqa: E731
    return FakeApp("mopple", [tool("mopple_recall"), tool("mopple_get")],
                   {"mopple_get": get, "mopple_recall": lambda a: {"ok": True, "hits": []}})


@pytest.mark.parametrize("width", [1440, 390])
def test_uris_in_the_agora_become_links_that_open_the_item(tmp_path, width, monkeypatch):
    browser_api = pytest.importorskip("playwright.sync_api")
    shots = Path(os.environ["HUB_FIN_SHOTS"]) if os.environ.get("HUB_FIN_SHOTS") else None
    asked = []
    memory, kafka, people = _memory(asked), FakeApp("kafka"), FakeApp("people")
    hub = make_hub(tmp_path, [memory, kafka, people])
    hub.config.agent_watch = {"enabled": False}
    hub.get("kafka").family["open"] = [{"uri": "hoard://kafka/document/{id}", "locator": "page:{page}", "path": "/documents/{id}?page={page}"},
                                       {"uri": "hoard://kafka/document/{id}", "path": "/documents/{id}"}]
    shown = []
    monkeypatch.setattr(open_uri, "open_window", lambda url, app_id, *a, **k: shown.append((app_id, url)) or {"ok": True, "mode": "window"})
    agora = hub.facet("agora").agora
    thread = agora.thread_open({"agent": "claude", "title": "La gotera del tejado", "body": BODY, "kind": "note"})["thread"]["id"]
    agora.post({"agent": "codex", "thread_id": thread, "body": "Apuntado: hoard://kafka/document/7 queda como referencia."})
    server = serve(hub)
    try:
        with browser_api.sync_playwright() as p:
            try:
                browser = p.chromium.launch(channel="chrome", headless=True)
            except browser_api.Error as exc:
                if "distribution" in str(exc) and "not found" in str(exc):
                    pytest.skip("Chrome is not installed")
                raise
            try:
                page = browser.new_page(viewport={"width": width, "height": 900}, locale="es-ES")
                errors, scripts = [], []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
                page.on("request", lambda r: scripts.append(r.url) if r.url.endswith("/api/family/uri-links.js") else None)
                refused = []
                page.on("response", lambda r: refused.append((r.status, r.url.replace(hub.config.url, ""))) if r.status >= 400 else None)
                page.goto(ui_url(hub, f"/#agora-{thread}"))
                detail = page.locator("#tab-agora .ag-detail")
                links = detail.locator("a.hoard-uri")
                links.nth(3).wait_for()
                assert links.count() == 4                                   # three in the first message, one in the answer
                # Each link is named after the item: the app and the title the memory gives (a passage adds its locator).
                page.wait_for_function("""() => [...document.querySelectorAll('#tab-agora .ag-detail a.hoard-uri')]
                    .filter((a) => a.getAttribute('data-state') === 'pending').length === 0""")
                texts = links.all_inner_texts()
                assert "Carta del seguro del tejado" in texts[0] and "Kafka" in texts[0] and "page:2" in texts[0]
                assert "Marta, la perita" in texts[1] and "People" in texts[1]
                assert links.nth(2).get_attribute("data-state") == "unknown" and "ghost" in texts[2]     # nobody knows it
                assert "Carta del seguro del tejado" in texts[3]
                assert sorted(asked) == ["hoard://ghost/note/1", "hoard://kafka/document/7", "hoard://people/person/7"]   # once per URI
                assert links.first.get_attribute("data-hoard-uri") == "hoard://kafka/document/7"
                assert links.first.get_attribute("data-hoard-locator") == "page:2"
                assert "Para la gotera mira" in detail.locator(".ag-msg pre").first.inner_text()            # the prose around stays
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                if shots:
                    shots.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(shots / f"links-{width}-agora.png"), full_page=True)
                # A click opens the exact place in the app's own window, through the Hub's /api/open with the page's session.
                links.first.click()
                wait_for(lambda: shown)
                assert shown[-1] == ("kafka", hub.get("kafka").url.rstrip("/") + "/documents/7?page=2")
                assert hub.facet("today_home")._store["opened"][0]["uri"] == "hoard://kafka/document/7"      # «seguir donde lo dejaste»
                # The keyboard too; an app without an exact place opens on its home page.
                links.nth(1).focus()
                page.keyboard.press("Enter")
                wait_for(lambda: shown[-1][0] == "people")
                assert shown[-1][1] == hub.get("people").url.rstrip("/") + "/"
                # Writing in the conversation keeps working, and what is added later is linked as well.
                agora.post({"agent": "codex", "thread_id": thread, "body": "Otra más: hoard://people/person/7"})
                page.wait_for_function("() => document.querySelectorAll('#tab-agora .ag-detail a.hoard-uri').length >= 5", timeout=20000)
                assert len(scripts) == 1                                    # the script every app serves, loaded once
                # Nothing of the links failed: the only refusals are the Agora's observer, which this hub has switched off.
                assert not [url for _status, url in refused if not url.startswith(("/api/agora/watch", *ABSENT_HERE))], refused
                assert len([e for e in errors if "favicon" not in e]) <= len(refused), (errors, refused)
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        for fake in (memory, kafka, people):
            fake.stop()
