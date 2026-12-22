// The process of one hosted Node app: what host_worker.py does for a Python one. ``host_front.py`` starts the app's normal
// command with ``node --import`` and this file, which changes three things before the app's own code runs:
//
// * the app's vendored ``server/hoard-link.js`` and ``server/hoard-commons/`` resolve to the Hub's (``library: "hub"``);
// * listening on the app's public port gives it a free loopback port instead. The front keeps the public port and passes the
//   traffic on. The app still reads its public port in ``server.address()``, and its own calls to that port reach itself;
// * the front can ask it to finish, the same as Ctrl+C, on Windows too.
//
// If the front goes away, the process looks for its successor for a while (``front.json``) and ends when there is none.
import fs from "node:fs";
import * as modules from "node:module";
import net from "node:net";
import path from "node:path";
import { pathToFileURL } from "node:url";

const ORPHAN_MS = 90_000, GRACE_MS = 4000;
const LOOPBACK = new Set(["127.0.0.1", "localhost", "::1", "0.0.0.0", "::", ""]);
const plain = { listen: net.Server.prototype.listen, address: net.Server.prototype.address, connect: net.Socket.prototype.connect };
const last = (args) => (typeof args.at(-1) === "function" ? args.at(-1) : undefined);

/** The line to the front: JSON lines over a loopback socket that never keeps the process alive. */
class Control {
  constructor(spec) { Object.assign(this, { spec, socket: null, listening: null, stopping: false }); }

  dial(port) {
    return new Promise((resolve, reject) => {
      const socket = new net.Socket();
      let text = "";
      socket.setEncoding("utf8");
      socket.once("error", reject);
      plain.connect.call(socket, { port, host: "127.0.0.1" }, () => {
        socket.off("error", reject);
        socket.on("error", () => {});
        this.socket = socket;
        const { id, run, library, started } = this.spec;
        this.send({ hello: id, run, pid: process.pid, library, started, ...(this.listening ? { listening: this.listening } : {}) });
        resolve();
      });
      socket.on("data", (chunk) => {
        const lines = (text + chunk).split("\n");
        text = lines.pop();
        for (const line of lines) if (line.trim() && JSON.parse(line).stop) this.stop();
      });
      socket.on("close", () => { if (this.socket === socket && !this.stopping) this.findFront(Date.now() + ORPHAN_MS); });
      socket.unref();
    });
  }

  send(message) { this.socket?.write(JSON.stringify(message) + "\n"); }

  /** The front ended (an update, a fault): join the next one, which finds this app loaded. */
  findFront(deadline) {
    this.socket = null;
    if (Date.now() > deadline) return this.stop();
    return setTimeout(async () => {
      try { await this.dial(JSON.parse(fs.readFileSync(this.spec.front_file, "utf8")).port); } catch { this.findFront(deadline); }
    }, 300).unref();
  }

  /** What Ctrl+C does, twice if the first is not enough (open streams), then out. */
  stop() {
    if (this.stopping) return;
    this.stopping = true;
    const ask = () => (process.listenerCount("SIGINT") ? process.emit("SIGINT", "SIGINT", 2) : process.exit(0));
    setTimeout(ask, GRACE_MS);
    setTimeout(() => process.exit(0), 2 * GRACE_MS);
    ask();
  }
}

/** The app listens on ``port``; it gets a free loopback port and the front is told which. */
function installPort(control, port) {
  const asked = new WeakMap();            // server -> the address the app asked for
  let inner = null;                       // the port it really has

  net.Server.prototype.listen = function (...args) {
    const [first, second] = args;
    const options = first && typeof first === "object" ? first : { port: first, host: typeof second === "string" ? second : undefined };
    if (options.port === undefined || options.path || Number(options.port) !== port) {
      asked.delete(this);
      return plain.listen.apply(this, args);
    }
    asked.set(this, options.host || "");
    this.once("listening", () => setImmediate(() => {
      if (!this.listening) return;        // it was only trying whether the port is free
      inner = plain.address.call(this).port;
      const host = options.host || "0.0.0.0";
      control.listening = { port: inner, host: host === "::" ? "0.0.0.0" : host };
      control.send({ listening: control.listening });
      this.once("close", () => { inner = null; });
    }));
    return plain.listen.call(this, { port: 0, host: "127.0.0.1", ...(options.backlog ? { backlog: options.backlog } : {}) }, last(args));
  };

  net.Server.prototype.address = function () {
    const real = plain.address.call(this);
    return real && typeof real === "object" && asked.has(this) ? { ...real, address: asked.get(this) || real.address, port } : real;
  };

  // Asking whether another copy already runs, or calling itself: never through the front, which waits for this app.
  net.Socket.prototype.connect = function (...args) {
    const given = Array.isArray(args[0]) ? args[0] : args;       // net.connect() passes its own arguments in one list
    const [first, second] = given;
    const options = first && typeof first === "object" ? first : { port: first, host: typeof second === "string" ? second : undefined };
    if (options.path || options.port === undefined || Number(options.port) !== port || !LOOPBACK.has(options.host ?? "")) {
      return plain.connect.apply(this, args);
    }
    if (inner !== null) return plain.connect.call(this, { ...options, port: inner, host: "127.0.0.1", family: 4 }, last(given));
    const refused = new Error(`connect ECONNREFUSED 127.0.0.1:${port}`);
    process.nextTick(() => this.destroy(Object.assign(refused, { code: "ECONNREFUSED", syscall: "connect", address: "127.0.0.1", port })));
    return this;
  };
}

/** Import hook: the app's vendored files of the shared package are the Hub's. */
function installLibrary(spec) {
  if (typeof modules.registerHooks !== "function") throw new Error(`Node ${process.version} cannot share the Hub's package (22.15 or later can)`);
  const server = path.join(fs.realpathSync(spec.app_dir), "server");
  const vendored = pathToFileURL(server + path.sep).href, library = pathToFileURL(spec.library_dir + path.sep).href;
  globalThis[Symbol.for("hoard.installed")] = server;             // where the shared code believes it is (hoard-link.js)
  const shared = new Map();
  modules.registerHooks({
    resolve(specifier, context, next) {
      const found = next(specifier, context);
      if (!found.url?.startsWith(vendored)) return found;
      const [name, query = ""] = found.url.slice(vendored.length).split(/(?=[?#])/);
      if (name !== "hoard-link.js" && !name.startsWith("hoard-commons/")) return found;
      if (!shared.has(name)) shared.set(name, fs.existsSync(new URL(name, library)));
      return shared.get(name) ? { ...found, url: library + name + query, format: name.endsWith(".json") ? "json" : "module" } : found;
    },
  });
}

if (process.env.HOARD_HOST_SPEC) {
  const spec = JSON.parse(process.env.HOARD_HOST_SPEC);
  delete process.env.HOARD_HOST_SPEC;                             // only for this process, not for the ones it starts
  const at = process.execArgv.findIndex((value) => value.endsWith("/host_worker.mjs"));
  if (at >= 0) process.execArgv.splice(at - 1, 2);
  const control = new Control(spec);
  await control.dial(spec.control);
  if (spec.library === "hub") installLibrary(spec);
  installPort(control, spec.port);
}
