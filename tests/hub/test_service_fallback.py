"""A family service whose owner lives inside a desktop app (embed: Borges inside Writer) keeps answering through its
always-on fallback app (x-family.service_fallback) while the owner is down, and goes back to the owner when it is up."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoard_link.hub import contract, facets, procs
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub


def _app(app_id, port, family=None):
    return SimpleNamespace(id=app_id, name=app_id, family=family or {}, launchable=True, launch=None, kind="app",
                           port=port, host="127.0.0.1", url=f"http://127.0.0.1:{port}", token_file="",
                           folder=f"/apps/{app_id}", launch_reason="")


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(facets, "start_all", lambda *_: None)
    listening: dict[int, int] = {}
    calls: list[tuple[str, str]] = []
    answers: dict[str, dict] = {}
    monkeypatch.setattr(procs, "listening_pids", lambda: dict(listening) or {1: 1})

    def call_app(app, tool, args=None, **_kw):
        calls.append((app.id, tool))
        return answers.get(app.id, {"ok": True, "app": app.id, "tool": tool, "status": 200, "result": {"dim": 384}})

    def health(app):
        code = answers.get(app.id, {}).get("status", 200)
        return procs.Health("healthy" if app.port in listening else "down", code)

    monkeypatch.setattr(procs, "health", health)
    monkeypatch.setattr(contract, "call_app", call_app)
    h = Hub(HubConfig(data_dir=str(tmp_path / "data"), roots=[], icon_dirs=[], faustus_urls=[], jobs_enabled=False),
            gpu_fn=lambda: [])
    h._apps = {"borges": _app("borges", 8766), "borges-embed": _app("borges-embed", 8767, {"service_fallback": "embed"}),
               "kafka": _app("kafka", 5200)}
    h.reachable = lambda app: app
    started: list[str] = []
    h.start = lambda app_id, wait=True, *, automatic=False: (started.append(app_id), listening.update({8767: 2}),
                                                            {"ok": True})[2]
    yield SimpleNamespace(hub=h, listening=listening, calls=calls, answers=answers, started=started)
    h.close()


def test_owner_down_goes_to_the_fallback(hub):
    hub.listening.update({8767: 2})
    res = hub.hub.call_app("borges", "embed_texts", {"texts": ["a"]})
    assert res["ok"] and res["service_owner"] == "borges-embed" and res["service_fallback_for"] == "borges"
    assert hub.calls == [("borges-embed", "embed_texts")]
    assert hub.hub.service_served_by("borges") == "borges-embed"


def test_owner_up_answers_itself(hub):
    hub.listening.update({8766: 1, 8767: 2})
    res = hub.hub.call_app("borges", "embed_status", {})
    assert res["ok"] and res["service_owner"] == "borges" and hub.calls == [("borges", "embed_status")]
    assert hub.hub.service_served_by("borges") is None


def test_owner_listening_but_its_module_off_falls_back(hub):
    hub.listening.update({8766: 1, 8767: 2})
    hub.answers["borges"] = {"ok": False, "status": 409, "error": "Module is off"}
    res = hub.hub.call_app("borges", "embed_texts", {"texts": ["a"]})
    assert res["ok"] and res["service_owner"] == "borges-embed"
    assert hub.calls == [("borges", "embed_texts"), ("borges-embed", "embed_texts")]


def test_a_real_tool_error_from_the_owner_is_not_retried(hub):
    hub.listening.update({8766: 1, 8767: 2})
    hub.answers["borges"] = {"ok": False, "status": 400, "error": "too_many_texts"}
    res = hub.hub.call_app("borges", "embed_texts", {"texts": ["a"]})
    assert not res["ok"] and hub.calls == [("borges", "embed_texts")]


def test_a_stopped_fallback_is_started_for_the_first_call(hub):
    res = hub.hub.call_app("borges", "embed_texts", {"texts": ["a"]})
    assert res["ok"] and hub.started == ["borges-embed"] and res["service_owner"] == "borges-embed"


def test_other_tools_and_apps_are_untouched(hub):
    hub.listening.update({8767: 2})
    hub.hub.call_app("borges", "library_search", {"query": "x"})
    hub.hub.call_app("kafka", "doc_extract", {})
    assert hub.calls == [("borges", "library_search"), ("kafka", "doc_extract")]
    assert hub.hub.service_served_by("kafka") is None


def test_shared_host_port_is_not_evidence_of_a_running_module(hub):
    hub.listening.update({8766: 1, 8767: 2})
    hub.answers["borges"] = {"status": 409}
    assert hub.hub.service_served_by("borges") == "borges-embed"
    hub.answers["borges"] = {"status": 200}
    assert hub.hub.service_served_by("borges", owner_running=False) == "borges-embed"


def test_unhealthy_or_unrelated_listener_does_not_count_as_a_fallback(hub, monkeypatch):
    hub.listening.update({8767: 2})
    hub.answers["borges-embed"] = {"status": 503}
    assert hub.hub.service_served_by("borges") is None
    monkeypatch.setattr(procs, "health", lambda app: procs.Health("foreign", 200, "other"))
    assert hub.hub.service_served_by("borges") is None
