"""The shared launcher's opt-in page extension points, in a headless browser with a simulated ``<faustus-chat>``.

A page that defines none of them keeps the panel as it was; ``mount`` places the panel in a container of the page,
``slots`` / ``onState`` let the page draw inside it, ``onTurnStart`` / ``onEvent`` / ``onError`` hear the chat,
``fetch`` wraps its requests and ``api`` gives the session, the run, ``stop``, ``rename`` and ``endStream``. A hook
that throws, rejects or hangs never breaks the turn or the panel."""
import json

import pytest

from tests.copilot_launcher_rig import DONE_FRAME, FIRST_FRAME, SPACE, Rig, open_panel, opened

pytest.importorskip('playwright.sync_api')

CHAT = "document.querySelector('faustus-chat')"


def _shape(page):
    return page.evaluate("""() => { const a = document.querySelector('aside.hoard-copilot');
        return { parent: a.parentElement.id || a.parentElement.className, hidden: a.hidden, inline: a.hasAttribute('data-inline'),
                 children: [...a.children].map((n) => n.tagName + (n.dataset.slot ? ':' + n.dataset.slot : '')) }; }""")


def test_a_page_without_the_new_hooks_keeps_the_same_panel():
    rig = Rig("window.__turns = []; window.hoardCopilot = { onTurn(f) { window.__turns.push(f.message); } };")
    with opened(rig) as page:
        open_panel(page, rig)
        assert _shape(page) == {'parent': 'hoard-copilot-layer', 'hidden': False, 'inline': False,
                                'children': ['HEADER', 'DIV']}
        assert page.evaluate('document.querySelectorAll(".hoard-copilot-slot").length') == 0
        assert page.evaluate(f'{CHAT}.send("hello")') == FIRST_FRAME + DONE_FRAME
        assert page.evaluate('window.__turns') == ['hello']
        toggle = page.get_by_role('button', name='Faustus', exact=True)
        toggle.click()
        assert _shape(page)['hidden'] and toggle.get_attribute('aria-expanded') == 'false'
        page.evaluate("window.dispatchEvent(new CustomEvent('hoard:copilot-open'))")
        assert _shape(page) == {'parent': 'hoard-copilot-layer', 'hidden': False, 'inline': False,
                                'children': ['HEADER', 'DIV']}
        assert page.evaluate('window.__chats') == 1 and page.errors == []


def test_mount_places_the_panel_in_the_pages_container_with_open_release_and_visibility():
    body = ('<main><h1>Demo</h1><button id="ask">Ask</button><section id="dock"><p>first</p></section>'
            '<section id="other"></section></main>')
    script = ("window.__log = []; window.addEventListener('hoard:copilot-visibility', "
              "(e) => window.__log.push([e.detail.container.id, e.detail.visible]));"
              "window.hoardCopilot = { mount: { container: '#dock', placement: 'start' } };")
    rig = Rig(script, body=body)
    with opened(rig) as page:
        open_panel(page, rig)
        assert _shape(page) == {'parent': 'dock', 'hidden': False, 'inline': True, 'children': ['HEADER', 'DIV']}
        assert page.evaluate("document.querySelector('#dock').firstElementChild.tagName") == 'ASIDE'
        assert page.locator('aside.hoard-copilot').evaluate('(a) => getComputedStyle(a).position') == 'static'
        toggle = page.get_by_role('button', name='Faustus', exact=True)
        toggle.click()
        toggle.click()
        page.evaluate("window.dispatchEvent(new CustomEvent('hoard:copilot-open', { detail: "
                      "{ container: document.querySelector('#other'), trigger: document.querySelector('#ask') } }))")
        assert _shape(page)['parent'] == 'other'
        page.get_by_role('button', name='Close Faustus').click()
        assert page.evaluate('document.activeElement.id') == 'ask'
        page.evaluate("window.dispatchEvent(new CustomEvent('hoard:copilot-open', { detail: { container: '#other' } }))")
        page.evaluate("window.dispatchEvent(new CustomEvent('hoard:copilot-release', { detail: "
                      "{ container: document.querySelector('#other') } }))")
        assert _shape(page) == {'parent': 'hoard-copilot-layer', 'hidden': True, 'inline': False,
                                'children': ['HEADER', 'DIV']}
        assert page.evaluate('window.__log') == [['dock', True], ['dock', False], ['dock', True], ['dock', False],
                                                 ['other', True], ['other', False], ['other', True], ['other', False]]
        page.evaluate("document.querySelector('#dock').hidden = true")      # a hidden container: the button floats it
        toggle.click()
        assert _shape(page) == {'parent': 'hoard-copilot-layer', 'hidden': False, 'inline': False,
                                'children': ['HEADER', 'DIV']}
        assert page.evaluate('window.__chats') == 1 and page.errors == []   # moved, never rebuilt


STATE_SCRIPT = """
window.__states = [];
window.hoardCopilot = {
  slots: ['top', 'bottom'],
  onState(s, api) {
    window.__api = api;
    window.__states.push([s.change, s.status, s.destination, s.session]);
    api.slots.top.textContent = s.status + ' ' + (s.destination || '');
  },
};
"""


def _wait_state(page, status):
    page.wait_for_function(f"() => (window.__states || []).some((s) => s[1] === {json.dumps(status)})")


def test_slots_and_onstate_follow_the_panel_and_api_renames_the_conversation():
    rig = Rig(STATE_SCRIPT)
    with opened(rig) as page:
        open_panel(page, rig)
        _wait_state(page, 'ready')
        assert _shape(page)['children'] == ['HEADER', 'DIV:top', 'DIV', 'DIV:bottom']
        states = page.evaluate('window.__states')
        assert states[0][:2] == ['visibility', 'idle'] and ['status', 'searching', None, None] in states
        assert states[-1] == ['status', 'ready', 'spark:3', None]
        assert page.evaluate("window.__api.slots.top.textContent") == 'ready spark:3'
        assert page.evaluate('window.__api.panel === ' + CHAT) is True
        page.evaluate(f"{CHAT}.setSession('s1')")
        assert page.evaluate('window.__states.at(-1)') == ['session', 'ready', 'spark:3', 's1']
        assert page.evaluate('window.__api.session()') == 's1'
        assert page.evaluate(f"localStorage.getItem('hoard-copilot:{SPACE}')") == 's1'
        assert page.evaluate("window.__api.rename('  Plan  ')") == {'ok': True, 'name': 'Plan'}
        assert ('PATCH', '/api/session/s1') in rig.paths() and page.evaluate(f'{CHAT}.refreshed') == 1
        assert page.evaluate("window.__api.rename('')") == {'ok': False, 'reason': 'empty'}
        rig.rename_status = 405
        assert page.evaluate("window.__api.rename('Other')") == {'ok': False, 'reason': 'unsupported'}
        rig.rename_status = 500
        assert page.evaluate("window.__api.rename('Other')") == {'ok': False, 'reason': 'failed'}
        rig.relay_destination = 'pc'
        page.evaluate(f"{CHAT}.send('hi')")
        assert ['destination', 'ready', 'pc', 's1'] in page.evaluate('window.__states')
        assert page.errors == []


def test_onstate_reports_an_unavailable_faustus_and_the_retry():
    rig = Rig(STATE_SCRIPT)
    rig.info_status = 503
    rig.info_destination = 'unavailable'
    with opened(rig) as page:
        page.goto(rig.url + '/')
        page.get_by_role('button', name='Faustus', exact=True).click()
        _wait_state(page, 'unavailable')
        last = page.evaluate('window.__states.at(-1)')
        assert last == ['status', 'unavailable', 'unavailable', None]
        assert page.evaluate('window.__api.state().error') == 'Faustus is not reachable'
        assert page.get_by_role('alert').is_visible()                     # the launcher's own notice is still there
        rig.info_status = 200
        page.get_by_role('button', name='Try again').click()
        page.wait_for_function("() => window.__states.at(-1)[1] === 'ready'")
        assert page.evaluate('window.__states.slice(-2).map((s) => s[1])') == ['searching', 'ready']


def test_event_hooks_hear_the_whole_chat_and_failing_hooks_break_nothing():
    script = """
    window.__seen = []; window.__changes = 0;
    window.hoardCopilot = {
      onTurnStart(d, api) { window.__seen.push('start:' + d.message + ':' + (api.panel ? 'panel' : '')); throw new Error('boom'); },
      onEvent(d) { window.__seen.push('event:' + d.type); return Promise.reject(new Error('late')); },
      onError(d) { window.__seen.push('error:' + d.message); throw new Error('again'); },
      onState() { throw new Error('state'); },
      onChange() { window.__changes += 1; },
    };"""
    rig = Rig(script)
    with opened(rig) as page:
        open_panel(page, rig)
        assert page.evaluate(f"{CHAT}.send('hi')") == FIRST_FRAME + DONE_FRAME
        page.evaluate(f"""() => {{ const c = {CHAT};
            c.emit('faustus:event', {{ type: 'delta', delta: 'x' }});
            c.emit('faustus:event', {{ type: 'tool_start', tool: 'edit' }});
            c.emit('faustus:event', {{ type: 'tool_output', tool: 'edit', output: '{{}}' }});
            c.emit('faustus:error', {{ message: 'bad' }});
            c.emit('faustus:turn-end', {{ reason: 'done' }}); }}""")
        page.wait_for_timeout(100)
        assert page.evaluate('window.__seen') == ['start:hi:panel', 'event:delta', 'event:tool_start',
                                                  'event:tool_output', 'error:bad']
        assert page.evaluate('window.__changes') == 1
        assert page.evaluate(f"{CHAT}.send('again')") == FIRST_FRAME + DONE_FRAME
        assert page.evaluate('window.__chats') == 1 and page.errors == []


FETCH_SCRIPT = """
window.__paths = []; window.__mode = 'pass';
window.hoardCopilot = {
  onState(s, api) { window.__api = api; },
  fetch(request, next, api) {
    window.__paths.push(request.method + ' ' + new URL(request.url).pathname);
    const mode = window.__mode;
    if (mode === 'throw') throw new Error('boom');
    if (mode === 'hang') return new Promise(() => {});
    if (mode === 'refuse') throw new DOMException('refused', 'AbortError');
    if (mode === 'short') return new Response('short');
    if (mode === 'late') return next().then((r) => new Promise(() => {}));
    return next();
  },
};"""


def _send(page, message='hi'):
    return page.evaluate(f"{CHAT}.send({json.dumps(message)}).then((t) => t, (e) => 'error:' + e.name)")


def test_the_fetch_wrapper_sees_every_request_and_a_broken_one_is_skipped():
    rig = Rig(FETCH_SCRIPT)
    with opened(rig) as page:
        open_panel(page, rig)
        assert _send(page) == FIRST_FRAME + DONE_FRAME
        assert 'POST /api/chat_stream' in page.evaluate('window.__paths')
        sent = len(rig.calls)
        page.evaluate("window.__mode = 'throw'")
        assert _send(page) == FIRST_FRAME + DONE_FRAME and len(rig.calls) == sent + 1
        page.evaluate("window.__mode = 'short'")
        assert _send(page) == 'short'
        page.evaluate("window.__mode = 'refuse'")
        assert _send(page) == 'error:AbortError'
        for mode in ('hang', 'late'):
            page.evaluate(f"window.__mode = {json.dumps(mode)}")
            started = page.evaluate('Date.now()')
            assert _send(page) == FIRST_FRAME + DONE_FRAME
            assert 1800 <= page.evaluate('Date.now()') - started < 6000
        assert page.errors == []


def test_api_run_stop_and_end_stream_with_a_turn_in_flight():
    rig = Rig(FETCH_SCRIPT)
    with opened(rig) as page:
        open_panel(page, rig)
        page.evaluate(f"{CHAT}.setSession('s1')")
        assert page.evaluate('window.__api.run()') is None
        assert page.evaluate('window.__api.stop()') == {'stopped': False, 'status': 0, 'reason': 'no_run'}
        page.evaluate('window.__hold()')
        page.evaluate(f"() => {{ window.__turn = {CHAT}.send('long'); }}")
        page.wait_for_function("() => window.__api.run() && window.__api.run().runId === 'run-1'")
        assert page.evaluate('window.__api.stop()') == {'stopped': True, 'status': 200}
        assert page.evaluate('window.__api.run().stopRequested') is True
        assert 'POST /api/chat/stop/s1' in page.evaluate('window.__paths')
        stop_call = [c for c in rig.calls if c.get('path') == '/api/chat/stop/s1'][-1]
        assert stop_call['headers'] == {'X-Odysseus-Run-Id': 'run-1'}
        rig.stop_answer = {'stopped': False}
        assert page.evaluate('window.__api.stop()') == {'stopped': False, 'status': 200}
        assert page.evaluate("window.__api.endStream('Stop not confirmed.')") is True
        text = page.evaluate('window.__turn')
        assert text.startswith(FIRST_FRAME) and text.endswith(
            '\n\ndata: {"type":"error","error":"Stop not confirmed."}\n\ndata: [DONE]\n\n')
        resumes = len(rig.calls)
        resumed = page.evaluate(f"{CHAT}.fetch(location.origin + '/api/chat/resume/s1').then((r) => r.text())")
        assert 'Stop not confirmed.' in resumed and len(rig.calls) == resumes     # short-circuited, not relayed
        page.evaluate(f"{CHAT}.emit('faustus:turn-end', {{}})")
        assert page.evaluate('window.__api.run()') is None
        assert page.evaluate("window.__api.endStream('late')") is False
        page.evaluate('window.__release()')
        assert page.errors == []
