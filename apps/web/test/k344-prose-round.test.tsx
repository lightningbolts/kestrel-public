// K-344 (decision 0416): the prose writer's wording for this round's labels and sentences, each
// where it belongs. The comparison's first line, the workspace bill page's public link, the vote
// panel's link on a committee vote, the national table's Puerto Rico and Rising topic cells, the
// bill list sentence for Nebraska and D.C. and without a session, the Congress summary's source,
// the dashboards' final passage chart and pace clause, the account page's notes, and the MCP
// usage line.
import { renderToStaticMarkup } from "react-dom/server";
import type { ReactNode } from "react";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (url: string) => {
    throw new Error(`redirect:${url}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/link", () => ({
  default: ({ href, children, prefetch: _p, ...rest }: { href: string; children: ReactNode; prefetch?: boolean }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
  useLinkStatus: () => ({ pending: false }),
}));
// A prefetch: the page reads and records nothing.
vi.mock("next/headers", () => ({
  headers: async () => new Headers({ "next-router-prefetch": "1" }),
  cookies: async () => ({ get: () => undefined, getAll: () => [] }),
}));
const session = vi.hoisted(() => ({ userId: null as string | null }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId!,
}));

import { DiffFetch } from "@/components/TextFetch";
import { VotePanel } from "@/components/VotePanel";
import { LegislatureTable } from "@/components/NationalMap";
import { PlainSummaryBox } from "@/components/PlainSummary";
import { AccountPreferences, AccountAlerts, AccountWorkspaces } from "@/components/AccountSections";
import { SummaryPanel } from "@/components/DashboardPanels";
import { McpUsageTable } from "@/app/health/McpUsageTable";
import { NO_FILTERS, filterSentence, type BillFilters } from "@/lib/bill-filters";
import { sourceName } from "@/lib/sources";
import { billPath } from "@/lib/data/public";
import { filterMenus } from "@/lib/data/bill-filters";
import type { Cast, Vote } from "@/lib/data/bills";
import type { Figure, Legislature } from "@/lib/data/dashboards";
import type { Summary, Version } from "@/lib/data/versions";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const text = (html: string) =>
  html
    .replace(/<[^>]+>/g, "")
    .replace(/&quot;/g, '"')
    .replace(/&#x27;/g, "'")
    .replace(/&amp;/g, "&");

describe("the comparison's first line (P1)", () => {
  it("says Kestrel is checking before the server answers, with the official texts", () => {
    const html = renderToStaticMarkup(
      <DiffFetch from={{ id: "a", label: "Original", url: "https://example.test/a.pdf" }} to={{ id: "b", label: "Substitute", url: "https://example.test/b.pdf" }} />,
    );
    expect(text(html)).toContain(
      "Checking for a comparison of Original to Substitute. Until then, read the official texts: Original and Substitute.",
    );
    expect(text(html)).not.toContain("It usually takes under a minute");
  });
});

describe("the vote panel's view link (P5a)", () => {
  const vote: Vote = {
    id: "v1",
    chamberId: "c",
    chamberName: "Senate",
    chamberSeats: 49,
    committeeName: null,
    votedOn: "2027-02-20",
    motion: "Final passage",
    motionKind: "passage",
    threshold: "majority_elected",
    recordKind: "roll_call",
    result: "pass",
    reportedCounts: { aye: 1, nay: 0 },
    countsMatch: true,
    adapter: null,
    asOf: null,
  };
  const casts: Cast[] = [{ voteId: "v1", personId: "p1", name: "Ana Ruiz", position: "aye", party: "Democratic", district: "1" }];

  it("reads Open the full vote on a committee vote", () => {
    const html = renderToStaticMarkup(<VotePanel vote={{ ...vote, committeeName: "Finance" }} casts={casts} chamberHref="/votes/v1" />);
    expect(html).toContain(">Open the full vote</a>");
    expect(html).not.toContain("Committee view");
  });

  it("reads Open the full vote on a floor vote", () => {
    const html = renderToStaticMarkup(<VotePanel vote={vote} casts={casts} chamberHref="/votes/v1" />);
    expect(html).toContain(">Open the full vote</a>");
    expect(html).not.toContain("Chamber view");
  });
});

let seq = 0;
const fig = (measure: string, value: number, extra: Partial<Figure> = {}): Figure & { bills: number } =>
  ({ id: `00000000-0000-0000-0000-${String(++seq).padStart(12, "0")}`, chamberId: null, grp: "", label: "", measure, value, kind: "bills", ord: 0, bills: value, ...extra }) as never;
const row = (abbr: string, over: Partial<Legislature> = {}): Legislature => ({
  abbr,
  name: `State ${abbr}`,
  title: "Legislature",
  kind: "state",
  sessionName: "2027 session",
  computedAt: new Date("2026-11-30T15:00:00Z"),
  sources: [],
  timeZone: "America/Chicago",
  notCurrent: [],
  reasons: {},
  figures: { introduced: fig("introduced", 400), enacted: fig("enacted", 40), enactment_rate: fig("enactment_rate", 10) },
  chambers: [],
  makeup: null,
  representation: {},
  senators: [],
  ...over,
});
function cells(l: Legislature): string[] {
  const html = renderToStaticMarkup(<LegislatureTable rows={[l]} sort="name" dir="asc" />);
  const tr = html.match(new RegExp(`<tr data-abbr="${l.abbr}">([\\s\\S]*?)</tr>`))![1]!;
  return [...tr.matchAll(/<td[^>]*>([\s\S]*?)<\/td>/g)].map((m) => text(m[1]!));
}
// Columns: Legislature, Bills, Enacted, Enactment rate, Acted on, Actions a week, Median days,
// Bipartisan share, Rising topic, Residents per seat, Session, Source.
const BIPARTISAN = 7;
const TOPIC = 8;

describe("the Every legislature table (P8a, P18)", () => {
  it("says Puerto Rico has no Democrats or Republicans in the bipartisan cell", () => {
    const pr = row("pr", {
      reasons: { bipartisan_share: "no_major_parties" } as Legislature["reasons"],
      chambers: [{ id: "pr-lower", name: "House", seats: [{ grp: "PNP", value: 30 } as never] } as never],
    });
    expect(cells(pr)[BIPARTISAN]).toBe("No Democrats or Republicans");
  });

  it("says No rising topic for a loaded row without one, and shows a stored topic", () => {
    expect(cells(row("ks"))[TOPIC]).toBe("No rising topic");
    const withTopic = row("ks", { figures: { ...row("ks").figures, top_topic: fig("top_topic", 3, { label: "Housing", kind: "points" } as never) } });
    expect(cells(withTopic)[TOPIC]).toContain("Housing");
  });
});

describe("the bill list sentence (P10, P14a, P14b, P17)", () => {
  const f = (over: Partial<BillFilters>): BillFilters => ({ ...NO_FILTERS, ...over });

  it("names Nebraska's one chamber for final passage", () => {
    const s = filterSentence(f({ abbrs: ["ne"], stages: ["passed_both"] }), { legislatures: ["Nebraska"], sole: "Legislature" }, null);
    expect(s).toContain("Nebraska bills that passed the Legislature");
    expect(s).not.toContain("both chambers");
  });

  it("sends a D.C. bill to the Mayor", () => {
    const s = filterSentence(f({ abbrs: ["dc"], stages: ["to_executive"] }), { legislatures: ["District of Columbia"], sole: "Council" }, null);
    expect(s).toContain("sent to the Mayor");
    expect(s).not.toContain("governor");
  });

  it("keeps both chambers for a two-chamber legislature", () => {
    const s = filterSentence(f({ abbrs: ["wa"], stages: ["passed_both"] }), { legislatures: ["Washington"] }, null);
    expect(s).toContain("that passed both chambers");
  });

  it("says the total is across all stored sessions only when no session is chosen", () => {
    expect(filterSentence(f({ abbrs: ["wa"] }), { legislatures: ["Washington"] }, 312)).toMatch(/ 312 bills across all stored sessions\.$/);
    const one = filterSentence(f({ abbrs: ["wa"], session: "2025-2026" }), { legislatures: ["Washington"], session: "2025-26 session" }, 312);
    expect(one).toMatch(/ 312 bills\.$/);
    expect(one).not.toContain("across all stored sessions");
  });

  it("says Democratic and Republican sponsors", () => {
    expect(filterSentence(f({ bipartisan: true }), {}, null)).toContain("with Democratic and Republican sponsors");
  });
});

describe("the summary's source (P2, P15)", () => {
  const version = { id: "v", label: "Introduced", versionDate: "2027-01-03", url: null } as unknown as Version;
  const summary = { versionId: "v", style: "plain", body: "Funds roads.", model: "a model", createdAt: "2027-01-05T15:00:00Z", sentences: null } as unknown as Summary;

  it("cites govinfo for a Congress bill and the Legislature's website otherwise", () => {
    const us = text(renderToStaticMarkup(<PlainSummaryBox version={version} summary={summary} abbr="us" timeZone="America/New_York" />));
    expect(us).toContain("Kestrel's summary job, from the bill text on govinfo");
    const wa = text(renderToStaticMarkup(<PlainSummaryBox version={version} summary={summary} abbr="wa" timeZone="America/Los_Angeles" />));
    expect(wa).toContain("Kestrel's summary job, from the bill text on the Legislature's website");
    expect(sourceName("bill-text-us")).toBe("the bill text on govinfo");
  });
});

describe("the dashboard summary's pace (P16)", () => {
  it("says the actions a week count every session", () => {
    const panel = {
      panel: "summary",
      computedAt: new Date("2026-11-30T15:00:00Z"),
      facts: {},
      sources: [],
      timeZone: "America/Chicago",
      figures: [fig("introduced", 400), fig("actions_per_week", 12, { kind: "count" } as never)],
    };
    const html = renderToStaticMarkup(<SummaryPanel panel={panel as never} chambers={[]} />);
    expect(text(html)).toContain("a week over the last four weeks, across all sessions.");
  });
});

describe("the account page's notes (P9a, P9b, P9c)", () => {
  it("says where to go without a workspace", () => {
    expect(text(renderToStaticMarkup(<AccountWorkspaces workspaces={[]} />))).toContain(
      "You are not in a workspace yet. Go to Your workspaces to accept an invitation, join a workspace, or create one.",
    );
  });
  it("explains the preference and where alerts are set", () => {
    expect(text(renderToStaticMarkup(<AccountPreferences billOpen="page" />))).toContain(
      "Saved to your account across browsers; changing it here or in the footer updates both.",
    );
    const alerts = renderToStaticMarkup(
      <AccountAlerts workspaces={[{ slug: "a", name: "A", role: "owner", plan: "free", alertsOn: 1, alertsPaused: 0 } as never]} />,
    );
    expect(text(alerts)).toContain("Alerts are set in each workspace.");
  });
});

describe("the MCP usage line (P7)", () => {
  const zero = new Proxy({}, { get: () => 0 });
  it("names the daily assistant call counts", () => {
    const html = renderToStaticMarkup(<McpUsageTable usage={{ day: "2026-11-30", byTier: zero, byTool: zero, freeCalls: 0, freeFromCache: 0 } as never} />);
    expect(text(html)).toContain("From Kestrel's daily assistant call counts, which are close but not exact.");
    expect(html).not.toContain("Workers KV");
  });
});

describe("with the database", () => {
  const t = tag();
  const slug = `k344-${t}`;
  let core: Core;
  let ne: string;

  beforeAll(async () => {
    core = await makeCore(t);
    const user = await makeUser(t, "Kim");
    session.userId = user.id;
    await makeWorkspace(user.id, slug, "K-344 firm");
    ne = `ocd-jurisdiction/test:k344-${t}/government`;
    const c = await admin();
    try {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'city', $2, $3, 'America/Chicago', 'Test Unicameral')`,
        [ne, `Uni ${t}`, `u${t}`],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
         values ($1, $2, 'unicameral', 'Legislature', 'Senator', 49)`,
        [`k344-${t}-legislature`, ne],
      );
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    const c = await admin();
    try {
      await c.query("delete from core.chambers where jurisdiction_id = $1", [ne]);
      await c.query("delete from core.jurisdictions where id = $1", [ne]);
    } finally {
      await c.end();
    }
    await cleanup(t);
  });

  it("links the workspace bill page to the bill's public page (P4)", async () => {
    const bill = core.bills[0]!;
    const { default: BillPage } = await import("@/app/w/[ws]/bills/[id]/page");
    const html = renderToStaticMarkup(
      await BillPage({ params: Promise.resolve({ ws: slug, id: bill.id }), searchParams: Promise.resolve({}) }),
    );
    const path = billPath(`t${t}`, "2027-2028", "HB", 1);
    expect(path).toBe(`/bills/t${t}/2027-2028/hb-1`);
    expect(html).toContain(`<a href="${path}">Public page for ${bill.identifier}</a>`);
  });

  it("gives a one-chamber legislature's menus its chamber's name (P14a)", async () => {
    const c = await admin();
    try {
      const menus = await filterMenus(c, { id: ne, abbr: `u${t}`, name: `Uni ${t}`, legislatureName: "Test Unicameral", timezone: "America/Chicago" });
      expect(menus.sole).toBe("Legislature");
      expect(menus.chambers).toEqual([]);
      const two = await filterMenus(c, { id: core.jurisdictionId, abbr: `t${t}`, name: `Test ${t}`, legislatureName: "Test Legislature", timezone: "America/Los_Angeles" });
      expect(two.sole).toBeNull();
      expect(two.chambers.map((x) => x.kind)).toEqual(["lower", "upper"]);
    } finally {
      await c.end();
    }
  });
});
