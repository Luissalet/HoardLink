import assert from "node:assert/strict";
import { test } from "node:test";
import { call, configure, emit, TRACE_HEADER, withTrace } from "../../js/hoard-link.js";
import { callTool } from "../../js/hoard-commons/fam-services.js";

const traceId = "a".repeat(32);
const parentId = "b".repeat(32);
const incoming = `${traceId}/${parentId}`;
const rootPattern = /^(?!0{32}\/)[a-f0-9]{32}\/0{32}$/;
const local = "http://127.0.0.1:9";

function capture(t, answer = () => Response.json({ ok: true, result: { synthetic: true } })) {
  const previous = globalThis.fetch;
  const env = process.env.HOARD_TRACE;
  const requests = [];
  configure({ app: "trace-test", hub: local, tokenFile: "E:/nonexistent/trace-test-token", enabled: true });
  process.env.HOARD_TRACE = "1";
  globalThis.fetch = async (url, options) => {
    requests.push({ url: String(url), ...options });
    return answer(requests.length);
  };
  t.after(() => {
    globalThis.fetch = previous;
    if (env === undefined) delete process.env.HOARD_TRACE;
    else process.env.HOARD_TRACE = env;
    configure({ hub: local });
  });
  return requests;
}

test("the normal client starts a distinct local root with the existing payload and response", async (t) => {
  const requests = capture(t);
  const result = await call("target", "test_tool", { sample: 1 }, { timeoutMs: 4500 });
  await call("target", "test_tool");
  assert.equal(requests[0].url, local + "/api/apps/target/call");
  assert.deepEqual(JSON.parse(requests[0].body), { tool: "test_tool", arguments: { sample: 1 }, timeout_s: 4.5 });
  assert.deepEqual(result, { ok: true, status: 200, result: { synthetic: true } });
  assert.match(requests[0].headers[TRACE_HEADER], rootPattern);
  assert.match(requests[1].headers[TRACE_HEADER], rootPattern);
  assert.notEqual(requests[0].headers[TRACE_HEADER], requests[1].headers[TRACE_HEADER]);
});

test("parallel async scopes and shared services propagate only their own parent", async (t) => {
  const requests = capture(t);
  const second = `${"e".repeat(32)}/${"f".repeat(32)}`;
  await Promise.all([
    withTrace(incoming, async () => {
      await new Promise((resolve) => setImmediate(resolve));
      assert.equal((await callTool("target", "first")).ok, true);
    }),
    withTrace(second, () => call("target", "second")),
  ]);
  await call("target", "outside");
  const headersByTool = Object.fromEntries(requests.map((request) => [JSON.parse(request.body).tool, request.headers[TRACE_HEADER]]));
  assert.equal(headersByTool.first, incoming);
  assert.equal(headersByTool.second, second);
  assert.match(headersByTool.outside, rootPattern);
});

test("ignores invalid inbound headers and suppresses tracing when explicitly disabled", async (t) => {
  const requests = capture(t);
  for (const invalid of [incoming.toUpperCase(), incoming + "\n", `${"0".repeat(32)}/${parentId}`, "plain-text"]) {
    await withTrace(invalid, () => call("target", "test_tool"));
  }
  assert(requests.every((request) => rootPattern.test(request.headers[TRACE_HEADER])));
  process.env.HOARD_TRACE = "off";
  await withTrace(incoming, () => call("target", "test_tool"));
  assert.equal(requests.at(-1).headers[TRACE_HEADER], undefined);
});

test("sends the header only to loopback and only for tool calls", async (t) => {
  const requests = capture(t);
  for (const hub of ["http://localhost:9", "http://[::1]:9", "http://127.2.0.1:9"]) {
    configure({ app: "trace-test", hub, tokenFile: "E:/nonexistent/trace-test-token" });
    await withTrace(incoming, () => call("target", "test_tool"));
    assert.equal(requests.at(-1).headers[TRACE_HEADER], incoming);
  }
  for (const hub of ["https://127.example.invalid", "http://192.0.2.1:9", "http://u:p@localhost:9"]) {
    configure({ app: "trace-test", hub, tokenFile: "E:/nonexistent/trace-test-token" });
    await withTrace(incoming, () => call("target", "test_tool"));
    assert.equal(requests.at(-1).headers[TRACE_HEADER], undefined);
  }
  configure({ app: "trace-test", hub: local, tokenFile: "E:/nonexistent/trace-test-token" });
  await withTrace(incoming, () => emit("test.event", {}, { block: true }));
  assert.equal(requests.at(-1).url, local + "/api/events");
  assert.equal(requests.at(-1).headers[TRACE_HEADER], undefined);
});

for (const status of [302, 307]) {
  test(`a ${status} redirect keeps the call behavior and drops trace metadata from the next hop`, async (t) => {
    const destination = "http://outside.example.invalid/delegate";
    const requests = capture(t, (count) => count === 1 ? Response.redirect(destination, status) : Response.json({ ok: true }));
    assert.equal((await withTrace(incoming, () => call("target", "test_tool", { sample: 1 }))).ok, true);
    assert.equal(requests[0].headers[TRACE_HEADER], incoming);
    assert.equal(requests[0].redirect, "manual");
    assert.equal(requests[1].url, destination);
    assert.equal(requests[1].headers[TRACE_HEADER], undefined);
    assert.equal(requests[1].method, status === 302 ? "GET" : "POST");
    assert.equal(requests[1].body, status === 302 ? undefined : requests[0].body);
  });
}

test("a redirect to a non-HTTP scheme returns the standard call failure", async (t) => {
  const requests = capture(t, () => Response.redirect("data:application/json,{}", 302));
  const result = await withTrace(incoming, () => call("target", "test_tool"));
  assert.equal(result.ok, false);
  assert.equal(result.status, null);
  assert.equal(requests.length, 1);
});
