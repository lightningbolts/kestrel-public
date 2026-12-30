// K-383 (decision 0454): the workspace's other pages in the redesign's look. They have no board of
// their own, so they take the Workspace boards' frame (K-382's .ws-area). The pages render from the
// local database as their owner sees them; the tests check that each page sits in the area, its
// headings and their order, each dashboard panel's head and source line, and every control the page
// had before. No board gives these pages words, so their wording is today's, checked exactly.
import type { ReactElement, ReactNode } from "react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode; prefetch?: unknown; scroll?: unknown }) => (
    <a href={href} {...{ ...rest, prefetch: undefined, scroll: undefined }}>
      {children}
    </a>
  ),
  useLinkStatus: () => ({ pending: false }),
}));
vi.mock("next/navigation", () => ({
  notFound: () => { throw new Error("notFound"); },
  redirect: (url: string) => { throw new Error(`redirect:${url}`); },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {}, prefetch: () => {} }),
  usePathname: () => "/w",
  useSearchParams: () => new URLSearchParams(),
  useSelectedLayoutSegment: () => null,
}));
vi.mock("next/cache", () => ({ revalidatePath: () => {}, revalidateTag: () => {} }));
vi.mock("next/headers", () => ({
  headers: async () => new Headers({ "next-router-prefetch": "1" }),
  cookies: async () => ({ get: () => undefined, getAll: () => [], has: () => false }),
}));
const session = vi.hoisted(() => ({ userId: null as string | null }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId!,
  verifiedAccount: async () => null,
}));

import { inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { addEntry } from "@/lib/data/lobbying";
import { setPosition } from "@/lib/data/positions";
import { recordView } from "@/lib/data/views";
import { PANELS } from "@/lib/data/insights";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k383-${t}`;
let core: Core;
let owner: { id: string };
let wsId: string;
let draftId = "";
let c1 = "";
let c2 = "";

async function sql(text: string, values: unknown[] = []) {
  const c = await admin();
  try { return (await c.query(text, values)).rows; } finally { await c.end(); }
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Olive Owner");
  wsId = await makeWorkspace(owner.id, slug, "Harbor Strategies");
  await sql("update app.workspaces set plan = 'firm' where id = $1", [wsId]);
  const [b1, b2, b3] = core.bills.map((b) => b.id);
  await inWorkspace(owner.id, slug, async (tx) => {
    c1 = await addClient(tx, "Tenants Union");
    c2 = await addClient(tx, "Water District");
    const l1 = await createList(tx, "Tenant bills", c1);
    const l2 = await createList(tx, "Water bills", c2);
    await addBills(tx, l1, core.jurisdictionId, "HB 1, HB 2");
    await addBills(tx, l2, core.jurisdictionId, "HB 2, HB 3");
  });
  await inWorkspace(owner.id, slug, async (tx) => {
    await setPosition(tx, b2!, c1, { grade: "support", reason: "Protects renters", condition: null, draftId: null, tags: [], notes: null });
    await setPosition(tx, b2!, c2, { grade: "oppose", reason: null, condition: null, draftId: null, tags: [], notes: null });
    await recordView(tx, b1!, "workspace");
    await recordView(tx, b2!, "workspace");
    await addEntry(tx, { lobbyistId: owner.id, activityOn: "2027-02-03", clientId: c1, contact: "Rep. Moreno", bill: "HB 1", jurisdictionId: core.jurisdictionId, subject: "Tenant protections" });
    await addEntry(tx, { lobbyistId: owner.id, activityOn: "2027-02-04", clientId: c1, expenseKind: "entertainment", amountCents: 6000, description: "Coffee" });
  });
  const AS_OF = "2027-02-21T16:00:00Z";
  const src = JSON.stringify([{ adapter: "wa-wslws", as_of: AS_OF }]);
  for (const client of [null, c1, c2]) {
    const bills = client === c2 ? [b2, b3] : client === c1 ? [b1, b2] : [b1, b2, b3];
    await sql(
      `insert into app.ws_pipeline (workspace_id, client_id, stage, position, bill_count, moved_this_week, refreshed_at, bill_ids, moved_bill_ids)
       values ($1, $2, 'passed_origin', 'support', $3, 1, $4, $5::uuid[], $6::uuid[])`,
      [wsId, client, bills.length, AS_OF, bills, [b1]],
    ).catch((e) => console.log("pipeline", e.message));
    const rows: Record<string, unknown[]> = {
      this_week: [{ kind: "cutoff", on: "2027-02-24", label: "House fiscal committee cutoff", url: null, bill_ids: bills }],
      scoreboard: [{ position: "support", bill_ids: bills, moved_bill_ids: [b1] }],
      states: [{ abbr: "wa", name: "Washington", position: "support", bill_ids: bills, moved_bill_ids: [b1] }],
      stale: [{ bill_id: b3, identifier: "HB 3", title: "Concerning school levies", stage: "passed_origin", position: "support", last_action_on: "2027-01-20", days: 32 }],
    };
    for (const panel of PANELS) {
      await sql(
        `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at) values ($1, $2, $3, $4::jsonb, $5::jsonb, $6)`,
        [wsId, client, panel, JSON.stringify(rows[panel] ?? []), src, AS_OF],
      ).catch((e) => console.log("panel", panel, e.message));
    }
  }
  const d = await sql(
    `insert into app.amendment_drafts (workspace_id, bill_version_id, client_id, title, author_id) values ($1, $2, $3, 'Strike the sunset clause', $4) returning id`,
    [wsId, core.versionId, c1, owner.id],
  );
  draftId = d[0].id;
  await sql(`insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values ('zq-legislature', $1, 'unicameral', 'House', 'Representative', 98) on conflict do nothing`, [core.jurisdictionId]);
  await sql("update core.votes set chamber_id = 'zq-legislature' where id = $1", [core.voteId]);
});

afterAll(async () => {
  await sql("update core.votes set chamber_id = $1 where id = $2", [core.lower, core.voteId]).catch(() => null);
  await sql("delete from core.chambers where id = 'zq-legislature'").catch(() => null);
  await sql("delete from app.amendment_drafts where workspace_id = $1", [wsId]).catch(() => null);
  await cleanup(t);
});

type Page = (props: { params: Promise<Record<string, string>>; searchParams: Promise<Record<string, string>> }) => Promise<ReactElement>;

async function render(path: string, params: Record<string, string> = {}, query: Record<string, string> = {}) {
  session.userId = owner.id;
  const { default: P } = (await import(path)) as { default: Page };
  return renderToStaticMarkup(await P({ params: Promise.resolve({ ws: slug, ...params }), searchParams: Promise.resolve(query) }));
}

type Layout = (props: { children: ReactNode; params: Promise<Record<string, string>> }) => Promise<ReactElement>;

/**
 * A settings tab inside the settings layout, which draws the head and the tab row for every tab
 * (K-627, decision 0651), as Next.js renders it.
 */
async function framed(path: string, params: Record<string, string> = {}, query: Record<string, string> = {}) {
  session.userId = owner.id;
  const { default: P } = (await import(path)) as { default: Page };
  const { default: L } = (await import("@/app/w/[ws]/settings/layout")) as unknown as { default: Layout };
  const page = await P({ params: Promise.resolve({ ws: slug, ...params }), searchParams: Promise.resolve(query) });
  return renderToStaticMarkup(await L({ children: page, params: Promise.resolve({ ws: slug }) }));
}

/** The text of every h1 to h3, in document order, each with its level. */
const headings = (markup: string) =>
  [...markup.matchAll(/<h([1-3])[^>]*>([\s\S]*?)<\/h\1>/g)].map((m) => `h${m[1]} ${m[2]!.replace(/<[^>]+>/g, "")}`);
/** Each section of the dashboard that is a panel: its markup up to the next panel. */
const panels = (markup: string) => markup.split('<section class="section panel"').slice(1);

describe("every page sits in the workspace area", () => {
  const pages: [string, string, Record<string, string>, Record<string, string>?][] = [
    ["ws-insights", "@/app/w/[ws]/insights/page", {}],
    ["ws-insights", "@/app/w/[ws]/insights/fiscal/page", {}],
    ["ws-insights", "@/app/w/[ws]/insights/fiscal/notes/page", {}],
    ["ws-insights", "@/app/w/[ws]/insights/bills/page", {}, { panel: "pipeline", stage: "passed_origin", position: "support" }],
    ["ws-drafts", "@/app/w/[ws]/drafts/(index)/page", {}],
    ["ws-settings", "@/app/w/[ws]/settings/page", {}],
    ["ws-settings", "@/app/w/[ws]/settings/alerts/page", {}],
    ["ws-settings", "@/app/w/[ws]/settings/slack/page", {}],
    ["ws-reports", "@/app/w/[ws]/reports/(index)/page", {}],
    ["ws-lobbying", "@/app/w/[ws]/lobbying/page", {}, { period: "2027-02" }],
    ["ws-lobbying", "@/app/w/[ws]/lobbying/firm/page", {}, { period: "2027-02" }],
    ["ws-conflicts", "@/app/w/[ws]/conflicts/page", {}],
    ["ws-history", "@/app/w/[ws]/history/page", {}],
    ["ws-alert-coverage", "@/app/w/[ws]/alerts/coverage/page", {}],
    ["ws-attention", "@/app/w/[ws]/attention/page", {}],
    ["ws-people", "@/app/w/[ws]/people/page", {}],
  ];
  for (const [cls, path, params, query] of pages) {
    it(`${path.replace("@/app/w/[ws]/", "")} renders inside .ws-area.${cls}`, async () => {
      const html = await (path.includes("/settings/") ? framed : render)(path, params, query);
      expect(html).toContain(`<div class="ws-area ${cls}">`);
      // The area is the page's last block, right inside the page frame, so the area's padding applies.
      expect(html).toMatch(new RegExp(`<div class="ws-area ${cls}">[\\s\\S]*</div></main>(<script>[\\s\\S]*</script>)?$`));
    });
  }

  it("draws a draft, a vote, and a chamber inside the area", async () => {
    expect(await render("@/app/w/[ws]/drafts/[id]/page", { id: draftId })).toContain('<div class="ws-area ws-draft">');
    expect(await render("@/app/w/[ws]/votes/[id]/page", { id: core.voteId })).toContain('<div class="ws-area ws-vote">');
    expect(await render("@/app/w/[ws]/chambers/[id]/page", { id: "zq-legislature" })).toContain('<div class="ws-area ws-chamber">');
  });
});

describe("the workspace dashboard (the State board's panels)", () => {
  // K-1063 (decision 0927): a panel with no rows is a line under "Nothing to report".
  it("keeps every panel in today's order under the page title", async () => {
    const hs = headings(await render("@/app/w/[ws]/insights/page")).filter((h) => !h.startsWith("h3"));
    expect(hs).toEqual([
      "h1 Dashboard",
      "h2 Needs attention",
      "h2 This week",
      "h2 Your bills by district",
      "h2 Team this week",
      "h2 Pipeline over time",
      "h2 Pipeline",
      "h2 Ask AI",
      "h2 Fiscal roll-up",
      "h2 Stale bills",
      "h2 Nothing to report",
    ]);
  });

  it("heads each panel with the board's head and its note, and ends it with its source line", async () => {
    const ps = panels(await render("@/app/w/[ws]/insights/page"));
    expect(ps.length).toBe(8);
    // The empty panels' one panel has a line for each and no note (K-1063).
    const quiet = ps.pop()!;
    expect([...quiet.matchAll(/data-quiet="(\w+)"/g)].map((m) => m[1])).toEqual(["cutoffs", "votes", "sponsors", "allies"]);
    expect(quiet).toMatch(/<p class="source">(<span>)?As of /);
    for (const p of ps) {
      expect(p).toMatch(/^ data-panel="\w+" aria-labelledby="panel-\w+"><div class="section-head k-head"><h2 id="panel-\w+">[^<]+<\/h2><span class="note">[^<]+<\/span><\/div>/);
      expect(p).toMatch(/<p class="source">(<span>)?(As of |Source: |Not counted yet)/);
    }
    expect(ps[0]).toContain('<span class="note">What needs you now</span>');
    expect(ps[0]!.replace(/<[^>]+>/g, "")).toContain("As of Feb 21, 2027, 8:00 AM PST, from Washington Legislative Web Services.");
    // "Updated" is said once, in the page head (K-600, audit W12).
    expect((await render("@/app/w/[ws]/insights/page")).match(/Updated /g)).toHaveLength(1);
  });

  it("keeps the client switch and every count's link to the bills behind it", async () => {
    const html = await render("@/app/w/[ws]/insights/page");
    expect(html).toContain('<div class="view-switch" data-client-filter="">');
    for (const c of ["All clients", "Tenants Union", "Water District"]) expect(html).toContain(`>${c}</a>`);
    expect(html).toMatch(/<a href="\/w\/[^"]+\/insights\/bills\?panel=pipeline&amp;stage=passed_origin&amp;position=support[^"]*" class="fig">3<\/a>/);
  });

  it("heads the fiscal roll-up the same way", async () => {
    const html = await render("@/app/w/[ws]/insights/fiscal/page");
    expect(html).toContain('<div class="section-head k-head"><h2 id="fiscal-head">');
  });
});

describe("settings, reports, and the lobbying log", () => {
  it("keeps the settings tabs, every section in order, and each form's button", async () => {
    const html = await framed("@/app/w/[ws]/settings/page");
    expect(headings(html)).toEqual([
      "h1 Members and settings",
      "h2 People with access",
      "h2 Invite by email",
      "h2 Waiting for a reply",
      "h2 Join by email domain",
    ]);
    expect(html).toContain('<nav aria-label="Settings" class="glide-group settings-tabs">');
    expect(html).toContain(">Send invitations</button>");
    // Clients and Plan and billing have their own tabs (K-600, audit W22).
    for (const tab of ["Members", "Clients", "Plan and billing"]) expect(html).toContain(`>${tab}</a>`);
    // The head is the settings frame's for every tab (K-627, decision 0651).
    const clients = await framed("@/app/w/[ws]/settings/clients/page");
    expect(headings(clients)).toEqual(["h1 Members and settings", "h2 Clients"]);
    expect(clients).toContain(">Add client</button>");
    // The Clients table keeps its New client row inside the same block.
    expect(clients).toMatch(/<\/table><div class="box-foot"><form[^>]*>[\s\S]*New client/);
    expect(headings(await framed("@/app/w/[ws]/settings/billing/page"))).toEqual(["h1 Members and settings", "h2 Plan and billing"]);
  });

  it("keeps Your alerts and Slack under the same tabs", async () => {
    expect(headings(await framed("@/app/w/[ws]/settings/alerts/page"))).toEqual(["h1 Members and settings", "h2 Coverage and delivery", "h2 Topic alerts", "h2 Lists", "h2 Bills", "h2 Followed legislators", "h2 Followed rules and organizations", "h2 Your calendar of tracked hearings"]);
    expect(headings(await framed("@/app/w/[ws]/settings/slack/page"))).toEqual(["h1 Members and settings", "h2 Channels", "h2 Connect a channel"]);
  });

  it("keeps the reports page's sections and Save report", async () => {
    const html = await render("@/app/w/[ws]/reports/(index)/page");
    expect(headings(html)).toEqual(["h1 Reports", "h2 Saved reports", "h2 Save a report"]);
    expect(html).toContain(">Save report</button>");
  });

  it("keeps the lobbying log's sections, the lobbyist menu, Carry forward, and Add an entry", async () => {
    const html = await render("@/app/w/[ws]/lobbying/page", {}, { period: "2027-02" });
    const hs = headings(html);
    expect(hs[0]).toBe("h1 Lobbying log");
    expect(hs[1]).toBe("h2 Suggested activity");
    expect(hs[2]).toMatch(/^h2 Entries for Olive Owner \w+, February 2027$/);
    expect(hs.slice(3)).toEqual(["h2 Report for February 2027", "h2 Add an entry"]);
    expect(html).toContain('name="lobbyist"');
    expect(html).toContain(">Carry forward from January 2027</button>");
    expect(html).toMatch(/<p class="source">Source: this workspace&#x27;s lobbying log, as of /);
  });

  it("keeps the firm roll-up's report table head", async () => {
    expect(headings(await render("@/app/w/[ws]/lobbying/firm/page", {}, { period: "2027-02" }))).toEqual(["h1 Firm roll-up", "h2 Reports for February 2027"]);
  });
});

describe("drafts, conflicts, Recently viewed, and a vote", () => {
  it("keeps a draft's aside: who could offer it, the Word export, details, and comments", async () => {
    const html = await render("@/app/w/[ws]/drafts/[id]/page", { id: draftId });
    expect(headings(html)).toEqual(["h1 Strike the sunset clause", "h3 Who could offer it", "h3 Word export", "h3 Details", "h3 Comments"]);
    for (const b of ["Make a Word file", "Save title", "Save client", "Comment"]) expect(html).toContain(`>${b}</button>`);
  });

  it("keeps the conflict table with Acknowledge", async () => {
    const html = await render("@/app/w/[ws]/conflicts/page");
    expect(headings(html)).toEqual(["h1 Client conflicts", "h2 1 conflict to acknowledge"]);
    expect(html).toContain(">Acknowledge</button>");
  });

  it("keeps Recently viewed's figures, filters, search, Clear history, and source", async () => {
    const html = await render("@/app/w/[ws]/history/page");
    expect(html).toContain('<div class="figures vh-figures" data-hold-nav="">');
    for (const s of [">Yours<", ">Team<", ">Find</button>", ">Clear history<", '<table class="t vh-table">']) expect(html).toContain(s);
    expect(headings(html)[0]).toBe("h1 Recently viewed");
    expect(html).toMatch(/<p class="source">/);
  });

  it("keeps the vote page's result, seat controls, and roll call search", async () => {
    const html = await render("@/app/w/[ws]/votes/[id]/page", { id: core.voteId });
    expect(headings(html)).toEqual([
      "h1 Final passage",
      "h2 Result",
      "h3 Votes by party",
      "h2 Ask AI",
      "h2 Every seat",
      "h2 Broke with their party",
      "h2 Full roll call",
    ]);
    for (const s of [">Seat view<", ">Color seats by<", 'placeholder="Name or district"']) expect(html).toContain(s);
  });
});

describe("the area's stylesheet (K-383)", () => {
  const css = readFileSync(join(__dirname, "..", "app", "styles", "workspace.css"), "utf8");
  const k383 = css.slice(css.indexOf("/* K-383"));

  it("uses only the theme tokens, never a literal color", () => {
    expect(k383.length).toBeGreaterThan(100);
    expect(k383).not.toMatch(/#[0-9a-f]{3,8}\b/i);
    expect(k383).not.toMatch(/\b(rgba?|hsla?)\(/);
  });

  it("sets section heads at the sub size and the dashboard's panels at the section size", () => {
    expect(k383).toMatch(/\.ws-area :is\(\.section-head, \.section\) > h2 \{[^}]*font-size: var\(--text-sub\);/);
    expect(k383).toMatch(/\.ws-area \.panel > \.section-head > h2 \{[^}]*font-size: var\(--text-section\);/);
  });

  it("lets Recently viewed's stage wrap so the table fits beside the tree", () => {
    expect(k383).toMatch(/\.ws-area \.vh-stage \.stage \{[^}]*white-space: normal;/);
  });

  it("changes only the screen: no print rule", () => {
    expect(k383).not.toMatch(/@media print/);
  });
});
