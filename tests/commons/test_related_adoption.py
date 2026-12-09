"""«Related across the family» after the first apps adopted it: the element re-asks after it is moved out of the document
and back, follows ``data-private`` live, takes a ``private-label``; the server sends icons only when asked, asks the
memory for the minimum reasonable number of passages, and a hung memory never queues later questions."""
from __future__ import annotations

import json
import threading
import time

from hoard_link import fam_related as rel
from tests.commons.test_fam_related import TEXT, _hits, hub  # noqa: F401 (fixture)
from tests.commons.test_related_browser import READY, App, app, browser, page_html, wait_state  # noqa: F401 (fixtures)
from tests.commons.jsrun import run_js

OTHER = {**READY, "items": [READY["items"][2]], "apps": [READY["apps"][1]]}


def _open(browser, app, html):  # noqa: F811
    app.page = html
    page = browser.new_page(viewport={"width": 900, "height": 800}, reduced_motion="reduce")
    page.goto(app.url)
    return page


def _titles(app):  # noqa: F811
    return [q["title"][0] for q in app.related_calls()]


# --------------------------------------------------------------------------------------------------- (d) (e) reconnect

def test_attributes_changed_while_out_of_the_document_ask_again_once_back(browser, app):  # noqa: F811
    app.answer = lambda q: (200, READY if q["title"] == ["Lease renewal 2026"] else OTHER)
    page = _open(browser, app, page_html())
    wait_state(page, "ready")
    page.evaluate("""() => { const el = document.querySelector('hoard-related'); const box = el.parentElement;
        el.remove(); el.setAttribute('uri', 'hoard://kafka/document/42'); el.setAttribute('item-title', 'Insurance policy');
        box.replaceChildren(el); }""")
    page.wait_for_function("() => document.querySelector('hoard-related').shadowRoot.querySelectorAll('li').length === 1")
    wait_state(page, "ready")
    assert _titles(app) == ["Lease renewal 2026", "Insurance policy"]
    assert page.locator("hoard-related h3.app > span:last-child").text_content() == "Talos's Hoard"
    page.close()


def test_a_reconnection_without_changes_does_not_ask_again(browser, app):  # noqa: F811
    page = _open(browser, app, page_html())
    wait_state(page, "ready")
    page.evaluate("() => { const el = document.querySelector('hoard-related'); const box = el.parentElement;"
                  " el.remove(); box.append(el); }")
    page.wait_for_timeout(400)
    assert len(app.related_calls()) == 1 and page.evaluate("document.querySelector('hoard-related').state") == "ready"
    page.close()


def test_disconnected_while_asking_loads_again_once_back(browser, app):  # noqa: F811
    app.delay = lambda q: 0.8
    page = _open(browser, app, page_html())
    wait_state(page, "loading")
    page.evaluate("() => { const el = document.querySelector('hoard-related'); window.__box = el.parentElement;"
                  " window.__el = el; el.remove(); }")
    page.wait_for_timeout(200)
    app.delay = lambda q: 0.0
    page.evaluate("() => window.__box.append(window.__el)")
    wait_state(page, "ready")
    assert len(app.related_calls()) == 2
    page.close()


# --------------------------------------------------------------------------------------------- (f) (g) data-private

def test_data_private_added_and_removed_later_is_followed_without_remounting(browser, app):  # noqa: F811
    page = _open(browser, app, page_html())
    wait_state(page, "ready")
    page.evaluate("document.body.setAttribute('data-private', '')")
    wait_state(page, "private")
    assert page.locator("hoard-related .note").inner_text() == "Página privada: no se consulta la memoria."
    assert page.locator("hoard-related li").count() == 0                       # the list is gone at once
    page.wait_for_timeout(200)
    assert len(app.related_calls()) == 1
    page.evaluate("document.body.removeAttribute('data-private')")
    wait_state(page, "ready")
    assert len(app.related_calls()) == 2
    page.evaluate("document.querySelector('hoard-related').parentElement.setAttribute('data-private', '')")
    wait_state(page, "private")                                                 # an ancestor counts too
    page.evaluate("document.querySelector('hoard-related').parentElement.removeAttribute('data-private')")
    wait_state(page, "ready")
    page.close()


def test_data_private_on_the_element_itself_and_refresh_rereads_it(browser, app):  # noqa: F811
    page = _open(browser, app, page_html())
    wait_state(page, "ready")
    page.evaluate("document.querySelector('hoard-related').toggleAttribute('data-private', true)")
    wait_state(page, "private")
    calls = len(app.related_calls())
    page.evaluate("document.querySelector('hoard-related').refresh()")
    page.wait_for_timeout(300)
    assert len(app.related_calls()) == calls and page.evaluate("document.querySelector('hoard-related').state") == "private"
    page.evaluate("document.querySelector('hoard-related').removeAttribute('data-private')")
    wait_state(page, "ready")
    page.evaluate("document.querySelector('hoard-related').refresh()")
    page.wait_for_timeout(400)
    assert len(app.related_calls()) == calls + 2                                # the removal, then refresh()
    page.close()


def test_a_private_page_moved_out_and_back_stays_private_and_silent(browser, app):  # noqa: F811
    page = _open(browser, app, page_html(html_attrs="data-private"))
    wait_state(page, "private")
    page.evaluate("() => { const el = document.querySelector('hoard-related'); const box = el.parentElement;"
                  " el.remove(); el.setAttribute('item-title', 'Other'); box.append(el); }")
    page.wait_for_timeout(400)
    assert app.requests == [] and page.evaluate("document.querySelector('hoard-related').state") == "private"
    page.close()


def test_private_label_replaces_the_private_text(browser, app):  # noqa: F811
    page = _open(browser, app, page_html(html_attrs="data-private", attrs='private-label="Hidden on this screen"'))
    wait_state(page, "private")
    assert page.locator("hoard-related .note").inner_text() == "Hidden on this screen"
    page.evaluate("document.querySelector('hoard-related').setAttribute('private-label', 'Still hidden')")
    page.wait_for_function("() => document.querySelector('hoard-related').shadowRoot.querySelector('.note')"
                           ".textContent === 'Still hidden'")
    page.wait_for_timeout(200)
    assert app.requests == []                                                   # a label never asks
    page.close()


# ----------------------------------------------------------------------------------------------------- (h) icons

def test_the_element_draws_the_monogram_when_the_server_sends_no_icon(browser, app):  # noqa: F811
    no_icons = {**READY, "apps": [{k: v for k, v in row.items() if k != "icon"} for row in READY["apps"]]}
    app.answer = lambda q: (200, no_icons)
    errors = []
    page = browser.new_page()
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    app.page = page_html()
    page.goto(app.url)
    wait_state(page, "ready")
    host = page.locator("hoard-related")
    assert host.locator("img").count() == 0
    assert host.locator("h3.app .mono").all_text_contents() == ["L", "T"]
    assert errors == []
    page.close()


def test_server_sends_icons_only_when_asked_in_python_and_node(hub, tmp_path):  # noqa: F811
    hub.recall = lambda args: {"ok": True, "hits": _hits()}
    plain = rel.related(uri="hoard://kafka/document/41", title="Lease renewal 2026", text=TEXT, timeout_s=2)
    assert plain["apps"] and all("icon" not in row for row in plain["apps"])
    rel.forget()
    with_icons = rel.related(uri="hoard://kafka/document/41", title="Lease renewal 2026", text=TEXT, timeout_s=2,
                             icons=True)
    assert [row["icon"] for row in with_icons["apps"]] == [hub.url + "/api/apps/links/icon",
                                                           hub.url + "/api/apps/talos/icon"]
    from tests.commons.test_fam_related import ROOT, JS_DIR, node
    import subprocess
    import tempfile
    from pathlib import Path
    script = f"""
        import * as rel from {json.dumps((JS_DIR / "fam-related.js").resolve().as_uri())};
        import * as link from {json.dumps((ROOT / "js" / "hoard-link.js").resolve().as_uri())};
        link.configure({{ app: "kafka", dataDir: {json.dumps(str(tmp_path))}, tokenFile: {json.dumps(str(tmp_path / "mcp-token"))},
                          hub: {json.dumps(hub.url)} }});
        const args = {{ uri: "hoard://kafka/document/41", title: "Lease renewal 2026", text: {json.dumps(TEXT)}, timeoutS: 2 }};
        const plain = await rel.related(args);
        const icons = await rel.related({{ ...args, icons: true }});
        process.stdout.write(JSON.stringify({{ plain: plain.apps, icons: icons.apps }}));
    """
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "icons.mjs"
        file.write_text(script, encoding="utf-8")
        proc = subprocess.run([node(), str(file)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout)
    assert out["plain"] == plain["apps"] and out["icons"] == with_icons["apps"]


# --------------------------------------------------------------------------------------------------- (i) over-fetch

def test_the_memory_is_asked_for_the_minimum_reasonable_number_of_passages(hub):  # noqa: F811
    asked = []
    hub.recall = lambda args: asked.append((args["limit"], args["per_document"])) or {"ok": True, "hits": []}
    rel.related(title="Lease renewal", timeout_s=2)                                    # limit 6
    rel.related(title="Lease renewal one", limit=6, overfetch=1, timeout_s=2)
    rel.related(title="Lease renewal two", limit=6, overfetch=9, timeout_s=2)           # clamped to 4
    rel.related(title="Lease renewal three", limit=20, overfetch=4, timeout_s=2)        # at most 40
    assert asked == [(14, 1), (8, 1), (26, 1), (40, 1)]
    cases = [(1, 2), (6, 2), (6, 1), (6, 4), (20, 4)]
    python = [rel.ask_size(limit, over) for limit, over in cases]
    assert python == [4, 14, 8, 26, 40]
    node = run_js("fam-related.js", [{"fn": "ask_size", "args": [limit, over]} for limit, over in cases])
    assert node == python


# ----------------------------------------------------------------------------------------------- (j) hung memory

def test_a_hung_memory_never_queues_later_questions(hub):  # noqa: F811
    hub.recall = lambda args: {"ok": True, "hits": _hits()}
    hub.delay = 2.5                                                              # the memory hangs
    answers: list[tuple[float, dict]] = []
    lock = threading.Lock()

    def ask(n):
        started = time.monotonic()
        got = rel.related(title=f"Lease renewal {n}", text=TEXT, timeout_s=0.4)
        with lock:
            answers.append((time.monotonic() - started, got))

    threads = [threading.Thread(target=ask, args=(n,)) for n in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert len(answers) == 12
    assert all(took < 0.4 + 0.4 for took, _ in answers), [took for took, _ in answers]
    reasons = sorted(got["reason"] for _, got in answers)
    assert set(reasons) <= {"timeout", "busy"} and reasons.count("busy") >= 12 - rel.MAX_INFLIGHT
    # one by one, the 10th question still answers within its budget
    for n in range(10):
        started = time.monotonic()
        got = rel.related(title=f"Water bill {n}", text=TEXT, timeout_s=0.4)
        assert time.monotonic() - started < 0.8 and got["reason"] in ("timeout", "busy")
    # the memory answers again: once the hung calls end, a question gets its answer (nothing queued before it)
    hub.delay = 0.0
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        got = rel.related(title="Gas bill", text=TEXT, timeout_s=1.5)
        if got["ok"]:
            break
        rel.forget()
        time.sleep(0.2)
    assert got["ok"] and got["items"], got


# ------------------------------------------------------------------------------------------------------- (k) declined

def test_the_app_declines_an_item_through_scope_with_a_stable_answer(hub):  # noqa: F811
    from tests.commons.test_fam_related import _client
    hub.recall = lambda args: {"ok": True, "hits": _hits()}

    def scope(request):
        state = request.query_params.get("uri", "")
        if state.endswith("/private"):
            return rel.DECLINE
        if state.endswith("/draft"):
            raise rel.Declined("draft")
        return {"sphere": "personal"}

    client = _client(scope=scope, script=False)
    calls = len(hub.calls)
    res = client.get(rel.RELATED_PATH, params={"uri": "hoard://kafka/document/private", "title": "Lease"})
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    assert res.json() == {"ok": False, "items": [], "apps": [], "terms": [], "took_ms": 0, "reason": "declined"}
    draft = client.get(rel.RELATED_PATH, params={"uri": "hoard://kafka/document/draft", "title": "Lease"})
    assert draft.status_code == 200 and draft.json() == {**rel.declined("draft"), "detail": "draft"}
    assert len(hub.calls) == calls                                              # the memory is never asked
    assert client.get(rel.RELATED_PATH, params={"uri": "hoard://kafka/document/41", "title": "Lease"}).json()["ok"]
    assert rel.related(title="Lease", scope=rel.DECLINE) == rel.declined()


def test_node_declines_like_python(hub, tmp_path):  # noqa: F811
    from tests.commons.test_fam_related import ROOT, JS_DIR, node
    import subprocess
    import tempfile
    from pathlib import Path
    script = f"""
        import * as rel from {json.dumps((JS_DIR / "fam-related.js").resolve().as_uri())};
        import * as link from {json.dumps((ROOT / "js" / "hoard-link.js").resolve().as_uri())};
        link.configure({{ app: "kafka", dataDir: {json.dumps(str(tmp_path))}, tokenFile: {json.dumps(str(tmp_path / "mcp-token"))},
                          hub: {json.dumps(hub.url)} }});
        const routes = {{}};
        const app = {{ get: (path, fn) => {{ routes[path] = fn; }} }};
        const call = (query, scope) => new Promise((resolve) => {{
          const routesFor = {{}};
          rel.installRelated({{ get: (p, fn) => {{ routesFor[p] = fn; }} }}, {{ scope, script: false }});
          const res = {{ code: 200, headers: {{}}, set(k, v) {{ this.headers[k] = v; return this; }},
                        status(c) {{ this.code = c; return this; }}, json(b) {{ resolve({{ code: this.code, body: b }}); }} }};
          routesFor[rel.RELATED_PATH]({{ query }}, res);
        }});
        const plain = await call({{ title: "Lease" }}, () => rel.DECLINE);
        const draft = await call({{ title: "Lease" }}, () => {{ throw new rel.Declined("draft"); }});
        const direct = await rel.related({{ title: "Lease", scope: rel.DECLINE }});
        process.stdout.write(JSON.stringify({{ plain, draft, direct }}));
    """
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "declined.mjs"
        file.write_text(script, encoding="utf-8")
        proc = subprocess.run([node(), str(file)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout)
    assert out["plain"] == {"code": 200, "body": rel.declined()}
    assert out["draft"] == {"code": 200, "body": rel.declined("draft")}
    assert out["direct"] == rel.declined() and hub.calls == []


def test_the_element_is_silent_when_the_app_declines(browser, app):  # noqa: F811
    app.answer = lambda q: (200, {"ok": False, "items": [], "apps": [], "terms": [], "took_ms": 0, "reason": "declined"})
    page = _open(browser, app, page_html())
    wait_state(page, "declined")
    host = page.locator("hoard-related")
    assert page.evaluate("document.querySelector('hoard-related').shadowRoot.querySelector('.box')") is None
    assert host.locator("button.retry").count() == 0
    assert page.evaluate("states") == ["loading", "declined"]
    page.close()


def test_a_refusing_status_is_declined_and_shows_the_private_label(browser, app):  # noqa: F811
    for status in (403, 404, 409):
        app.answer = lambda q, s=status: (s, {"detail": "no"})
        page = _open(browser, app, page_html(attrs='private-label="Not shown for drafts"'))
        wait_state(page, "declined")
        assert page.locator("hoard-related .note").inner_text() == "Not shown for drafts"
        assert page.locator("hoard-related button.retry").count() == 0
        page.close()
    app.answer = lambda q: (500, {"detail": "boom"})                           # a real failure still offers Retry
    page = _open(browser, app, page_html())
    wait_state(page, "unavailable")
    assert page.locator("hoard-related button.retry").count() == 1
    page.close()


# ---------------------------------------------------------------------------------------------------------- (l) cache

def test_a_renamed_item_or_a_new_excerpt_asks_again_in_python_and_node(hub, tmp_path):  # noqa: F811
    hub.recall = lambda args: {"ok": True, "hits": _hits()}
    uri = "hoard://kafka/document/41"
    rel.related(uri=uri, title="Lease renewal 2026", text=TEXT, timeout_s=2)
    assert rel.related(uri=uri, title="Lease renewal 2026", text=TEXT, timeout_s=2).get("cached") is True
    renamed = rel.related(uri=uri, title="Lease renewal 2027", text=TEXT, timeout_s=2)
    new_text = rel.related(uri=uri, title="Lease renewal 2026", text=TEXT + " Annex B.", timeout_s=2)
    assert "cached" not in renamed and "cached" not in new_text and len(hub.calls) == 3
    from tests.commons.test_fam_related import ROOT, JS_DIR, node
    import subprocess
    import tempfile
    from pathlib import Path
    script = f"""
        import * as rel from {json.dumps((JS_DIR / "fam-related.js").resolve().as_uri())};
        import * as link from {json.dumps((ROOT / "js" / "hoard-link.js").resolve().as_uri())};
        link.configure({{ app: "kafka", dataDir: {json.dumps(str(tmp_path))}, tokenFile: {json.dumps(str(tmp_path / "mcp-token"))},
                          hub: {json.dumps(hub.url)} }});
        const base = {{ uri: {json.dumps(uri)}, title: "Lease renewal 2026", text: {json.dumps(TEXT)}, timeoutS: 2 }};
        await rel.related(base);
        const again = await rel.related(base);
        const renamed = await rel.related({{ ...base, title: "Lease renewal 2027" }});
        process.stdout.write(JSON.stringify({{ again: again.cached === true, renamed: renamed.cached === true }}));
    """
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "cache.mjs"
        file.write_text(script, encoding="utf-8")
        proc = subprocess.run([node(), str(file)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert json.loads(proc.stdout) == {"again": True, "renamed": False} and len(hub.calls) == 5


def test_the_element_asks_again_after_a_rename_of_the_same_item(browser, app):  # noqa: F811
    page = _open(browser, app, page_html().replace(' title="Lease renewal 2026"', ' item-title="Lease renewal 2026"'))
    wait_state(page, "ready")
    page.evaluate("document.querySelector('hoard-related').setAttribute('item-title', 'Lease renewal 2027')")
    page.wait_for_function("() => document.querySelector('hoard-related').state === 'ready'")
    page.wait_for_timeout(300)
    assert _titles(app) == ["Lease renewal 2026", "Lease renewal 2027"]
    assert {q["uri"][0] for q in app.related_calls()} == {"hoard://kafka/document/41"}
    page.close()


# ------------------------------------------------------------------------------------------------------------ (n) focus

def test_focus_stays_on_the_panel_through_retry_and_redraws(browser, app):  # noqa: F811
    answers = {"n": 0}

    def answer(q):
        answers["n"] += 1
        return (200, {"ok": False, "items": [], "apps": [], "terms": [], "took_ms": 1, "reason": "memory_unavailable"}) \
            if answers["n"] == 1 else (200, READY)

    app.answer = answer
    app.delay = lambda q: 0.3 if answers["n"] >= 1 else 0.0
    page = _open(browser, app, page_html(attrs='lang="en"'))
    wait_state(page, "unavailable")
    focused = "document.querySelector('hoard-related').shadowRoot.activeElement?.dataset.focusKey || null"
    page.locator("hoard-related button.retry").focus()
    page.keyboard.press("Enter")
    wait_state(page, "loading")
    assert page.evaluate(focused) == "head"                                     # Retry is gone: the header has it
    assert page.evaluate("document.activeElement.tagName") == "HOARD-RELATED"
    wait_state(page, "ready")
    assert page.evaluate(focused) == "head"
    page.locator("hoard-related .group a").nth(1).focus()
    calls = len(app.related_calls())
    page.evaluate("document.querySelector('hoard-related').setAttribute('private-label', 'x')")   # a redraw only
    page.wait_for_timeout(150)
    assert len(app.related_calls()) == calls
    assert page.evaluate(focused) == "item:hoard://links/link/8"
    page.close()


def test_a_redraw_never_takes_the_focus_from_the_page(browser, app):  # noqa: F811
    app.delay = lambda q: 0.3
    page = _open(browser, app, page_html() + "")
    page.evaluate("() => { const b = document.createElement('button'); b.id = 'mine'; b.textContent = 'Mine';"
                  " document.body.prepend(b); b.focus(); }")
    wait_state(page, "ready")
    assert page.evaluate("document.activeElement.id") == "mine"
    page.close()
