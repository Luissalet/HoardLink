// Temporary local pipe with a Hub signing key held only by this test client.
import assert from "node:assert/strict";
import { generateKeyPairSync, randomBytes, sign, verify } from "node:crypto";
import { once } from "node:events";
import { createConnection, createServer } from "node:net";

const pipeName = "\\\\.\\pipe\\HoardAgoraWorkerProbe-" + randomBytes(16).toString("hex");
const { privateKey, publicKey } = generateKeyPairSync("ed25519");
const wrongKey = generateKeyPairSync("ed25519").privateKey;
const version = "hoard-agora-worker/1";
const limit = 4096;
let accepted = 0;

function frame(socket, value) {
    socket.write(JSON.stringify(value) + "\n");
}

async function* frames(socket) {
    socket.setTimeout(3000, () => socket.destroy(new Error("pipe timeout")));
    let pending = Buffer.alloc(0);
    for await (const chunk of socket.iterator({ destroyOnReturn: false })) {
        pending = Buffer.concat([pending, chunk]);
        while (true) {
            const end = pending.indexOf(10);
            if (end < 0) break;
            if (end > limit) throw new Error("frame too large");
            const value = JSON.parse(pending.subarray(0, end).toString("utf8"));
            pending = pending.subarray(end + 1);
            yield value;
        }
        if (pending.length > limit) throw new Error("frame too large");
    }
    if (pending.length) throw new Error("truncated frame");
}

function signingInput(challenge, request) {
    return Buffer.from(JSON.stringify([version, "hub-request", challenge, request.id, request.op]));
}

async function receiveRequest(socket) {
    const challenge = randomBytes(32).toString("hex");
    frame(socket, { challenge });
    for await (const request of frames(socket)) {
        const wellFormed = request && typeof request.id === "string" &&
            /^[a-f0-9]{32}$/.test(request.id) && typeof request.op === "string" &&
            typeof request.signature === "string" && /^[a-f0-9]{128}$/.test(request.signature) &&
            Object.keys(request).length === 3;
        const signed = wellFormed && verify(
            null, signingInput(challenge, request), publicKey, Buffer.from(request.signature, "hex"),
        );
        let status = "unauthorized";
        if (signed) {
            status = "unknown_operation";
            if (request.op === "ping") {
                accepted += 1;
                status = "pong";
            }
        }
        socket.end(JSON.stringify({ status }) + "\n");
        return;
    }
}

async function request(buildRequest) {
    const socket = createConnection(pipeName);
    await once(socket, "connect");
    try {
        const incoming = frames(socket);
        const greeting = (await incoming.next()).value;
        assert.match(greeting.challenge, /^[a-f0-9]{64}$/);
        frame(socket, buildRequest(greeting.challenge));
        const response = (await incoming.next()).value;
        return response.status;
    } finally {
        socket.destroy();
    }
}

function signedRequest(challenge, op, key = privateKey) {
    const request = { id: randomBytes(16).toString("hex"), op };
    const signature = sign(null, signingInput(challenge, request), key).toString("hex");
    return { ...request, signature };
}

assert.equal(process.platform, "win32");
assert.equal(process.env.HOARD_HUB_URL, "http://127.0.0.1:9");
let serverError;
const server = createServer((socket) => {
    receiveRequest(socket).catch((error) => {
        serverError = error;
        socket.destroy();
    });
});
server.listen({ path: pipeName, readableAll: false, writableAll: false });
await once(server, "listening");
try {
    assert.equal(await request(() => ({ op: "ping" })), "unauthorized");
    assert.equal(await request((nonce) => signedRequest(nonce, "ping", wrongKey)), "unauthorized");
    assert.equal(await request((nonce) => ({ ...signedRequest(nonce, "status"), op: "ping" })), "unauthorized");
    assert.equal(await request((nonce) => signedRequest(nonce, "spawn")), "unknown_operation");
    let original;
    assert.equal(await request((nonce) => (original = signedRequest(nonce, "ping"))), "pong");
    assert.equal(await request(() => original), "unauthorized");
    assert.equal(accepted, 1);
    assert.equal(serverError, undefined);
    console.log(JSON.stringify({
        transport: "Windows named pipe",
        authenticated: accepted,
        rejected: ["missing_signature", "wrong_key", "tampered_operation", "unknown_operation", "replay"],
    }));
} finally {
    await new Promise((resolve, reject) => server.close((error) => error ? reject(error) : resolve()));
}
