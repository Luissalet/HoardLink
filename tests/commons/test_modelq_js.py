"""The Node side of the model's queue says and does the same as the Python one."""
import json
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


@pytest.fixture
def node(tmp_path):
    asked = []

    class Hub(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked.append((self.path, body, {k.lower(): v for k, v in self.headers.items()}))
            if not body.get("stream"):
                raw = json.dumps({"ok": True, "text": "hola", "model": "m"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                return self.wfile.write(raw)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                for _ in range(12):
                    self.wfile.write(('data: {"type":"status","state":"waiting","ticket":"q_1","place":2,"eta_s":9,"es":"Segundo, 9 s","en":"Second, 9 s"}\n\n').encode())
                    self.wfile.flush()
                    time.sleep(0.1)
                self.wfile.write(b'data: {"type":"text","delta":"hola"}\n\ndata: {"type":"finish","ok":true,"text":"hola","model":"m"}\n\n')
            except OSError:
                asked.append(("gone", {}, {}))

    server = ThreadingHTTPServer(("127.0.0.1", 0), Hub)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    shutil.copytree(ROOT / "js" / "hoard-commons", tmp_path / "server" / "hoard-commons")
    shutil.copy2(ROOT / "js" / "hoard-link.js", tmp_path / "server" / "hoard-link.js")
    (tmp_path / "package.json").write_text('{"type":"module"}')
    home = tmp_path / "home"
    home.mkdir()

    def run(script, known=True):
        if known:
            (home / "model-queue.json").write_text('{"base": "http://127.0.0.1:1/v1", "model": "m"}')
        (tmp_path / "t.mjs").write_text('import { configure, chat, call, streamChat, modelQueue } from "./server/hoard-link.js";\n'
                                        'import { task, modelHeaders, nobody, personTurn, installModelq, nameOf } from "./server/hoard-commons/fam-modelq.js";\n'
                                        f'configure({{ app: "gamerhoard", hub: "http://127.0.0.1:{server.server_address[1]}" }});\n' + script.replace("PORT", str(server.server_address[1])))
        done = subprocess.run(["node", "t.mjs"], cwd=tmp_path, capture_output=True, text=True, timeout=40, env={**{k: v for k, v in os.environ.items() if not k.startswith("HOARD")}, "HOARD_HOME": str(home), "HOME": str(home)})
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout), asked

    yield run
    server.shutdown()
    server.server_close()


def test_the_words_are_the_ones_of_the_python_side(node):
    from hoard_link import modelq

    out, _ = node("""
      const t = modelQueue.newTurn("page", "writer"); const old = "page.writer.1000000000.abcdef12"; const out = {};
      out.turn = t; out.nothing = [modelQueue.need(), modelQueue.passing()];
      await task({ turn: t }, async () => { out.person = [modelQueue.need(), modelQueue.passing()]; await task({ task: "beta", need: "night", work: "p_1" }, async () => { out.night = [modelQueue.need(), modelQueue.passing(), modelHeaders({ due: 5 })]; }); await nobody(async () => { out.nobody = modelQueue.need(); }); });
      await task({ turn: old }, async () => { out.old = modelQueue.need(); }); await task({ need: "person" }, async () => { out.said = modelQueue.need(); });
      out.names = ["/api/chapters/3/summary", "/api/agent/book_list", "/"].map(nameOf); console.log(JSON.stringify(out));""")
    turn = out["turn"]
    assert modelq.turn_age(turn) < 30
    assert out["nothing"] == ["back", {}] and out["person"] == ["person", {"X-Hoard-Turn": turn, "X-Hoard-Class": "person"}]
    assert out["night"][:2] == ["night", {"X-Hoard-Class": "night", "X-Hoard-Work": "p_1"}]
    assert out["night"][2] == {"X-Hoard-App": "gamerhoard", "X-Hoard-For": "beta", "X-Hoard-Class": "night", "X-Hoard-Turn": turn, "X-Hoard-Due": "5", "X-Hoard-Work": "p_1"}
    assert (out["nobody"], out["old"], out["said"]) == ("back", "sight", "sight")
    assert out["names"] == [modelq.name_of(p) for p in ("/api/chapters/3/summary", "/api/agent/book_list", "/")] == ["chapters-summary", "book-list", ""]


def test_what_it_waits_is_not_time_of_the_call(node):
    out, asked = node("""
      const told = []; const ask = { messages: [{ role: "user", content: "hola" }], timeoutMs: 300, graceMs: 100 };
      const back = await chat({ ...ask, task: "resumen", onWait: (p) => told.push(p.es) }); const seen = modelQueue.waits();
      const person = await personTurn("voice", () => chat(ask)); await call("argus", "monitors_list"); await personTurn("page", () => call("argus", "monitors_list"));
      console.log(JSON.stringify({ back, told: told.length, first: told[0], seen, person }));""")
    assert out["back"]["ok"] and out["back"]["text"] == "hola" and out["told"] == 12 and out["first"] == "Segundo, 9 s" and out["seen"] == []
    assert asked[0][1]["stream"] and asked[0][1]["task"] == "resumen"
    assert out["person"]["ok"] and "stream" not in asked[1][1] and asked[1][1]["need"] == "person" and asked[1][1]["turn"].startswith("voice.gamerhoard.")
    assert "x-hoard-turn" not in asked[2][2] and asked[3][2]["x-hoard-class"] == "person"


def test_what_an_app_asks_with_fetch_goes_with_who_waits(node):
    out, asked = node("""
      const base = "http://127.0.0.1:" + new URL(modelQueue.hubUrl).port; modelQueue.known = () => base + "/v1";
      installModelq({ use() {}, _router: { stack: [] } }); installModelq({ use() {} });
      await task({ task: "cover-letter", need: "back" }, () => fetch(base + "/v1/chat/completions", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }));
      console.log("{}");""".replace("new URL(modelQueue.hubUrl).port", "PORT"))
    said = asked[0][2]
    assert (said["x-hoard-app"], said["x-hoard-for"], said["x-hoard-class"], said["content-type"]) == ("gamerhoard", "cover-letter", "back", "application/json")


def test_without_a_queue_nothing_changes(node):
    _, asked = node('await chat({ messages: [{ role: "user", content: "hola" }] }); console.log("{}");', known=False)
    assert asked[0][1] == {"capability": "llm", "messages": [{"role": "user", "content": "hola"}], "timeout_s": 300}


def test_an_express_app_knows_who_waits_and_stops_a_call(node):
    out, asked = node("""
      const stack = [{ name: "query" }, { name: "expressInit" }, { name: "app" }]; const app = { _router: { stack }, use: (fn) => stack.push({ name: fn.name, fn }) }; installModelq(app); installModelq(app);
      const at = stack.map((l) => l.name); const mid = stack[2].fn; const turn = modelQueue.newTurn("page", "x");
      const get = (method, url, headers = {}, body) => new Promise((ok) => { const res = { setHeader() {}, end(text) { ok([res.statusCode, JSON.parse(text)]); } }; mid({ method, url, headers, body }, res, () => ok(modelQueue.said())); });
      const seen = await get("POST", "/api/games/7/blurb?x=1", { "x-hoard-turn": turn }); const page = await get("GET", "/api/games", { "sec-fetch-mode": "cors", "sec-fetch-dest": "empty" });
      const running = chat({ messages: [], task: "blurb" }); await new Promise((r) => setTimeout(r, 400));
      const waits = await get("GET", "/api/family/model/waits"); const no = await get("POST", "/api/family/model/cancel", {}, { ticket: "q_9" }); const yes = await get("POST", "/api/family/model/cancel", {}, { ticket: "q_1" });
      console.log(JSON.stringify({ at, seen, same: seen.turn === turn, page, waits, no, yes, answer: await running }));""")
    assert out["at"] == ["query", "expressInit", "hoardModelq", "app"] and out["same"] and out["seen"]["task"] == "games-blurb" and out["page"]["need"] == "sight"
    row = out["waits"][1]["waits"][0]
    assert (row["ticket"], row["task"], row["place"], row["class"], row["es"]) == ("q_1", "blurb", 2, "back", "Segundo, 9 s") and "stop" not in row
    assert out["no"][0] == 404 and out["yes"] == [200, {"ok": True}] and not out["answer"]["ok"]
    end = time.time() + 3
    while time.time() < end and asked[-1][0] != "gone":
        time.sleep(0.05)
    assert asked[-1][0] == "gone", "stopping it closes the call, which is what stops the server"
