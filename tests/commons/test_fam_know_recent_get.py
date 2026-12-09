"""fam_know.recent / fam_know.get and their Node twins knowRecent / knowGet send the same arguments and refuse the same
ones (tests/vectors/know_recent.json, Python = Node), read through the same cache as the other reads, and say
``tool_missing`` when the knowledge service is too old to list or to read cards."""
from __future__ import annotations

import json

import pytest

from hoard_link import fam_know as know, family
from tests.commons.fam_hub import TOKEN, FakeHub
from tests.commons.jsrun import camel_keys, load_vectors
from tests.commons.test_fam_services_js import run

CASES = load_vectors("know_recent")
TOOLS = {"recent": "mopple_recent", "get": "mopple_get"}
NODE = {"recent": "knowRecent", "get": "knowGet"}


@pytest.fixture
def owner(tmp_path, monkeypatch):
    hub = FakeHub()
    monkeypatch.setattr(family, "_state", family.status())
    token_file = tmp_path / "mcp-token"
    token_file.write_text(TOKEN, encoding="utf-8")
    family.configure("fixture", tmp_path, token_file=str(token_file), hub=hub.url)
    for tool in TOOLS.values():
        hub.on("mopple", tool, lambda args, call: args)
    know._cache.clear()
    try:
        yield hub
    finally:
        hub.close()
        hub.server.server_close()


def _outcome(answer: dict) -> dict:
    if answer.get("ok"):
        return {"sent": answer["result"]}
    assert answer["kind"] == "client_error" and answer["via"] == "mopple", answer
    return {"error": True}


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_python_matches_the_shared_vectors(owner, case):
    calls = len(owner.calls)
    answer = getattr(know, case["fn"])(*case["args"], **case["opts"])
    assert _outcome(answer) == case["expect"]
    assert len(owner.calls) == calls + (0 if case["expect"].get("error") else 1)   # a refused call sends nothing
    if "sent" in case["expect"]:
        assert owner.calls[-1]["tool"] == TOOLS[case["fn"]]


def test_node_matches_the_shared_vectors(owner, tmp_path):
    calls = [{"fn": NODE[case["fn"]], "args": case["args"], "opts": camel_keys(case["opts"])} for case in CASES]
    out = run(owner.url, tmp_path / "mcp-token", f"""
      const calls = {json.dumps(calls)};
      const out = [];
      for (const c of calls) out.push(await fam[c.fn](...c.args, c.opts));
      return out;
    """)
    assert [_outcome(answer) for answer in out] == [case["expect"] for case in CASES]
    for fn, tool in TOOLS.items():
        assert len(owner.of(tool)) == sum(1 for case in CASES if case["fn"] == fn and "sent" in case["expect"])


def test_since_is_also_positional_in_python(owner):
    assert know.recent("12h", limit=5)["result"] == {"since": "12h", "limit": 5}


def test_reads_fall_back_to_the_kept_answer_while_the_memory_is_down(owner):
    first = know.recent(since="24h", group_by="app")
    assert first["ok"] and "cached" not in first
    assert know.get(["hoard://kafka/document/7"])["ok"]
    owner.set_state("mopple", "down")
    again = know.recent(since="24h", group_by="app")
    assert again["ok"] and again["cached"] is True and again["result"] == first["result"]
    assert know.get(["hoard://kafka/document/7"])["cached"] is True
    other = know.recent(since="7d")                       # never asked: nothing kept
    assert other["ok"] is False and other["via"] == "mopple"


def test_python_names_an_older_knowledge_service(owner):
    owner.apps["mopple"]["tools"].clear()                 # a memory from before the listing and the cards
    for answer in (know.recent(since="24h"), know.get("hoard://kafka/document/7")):
        assert answer["ok"] is False and answer["kind"] == "tool_missing" and answer["via"] == "mopple", answer


def test_node_names_an_older_knowledge_service_and_exports_the_limits(owner, tmp_path):
    owner.apps["mopple"]["tools"].clear()
    out = run(owner.url, tmp_path / "mcp-token", """
      return {
        recent: await fam.knowRecent({ since: "24h" }),
        get: await fam.knowGet("hoard://kafka/document/7"),
        limits: [fam.KNOW_FACETS, fam.KNOW_MAX_SOURCE_APPS, fam.KNOW_RECENT_GROUPS, fam.KNOW_RECENT_ORDER_BY,
                 fam.KNOW_RECENT_LIMIT, fam.KNOW_TZ_OFFSET_MAX, fam.KNOW_GET_MAX],
      };
    """)
    assert out["recent"]["kind"] == "tool_missing" and out["get"]["kind"] == "tool_missing"
    assert out["limits"] == [list(know.FACETS), know.MAX_SOURCE_APPS, list(know.RECENT_GROUPS),
                             list(know.RECENT_ORDER_BY), know.RECENT_LIMIT, know.TZ_OFFSET_MAX, know.GET_MAX]
