// node cloud/cloudflare-worker/worker.test.mjs
import assert from "node:assert/strict";
import worker from "./worker.js";

const seen = [];
globalThis.fetch = async (u) => (seen.push(String(u)), new Response("{}"));
await worker.scheduled();
assert.deepEqual(seen, ["https://nextrade-ai.onrender.com/api/live"]);
assert.equal((await worker.fetch()).status, 404);
console.log("Worker : tests réussis");
