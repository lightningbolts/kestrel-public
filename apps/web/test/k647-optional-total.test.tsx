// K-647: a list's total is optional. When the bill list's count runs into the statement ceiling
// (decision 0500), /bills still shows its rows, "Bills 1 to 2." without "of N", and logs the failure
// once; a failure of the rows themselves still fails the page. The count here fails with a real
// statement timeout (57014) from the local database.
import type { Client, ClientBase } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import type { ReactNode } from "react";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const fail = vi.hoisted(() => ({ count: false, rows: false, hearingTotals: false }));

/** A real statement timeout on this connection: 1 ms against a 100 ms sleep. */
async function timeOut(client: ClientBase): Promise<never> {
  await client.query("set local statement_timeout = '1ms'");
  await client.query("select pg_sleep(0.1)");
  throw new Error("the sleep should have been cancelled");
}

vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/bills",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/public", async (orig) => {
  const real = await orig<typeof import("@/lib/data/public")>();
  return {
    ...real,
    countBills: async (client: ClientBase, f: Parameters<typeof real.countBills>[1]) =>
      fail.count ? timeOut(client) : real.countBills(client, f),
    listBills: async (client: ClientBase, f: Parameters<typeof real.listBills>[1]) =>
      fail.rows ? timeOut(client) : real.listBills(client, f),
    listBillsInOrder: async (client: ClientBase, f: Parameters<typeof real.listBillsInOrder>[1]) =>
      fail.rows ? timeOut(client) : real.listBillsInOrder(client, f),
    hearingTotals: async (client: ClientBase, id: string | null) =>
      fail.hearingTotals ? timeOut(client) : real.hearingTotals(client, id),
  };
});

import { optionalTotal } from "@/lib/optionalTotal";
import { admin, tag } from "./fixtures";

const t = tag();
const J = `ocd-jurisdiction/test:k647-${t}/government`;
// A code no other test file seeds: a list address takes only a two-letter code.
const ABBR = "xc";
let c: Client;

type SP = Record<string, string | string[] | undefined>;
const html = async (node: Promise<ReactNode> | ReactNode) => renderToStaticMarkup(await node);
const sp = (q: SP) => ({ searchParams: Promise.resolve(q) });

beforeAll(async () => {
  c = await admin();
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'state', $1, $2, 'America/Los_Angeles', 'Test Legislature')`,
    [J, ABBR],
  );
  await c.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
     ($1 || '-lower', $1, 'lower', 'House of Representatives', 'Representative', 98),
     ($1 || '-upper', $1, 'upper', 'Senate', 'Senator', 49)`,
    [J],
  );
  const session = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2025-2026', '2025-26', 'biennium', true, '2025-01-01') returning id`,
      [J],
    )
  ).rows[0]!.id;
  for (const n of [1, 2]) {
    await c.query(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                               classification, stage, introduced_on, last_action_on, content_hash, changed_at)
       values ($1, $2, $1 || '-upper', 'SB', $3::int, 'SB ' || $3::int, 'A bill', array['bill'], 'introduced',
               '2025-02-01', '2025-02-01', '\\x00', now())`,
      [J, session, n],
    );
  }
});

afterAll(async () => {
  await c.query("delete from core.bills where jurisdiction_id = $1", [J]);
  await c.query("delete from core.sessions where jurisdiction_id = $1", [J]);
  await c.query("delete from core.chambers where jurisdiction_id = $1", [J]);
  await c.query("delete from core.jurisdictions where id = $1", [J]);
  await c.end();
});

beforeEach(() => {
  fail.count = false;
  fail.rows = false;
  fail.hearingTotals = false;
  vi.restoreAllMocks();
});

describe("optionalTotal", () => {
  it("passes a total through", async () => {
    expect(await optionalTotal("test", async () => 12)).toBe(12);
  });

  it("is null after a statement timeout, logged once", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const { withPublic } = await import("@/lib/data/public");
    expect(await optionalTotal("test", () => withPublic(timeOut))).toBeNull();
    expect(warn).toHaveBeenCalledTimes(1);
    expect(String(warn.mock.calls[0]![0])).toContain("57014");
  });

  it("lets Next.js control flow through", async () => {
    const { notFound } = await import("next/navigation");
    await expect(optionalTotal("test", async () => notFound())).rejects.toThrow();
  });
});

describe("/bills when its total times out", () => {
  const query = { state: ABBR, chamber: "upper", type: "bill" };

  it("counts the list when the count answers", async () => {
    const { default: Page } = await import("@/app/(public)/bills/(index)/page");
    const page = await html(Page(sp(query)));
    expect(page).toContain('<option value="xc" selected=""');
    expect(page).toContain("Bills 1 to 2 of 2.");
  });

  it("shows the rows without a total", async () => {
    fail.count = true;
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const { default: Page } = await import("@/app/(public)/bills/(index)/page");
    const page = await html(Page(sp(query)));
    expect(page).toContain("SB 1");
    expect(page).toContain("SB 2");
    expect(page).toContain("Bills 1 to 2.");
    expect(page).not.toMatch(/Bills 1 to 2 of/);
    expect(warn).toHaveBeenCalledTimes(1);
    expect(String(warn.mock.calls[0]![0])).toMatch(/^\/bills: total left out \(57014 /);
  });

  it("still fails when the rows time out", async () => {
    fail.rows = true;
    const { default: Page } = await import("@/app/(public)/bills/(index)/page");
    await expect(Page(sp(query))).rejects.toMatchObject({ code: "57014" });
  });
});

describe("/hearings when its total line times out", () => {
  it("shows the page without the line", async () => {
    fail.hearingTotals = true;
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const { default: Page } = await import("@/app/(public)/hearings/page");
    const page = await html(Page(sp({ state: ABBR })));
    expect(page).toContain("Hearings");
    expect(warn).toHaveBeenCalledTimes(1);
    expect(String(warn.mock.calls[0]![0])).toMatch(/^\/hearings: total left out \(57014 /);
  });
});
