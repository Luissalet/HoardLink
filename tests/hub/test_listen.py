"""The list to listen to, through the Hub (facet ``listen``)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoard_link.hub import core, listen
from hoard_link.hub.facets import FACET_MODULES, Request


class Hub:
    """A Hub with only the voice app, which can be closed, answer or refuse. What it answers to, the real one has too."""

    def __init__(self, folder):
        self.config = SimpleNamespace(data_dir=str(folder))
        self.running, self.launchable, self.calls = True, True, []

    def get(self, app_id):
        return SimpleNamespace(id=app_id)

    def start(self, app_id, wait=False):
        self.running = self.launchable
        return {"ok": self.running, "error": "" if self.running else "no hay entorno"}

    def call_app(self, app_id, tool, arguments, timeout=0):
        if not self.running:
            return {"ok": False, "status": None, "error": "not reachable"}
        self.calls.append((tool, arguments, timeout))
        if tool == "listening_queue":
            return {"ok": True, "status": 200, "result": {"minutes": arguments["minutes"], "items": [{"id": "a"}]} if arguments else {"items": [{"id": "a", "title": "El faro"}], "left_ms": 9000}}
        if arguments.get("uri") == "hoard://phidias/model/9":
            return {"ok": False, "status": 415, "error": {"detail": {"code": "nothing_to_hear", "message": "No text", "details": {"message_es": "Eso no tiene texto."}}}}
        return {"ok": True, "status": 200, "result": {"ok": True, "existing": False, "place": 2, "reading": {"id": "r1", "uri": "hoard://boltagon/reading/r1", "title": arguments.get("title") or "Sin título"}}}


@pytest.fixture
def facet(tmp_path):
    return listen.ListenFacet(Hub(tmp_path))


def ask(facet, method, body=None, caller="ui", **query):
    req = Request(method, "/api/listen", {key: [str(value)] for key, value in query.items()}, body or {}, lambda: caller, lambda: False)
    return (facet.get if method == "GET" else facet.post)(req)


def test_things_of_any_app_go_to_the_list_and_what_has_no_words_says_so(facet):
    made = ask(facet, "POST", {"things": [{"uri": "hoard://links/link/1", "title": "El faro", "text": "copia"}, {"uri": "hoard://phidias/model/9", "title": "Pieza"}], "style": "talk"})
    assert made["ok"] and made["added"][0]["uri"] == "hoard://boltagon/reading/r1" and made["added"][0]["place"] == 2
    assert made["failed"] == [{"uri": "hoard://phidias/model/9", "title": "Pieza", "error": "Eso no tiene texto.", "code": "nothing_to_hear"}]
    assert facet.hub.calls[1][:2] == ("listening_add", {"style": "talk", "uri": "hoard://links/link/1", "title": "El faro"})
    assert ask(facet, "POST", {"uri": "hoard://phidias/model/9"})["status"] == 409 and ask(facet, "POST", {"things": [{}]})["status"] == 400


def test_the_voice_app_is_opened_when_it_is_closed_and_the_last_list_stays_while_it_is_away(facet):
    assert ask(facet, "GET")["items"][0]["title"] == "El faro"
    facet.hub.running = False
    kept = ask(facet, "GET")
    assert kept["saved"] and kept["items"][0]["title"] == "El faro"
    assert ask(facet, "POST", {"text": "Una nota"})["ok"] and facet.hub.running
    facet.hub.running = facet.hub.launchable = False
    assert ask(facet, "POST", {"text": "Una nota"})["status"] == 503


def test_the_hub_of_these_tests_has_nothing_that_the_real_one_lacks():
    assert [name for name in vars(Hub) if not name.startswith("_") and not callable(getattr(core.Hub, name, None))] == []


def test_what_fits_and_who_can_ask(facet):
    assert ask(facet, "GET", minutes=45, rate=1.2)["minutes"] == 45
    assert facet.hub.calls[-1][1] == {"minutes": 45.0, "rate": 1.2}
    assert ask(facet, "GET", caller=None)["status"] == 401 and ask(facet, "GET", minutes="x")["status"] == 400
    run = facet.handlers()["hub_listen"]
    assert "listen" in FACET_MODULES and run({"minutes": 30})["minutes"] == 30 and run({"things": [{"text": "Hola"}]})["ok"]
