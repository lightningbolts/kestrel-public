// K-925 (decision 0826): the workspace vote holds private data, so its per-request memo is keyed by
// the reader's user id, and generateMetadata and the page still share one load. React's cache() is a
// process-wide memo here, the stuck-pointer worst case.
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  ctx: {} as object | null,
  user: "user-A",
  loads: [] as string[],
  failNext: false,
}));

vi.mock("react", async (importActual) => {
  const actual = await importActual<typeof import("react")>();
  return {
    ...actual,
    cache: <A extends unknown[], R>(fn: (...a: A) => R) => {
      const memo = new Map<string, R>();
      return (...a: A): R => {
        const k = JSON.stringify(a);
        if (!memo.has(k)) memo.set(k, fn(...a));
        return memo.get(k) as R;
      };
    },
  };
});
vi.mock("@opennextjs/cloudflare", () => ({
  getCloudflareContext: () => {
    if (!state.ctx) throw new Error("no context");
    return { ctx: state.ctx };
  },
}));
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: ReactNode }) => <a href={href}>{children}</a>,
  useLinkStatus: () => ({ pending: false }),
}));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  useRouter: () => ({ push: () => {}, replace: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => null,
}));
vi.mock("@/lib/auth", () => ({ requireUserId: async () => state.user }));
vi.mock("@/lib/page", () => ({
  // The private read: what this reader may see, tagged with the reader.
  loadWorkspace: async () => {
    state.loads.push(state.user);
    if (state.failNext) {
      state.failNext = false;
      throw new Error("db down");
    }
    return {
      ws: { id: "w1", slug: "acme", name: "Acme", role: "owner" },
      head: { ...head, motion: `Motion for ${state.user}` },
      seats: [],
      tiles: [],
      shapeMap: null,
      split: [],
      changed: { rollCalls: [], members: [] },
      others: [],
      committees: [],
      picked: null,
      memberships: [],
    };
  },
  one: (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v),
}));

import type { VoteHead } from "@/lib/data/votePage";
import VotePage, { generateMetadata } from "@/app/w/[ws]/votes/[id]/page";

const VOTE = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const head = {
  id: VOTE,
  chamberId: "0190a1b2-c3d4-7e5f-8a9b-0000000000c1",
  chamberName: "House",
  chamberSeats: 98,
  committeeName: null,
  votedOn: "2027-02-10",
  motion: "Final passage",
  motionKind: "passage",
  threshold: "majority_elected",
  recordKind: "roll_call",
  result: "pass",
  reportedCounts: { yeas: 1, nays: 1 },
  countsMatch: true,
  adapter: "wa_leg",
  asOf: new Date("2027-02-10T20:00:00Z"),
  billId: "0190a1b2-c3d4-7e5f-8a9b-0000000000b1",
  billIdentifier: "HB 1000",
  committeeId: null,
  sessionId: "0190a1b2-c3d4-7e5f-8a9b-0000000000s1",
  memberTitle: "Rep.",
  termYears: 2,
  needed: 50,
  casts: 2,
  aye: 1,
  nay: 1,
  notVoting: 0,
  timeZone: "America/Los_Angeles",
  abbr: "wa",
  sessionName: "2025-2026",
  billLabel: "HB 1000",
  billTitle: null,
  billPath: null,
} as unknown as VoteHead;

const props = () => ({ params: Promise.resolve({ ws: "acme", id: VOTE }), searchParams: Promise.resolve({}) });
const title = async () => String((await generateMetadata(props())).title);

beforeEach(() => {
  state.ctx = {};
  state.user = "user-A";
  state.loads = [];
  state.failNext = false;
});

describe("workspace vote memo", () => {
  it("shares one load between generateMetadata and the page", async () => {
    expect(await title()).toBe("HB 1000, Motion for user-A");
    const html = renderToStaticMarkup(await VotePage(props()));
    expect(html).toContain("Motion for user-A");
    expect(state.loads).toEqual(["user-A"]);
  });

  it("never gives reader B reader A's vote, in a later request", async () => {
    expect(await title()).toContain("user-A");
    state.ctx = {};
    state.user = "user-B";
    expect(await title()).toBe("HB 1000, Motion for user-B");
    expect(state.loads).toEqual(["user-A", "user-B"]);
  });

  it("never gives reader B reader A's vote, even in the same request context", async () => {
    expect(await title()).toContain("user-A");
    state.user = "user-B";
    expect(await title()).toBe("HB 1000, Motion for user-B");
  });

  it("retries a load that failed", async () => {
    state.failNext = true;
    await expect(title()).rejects.toThrow("db down");
    expect(await title()).toContain("user-A");
  });
});
