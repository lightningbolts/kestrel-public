// K-600: the workspace pages named in the December 2026 UI/UX audit. The client page counts work
// that no list carries (a position and an amendment draft); the dashboard names the client behind a
// position and says "Updated" once; the allies panel's empty state is plain words with no source
// line; the alert settings have one Save per section; and the settings tabs are Members, Clients,
// and Plan and billing.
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
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (url: string) => {
    throw new Error(`redirect:${url}`);
  },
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
import { addBills, createList, folderTree } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { setPosition } from "@/lib/data/positions";
import { followPerson } from "@/lib/data/follows";
import { createReport } from "@/lib/data/reports";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";
import { BellBody } from "@/components/AlertBell";
import { InsightPanelSection } from "@/components/InsightPanel";
import { AlliesPanel } from "@/components/InsightAllies";
import { defaultMap } from "@/components/InsightAttention";
import type { Insights } from "@/lib/data/insights";

const t = tag();
const slug = `k600-${t}`;
let core: Core;
let owner: { id: string };
let clientId = "";
let reportId = "";
let draftId = "";

async function sql(text: string, values: unknown[] = []) {
  const c = await admin();
  try {
    return (await c.query(text, values)).rows;
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Olive Owner");
  await makeWorkspace(owner.id, slug, "Harbor Strategies");
  const [, b2, b3] = core.bills.map((b) => b.id);
  await sql("update app.workspaces set plan = 'firm' where slug = $1", [slug]);
  const version = await sql(
    `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
     values ($1, 'k600', 'Referred in Senate', 1, 'https://example.test/hb3.pdf') returning id`,
    [b3],
  );
  await inWorkspace(owner.id, slug, async (tx) => {
    clientId = await addClient(tx, "Test client A");
    const forClient = await createList(tx, "Client bills", clientId);
    const all = await createList(tx, "All bills", null);
    await addBills(tx, forClient, core.jurisdictionId, "HB 1");
    await addBills(tx, all, core.jurisdictionId, "HB 1, HB 2, HB 3");
    // A position on a bill on no client list.
    await setPosition(tx, b2!, clientId, {
      grade: "support",
      reason: "Protects renters",
      condition: null,
      draftId: null,
      tags: [],
      notes: null,
    });
    // An amendment draft on a third bill.
    const d = await tx.client.query<{ id: string }>(
      `insert into app.amendment_drafts (workspace_id, bill_version_id, client_id, title, author_id)
       values ($1, $2, $3, 'Protect the levy', $4) returning id`,
      [tx.ws.id, version[0]!.id, clientId, owner.id],
    );
    draftId = d.rows[0]!.id;
    // A report, so the page has a Delete.
    reportId = await createReport(tx, {
      name: "Weekly update",
      kind: "bill_status",
      format: "pdf",
      schedule: "",
      clientId: "",
      shared: false,
      watchlists: [],
      positions: [],
    });
    // A followed legislator, so the alerts page has its third section.
    const p = await sql(
      `insert into core.people (full_name, sort_name) values ($1, $2) returning id`,
      [`Jamie Raskin ${t}`, `k600 ${t}`],
    );
    await sql(
      `insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, 'Democratic', '2025-01-01')`,
      [p[0]!.id, core.lower],
    );
    await followPerson(tx, p[0]!.id);
  });
  // The dashboard job's sponsor panel, in Test client A's own row so it carries a client name.
  const AS_OF = "2027-02-21T16:00:00Z";
  await sql(
    `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
     select id, $1, 'sponsors', $2::jsonb, $3::jsonb, $4 from app.workspaces where slug = $5`,
    [
      clientId,
      JSON.stringify([
        {
          bill_id: b2,
          identifier: "HB 2",
          title: "Concerning water rights",
          position: "support",
          stage: "passed_origin",
          abbr: "wa",
          chamber: "House",
          majority_party: "Democratic",
          prime: null,
          cosponsors: 0,
          majority_cosponsors: 0,
          minority_only: false,
        },
      ]),
      JSON.stringify([{ adapter: "wa-wslws", as_of: AS_OF }]),
      AS_OF,
      slug,
    ],
  );
});

afterAll(async () => {
  await sql("delete from app.amendment_drafts where id = $1", [draftId]).catch(() => null);
  await sql("delete from app.reports where id = $1", [reportId]).catch(() => null);
  await sql(
    `delete from core.person_roles where person_id in (select id from core.people where full_name like $1)`,
    [`%${t}`],
  ).catch(() => null);
  await cleanup(t);
  await sql(`delete from core.people where full_name like $1`, [`%${t}`]).catch(() => null);
});

type Page = (props: {
  params: Promise<Record<string, string>>;
  searchParams: Promise<Record<string, string>>;
}) => Promise<ReactElement>;

async function render(path: string, params: Record<string, string> = {}, query: Record<string, string> = {}) {
  session.userId = owner.id;
  const { default: P } = (await import(path)) as { default: Page };
  return renderToStaticMarkup(
    await P({ params: Promise.resolve({ ws: slug, ...params }), searchParams: Promise.resolve(query) }),
  );
}

const headings = (markup: string) =>
  [...markup.matchAll(/<h([1-3])[^>]*>([\s\S]*?)<\/h\1>/g)].map((m) => `h${m[1]} ${m[2]!.replace(/<[^>]+>/g, "")}`);

describe("a client's bills include positions and drafts", () => {
  it("counts the distinct bills on its lists, a position, and a draft", async () => {
    const tree = await inWorkspace(owner.id, slug, (tx) => folderTree(tx));
    expect(tree.clients.find((c) => c.id === clientId)?.count).toBe(3);
  });

  it("renders Bill positions and Amendment drafts on the client page", async () => {
    const html = await render("@/app/w/[ws]/clients/[id]/page", { id: clientId });
    expect(html).toContain("3 bills");
    expect(headings(html)).toContain("h2 Bill positions");
    expect(headings(html)).toContain("h2 Amendment drafts");
    expect(html).toContain("HB 2");
    expect(html).toContain("HB 3");
    expect(html).toContain("Protect the levy");
  });

  it("says where a draft starts, and uses the new amendment and Word copy", async () => {
    const list = await render("@/app/w/[ws]/drafts/(index)/page");
    expect(list).toContain("Start a draft from a tracked bill&#x27;s page.");
    const draft = await render("@/app/w/[ws]/drafts/[id]/page", { id: draftId });
    expect(draft.replace(/<[^>]+>/g, "")).toContain("Amends the Referred in Senate version");
    expect(draft).toContain("Creates a Word file of the amendment lines as saved now.");
  });
});

describe("the dashboard says whose position and updates once", () => {
  it("names a client behind its position", async () => {
    const html = await render("@/app/w/[ws]/insights/page");
    expect(html.replace(/<[^>]+>/g, "")).toContain("Support, for Test client A");
    // One "Updated" line, in the page head, and no second one in a panel.
    expect(html.match(/Updated /g)).toHaveLength(1);
  });

  it("prints plain words, and no source line, for an empty allies panel", () => {
    const view = { allies: [], meta: { allies: { sources: [], computedAt: null } } } as unknown as Insights;
    const html = renderToStaticMarkup(<AlliesPanel view={view} ctx={{ slug, client: null, j: null }} />);
    expect(html).toContain("No organizations have signed in at committee hearings on these bills yet.");
    expect(html).not.toContain("No source is recorded yet.");
  });

  it("opens the district map on the legislature with the most tracked bills", () => {
    const other = { layer: "congress", abbr: "ak", bill_ids: ["a"], members: 99 };
    const busy = { layer: "lower", abbr: "wa", bill_ids: ["a", "b", "c"], members: 1 };
    expect(defaultMap([other, busy] as never)).toBe(busy);
  });

  it("keeps a panel's source line and drops its old Updated line", () => {
    const html = renderToStaticMarkup(
      <InsightPanelSection
        name="sponsors"
        meta={{ sources: [{ adapter: "wa-wslws", asOf: "2027-02-20T18:30:00Z" }], computedAt: new Date("2027-02-20T18:40:00Z") }}
      >
        <p>body</p>
      </InsightPanelSection>,
    );
    expect(html).toContain("As of");
    expect(html).not.toContain("Updated ");
  });
});

describe("the workspace's settings, alerts, reports, and bell", () => {
  it("names the settings tabs Members, Clients, and Plan and billing", async () => {
    // The tab row is in the settings layout (K-627, decision 0651).
    const { default: L } = (await import("@/app/w/[ws]/settings/layout")) as unknown as {
      default: (p: { children: ReactNode; params: Promise<{ ws: string }> }) => Promise<ReactElement>;
    };
    session.userId = owner.id;
    const html = renderToStaticMarkup(await L({ children: null, params: Promise.resolve({ ws: slug }) }));
    for (const label of ["Members", "Clients", "Plan and billing"]) expect(html).toContain(`>${label}</a>`);
    expect(html).not.toContain(">Members and settings</a>");
  });

  it("has one Save alert settings per section", async () => {
    const html = await render("@/app/w/[ws]/settings/alerts/page");
    // Lists and Followed legislators have rows; Bills has none.
    expect(html.match(/Save alert settings/g)).toHaveLength(2);
    expect(html).toContain('<details class="alert-details"');
  });

  it("uses the reports intro word for word and asks twice before Delete", async () => {
    const html = await render("@/app/w/[ws]/reports/(index)/page");
    expect(html).toContain(
      "Reports are usually ready within two minutes; files stay private to your workspace and any client guests you share them with.",
    );
    // Delete keeps the shared danger style (K-452 outranks the audit's quiet-button wish).
    expect(html).toContain('class="btn small danger" aria-label="Delete Weekly update"');
    // The first step is the Delete button; the question and the second Delete appear only after a click.
    expect(html).not.toContain("Delete Weekly update?");
  });

  it("gives the bell a title and a See all alerts link", () => {
    const entry = {
      items: [
        {
          id: "1",
          workspace: "Harbor Strategies",
          slug,
          billId: core.bills[0]!.id,
          identifier: "HB 843",
          title: "Concerning tenant protections",
          text: "Vote recorded",
          on: "2026-12-01",
          at: "2026-12-01T12:00:00Z",
          read: false,
        },
      ],
      unread: 1,
      at: Date.now(),
    };
    const html = renderToStaticMarkup(
      <BellBody entry={entry} failed={false} onRetry={() => undefined} onFollow={() => undefined} />,
    );
    expect(html).toContain("Concerning tenant protections");
    expect(html).toContain("See all alerts");
    // It opens the alert history (K-716), not the settings.
    expect(html).toContain(`href="/w/${slug}/alerts"`);
    expect(html).toContain("bell-title");
  });
});

describe("the copy constants", () => {
  it("has the lobbying log's new intro", () => {
    const source = readFileSync(join(__dirname, "..", "lib", "lobbying", "l2.ts"), "utf8");
    expect(source).toContain(
      "This page builds Washington's Public Disclosure Commission L-2 monthly report from your log; you file it yourself, and Kestrel never files for you.",
    );
  });
});
