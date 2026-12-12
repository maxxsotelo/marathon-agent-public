const HEADERS = {
  "content-type": "application/json",
  "cache-control": "no-store",
};

const reply = (body, status = 200, extra = {}) =>
  new Response(body, { status, headers: { ...HEADERS, ...extra } });

const err = (error, status, extra) => reply(JSON.stringify({ error }), status, extra);

export function keyMatches(given, expected) {
  if (!given || !expected) return false;
  const enc = new TextEncoder();
  const a = enc.encode(given);
  const b = enc.encode(expected);
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

export default {
  async fetch(request, env) {
    const path = new URL(request.url).pathname;
    if (path !== "/feed") return err("not_found", 404);
    if (request.method !== "GET") {
      return err("method_not_allowed", 405, { Allow: "GET" });
    }
    if (!keyMatches(request.headers.get("X-Face-Key"), env.FACE_KEY)) {
      return err("unauthorized", 401);
    }
    const feed = await env.FEED.get("feed");
    if (feed === null) return err("no_feed", 503);
    return reply(feed);
  },
};
