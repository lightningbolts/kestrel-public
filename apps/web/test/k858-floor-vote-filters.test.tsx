// K-858 (decision 0766): the floor vote list is laid out and filtered as the bill list and the
// hearings page are, and it is in the Law menu, the site Menu, and on the Law page. Every case here
// runs without a database: the page reads from a mocked shared cache, and the list's SQL is read
// from a client that records each statement.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ClientBase } from "pg";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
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
  usePathname: () => "/votes",
  useSearchParams: () => new URLSearchParams(),
}));

const US = {
  id: "ocd-jurisdiction/country:us/government",
  abbr: "us",
  name: "United States",
  legislatureName: "United States Congress",
  timezone: "America/New_York",
  kind: "federal",
};
const WA = { ...US, id: "ocd-jurisdiction/country:us/state:wa/government", abbr: "wa", name: "Washington", kind: "state" };

function row(n: number, chamberName: string, over: Partial<FloorVoteRow> = {}): FloorVoteRow {
  return {
    id: `01a20000-0000-7000-8000-00000000085${n}`,
    chamberId: chamberName,
    chamberName,
    chamberSeats: 435,
    committeeName: null,
    votedOn: "2026-12-1" + n,
    motion: "On Passage",
    motionKind: "passage",
    threshold: "majority",
    recordKind: "roll_call",
    result: "pass",
    reportedCounts: {},
    countsMatch: true,
    adapter: null,
    asOf: null,
    billIdentifier: `H.R. 100${n}`,
    billPath: `/bills/us/119/hr-100${n}`,
    appointment: false,
    aye: 300,
    nay: 100,
    casts: 400,
    ...over,
  } as unknown as FloorVoteRow;
}

const rec = {
  keys: [] as unknown[][],
  publicReads: 0,
  rows: [row(1, "House of Representatives"), row(2, "Senate")],
  extra: {} as Record<string, unknown>,
};
const answer = (chamber: { kind: string; name: string } | null) => ({
  state: US,
  chambers: [
    { id: "us-lower", kind: "lower", name: "House of Representatives" },
    { id: "us-upper", kind: "upper", name: "Senate" },
  ],
  chamber: chamber ? { id: `us-${chamber.kind}`, ...chamber } : null,
  rows: rec.rows,
  total: rec.rows.length,
  page: 1,
  limit: 50,
  states: [US, WA],
  read: null,
  ...rec.extra,
});
vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: async (key: unknown[]) => {
    rec.keys.push(key);
    return answer(key[2] === "upper" ? { kind: "upper", name: "Senate" } : null);
  },
}));
vi.mock("@/lib/data/public", async (orig) => ({
  ...(await orig<object>()),
  withPublic: async () => {
    rec.publicReads += 1;
    return answer(null);
  },
}));
vi.mock("@/lib/data/known", () => ({ knownLegislature: async (v: unknown) => (v === "us" || v === "wa" ? v : null) }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

import FloorVotesPage from "@/app/(public)/votes/page";
import { floorVotePage, hasAppointmentVotes } from "@/lib/data/floorVotes";
import { floorVotesHref, hasFloorVoteFilters, NO_FLOOR_VOTE_FILTERS, parseFloorVoteFilters } from "@/lib/vote-filters";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");
const render = async (sp: Record<string, string>) =>
  renderToStaticMarkup(
    (await (FloorVotesPage as unknown as (p: unknown) => Promise<ReactNode>)({ searchParams: Promise.resolve(sp) })) as never,
  );

beforeEach(() => {
  rec.keys = [];
  rec.publicReads = 0;
  rec.rows = [row(1, "House of Representatives"), row(2, "Senate")];
  rec.extra = {};
});

describe("the filters in the address", () => {
  it("reads every filter and drops a value it does not know", () => {
    const { filters, errors } = parseFloorVoteFilters({
      chamber: "UPPER",
      type: "appointments",
      result: "fail",
      q: "  water   rights ",
      from: "2026-03-01",
      to: "2026-02-01",
    });
    // An appointment has no stored result, so the appointments list takes none.
    expect(filters).toEqual({ chamber: "upper", kind: "appointments", result: null, q: "water rights", from: "2026-02-01", to: "2026-03-01" });
    expect(errors).toEqual([]);
    const junk = parseFloorVoteFilters({ chamber: "joint", type: "x", result: "maybe", from: "2026-02-30" });
    expect(junk.filters).toEqual({ ...NO_FLOOR_VOTE_FILTERS });
    expect(junk.errors).toEqual(["The first date is not a date. Use YYYY-MM-DD."]);
    expect(junk.typed.from).toBe("2026-02-30");
    expect(parseFloorVoteFilters({ result: "pass" }).filters.result).toBe("pass");
  });

  it("starts again at the first page on any change, and keeps the others", () => {
    const f = { ...NO_FLOOR_VOTE_FILTERS, chamber: "lower" as const, result: "pass" as const, q: "budget" };
    expect(floorVotesHref("us", f, { from: "2026-01-01" })).toBe("/votes?state=us&chamber=lower&result=pass&q=budget&from=2026-01-01");
    // All votes is the default and leaves the address; Appointments drops the result it lacks.
    expect(floorVotesHref("us", f, { type: "all" })).toBe("/votes?state=us&chamber=lower&result=pass&q=budget");
    expect(floorVotesHref("us", f, { type: "appointments" })).toBe("/votes?state=us&chamber=lower&type=appointments&q=budget");
    // A new legislature drops the chamber; the same one keeps it.
    expect(floorVotesHref("us", f, { state: "wa" })).toBe("/votes?state=wa&result=pass&q=budget");
    expect(floorVotesHref("us", f, { state: "us" })).toBe("/votes?state=us&chamber=lower&result=pass&q=budget");
    expect(floorVotesHref(undefined, NO_FLOOR_VOTE_FILTERS, {})).toBe("/votes");
    expect(hasFloorVoteFilters(NO_FLOOR_VOTE_FILTERS)).toBe(false);
    expect(hasFloorVoteFilters({ ...NO_FLOOR_VOTE_FILTERS, kind: "appointments" })).toBe(true);
  });
});

/** A client that answers the list's reads and records every statement it saw. */
function fakeClient(appointments: boolean, chambers = 1, nominations: string[] = []) {
  const seen: { sql: string; params: unknown[] }[] = [];
  const client = {
    query: async (sql: string, params: unknown[] = []) => {
      seen.push({ sql, params });
      if (/select id from core\.chambers/.test(sql)) return { rows: Array.from({ length: chambers }, (_, i) => ({ id: `wa-${i}` })) };
      if (/select id from core\.bills/.test(sql)) return { rows: appointments ? [{ id: "appointment-bill" }] : [] };
      if (/count\(\*\)/.test(sql)) return { rows: [{ n: 120 }] };
      if (/^select v\.id from core\.votes v\s+where v\.chamber_id = any/.test(sql)) return { rows: nominations.map((id) => ({ id })) };
      return { rows: [] };
    },
  } as unknown as ClientBase;
  return { client, seen };
}

describe("the list's SQL", () => {
  it("numbers each filter's value after the chambers and the appointment bills", async () => {
    const { client, seen } = fakeClient(true);
    await floorVotePage(client, "wa", { result: "fail", from: "2026-01-01", to: "2026-03-31", page: 2 });
    const count = seen.find((s) => /count\(\*\)/.test(s.sql))!;
    expect(count.sql).toContain("(v.bill_id is null or not (v.bill_id = any($2::uuid[])))");
    expect(count.sql).toContain("v.result = $3");
    expect(count.sql).toContain("v.voted_on >= $4::date");
    expect(count.sql).toContain("v.voted_on <= $5::date");
    expect(count.params).toEqual(["wa-0", ["appointment-bill"], "fail", "2026-01-01", "2026-03-31"]);
    const page = seen.at(-1)!;
    expect(page.sql).toContain("limit $6 offset $7");
    expect(page.params).toEqual(["wa-0", ["appointment-bill"], "fail", "2026-01-01", "2026-03-31", 50, 50]);
  });

  it("matches search words in the motion or the roll call's bill, with LIKE's wildcards as plain text", async () => {
    const { client, seen } = fakeClient(false);
    await floorVotePage(client, "wa", { q: "100% _done", abbr: "wa" });
    const count = seen.find((s) => /count\(\*\)/.test(s.sql))!;
    expect(count.sql).toContain("v.motion ilike $2");
    expect(count.params[1]).toBe("%100\\% \\_done%");
    expect(count.sql).toMatch(/exists \(select 1 from core\.bills b join core\.jurisdictions j on j\.id = b\.jurisdiction_id\s+where b\.id = v\.bill_id and \(b\.search @@ websearch_to_tsquery\('english', \$3\)/);
    expect(count.params[2]).toBe("100% _done");
  });

  it("finds a bill by its number on the key, so ESSB 5001 finds SB 5001 (rule 6)", async () => {
    const { client, seen } = fakeClient(false);
    await floorVotePage(client, "wa", { q: "ESSB 5001", abbr: "wa" });
    const count = seen.find((s) => /count\(\*\)/.test(s.sql))!;
    expect(count.sql).toContain("j.abbr = 'wa' and b.bill_type =");
    expect(count.params).toContain(5001);
  });

  it("filters each chamber's own walk of the index, so two chambers page as one", async () => {
    const { client, seen } = fakeClient(false, 2);
    await floorVotePage(client, "wa", { result: "pass" });
    const page = seen.at(-1)!;
    expect(page.sql).toMatch(/where v\.chamber_id = ch\.chamber_id and [\s\S]* and true and v\.result = \$2\s+order by/);
    expect(page.sql).toContain("limit ($3::bigint + $4::bigint)");
    expect(page.params).toEqual([["wa-0", "wa-1"], "pass", 50, 0]);
  });
});

describe("appointments and nominations (decision 0768)", () => {
  const NOMINATION = "(v.bill_id is null and v.motion ~* '^on the nomination|\\mPN ?[0-9]')";

  it("reads appointment and nomination records, so Mississippi's nominations count", async () => {
    const { client, seen } = fakeClient(true);
    await floorVotePage(client, "ms", { kind: "appointments" });
    expect(seen.find((s) => /from core\.bills/.test(s.sql))!.sql).toContain("classification && array['appointment', 'nomination']");
  });

  it("reads the nomination votes with no record as a list of ids", async () => {
    const { client, seen } = fakeClient(false, 1, ["nom-1"]);
    await floorVotePage(client, "us", {});
    const probe = seen.find((s) => /^select v\.id from core\.votes v/.test(s.sql))!;
    expect(probe.sql).toContain(NOMINATION);
    expect(probe.params).toEqual([["wa-0"]]);
  });

  it("lists a vote on a record or a nomination vote with no record, as Congress stores the Senate's", async () => {
    const both = fakeClient(true, 1, ["nom-1"]);
    await floorVotePage(both.client, "ms", { kind: "appointments" });
    expect(both.seen.find((s) => /count\(\*\)/.test(s.sql))!.sql).toContain("(v.bill_id = any($2::uuid[]) or v.id = any($3::uuid[]))");
    const congress = fakeClient(false, 1, ["nom-1"]);
    await floorVotePage(congress.client, "us", { kind: "appointments" });
    const count = congress.seen.find((s) => /count\(\*\)/.test(s.sql))!;
    expect(count.sql).toContain("and v.id = any($2::uuid[])");
    expect(count.params).toEqual(["wa-0", ["nom-1"]]);
    const none = fakeClient(false);
    await floorVotePage(none.client, "pa", { kind: "appointments" });
    expect(none.seen.find((s) => /count\(\*\)/.test(s.sql))!.sql).toContain("and false");
  });

  it("leaves both out of the default list by id, which the floor roll call index holds", async () => {
    const { client, seen } = fakeClient(true, 1, ["nom-1"]);
    await floorVotePage(client, "us", {});
    const count = seen.find((s) => /count\(\*\)/.test(s.sql))!;
    expect(count.sql).toContain("(v.bill_id is null or not (v.bill_id = any($2::uuid[]))) and not (v.id = any($3::uuid[]))");
    expect(count.sql).not.toContain("v.motion ~*");
  });

  it("asks whether the legislature has any, from the records' votes or a nomination with no record", async () => {
    const seen: string[] = [];
    const client = {
      query: async (sql: string) => {
        seen.push(sql);
        return /exists/.test(sql) ? { rows: [{ any: false }] } : { rows: [] };
      },
    } as unknown as ClientBase;
    expect(await hasAppointmentVotes(client, "pa")).toBe(false);
    const probe = seen.find((s) => /exists/.test(s))!;
    expect(probe).toContain("v.bill_id = any($2::uuid[])");
    expect(probe).toContain(NOMINATION);
  });

  it("leaves out the Vote type control where there is none, and shows every vote", async () => {
    rec.extra = { appointments: false, kind: "all" };
    const html = await render({ state: "us", type: "appointments" });
    expect(html).not.toContain('<span class="label">Vote type</span>');
    expect(html).toContain("2 floor roll calls in Congress.");
  });

  it("calls them nominations in Congress, with the PN number and Confirmed", async () => {
    rec.extra = { appointments: true, kind: "appointments" };
    rec.rows = [
      row(1, "Senate", { motion: "On the Nomination PN1078-12", motionKind: "other", billPath: null, billIdentifier: null }),
      row(2, "Senate", { motion: "On the Cloture Motion PN1078-12", motionKind: "cloture", billPath: null, billIdentifier: null }),
    ];
    const html = await render({ state: "us", type: "appointments" });
    expect(html).toContain('href="/votes?state=us&amp;type=appointments">Nominations</a>');
    expect(html).toContain("2 nomination floor roll calls in Congress.");
    expect(html).toContain('<span class="note">Nomination PN1078-12</span>');
    expect(html).toContain('<span class="result-ok">Confirmed</span>');
    // The cloture vote keeps its own words.
    expect(html).toContain('<span class="result-ok">Passed</span>');
  });

  it("says Confirmed for a vote on an appointment record with a stored result", async () => {
    rec.extra = { appointments: true, kind: "appointments" };
    rec.rows = [row(1, "Senate", { motion: "Confirm the nomination", motionKind: "other", appointment: true, billIdentifier: "Nomination MS 12" })];
    const html = await render({ state: "us", type: "appointments" });
    expect(html).toContain('<span class="result-ok">Confirmed</span>');
  });

  it("wraps a long record label in the bill column and keeps a result word whole", () => {
    const css = read("app/styles/votes.css");
    expect(css).toContain(".t.floor-votes .col-bill .bill-no { white-space: normal; }");
    expect(css).toContain(".t.floor-votes .col-result > span { white-space: nowrap; }");
  });
});

describe("the page", () => {
  it("lays out the search, the filter column, and the list as Bills and Hearings do", async () => {
    const html = await render({ state: "us" });
    expect(html).toContain("<h1>Congress floor votes</h1>");
    expect(html).toMatch(
      /<div class="bill-browse vote-browse"><form id="floor-vote-filters" class="bill-filter-form"[^>]*><div class="row bill-search">[\s\S]*<details class="bill-fold"[\s\S]*<\/form><section class="list-panel"/,
    );
    for (const label of ["Legislature", "Chamber", "Vote type", "Result"]) expect(html).toContain(`<span class="label">${label}</span>`);
    expect(html).toContain('<label class="label" for="floor-vote-from">Dates voted</label>');
    // The switch and the rows name the chamber as Bills and Hearings do.
    expect(html).toContain('href="/votes?state=us&amp;chamber=lower">House</a>');
    expect(html).toContain('<td role="cell" class="col-chamber">House</td>');
    expect(html).not.toContain("House of Representatives</td>");
    expect(html).toContain('<p id="floor-vote-summary" class="list-summary" aria-live="polite">2 floor roll calls in Congress. </p>');
    expect(html).not.toContain("Clear filters");
    // The header no longer carries the legislature switch: it is a filter now.
    expect(html).not.toMatch(/<div class="head">[\s\S]*data-legislature-switch[\s\S]*<div class="bill-browse/);
  });

  it("says what narrows the list, with a link to clear it", async () => {
    const html = await render({ state: "us", chamber: "upper", result: "fail", from: "2026-12-01", to: "2026-12-12" });
    expect(html).toContain("2 floor roll calls in the Senate, failed or not adopted, Dec 1, 2026 to Dec 12, 2026.");
    expect(html).toMatch(/<a class="k-quiet" data-keep-scroll="" href="\/votes\?state=us">Clear filters<\/a>/);
  });

  it("keeps the shared cache key of the plain list, and adds the filters only when set", async () => {
    await render({ state: "us" });
    expect(rec.keys).toContainEqual(["floor-votes", "us", null, 1]);
    rec.keys = [];
    await render({ state: "us", result: "pass", from: "2026-12-01" });
    expect(rec.keys).toContainEqual(["floor-votes", "us", null, 1, "n", "pass", "2026-12-01", null]);
  });

  it("reads a search straight from the database, never through the shared cache", async () => {
    await render({ state: "us", q: "budget" });
    expect(rec.publicReads).toBe(1);
    expect(rec.keys.filter((k) => k[0] === "floor-votes")).toEqual([]);
  });

  it("says when nothing matches the filters", async () => {
    rec.rows = [];
    const html = await render({ state: "us", q: "zzz" });
    expect(html).toContain("No floor roll calls match these filters.");
    expect(html).toContain("No floor roll calls in Congress, matching &quot;zzz&quot;.");
  });
});

describe("Floor votes in the Law menu, the site Menu, and on the Law page", () => {
  it("is a card in the Law popover, which marks Law current on /votes", async () => {
    const { PUBLIC_NAV } = await import("@/components/PublicNav");
    const law = PUBLIC_NAV.find((entry) => entry.kind === "group" && entry.label === "Law");
    expect(law?.kind).toBe("group");
    if (law?.kind !== "group") return;
    expect(law.items).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ href: "/votes", label: "Floor votes" }),
      ]),
    );
    const group = read("components/NavGroup.tsx");
    expect(group).toContain("split(/[?#]/)");
    expect(group).toContain('"aria-current": active');
  });

  it("sits in the Law group in the Menu and stays out of the top row", async () => {
    const { PUBLIC_NAV, menuSections } = await import("@/components/PublicNav");
    // Top-level row: Home, Legislators, Law, Explore, For organizations; Floor votes is a Law page.
    // K-941 added Rules to the group.
    expect(PUBLIC_NAV.filter((entry) => entry.kind === "link").map((entry) => entry.href)).toEqual([
      "/",
      "/for-organizations",
    ]);
    const law = PUBLIC_NAV.find((entry) => entry.kind === "group" && entry.label === "Law");
    if (law?.kind !== "group") throw new Error("missing Law group");
    expect(law.items.map((item) => item.label)).toEqual(["Bills", "Floor votes", "Hearings", "Orders", "Statutes", "Rules", "Lobbying"]);
    const menu = menuSections().find((section) => section.heading === "Law");
    expect(menu?.items.map(([href]) => href)).toContain("/votes");
  });

  it("has its own section on the Law page, with figures read by index probes", () => {
    const law = read("app/(public)/law/page.tsx");
    expect(law).toContain('<Link href="/votes">Floor votes</Link>');
    expect(law).toContain("hub.votes.legislatures");
    const hub = read("lib/data/lawHub.ts");
    expect(hub).toContain("cross join lateral");
    expect(hub).toContain("order by ${FLOOR_ORDER} limit 1");
    // The cached hub has a new shape, so it has a new key on both pages that read it.
    expect(law).toContain('["law", "hub-v3"]');
    expect(read("app/(public)/dashboards/(index)/page.tsx")).toContain('["law", "hub-v3"]');
  });

  it("spans an odd last card across the popover's two columns", () => {
    expect(siteCss()).toContain(".law-nav-grid > li:last-child:nth-child(odd) { grid-column: 1 / -1; }");
  });
});

describe("the stylesheet", () => {
  const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
  it("gives every filter label one size, line, and gap, so fields side by side line up", () => {
    expect(css).toContain(
      ".filter-fields .field > :is(.label, .label-inline) { display: block; margin: 0 0 6px; font-size: var(--text-small); font-weight: 500; line-height: 1.2; color: var(--ink-2); }",
    );
  });

  it("drops the desktop widths and cell padding from the phone's stacked rows", () => {
    expect(css).toMatch(/@media \(max-width: 900px\) \{[^@]*\.floor-votes-page \.t\.floor-votes td \{ width: auto; padding: 0; \}/);
  });
});
