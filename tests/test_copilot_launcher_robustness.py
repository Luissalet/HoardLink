"""Robustness of the shared launcher when conversations change under it (one test per guard).

* a saved conversation found gone is dropped only if it is still the saved one;
* a panel already replaced on screen neither writes its session over the new one, nor marks a turn running, nor sends,
  and its context request fails instead of moving the new panel;
* a navigation while the panel mounts, or while a project switch reads the context, makes that read stale;
* no project switch while a send is still reading its context, however long it takes."""
import json
import textwrap

import pytest

from hoard_link.copilot_launcher import LAUNCHER_JS
from tests.commons.jsrun import node
from tests.copilot_launcher_rig import SPACE, Rig, open_panel, opened

CHAT = "document.querySelector('faustus-chat')"


def _function_source(name: str) -> str:
    start = LAUNCHER_JS.index(f'  async function {name}(')
    end = LAUNCHER_JS.index('\n  }\n', start) + len('\n  }\n')
    return LAUNCHER_JS[start:end]


def _node(script: str) -> dict:
    import subprocess
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / 'check.mjs'
        file.write_text(textwrap.dedent(script), encoding='utf-8')
        proc = subprocess.run([node(), str(file)], capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_a_gone_conversation_is_dropped_only_while_it_is_still_the_saved_one():
    out = _node(f"""
        const saved = new Map();
        const store = {{ get: (k) => saved.get(k) ?? null, set: (k, v) => (v ? saved.set(k, v) : saved.delete(k)) }};
        globalThis.window = {{ location: {{ origin: 'http://app' }} }};
        let replaceMeanwhile = false;
        const relayFetch = async () => {{ if (replaceMeanwhile) saved.set('k', 'newer'); return {{ status: 404 }}; }};
        {_function_source('savedSession')}
        saved.set('k', 'old');
        const plain = await savedSession('k');
        const plainLeft = store.get('k');
        saved.set('k', 'old'); replaceMeanwhile = true;
        const raced = await savedSession('k');
        console.log(JSON.stringify({{ plain, plainLeft, raced, racedLeft: store.get('k') }}));
    """)
    assert out == {'plain': None, 'plainLeft': None, 'raced': 'newer', 'racedLeft': 'newer'}


PROJECT_SCRIPT = """
window.__project = 'a'; window.__slow = 0;
window.hoardCopilot = { context: async () => {
  if (window.__slow) { const ms = window.__slow; window.__slow = 0; await new Promise((r) => setTimeout(r, ms)); }
  return { project: { id: window.__project } };
} };"""


def _key(project):
    return f'hoard-copilot:{SPACE}:project:{project}'


def test_a_replaced_panel_cannot_touch_the_conversation_that_replaced_it():
    rig = Rig(PROJECT_SCRIPT)
    with opened(rig) as page:
        open_panel(page, rig)
        page.evaluate(f"window.__old = {CHAT}; window.__old.setSession('sa')")
        assert page.evaluate(f"localStorage.getItem('{_key('a')}')") == 'sa'
        page.evaluate("window.__project = 'b'; window.dispatchEvent(new CustomEvent('hoard:copilot-context-changed'))")
        page.wait_for_function(f"() => {CHAT} !== window.__old")
        page.evaluate("window.__old.setSession('stale')")
        assert page.evaluate(f"localStorage.getItem('{_key('b')}')") is None
        # A turn start from the replaced panel does not mark a turn running: the next switch still happens.
        page.evaluate("window.__old.emit('faustus:turn-start', {})")
        page.evaluate("window.__project = 'a'; window.dispatchEvent(new CustomEvent('hoard:copilot-context-changed'))")
        page.wait_for_function('() => window.__chats === 3')
        assert page.evaluate(f'{CHAT}.session') == 'sa'
        assert page.evaluate("window.__old.contextProvider().then(() => 'ok', (e) => e.name)") == 'AbortError'
        assert page.evaluate(f'{CHAT}.session') == 'sa'
        sends = len(rig.calls)
        assert page.evaluate("window.__old.fetch(location.origin + '/api/chat_stream', { method: 'POST', "
                             "headers: { 'Content-Type': 'application/json' }, body: '{}' })"
                             ".then(() => 'sent', (e) => e.name)") == 'AbortError'
        assert len(rig.calls) == sends


NAV_SCRIPT = """
window.__reads = 0;
window.hoardCopilot = { context: async () => {
  window.__reads += 1;
  await new Promise((r) => setTimeout(r, 300));
  return { project: { id: location.pathname.split('/')[2] || 'none' } };
} };"""


def test_a_navigation_while_the_panel_mounts_mounts_the_new_routes_conversation():
    rig = Rig(NAV_SCRIPT)
    with opened(rig) as page:
        page.goto(rig.url + '/p/a')
        page.evaluate(f"localStorage.setItem('{_key('a')}', 'sa'); localStorage.setItem('{_key('b')}', 'sb')")
        page.get_by_role('button', name='Faustus', exact=True).click()
        page.wait_for_function('() => window.__reads >= 1')    # the mount is reading the context of /p/a
        page.evaluate("history.pushState({}, '', '/p/b')")
        page.wait_for_function(f"() => {CHAT} && {CHAT}.loaded")
        page.wait_for_timeout(1200)
        assert page.evaluate(f'{CHAT}.session') == 'sb'
        assert page.evaluate('window.__chats') == 1


def test_a_navigation_during_a_project_switch_makes_that_switch_stale():
    rig = Rig(NAV_SCRIPT)
    with opened(rig) as page:
        page.goto(rig.url + '/p/a')
        page.evaluate(f"localStorage.setItem('{_key('c')}', 'sc')")
        page.get_by_role('button', name='Faustus', exact=True).click()
        page.wait_for_function(f"() => {CHAT} && {CHAT}.loaded")
        page.evaluate("history.pushState({}, '', '/p/b')")
        page.wait_for_timeout(400)                      # the switch to b is reading its context
        page.evaluate("history.pushState({}, '', '/p/c')")
        page.wait_for_function(f"() => {CHAT}.session === 'sc'", timeout=5000)
        page.wait_for_timeout(500)
        assert page.evaluate('window.__chats') == 2     # a, then c: never b


def test_no_project_switch_while_a_send_is_still_reading_its_context():
    rig = Rig(PROJECT_SCRIPT)
    with opened(rig) as page:
        open_panel(page, rig)
        page.evaluate(f"localStorage.setItem('{_key('b')}', 'sb')")
        page.evaluate(f"window.__slow = 4000; window.__project = 'b'; window.__asked = {CHAT}.contextProvider()")
        page.wait_for_timeout(3200)                     # past the 3 s grace of a starting send
        page.evaluate("window.dispatchEvent(new CustomEvent('hoard:copilot-context-changed'))")
        page.wait_for_timeout(500)
        assert page.evaluate('window.__chats') == 1     # the send still reads its context: no switch
        assert page.evaluate('window.__asked.then((c) => c.project.id)') == 'b'
        assert page.evaluate(f'{CHAT}.session') == 'sb'  # the send's own panel follows the project
        assert page.evaluate('window.__chats') == 1
