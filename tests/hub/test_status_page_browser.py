"""Sistema › Estado and the cards of the apps in a real browser: where each one runs, the GPUs and what it says before it has read them."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from ._hub_fakes import make_hub, serve, ui_url                                    # noqa: E402
from .test_today_home import FakeApp                                               # noqa: E402
from .test_waiting_browser import page                                             # noqa: E402,F401 - the fixture

AWAY = {"hermes": ("running", "En marcha en Spark3 (servicio active, HTTP 200)"), "prometheus": ("down", "Parado en Spark3 (servicio failed)")}
GPU = {"ok": True, "gpus": [{"index": 0, "total_mb": 24576, "used_mb": 9000, "free_mb": 15576, "reserved_mb": 12000, "base_used_mb": 3000, "available_mb": 9576}],
       "leases": [{"id": "l1", "gpu": 0, "owner": "vulcan", "purpose": "Malla", "vram_mb": 6000, "state": "granted"}]}


def test_an_app_says_where_it_runs_and_what_is_not_read_yet_is_not_zero(tmp_path, page):  # noqa: F811
    here = FakeApp("kafka")
    hub = make_hub(tmp_path, [here], extra_apps=["hermes", "prometheus"])
    hub._on_spark = lambda app: {"state": AWAY[app.id][0], "where": "Spark3", "url": "http://127.0.0.1:9", "detail": AWAY[app.id][1]} if app.id in AWAY else None
    server = serve(hub)
    try:
        page.route("**/api/lease", lambda route: route.fulfill(json=GPU))
        page.goto(ui_url(hub, "/#hub/apps"))
        card = lambda name: page.locator("#grid .card", has=page.locator("h2", has_text=name))         # noqa: E731
        card("Hermes").locator(".reason", has_text="Corre en Spark 3.").wait_for()
        assert card("Kafka").locator(".reason").is_hidden()                                             # it answers: how it would start does not matter
        assert card("Prometheus").locator(".reason").inner_text().startswith("Está parada en Spark 3.")
        held = []
        page.route("**/api/apps", lambda route: held.append(route))                                                          # the first reading takes a while
        page.goto(ui_url(hub, "/#hub/resources"))
        page.reload()
        page.locator(".hub-tile-sub", has_text="Consultando…").wait_for()
        assert "0 de 0" not in page.locator("#hub-resources").inner_text() and "Apagado" not in page.locator("#hub-resources").inner_text()
        page.unroute("**/api/apps")
        for route in held[-1:]:
            route.continue_()
        rows = page.locator("#hub-resources .hub-table tbody tr")
        rows.nth(2).wait_for()
        assert sorted(rows.locator(".st-label").all_inner_texts()) == ["En marcha", "En marcha · Spark 3", "Parada · Spark 3"]
        key = page.locator(".hub-bar-key")
        assert key.inner_text().split() == ["En", "uso", "Reservado", "sin", "usar"]
        paint = lambda selector: page.locator(selector).first.evaluate("n => { const s = getComputedStyle(n); return s.backgroundColor + s.opacity; }")      # noqa: E731
        assert paint(".hub-bar .u") == paint(".hub-bar-key .u") != paint(".hub-bar .r") == paint(".hub-bar-key .r")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
        for more in rows.locator(".hub-ibtn-more").all():
            box = more.bounding_box()
            assert box["x"] + box["width"] <= 390
        assert page.problems == []
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        here.stop()
