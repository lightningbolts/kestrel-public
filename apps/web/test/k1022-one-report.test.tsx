// The note about one report behind most of a total, where the amounts are the client's own expenses
// (K-1022, decisions 0875 and 0890). The rows are the recorded Oregon fixtures through the real loader
// and rollup, with one quarter raised to the size of a filing slip, and taken back afterwards.
import { renderToStaticMarkup } from "react-dom/server";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { OneReport } from "@/components/lobbying/OneReport";
import { oneKey, readOneReports } from "@/lib/data/lobbyingOneReport";
import { notesOneReport, readOverview } from "@/lib/data/lobbyingPublic";
import { K1022_DB } from "./k1022-state-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const OR = "ocd-jurisdiction/country:us/state:or/government";
const START = "2025-01-01";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${K1022_DB}`;
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  usePathname: () => "/lobbying",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));
const SLIP = 4_876_349;
let db: Client;
let org: string;

async function undone(work: () => Promise<void>): Promise<void> {
  await db.query("begin");
  try {
    await work();
  } finally {
    await db.query("rollback");
  }
}
/** One quarter of the client's year becomes the slip, in its report and in its total. */
async function slip(): Promise<string> {
  const { rows } = await db.query<{ source_key: string; start: string; was: string }>(
    `select source_key, period_start::text as start, expenses::text as was from core.lobby_reports
      where jurisdiction_id = $1 and org_id = $2 and period_start between '2025-01-01' and '2025-12-31' and expenses > 0 order by period_start limit 1`,
    [OR, org],
  );
  const row = rows[0]!;
  await db.query("update core.lobby_reports set expenses = $2 where source_key = $1", [row.source_key, SLIP]);
  await db.query("update core.lobby_org_periods set spend = spend + $4, expenses = expenses + $4 where org_id = $1 and jurisdiction_id = $2 and period_start = $3", [org, OR, START, SLIP - Number(row.was)]);
  return row.start;
}

beforeAll(async () => {
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${K1022_DB}` });
  await db.connect();
  org = (
    await db.query<{ id: string }>(
      `select org_id as id from core.lobby_reports where jurisdiction_id = $1 and expenses > 0 and not own_funds
          and period_start between '2025-01-01' and '2025-12-31' group by org_id having count(*) >= 3 order by 1 limit 1`,
      [OR],
    )
  ).rows[0]!.id;
}, 60_000);
afterAll(async () => {
  await db?.end();
});

describe("one report behind most of a client's own expenses", () => {
  it("is found for an Oregon organization's page and for the list", async () => {
    expect((await readOneReports(db, [org])).size).toBe(0);
    await undone(async () => {
      const start = await slip();
      const found = (await readOneReports(db, [org])).get(oneKey(org, OR, START));
      expect(found).toMatchObject({ amount: SLIP, start });
      const list = (await readOverview(db, { place: "or", period: START, q: null, issue: null, page: 1 }, "2026-12-23"))!.spenders;
      expect(list.filter((s) => s.one).map((s) => [s.orgId, s.one!.amount])).toEqual([[org, SLIP]]);
      expect(renderToStaticMarkup(<OneReport place="or" report={{ ...found!, start: "2022-04-01" }} />).replace(/<[^>]+>/g, "")).toBe("$4,876,349 of this is one report, Q2 2022");
    });
  });

  it("is not said of one or two reports", async () => {
    await undone(async () => {
      await slip();
      await db.query(
        `update core.lobby_reports set expenses = 0 where source_key in (
           select source_key from core.lobby_reports where jurisdiction_id = $1 and org_id = $2 and expenses > 0 and expenses < $3
              and period_start between '2025-01-01' and '2025-12-31' order by period_start offset 1)`,
        [OR, org, SLIP],
      );
      expect((await readOneReports(db, [org])).size).toBe(0);
    });
  });

  it("is never said of Maryland's or Nevada's yearly figures, and is as it was elsewhere", () => {
    expect(["or", "wa", "us", "ca", "co", "oh"].map(notesOneReport)).toEqual([true, true, true, true, true, true]);
    expect(["md", "nv"].map(notesOneReport)).toEqual([false, false]);
    for (const place of ["md", "nv"]) expect(renderToStaticMarkup(<OneReport place={place} report={{ amount: 5, start: START, end: START, url: null }} />)).toBe("");
  });

  it("leaves a place with no lobbyist's amount and its own rule as it was", async () => {
    await undone(async () => {
      await slip();
      // The same rows as another state's, whose amounts are not the client's expenses alone.
      const other = OR.replace("state:or", "state:co");
      await db.query("insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name) values ($1, 'state', 'Colorado', 'co', 'America/Denver', 'x') on conflict do nothing", [other]);
      await db.query("insert into core.lobby_sources (jurisdiction_id, adapter, read_at) select $2, 'x', read_at from core.lobby_sources where jurisdiction_id = $1", [OR, other]);
      await db.query("update core.lobby_reports set jurisdiction_id = $2 where jurisdiction_id = $1 and org_id = $3", [OR, other, org]);
      await db.query("update core.lobby_org_periods set jurisdiction_id = $2 where jurisdiction_id = $1 and org_id = $3", [OR, other, org]);
      expect((await readOneReports(db, [org])).size).toBe(0);
    });
  });
});

describe("what changed in Oregon", () => {
  it("is not shown for the first year held, which has nothing to be compared with", async () => {
    const { default: Page } = await import("@/app/(public)/lobbying/page");
    const read = async (period: string) => renderToStaticMarkup((await Page({ searchParams: Promise.resolve({ j: "or", period }) } as never)) as React.ReactElement);
    const first = await read("2025");
    expect(first).toContain("Largest spenders");
    expect(first).not.toContain("What changed");
    expect(await read("2026")).toContain('id="changes-h"');
  });
});
