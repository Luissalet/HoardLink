import pytest

from .test_hub_and_server import served  # noqa: F401


def test_gpu_tile_shows_owner_and_counts_used_memory_once(served):
    browser_api = pytest.importorskip("playwright.sync_api")
    _, url = served
    gpu = {"index": 1, "total_mb": 16384, "used_mb": 5120, "base_used_mb": 0,
           "reserved_mb": 10240, "available_mb": 5888}
    leases = [{"gpu": 1, "owner": "boltagon", "purpose": "resident speech recognition", "vram_mb": 6144},
              {"gpu": 1, "owner": "boltagon", "purpose": "resident voice synthesis", "vram_mb": 4096},
              {"gpu": 2, "owner": "another", "purpose": "video", "vram_mb": 1024}]
    with browser_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(locale="es-ES")
        page.route("**/api/lease", lambda route: route.fulfill(json={
            "inventory": True, "gpus": [gpu], "leases": leases, "headroom_mb": 256}))
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("() => window.HubStatus && document.querySelector('.hub-sb-gpu')")
        page.evaluate("() => HubStatus.overview(document.body.appendChild(document.createElement('main')))")
        row = page.locator("main:last-child .hub-gpu-bar").last
        text = row.inner_text()
        assert "boltagon" in text and "another" not in text
        assert "6.0 GiB" in text and "4.0 GiB" in text and "5.8 GiB" in text
        assert row.locator(".u").evaluate("e => e.style.width") == "31.25%"
        assert row.locator(".r").evaluate("e => e.style.width") == "31.25%"
        assert page.locator(".hub-mini-meter span").first.evaluate("e => e.style.height") == "62.5%"
        page.evaluate("""() => window.dispatchEvent(new CustomEvent('hub:leases', {detail:{
          gpus:[{index:1,total_mb:16384,used_mb:9216,base_used_mb:1024,reserved_mb:2048}], leases:[]}}))""")
        assert row.locator(".r").evaluate("e => e.style.width") == "0%"
        assert not row.locator(".hub-gpu-detail").count()
        browser.close()
