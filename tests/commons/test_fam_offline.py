"""Working without a connection, the app's side: hoard_link/fam_offline.py and its Node twin."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi import FastAPI, Request                                              # noqa: E402
from fastapi.responses import JSONResponse                                        # noqa: E402
from fastapi.testclient import TestClient                                         # noqa: E402

from hoard_link import fam_offline                                               # noqa: E402

from .jsrun import node                                                          # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
COMMONS = ROOT / "js" / "hoard-commons"
SAID = {"name": "Demo's Hoard", "reads": [r"/api/list(/[^/]+)?"], "sends": [r"/api/notes"], "share": {"to": "/api/capture", "then": "/?shared=1"}}


def _app(tmp_path):
    app, done = FastAPI(), []

    @app.get("/{rest:path}")
    def anything(rest: str):
        return {"page": rest}

    @app.post("/api/notes")
    async def notes(request: Request):
        done.append(await request.json())
        return JSONResponse({"ok": True, "n": len(done)}, 201)

    @app.post("/api/refuse")
    async def refuse():
        done.append("refused")
        return JSONResponse({"error": "no"}, 422)

    fam_offline.install_fastapi(app, short_name="Demo", data_dir=tmp_path, **SAID)
    return TestClient(app), done


def test_a_request_sent_again_gets_the_first_answer_and_is_not_done_twice(tmp_path):
    client, done = _app(tmp_path)
    once = {"X-Hoard-Once": "0f6b2a3c-1111-4222-8333-444455556666"}
    first = client.post("/api/notes", json={"text": "uno"}, headers=once)
    again = client.post("/api/notes", json={"text": "uno"}, headers=once)
    assert (first.status_code, first.json()) == (again.status_code, again.json()) == (201, {"ok": True, "n": 1})
    assert "x-hoard-again" not in first.headers and again.headers["x-hoard-again"] == "1" and done == [{"text": "uno"}]
    restarted, more = _app(tmp_path)                                               # the answer outlives the app
    assert restarted.post("/api/notes", json={"text": "uno"}, headers=once).json() == {"ok": True, "n": 1} and more == []
    for headers in ({}, {"X-Hoard-Once": "short"}):                                # without an id, or with a bad one, as always
        client.post("/api/notes", json={"text": "dos"}, headers=headers)
    assert len(done) == 3


def test_a_refusal_is_not_remembered_so_it_can_be_tried_again(tmp_path):
    client, done = _app(tmp_path)
    for _ in range(2):
        assert client.post("/api/refuse", headers={"X-Hoard-Once": "a" * 20}).status_code == 422
    assert done == ["refused", "refused"]


def test_the_first_one_still_running_is_said(tmp_path):
    once = fam_offline.Once(tmp_path / "x.jsonl")
    assert once.begin("k" * 10) is None and once.begin("k" * 10) == "busy"
    once.finish("k" * 10)                                                          # it broke: it may be tried again
    assert once.begin("k" * 10) is None
    once.finish("k" * 10, 200, "application/json", b'{"ok": true}')
    (tmp_path / "x.jsonl").open("a", encoding="utf-8").write('["cut sh')           # a power loss in the middle of a line
    assert fam_offline.Once(tmp_path / "x.jsonl").begin("k" * 10) == (200, "application/json", b'{"ok": true}')


def test_the_kept_answers_do_not_grow_for_ever(tmp_path):
    once = fam_offline.Once(tmp_path / "x.jsonl", keep=10)
    for i in range(60):
        once.begin(f"key-{i:05}")
        once.finish(f"key-{i:05}", 200, "application/json", b"{}")
    lines = (tmp_path / "x.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 21 and once.begin("key-00059") == (200, "application/json", b"{}") and once.begin("key-00001") is None


def test_the_app_serves_it_ahead_of_its_catch_all(tmp_path):
    client, _ = _app(tmp_path)
    script, sw, manifest = client.get("/api/family/offline.js"), client.get("/sw.js"), client.get("/manifest.webmanifest").json()
    assert script.text == (ROOT / "hoard_link" / "ui" / "offline.js").read_text(encoding="utf-8")
    assert client.get("/api/family/offline.js", headers={"If-None-Match": script.headers["etag"]}).status_code == 304
    assert sw.headers["service-worker-allowed"] == "/" and "importScripts(\"/api/family/offline.js?v=" in sw.text and "/api/capture" in sw.text
    assert manifest["short_name"] == "Demo" and manifest["share_target"]["action"] == "/share-in"


def test_when_it_was_done_is_never_in_the_future():
    assert fam_offline.did_at({}) is None and fam_offline.did_at({"x-hoard-did-at": "ayer"}) is None
    assert fam_offline.did_at({"X-Hoard-Did-At": "2026-12-21T20:00:00.000Z"}).isoformat() == "2026-12-21T20:00:00+00:00"
    from datetime import datetime, timezone
    assert fam_offline.did_at({"X-Hoard-Did-At": "2999-01-01T00:00:00Z"}) <= datetime.now(timezone.utc)


def test_the_node_twin_says_and_does_the_same(tmp_path):
    exe = node()
    assert (COMMONS / "offline.js").read_bytes() == (ROOT / "hoard_link" / "ui" / "offline.js").read_bytes()
    code = f"""
import * as m from {json.dumps((COMMONS / 'fam-offline.js').resolve().as_uri())};
import {{ PassThrough }} from 'node:stream';
const said = {{ name: "Demo's Hoard", reads: [{json.dumps(SAID['reads'][0])}], sends: [/^\\/api\\/notes$/], share: {json.dumps(SAID['share'])} }};
const run = async (once, status, id = 'a'.repeat(20)) => {{
  const headers = {{}}, out = [];
  const res = Object.assign(new PassThrough(), {{ statusCode: status, getHeader: (n) => headers[n.toLowerCase()], writeHead(s, h) {{ res.statusCode = s; for (const k in h) headers[k.toLowerCase()] = h[k]; }} }});
  res.on('data', (d) => out.push(d));
  let done = 0;
  once.middleware()({{ method: 'POST', url: '/api/notes?x=1', headers: {{ 'x-hoard-once': id }}, resume() {{}} }}, res, () => {{ done = 1; headers['content-type'] = 'application/json'; res.end(JSON.stringify({{ n: ++count }})); }});
  await new Promise((r) => res.on('end', r));
  return [done, res.statusCode, Buffer.concat(out).toString(), headers['x-hoard-again'] || ''];
}};
let count = 0;
const file = process.argv[2], once = new m.Once(file);
const rows = [await run(once, 200), await run(once, 200), await run(new m.Once(file), 200), await run(once, 422, 'b'.repeat(20)), await run(once, 422, 'b'.repeat(20))];
console.log(JSON.stringify({{ worker: m.worker({{ ...said, prefix: 'demo', mark: '7' }}), manifest: m.manifest({{ ...said, shortName: 'Demo' }}), rows,
  ids: ['short', 'a b c d e f g', 'ok-ok-ok-1'].map(m.validId), at: m.didAt({{ headers: {{ 'x-hoard-did-at': '2026-12-21T20:00:00.000Z' }} }}) }}));
"""
    script = tmp_path / "twin.mjs"
    script.write_text(code, encoding="utf-8")
    ran = subprocess.run([exe, str(script), str(tmp_path / "once.jsonl")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert ran.returncode == 0, ran.stderr
    got = json.loads(ran.stdout)
    assert got["worker"] == fam_offline.worker(prefix="demo", mark="7", **SAID)
    assert got["manifest"] == fam_offline.manifest(name=SAID["name"], short_name="Demo", share=SAID["share"])
    assert got["rows"] == [[1, 200, '{"n":1}', ""], [0, 200, '{"n":1}', "1"], [0, 200, '{"n":1}', "1"], [1, 422, '{"n":2}', ""], [1, 422, '{"n":3}', ""]]
    assert got["ids"] == ["", "", "ok-ok-ok-1"] and got["at"] == "2026-12-21T20:00:00.000Z"
