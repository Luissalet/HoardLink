import assert from "node:assert/strict";
import { once } from "node:events";
import fs from "node:fs";
import { createServer } from "node:http";
import os from "node:os";
import path from "node:path";
import { Writable } from "node:stream";
import test from "node:test";
import { buildCopilot, launcherJs } from "../../js/hoard-commons/copilot.js";
const CAPABILITIES = "/api/hoard-copilot/capabilities";
const PANEL = "/api/hoard-copilot/panel.js";
const UNAVAILABLE = {
  error: "Faustus copilot is unavailable on the configured endpoints",
  code: "copilot_unavailable",
};

function barrier() {
  let release;
  const wait = new Promise(resolve => { release = resolve; });
  return { wait, release };
}

async function fixture(t, origin = "http://127.0.0.2:57001") {
  let placements = 0;
  let mode = (resource) => resource === CAPABILITIES
    ? Response.json({ contract_version: "qa/v1" })
    : new Response("export const panel = true;");
  const probes = [];
  const hub = createServer((req, res) => {
    assert.equal(req.url, "/api/placement");
    placements += 1;
    res.end("{}");
  });
  hub.listen(0, "127.0.0.1");
  await once(hub, "listening");
  t.after(() => {
    hub.closeAllConnections();
    return new Promise(resolve => hub.close(resolve));
  });
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "copilot-info-"));
  t.after(() => {
    fs.unlinkSync(path.join(dir, "copilot-space-id"));
    fs.rmdirSync(dir);
  });

  const { handlers, info } = buildCopilot({
    appId: "qa",
    appName: "QA",
    dataDir: dir,
    faustusUrls: [origin],
    token: "",
    env: { HOARD_HUB_URL: "http://127.0.0.1:" + hub.address().port },
    fetch: async (target) => {
      const resource = new URL(target).pathname;
      probes.push(resource);
      return mode(resource);
    },
  });
  async function call(handler = "info", query = {}) {
    let status = 200;
    let body;
    const chunks = [];
    const res = new Writable({ write(chunk, encoding, cb) { chunks.push(chunk); cb(); } });
    res.status = (code) => { status = code; return res; };
    res.json = (value) => { body = value; res.end(); };
    res.setHeader = () => {};
    const finished = once(res, "finish");
    await handlers[handler]({ query, url: "/api/copilot/info?" + new URLSearchParams(query) }, res);
    await finished;
    return { status, body: body ?? Buffer.concat(chunks).toString() };
  }
  function publication(response, destination) {
    assert.equal(response.status, 200);
    assert.deepEqual(response.body, {
      app_id: "qa",
      app_name: "QA",
      data_space_id: info.data_space_id,
      panel_url: "/api/copilot/panel.js",
      server: "/",
      tool_server_id: "qa",
      settings_url: destination === "unknown" ? "/api/copilot/settings" : origin + "/studio/settings",
      destination,
    });
  }
  return { call, publication, probes, placements: () => placements, respond: (handler) => { mode = handler; } };
}

test("plain and false checks neither discover placement nor probe in a cold relay", async t => {
  const f = await fixture(t);
  for (const query of [{}, { recheck: "0" }, { recheck: "false" }]) {
    const response = await f.call("info", query);
    assert.deepEqual(f.probes, []);
    assert.equal(f.placements(), 0);
    f.publication(response, "unknown");
  }
});

test("plain info retains the last publication after the probe cache expires", async t => {
  const f = await fixture(t);
  assert.equal((await f.call("panel")).status, 200);
  const later = Date.now() + 21_000;
  t.mock.method(Date, "now", () => later);
  const response = await f.call();
  assert.deepEqual(f.probes, [CAPABILITIES, PANEL]);
  f.publication(response, "pc");
});

for (const [origin, destination] of [
  ["http://127.0.0.2:57001", "pc"],
  ["http://localhost:57001", "pc"],
  ["http://localhost.:57001", "pc"],
  ["http://[::1]:57001", "pc"],
  ["http://qa.invalid:57001", "remote"],
  ["http://127.example.test:57001", "remote"],
]) {
  test("forced check probes again and classifies " + origin, async t => {
    const f = await fixture(t, origin);
    assert.equal((await f.call("panel")).status, 200);
    const recheck = await f.call("info", { recheck: "1" });
    assert.deepEqual(f.probes, [CAPABILITIES, PANEL, CAPABILITIES]);
    f.publication(recheck, destination);
    f.publication(await f.call(), destination);
  });
}

test("failed recheck preserves the current 503 and clears its own publication", async t => {
  const f = await fixture(t);
  assert.equal((await f.call("panel")).status, 200);
  f.respond(() => new Response(null, { status: 503 }));
  assert.deepEqual(await f.call("info", { recheck: "1" }), { status: 503, body: UNAVAILABLE });
  f.publication(await f.call(), "unknown");
  assert.deepEqual(f.probes, [CAPABILITIES, PANEL, CAPABILITIES]);
});

test("relay connection failure clears its own publication", async t => {
  const f = await fixture(t);
  assert.equal((await f.call("panel")).status, 200);
  f.respond(() => { throw new Error("synthetic transport failure"); });
  assert.equal((await f.call("panel")).status, 503);
  const response = await f.call();
  assert.deepEqual(f.probes, [CAPABILITIES, PANEL, PANEL]);
  f.publication(response, "unknown");
});

for (const old of [
  { handler: "info", resource: CAPABILITIES, query: { recheck: "1" } },
  { handler: "panel", resource: PANEL },
]) {
  test("an old " + old.handler + " failure preserves a newer publication of the same URL", { timeout: 5000 }, async t => {
    const f = await fixture(t);
    assert.equal((await f.call("panel")).status, 200);
    const entered = barrier();
    const released = barrier();
    let pending = true;
    f.respond(async resource => {
      if (pending && resource === old.resource) {
        pending = false;
        entered.release();
        await released.wait;
        throw new Error("synthetic delayed failure");
      }
      return Response.json({ contract_version: "qa/v1" });
    });
    const slow = f.call(old.handler, old.query);
    try {
      const reached = await Promise.race([entered.wait.then(() => true), slow.then(() => false)]);
      assert.equal(reached, true);
      f.publication(await f.call(), "pc");
      f.publication(await f.call("info", { recheck: "1" }), "pc");
    } finally {
      released.release();
      await slow;
    }
    assert.equal((await slow).status, 503);
    f.publication(await f.call(), "pc");
  });
}

test("the launcher explicitly rechecks without browser caching", () => {
  const line = launcherJs().split("\n").find(text => text.includes("fetch('/api/copilot/info"));
  assert.match(line, /copilot\/info\?recheck=1/);
  assert.match(line, /cache: 'no-store'/);
});
