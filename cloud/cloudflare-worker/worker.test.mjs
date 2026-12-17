// node cloud/cloudflare-worker/worker.test.mjs
import assert from "node:assert/strict";
import { wake } from "./worker.js";

const env = { APP_URL: "https://x.onrender.com", ENGINE_TOKEN: "t" };
const seen = [];
const ok = async (u, o) => (seen.push([String(u), o.headers.Authorization]), new Response('{"status":"started"}', { status: 202 }));
assert.deepEqual(await wake(env, ok), { ok: true, attempt: 1, status: "started" });
assert.deepEqual(seen[0], ["https://x.onrender.com/api/engine/tick", "Bearer t"]);
let n = 0;
assert.equal((await wake(env, async (...a) => { if (!n++) throw new DOMException("", "TimeoutError"); return ok(...a); })).attempt, 2);
n = 0;
assert.deepEqual(await wake(env, async () => (n++, new Response("", { status: 401 }))), { ok: false, error: "réponse 401" });
assert.equal(n, 1);
await assert.rejects(wake({ ...env, APP_URL: "http://x" }, ok));
console.log("Worker : tests réussis");
