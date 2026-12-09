"""fam_know.recall and knowRecall accept the same match modes and filters as the knowledge service, check them the same
way (tests/vectors/know_recall.json, Python = Node), and report a substring index still being built in one stable
shape."""
from __future__ import annotations

import json

import pytest

from hoard_link import fam_know as know, family
from hoard_link.service_contracts import SERVICE_TOOLS
from tests.commons.fam_hub import TOKEN, FakeHub, ToolError
from tests.commons.jsrun import camel_keys, load_vectors
from tests.commons.test_fam_services_js import run

CASES = load_vectors("know_recall")
BUILDING = "The substring index is building (0 of 120 rows); try again shortly"


def _owner_answer(args, _call):
    query = args.get("query")
    if query == "not ready":
        return {"ok": False, "kind": "not_available", "error": BUILDING}
    if query == "not ready progress":
        return {"ok": False, "kind": "not_available", "error": BUILDING,
                "substring_index": {"state": "building", "rows_done": 0, "rows_total": 120}}
    if query == "not ready http":
        raise ToolError(503, BUILDING)
    if query == "other failure":
        return {"ok": False, "kind": "not_available", "error": "The Mopple store is not installed."}
    return args


@pytest.fixture
def owner(tmp_path, monkeypatch):
    hub = FakeHub()
    monkeypatch.setattr(family, "_state", family.status())
    token_file = tmp_path / "mcp-token"
    token_file.write_text(TOKEN, encoding="utf-8")
    family.configure("fixture", tmp_path, token_file=str(token_file), hub=hub.url)
    for tool in SERVICE_TOOLS["know"]:
        hub.on("mopple", tool, lambda args, call: args)
    hub.on("mopple", "mopple_recall", _owner_answer)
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
    answer = know.recall(*case["args"], **case["opts"])
    assert _outcome(answer) == case["expect"]
    assert len(owner.calls) == calls + (0 if case["expect"].get("error") else 1)   # a refused call sends nothing


def test_node_matches_the_shared_vectors(owner, tmp_path):
    calls = [{"args": case["args"], "opts": camel_keys(case["opts"])} for case in CASES]
    out = run(owner.url, tmp_path / "mcp-token", f"""
      const calls = {json.dumps(calls)};
      const out = [];
      for (const c of calls) out.push(await fam.knowRecall(...c.args, c.opts));
      return out;
    """)
    assert [_outcome(answer) for answer in out] == [case["expect"] for case in CASES]
    assert len(owner.of("mopple_recall")) == sum(1 for case in CASES if "sent" in case["expect"])


def test_python_reports_a_substring_index_being_built(owner):
    answer = know.recall("not ready", match="substring")
    assert answer["ok"] is False and answer["kind"] == know.NOT_READY_KIND == "not_available"
    assert answer["reason"] == know.SUBSTRING_NOT_READY == "substring_index_building"
    assert answer["retry_after_s"] == know.SUBSTRING_RETRY_S == 5
    assert answer["via"] == "mopple" and BUILDING in answer["error"] and "substring_index" not in answer
    progress = know.recall("not ready progress", match="substring")
    assert progress["reason"] == "substring_index_building" and progress["substring_index"]["rows_total"] == 120
    http = know.recall("not ready http", match="substring")
    assert http["kind"] == "not_available" and http["reason"] == "substring_index_building"
    # Only a substring search is read this way; any other failure keeps its kind.
    other = know.recall("not ready", match="all")
    assert other["kind"] == "tool_error" and "reason" not in other
    assert know.recall("other failure", match="substring")["kind"] == "tool_error"
    assert len(owner.of("mopple_recall")) == 5                                  # nothing retried behind the caller


def test_node_reports_a_substring_index_being_built(owner, tmp_path):
    out = run(owner.url, tmp_path / "mcp-token", """
      return {
        plain: await fam.knowRecall("not ready", { match: "substring" }),
        progress: await fam.knowRecall("not ready progress", { match: "substring" }),
        http: await fam.knowRecall("not ready http", { match: "substring" }),
        other: await fam.knowRecall("not ready", { match: "all" }),
        failure: await fam.knowRecall("other failure", { match: "substring" }),
        constants: [fam.KNOW_NOT_READY_KIND, fam.KNOW_SUBSTRING_NOT_READY, fam.KNOW_SUBSTRING_RETRY_S],
      };
    """)
    plain = out["plain"]
    assert plain["ok"] is False and plain["kind"] == "not_available" and plain["reason"] == "substring_index_building"
    assert plain["retry_after_s"] == 5 and BUILDING in plain["error"] and "substring_index" not in plain
    assert out["progress"]["substring_index"]["rows_total"] == 120
    assert out["http"]["kind"] == "not_available" and out["http"]["reason"] == "substring_index_building"
    assert out["other"]["kind"] == "tool_error" and "reason" not in out["other"]
    assert out["failure"]["kind"] == "tool_error"
    assert out["constants"] == [know.NOT_READY_KIND, know.SUBSTRING_NOT_READY, know.SUBSTRING_RETRY_S]


def test_node_refuses_camel_case_filter_names_inside_options(owner, tmp_path):
    out = run(owner.url, tmp_path / "mcp-token", """
      return await Promise.all(["withTitle", "locatorPrefix", "locatorPrefixNot", "orderBy"].map((name) =>
        fam.knowRecall("x", { match: "all", options: { [name]: true } })));
    """)
    assert [answer["kind"] for answer in out] == ["client_error"] * 4
    assert owner.of("mopple_recall") == []


def test_named_filters_are_sent_once_and_an_older_owner_names_them(owner):
    def older(args, _call):
        extra = [name for name in ("prefix", "meta") if name in args]
        raise ToolError(400, "; ".join(f"{name}: Extra inputs are not permitted" for name in extra))

    owner.on("mopple", "mopple_recall", older)
    answer = know.recall("x", match="all", prefix=True, meta={"k": "v"})
    assert answer["kind"] == "tool_error" and answer["unsupported"] == ["prefix", "meta"]
    assert len(owner.calls) == 1
