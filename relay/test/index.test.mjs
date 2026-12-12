import test from "node:test";
import assert from "node:assert/strict";
import worker, { keyMatches } from "../src/index.js";

const makeEnv = (stored, faceKey = "k1") => {
  const calls = [];
  return {
    calls,
    FACE_KEY: faceKey,
    FEED: {
      get: async (k) => {
        calls.push(k);
        return stored;
      },
    },
  };
};
const call = (path, headers = {}, env = makeEnv('{"v":1}'), method = "GET") =>
  worker.fetch(new Request(`https://relay.example${path}`, { headers, method }), env);
const good = { "X-Face-Key": "k1" };

test("test_feed_serves_kv", async () => {
  const env = makeEnv('{"v":1}');
  const r = await call("/feed", good, env);
  assert.equal(r.status, 200);
  assert.equal(await r.text(), '{"v":1}');
  assert.ok(r.headers.get("content-type").startsWith("application/json"));
  assert.equal(r.headers.get("cache-control"), "no-store");
  assert.deepEqual(env.calls, ["feed"]);
});

test("test_feed_empty_kv_503", async () => {
  const r = await call("/feed", good, makeEnv(null));
  assert.equal(r.status, 503);
  assert.ok(r.headers.get("content-type").startsWith("application/json"));
  assert.equal((await r.json()).error, "no_feed");
});

test("test_bad_key_401_skips_kv", async () => {
  const env = makeEnv('{"v":1}');
  const r = await call("/feed", { "X-Face-Key": "wrong" }, env);
  assert.equal(r.status, 401);
  assert.ok(r.headers.get("content-type").startsWith("application/json"));
  assert.equal((await r.json()).error, "unauthorized");
  assert.equal(env.calls.length, 0);
});

test("test_missing_key_401", async () => {
  const r = await call("/feed");
  assert.equal(r.status, 401);
});

test("test_empty_env_key_401", async () => {
  const r = await call("/feed", {}, makeEnv('{"v":1}', ""));
  assert.equal(r.status, 401);
});

test("test_post_405", async () => {
  const r = await call("/feed", good, makeEnv('{"v":1}'), "POST");
  assert.equal(r.status, 405);
  assert.equal(r.headers.get("Allow"), "GET");
  assert.ok(r.headers.get("content-type").startsWith("application/json"));
  assert.equal((await r.json()).error, "method_not_allowed");
});

test("test_plain_removed_404", async () => {
  const r = await call("/plain", good);
  assert.equal(r.status, 404);
  assert.equal((await r.json()).error, "not_found");
});

test("test_root_404", async () => {
  const r = await call("/", good);
  assert.equal(r.status, 404);
  assert.equal(r.headers.get("cache-control"), "no-store");
});

test("test_keyMatches", () => {
  assert.equal(keyMatches("abc", "abc"), true);
  assert.equal(keyMatches("abc", "abd"), false);
  assert.equal(keyMatches("ab", "abc"), false);
  assert.equal(keyMatches(null, "abc"), false);
  assert.equal(keyMatches("", ""), false);
  assert.equal(keyMatches("abc", undefined), false);
});
