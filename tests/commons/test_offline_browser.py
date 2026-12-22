"""Working without a connection in a real browser: ui/offline.js and its service worker, against an app whose line is cut."""
from __future__ import annotations

import hashlib
import json
import threading
import time

import pytest

pytest.importorskip("fastapi")
uvicorn = pytest.importorskip("uvicorn")
playwright = pytest.importorskip("playwright.sync_api")
from fastapi import FastAPI, Request                                              # noqa: E402
from fastapi.responses import HTMLResponse, JSONResponse, Response                # noqa: E402

from hoard_link import fam_offline                                               # noqa: E402

from .line import Line                                                           # noqa: E402

SOUND = b"".join(hashlib.sha256(str(i).encode()).digest() for i in range(5 * 1024 * 32))          # 5 MB that say where they are


@pytest.fixture
def app(tmp_path):
    api, seen = FastAPI(), {"notes": [], "places": {}, "photos": [], "asked": 0, "ranges": []}

    @api.get("/", response_class=HTMLResponse)
    def page():
        return "<!doctype html><title>Demo</title><h1>Demo</h1><script type=module src='/page.js'></script>".replace("'", '"')

    @api.get("/page.js")
    def module():
        return Response("import {word} from './part.js'; import '/api/family/offline.js'; document.body.dataset.word = word;", media_type="text/javascript")

    @api.get("/part.js")
    def part():
        return Response("export const word = 'whole';", media_type="text/javascript")

    @api.get("/api/list")
    def listing():
        seen["asked"] += 1
        return {"ok": True, "n": seen["asked"]}

    @api.get("/api/private")
    def private():
        return {"ok": True}

    @api.post("/api/notes")
    async def note(request: Request):
        body = await request.json()
        seen["notes"].append({"text": body["text"], "did_at": fam_offline.did_at(request.headers), "arrived": time.time()})
        return {"ok": True, "n": len(seen["notes"])}

    @api.post("/api/place/{key}")
    async def place(key: str, request: Request):
        seen["places"].setdefault(key, []).append((await request.json())["at"])
        return {"ok": True}

    @api.post("/api/refuse")
    async def refuse():
        return JSONResponse({"error": "Eso ya no existe"}, status_code=404)

    @api.post("/api/photo")
    async def photo(request: Request):
        seen["photos"].append((request.headers["content-type"], await request.body()))
        return {"ok": True}

    @api.get("/api/sound")
    def sound(request: Request):
        wanted = request.headers.get("range")
        seen["ranges"].append(wanted)
        head = {"Accept-Ranges": "bytes", "ETag": '"one"'}
        if not wanted:
            return Response(SOUND, media_type="audio/wav", headers=head)
        start = int(wanted.split("=")[1].split("-")[0])
        return Response(SOUND[start:], 206, media_type="audio/wav", headers={**head, "Content-Range": f"bytes {start}-{len(SOUND) - 1}/{len(SOUND)}"})

    fam_offline.install_fastapi(api, name="Demo", prefix="demo", reads=[r"/api/list"], sends=[r"/api/(notes|refuse)", r"/api/place/[^/]+"],
                                share={"to": "/api/photo", "then": "/?shared=1"}, data_dir=tmp_path)
    server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", port=0, log_level="error", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(.01)
    line = Line(server.servers[0].sockets[0].getsockname()[1])
    yield f"http://127.0.0.1:{line.port}", seen, line
    server.should_exit = True
    line.sock.close()
    thread.join(5)


@pytest.fixture(scope="module")
def chromium():
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except playwright.Error as exc:
            pytest.skip(f"no Chromium here: {str(exc).splitlines()[0]}")
        yield browser
        browser.close()


@pytest.fixture
def page(chromium, app):
    context = chromium.new_context(accept_downloads=False)
    view = context.new_page()
    view.goto(app[0])
    view.wait_for_function("window.hoardOffline && document.body.dataset.word")
    yield view
    context.close()


def left(view, n):
    """Wait until ``n`` sends are still here."""
    view.wait_for_function("window.hoardOffline")
    ended = view.evaluate("""async (n) => { for (let i = 0; i < 1500; i += 1) { if ((await hoardOffline.waiting()).length === n) return 'done'; await new Promise((r) => setTimeout(r, 20)); }
        return JSON.stringify(await hoardOffline.waiting()); }""", n)
    assert ended == "done"


def controlled(view):
    view.evaluate("hoardOffline.register().then(() => 0)")
    view.wait_for_function("navigator.serviceWorker.controller")


def test_the_page_and_what_was_read_open_without_a_connection(app, page):
    _, seen, line = app
    controlled(page)
    assert page.evaluate("fetch('/api/list').then((r) => r.json())")["n"] == 1
    line.up = False
    page.reload()
    page.wait_for_function("document.body.dataset.word === 'whole'")              # with the modules its script imports
    kept = page.evaluate("fetch('/api/list').then(async (r) => ({kept: Number(r.headers.get('X-Hoard-Kept')), status: r.status, body: await r.json()}))")
    assert kept["status"] == 200 and kept["body"]["n"] == 1 and abs(kept["kept"] / 1000 - time.time()) < 60
    assert page.evaluate("fetch('/api/private').then(() => 'answered', () => 'nothing')") == "nothing"       # nobody said it could be kept
    line.up = True
    assert page.evaluate("fetch('/api/list').then((r) => r.json())")["n"] == 2


def test_a_reading_gives_the_last_good_answer_with_its_date(app, page):
    _, seen, line = app
    ask = "hoardOffline.read('list', () => fetch('/api/private-list-of-the-page').then(() => fetch('/api/list')).then((r) => r.json()))"
    first = page.evaluate(ask)
    assert first["kept"] is False and first["data"]["n"] == 1
    line.up = False
    again = page.evaluate(ask)
    assert again["kept"] is True and again["data"]["n"] == 1 and again["at"] >= first["at"] - 1000
    assert page.evaluate("hoardOffline.read('never', () => fetch('/api/list')).then(() => 'answered', () => 'nothing')") == "nothing"


def test_what_is_sent_waits_in_order_and_the_last_of_a_key_replaces_the_rest(app, page):
    _, seen, line = app
    assert page.evaluate("hoardOffline.send('/api/notes', {body: {text: 'one'}})") == {"ok": True, "status": 200, "data": {"ok": True, "n": 1}}
    line.up = False
    for text in ("two", "three"):
        assert page.evaluate("(text) => hoardOffline.send('/api/notes', {body: {text}, title: text})", text)["queued"] is True
    for at in (10, 20, 812.4):
        page.evaluate("(at) => hoardOffline.send('/api/place/7', {body: {at}, key: 'place:7'})", at)
    page.evaluate("hoardOffline.send('/api/refuse', {body: {}})")
    page.evaluate("hoardOffline.send('/api/notes', {body: {text: 'four'}})")
    assert [w["title"] or w["url"] for w in page.evaluate("hoardOffline.waiting()")] == ["two", "three", "/api/place/7", "/api/refuse", "/api/notes"]
    done = time.time()
    time.sleep(1.1)
    line.up = True
    page.reload()                                                                  # opening the page is enough
    left(page, 1)
    assert [n["text"] for n in seen["notes"]] == ["one", "two", "three", "four"]
    assert seen["places"] == {"7": [812.4]}
    assert seen["notes"][1]["did_at"].timestamp() <= done < seen["notes"][1]["arrived"]
    refused = page.evaluate("hoardOffline.waiting()")[0]
    assert refused["error"] == "Eso ya no existe" and refused["status"] == 404     # said, kept aside, and it held nobody
    assert page.evaluate("(id) => hoardOffline.drop(id)", refused["id"]) is True and page.evaluate("hoardOffline.waiting()") == []


def test_with_the_worker_a_plain_fetch_waits_too(app, page):
    _, seen, line = app
    controlled(page)
    line.up = False
    sent = page.evaluate("fetch('/api/notes', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({text: 'ñu'})}).then(async (r) => [r.status, await r.json()])")
    assert sent[0] == 202 and sent[1]["queued"] is True and seen["notes"] == []
    assert page.evaluate("fetch('/api/private', {method: 'POST'}).then(() => 'answered', () => 'nothing')") == "nothing"
    line.up = True
    page.evaluate("hoardOffline.flush().then((out) => out.ok)")
    assert [n["text"] for n in seen["notes"]] == ["ñu"]


def test_a_form_with_a_file_survives_closing_the_page(app, page):
    url, seen, line = app
    line.up = False
    page.evaluate("""() => { const form = new FormData(); form.append('note', 'la tapa'); form.append('files', new File([new Uint8Array(300000).fill(7)], 'tapa ñ.jpg', {type: 'image/jpeg'}));
        return hoardOffline.send('/api/photo', {body: form}); }""")
    line.up = True
    page.close()
    view = page.context.new_page()
    view.goto(url)
    left(view, 0)
    kind, body = seen["photos"][0]
    assert kind.startswith("multipart/form-data") and "tapa ñ.jpg".encode() in body and bytes([7]) * 300000 in body and "la tapa".encode() in body


def test_a_file_goes_on_where_it_was_cut_and_plays_without_a_connection(app, page):
    url, seen, line = app
    controlled(page)
    line.cut_after = 3 * 1024 * 1024
    cut = page.evaluate("hoardOffline.keep('sound', '/api/sound', {revision: 'a', meta: {title: 'Uno'}})")
    assert cut["ok"] is False and cut["reason"] == "network" and 2 * 1024 * 1024 <= cut["have"] < len(SOUND)
    assert page.evaluate("hoardOffline.url('sound')") is None
    line.cut_after = 0
    assert page.evaluate("hoardOffline.keep('sound', '/api/sound', {revision: 'a', meta: {title: 'Uno'}})") == {"ok": True, "bytes": len(SOUND)}
    assert seen["ranges"] == [None, f"bytes={cut['have']}-"]
    line.up = False
    assert page.evaluate("""async () => { const bytes = await (await fetch(await hoardOffline.url('sound'))).arrayBuffer();
        return [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))].map((b) => b.toString(16).padStart(2, '0')).join(''); }""") == hashlib.sha256(SOUND).hexdigest()
    jump = page.evaluate("fetch('/api/sound', {headers: {Range: 'bytes=4000000-4000003'}}).then(async (r) => [r.status, r.headers.get('content-range'), [...new Uint8Array(await r.arrayBuffer())]])")
    assert jump == [206, f"bytes 4000000-4000003/{len(SOUND)}", list(SOUND[4000000:4000004])]
    mine = page.evaluate("hoardOffline.kept()")
    assert [(f["key"], f["whole"], f["bytes"], f["revision"], f["meta"]) for f in mine] == [("sound", True, len(SOUND), "a", {"title": "Uno"})]
    page.evaluate("hoardOffline.release('sound')")
    assert page.evaluate("hoardOffline.kept()") == []


def test_what_the_phone_shares_is_kept_and_sent(app, page):
    url, seen, line = app
    controlled(page)
    page.evaluate("""() => { const form = document.createElement('form'); form.method = 'post'; form.enctype = 'multipart/form-data'; form.action = '/share-in';
        for (const [name, value] of [['title', 'Un sitio'], ['url', 'https://example.org/faro']]) form.append(Object.assign(document.createElement('input'), {name, value}));
        document.body.append(form); form.submit(); }""")
    page.wait_for_url("**/?shared=1")
    left(page, 0)
    assert len(seen["photos"]) == 1 and b"https://example.org/faro" in seen["photos"][0][1]
    listed = json.loads(page.evaluate("fetch('/manifest.webmanifest').then((r) => r.text())"))
    assert listed["share_target"]["action"] == "/share-in" and listed["display"] == "standalone"
