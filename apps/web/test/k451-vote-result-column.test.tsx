// K-451 (decision 0507): the home page's recent floor votes and the /votes list give the result
// its own Result column between Motion and Aye and Nay, rather than a word after the motion link.
// Each page runs with the shared cache answering from rows made here, so no database is needed.
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { FloorVoteRow } from "@/lib/data/public";
import { siteCss } from "./k377-css";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));

const WA = {
  id: "ocd-jurisdiction/country:us/state:wa/government",
  abbr: "wa",
  name: "Washington",
  legislatureName: "Washington State Legislature",
  timezone: "America/Los_Angeles",
};

function row(n: number, motion: string, result: FloorVoteRow["result"], motionKind = "passage"): FloorVoteRow & { abbr: string } {
  return {
    id: `01a20000-0000-7000-8000-00000000000${n}`,
    chamberId: "wa-upper",
    chamberName: "Senate",
    chamberSeats: 49,
    committeeName: null,
    votedOn: "2026-03-0" + n,
    motion,
    motionKind,
    threshold: "majority_elected",
    recordKind: "roll_call",
    result,
    reportedCounts: {},
    countsMatch: true,
    adapter: null,
    asOf: null,
    billIdentifier: `SB 500${n}`,
    billPath: `/bills/wa/2025-2026/sb-500${n}`,
    aye: 30,
    nay: 19,
    casts: 49,
    abbr: "wa",
  };
}

const ROWS = [
  row(1, "On the Motion to Proceed S.J.Res. 204", "fail"),
  row(2, "Final passage", "pass"),
  row(3, "Amendment 12", "pass", "amendment"),
  row(4, "Third reading", null),
];

vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: async (key: unknown[]) => {
    if (key[0] === "home") return { actions: [], hearings: [], votes: ROWS, voteTotal: ROWS.length, read: null };
    if (key[0] === "legislatures") return { states: [], congress: null };
    if (key[0] === "floor-votes") {
      return { state: WA, chambers: [], chamber: null, rows: ROWS, total: ROWS.length, page: 1, limit: 50, states: [WA], read: null };
    }
    return null;
  },
}));
vi.mock("@/lib/data/known", () => ({ knownLegislature: async () => "wa" }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

import HomePage from "@/app/(public)/(home)/page";

vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
import FloorVotesPage from "@/app/(public)/votes/page";

const html = async (node: Promise<ReactNode> | ReactNode) => renderToStaticMarkup(await node);

/** The header cells of the vote table, in order. */
function headers(page: string, table: RegExp): string[] {
  const t = page.match(table)?.[0] ?? "";
  return [...t.matchAll(/<th[^>]*>([^<]*)<\/th>/g)].map((m) => m[1]!.trim());
}

/** The cells of each body row of the vote table. */
function cells(page: string, table: RegExp): string[][] {
  const t = page.match(table)?.[0] ?? "";
  const body = t.slice(t.indexOf("<tbody"));
  return [...body.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/g)].map((r) =>
    [...r[1]!.matchAll(/<td([^>]*)>([\s\S]*?)<\/td>/g)].map((c) => `<td${c[1]}>${c[2]}</td>`),
  );
}

const pages = [
  {
    name: "the home page's recent floor votes",
    render: () => html(HomePage()),
    table: /<section class="home-sec" id="votes">[\s\S]*?<\/table>/,
    before: ["Date", "Legislature", "Bill", "Motion"],
  },
  {
    name: "the /votes list",
    render: () => html(FloorVotesPage({ searchParams: Promise.resolve({ state: "wa" }) })),
    table: /<table[^>]*floor-votes[\s\S]*?<\/table>/,
    before: ["Date", "Bill", "Motion"],
  },
];

describe.each(pages)("$name", ({ render, table, before }) => {
  it("has a Result column between Motion and Aye and Nay", async () => {
    expect(headers(await render(), table)).toEqual([...before, "Result", "Aye and Nay"]);
  });

  it("puts the result word in its own cell, not in the motion cell", async () => {
    const rows = cells(await render(), table);
    expect(rows).toHaveLength(ROWS.length);
    const at = before.length;
    for (const r of rows) {
      expect(r).toHaveLength(before.length + 2);
      expect(r[at - 1]).toContain('class="log-main"');
      expect(r[at - 1]).not.toMatch(/result-(ok|bad)|Passed|Failed|Adopted/);
      expect(r[at]).toContain('class="col-result nowrap"');
    }
    expect(rows[0]![at - 1]).toContain(">On the Motion to Proceed S.J.Res. 204</a></td>");
    expect(rows[0]![at]).toContain('<span class="result-bad">Failed</span>');
    expect(rows[1]![at]).toContain('<span class="result-ok">Passed</span>');
    expect(rows[2]![at]).toContain('<span class="result-ok">Adopted</span>');
    // No stored result: an empty cell, which the phone layout hides.
    expect(rows[3]![at]).toBe('<td role="cell" class="col-result nowrap"></td>');
  });
});

describe("the Result column's widths", () => {
  const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
  it("is set on the floor vote list, which keeps its other columns' widths", () => {
    expect(css).toMatch(/\.t\.floor-votes \.col-result \{ width: [\d.]+rem; \}/);
    // Up to 900 px the list stacks rather than scrolling at a 54rem width (decision 0767).
    expect(css).toMatch(/\.vote-browse \.t\.floor-votes \.col-result \{ width: [\d.]+rem; \}/);
  });
});
