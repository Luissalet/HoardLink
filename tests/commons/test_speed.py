"""Compression for a phone and lists that paint what is on screen (docs/commons/speed.md)."""

import gzip
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from hoard_link import fast

ROOT = Path(__file__).resolve().parents[2]
OUTSIDE = {"X-Forwarded-For": "100.64.0.2", "Accept-Encoding": "gzip"}


def client():
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from starlette.responses import PlainTextResponse, Response, StreamingResponse

    app = FastAPI()

    @app.get("/list")
    def rows():
        return [{"n": n, "title": "Factura de la luz"} for n in range(500)]

    @app.get("/small")
    def small():
        return {"ok": True}

    @app.get("/stream")
    def stream():
        return StreamingResponse(iter(["data: 1\n\n"] * 900), media_type="text/event-stream")

    @app.get("/pieces")
    def pieces():
        return StreamingResponse((f"line {n}\n" for n in range(3000)), media_type="text/plain")

    @app.get("/image")
    def image():
        return Response(b"x" * 9000, media_type="image/webp")

    @app.get("/file")
    def file():
        return PlainTextResponse("a" * 9000, headers={"ETag": '"one"'})

    assert fast.install(app) and not fast.install(app)
    return TestClient(app, client=("127.0.0.1", 5000))


def test_only_text_for_another_machine_is_compressed():
    c = client()
    got = c.get("/list", headers=OUTSIDE)
    assert got.headers["content-encoding"] == "gzip" and len(got.json()) == 500 and int(got.headers["content-length"]) < 6000
    assert c.get("/pieces", headers=OUTSIDE).text.endswith("line 2999\n")
    assert c.get("/file", headers=OUTSIDE).headers["etag"] == '"one"'
    assert "content-encoding" not in c.get("/list", headers={"Accept-Encoding": "gzip"}).headers       # this machine
    for path, extra in (("/small", {}), ("/stream", {}), ("/image", {}), ("/file", {"Range": "bytes=0-10"}), ("/list", {"Accept-Encoding": "identity"})):
        assert "content-encoding" not in c.get(path, headers={**OUTSIDE, **extra}).headers, path


def test_an_app_inside_another_comes_plain_and_is_compressed_once_outside():
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse
    from fastapi.testclient import TestClient

    inside = FastAPI()

    @inside.get("/")
    def page():
        return HTMLResponse("<html><head></head><body>" + "text " * 900 + "</body></html>")

    async def shell(scope, receive, send):                       # completes the page of the one inside, as the apps with parts do
        kept = []

        async def forward(message):
            if message["type"] == "http.response.start":
                kept.append({**message, "headers": [(k, v) for k, v in message["headers"] if k != b"content-length"]})
            else:
                kept.append(message["body"])
                if not message.get("more_body"):
                    await send(kept[0])
                    await send({"type": "http.response.body", "body": b"".join(kept[1:]).replace(b"<body>", b"<body><nav>Bar</nav>")})

        await inside(dict(scope, path="/", root_path=""), receive, forward)

    fast.install(inside)
    outside = FastAPI()
    outside.mount("/part", shell)
    plain = TestClient(outside).get("/part/", headers=OUTSIDE)
    assert "content-encoding" not in plain.headers and "<nav>Bar</nav>" in plain.text      # the one outside does not compress: readable all the same
    outside = FastAPI()
    outside.mount("/part", shell)
    assert fast.install(outside)
    got = TestClient(outside).get("/part/", headers=OUTSIDE)
    assert got.headers["content-encoding"] == "gzip" and got.text == plain.text
    pure = TestClient(fast.Shrink(shell)).get("/", headers=OUTSIDE)                         # not a Starlette app
    assert pure.headers["content-encoding"] == "gzip" and pure.text == plain.text


def node(code):
    if not shutil.which("node"):
        pytest.skip("needs Node")
    done = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


def test_the_node_twin_compresses_the_same():
    out = node("""
      import http from "node:http"; import zlib from "node:zlib"; import { shrink } from "./js/hoard-commons/shrink.js";
      const big = JSON.stringify(Array.from({ length: 500 }, (_, n) => ({ n, title: "Factura de la luz" })));
      const server = http.createServer((req, res) => shrink(req, res, () => {
        if (req.url === "/pieces") { res.setHeader("Content-Type", "text/plain"); for (let n = 0; n < 3000; n += 1) res.write(`line ${n}\\n`); return res.end(); }
        if (req.url === "/head") { res.writeHead(200, { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(big), ETag: '"one"' }); return res.end(big); }
        if (req.url === "/image") { res.setHeader("Content-Type", "image/webp"); return res.end(Buffer.alloc(9000)); }
        if (req.url === "/small") { res.setHeader("Content-Type", "application/json"); return res.end("{}"); }
        res.setHeader("Content-Type", "application/json"); return res.end(big); })).listen(0, "127.0.0.1");
      await new Promise((ok) => server.once("listening", ok));
      const ask = (path, headers) => new Promise((ok, no) => http.get({ port: server.address().port, host: "127.0.0.1", path, headers }, (res) => { const all = []; res.on("data", (d) => all.push(d)); res.on("end", () => ok({ enc: res.headers["content-encoding"] || "", etag: res.headers.etag || "", body: Buffer.concat(all) })); }).on("error", no));
      const far = { "x-forwarded-for": "100.64.0.2", "accept-encoding": "gzip" }; const text = (r) => (r.enc ? zlib.gunzipSync(r.body) : r.body).toString();
      const a = await ask("/list", far), b = await ask("/pieces", far), c = await ask("/head", far), d = await ask("/image", far), e = await ask("/small", far), f = await ask("/list", { "accept-encoding": "gzip" });
      console.log(JSON.stringify({ a: [a.enc, a.body.length < 6000, text(a) === big], b: [b.enc, text(b).endsWith("line 2999\\n")], c: [c.enc, c.etag, text(c) === big], d: d.enc, e: e.enc, f: f.enc })); server.close();""")
    assert out == {"a": ["gzip", True, True], "b": ["gzip", True], "c": ["gzip", '"one"', True], "d": "", "e": "", "f": ""}


def test_a_long_list_keeps_only_what_is_on_screen():
    out = node("""
      globalThis.innerHeight = 900; const { Rows, every } = await import("./hoard_link/ui/fast.js");
      let top = 0; const box = { isConnected: true, getBoundingClientRect: () => ({ top, width: 500 }) };
      const list = new Rows({ size: 30, over: 10 }); list.count(100); const whole = [list.a, list.b, list.top, list.bottom];
      const fresh = new Rows({ size: 30, over: 10 }); fresh.count(10000); const first = [fresh.a, fresh.b]; list.count(10000); list.box = box; list.plan();
      top = -150000; const moved = list.plan(), middle = [list.a, list.b, list.top + list.bottom + (list.b - list.a) * 30];
      const still = (() => { top -= 60; return list.plan(); })();
      top = 0; list.plan(); list.count(40); const short = [list.a, list.b];
      let asked = 0; const stop = every(5, () => { asked += 1; return false; }); await new Promise((ok) => setTimeout(ok, 400)); stop(); const then = asked; await new Promise((ok) => setTimeout(ok, 60));
      console.log(JSON.stringify({ whole, first, moved, middle, still, short, slower: asked === then && asked > 5 && asked < 25 }));""")
    assert out["whole"] == [0, 100, 0, 0] and out["first"] == [0, 40]
    assert out["moved"] and out["middle"] == [4990, 5040, 300000] and out["still"] is False
    assert out["short"] == [0, 40] and out["slower"]
