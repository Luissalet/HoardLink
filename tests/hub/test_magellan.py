from types import SimpleNamespace
from unittest.mock import Mock
from hoard_link.hub import magellan


def test_on_demand_and_fallback():
    hub = Mock()
    hub.config.isolated = False
    hub.get.return_value = SimpleNamespace(expect_service="magellans-hoard")
    hub.automation_blocked.return_value = False
    hit = {"hits": [{"title":"Result", "url":"https://example.org"}]}
    hub.call_app.side_effect = [{"ok":False,"status":None},{"ok":True,"result":hit}]
    hub.start.return_value = {"ok":True}
    assert magellan.search(hub, "reader", "term", 3, 5) == hit
    hub.start.assert_called_once_with("magellan", wait=True, automatic=True)
    assert hub.call_app.call_args.args[2] == {"query":"term","limit":3,"freshness_days":5}
    hub.call_app.side_effect = OSError()
    assert magellan.search(hub, "reader", "term", 3, 5) is None
    hub.automation_blocked.return_value = True
    hub.call_app.reset_mock()
    assert magellan.search(hub, "reader", "term", 3, 5) is None
    hub.call_app.assert_not_called()


def test_legacy_hub_proxy_only_for_enabled_web(monkeypatch):
    from hoard_link import family, fam_web
    proxy = Mock(return_value={"ok": True, "result": {"hits": [{"title":"Atlas"}]}})
    monkeypatch.setattr(family, "call", proxy)
    monkeypatch.setattr(fam_web, "_post", lambda *args: (200, {"ok":True,"via":"hub"}))
    info = {"enabled": True}
    monkeypatch.setattr(fam_web, "_get", lambda *args: (200, info))
    assert fam_web.search("atlas", engines=["magellan"])["via"] == "magellan"
    proxy.assert_called_once_with("magellan", "magellan_search", {"query":"atlas","limit":10}, timeout=19.)
    assert fam_web.search("atlas", news=True)["via"] == "hub"
    assert fam_web.search("atlas", engines=["bing"])["via"] == "hub"
    info["enabled"] = False
    assert fam_web.search("atlas")["via"] == "hub"
    info.update(enabled=True, search_owner="magellan")
    assert fam_web.search("atlas")["via"] == "hub"
    assert proxy.call_count == 1


def test_owner_only_skips_local_fallback():
    from hoard_link.hub.web import WebFacet
    facet = Mock()
    facet.hub.get.return_value = None
    facet._caller_name.return_value = "client"
    WebFacet.search(facet, "client", False, {"query": "map", "engines": ["magellan"]})
    facet.web_search.return_value.search.assert_not_called()
    facet.web_search.return_value.search.return_value = ([], {})
    facet.web_search.return_value.available_engines.return_value = ["ddg"]
    WebFacet.search(facet, "client", False, {"query": "map"})
    facet.web_search.return_value.search.assert_called_once()
