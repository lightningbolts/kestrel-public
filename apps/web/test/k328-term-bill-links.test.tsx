// K-328 (decision 0401): after the carryover merge (decision 0389) a carried-over bill sits under
// its two-year term, and a Hawaii resolution stays in its year, a child of the term. Old addresses
// that name the year redirect to the term, and a year of the current term counts as current.
//
// Two stand-in legislatures play Oklahoma and Hawaii: kind 'territory' with abbreviations no real
// legislature uses, so real rows in a local database never meet these. Each has the term
// 2025-2026 and its children 2025 and 2026. "Oklahoma" has HB 1772 in the term; "Hawaii" has
// HB 1772 in the term too and HCR 4 in 2026.
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { filterMenus } from "@/lib/data/bill-filters";
import { billIdByKey, billTermByKey, countBills, currentSessionForBill, listBills, type Jurisdiction } from "@/lib/data/public";
import { admin, tag, webClient } from "./fixtures";

vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

const t = tag();
const OK = "xo";
const HI = "xh";
const jid = (abbr: string) => `ocd-jurisdiction/test:k328-${t}-${abbr}/government`;
const bills: Record<string, string> = {};
let web: Client;

beforeAll(async () => {
  web = await webClient();
  const c = await admin();
  try {
    for (const abbr of [OK, HI]) {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'territory', $2, $3, 'America/Chicago', 'Test Legislature')`,
        [jid(abbr), `K-328 ${abbr} ${t}`, abbr],
      );
      const term = (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, '2025-2026', '2025-2026 Legislature', 'biennium', true, '2025-01-06') returning id`,
          [jid(abbr)],
        )
      ).rows[0]!.id;
      const years = (
        await c.query<{ id: string; identifier: string }>(
          `insert into core.sessions (jurisdiction_id, parent_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, $2, '2025', '2025 Regular Session', 'regular', false, '2025-01-06'),
                  ($1, $2, '2026', '2026 Regular Session', 'regular', false, '2026-01-05')
           returning id, identifier`,
          [jid(abbr), term],
        )
      ).rows;
      const bill = async (sessionId: string, type: string, n: number) =>
        (
          await c.query<{ id: string }>(
            `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage,
                                     introduced_on, last_action_on, content_hash, changed_at)
             values ($1, $2, $3, $4, $5, 'Concerning carried-over bills', 'introduced', '2025-02-03', '2026-02-03',
                     '\\x00', now()) returning id`,
            [jid(abbr), sessionId, type, n, `${type} ${n}`],
          )
        ).rows[0]!.id;
      bills[`${abbr} HB 1772`] = await bill(term, "HB", 1772);
      if (abbr === HI) bills[`${abbr} HCR 4`] = await bill(years.find((y) => y.identifier === "2026")!.id, "HCR", 4);
    }
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await web?.end();
  const c = await admin();
  try {
    for (const abbr of [OK, HI]) {
      await c.query("delete from core.bills where jurisdiction_id = $1", [jid(abbr)]);
      await c.query("delete from core.sessions where jurisdiction_id = $1 and parent_id is not null", [jid(abbr)]);
      await c.query("delete from core.sessions where jurisdiction_id = $1", [jid(abbr)]);
      await c.query("delete from core.jurisdictions where id = $1", [jid(abbr)]);
    }
  } finally {
    await c.end();
  }
});

/** What a page did: its markup, or the redirect or 404 Next.js threw. */
async function outcome(page: Promise<unknown>): Promise<{ html?: string; status?: number; location?: string }> {
  try {
    return { html: renderToStaticMarkup((await page) as React.ReactElement) };
  } catch (error) {
    const digest = String((error as { digest?: unknown }).digest ?? "");
    const redirect = /^NEXT_REDIRECT;[a-z]+;(.*);(\d{3});/.exec(digest);
    if (redirect) return { status: Number(redirect[2]), location: redirect[1] };
    if (digest.startsWith("NEXT_HTTP_ERROR_FALLBACK;404") || digest === "NEXT_NOT_FOUND") return { status: 404 };
    throw error;
  }
}

const params = (state: string, session: string, id: string) => Promise.resolve({ state, session, id });

describe("a year's address of a bill kept under its term", () => {
  it("finds the term only for a year whose term holds the bill", async () => {
    expect(await billIdByKey(web, OK, "2026", "hb-1772")).toBeNull();
    expect(await billTermByKey(web, OK, "2026", "hb-1772")).toBe("2025-2026");
    expect(await billTermByKey(web, OK, "2025", "hb-1772")).toBe("2025-2026");
    expect(await billTermByKey(web, OK, "2026", "hb-99999")).toBeNull();
    // The term itself has no parent, and the bill's own year needs no redirect.
    expect(await billTermByKey(web, OK, "2025-2026", "hb-1772")).toBeNull();
    expect(await billIdByKey(web, HI, "2026", "hcr-4")).toBe(bills[`${HI} HCR 4`]);
  });

  it("redirects the bill page permanently (308) to the term", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    expect(await outcome(BillPage({ params: params(OK, "2026", "hb-1772"), searchParams: Promise.resolve({}) }))).toEqual({
      status: 308,
      location: `/bills/${OK}/2025-2026/hb-1772`,
    });
  });

  it("redirects the text page to the term's text page with the query kept", async () => {
    const { default: TextPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/text/page");
    expect(await outcome(TextPage({ params: params(OK, "2025", "hb-1772"), searchParams: Promise.resolve({}) }))).toEqual({
      status: 308,
      location: `/bills/${OK}/2025-2026/hb-1772/text`,
    });
    const v = "0190f0aa-0000-7000-8000-000000000001";
    expect(
      await outcome(TextPage({ params: params(OK, "2026", "hb-1772"), searchParams: Promise.resolve({ version: v }) })),
    ).toEqual({ status: 308, location: `/bills/${OK}/2025-2026/hb-1772/text?version=${v}` });
  });

  it("redirects the weigh-in card to the term's card", async () => {
    const { default: Card } = await import("@/app/embed/bills/[state]/[session]/[id]/page");
    expect(await outcome(Card({ params: params(OK, "2026", "hb-1772") }))).toEqual({
      status: 308,
      location: `/embed/bills/${OK}/2025-2026/hb-1772`,
    });
  });

  it("still answers 404 for a bill no session holds", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    expect(await outcome(BillPage({ params: params(OK, "2026", "hb-99999"), searchParams: Promise.resolve({}) }))).toEqual({
      status: 404,
    });
  });
});

describe("a year of the current term counts as current", () => {
  it("treats a resolution of 2026 as current and the term's bill as current", async () => {
    expect(await currentSessionForBill(web, jid(HI), bills[`${HI} HCR 4`]!)).toBe("2026");
    expect(await currentSessionForBill(web, jid(HI), bills[`${HI} HB 1772`]!)).toBe("2025-2026");
  });

  it("renders the resolution's page with no past-session banner", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const page = await outcome(BillPage({ params: params(HI, "2026", "hcr-4"), searchParams: Promise.resolve({}) }));
    expect(page.html).toContain("HCR 4");
    expect(page.html).not.toContain("This bill is from the");
    expect(page.html).toContain("We have no official comment form on file");
  });
});

describe("the session filter of a term state", () => {
  const legislature = (abbr: string): Jurisdiction =>
    ({ id: jid(abbr), abbr, name: `K-328 ${abbr} ${t}` }) as unknown as Jurisdiction;

  it("lists the term with its years, and a year with its term", async () => {
    const menus = await filterMenus(web, legislature(HI));
    expect(menus.sessionFamilies["2025-2026"]).toEqual(["2026"]);
    expect(menus.sessionFamilies["2026"]).toEqual(["2025-2026"]);
    // 2025 holds no bill of its own, but its term does, so its filter still lists them.
    expect(menus.sessionFamilies["2025"]).toEqual(["2025-2026"]);
    const listed = async (session: string) => {
      const f = { abbrs: [HI], session, sessionFamily: menus.sessionFamilies[session] ?? [] };
      const rows = await listBills(web, f);
      expect(await countBills(web, f)).toBe(rows.length);
      return rows.map((r) => r.identifier).sort();
    };
    expect(await listed("2026")).toEqual(["HB 1772", "HCR 4"]);
    expect(await listed("2025-2026")).toEqual(["HB 1772", "HCR 4"]);
    expect(await listed("2025")).toEqual(["HB 1772"]);
  });

  it("keeps the one-session filter where no year holds bills", async () => {
    const menus = await filterMenus(web, legislature(OK));
    expect(menus.sessionFamilies["2025-2026"]).toBeUndefined();
    expect(menus.sessionFamilies["2026"]).toEqual(["2025-2026"]);
    const rows = await listBills(web, { abbrs: [OK], session: "2026", sessionFamily: menus.sessionFamilies["2026"] });
    expect(rows.map((r) => r.identifier)).toEqual(["HB 1772"]);
  });
});
