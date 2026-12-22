"""The Hub's own trace facet against an isolated HTTP server and Chromium."""
import os
from pathlib import Path
import time
from urllib.parse import urlsplit

import pytest

from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub

from ._hub_fakes import serve
from .conftest import free_port
from .test_trace_graph import span


def test_trace_view_updates_from_bus_and_opens_timeline(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    config = HubConfig.load(env={"HOARD_HUB_PORT": str(free_port()),
                                  "HOARD_HUB_DATA_DIR": str(tmp_path / "hubdata")})
    assert config.isolated
    hub = Hub(config)
    now = time.time()
    hub.events.emit_trace_spans([
        {**span(11, 20, trace_id=101, caller="ui", callee="stt", kind="transcribe"), "started_at": now - 2},
        {**span(12, 90, trace_id=102, caller="ui", callee="stt", kind="transcribe", outcome="timeout"),
         "started_at": now - 1},
        {**span(13, 55, trace_id=103, caller="ui", callee="tts", kind="speak"), "started_at": now},
    ], source="hub")
    server = serve(hub)
    origin = hub.config.url.rstrip("/")
    evidence = Path(os.getenv("HUB_TRACE_EVIDENCE", str(tmp_path)))
    evidence.mkdir(parents=True, exist_ok=True)
    try:
        with playwright.sync_playwright() as client:
            browser = client.chromium.launch(channel="chrome", headless=True,
                                             args=["--disable-gpu", "--disable-background-networking",
                                                   "--disable-component-update", "--disable-sync"])
            try:
                for viewport, language in (({"width": 1440, "height": 900}, "es-ES"),
                                           ({"width": 390, "height": 844}, "en-GB")):
                    spanish = language == "es-ES"
                    context = browser.new_context(viewport=viewport, locale=language, reduced_motion="reduce",
                                                  service_workers="block")
                    context.route("**/*", lambda route: route.continue_() if
                                  urlsplit(route.request.url).netloc == urlsplit(origin).netloc else route.abort())
                    page = context.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(origin + "/#hub/trace_graph")
                    facet = page.locator("#tab-trace_graph")
                    playwright.expect(page.get_by_role("heading", name="Quién llama a quién" if spanish else "Who calls whom",
                                                       exact=True)).to_be_visible()
                    playwright.expect(facet.get_by_role("status")).to_have_text("En directo" if spanish else "Live")
                    graph_edge = facet.locator('[data-graph-edge="ui/stt"] .trace-wire-target')
                    row = facet.locator('button[data-edge="ui/stt"]')
                    if spanish:
                        playwright.expect(row).to_have_attribute("aria-label",
                                                                 "Interfaz del Hub → Transcripción, Llamadas 2, Mediana (p50) 20 ms, p95 90 ms, Errores 50\u00a0%")
                        x, y = graph_edge.evaluate("""path => {
                          const pt = path.getPointAtLength(path.getTotalLength() / 2).matrixTransform(path.getScreenCTM());
                          return [pt.x, pt.y];
                        }""")
                        page.mouse.click(x, y)
                    else:
                        row.focus()
                        row.press("Enter")
                    playwright.expect(row).to_have_attribute("aria-pressed", "true")
                    timeline = facet.locator(".trace-detail[open] .hoard-trace").first
                    playwright.expect(timeline).to_be_visible()
                    playwright.expect(timeline).to_contain_text("Transcribir" if spanish else "Transcribe")
                    facet.get_by_role("button", name="60 min", exact=True).click()
                    playwright.expect(facet.get_by_role("button", name="60 min", exact=True)).to_have_attribute("aria-pressed", "true")
                    playwright.expect(timeline).to_be_visible()
                    if spanish:
                        hub.events.emit_trace_spans([
                            {**span(14, 40, trace_id=104, caller="ui", callee="stt", kind="transcribe"),
                             "started_at": time.time()},
                        ], source="hub")
                        playwright.expect(row).to_have_attribute("aria-label",
                                                                 "Interfaz del Hub → Transcripción, Llamadas 3, Mediana (p50) 40 ms, p95 90 ms, Errores 33,3\u00a0%", timeout=12000)
                    # the figures of every row stand under each other, whatever the shared look of buttons says
                    assert page.evaluate("new Set([...document.querySelectorAll('.trace-edge')].map(e => Math.round(e.children[2].getBoundingClientRect().left))).size === 1")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    assert errors == []
                    page.screenshot(path=evidence / f"trace-{viewport['width']}.png", full_page=True)
                    context.close()
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
