"""What the person usually keeps reaches the agent that proposes, and what they correct by hand or say about a refusal is kept
with the change; the same in Python and in Node."""

from __future__ import annotations

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hoard_link import fam_proposals as fp
from hoard_link import fam_taste, family
from tests.commons.jsrun import JS_DIR, node

TEXT = "La casa olía a pan. Marta cerró la puerta del desván. El tren llegó tarde."


class Hub(BaseHTTPRequestHandler):
    asked: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).asked.append((self.path, body))
        if self.path.endswith("/brief"):
            out = {"ok": True, "text": "- No añadas adverbios en -mente (descartó 18 de 20)", "preferences": ["P1"]}
        elif self.path.endswith("/look"):
            hit = [c["n"] for c in body["changes"] if "mente" in str(c.get("after"))]
            out = {"ok": True, "notes": [{"changes": hit, "preference": "P1", "text": f"Cambios {hit}: adverbios"}] if hit else []}
        else:
            out = {"ok": True, "cases": len(body.get("cases") or [])}
        raw = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def hub(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Hub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Hub.asked = []
    url = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setattr(fam_taste, "_quiet_until", 0.0)
    monkeypatch.setitem(family._state, "app", "demo")
    monkeypatch.setitem(family._state, "enabled", True)
    monkeypatch.setattr(family, "_hub", lambda: url)
    yield url
    server.shutdown()


@pytest.fixture
def app(tmp_path):
    docs, clock, sent = {"1": {"title": "Uno", "text": TEXT}}, [1000.0], []
    p = fp.Proposals(tmp_path, app="demo", clock=lambda: clock[0], emit=lambda t, d: sent.append((t, d)))
    p.kind("page", load=lambda _c, i: docs.get(i), apply=lambda _c, ref, v: docs[ref.id].update({ref.path: v}))
    yield p, docs, clock, sent
    p.close()


def test_the_agent_hears_it_on_opening_and_on_each_change(hub, app):
    p, _docs, _clock, _sent = app
    made = p.call_tool("proposal_open", {"uri": "hoard://demo/page/1", "request": "Mejora"}, agent="a")
    assert made["preferences"].startswith("- No añadas") and Hub.asked[0][1] == {"uri": "hoard://demo/page/1", "proposal": made["id"], "lang": "es"}
    added = p.call_tool("proposal_add", {"proposal": made["id"], "changes": [
        {"path": "text", "quote": "La casa olía a pan.", "after": "La casa olía claramente a pan."}, {"path": "title", "after": "Dos"}]})
    assert added["reconsider"] == ["Cambios [1]: adverbios"] and "preferences" not in added          # said once
    assert "preferences" not in p.open("hoard://demo/page/1", "La página")                           # the person's own page asks nothing


def test_a_normal_write_as_a_proposal_hears_it_too(hub, app):
    p, docs, _clock, _sent = app
    p.tools({"page_set": None}, propose=lambda _c, _n, a: {"uri": "hoard://demo/page/1", "changes": [{"path": "text", "quote": "El tren llegó tarde.", "after": a["to"]}]})
    out = p.plan("page_set", {"to": "El tren llegó lentamente.", "_mode": "propose"}, write=True, agent="a")()
    assert out["proposal"]["reconsider"] and out["proposal"]["preferences"] and docs["1"]["text"] == TEXT


def test_without_a_hub_nothing_changes(app, monkeypatch):
    p, _docs, _clock, _sent = app
    monkeypatch.setitem(family._state, "app", "demo")
    monkeypatch.setitem(family._state, "enabled", True)
    monkeypatch.setattr(family, "_hub", lambda: "http://127.0.0.1:9")
    monkeypatch.setattr(fam_taste, "_quiet_until", 0.0)
    made = p.call_tool("proposal_open", {"uri": "hoard://demo/page/1", "request": "x", "changes": [{"path": "title", "after": "Dos"}]})
    assert made["ok"] and "preferences" not in made and fam_taste._quiet_until > 0
    monkeypatch.setattr(fam_taste, "_quiet_until", 0.0)


def test_what_the_person_corrects_by_hand_goes_with_the_change(app):
    p, docs, clock, sent = app
    uri = "hoard://demo/page/1"
    made = p.open(uri, "x", changes=[{"path": "text", "quote": "La casa olía a pan.", "after": "La casa olía claramente a pan viejo."},
                                     {"path": "text", "quote": "El tren llegó tarde.", "after": "El tren llegó con retraso."}, {"path": "title", "after": "Dos"}])
    p.decide(made["id"], keep="all")
    docs["1"]["text"] = docs["1"]["text"].replace("La casa olía claramente a pan viejo.", "La casa olía a pan viejo.")
    docs["1"]["title"] = "Tres"
    del sent[:]
    clock[0] += 60
    p.list(uri=uri, check=True)
    assert [c["corrected"] for c in p.get(made["id"])["changes"]] == ["La casa olía a pan viejo.", None, "Tres"]
    assert [t for t, _d in sent] == ["proposal.changed"]                          # the Hub hears of it
    docs["1"]["title"] = "Dos"                                              # back to what was kept
    clock[0] += 60
    p.list(uri=uri, check=True)
    assert p.get(made["id"])["changes"][2]["corrected"] is None
    docs["1"]["title"] = "Mucho después"
    clock[0] += 10 * 86400
    p.list(uri=uri, check=True)
    assert p.get(made["id"])["changes"][2]["corrected"] is None             # a later edit is not a correction


def test_another_proposal_over_it_is_not_the_persons_hand(app):
    p, docs, clock, _sent = app
    uri = "hoard://demo/page/1"
    first = p.open(uri, "x", changes=[{"path": "text", "quote": "La casa olía a pan.", "after": "La casa olía a leña."}])["id"]
    p.decide(first, keep="all")
    clock[0] += 60
    p.decide(p.open(uri, "y", changes=[{"path": "text", "quote": "olía a leña", "after": "olía a humo"}])["id"], keep="all")
    clock[0] += 60
    p.list(uri=uri, check=True)
    assert "humo" in docs["1"]["text"] and p.get(first)["changes"][0]["corrected"] is None


def test_the_reason_of_a_refusal(app):
    p, _docs, _clock, _sent = app
    pid = p.open("hoard://demo/page/1", "x", changes=[{"path": "title", "after": "Dos"}, {"path": "text", "quote": "El tren llegó tarde.", "after": "El tren tardó."}])["id"]
    p.decide(pid, discard=[1], why="  demasiado \n seco ")
    p.decide(pid, discard=[2])
    p.call_tool("proposal_decide", {"proposal": pid, "why": "así no habla nadie", "changes": [2]})
    assert [r["why"] for r in p.db.query("SELECT why FROM decisions ORDER BY id")] == ["demasiado seco", ""]
    assert [c["why"] for c in p.get(pid)["changes"]] == ["", "así no habla nadie"]


def test_each_change_of_one_decision_has_its_own_reason(app, tmp_path):
    from hoard_link.hub.taste import read_cases
    p, _docs, _clock, _sent = app
    pid = p.open("hoard://demo/page/1", "x", changes=[{"path": "title", "after": "Dos"}, {"path": "text", "quote": "El tren llegó tarde.", "after": "El tren tardó."}])["id"]
    p.decide(pid, discard="all", why="no toques esto")
    p.say_why(pid, "así no habla nadie", [2])
    said = lambda: {c["id"][-1]: c["why"] for c in read_cases(p.db.path, "demo", 0)[1]}
    assert said() == {"1": "no toques esto", "2": "así no habla nadie"}
    p.undo(pid, [2])                                              # taken back: the reason goes with it
    p.decide(pid, discard=[2])
    assert p.get(pid)["changes"][1]["why"] == "" and said()["2"] == ""


def test_a_reason_needs_a_decision(app):
    p, _docs, _clock, _sent = app
    with pytest.raises(fp.AppError):
        p.say_why(p.open("hoard://demo/page/1", "z", changes=[{"path": "title", "after": "Q"}])["id"], "nada")


def test_a_store_from_before_still_opens(tmp_path):
    from hoard_link.hub.proposals import read_store
    from hoard_link.hub.taste import read_cases
    from hoard_link.sqlkit import Database
    old = Database(tmp_path / "proposals.db", migrations=fp.MIGRATIONS[:1], journal_mode="DELETE")
    old.insert("proposals", {"id": "P", "uri": "hoard://demo/page/1", "status": "closed", "created_ts": 5, "updated_ts": 5})
    old.insert("changes", {"id": "P-1", "proposal_id": "P", "n": 1, "uri": "hoard://demo/page/1", "op": "set", "path": "title", "before": '"Uno"', "after": '"¡Uno!"',
                           "status": "discarded", "decided_ts": 5, "decided_by": "person", "created_ts": 5})
    old.insert("decisions", {"proposal_id": "P", "ts": 5, "by": "person", "discarded": '["P-1"]'})
    old.close()
    assert read_store(tmp_path / "proposals.db")[0]["id"] == "P" and read_cases(tmp_path / "proposals.db", "demo", 0)[1][0]["against"].count("exclam+") == 1
    p = fp.Proposals(tmp_path, app="demo", emit=lambda t, d: None)
    p.kind("page", load=lambda _c, i: {"title": "Uno"}, apply=lambda _c, ref, v: None)
    assert p.get("P")["changes"][0]["corrected"] is None
    p.close()


SCRIPT = r"""
import assert from "node:assert/strict";
import { createProposals } from "%(dir)s/fam-proposals.js";
import { configure } from "%(dir)s/../hoard-link.js";
const [dir, hub, TEXT] = process.argv.slice(2);
configure({ app: "demo", dataDir: dir, hub, enabled: true });
const docs = { 1: { title: "Uno", text: TEXT } }; let now = 1000; const sent = [];
const p = createProposals({ app: "demo", dataDir: dir, clock: () => now, emit: (t) => sent.push(t) });
p.kind("page", { load: (id) => docs[id] ?? null, apply: (ref, v) => { docs[ref.id][ref.path] = v; } });
const uri = "hoard://demo/page/1";
const made = await p.callTool("proposal_open", { uri, request: "Mejora" }, { agent: "a" });
assert.match(made.preferences, /^- No añadas/);
const added = await p.callTool("proposal_add", { proposal: made.id, changes: [{ path: "text", quote: "La casa olía a pan.", after: "La casa olía claramente a pan viejo." },
  { path: "text", quote: "El tren llegó tarde.", after: "El tren llegó con retraso." }, { path: "title", after: "Dos" }] });
assert.deepEqual(added.reconsider, ["Cambios [1]: adverbios"]); assert.equal(added.preferences, undefined);
await p.decide(made.id, { keep: "all" });
docs[1].text = docs[1].text.replace("La casa olía claramente a pan viejo.", "La casa olía a pan viejo."); docs[1].title = "Tres";
now += 60; await p.list({ uri, check: true });
assert.deepEqual((await p.get(made.id)).changes.map((c) => c.corrected), ["La casa olía a pan viejo.", null, "Tres"]);
const two = await p.open(uri, "y", { changes: [{ path: "title", after: "Cuatro" }] });
await p.decide(two.id, { discard: [1], why: " demasiado \n seco " });
await p.callTool("proposal_decide", { proposal: two.id, why: "así no" });
assert.deepEqual(p.db.all("SELECT why FROM decisions ORDER BY id").map((r) => r.why), ["", "así no"]);
const three = await p.open(uri, "z", { changes: [{ path: "title", after: "Cinco" }, { path: "text", quote: "La casa olía a pan viejo.", after: "La casa apestaba." }] });
await p.decide(three.id, { discard: "all" }); await p.sayWhy(three.id, "muy fuerte", [2]);
assert.deepEqual((await p.get(three.id)).changes.map((c) => c.why), ["", "muy fuerte"]);
await p.undo(three.id, [2]); assert.equal((await p.get(three.id)).changes[1].why, "");
p.close(); console.log("ok");
"""


def test_the_same_in_node(hub, tmp_path):
    script = tmp_path / "t.mjs"
    script.write_text(SCRIPT % {"dir": JS_DIR.as_uri()}, encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    (data / "mcp-token").write_text("t", encoding="utf-8")
    done = subprocess.run([node(), str(script), str(data), hub, TEXT], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0 and done.stdout.strip().endswith("ok"), done.stderr
    from hoard_link.hub.taste import read_cases
    rows = {c["id"].rsplit("-", 1)[1] + c["verdict"]: c for c in read_cases(data / "proposals.db", "demo", 0)[1]}
    assert json.loads(rows["1corrected"]["against"]) == ["mente+"] or "mente+" in rows["1corrected"]["against"]
    said = [(c["id"].rsplit("-", 1)[1], c["why"]) for c in read_cases(data / "proposals.db", "demo", 0)[1] if c["verdict"] == "discarded"]
    assert ("1", "así no") in said and ("1", "") in said
