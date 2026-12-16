"""The command palette in a real browser: the central memory while typing, open by URI (exact, home, start first),
confirmations, keyboard, accessibility roles, the memory down, and the full-screen layout on a phone; each hit's
time ago and marked words, the memory's exact total with the content search, and the memory's own page of an item
whose app has no exact place for it (``HUB_FIN_SHOTS=<folder>`` saves screenshots)."""
import os
import time
from pathlib import Path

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
    shots = Path(os.environ["HUB_FIN_SHOTS"]) if os.environ.get("HUB_FIN_SHOTS") else None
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
                palette = page.locator('#hub-palette')
                # Roles for a screen reader: a modal dialog with a combobox that drives a listbox.
                page.keyboard.press('Control+k')
                palette.locator('[role="combobox"][aria-controls="hub-palette-list"]').wait_for()
                assert palette.evaluate('e => e.tagName') == 'DIALOG'
                assert palette.locator('[role="listbox"] [role="option"]').count() > 0
                if width < 600:
                    box = palette.bounding_box()
                    assert box['width'] == width and box['height'] >= 840          # the whole screen on a phone
                # Typing asks the central memory: passages with their app, locator and date; exact or the app's home.
                page.keyboard.type('letter')
                palette.locator('.hub-palette-item.is-hit').nth(2).wait_for()
                rows = palette.locator('.hub-palette-item.is-hit')
                first = rows.filter(has_text='Insurance letter')
                assert "Kafka's Hoard" in first.inner_text() and 'p. 2' in first.inner_text()
                assert 'hace 3 días' in first.inner_text() and '2026' not in first.inner_text()      # how long ago, per hit
                assert first.locator('strong mark').inner_text() == 'letter'                            # the words it matched
                assert first.locator('.hub-palette-snippet mark').inner_text() == 'letter'
                assert first.locator('.hub-palette-badge.is-exact').count() == 1
                assert first.locator('.hub-palette-alt').count() == 0                                  # exact: nothing else offered
                first.get_by_role('button', name='Vista previa').click()
                preview = page.locator('.hub-uri-preview')
                assert preview.locator('h2').inner_text() == 'Insurance letter'
                assert preview.locator('dd', has_text='p. 2').is_visible()
                assert not shown and not started
                page.keyboard.press('Escape')
                preview.wait_for(state='detached')
                assert palette.locator('input').evaluate('input => input === document.activeElement')
                carrier = rows.filter(has_text='Letter carrier')
                if width >= 600:                                                 # the badge gives way on a phone
                    assert carrier.locator('.hub-palette-badge').inner_text() == 'portada'
                assert carrier.locator('.hub-palette-alt').inner_text() == 'Ver en la memoria'          # no place of its own
                last = palette.locator('.hub-palette-item').last.inner_text()
                assert 'todo el contenido' in last and '3 resultados en la memoria' in last and "Kafka's Hoard 1" in last
                assert 'Mayús+Intro' in palette.locator('.hub-palette-hint').inner_text() or width < 600
                if shots:
                    shots.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(shots / f'palette-{width}-memory.png'))
                assert palette.locator('.hub-palette-group', has_text='Memoria central').count() == 1
                # Tab jumps from group to group until the memory group; Enter opens the exact place.
                for _ in range(8):
                    if palette.locator('[aria-selected="true"]').get_attribute('data-group') == 'Memoria central':
                        break
                    page.keyboard.press('Tab')
                assert palette.locator('[aria-selected="true"]').get_attribute('data-group') == 'Memoria central'
                selected = palette.locator('[aria-selected="true"]').inner_text()
                page.keyboard.press('Enter')
                wait_for(lambda: shown)
                app_id, url = shown[-1]
                if 'Insurance' in selected:
                    assert app_id == 'kafka' and url == hub.get('kafka').url.rstrip('/') + '/documents/abc?page=p.%202'
                page.locator('#toasts .toast').first.wait_for()
                # An app without a deep link opens on its home page and says so.
                page.keyboard.press('Control+k')
                page.keyboard.type('carrier')
                palette.locator('.hub-palette-item.is-hit').first.wait_for()
                palette.locator('.hub-palette-item.is-hit').first.click()
                wait_for(lambda: shown and shown[-1][0] == 'people')
                assert shown[-1][1] == hub.get('people').url.rstrip('/') + '/'
                page.locator('#toasts .toast', has_text='portada').first.wait_for()
                # The same hit the other way: the memory's own page of the item (Shift+Enter, or the row's button).
                item_page = hub.get('mopple').url.rstrip('/') + '/item?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7'
                page.keyboard.press('Control+k')
                page.keyboard.type('carrier')
                hit = palette.locator('.hub-palette-item.is-hit').first
                hit.wait_for()
                hit.hover()
                page.keyboard.press('Shift+Enter')
                wait_for(lambda: shown[-1][0] == 'mopple')
                assert shown[-1] == ('mopple', item_page) and not palette.evaluate('e => e.open')
                page.locator('#toasts .toast', has_text="Abierto en Mopple's Hoard").first.wait_for()
                shown.append(('reset', ''))
                page.keyboard.press('Control+k')
                page.keyboard.type('carrier')
                palette.locator('.hub-palette-item.is-hit .hub-palette-alt').first.click()
                wait_for(lambda: shown[-1][0] == 'mopple')
                assert shown[-1] == ('mopple', item_page) and not started
                # Paste an exact address and press Enter while its destination is being looked up.
                prior = len(shown)
                page.keyboard.press('Control+k')
                palette.locator('input').fill('hoard://kafka/document/abc#p.%202')
                page.keyboard.press('Enter')
                assert wait_for(lambda: len(shown) > prior)
                assert shown[-1] == ('kafka', hub.get('kafka').url.rstrip('/') + '/documents/abc?page=p.%202')
                page.keyboard.press('Control+k')
                palette.locator('input').fill('hoard://people/person/7')
                address = palette.locator('.hub-palette-item[data-group="Dirección de familia"]')
                assert 'Abrir dirección de familia' in address.inner_text()
                if shots:
                    page.screenshot(path=str(shots / f'palette-{width}-address.png'))
                prior = len(shown)
                address.get_by_role('button', name='Ver en la memoria').click()
                assert wait_for(lambda: len(shown) > prior)
                assert shown[-1] == ('mopple', item_page)
                # A stopped app: the palette asks before starting it, then opens the exact place.
                page.keyboard.press('Control+k')
                page.keyboard.type('guide')
                palette.locator('.hub-palette-item.is-hit').first.wait_for()
                palette.locator('.hub-palette-item.is-hit').first.click()
                palette.locator('.hub-palette-list.is-confirm').wait_for()
                assert 'está parada' in palette.locator('.hub-palette-group').first.inner_text()
                page.keyboard.press('Escape')                                    # back to the list, still open
                palette.locator('.hub-palette-item.is-hit').first.wait_for()
                assert palette.evaluate('e => e.open') and not started
                palette.locator('.hub-palette-item.is-hit').first.click()
                page.keyboard.press('Enter')
                wait_for(lambda: started and shown[-1][0] == 'links')
                assert started == ['links'] and shown[-1][1] == hub.get('links').url.rstrip('/') + '/#/read/9'
                # Stopping asks first; «Cancelar» goes back, the confirmation stops.
                page.keyboard.press('Control+k')
                page.keyboard.type('>parar todas')
                page.keyboard.press('Enter')
                palette.locator('.hub-palette-list.is-confirm').wait_for()
                page.keyboard.press('ArrowDown')
                page.keyboard.press('Enter')                                     # Cancelar
                palette.locator('.hub-palette-list.is-confirm').wait_for(state='detached')
                assert not stopped
                page.keyboard.press('Enter')
                page.keyboard.press('Enter')                                     # confirm
                wait_for(lambda: stopped)
                assert stopped == ['all']
                # The memory down: a note, and apps and tabs still answer.
                memory.stop()
                page.wait_for_timeout(1700)                                       # past the snapshot's reuse window
                page.keyboard.press('Control+k')
                page.keyboard.type('copias')
                palette.locator('.hub-palette-note.is-down, .hub-palette-note.is-error').wait_for()
                assert palette.locator('.hub-palette-item', has_text='Copias').count() >= 1          # tabs still answer
                page.keyboard.press('Escape')
                palette.wait_for(state='hidden')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert not [e for e in errors if 'favicon' not in e], errors
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        for fake in (kafka, people):
            fake.stop()
