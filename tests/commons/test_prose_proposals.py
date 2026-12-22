"""An agent that proposes a text hears what reads as if a machine had written it, twice at most, before the person sees it."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from hoard_link import fam_prose, fam_taste
from hoard_link import fam_proposals as fp

JS = Path(__file__).resolve().parents[2] / "js" / "hoard-commons"
TEXT = "La casa olía a pan. El tren llegó tarde. Nadie dijo nada."
COLD = "La casa no era solo una casa, sino un testamento de amor y un tapiz de recuerdos que lo cambiaría todo para siempre."
PLAIN = "La casa olía a pan de la víspera y a gas. Ramón abrió la ventana y se quedó mirando el patio, con el abrigo puesto."


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(fam_taste, "brief", lambda *a, **k: None)
    monkeypatch.setattr(fam_taste, "look", lambda *a, **k: [])
    docs = {"1": {"title": "Uno", "text": TEXT}}
    p = fp.Proposals(tmp_path, app="demo", emit=lambda t, d: None)
    p.kind("chapter", load=lambda _c, i: docs.get(i), apply=lambda _c, ref, v: docs[ref.id].update({ref.path: v}))
    yield p
    p.close()


def add(p, pid, after):
    return p.call_tool("proposal_add", {"proposal": pid, "changes": [{"path": "text", "quote": "La casa olía a pan.", "after": after}]})


def test_it_is_said_twice_at_most_and_the_new_change_takes_the_place_of_the_first(app):
    pid = app.call_tool("proposal_open", {"uri": "hoard://demo/chapter/1", "request": "Más larga"}, agent="a")["id"]
    first = add(app, pid, COLD)
    assert first["prose"]["attempt"] == 1 and first["prose"]["of"] == 2 and any("no era solo una casa" in place for place in first["prose"]["places"])
    assert add(app, pid, COLD + " Y nada volvería a ser igual.")["prose"]["attempt"] == 2
    assert "prose" not in add(app, pid, COLD)                                                         # a third time makes it worse
    assert "prose" not in add(app, pid, PLAIN)
    waiting = [c["after"] for c in app.get(pid)["changes"] if c["status"] == "pending"]
    assert waiting == [PLAIN]


def test_plain_words_and_the_persons_own_say_nothing(app):
    pid = app.call_tool("proposal_open", {"uri": "hoard://demo/chapter/1", "request": "x"}, agent="a")["id"]
    assert "prose" not in add(app, pid, PLAIN)
    assert fam_prose.written([{"n": 1, "before": COLD, "after": COLD + " Llovía."}], genre="novel") == []
    assert fam_prose.written([{"n": 1, "before": "", "after": "En definitiva"}, {"n": 2, "after": 7}, {"n": 3, "after": None}]) == []


def test_the_kind_of_writing_comes_from_the_thing():
    assert [fam_prose.genre_of_thing(u) for u in ("hoard://writer/chapter/7", "hoard://hermes/message/3", "hoard://kafka/document/9", "hoard://people/person/1", "", None)] == ["novel", "mail", "report", "general", "general", "general"]


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_node_says_the_same(tmp_path):
    cases = [[{"n": 1, "before": "La casa olía a pan.", "after": COLD}], [{"n": 1, "before": COLD, "after": COLD + " Llovía."}], [{"n": 2, "before": "", "after": PLAIN}],
             [{"n": 4, "before": None, "after": "I hope this email finds you well. It is important to note that the meeting is on Thursday at ten."}]]
    script = tmp_path / "p.mjs"
    script.write_text(f"""
import {{ written, genreOfThing }} from {json.dumps((JS / "prose.js").as_uri())};
import {{ createProposals }} from {json.dumps((JS / "fam-proposals.js").as_uri())};
const [cases, uris, dir, TEXT, COLD, PLAIN] = JSON.parse(process.argv[2]);
const docs = {{ 1: {{ title: "Uno", text: TEXT }} }}, p = createProposals({{ app: "demo", dataDir: dir, emit: () => {{}} }});
p.kind("chapter", {{ load: (id) => docs[id] ?? null, apply: () => {{}} }});
const made = await p.callTool("proposal_open", {{ uri: "hoard://demo/chapter/1", request: "x" }}, {{ agent: "a" }}), rounds = [];
for (const after of [COLD, COLD + " Y nada volvería a ser igual.", COLD, PLAIN]) rounds.push((await p.callTool("proposal_add", {{ proposal: made.id, changes: [{{ path: "text", quote: "La casa olía a pan.", after }}] }})).prose?.attempt ?? 0);
console.log(JSON.stringify({{ said: cases.map((c) => written(c, {{ genre: "mail" }})), kinds: uris.map(genreOfThing), rounds }}));
process.exit(0);
""", encoding="utf-8")
    uris = ["hoard://writer/chapter/7", "hoard://hermes/message/3", "hoard://kafka/document/9", "x", ""]
    out = subprocess.run(["node", str(script), json.dumps([cases, uris, str(tmp_path / "d"), TEXT, COLD, PLAIN])], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["said"] == [fam_prose.written(c, genre="mail") for c in cases] and got["said"][0] and got["said"][3] and not got["said"][1] and not got["said"][2]
    assert got["kinds"] == [fam_prose.genre_of_thing(u) for u in uris] and got["rounds"] == [1, 2, 0, 0]
