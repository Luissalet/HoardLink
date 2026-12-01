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
