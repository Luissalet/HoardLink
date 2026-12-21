"""What the Hub adds to the family's palette, in a real browser: the central memory while typing (exact place, the app's home,
start first), the memory's own page of an item with Shift+Enter, a pasted family address, confirmations, the memory's exact
total with the content search, and the memory down."""
import time

import pytest

from hoard_link.hub import open_uri

from ._hub_fakes import FakeApp, make_hub, serve, ui_url, wait_for

HITS = [
    {"uri": "hoard://kafka/document/abc", "kind": "document", "title": "Insurance letter", "snippet": "the letter about the roof",
     "by_app": "kafka", "locator": "p. 2", "source": {"added_at": "2026-11-02T10:00:00+00:00"},
     "valid_from": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 3 * 86400 - 600))},
    {"uri": "hoard://people/person/7", "kind": "person", "title": "Letter carrier", "snippet": "met at the post office", "by_app": "people"},
    {"uri": "hoard://links/document/article-9", "kind": "document", "title": "Letter writing guide", "snippet": "a guide", "by_app": "links"},
]


def _memory():
    schema = {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}, "granularity": {"type": "string"}}}
    def recall(a):
        word = a["query"].lower()
        hits = [dict(h) for h in HITS if word in h["title"].lower()]
        out = {"ok": True, "hits": hits}
        if a.get("matched_terms"):                 # the words of the cited text that matched (a plural counts)
            for h in hits:
                cited = (h["title"] + " " + h["snippet"]).replace(",", " ").split()
                h["matched_terms"], h["matched_words"] = [word], [w for w in cited if w.lower().startswith(word)]
        if a.get("facets"):
            counts = {}
            for h in hits:
                counts[h["by_app"]] = counts.get(h["by_app"], 0) + 1
            out.update(total=len(hits), has_more=False, facets={"origin_app": counts})
        return out
    return FakeApp("mopple", [{"name": "mopple_recall", "inputSchema": schema, "annotations": {"readOnlyHint": True}}],
                   {"mopple_recall": recall})


@pytest.mark.parametrize('width', [1440, 390])
def test_palette_memory_and_open_by_uri(tmp_path, width, monkeypatch):
    browser_api = pytest.importorskip('playwright.sync_api')
    memory, kafka, people = _memory(), FakeApp("kafka"), FakeApp("people")
    hub = make_hub(tmp_path, [memory, kafka, people], extra_apps=["links"])
    hub.get("kafka").family["open"] = [{"uri": "hoard://kafka/document/{id}", "path": "/documents/{id}?page={locator}"}]
    hub.get("links").family["open"] = [{"uri": "hoard://links/document/article-{id}", "path": "/#/read/{id}"}]
    hub.get("links").launchable = True
    shown, started, stopped = [], [], []
    monkeypatch.setattr(open_uri, "open_window", lambda url, app_id, *a, **k: shown.append((app_id, url)) or {"ok": True, "mode": "window"})
    monkeypatch.setattr(hub, "start", lambda app_id, wait=True, **k: started.append(app_id) or {"ok": True, "app": app_id})
    monkeypatch.setattr(hub, "stop_all", lambda *a, **k: stopped.append('all') or {"ok": True, "results": []})
    server = serve(hub)
    try:
        with browser_api.sync_playwright() as p:
            try:
                browser = p.chromium.launch(channel='chrome', headless=True)
            except browser_api.Error as exc:
                if 'distribution' in str(exc) and 'not found' in str(exc):
                    pytest.skip('Chrome is not installed')
                raise
            try:
                page = browser.new_page(viewport={'width': width, 'height': 844}, locale='es-ES')
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.on('console', lambda m: errors.append(m.text) if m.type == 'error' else None)
                page.goto(ui_url(hub, '/#hub/apps'))
                page.locator('#grid .card').first.wait_for()
                page.wait_for_function('() => !!window.HubOpenUri')
                palette = page.locator('.h-paleta')
                rows = palette.locator('[role=option]')

                def ask(text):
                    page.keyboard.press('Control+k')
                    palette.locator('input').wait_for()
                    page.keyboard.insert_text(text)

                # Typing asks the central memory: passages with their app, place, how long ago, and whether they open the exact place.
                ask('letter')
                first = rows.filter(has_text='Insurance letter')
                first.wait_for()
                assert "Kafka's Hoard" in first.inner_text() and 'p. 2' in first.inner_text() and 'hace 3 días' in first.inner_text() and 'exacto' in first.inner_text()
                assert 'portada' in rows.filter(has_text='Letter carrier').inner_text()
                content = rows.filter(has_text='todo el contenido')
                assert '3 resultados en la memoria' in content.inner_text() and "Kafka's Hoard 1" in content.inner_text()
                assert palette.locator('h4', has_text='Memoria central').count() == 1
                assert not shown and not started
                first.click()
                wait_for(lambda: shown)
                assert shown[-1] == ('kafka', hub.get('kafka').url.rstrip('/') + '/documents/abc?page=p.%202')
                # An app without a deep link opens on its home page and says so.
                ask('carrier')
                rows.filter(has_text='Letter carrier').click()
                wait_for(lambda: shown[-1][0] == 'people')
                assert shown[-1][1] == hub.get('people').url.rstrip('/') + '/'
                # The same hit the other way: the memory's own page of the item.
                item_page = hub.get('mopple').url.rstrip('/') + '/item?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7'
                ask('carrier')
                rows.filter(has_text='Letter carrier').hover()
                page.keyboard.press('Shift+Enter')
                wait_for(lambda: shown[-1][0] == 'mopple')
                assert shown[-1] == ('mopple', item_page) and not started
                # A pasted family address goes straight to its place.
                prior = len(shown)
                ask('hoard://kafka/document/abc#p.%202')
                rows.filter(has_text='Abrir dirección de familia').click()
                assert wait_for(lambda: len(shown) > prior)
                assert shown[-1] == ('kafka', hub.get('kafka').url.rstrip('/') + '/documents/abc?page=p.%202')
                # A stopped app: asks before starting it, then opens the exact place.
                ask('guide')
                rows.filter(has_text='Letter writing guide').click()
                palette.get_by_text('está parada').wait_for()
                assert not started
                palette.get_by_role('button', name='Arrancar').click()
                wait_for(lambda: started)
                assert started == ['links']
                # Stopping asks first; «Cancelar» goes back to the list, the confirmation stops.
                ask('>parar todas')
                rows.filter(has_text='Parar todas las aplicaciones').click()
                palette.get_by_role('button', name='Cancelar').click()
                assert not stopped
                rows.filter(has_text='Parar todas las aplicaciones').click()
                palette.locator('.h-pie .h-btn-x').click()
                wait_for(lambda: stopped)
                # The memory down: it says so, and pages still answer.
                memory.stop()
                page.wait_for_timeout(1700)                                       # past the snapshot's reuse window
                ask('copias')
                rows.filter(has_text='Copias').first.wait_for()
                rows.filter(has_text='todo el contenido').filter(has_text='memoria central').wait_for()
                page.keyboard.press('Escape')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        for fake in (kafka, people):
            fake.stop()
