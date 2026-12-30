// K-730: a signed cache purge may name the new tag kinds besides its events. Only the committee
// and dashboard tags survive the filter, at most MAX_EVENTS, deduped, and a bad signature purges
// nothing (decision 0036, extended for K-730).
import { createHmac } from "node:crypto";
import { afterAll, beforeEach, describe, expect, it, vi } from "vitest";

const { revalidateTag } = vi.hoisted(() => ({ revalidateTag: vi.fn() }));
vi.mock("next/cache", () => ({
  revalidateTag,
  revalidatePath: () => undefined,
  unstable_cache: (fn: unknown) => fn,
}));

import { MAX_EVENTS, MAX_SKEW_SECONDS, purgeTags } from "@/lib/cache-purge";
import { POST } from "@/app/api/cache/purge/route";

const SECRET = "s".repeat(40);
const COMMITTEE = "11111111-1111-4111-8111-111111111111";
const URL = "https://kestrel.test/api/cache/purge";
const originalSecret = process.env.CACHE_PURGE_SECRET;

function sign(body: string, t: number, secret: string = SECRET): string {
  const v1 = createHmac("sha256", secret).update(`kestrel-cache-purge:v1:${t}.${body}`).digest("hex");
  return `t=${t},v1=${v1}`;
}

const nowSeconds = () => Math.floor(Date.now() / 1000);

beforeEach(() => {
  process.env.CACHE_PURGE_SECRET = SECRET;
  revalidateTag.mockClear();
});

afterAll(() => {
  if (originalSecret === undefined) delete process.env.CACHE_PURGE_SECRET;
  else process.env.CACHE_PURGE_SECRET = originalSecret;
});

describe("purgeTags", () => {
  it("keeps only committee and dashboard tags, and dedupes them", () => {
    const body = JSON.stringify({
      events: [],
      tags: [
        `committee:${COMMITTEE}`,
        "dashboard:wa-lower",
        "dashboard:wa-lower",
        `bill:${COMMITTEE}`,
        "person:someone",
        "dashboard:bad space",
        `dashboard:${"a".repeat(41)}`,
        7,
      ],
    });
    expect(purgeTags(body)).toEqual([`committee:${COMMITTEE}`, "dashboard:wa-lower"]);
  });

  it("reads no tags from a body without them or from text that is not JSON", () => {
    expect(purgeTags(JSON.stringify({ events: [1] }))).toEqual([]);
    expect(purgeTags("not json")).toEqual([]);
    expect(purgeTags(JSON.stringify({ tags: "dashboard:wa" }))).toEqual([]);
  });

  it("stops at MAX_EVENTS", () => {
    const body = JSON.stringify({ tags: Array.from({ length: MAX_EVENTS + 10 }, (_, i) => `dashboard:s${i}`) });
    expect(purgeTags(body)).toHaveLength(MAX_EVENTS);
  });
});

describe("the purge route", () => {
  it("revalidates the extra tags after the event tags of a signed body", async () => {
    const body = JSON.stringify({
      events: [],
      tags: [`committee:${COMMITTEE}`, "dashboard:wa-lower", "person:someone"],
    });
    const res = await POST(
      new Request(URL, {
        method: "POST",
        headers: { "kestrel-signature": sign(body, nowSeconds()) },
        body,
      }),
    );
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ events: 0, tags: 2 });
    expect(revalidateTag.mock.calls.map((c) => c[0])).toEqual([`committee:${COMMITTEE}`, "dashboard:wa-lower"]);
  });

  it("purges nothing without a good signature", async () => {
    const body = JSON.stringify({ events: [], tags: [`committee:${COMMITTEE}`] });
    const old = await POST(
      new Request(URL, {
        method: "POST",
        headers: { "kestrel-signature": sign(body, nowSeconds() - MAX_SKEW_SECONDS - 1) },
        body,
      }),
    );
    expect(old.status).toBe(401);
    const unsigned = await POST(new Request(URL, { method: "POST", body }));
    expect(unsigned.status).toBe(401);
    expect(revalidateTag).not.toHaveBeenCalled();
  });
});
