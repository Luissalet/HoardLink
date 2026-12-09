"""The shared launcher turns the ``hoard://`` addresses the assistant writes into family links, in every app that
serves the script, and stays out of the way in every app that does not.

The script (``/api/family/uri-links.js``, ``fam_open``) is asked for only when ``/api/copilot/info`` names it
(``family_links``): an app without those routes is never asked, so there is no failed request, nothing in the console
and nothing to retry. It is imported once per page, whatever the number of panels, and a script that fails to load is
not asked again."""
import json

import pytest

from hoard_link import copilot, fam_open
from hoard_link.copilot_launcher import LAUNCHER_JS
from hoard_link.uri_links_element import URI_LINKS_JS
from tests import copilot_launcher_rig
from tests.copilot_launcher_rig import Rig, open_panel, opened

pytest.importorskip('playwright.sync_api')

CHAT = "document.querySelector('faustus-chat')"
SCRIPT = fam_open.SCRIPT_PATH
URI = 'hoard://kafka/document/7'
DESCRIBE = '/api/family/open/describe?uri=hoard%3A%2F%2Fkafka%2Fdocument%2F7'
CARD = {'ok': True, 'uri': URI, 'app': 'kafka', 'kind': 'document', 'id': '7', 'locator': None, 'title': 'Lease renewal',
        'app_name': 'Kafka', 'known': True, 'reason': None}
# A page whose project changes on demand: the launcher then builds a second panel.
PROJECT = """
window.__project = 'a';
window.hoardCopilot = { context: async () => ({ project: { id: window.__project } }) };"""
SAY = f"""(text) => {{ const p = {CHAT}.shadowRoot.querySelector('p'); p.textContent = text; }}"""
LINKS = f"""() => [...{CHAT}.shadowRoot.querySelectorAll('a.hoard-uri')].map((a) => a.textContent.trim())"""


def _watch(page):
    seen = {'requests': [], 'console': []}
    page.on('request', lambda request: seen['requests'].append(request.url))
    page.on('console', lambda message: seen['console'].append(message.text) if message.type in ('error', 'warning') else None)
    return seen


def _script_requests(seen):
    return [url for url in seen['requests'] if url.endswith(SCRIPT)]


def _second_panel(page):
    page.evaluate("window.__project = 'b'; history.pushState({}, '', '/other')")
    page.wait_for_function('() => window.__chats >= 2', timeout=8000)


def test_an_app_that_does_not_serve_the_script_is_never_asked_for_it():
    rig = Rig(PROJECT)
    with opened(rig) as page:
        seen = _watch(page)
        open_panel(page, rig)
        page.evaluate(SAY, f'see {URI} for the lease')
        _second_panel(page)
        page.wait_for_timeout(600)
        assert _script_requests(seen) == []                      # not asked: nothing to fail
        assert seen['console'] == [] and page.errors == []       # nothing in the console
        assert page.evaluate(LINKS) == []                        # the text stays as the assistant wrote it
        assert page.evaluate(f'{CHAT}.send("hello")')            # and the panel works as before


def test_an_app_that_serves_it_gets_links_in_every_panel_from_one_import(monkeypatch):
    monkeypatch.setitem(copilot_launcher_rig.INFO, 'family_links', SCRIPT)
    rig = Rig(PROJECT)
    rig.files[SCRIPT] = ('text/javascript; charset=utf-8', URI_LINKS_JS)
    rig.files[DESCRIBE] = ('application/json', json.dumps(CARD))
    with opened(rig) as page:
        seen = _watch(page)
        open_panel(page, rig)
        page.evaluate(SAY, f'see {URI} for the lease')
        page.wait_for_function(f"() => {CHAT}.shadowRoot.querySelector('a.hoard-uri')")
        page.wait_for_function(f"() => ({LINKS})().some((t) => t.includes('Lease renewal'))")     # app · title
        assert page.evaluate(f"{CHAT}.shadowRoot.querySelector('a.hoard-uri').getAttribute('data-hoard-uri')") == URI
        assert page.evaluate(f"{CHAT}.shadowRoot.querySelector('textarea') !== null")             # the panel is intact
        _second_panel(page)
        page.evaluate(SAY, f'and again {URI}')
        page.wait_for_function(f"() => {CHAT}.shadowRoot.querySelector('a.hoard-uri')")
        assert len(_script_requests(seen)) == 1                  # one import for the page, two panels
        assert seen['console'] == [] and page.errors == []


@pytest.mark.parametrize('answer', [None, ('text/html; charset=utf-8', '<!doctype html><title>app</title>'),
                                    ('text/javascript; charset=utf-8', 'export const nothing = 1;')],
                         ids=['missing', 'the app page instead', 'a script without enhance'])
def test_a_script_that_does_not_load_changes_nothing_and_is_not_asked_again(monkeypatch, answer):
    monkeypatch.setitem(copilot_launcher_rig.INFO, 'family_links', SCRIPT)
    rig = Rig(PROJECT)
    if answer:
        rig.files[SCRIPT] = answer
    with opened(rig) as page:
        seen = _watch(page)
        open_panel(page, rig)
        page.evaluate(SAY, f'see {URI} for the lease')
        _second_panel(page)
        page.wait_for_timeout(600)
        assert len(_script_requests(seen)) == 1                  # asked once, never again
        assert page.errors == [] and page.evaluate(LINKS) == []  # no uncaught error; the panel goes on
        assert page.evaluate(f'{CHAT}.send("hello")')


@pytest.mark.parametrize('named', ['//evil.example/x.js', 'https://evil.example/x.js', 'uri-links.js', 7, ''])
def test_only_a_path_of_the_app_itself_is_ever_imported(monkeypatch, named):
    monkeypatch.setitem(copilot_launcher_rig.INFO, 'family_links', named)
    rig = Rig(PROJECT)
    with opened(rig) as page:
        seen = _watch(page)
        open_panel(page, rig)
        page.wait_for_timeout(300)
        assert [url for url in seen['requests'] if 'x.js' in url or 'uri-links' in url] == []
        assert seen['console'] == [] and page.errors == []


def test_the_info_names_the_script_only_once_the_app_installed_it(monkeypatch):
    monkeypatch.setattr(fam_open, '_installed_script', None)
    assert copilot.family_links() == {} and 'family_links' not in copilot.copilot_info('a', 'A', 's', None)
    fam_open.declare_script()
    assert copilot.copilot_info('a', 'A', 's', None)['family_links'] == SCRIPT == fam_open.installed_script()
    fam_open.declare_script('//elsewhere/x.js')                  # never another host
    assert copilot.family_links() == {}
    starlette = pytest.importorskip('starlette.applications')
    app = starlette.Starlette()
    assert fam_open.install_fastapi(app)['script'] == SCRIPT and copilot.family_links() == {'family_links': SCRIPT}
    fam_open.install_fastapi(starlette.Starlette(), script=False)   # an app that leaves the script out keeps its say
    assert copilot.family_links() == {'family_links': SCRIPT}
    fam_open.install_fastapi(starlette.Starlette(), path='/api/elsewhere')   # routes the script would not find
    assert copilot.family_links() == {}


def test_the_launcher_asks_after_the_session_is_set_and_only_what_the_info_names():
    build = LAUNCHER_JS[LAUNCHER_JS.index('  function buildPanel(sessionId) {'):]
    assert build.index('if (sessionId) element.session = sessionId;') < build.index('enhanceFamilyLinks(element);')
    helper = LAUNCHER_JS[LAUNCHER_JS.index('  function enhanceFamilyLinks(element) {'):LAUNCHER_JS.index('  function buildPanel(sessionId) {')]
    assert 'info.family_links' in helper and 'links.enhance(element.shadowRoot, { lang: lang() })' in helper
    assert "'/api/family/uri-links.js'" not in LAUNCHER_JS       # no address of its own: the app names it
