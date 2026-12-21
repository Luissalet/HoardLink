// Smaller answers for a phone: the Node twin of hoard_link/fast.py (docs/commons/speed.md of the Hub). installSpa puts
// it in front of every route. Text only, and only for a request of another machine.
import zlib from "node:zlib";

const TEXT = /^(text\/(?!event-stream)|application\/(json|javascript|xml|manifest\+json|wasm|x-javascript)|image\/svg)|\+(json|xml)\b/i;
const SMALL = 1200;

export const fromOutside = (req) => Boolean(req.headers["x-forwarded-for"] || req.headers["tailscale-user-login"] || req.headers.forwarded)
  || !/^(127\.|::1$)/.test(String(req.socket?.remoteAddress || "127.0.0.1").replace(/^::ffff:/, ""));

export function shrink(req, res, next) {
  if (!/\bgzip\b/.test(req.headers["accept-encoding"] || "") || req.headers.range || req.method === "HEAD" || !fromOutside(req)) return next();
  const { write, end, writeHead } = res; let press = null, decided = false;
  const decide = (size) => {
    if (decided) return; decided = true;
    const long = Number(res.getHeader("Content-Length") ?? size ?? SMALL) >= SMALL;
    if (res.statusCode !== 200 || !long || res.getHeader("Content-Encoding") || !TEXT.test(String(res.getHeader("Content-Type") || ""))) return;
    press = zlib.createGzip({ level: 6 }); res.removeHeader("Content-Length"); res.removeHeader("Accept-Ranges"); res.setHeader("Content-Encoding", "gzip"); res.vary?.("Accept-Encoding");
    press.on("data", (piece) => { if (write.call(res, piece) === false) { press.pause(); res.once("drain", () => press.resume()); } });
    press.on("end", () => end.call(res)); press.on("drain", () => res.emit("drain")); press.on("error", () => res.destroy()); res.on("close", () => press.destroy());
  };
  res.writeHead = function head(status, ...rest) {
    res.statusCode = status; const more = rest.find((x) => x && typeof x === "object");
    if (more) { for (const [k, v] of Array.isArray(more) ? pairs(more) : Object.entries(more)) res.setHeader(k, v); }
    decide(); return writeHead.call(res, status, ...rest.filter((x) => typeof x === "string"));
  };
  res.write = function put(piece, encoding, done) { decide(); return press ? press.write(piece, encoding, done) : write.call(res, piece, encoding, done); };
  res.end = function last(piece, encoding, done) {
    decide(piece == null || typeof piece === "function" ? 0 : Buffer.byteLength(piece, typeof encoding === "string" ? encoding : undefined));
    if (!press) return end.call(res, piece, encoding, done);
    if (typeof piece === "function") press.end(piece); else press.end(piece ?? undefined, typeof encoding === "string" ? encoding : undefined, typeof encoding === "function" ? encoding : done);
    return res;
  };
  return next();
}
const pairs = (list) => (Array.isArray(list[0]) ? list : list.reduce((out, x, i) => (i % 2 ? out : [...out, [x, list[i + 1]]]), []));

/** Put `shrink` in front of every route of an Express app, also those that exist already. */
export function installShrink(app) {
  if (["0", "false", "no", "off"].includes(String(process.env.HOARD_SHRINK ?? "1").trim().toLowerCase())) return false;
  app.locals ||= {}; if (app.locals.hoardShrink) return false;
  app.use(shrink); let stack = null; try { stack = (app._router || app.router)?.stack; } catch { stack = null; }
  if (stack?.length > 1) { const at = stack.findIndex((layer) => !/^(query|expressInit)$/.test(layer.name)); stack.splice(at, 0, stack.pop()); }
  app.locals.hoardShrink = true; return true;
}
