// K-1005: a place whose first load is still running has no totals. That answer is shown but never
// stored, so the page gives the totals as soon as they are there; an answer with totals is stored.
import { expect, it, vi } from "vitest";

const seen = vi.hoisted(() => ({ keep: [] as ((data: unknown) => boolean)[] }));
vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: async (_key: unknown, _read: unknown, options: { keep: (data: unknown) => boolean }) => {
    seen.keep.push(options.keep);
    return null;
  },
}));

it("stores an overview only once it has totals", async () => {
  const { loadLobbyOverview } = await import("@/lib/data/lobbyingLoads");
  await loadLobbyOverview(JSON.stringify({ place: "co", period: null, q: null, issue: null, page: 1 }));
  expect(seen.keep).toHaveLength(1);
  expect(seen.keep[0]!({ period: null, source: "unread" })).toBe(false);
  expect(seen.keep[0]!({ period: null, source: "read" })).toBe(false);
  expect(seen.keep[0]!({ period: { start: "2026-01-01" } })).toBe(true);
});
