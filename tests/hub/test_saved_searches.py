from urllib.parse import parse_qs

from hoard_link.hub import tools

from ._hub_fakes import http, make_hub, serve


def test_saved_searches_keep_filters_and_share_removal_with_the_browser(tmp_path):
    hub = make_hub(tmp_path)
    server = serve(hub)
    url = hub.config.url + "/api/search/saved"
    auth = {"Authorization": f"Bearer {hub.token}"}
    args = {"query": "sample archive", "filters": {"match": "all", "scope": "work", "app": "sample"}}
    try:
        status, saved = http(url, args, auth)
        assert status == 200 and saved["search"]["filters"] == args["filters"]
        second = tools.call(hub, "hub_search_save", args)
        assert second["search"]["id"] == saved["search"]["id"]
        assert parse_qs(second["search"]["href"].split("?", 1)[1]) == {
            key: [value] for key, value in {"q": args["query"], **args["filters"]}.items()
        }
        assert http(url, headers=auth)[1]["searches"] == [second["search"]]
        assert tools.call(hub, "hub_search_remove_saved", {"id": saved["search"]["id"]})["removed"]
        assert http(url, headers=auth)[1]["searches"] == []
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
