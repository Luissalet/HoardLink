"""The stdlib knowledge client over local HTTP with a synthetic service owner."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from uuid import UUID

import pytest

from hoard_link import fam_know as know, family
from hoard_link.service_contracts import SERVICE_TOOLS
from tests.commons.fam_hub import FakeHub, TOKEN, ToolError


URI = "hoard://fixture/note/one"
OTHER = "hoard://fixture/note/two"
SCOPE = {"sphere": "work", "project": "fixture"}


@pytest.fixture
def owner(tmp_path, monkeypatch):
    hub = FakeHub()
    monkeypatch.setattr(family, "_state", family.status())
    token_file = tmp_path / "mcp-token"
    token_file.write_text(TOKEN, encoding="utf-8")
    family.configure("fixture", tmp_path, token_file=str(token_file), hub=hub.url)
    for tool in SERVICE_TOOLS["know"]:
        hub.on("mopple", tool, lambda args, call: args)
    try:
        yield hub
    finally:
        hub.close()
        hub.server.server_close()


@pytest.mark.parametrize(("api", "positional", "arguments"), [
    ("remember", ({"uri": URI, "text": "é"},), {"item": {"uri": URI, "text": "é"}}),
    ("fact", (URI, "score", None, "2026-01-01", {}), {
        "entity": URI, "attribute": "score", "value": None, "valid_from": "2026-01-01", "evidence": {},
    }),
    ("relate", (URI, OTHER, "related", ""), {"a": URI, "b": OTHER, "rel": "related", "label": ""}),
    ("recall", ("example", SCOPE, ["note"], "2026-01-01", 3), {
        "query": "example", "scope": SCOPE, "kinds": ["note"], "as_of": "2026-01-01", "limit": 3,
    }),
    ("ask", ("what?", SCOPE), {"question": "what?", "scope": SCOPE}),
    ("around", (URI, 2), {"uri": URI, "depth": 2}),
    ("where", (URI,), {"thing": URI}),
    ("recommend", ({"uri": URI},), {"context": {"uri": URI}}),
    ("entity", (URI, "2026-01-01"), {"name_or_uri": URI, "as_of": "2026-01-01"}),
    ("ingest", ("https://example.invalid/test", SCOPE), {"path_or_url": "https://example.invalid/test", "scope": SCOPE}),
    ("ingest", (Path("fixture.txt"),), {"path_or_url": str(Path("fixture.txt").resolve())}),
    ("silence", (URI,), {"uri": URI}),
    ("restore", (URI,), {"uri": URI}),
    ("declare", ({"engine": "sqlite"},), {"catalog": {"engine": "sqlite"}}),
])
def test_routes_to_registered_owner(owner, tmp_path, api, positional, arguments):
    answer = getattr(know, api)(*positional, timeout_s=9)
    assert answer["ok"] and answer["via"] == "mopple"
    if "idempotency_key" in answer:
        assert UUID(answer["idempotency_key"]).version == 4
        arguments = {**arguments, "idempotency_key": answer["idempotency_key"]}
    assert answer["result"] == arguments
    [call] = owner.calls
    assert call["app"] == "mopple" and call["tool"] == "mopple_" + api
    assert call["args"] == arguments
    assert 1 <= call["timeout_s"] <= 9
    assert not (tmp_path / know.OUTBOX_NAME).exists()


def test_offline_writes_replay_in_order_after_reconfigure(owner, tmp_path):
    owner.set_state("mopple", "stopped")
    first = know.remember({"uri": URI, "text": "Bóveda"}, idempotency_key="first")
    second = know.silence(URI, idempotency_key="second")
    assert first["kind"] == second["kind"] == "app_down"
    assert first["queued"] and second["queued"]
    outbox = tmp_path / know.OUTBOX_NAME
    rows = [json.loads(line) for line in outbox.read_text(encoding="utf-8").splitlines()]
    assert [row["idempotency_key"] for row in rows] == ["first", "second"]
    assert TOKEN not in outbox.read_text(encoding="utf-8")
    assert family.health_block()["know"] == {"pending": 2}

    conflict = know.silence(OTHER, idempotency_key="second")
    assert conflict["kind"] == "client_error"
    family.configure("other", tmp_path, hub=owner.url)
    assert know.replay()["sent"] == 0 and family.health_block()["know"]["pending"] == 0
    family.configure("fixture", tmp_path, hub=owner.url)
    owner.calls.clear()
    owner.set_state("mopple", "running")
    assert know.restore(URI, idempotency_key="third")["ok"]
    assert [(call["tool"], call["args"]["idempotency_key"]) for call in owner.calls] == [
        ("mopple_remember", "first"), ("mopple_silence", "second"), ("mopple_restore", "third"),
    ]
    assert family.health_block()["know"] == {"pending": 0}
    assert not outbox.read_text(encoding="utf-8")


def test_owner_refusal_auth_and_corrupt_journal_preserve_recovery(owner, tmp_path):
    token_file = tmp_path / "mcp-token"
    token_file.write_text("invalid", encoding="utf-8")
    assert know.silence(URI)["kind"] == "auth"
    token_file.write_text(TOKEN, encoding="utf-8")

    def reject(*_):
        raise ToolError(400, "bad fixture URI")

    owner.on("mopple", "mopple_silence", reject)
    assert know.silence(URI)["kind"] == "tool_error"
    assert family.health_block()["know"]["pending"] == 0
    owner.set_state("mopple", "stopped")
    assert know.silence(URI)["queued"]
    owner.set_state("mopple", "running")
    stopped = know.replay()
    assert stopped["kind"] == "tool_error" and stopped["sent"] == 0 and stopped["pending"] == 1
    owner.on("mopple", "mopple_silence", {"ok": True})
    assert know.replay() == {"ok": True, "via": "mopple", "sent": 1, "pending": 0}
    outbox = tmp_path / know.OUTBOX_NAME
    outbox.write_text("{", encoding="utf-8")
    assert know.replay()["kind"] == "client_error"
    assert family.health_block()["know"]["pending"] is None
    assert outbox.read_text(encoding="utf-8") == "{"


def test_a_queued_write_the_owner_refuses_does_not_hold_later_writes(owner, tmp_path):
    owner.set_state("mopple", "stopped")
    assert know.silence(URI, idempotency_key="bad")["queued"]
    owner.set_state("mopple", "running")

    def reject(*_):
        raise ToolError(400, "no such item")

    owner.on("mopple", "mopple_silence", reject)
    owner.calls.clear()
    later = know.remember({"uri": OTHER, "text": "x"}, idempotency_key="good")
    assert later["ok"] and later["result"]["item"]["uri"] == OTHER                 # its own answer, not the refusal
    rows = [json.loads(line) for line in (tmp_path / know.OUTBOX_NAME).read_text(encoding="utf-8").splitlines()]
    assert [(row["idempotency_key"], row["refused"]) for row in rows] == [("bad", "no such item")]
    owner.calls.clear()
    assert know.remember({"uri": URI, "text": "y"}, idempotency_key="again")["ok"]
    assert [call["tool"] for call in owner.calls] == ["mopple_remember"]           # the refused one is not sent again
    assert know.replay()["kind"] == "tool_error" and family.health_block()["know"]["pending"] == 1
    owner.on("mopple", "mopple_silence", {"ok": True})
    assert know.replay() == {"ok": True, "via": "mopple", "sent": 1, "pending": 0}


def test_an_app_that_never_had_a_token_gets_one_when_it_first_speaks_to_the_hub(owner, tmp_path):
    fresh = tmp_path / "never-served"
    family.configure("fixture", fresh, hub=owner.url)
    assert not (fresh / "mcp-token").exists()
    assert know.recall("x")["kind"] == "auth"                       # the hub does not know the new token yet
    token = (fresh / "mcp-token").read_text(encoding="utf-8")
    assert len(token) >= 16 and family._token() == token             # stable from now on


def test_read_cache_isolated_by_query_scope_token_and_invalidated_by_write(owner, tmp_path, monkeypatch):
    owner.on("mopple", "mopple_recall", [{"uri": URI}])
    live = know.recall("fruit", SCOPE)
    assert live == {"ok": True, "via": "mopple", "result": [{"uri": URI}]}
    live["result"].clear()
    owner.set_state("mopple", "stopped")
    cached = know.recall("fruit", {"project": "fixture", "sphere": "work"})
    assert cached["result"] == [{"uri": URI}] and cached["cached"] and cached["offline_kind"] == "app_down"
    assert know.recall("fruit", {"sphere": "personal"})["kind"] == "app_down"
    assert know.recall("flowers", SCOPE)["kind"] == "app_down"
    token_file = tmp_path / "mcp-token"
    token_file.write_text("invalid", encoding="utf-8")
    assert know.recall("fruit", SCOPE)["kind"] == "auth"
    token_file.write_text(TOKEN, encoding="utf-8")
    owner.set_state("mopple", "running")
    assert know.silence(URI)["ok"]
    owner.set_state("mopple", "stopped")
    assert know.recall("fruit", SCOPE)["kind"] == "app_down"

    monkeypatch.setattr(know, "CACHE_S", 0)
    owner.set_state("mopple", "running")
    assert know.recall("fruit", SCOPE)["ok"]
    owner.set_state("mopple", "stopped")
    assert know.recall("fruit", SCOPE)["kind"] == "app_down"


def test_client_errors_do_not_call_owner(owner):
    assert know.fact(URI, "score", float("nan"))["kind"] == "client_error"
    assert know.remember([])["kind"] == "client_error"
    assert know.ingest(None)["kind"] == "client_error"
    assert know.fact(URI)["kind"] == "client_error"
    assert owner.calls == []


def test_concurrent_writes_and_retry_of_same_key(owner):
    owner.set_state("mopple", "stopped")
    with ThreadPoolExecutor(max_workers=8) as pool:
        queued = list(pool.map(lambda n: know.remember({"title": n}, idempotency_key=str(n)), range(8)))
    assert all(result["queued"] for result in queued)
    assert family.health_block()["know"]["pending"] == 8
    assert know.remember({"title": 4}, idempotency_key="4")["queued"]
    assert family.health_block()["know"]["pending"] == 8
    owner.set_state("mopple", "running")
    owner.calls.clear()
    answer = know.remember({"title": 4}, idempotency_key="4")
    assert answer["ok"] and answer["idempotency_key"] == "4"
    assert len([call for call in owner.calls if call["args"]["idempotency_key"] == "4"]) == 1
    assert know.replay()["ok"]
    assert sorted(call["args"]["idempotency_key"] for call in owner.calls) == list("01234567")


def test_recall_sends_passage_options_only_when_given(owner):
    assert know.recall("example", granularity="passage", per_document=4, timeout_s=9)["result"] == {
        "query": "example", "limit": 10, "granularity": "passage", "per_document": 4}
    assert know.recall("example", granularity="document")["result"] == {
        "query": "example", "limit": 10, "granularity": "document"}
    assert know.recall("example")["result"] == {"query": "example", "limit": 10}
    assert [call["args"].get("granularity") for call in owner.calls] == ["passage", "document", None]


@pytest.mark.parametrize("options", [{"granularity": "chunk"}, {"granularity": ""}, {"per_document": 0},
                                     {"per_document": 21}, {"per_document": True}, {"per_document": 2.0}])
def test_recall_refuses_bad_passage_options_before_calling(owner, options):
    answer = know.recall("example", **options)
    assert answer["kind"] == "client_error" and not answer["ok"] and answer["via"] == "mopple"
    assert owner.calls == []


def test_an_older_owner_refusing_passage_options_is_named_not_hidden(owner):
    def older(args, _call):
        extra = [name for name in ("granularity", "per_document") if name in args]
        if extra:
            raise ToolError(400, "; ".join(f"{name}: Extra inputs are not permitted" for name in extra))
        return [{"uri": URI}]

    owner.on("mopple", "mopple_recall", older)
    answer = know.recall("example", granularity="passage", per_document=2)
    assert not answer["ok"] and answer["kind"] == "tool_error" and "Extra inputs are not permitted" in answer["error"]
    assert answer["unsupported"] == ["granularity", "per_document"] and "update" in answer["hint"]
    assert len(owner.calls) == 1                                            # no silent retry without the options
    assert know.recall("example")["result"] == [{"uri": URI}]

    def other_refusal(*_):
        raise ToolError(400, "query: too short")

    owner.on("mopple", "mopple_recall", other_refusal)
    plain = know.recall("example", granularity="passage")
    assert plain["kind"] == "tool_error" and "unsupported" not in plain and "hint" not in plain


def test_recall_sends_paging_and_filter_options_only_when_given(owner):
    answer = know.recall("example", source_app="links", match="all", order="recent", offset=0)
    assert answer["result"] == {"query": "example", "limit": 10, "source_app": "links", "match": "all",
                                "order": "recent", "offset": 0}
    assert know.recall("example", match="text", offset=20)["result"] == {
        "query": "example", "limit": 10, "match": "text", "offset": 20}
    assert know.recall("example", source_app="")["result"] == {"query": "example", "limit": 10, "source_app": ""}
    assert know.recall("example", match=None, order=None, offset=None)["result"] == {"query": "example", "limit": 10}


def test_recall_passes_extra_options_through_unvalidated(owner):
    answer = know.recall("example", order="recent", options={"future_flag": True, "weights": {"text": 0.5}, "gone": None})
    assert answer["result"] == {"query": "example", "limit": 10, "order": "recent", "future_flag": True,
                                "weights": {"text": 0.5}}
    assert know.recall("example", options={})["result"] == {"query": "example", "limit": 10}


@pytest.mark.parametrize("options", [
    {"match": "some"}, {"match": ""}, {"order": "oldest"}, {"offset": -1}, {"offset": True}, {"offset": 1.0},
    {"offset": "2"}, {"source_app": 3}, {"options": ["future_flag"]}, {"options": {"limit": 3}},
    {"options": {"offset": 3}}, {"options": {"query": "other"}}, {"options": {"timeout_s": 3}},
    {"options": {"flag": object()}}, {"options": {"flag": float("nan")}}, {"options": {3: True}}])
def test_recall_refuses_bad_paging_or_extra_options_before_calling(owner, options):
    answer = know.recall("example", **options)
    assert answer["kind"] == "client_error" and not answer["ok"] and answer["via"] == "mopple"
    assert owner.calls == []


def test_an_older_owner_refusing_paging_or_extra_options_is_named(owner):
    def older(args, _call):
        extra = [name for name in ("match", "order", "offset", "future_flag") if name in args]
        if extra:
            raise ToolError(400, "; ".join(f"{name}: Extra inputs are not permitted" for name in extra))
        return [{"uri": URI}]

    owner.on("mopple", "mopple_recall", older)
    answer = know.recall("example", source_app="links", order="recent", offset=10, options={"future_flag": 1})
    assert not answer["ok"] and answer["kind"] == "tool_error"
    assert answer["unsupported"] == ["order", "offset", "future_flag"] and "update" in answer["hint"]
    assert len(owner.calls) == 1                                            # no silent retry without the options
    assert know.recall("example", source_app="links")["result"] == [{"uri": URI}]

    def wording(*_):
        raise ToolError(400, "query: unknown words reordered by matcher")  # option names only inside other words

    owner.on("mopple", "mopple_recall", wording)
    plain = know.recall("example", match="all", order="recent")
    assert plain["kind"] == "tool_error" and "unsupported" not in plain
