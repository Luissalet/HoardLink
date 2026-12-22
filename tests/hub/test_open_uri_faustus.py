"""Faustus addresses resolve like any other app's, although Faustus has no manifest on the Hub."""
from hoard_link.hub.open_uri import OpenUriFacet, faustus_entry, resolve

LOCAL = {"reachable": True, "url": "http://127.0.0.1:7000"}
REMOTE = {"reachable": False, "url": "http://127.0.0.1:7000", "where": "Spark3", "remote_state": "running",
          "remote_url": "https://spark3.example.ts.net/"}


def test_a_note_opens_exactly_in_studio():
    res = resolve("hoard://faustus/note/" + "a" * 64, "line:3", [faustus_entry(LOCAL)])
    assert res["ok"] and res["exact"] and res["app"] == "faustus" and res["action"] == "open"
    assert res["url"] == "http://127.0.0.1:7000/api/brain/family-note/" + "a" * 64 + "?locator=line%3A3"


def test_an_example_opens_in_the_library_on_the_spark():
    res = resolve("hoard://faustus/example/k1", None, [faustus_entry(REMOTE)])
    assert res["ok"] and res["exact"] and res["url"] == "https://spark3.example.ts.net/library?type=family&example=k1"


def test_a_memory_opens_faustus_home_instead_of_failing():
    res = resolve("hoard://faustus/memory/1", None, [faustus_entry(LOCAL)])
    assert res["ok"] and not res["exact"] and res["reason"] == "no_match"
    assert res["app"] == "faustus" and res["url"] == "http://127.0.0.1:7000/"


def test_a_stopped_faustus_is_reported_unavailable():
    res = resolve("hoard://faustus/memory/1", None, [faustus_entry({"reachable": False, "url": "http://127.0.0.1:7000"})])
    assert res["ok"] and res["action"] == "unavailable"


def test_the_facet_adds_faustus_from_the_snapshot():
    class Hub:
        apps = []
        def snapshot(self):
            return {"apps": [{"id": "kafka", "name": "Kafka", "url": "http://127.0.0.1:5200", "state": "running"}],
                    "faustus": LOCAL}
        def get(self, app_id):
            return None
    facet = OpenUriFacet.__new__(OpenUriFacet)
    facet.hub = Hub()
    ids = [a["id"] for a in facet._apps()]
    assert ids == ["kafka", "faustus"]
    assert facet.resolve("hoard://faustus/memory/1")["ok"] is True


def test_a_conversation_opens_in_studio():
    res = resolve("hoard://faustus/chat/7f3a-11", "", [faustus_entry(LOCAL)])
    assert res["ok"] and res["exact"] and res["url"].endswith("/studio?s=7f3a-11")
