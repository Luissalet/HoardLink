"""Project links and single-page navigation, over the real isolated Hub server."""
from pathlib import Path

import pytest

from ._hub_fakes import make_hub, serve, ui_url


def test_a_decision_opens_its_order_and_keeps_focus(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    hub = make_hub(tmp_path)
    agora = hub.facet("agora").agora
    order = agora.order_create({"agent": "builder", "title": "Test order", "folder": str(tmp_path)})["order"]
    (tmp_path / "draft.txt").write_text("Draft for review", encoding="utf-8")
    piece = agora.piece_add({"agent": "builder", "order_id": order["id"], "title": "Draft", "kind": "text",
                            "path": "draft.txt"})["piece"]
    agora.piece_check({"agent": "builder", "piece_id": piece["id"], "note": "Reviewed the test draft."})
    gate = agora.gate_open({"agent": "builder", "order_id": order["id"], "title": "Review the draft",
                           "piece_ids": [piece["id"]]})["gate"]
    server = serve(hub)
    try:
        with playwright.sync_playwright() as runtime:
            try:
                browser = runtime.chromium.launch(channel="chrome", headless=True)
            except playwright.Error as error:
                if "not found" in str(error).lower() or "executable doesn't exist" in str(error).lower():
                    pytest.skip("Installed Chrome is required for the headless browser test")
                raise
            page = browser.new_page(locale="en-GB")
            delayed = []
            page.route("**/api/work-admission/metrics?all_spaces=1", lambda route: delayed.append(route))
            page.goto(hub.config.url + "/#hub/home")
            page.locator("#hub-hoards-status").wait_for()             # how the machine is, and nothing that waits
            assert page.locator(".hub-decision-row").count() == 0
            page.goto(hub.config.url + "/#hub/pending_decisions")
            page.get_by_text("Nothing waits for your decision").wait_for()      # but the Agora's, below
            page.locator(".hub-decision-row", has_text="Review the draft").get_by_role("link", name="Open order").click()
            heading = page.locator(f'[data-gate="{gate["id"]}"] h3')
            playwright.expect(heading).to_be_focused()
            assert len(delayed) == 1
            delayed[0].continue_()
            playwright.expect(page.get_by_role("heading", name="Production measures")).to_be_visible()
            playwright.expect(heading).to_be_focused()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        hub.close()


@pytest.mark.parametrize('width', [1280, 390])
def test_project_navigation_preserves_scope_and_all_tools(tmp_path, width):
    browser_api = pytest.importorskip('playwright.sync_api')
    hub = make_hub(tmp_path, [])
    hub.config.agent_watch = {'enabled': False}
    server = serve(hub)
    ag = hub.facet('agora').agora
    for ident, title in [('alpha', 'Alpha'), ('beta', 'Beta')]:
        ag.space_create({'agent': 'builder', 'id': ident, 'title': title})
        ag.task_add({'agent': 'builder', 'space_id': ident, 'title': title + ' task ' + 'long-title-' * 15})
    try:
        with browser_api.sync_playwright() as p:
            if not Path(p.chromium.executable_path).exists():
                pytest.skip('Headless Chromium is not installed')
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={'width': width, 'height': 844}, locale='en-GB')
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                base = hub.config.url
                page.goto(ui_url(hub, '/#hub/projects'))
                page.locator('.hub-project-open').filter(has_text='Alpha').click()
                page.locator('.hub-project-agora').click()
                page.locator('.ag-card', has_text='Alpha task').wait_for()
                assert page.locator('.ag-card', has_text='Beta task').count() == 0
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert page.locator('.ag-card', has_text='Alpha task').evaluate('(e) => e.getBoundingClientRect().right <= innerWidth')
                assert page.locator('#hub-page-title').inner_text() == 'Alpha'
                assert page.locator('#hub-page-actions a').get_attribute('href').endswith('space_id=alpha')
                for href in page.locator('#tab-agora [data-ag-space-link]').evaluate_all('(links) => links.map(link => link.href)'):
                    assert 'space_id=alpha' in href
                page.locator('.ag-space-actions summary').click()
                page.locator('.ag-space-actions button').nth(1).click()
                page.locator('.ag-form input').fill('Alpha renamed')
                page.locator('.ag-form button').first.click()
                page.get_by_role('heading', name='Alpha renamed', exact=True).wait_for()
                page.reload()
                page.locator('.ag-card', has_text='Alpha task').wait_for()
                page.goto(base + '/?space_id=beta#hub/agora')
                page.locator('.ag-card', has_text='Beta task').wait_for()
                assert page.locator('.ag-card', has_text='Alpha task').count() == 0
                # On the phone: a strip of pages, or one list when there are too many to walk along.
                pages = page.locator('#hub-navigation a.h-fila' if width > 760 else '#hub-context-tools :is(.hub-local-nav a, option)')
                for route, expected in [('communication', {'pending_decisions', 'summaries', 'changes', 'notify', 'mailgate', 'chats', 'purchases', 'search', 'refs'}),
                                        ('shortcuts', {'shortcuts', 'work', 'taste', 'prose'}), *([('apps', {'apps', 'can', 'app_host'})] if width > 760 else []),
                                        ('home', {'home', 'faults', 'services', 'backups', 'knowledge_status', 'brain', 'web', 'capabilities', 'skills',
                                                  'agent_sessions', 'trace_graph', 'events', 'repos', 'integration', 'help', 'browser'})]:
                    page.goto(base + '/#hub/' + route)
                    pages.first.wait_for(state='attached')
                    options = pages.evaluate_all("(items) => items.map(item => item.value || item.hash.replace('#hub/', ''))")
                    assert set(options) >= expected
                    for option in options:
                        shown = {'home': '#hub-resources', 'help': '#hub-landing', 'apps': '#hub-apps', 'pending_decisions': '#hub-landing .wt'}.get(option, '#tab-' + option)
                        if pages.first.evaluate("(item) => item.tagName") == 'OPTION':
                            page.locator('#hub-context-tools > select').select_option(option)
                        else:
                            pages.and_(page.locator(f'[href="#hub/{option}"]')).click()
                        page.wait_for_url('**/#hub/' + option)
                        page.locator(shown).wait_for()
                        assert page.locator('#foot').is_visible() == (option == 'help')          # where the Hub runs is said once, in Settings
                # what is part of another page keeps its address, and lights the line of that page
                for alone, within, shown in (('flows', 'work', '#tab-flows'), ('resources', 'home', '#hub-resources'), ('rules', 'shortcuts', '#tab-rules'),
                                             ('jobs', 'shortcuts', '#tab-jobs'), ('compiled_ui', 'repos', '#tab-compiled_ui'), ('audit', 'faults', '#tab-faults .av-repaso[open] #audit-run')):
                    page.goto(base + '/#hub/' + alone)
                    page.locator(shown).wait_for(state='attached')
                    if width > 760:
                        page.locator(f'#hub-navigation a[href="#hub/{within}"][aria-current]').wait_for()
                # The header field opens the family's palette with the Hub's rows; its last entry runs the content search.
                page.locator('#hub-global-search' if width > 760 else '#m-search').click()
                palette = page.locator('.h-paleta')
                palette.locator('input').wait_for()
                page.keyboard.type('alpha')
                palette.locator('[role=option]', has_text='Alpha').first.wait_for()
                palette.locator('[role=option]', has_text='in all content').click()
                page.locator('.sr-q').wait_for()
                page.wait_for_function('document.activeElement === document.querySelector(".sr-q")')
                assert page.locator('.sr-q').input_value() == 'alpha'
                page.goto(base + '/#hub/jobs')
                page.locator('#job-new').click()
                page.locator('#edit-advanced summary').click()
                page.locator('#edit-fields').wait_for(state='hidden')
                document = {'name': 'Advanced draft', 'at': '04:30', 'days': ['mon'], 'note': 'Keep advanced text', 'enabled': False,
                            'then': [{'kind': 'hub', 'tool': 'hub_backup_run', 'args': {}}]}
                import json
                page.locator('#edit-body').fill(json.dumps(document))
                page.locator('#edit-advanced summary').click()
                page.locator('#edit-fields input[name="name"]').fill('Visual rename')
                page.locator('#edit-advanced summary').click()
                saved = json.loads(page.locator('#edit-body').input_value())
                assert saved['name'] == 'Visual rename' and saved['note'] == document['note'] and saved['days'] == ['mon']
                page.locator('#edit-body').fill('{invalid')
                page.locator('#edit-advanced summary').click()
                page.wait_for_function('document.querySelector("#edit-advanced").open && document.querySelector("#edit-error").textContent.length > 0')
                page.locator('#edit-fields').wait_for(state='hidden')
                page.locator('#edit-body').fill(json.dumps(saved))
                page.locator('#edit-advanced summary').click()
                page.locator('#edit-save').click()
                page.locator('#edit-dialog').wait_for(state='hidden')
                assert any(j['name'] == 'Visual rename' and j['note'] == document['note'] and j['days'] == ['mon'] and not j['enabled'] for j in hub.jobs.list())
                page.goto(base + '/#hub/projects')
                field = page.locator('.hub-project-filter')
                field.fill('beta')
                assert page.locator('.hub-project-row:visible').count() == 1
                field.fill('no match')
                assert page.locator('.hub-no-match').is_visible()
                page.goto(base + '/#hub/events')
                page.locator('#tab-events').wait_for()
                assert page.locator('#family-body').evaluate('e => getComputedStyle(e).maxHeight') == 'none'
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert not errors, errors
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        hub.close()


@pytest.mark.parametrize('width', [1280, 390])
def test_task_discovery_project_resume_and_plain_automation(tmp_path, width):
    browser_api = pytest.importorskip('playwright.sync_api')
    hub = make_hub(tmp_path, [], ['writer', 'cookhoard'])
    hub.config.agent_watch = {'enabled': False}
    ag = hub.facet('agora').agora
    ag.space_create({'agent': 'qa', 'id': 'novel', 'title': 'Mi novela'})
    ag.task_add({'agent': 'qa', 'space_id': 'novel', 'title': 'Revisar el capítulo'})
    hub.rules.add({'name': 'Tiendas', 'when': {'type': 'tantalus.alert'}, 'then': [{'kind': 'event', 'type': 'digest.item', 'data': {'title': '${event.data.title}'}}]})
    hub.facet('notify').send('Informe preparado', '## Resumen\n' + 'Detalle de la investigación. ' * 60, channels_override=[])
    server = serve(hub)
    try:
        with browser_api.sync_playwright() as p:
            if not Path(p.chromium.executable_path).exists():
                pytest.skip('Headless Chromium is not installed')
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={'width': width, 'height': 844}, locale='es-ES')
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                base = hub.config.url
                page.goto(ui_url(hub, '/#hub/summaries'))
                page.locator('.sm-title', has_text='Informe preparado').wait_for()
                page.goto(base + '/#hub/apps')
                page.locator('#grid .card').first.wait_for()
                page.locator('#hub-app-toolbar #search').fill('escribir una novela')
                assert page.locator('#grid .card:visible').count() == 1
                assert 'Writer' in page.locator('#grid .card:visible h2').inner_text()
                page.locator('#search').fill('recetas')
                assert 'Cookhoard' in page.locator('#grid .card:visible h2').inner_text()
                page.goto(base + '/#hub/projects')
                page.locator('.hub-project-open', has_text='Mi novela').click()
                page.locator('.hub-project-recent', has_text='Revisar el capítulo').wait_for()
                assert 'space_id=novel' in page.url
                page.locator('.hub-project-recent .hub-attention-row').click()
                page.locator('.ag-detail', has_text='Revisar el capítulo').wait_for()
                assert 'space_id=novel' in page.url
                page.goto(base + '/#hub/rules')
                page.locator('#rules-list .r-when', has_text='Cuando salte un aviso de tienda: lo apunta para el resumen del día.').wait_for()      # as a sentence, not as an event and a tool
                assert 'digest.item' not in page.locator('#rules-list').inner_text()
                page.locator('#rule-new').click()
                page.get_by_label('Cuando…', exact=True).select_option('hub.app.started')
                page.get_by_label('Aplicación afectada', exact=True).select_option('writer')
                page.get_by_label('Acción', exact=True).select_option('start_app')
                page.locator('select[name="app"]').select_option('writer')
                page.get_by_label('Nombre', exact=True).fill('Abrir Writer al iniciar una app')
                page.get_by_label('Activada', exact=True).uncheck()
                assert not page.locator('#edit-fields textarea:visible').count()
                page.locator('#edit-save').click()
                page.locator('#edit-dialog').wait_for(state='hidden')
                rule = next(r for r in hub.rules.list() if r['name'] == 'Abrir Writer al iniciar una app')
                assert rule['when']['type'] == 'hub.app.started'
                from hoard_link.hub.rules import rule_matches
                assert rule['when']['source'] == 'hub'
                assert rule_matches(rule, {'type': 'hub.app.started', 'source': 'hub', 'data': {'app': 'writer'}})
                assert not rule_matches(rule, {'type': 'hub.app.started', 'source': 'hub', 'data': {'app': 'cookhoard'}})
                assert rule['then'] == [{'kind': 'start_app', 'app': 'writer'}]
                assert rule['enabled'] is False
                page.goto(base + '/#hub/notify')
                page.locator('.nt-message summary').wait_for()
                assert not page.locator('.nt-message .nt-body').is_visible()
                assert len(page.locator('.nt-message summary').inner_text()) <= 181
                page.locator('.nt-message summary').click()
                assert len(page.locator('.nt-message .nt-body').inner_text()) > 1000
                page.goto(base + '/#hub/search')
                page.locator('.sr-q').fill('zz-unknown-qa')
                page.locator('.sr-q').press('Enter')
                page.locator('.sr-empty a[href="#hub/apps"]').wait_for()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert not errors, errors
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
