"""The Hub page's design layer in a real browser: grouped sidebar, type scale, command palette, keep-alive, theme."""
import sys

import pytest

from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub

from ._hub_fakes import serve, ui_url
from .conftest import free_port, write_manifest


@pytest.mark.parametrize('width', [1280, 390])
def test_palette_keep_alive_theme_and_scale(tmp_path, width, monkeypatch):
    from hoard_link.hub import facets

    browser_api = pytest.importorskip('playwright.sync_api')
    monkeypatch.setattr(facets, 'start_all', lambda _: None)
    apps = tmp_path / 'apps'
    launch = {'kind': 'process', 'executable': sys.executable, 'argv': ['-c', 'pass']}
    # Use a generic app so manifest-based isolation does not depend on a Writer source checkout.
    isolated = {'isolated_instance': {'data_env': 'PALETTE_DATA_DIR', 'port_env': 'PALETTE_PORT'}}
    write_manifest(apps / 'Palette', 'palette-app', free_port(), launch=launch, extra={'x-family': isolated})
    write_manifest(apps / 'Manual', 'manual-app', free_port(), launch=launch,
                   extra={'x-family': {**isolated, 'auto_start': False}})
    write_manifest(apps / 'Legacy', 'legacy-app', free_port())
    config = HubConfig(port=free_port(), roots=[str(apps)], data_dir=str(tmp_path / 'hubdata'),
                       icon_dirs=[], faustus_urls=[], jobs_enabled=False, isolated_catalog=True)
    config.agent_watch = {'enabled': False}
    hub = Hub(config)
    server = serve(hub)
    keepalive = hub.facet('keepalive')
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
                base = hub.config.url
                page.goto(ui_url(hub, '/#hub/apps'))
                page.locator('#grid .card').first.wait_for()
                palette = page.locator('.h-paleta')
                def ask(text):
                    page.keyboard.press('Control+k')
                    palette.locator('input').wait_for()
                    page.keyboard.type(text)
                # Next to the title, what is done every day; the rest behind «…», and what stops everything asks first.
                assert page.locator('#hub-page-actions button').count() == 2
                posted = []
                page.on('request', lambda r: posted.append(r.url) if r.method == 'POST' else None)
                page.locator('#hub-apps-more').click()
                rows = page.locator('.mz-menu [role=menuitem]')
                assert [r.split('\n')[0] for r in rows.all_inner_texts()][:5] == ['Arrancar todo', 'Parar todo', 'Reescanear las carpetas', 'Versiones de ayer', 'Restaurar las apps al iniciar']
                rows.nth(1).click()
                question = page.locator('.mz-dlg [role=dialog]')
                question.get_by_text('Las apps no vuelven hasta que las arranques').wait_for()
                assert page.evaluate("document.activeElement.textContent") == 'Cancelar'
                page.keyboard.press('Enter')
                question.wait_for(state='detached')
                assert not [u for u in posted if 'stop-all' in u or 'lifecycle' in u]
                assert page.locator('#hub-restore-line').is_hidden()
                # Quick actions: keep an app alive from the palette.
                ask('>mantener viva palette-app')
                palette.locator('[role=option]', has_text='Mantener viva').click()
                palette.wait_for(state='detached')
                card = page.locator('#grid .card', has=page.get_by_role('heading', name="Palette-App's Hoard"))
                card.locator('.keep-badge').wait_for(state='visible')
                assert 'palette-app' in keepalive.apps()
                # Manual-only and unlaunchable apps are not offered.
                assert hub.get('manual-app').launchable
                assert not hub.get('legacy-app').launchable
                for app_id in ('manual-app', 'legacy-app'):
                    ask('>' + app_id)
                    palette.locator('[role=option]', has_text='Ver registro de').wait_for()
                    assert palette.locator('[role=option]', has_text='Mantener viva').count() == 0
                    page.keyboard.press('Escape')
                    palette.wait_for(state='detached')
                # A page, by its name.
                ask('copias')
                palette.locator('[role=option][aria-selected=true]', has_text='Copias').wait_for()
                page.keyboard.press('Enter')
                page.wait_for_url('**/#hub/backups')
                # Theme: light from the palette, kept after a reload.
                ask('>tema claro')
                palette.locator('[role=option][aria-selected=true]', has_text='tema claro').wait_for()
                page.keyboard.press('Enter')
                page.wait_for_function("document.documentElement.dataset.theme === 'light'")
                assert page.evaluate('document.documentElement.dataset.hubTheme') == 'light'
                page.reload()
                assert page.evaluate('document.documentElement.dataset.hubTheme') == 'light'
                assert page.evaluate("document.documentElement.dataset.theme") == 'light'
                # The pages of the section: a column beside the screen, a strip on a phone.
                page.goto(base + '/#hub/backups')
                pages = page.locator('#hub-navigation a.h-fila' if width > 760 else '#hub-context-tools option')
                pages.first.wait_for(state='attached')
                assert {'Estado', 'Copias', 'Eventos', 'Ajustes'} <= {x.strip() for x in pages.all_text_contents()}
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert not errors, errors
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
