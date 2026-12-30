import { readFileSync } from "node:fs";
import { expect, it, vi } from "vitest";
import { postTool, rateLimitWait, RATE_LIMIT_DELAYS_MS } from "@/lib/ai/providers/tools/types";
import { plainAnswer } from "@/lib/assistant/onDevice/plain";

const limited = (body = "", headers: Record<string, string> = {}) => new Response(body, { status: 429, headers });

it("waits out a per-minute rate limit for as long as the provider asks, up to a minute", () => {
  expect(rateLimitWait(limited("", { "retry-after": "7" }), "", 0)).toBe(7000);
  expect(rateLimitWait(limited(), '{"error":{"details":[{"retryDelay":"23s"}]}}', 0)).toBe(23000);
  expect(rateLimitWait(limited("", { "retry-after": "600" }), "", 0)).toBe(60000);
  expect(rateLimitWait(limited(), "", 0)).toBe(RATE_LIMIT_DELAYS_MS[0]);
  expect(rateLimitWait(limited(), "", RATE_LIMIT_DELAYS_MS.length)).toBeNull();
  expect(rateLimitWait(limited(), '{"quotaId":"GenerateRequestsPerDayPerProjectPerModel"}', 0)).toBeNull();
});

it("retries a 429 five times before reporting it", async () => {
  const sleep = vi.fn(async () => {});
  const fetch = vi.fn(async () => limited("{}"));
  await expect(postTool("https://example.test", {}, {}, { fetch, sleep } as never)).rejects.toMatchObject({ kind: "provider_limited" });
  expect(fetch).toHaveBeenCalledTimes(RATE_LIMIT_DELAYS_MS.length + 1);
  expect(sleep.mock.calls.map(c => (c as unknown[])[0])).toEqual(RATE_LIMIT_DELAYS_MS);
});

it("turns a stage code in a code span into plain words", () => {
  expect(plainAnswer("It is in `in_second_chamber`, and `to_executive` next. Keep `x_y = 1`."))
    .toBe("It is in in second chamber, and to the governor next. Keep `x_y = 1`.");
});

it("ends a proposing turn with a pointer to the card when the answer has none", () => {
  const src = readFileSync("lib/assistant/turn.ts", "utf8");
  expect(src).toMatch(/if \(proposals\.size && !\/\\b\(\?:confirm\|review\)\/i\.test\(answer\)\)/);
  expect(readFileSync("lib/assistant/proposal-pointer-copy.ts", "utf8")).toMatch(/^\/\/ COPY: Neon/);
});
