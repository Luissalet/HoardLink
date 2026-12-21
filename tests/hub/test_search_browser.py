"""The Search tab in a real browser against a test hub: searching while typing, every option changing the request and
the results, facet chips, «load more», the state in the hash (reload and Back), opening at the exact place, on the
app's home or after starting the app (with a confirmation), copying the URI, related items, the keyboard, the substring
index being built, the memory down, no console errors and the layout at 1440 and 390 px. With HUB_SEARCH_SHOTS set to a
folder, screenshots are saved there."""
import json
import os
import threading
import time
from pathlib import Path
from threading import Event

import pytest

from hoard_link.hub import open_uri

from ._hub_fakes import FakeApp, make_hub, serve, ui_url, wait_for
from ._search_memory_fake import FakeMemory, memory_schema

RO = {"readOnlyHint": True}


def _hub(tmp_path, extra_fakes=()):
    memory = FakeMemory(retry_after_s=1)
    mopple = FakeApp("mopple", [{"name": "mopple_recall", "inputSchema": memory_schema(), "annotations": RO}],
                     {"mopple_recall": memory.recall, "mopple_relate": lambda _args: {"ok": True}})
    people = FakeApp("people", [{"name": "people_search", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}}, "annotations": RO}],
                     {"people_search": lambda a: {"results": [{"title": f"{a['query'].title()} (agenda)", "id": "p7"}] if "marta" in a["query"].lower() else []}})
    kafka, host = FakeApp("kafka"), FakeApp("host")
    fakes = [mopple, people, kafka, host, *extra_fakes]
    hub = make_hub(tmp_path, fakes, extra_apps=["links", "guest"])
    people.tools.append({"name": "receive_document", "title": "Importar documento", "inputSchema": {"type": "object"}})
    hub.get("people").family["handoffs"] = [
        {"tool": "receive_document", "v": 1, "accepts": ["kafka/document"], "result_kind": "record"},
    ]
    hub.get("kafka").family["open"] = [{"uri": "hoard://kafka/document/{id}", "locator": "page:{page}", "path": "/documents/{id}?page={page}"},
                                       {"uri": "hoard://kafka/document/{id}", "path": "/documents/{id}"}]
    hub.get("links").family["open"] = [{"uri": "hoard://links/document/article-{id}", "path": "/#/read/{id}"}]
    hub.facet("refs").link("hoard://links/document/article-9", "hoard://kafka/document/demo", to_label="Resumen enlazado")
    hub.get("links").launchable = True
    hub.get("guest").family["absorbed_by"] = {"id": "host", "module": "guest"}
    return hub, memory, fakes


@pytest.mark.parametrize("width", [1440, 390])
def test_search_tab(tmp_path, width, monkeypatch):
    browser_api = pytest.importorskip("playwright.sync_api")
    shots = Path(os.environ["HUB_SEARCH_SHOTS"]) if os.environ.get("HUB_SEARCH_SHOTS") else None
    hub, memory, fakes = _hub(tmp_path)
    if width == 390:
        hub.facet("refs").link("hoard://kafka/document/roof", "hoard://kafka/document/demo",
                               to_label="Referencia de prueba")
    mopple = fakes[0]
    shown, started = [], []
    monkeypatch.setattr(open_uri, "open_window", lambda url, app_id, *a, **k: shown.append((app_id, url)) or {"ok": True, "mode": "window"})
    monkeypatch.setattr(hub, "start", lambda app_id, wait=True, **k: started.append(app_id) or {"ok": True, "app": app_id})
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
                context = browser.new_context(viewport={"width": width, "height": 900}, locale="es-ES")
                context.grant_permissions(["clipboard-read", "clipboard-write"], origin=hub.config.url)
                page = context.new_page()
                errors, bodies = [], []
                page.on("pageerror", lambda error: errors.append(str(error)))
                # The night needs Faustus, which this Hub does not have; the browser logs each such answer.
                page.on("console", lambda m: errors.append(m.text) if m.type == "error" and not any(
                    path in (m.location or {}).get("url", "") for path in ("/api/night", "/ui/away.js", "/manifest.webmanifest")) else None)
                def record(request):
                    if request.url.endswith("/api/search") and request.method == "POST":
                        data = json.loads(request.post_data)
                        if data.get("sources") != "apps":
                            bodies.append(data)

                page.on("request", record)

                def shot(name):
                    if shots:
                        shots.mkdir(parents=True, exist_ok=True)
                        page.screenshot(path=str(shots / f"search-{width}-{name}.png"), full_page=name != "preview")

                def last():
                    return bodies[-1]

                def search_for(text):
                    box = page.locator(".sr-q")
                    box.fill(text)
                    n = len(bodies)
                    box.press("Enter")
                    wait_for(lambda: len(bodies) > n)
                    page.wait_for_function("() => document.querySelector('#sr-results')?.getAttribute('aria-busy') === 'false'")

                page.goto(ui_url(hub, "/#hub/search"))
                box = page.locator(".sr-q")
                box.wait_for()
                page.wait_for_function("() => !!window.HubOpenUri")
                assert "dos letras" in page.locator(".sr-status").first.inner_text()        # the idle hint
                # Typing searches after a short wait; the earlier keystrokes do not each send a request.
                box.press_sequentially("factura agua", delay=40)
                page.locator(".sr-hit").first.wait_for()
                wait_for(lambda: bodies and bodies[-1]["q"] == "factura agua")
                assert len(bodies) <= 3 and last()["match"] == "text" and last()["facets"] is True and last()["limit"] == 20
                assert last()["dates"] is True and last()["matched_terms"] is True
                assert "31" in page.locator(".sr-count").inner_text()
                assert page.locator("#sr-results .sr-hit").count() == 20
                assert page.locator("#sr-results .sr-hit mark").count() > 0                    # the words highlighted
                marks = {m.lower() for m in page.locator("#sr-results .sr-hit").first.locator("mark").all_inner_texts()}
                assert marks == {"factura", "agua"}                                             # whole words the memory matched
                # Each result says how long ago it is from; the full date is its title.
                date = page.locator("#sr-results .sr-hit").first.locator("time.sr-date")
                assert date.inner_text().startswith("hace ") and "2026" in date.get_attribute("title")
                assert date.get_attribute("datetime").startswith("2026-")
                assert "q=factura+agua" in page.evaluate("location.hash")
                first = page.locator("#sr-results .sr-hit").first
                assert "Kafka's Hoard" in first.inner_text() and "exacto" in first.inner_text()
                first.focus()
                page.keyboard.press("Space")
                preview = page.locator(".hub-uri-preview")
                preview.wait_for()
                assert preview.locator("blockquote mark").count() > 0
                assert preview.locator("dl").get_by_text("Fecha", exact=True).is_visible()
                assert not started and not shown
                assert preview.evaluate("dialog => dialog.getBoundingClientRect().right <= innerWidth")
                if width == 390:
                    preview.get_by_role("button", name="Copiar enlace de familia").click()
                    preview.get_by_role("status").get_by_text("Enlace copiado").wait_for()
                    assert page.evaluate("navigator.clipboard.readText()") == first.get_attribute("data-ref")
                shot("preview")
                page.keyboard.press("Escape")
                preview.wait_for(state="detached")
                if width == 390:
                    assert page.locator("select.sr-match").is_hidden()
                filters = page.locator("details.sr-filters")
                if width < 600:
                    # On a phone the filters are folded: the first result is on screen without opening them.
                    assert filters.get_attribute("open") is None
                    top = first.bounding_box()
                    assert top and top["y"] + 40 < 900, top
                    shot("phone-first-result")
                    filters.locator("summary").click()
                assert filters.get_attribute("open") is not None
                first.locator(".sr-handoffs summary").click()
                first.locator(".sr-handoff-results", has_text="Importar documento").wait_for()
                first.locator(".sr-handoffs summary").click()
                if width == 390:
                    page.locator("select.sr-order").select_option("recent")
                    wait_for(lambda: last().get("order") == "recent")
                    saved = page.locator(".sr-saved")
                    saved.locator("summary").click()
                    saved.get_by_text("Todavía no hay búsquedas guardadas.").wait_for()
                    saved.get_by_role("button", name="Guardar esta búsqueda").click()
                    saved.get_by_role("link", name="factura agua").wait_for()
                    other = context.new_page()
                    other.goto(ui_url(hub, "/#hub/home"))
                    resume = other.locator('.ht-card[data-block="resume"]')
                    resume.get_by_label("Recordar lo que abro").uncheck()
                    other.locator('.ht-card[data-block="resume"][data-state="off"]').wait_for()
                    shortcut = resume.get_by_role("link", name="factura agua")
                    assert "order=recent" in shortcut.get_attribute("href")
                    if shots:
                        shortcut.scroll_into_view_if_needed()
                        other.screenshot(path=str(shots / "home-390-saved-search.png"))
                    shortcut.click()
                    other.wait_for_function("() => document.querySelector('.sr-q')?.value === 'factura agua'")
                    assert other.locator("select.sr-order").input_value() == "recent"
                    other.evaluate("location.hash = '#hub/home'")
                    resume.get_by_label("Recordar lo que abro").check()
                    other.locator('.ht-card[data-block="resume"][data-state="ok"]').wait_for()
                    other.keyboard.press("Control+k")
                    other.locator(".h-paleta").get_by_text("Búsquedas guardadas").wait_for()
                    shortcut = other.locator(".h-paleta [role=option]", has_text="factura agua").first
                    if shots:
                        other.screenshot(path=str(shots / "palette-390-saved-search.png"))
                    shortcut.click()
                    other.wait_for_function("() => location.hash.includes('q=factura+agua') && location.hash.includes('order=recent')")
                    other.locator(".sr-saved summary").click()
                    other.get_by_role("button", name="Quitar factura agua").click()
                    other.get_by_text("Todavía no hay búsquedas guardadas.").wait_for()
                    other.close()
                    saved.locator("summary").click()
                    page.locator("select.sr-order").select_option("relevance")
                    wait_for(lambda: last().get("order") == "relevance")
                # Facet chips with their counts; the words searched.
                chip = page.locator(".sr-chip", has_text="Kafka's Hoard")
                assert chip.locator("small").inner_text() == "31"
                assert page.locator(".sr-chip", has_text="documento").locator("small").inner_text() == "31"
                assert not any("+" in text for text in page.locator(".sr-chip small").all_inner_texts())   # the memory's own, exact
                assert "factura" in page.locator(".sr-terms").inner_text()
                # Freshness: Kafka's importer is days behind.
                assert "va atrasada" in page.locator(".sr-late").first.inner_text()
                shot("results")
                # «Load more» asks for the next page of the memory only.
                more = page.locator(".sr-more")
                assert "20 de 31" in more.inner_text()
                more.click()
                wait_for(lambda: last().get("offset") == 20)
                page.wait_for_function("() => document.querySelectorAll('#sr-results .sr-hit').length === 31")
                assert more.is_hidden() and last()["facets"] is False
                # Every word: all; newest first.
                page.locator("select.sr-match").select_option("all")
                wait_for(lambda: last()["match"] == "all")
                page.wait_for_function("() => document.querySelector('.sr-count')?.textContent.includes('30')")
                page.locator("select.sr-order").select_option("recent")
                wait_for(lambda: last()["order"] == "recent")
                page.wait_for_function("() => document.querySelector('#sr-results .sr-title')?.textContent === 'Factura del agua n.º 1'")
                assert "match=all" in page.evaluate("location.hash") and "order=recent" in page.evaluate("location.hash")
                # Word start: match all with prefix; the words used as prefixes are listed.
                page.locator("select.sr-match").select_option("prefix")
                wait_for(lambda: last().get("prefix") is True and last()["match"] == "all")
                page.locator(".sr-terms-prefixed").wait_for()
                page.locator("select.sr-match").select_option("all")
                wait_for(lambda: "prefix" not in last())
                # The search is in the hash: a new page on the same address restores it; Back undoes the last change.
                url = page.evaluate("location.hash")
                page.go_back()
                page.wait_for_function("() => document.querySelector('select.sr-match').value === 'prefix'")
                page.go_forward()
                page.wait_for_function("() => document.querySelector('select.sr-match').value === 'all'")
                again = context.new_page()
                again.on("pageerror", lambda error: errors.append(str(error)))
                again.goto(ui_url(hub, "/" + url))
                again.locator("#sr-results .sr-hit").first.wait_for()
                assert again.locator(".sr-q").input_value() == "factura agua"
                assert again.locator("select.sr-order").input_value() == "recent" and again.locator("select.sr-match").input_value() == "all"
                assert again.locator("#sr-results .sr-title").first.inner_text() == "Factura del agua n.º 1"
                again.close()
                # Passages: the cited passage and its readable locator; Enter on a result opens it at the exact place.
                page.locator("select.sr-order").select_option("relevance")
                search_for("gotera")
                page.locator(".sr-seg button[data-view='passages']").click()
                wait_for(lambda: last()["passages"] is True)
                page.locator("#sr-results .sr-loc", has_text="página 1").wait_for()
                shot("passages")
                if width == 390:
                    page.locator("#sr-results .sr-hit").first.locator(".sr-preview").click()
                    preview.get_by_role("button", name="Copiar enlace al pasaje").click()
                    preview.get_by_role("status").get_by_text("Enlace copiado").wait_for()
                    address = page.evaluate("navigator.clipboard.readText()")
                    assert address == "hoard://kafka/document/roof#page%3A1"
                    destination = page.evaluate("(uri) => window.HubOpenUri.resolve(uri)", address)
                    assert destination["locator_used"] and destination["url"].endswith("/documents/roof?page=1")
                    preview.get_by_role("button", name="Ver relacionados").click()
                    related = page.get_by_role("dialog", name="Ver relacionados")
                    related.get_by_role("button", name="Referencia de prueba").wait_for()
                    page.keyboard.press("Escape")
                    related.wait_for(state="detached")
                    assert preview.is_visible()
                    with context.expect_page() as tab_info:
                        preview.get_by_role("button", name="Abrir en otra pestaña").click()
                    tab = tab_info.value
                    tab.wait_for_url("**/documents/roof?page=1")
                    assert preview.is_visible() and "q=gotera" in page.evaluate("location.hash")
                    tab.close()
                    preview.get_by_role("button", name="Fijar pasaje").click()
                    preview.get_by_role("status").get_by_text("Fijado en Inicio").wait_for()
                    page.keyboard.press("Escape")
                page.locator(".sr-q").focus()
                page.keyboard.press("ArrowDown")
                assert page.evaluate("document.activeElement.classList.contains('sr-hit')")
                if width == 390:
                    page.keyboard.press("c")
                    page.locator("#toasts .toast", has_text="URI copiada").first.wait_for()
                    assert page.evaluate("navigator.clipboard.readText()") == "hoard://kafka/document/roof#page%3A1"
                    with context.expect_page() as tab_info:
                        page.keyboard.press("Control+Enter")
                    tab = tab_info.value
                    tab.wait_for_url("**/documents/roof?page=1")
                    tab.close()
                page.keyboard.press("Enter")
                wait_for(lambda: shown)
                assert shown[-1] == ("kafka", hub.get("kafka").url.rstrip("/") + "/documents/roof?page=1")
                page.locator("#toasts .toast", has_text="Abierto en").first.wait_for()
                selected = page.locator(".sr-hit.is-return")
                selected.wait_for()
                assert selected.get_attribute("data-ref") == "hoard://kafka/document/roof"
                assert "sel=hoard%3A%2F%2Fkafka%2Fdocument%2Froof%23page%3A1" in page.evaluate("location.hash")
                restored = context.new_page()
                restored.goto(ui_url(hub, "/" + page.evaluate("location.hash")))
                restored.locator(".sr-hit.is-return").wait_for()
                assert restored.locator(".sr-q").input_value() == "gotera"
                if width == 390:
                    assert restored.evaluate("window.HubOpenUri.open('hoard://kafka/document/roof#page%3A2')")["ok"]
                    restored.evaluate("location.hash = '#hub/home'")
                    resume = restored.locator('.ht-card[data-block="resume"]')
                    first_passage = resume.locator('.ht-row[data-key^="res:"]', has_text="Pasaje · page:1")
                    first_passage.get_by_role("button", name="Carta del seguro del tejado").wait_for()
                    assert resume.locator(".ht-row", has_text="Pasaje · page:2").is_visible()
                    count_before = len(shown)
                    first_passage.get_by_role("button", name="Carta del seguro del tejado").click()
                    wait_for(lambda: len(shown) > count_before)
                    assert shown[-1][1].endswith("/documents/roof?page=1")
                    resume.get_by_label("Recordar lo que abro").uncheck()
                    restored.locator('.ht-card[data-block="resume"][data-state="off"]').wait_for()
                    pin = resume.locator('.ht-row[data-key^="pin:"]', has_text="Pasaje · page:1")
                    assert pin.get_by_role("button", name="Carta del seguro del tejado", exact=True).is_visible()
                    pin.get_by_role("button", name="Ver relacionados").click()
                    related = restored.get_by_role("dialog", name="Ver relacionados")
                    related.get_by_role("button", name="Referencia de prueba").click()
                    assert wait_for(lambda: shown[-1][1].endswith("/documents/demo"))
                    related.get_by_text("Vincular por dirección").click()
                    related.get_by_label("Dirección de familia").fill("hoard://people/person/7#note")
                    related.get_by_role("button", name="Vincular", exact=True).click()
                    related.get_by_text("Vínculo guardado").wait_for()
                    related.get_by_role("button", name="hoard://people/person/7", exact=True).wait_for()
                    reverse = hub.facet("refs").around("hoard://people/person/7")
                    assert "hoard://kafka/document/roof" in [node["uri"] for node in reverse["nodes"]]
                    restored.keyboard.press("Escape")
                    related.wait_for(state="detached")
                    count_before = len(shown)
                    restored.keyboard.press("Control+k")
                    command = restored.locator('.h-paleta [role=option]', has_text="Carta del seguro del tejado").first
                    command.click()
                    wait_for(lambda: len(shown) > count_before)
                    assert shown[-1][1].endswith("/documents/roof?page=1")
                    pin.get_by_role("button", name="Desfijar Carta del seguro del tejado").click()
                    pin.wait_for(state="detached")
                    resume.get_by_label("Recordar lo que abro").check()
                restored.close()
                page.locator(".sr-seg button[data-view='documents']").click()
                wait_for(lambda: last()["passages"] is False)
                # Filters: an origin-app chip, a type chip; the apps' own searches show under «Otras fuentes».
                page.locator("select.sr-match").select_option("text")
                wait_for(lambda: last()["match"] == "text")
                search_for("marta seguro tejado")
                page.locator(".sr-chip", has_text="People's Hoard").wait_for()
                page.locator(".sr-others", has_text="Marta Seguro Tejado (agenda)").wait_for()
                page.locator(".sr-chip", has_text="People's Hoard").click()
                wait_for(lambda: last().get("apps") == ["people"])
                page.wait_for_function("() => [...document.querySelectorAll('#sr-results .sr-hit')].length === 1")
                assert "app=people" in page.evaluate("location.hash")
                # Several apps at once: the other chips keep their own counts, the total is the memory's, exact.
                assert page.locator(".sr-chip[data-app='kafka'] small").count() == 0
                assert page.locator(".sr-chip[data-app='links'] small").count() == 0
                page.locator(".sr-chip[data-app='kafka']").click()
                wait_for(lambda: last().get("apps") == ["people", "kafka"])
                page.wait_for_function("() => [...document.querySelectorAll('#sr-results .sr-hit')].length === 2")
                assert page.locator(".sr-count").inner_text().startswith("2 resultados")
                assert page.locator(".sr-chip[aria-pressed='true']").count() == 2
                assert "app=people%2Ckafka" in page.evaluate("location.hash")
                assert page.locator(".sr-chip[data-app='links']").count() == 1                   # still there, to add it
                shot("several-apps")
                both = page.evaluate("location.hash")
                page.locator(".sr-chip[data-app='kafka']").click()                             # and off again, one by one
                wait_for(lambda: last().get("apps") == ["people"])
                page.go_back()                                                                  # Back restores both
                page.wait_for_function("() => document.querySelectorAll(\".sr-chip[aria-pressed='true']\").length === 2")
                assert page.evaluate("location.hash") == both
                page.locator(".sr-clear").click()
                wait_for(lambda: "apps" not in last())
                page.locator(".sr-chip", has_text="persona").click()
                wait_for(lambda: last().get("kinds") == ["person"])
                page.locator(".sr-memonly").wait_for()                                      # types ask the memory only
                page.locator(".sr-clear").click()
                wait_for(lambda: "kinds" not in last())
                # An app without a deep link opens on its home page and says so.
                page.locator("#sr-results .sr-hit", has_text="Marta, la perita").locator(".sr-open").click()
                wait_for(lambda: shown[-1][0] == "people")
                assert shown[-1][1] == hub.get("people").url.rstrip("/") + "/"
                page.locator("#toasts .toast", has_text="portada").first.wait_for()
                # ... and it offers the memory's own page of the item, which an app with deep links does not need.
                marta = page.locator("#sr-results .sr-hit", has_text="Marta, la perita")
                assert marta.locator(".sr-memory-page").inner_text() == "Ver en la memoria"
                assert page.locator("#sr-results .sr-hit", has_text="Carta del seguro").locator(".sr-memory-page").count() == 0
                shot("memory-page")
                marta.locator(".sr-memory-page").click()
                wait_for(lambda: shown[-1][0] == "mopple")
                assert shown[-1][1] == hub.get("mopple").url.rstrip("/") + "/item?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7"
                page.locator("#toasts .toast", has_text="Abierto en Mopple's Hoard").first.wait_for()
                # A stopped app: asked first; Cancel starts nothing; the confirmation starts it and opens the exact place.
                row = page.locator("#sr-results .sr-hit", has_text="Guía para escribir cartas")
                assert "parada" in row.inner_text()
                row.locator(".sr-open").click()
                row.locator(".sr-confirm").wait_for()
                assert "está parada" in row.locator(".sr-confirm").inner_text()
                shot("confirm")
                row.locator(".sr-confirm button", has_text="Cancelar").click()
                assert not started and row.locator(".sr-confirm").count() == 0
                row.locator(".sr-open").click()
                row.locator(".sr-confirm-yes").click()
                wait_for(lambda: started and shown[-1][0] == "links")
                assert started == ["links"] and shown[-1][1] == hub.get("links").url.rstrip("/") + "/#/read/9"
                # Copy the URI; related items open recorded links and can search the title.
                row.locator(".sr-copy").click()
                page.locator("#toasts .toast", has_text="URI copiada").first.wait_for()
                assert page.evaluate("navigator.clipboard.readText()") == "hoard://links/document/article-9"
                n = len(bodies)
                row.locator(".sr-related").click()
                row.get_by_role("button", name="Resumen enlazado").click()
                assert wait_for(lambda: shown[-1][1].endswith("/documents/demo"))
                row.get_by_role("button", name="Publicar vínculo en la memoria").click()
                row.get_by_role("button", name="Vínculo publicado").wait_for()
                published = [c["arguments"] for c in mopple.calls if c["name"] == "mopple_relate"]
                assert len(published) == 1 and published[0]["a"] == "hoard://links/document/article-9"
                assert published[0]["b"] == "hoard://kafka/document/demo" and "idempotency_key" in published[0]
                if width == 390:
                    row.get_by_role("button", name="Elegir para vincular").click()
                row.locator(".sr-related-title").click()
                wait_for(lambda: len(bodies) > n and last()["q"] == "Guía para escribir cartas")
                assert page.locator(".sr-q").input_value() == "Guía para escribir cartas"
                if width == 390:
                    search_for("gotera")
                    page.locator(".sr-link-selection", has_text="Guía para escribir cartas").wait_for()
                    target = page.locator('#sr-results .sr-hit[data-ref="hoard://kafka/document/roof"]')
                    target.get_by_role("button", name="Vincular aquí").click()
                    target.get_by_role("button", name="Guía para escribir cartas").wait_for()
                    assert page.locator(".sr-link-selection").is_hidden()
                    graph = hub.facet("refs").around("hoard://links/document/article-9")
                    assert any(node["uri"] == "hoard://kafka/document/roof" for node in graph["nodes"])
                # Inside a word: the first answers say the index is being built; the tab retries by itself.
                memory.building = 2
                search_for("agente")
                page.locator("select.sr-match").select_option("substring")
                page.locator(".sr-building").wait_for()
                shot("building")
                page.locator("#sr-results .sr-title", has_text="Diseño multiagente").wait_for(timeout=10000)
                assert page.locator(".sr-building").count() == 0
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                shot("substring")
                # The memory down: a note, and the apps' own searches still answer.
                page.locator("select.sr-match").select_option("text")
                mopple.stop()
                page.wait_for_timeout(1700)
                hub.facet("search").__dict__.pop("_running_cache", None)
                search_for("marta")
                page.locator(".sr-down, .sr-error").first.wait_for()
                page.locator(".sr-others", has_text="(agenda)").wait_for()
                shot("memory-down")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert not [e for e in errors if "favicon" not in e and "ERR_CONNECTION_REFUSED" not in e], errors
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        for fake in fakes[1:]:
            fake.stop()
        try:
            mopple.stop()
        except Exception:  # noqa: BLE001 - already stopped by the test
            pass


def test_search_without_desktop_session_renders_memory_then_each_source(tmp_path):
    browser_api = pytest.importorskip("playwright.sync_api")
    slow_started, release_slow = Event(), Event()
    project = {"sphere": "work", "project": "sample"}
    hit = {"uri": "hoard://fast/note/sample", "title": "Balsa de pruebas", "scope": project}

    def recall(args):
        present = args["scope_mode"] == "all" or args.get("scope") == project
        matches = [hit] if present and (args["query"] == "balsa" or args["match"] == "any") else []
        return {"hits": matches, "total": len(matches), "facets": {"origin_app": {"fast": len(matches)}}}

    def slow(args):
        slow_started.set()
        release_slow.wait(timeout=5.0)
        return {"results": [{"title": "Resultado lento"}]} if args["query"] == "balsa" else {"results": []}

    catalogue = [{"name": "search", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}}, "annotations": RO}]
    memory = FakeApp("mopple", handlers={"mopple_recall": recall, "mopple_scopes": lambda _: {"scopes": [project]}})
    slower = FakeApp("slow", catalogue, {"search": slow})
    faster = FakeApp("fast", catalogue, {"search": lambda a: {"results": [
        {"id": "sample", "title": hit["title"], "uri": hit["uri"]}, {"title": "Resultado rápido"}
    ] if a["query"] == "balsa" else []}})
    hub = make_hub(tmp_path, [memory, slower, faster])
    hub.get("fast").family["open"] = [{"uri": "hoard://fast/note/{id}", "path": "/notes/{id}"}]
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
                page = browser.new_page(locale="es-ES")
                search_methods = []
                page.on("request", lambda request: search_methods.append(request.method)
                        if request.url.split("?", 1)[0].endswith("/api/search") else None)
                page.goto(hub.config.url + "/#hub/search")
                box = page.locator(".sr-q")
                box.fill("balsa")
                start = time.monotonic()
                box.press("Enter")
                page.locator("#sr-results .sr-title", has_text=hit["title"]).wait_for()
                assert time.monotonic() - start < 1.5
                assert page.locator("#sr-results .sr-scope-label").inner_text() == "Trabajo · sample"
                page.locator(".sr-others .sr-title", has_text="Resultado rápido").wait_for()
                assert slow_started.wait(5) and not release_slow.is_set()
                assert page.locator(".sr-title", has_text="Resultado lento").count() == 0
                assert page.locator(".sr-title", has_text=hit["title"]).count() == 1
                page.locator(".sr-sources summary").wait_for(timeout=4000)
                page.locator(".sr-sources summary").click()
                release_slow.set()
                page.locator(".sr-sources button", has_text="Reintentar").click()
                page.locator(".sr-others .sr-title", has_text="Resultado lento").wait_for()
                with page.expect_popup() as popup:
                    page.locator("#sr-results .sr-open").click()
                popup.value.wait_for_url(hub.get("fast").url + "/notes/sample")
                popup.value.close()
                # The way back: the opened row is in the address with the query; coming back finds and marks it.
                assert "sel=hoard%3A%2F%2Ffast%2Fnote%2Fsample" in page.evaluate("location.hash")
                page.reload()
                page.locator("#sr-results .sr-hit.is-return .sr-title", has_text=hit["title"]).wait_for()
                assert page.evaluate("document.activeElement.classList.contains('is-return')")
                box = page.locator(".sr-q")
                page.locator("select.sr-scope").select_option(label="Trabajo · sample")
                page.locator("#sr-results .sr-title", has_text=hit["title"]).wait_for()
                assert memory.calls[-1]["arguments"]["scope_mode"] == "project"
                assert not page.locator(".sr-others .sr-title").count()
                box.fill("zzqvxinventada")
                box.press("Enter")
                page.locator(".sr-empty", has_text="No hay resultados").wait_for()
                assert "0 resultados" in page.locator(".sr-count").inner_text()
                assert memory.calls[-1]["arguments"]["match"] == "text"
                assert set(search_methods) == {"GET"}
                assert "versión anterior" not in page.locator("#tab-search").inner_text()
            finally:
                browser.close()
    finally:
        release_slow.set()
        server.shutdown()
        server.server_close()
        hub.close()
        for fake in (memory, slower, faster):
            fake.stop()
