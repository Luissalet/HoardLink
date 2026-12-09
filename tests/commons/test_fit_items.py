"""fit_items / fitItems: a long list answer cut item by item before the shared size cap, opt-in per tool."""
from __future__ import annotations

import json
import subprocess

import pytest
from pydantic import BaseModel

from hoard_link.agentkit import FIT_KEYS, MAX_RESULT_BYTES, Tool, ann, call_tool, cap_result, fit_items, uncapped
from tests.commons.jsrun import JS_DIR, node, normalise, run_js


def size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def rows(n: int, width: int = 300) -> list[dict]:
    return [{"id": i, "text": f"row {i} " + "x" * width} for i in range(n)]


def test_an_answer_that_fits_or_has_no_known_list_is_returned_as_it_is():
    small = {"items": rows(3)}
    assert fit_items(small) is small
    other = {"links": rows(200)}
    assert fit_items(other) is other                                         # not a known key
    assert fit_items([1, 2]) == [1, 2] and fit_items("text") == "text" and fit_items(None) is None
    assert FIT_KEYS == ("items", "results", "hits")


def test_whole_items_are_kept_and_the_answer_says_what_was_cut():
    data = {"items": rows(200), "query": "x"}
    out = fit_items(data)
    kept = out["items"]
    assert kept == data["items"][: len(kept)] and 0 < len(kept) < 200      # whole items, in order
    assert out["truncated"] is True and out["returned"] == len(kept) and out["total"] == 200
    assert f"{len(kept)} of 200 items" in out["hint"] and out["query"] == "x"
    assert size(out) <= MAX_RESULT_BYTES - 300                             # the shared cap has nothing left to cut
    assert cap_result(out) is out
    assert len(data["items"]) == 200 and "truncated" not in data             # the input is not modified


def test_the_answers_own_total_and_the_first_known_key_win():
    out = fit_items({"results": rows(100), "hits": rows(100), "total": 5000})
    assert out["total"] == 5000 and out["returned"] == len(out["results"]) and len(out["hits"]) == 100
    out = fit_items({"rows": rows(100)}, keys=("rows",), limit=4000)
    assert out["truncated"] is True and size(out) <= 4000


def test_paging_names_the_next_value_and_the_end():
    args = {"offset": 40, "limit": 100}
    out = fit_items({"items": rows(100)}, args=args, paging=("offset", "next_offset"), tool="notes_search")
    n = out["returned"]
    assert out["total"] == 140 and out["next_offset"] == 40 + n
    assert "notes_search again" in out["hint"] and f"offset: {40 + n}" in out["hint"] and "(from 40)" in out["hint"]
    last = fit_items({"items": rows(100), "total": 40 + 3}, args=args, paging=("offset", "next_offset"), limit=1500 + 600 + 400)
    assert last["returned"] == 1 and last["next_offset"] == 41
    tail = fit_items({"items": rows(100)}, args={"offset": "junk"}, paging=("offset", "next_offset"))
    assert tail["next_offset"] == tail["returned"] and "(from 0)" in tail["hint"]        # a bad start counts as 0


def test_one_huge_item_still_stays_and_the_shared_cap_cuts_it():
    out = fit_items({"items": [{"t": "q" * 30_000}, {"t": "r"}]})
    assert out["returned"] == 1 and out["items"] == [{"t": "q" * 30_000}]
    assert "truncated" in cap_result(out)


def test_uncapped_context_never_cuts():
    data = {"items": rows(200)}
    with uncapped():
        assert fit_items(data) is data


class Query(BaseModel):
    offset: int = 0


def listing(ctx, args):
    return {"items": rows(300), "total": 300}


def test_call_tool_fits_only_the_tools_that_opt_in():
    plain = Tool("plain_list", "List.", Query, ann(read_only=True), listing)
    fitted = Tool("fitted_list", "List.", Query, ann(read_only=True), listing, fit_items={"paging": ("offset", "next_offset")})
    keyed = Tool("keyed_list", "List.", None, ann(read_only=True), lambda c, a: {"links": rows(300)}, fit_items="links")
    tools = [plain, fitted, keyed]
    blind = call_tool(tools, None, "plain_list", {})
    assert isinstance(blind["truncated"], dict) and "returned" not in blind     # unchanged: the shared cap alone
    out = call_tool(tools, None, "fitted_list", {"offset": 10})
    assert out["truncated"] is True and out["next_offset"] == 10 + out["returned"] and out["total"] == 300
    assert "fitted_list again" in out["hint"]
    assert call_tool(tools, None, "keyed_list", {})["returned"] < 300
    assert len(call_tool(tools, None, "fitted_list", {}, cap=False)["items"]) == 300
    with uncapped():
        assert len(call_tool(tools, None, "fitted_list", {})["items"]) == 300
    with pytest.raises(TypeError):
        call_tool([Tool("bad", "Bad.", None, ann(), listing, fit_items=3)], None, "bad", {})


def test_fit_items_matches_the_node_twin():
    cases = [
        ({"items": rows(200), "query": "x"}, {}),
        ({"results": rows(100), "total": 5000}, {"limit": 6000}),
        ({"rows": [{"t": "ñandú-é" * 30}] * 80}, {"keys": ["rows"], "limit": 3000}),
        ({"items": rows(100)}, {"args": {"offset": 40}, "paging": ("offset", "next_offset"), "tool": "notes_search"}),
        ({"items": rows(5)}, {}),
        ({"items": [{"t": "q" * 30_000}, {"t": "r"}]}, {}),
    ]
    calls = []
    for data, opts in cases:
        js = dict(opts)
        if "paging" in js:
            js["paging"] = {"arg": js["paging"][0], "next": js["paging"][1]}
        calls.append({"fn": "fit_items", "args": [data], "opts": js})
    got = run_js("express.js", calls)
    expected = [normalise(fit_items(data, **{k: tuple(v) if k == "keys" else v for k, v in opts.items()}))
                for data, opts in cases]
    assert got == expected


def test_node_route_fits_only_the_tools_that_opt_in(tmp_path):
    script = tmp_path / "fit.mjs"
    script.write_text(
        f"import {{ makeAgentRoutes }} from '{(JS_DIR / 'express.js').as_uri()}';\n"
        "import assert from 'node:assert/strict';\n"
        "const rows = Array.from({ length: 300 }, (_, i) => ({ id: i, text: `row ${i} ` + 'x'.repeat(300) }));\n"
        "const tools = [{ name: 'plain_list', run: () => ({ items: rows }) },\n"
        "  { name: 'fitted_list', fitItems: { paging: { arg: 'offset', next: 'next_offset' } }, run: () => ({ items: rows, total: 300 }) },\n"
        "  { name: 'keyed_list', fitItems: 'links', run: () => ({ links: rows }) },\n"
        "  { name: 'export_list', fitItems: true, run: () => ({ items: rows }) }];\n"
        "const routes = makeAgentRoutes({ token: 'test', tools, uncappedTools: ['export_list'] });\n"
        "const call = async (name, args = {}) => { let sent; await routes.call({ headers: { authorization: 'Bearer test' }, "
        "body: { name, arguments: args } }, { json(value) { sent = value; }, status() { return this; } }); return sent; };\n"
        "const blind = await call('plain_list');\n"
        "assert.equal(typeof blind.truncated, 'object'); assert.equal(blind.returned, undefined);\n"
        "const fitted = await call('fitted_list', { offset: 10 });\n"
        "assert.equal(fitted.truncated, true); assert.equal(fitted.total, 300);\n"
        "assert.equal(fitted.next_offset, 10 + fitted.returned); assert.ok(fitted.hint.includes('fitted_list again'));\n"
        "assert.deepEqual(fitted.items, rows.slice(0, fitted.returned));\n"
        "assert.ok(Buffer.byteLength(JSON.stringify(fitted)) <= 19700);\n"
        "assert.ok((await call('keyed_list')).returned < 300);\n"
        "assert.equal((await call('export_list')).items.length, 300);\n"
        "assert.equal(rows.length, 300);\n",
        encoding="utf-8",
    )
    result = subprocess.run([node(), str(script)], capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr[-3000:]
