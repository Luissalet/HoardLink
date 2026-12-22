"""An agent that names a place wrong is told the right ones, and the id an app gives is enough to say what a proposal is about."""

from __future__ import annotations

import json
import subprocess

import pytest

from hoard_link import fam_proposals as fp
from hoard_link.agentkit import AppError
from tests.commons.jsrun import JS_DIR, node
from tests.commons.test_fam_proposals import App

RECIPE = {"title": "Potaje", "servings": 4, "steps": [{"id": "s1", "text": "Pochar la zebolla a fuego lento, sin que coja color."},
                                                      {"id": "s2", "text": "Cubrir de ajua."}], "tags": ["cuchara"]}
WRONG = ["steps/1/text", "steps/s1/texto/x", "pasos/s1", "steps/9"]
NEAR = ["Places: steps/s1 («Pochar la zebolla a fuego lento, sin que»), steps/s2 («Cubrir de ajua.»).",
        "Places: steps/s1/text.",
        "Places: title, servings, steps/s1/text, tags.",
        "Places: steps/s1 («Pochar la zebolla a fuego lento, sin que»), steps/s2 («Cubrir de ajua.»)."]


def demo(tmp_path):
    p = fp.Proposals(tmp_path, app="demo", ctx=lambda: None)
    p.kind("recipe", load=lambda _a, i: RECIPE if i == "r1" else None, apply=lambda _a, _ref, _v: None)
    p.kind("menu", load=lambda _a, i: {"title": "Semana"} if i in ("m1", "both") else None, apply=lambda _a, _ref, _v: None)
    p.kind("book", load=lambda _a, i: {"title": "Libro"} if i == "both" else None, apply=lambda _a, _ref, _v: None)
    return p


def test_a_wrong_place_is_answered_with_the_ones_next_to_it(tmp_path):
    p = demo(tmp_path)
    assert [fp._nearby(RECIPE, fp.split_path(path)) for path in WRONG] == NEAR
    with pytest.raises(AppError) as stop:
        p.call_tool("proposal_open", {"uri": "r1", "request": "Erratas", "changes": [{"path": "steps/1/text", "quote": "zebolla", "after": "cebolla"}]})
    assert "steps/s1 («Pochar la zebolla" in stop.value.hint and not p.list()["proposals"]


def test_the_id_an_app_gives_is_enough_and_a_shared_one_is_not_guessed(tmp_path):
    p = demo(tmp_path)
    made = p.call_tool("proposal_open", {"uri": "r1", "request": "Erratas", "changes": [{"path": "steps/s1/text", "quote": "zebolla", "after": "cebolla"}]})
    assert made["uri"] == "hoard://demo/recipe/r1" and len(made["changes"]) == 1
    assert p.call_tool("proposal_document", {"uri": "m1"})["title"] == "Semana"
    for said, told in (("both", "hoard://demo/menu/both or hoard://demo/book/both"), ("nada", "hoard://demo/recipe/<id>"), ("", "hoard://demo/recipe/<id>")):
        with pytest.raises(AppError, match="is not an address of demo") as stop:
            p.call_tool("proposal_open", {"uri": said, "request": "x"})
        assert told in str(stop.value)


def test_a_database_app_takes_its_own_id_too(tmp_path):
    app = App(tmp_path)
    p = fp.Proposals(tmp_path, app="demo", ctx=lambda: app)
    p.kind("deck", load=lambda a, i: a.load(i), apply=lambda a, ref, v: a.apply(ref, v))
    assert p.call_tool("proposal_open", {"uri": "d1", "request": "x"})["uri"] == "hoard://demo/deck/d1"


def test_node_answers_the_same(tmp_path):
    script = tmp_path / "places.mjs"
    script.write_text("""
import path from "node:path"; import { pathToFileURL } from "node:url";
const [lib, dir, recipe, wrong] = process.argv.slice(2);
const { createProposals, proposalTools } = await import(pathToFileURL(path.join(lib, "fam-proposals.js")));
const RECIPE = JSON.parse(recipe);
const p = createProposals({ app: "demo", dataDir: dir, sandbox: (fn) => fn() });
p.kind("recipe", { load: (i) => (i === "r1" ? RECIPE : null), apply() {} });
p.kind("menu", { load: (i) => (["m1", "both"].includes(i) ? { title: "Semana" } : null), apply() {} });
p.kind("book", { load: (i) => (i === "both" ? { title: "Libro" } : null), apply() {} });
const tell = async (fn) => { try { return await fn(); } catch (e) { return { error: e.message, hint: e.hint }; } };
const near = [];
for (const at of JSON.parse(wrong)) near.push((await tell(() => p.read("hoard://demo/recipe/r1", at))).hint);
const made = await p.callTool("proposal_open", { uri: "r1", request: "Erratas" });
const both = await tell(() => p.callTool("proposal_open", { uri: "both", request: "x" }));
const none = await tell(() => p.callTool("proposal_open", { uri: "nada", request: "x" }));
console.log(JSON.stringify({ near, uri: made.uri, both: both.error, none: none.error }));
""", encoding="utf-8")
    out = subprocess.run([node(), str(script), str(JS_DIR), str(tmp_path / "data"), json.dumps(RECIPE), json.dumps(WRONG)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["near"] == NEAR and got["uri"] == "hoard://demo/recipe/r1"
    assert "hoard://demo/menu/both or hoard://demo/book/both" in got["both"] and "use hoard://demo/recipe/<id>" in got["none"]
