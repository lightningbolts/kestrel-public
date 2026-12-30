// K-937 (decision 0838): a page answer says whether it was its Worker copy's first request, and how
// old the copy is. The edge cache's stored page must not keep an old value.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";

const here = import.meta.dirname;
const read = (p: string) => readFileSync(join(here, "..", p), "utf8");

async function fresh() {
  vi.resetModules();
  return import("@/lib/isolate");
}
const { serveWithEdgeCache } = await import("@/lib/edgeCache");
const { memoryLimiter } = await import("@/lib/ratelimit");

const html = (body = "page") => new Response(body, { headers: { "content-type": "text/html; charset=utf-8" } });

function memoryCache() {
  const store = new Map<string, Response>();
  return {
    store,
    async match(key: RequestInfo | URL) {
      return store.get(String(key))?.clone();
    },
    async put(key: RequestInfo | URL, res: Response) {
      store.set(String(key), res);
    },
  } as unknown as Cache & { store: Map<string, Response> };
}

describe("the isolate's first request", () => {
  beforeEach(() => vi.useRealTimers());

  it("is first once, then warm", async () => {
    const { noteRequest } = await fresh();
    const now = Date.now();
    expect(noteRequest(now).first).toBe(true);
    expect(noteRequest(now + 10).first).toBe(false);
    expect(noteRequest(now + 20).first).toBe(false);
  });

  it("reports the age of the copy in whole milliseconds, never negative", async () => {
    vi.useFakeTimers({ toFake: ["Date"] }); // the module and the test must read the same instant
    const { noteRequest } = await fresh();
    const born = Date.now();
    vi.useRealTimers();
    expect(noteRequest(born + 1234.4).ageMs).toBe(1234);
    expect(noteRequest(born - 5000).ageMs).toBe(0);
  });

  it("counts the age from the first request when the clock read 0 at startup", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(0);
    const { noteRequest } = await fresh();
    vi.useRealTimers();
    const now = Date.now();
    expect(noteRequest(now)).toEqual({ first: true, ageMs: 0 });
    expect(noteRequest(now + 4000)).toEqual({ first: false, ageMs: 4000 });
  });

  it("words the value as a Server-Timing entry", async () => {
    const { serverTimingValue } = await fresh();
    expect(serverTimingValue({ first: true, ageMs: 12 })).toBe('isolate;desc="first";dur=12');
    expect(serverTimingValue({ first: false, ageMs: 90000 })).toBe('isolate;desc="warm";dur=90000');
  });
});

describe("the Server-Timing header", () => {
  it("is set on HTML documents only", async () => {
    const { withIsolateTiming } = await fresh();
    const t = { first: true, ageMs: 5 };
    expect(withIsolateTiming(html(), t).headers.get("server-timing")).toBe('isolate;desc="first";dur=5');
    const json = Response.json({ a: 1 });
    expect(withIsolateTiming(json, t).headers.has("server-timing")).toBe(false);
    const rsc = new Response("x", { headers: { "content-type": "text/x-component" } });
    expect(withIsolateTiming(rsc, t).headers.has("server-timing")).toBe(false);
  });

  it("keeps a timing a route already set, and replaces an earlier isolate entry", async () => {
    const { withIsolateTiming } = await fresh();
    const res = html();
    res.headers.set("server-timing", 'db;dur=4, isolate;desc="first";dur=1');
    expect(withIsolateTiming(res, { first: false, ageMs: 7 }).headers.get("server-timing")).toBe('db;dur=4, isolate;desc="warm";dur=7');
    const quoted = html();
    quoted.headers.set("server-timing", 'db;desc="read,write";dur=4, isolate;desc="first";dur=1');
    expect(withIsolateTiming(quoted, { first: false, ageMs: 7 }).headers.get("server-timing")).toBe(
      'db;desc="read,write";dur=4, isolate;desc="warm";dur=7',
    );
  });

  it("keeps the body, status and other headers, including a redirect's", async () => {
    const { withIsolateTiming } = await fresh();
    const out = withIsolateTiming(new Response("hello", { status: 404, headers: { "content-type": "text/html", "x-a": "1" } }), { first: false, ageMs: 1 });
    expect(out.status).toBe(404);
    expect(out.headers.get("x-a")).toBe("1");
    expect(await out.text()).toBe("hello");
  });

  it("carries nothing but the first-or-warm word and a number", async () => {
    const { noteRequest, serverTimingValue } = await fresh();
    expect(serverTimingValue(noteRequest())).toMatch(/^isolate;desc="(first|warm)";dur=\d+$/);
  });
});

describe("with the edge cache", () => {
  const req = () => new Request("https://kestrel.test/bills");

  it("never stores the value, and a cached page gets the current one", async () => {
    const { noteRequest, withIsolateTiming } = await fresh();
    const cache = memoryCache();
    const pending: Promise<unknown>[] = [];
    const run = async () => {
      const timing = noteRequest();
      const res = await serveWithEdgeCache(req(), async () => html("fresh"), {
        cache,
        limiter: memoryLimiter(),
        ctx: { waitUntil: (p) => void pending.push(p) },
        version: "v1",
      });
      return withIsolateTiming(res, timing);
    };
    const first = await run();
    await Promise.all(pending);
    expect(first.headers.get("server-timing")).toContain('desc="first"');
    expect(cache.store.size).toBe(1);
    for (const stored of cache.store.values()) expect(stored.headers.has("server-timing")).toBe(false);
    const second = await run(); // answered from the cache
    expect(await second.text()).toBe("fresh");
    expect(second.headers.get("server-timing")).toContain('desc="warm"');
    expect(second.headers.get("cache-control")).toBe("private, no-store");
  });

  it("is applied in worker.ts after the edge cache and the framing headers", () => {
    const src = read("worker.ts");
    expect(src).toMatch(/const timing = noteRequest\(\);/);
    expect(src.indexOf("noteRequest()")).toBeLessThan(src.indexOf("isLiveUpgrade(req)"));
    expect(src).toMatch(/return withIsolateTiming\(guardFrames\(req, res\), timing\);/);
  });
});
