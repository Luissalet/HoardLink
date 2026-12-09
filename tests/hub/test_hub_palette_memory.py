"""The command palette in a real browser: the central memory while typing, open by URI (exact, home, start first),
confirmations, keyboard, accessibility roles, the memory down, and the full-screen layout on a phone."""
import pytest

from hoard_link.hub import open_uri

from ._hub_fakes import FakeApp, make_hub, serve, ui_url, wait_for

HITS = [
    {"uri": "hoard://kafka/document/abc", "kind": "document", "title": "Insurance letter", "snippet": "the letter about the roof",
     "by_app": "kafka", "locator": "p. 2", "source": {"added_at": "2026-11-02T10:00:00+00:00"}},
    {"uri": "hoard://people/person/7", "kind": "person", "title": "Letter carrier", "snippet": "met at the post office", "by_app": "people"},
    {"uri": "hoard://links/document/article-9", "kind": "document", "title": "Letter writing guide", "snippet": "a guide", "by_app": "links"},
]


def _memory():
    schema = {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}, "granularity": {"type": "string"}}}
    return FakeApp("mopple", [{"name": "mopple_recall", "inputSchema": schema, "annotations": {"readOnlyHint": True}}],
                   {"mopple_recall": lambda a: {"ok": True, "hits": [h for h in HITS if a["query"].lower() in h["title"].lower()]}})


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
                assert "Kafka's Hoard" in first.inner_text() and 'p. 2' in first.inner_text() and '2026' in first.inner_text()
                assert first.locator('.hub-palette-badge.is-exact').count() == 1
                assert rows.filter(has_text='Letter carrier').locator('.hub-palette-badge').inner_text() == 'portada'
                assert 'todo el contenido' in palette.locator('.hub-palette-item').last.inner_text()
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
