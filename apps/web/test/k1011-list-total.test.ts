// K-1011 (decision 0888): a list chosen by dates is counted from one index, rows do not wait for a
// slow total, and a total that runs out of time is not counted again by every reader.
import type { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

// The data cache, as a map: stored values are served, and a read that throws stores nothing.
const store = vi.hoisted(() => new Map<string, unknown>());
vi.mock("next/cache", () => ({
  unstable_cache: (read: () => Promise<unknown>, parts: string[]) => async () => {
    const key = parts.join(",");
    if (!store.has(key)) store.set(key, await read());
    return store.get(key);
  },
}));

import { countBills, billListWhere, type BillListFilters } from "@/lib/data/public";
import { countUnlessTooLarge, rowsWithTotal, TOTAL_GRACE_MS, UNCOUNTED_TTL } from "@/lib/optionalTotal";
import { admin } from "./fixtures";

const wait = <T>(ms: number, value: T) => new Promise<T>((resolve) => setTimeout(() => resolve(value), ms));

describe("the total of a list chosen by dates", () => {
  let c: Client;
  const J = "ocd-jurisdiction/test:k1011/government";
  const OTHER = "ocd-jurisdiction/test:k1011-other/government";
  // Shares the first one's abbreviation, as a list of one legislature must not count both.
  const TWIN = "ocd-jurisdiction/test:k1011-twin/government";

  beforeAll(async () => {
    c = await admin();
    await c.query("begin");
    for (const [id, abbr, kind] of [[J, "k1011", "state"], [OTHER, "k1011o", "state"], [TWIN, "k1011", "territory"]]) {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, $3, $1, $2, 'UTC', 'Test Legislature')`,
        [id, abbr, kind],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
         values ($1 || '-lower', $1, 'lower', 'House', 'Representative', 98)`,
        [id],
      );
      await c.query(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, '2025-2026', '2025-26', 'biennium', true, '2025-01-01')`,
        [id],
      );
      // 400 days of bills, then one with no action, one removed, one appointment, one more bill.
      await c.query(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                                 classification, stage, last_action_on, removed_at, content_hash, changed_at)
         select $1, s.id, $1 || '-lower', 'HB', n, 'HB ' || n, 'A bill',
                case n when 403 then array['appointment'] else array['bill'] end,
                'introduced',
                case when n = 401 then null when n > 401 then date '2025-06-01' else date '2025-01-01' + n end,
                case when n = 402 then now() end, '\\x00', now()
           from core.sessions s, generate_series(1, 404) n where s.jurisdiction_id = $1`,
        [id],
      );
    }
    await c.query("analyze core.bills");
  });
  afterAll(async () => {
    await c.query("rollback");
    await c.end();
  });

  const ranges: BillListFilters[] = [
    { from: "2025-03-01" },
    { to: "2025-06-01" },
    { from: "2025-03-01", to: "2025-06-01" },
    { from: "2025-06-01", to: "2025-06-01" },
    { from: "2030-01-01" },
    { from: "2025-03-01", to: "2025-06-01", session: "2025-2026" },
    { from: "2025-03-01", to: "2025-06-01", billTypes: ["appointment"] },
    { from: "2025-03-01", stages: ["introduced"] },
  ];

  it("equals the count of the rows the list pages through", async () => {
    for (const range of ranges) {
      for (const abbrs of range.session ? [["k1011"]] : [["k1011"], ["k1011", "k1011o"], []]) {
        const f = { ...range, abbrs };
        const params: unknown[] = [];
        const where = billListWhere(f, params);
        const { rows } = await c.query<{ n: number }>(
          `select count(*)::int as n from core.bills b where ${where.join(" and ")}`,
          params,
        );
        expect(await countBills(c, f), JSON.stringify(f)).toBe(rows[0]!.n);
      }
    }
    expect(await countBills(c, { from: "2025-06-01", to: "2025-06-01", abbrs: ["k1011"] })).toBe(2);
  });

  it("reads the index alone", async () => {
    const asked: [string, unknown[]][] = [];
    const spy = {
      query: (text: string, values: unknown[]) => {
        asked.push([text, values]);
        return c.query(text, values);
      },
    } as unknown as Client;
    await countBills(spy, { from: "2025-03-01", to: "2025-06-01" });
    expect(asked).toHaveLength(1);
    // Vacuum cannot run in this transaction, so tell the planner what it finds in production: the
    // table's pages are all visible (99.9% on 2026-12-23), which is what an index-only scan needs.
    await c.query("update pg_class set relallvisible = relpages where oid = 'core.bills'::regclass");
    await c.query("set local enable_seqscan = off; set local enable_bitmapscan = off");
    const plan = (await c.query(`explain (format json) ${asked[0]![0]}`, asked[0]![1])).rows[0]["QUERY PLAN"][0].Plan;
    const nodes: { "Node Type": string; "Index Name"?: string; "Index Cond"?: string }[] = [];
    const walk = (n: (typeof nodes)[number] & { Plans?: never[] }) => {
      nodes.push(n);
      n.Plans?.forEach(walk);
    };
    walk(plan);
    const scan = nodes.find((n) => n["Index Name"] === "bills_count_by_date");
    expect(scan?.["Node Type"], JSON.stringify(nodes.map((n) => [n["Node Type"], n["Index Name"]]))).toBe("Index Only Scan");
    expect(scan?.["Index Cond"]).toContain("last_action_on");
  });
});

describe("rows and their total", () => {
  beforeEach(() => store.clear());

  it("shows the rows with a total that is quick, and without one that is slow", async () => {
    expect(await rowsWithTotal(wait(30, "rows"), wait(5, 7))).toEqual(["rows", 7]);
    expect(await rowsWithTotal(wait(5, "rows"), wait(60, 7))).toEqual(["rows", 7]);
    let finished = false;
    const slow = wait(TOTAL_GRACE_MS + 400, 7).then((n) => {
      finished = true;
      return n;
    });
    const started = Date.now();
    expect(await rowsWithTotal(wait(5, "rows"), slow)).toEqual(["rows", null]);
    expect(Date.now() - started).toBeLessThan(TOTAL_GRACE_MS + 300);
    expect(finished).toBe(false);
    await slow;
    expect(finished).toBe(true);
  });

  it("fails when the rows fail", async () => {
    await expect(rowsWithTotal(Promise.reject(new Error("rows")), wait(5, 7))).rejects.toThrow("rows");
  });

  it("does not count again after a count ran out of time, and does after any other failure", async () => {
    const count = vi.fn(async (): Promise<number> => {
      throw Object.assign(new Error("canceling statement due to statement timeout"), { code: "57014" });
    });
    await expect(countUnlessTooLarge(["totals", "a"], count)).rejects.toThrow("statement timeout");
    expect(await countUnlessTooLarge(["totals", "a"], count)).toBeNull();
    expect(count).toHaveBeenCalledTimes(1);
    // The next stretch counts once more, and its own failure is marked too.
    const now = vi.spyOn(Date, "now").mockReturnValue(Date.now() + UNCOUNTED_TTL * 1000);
    await expect(countUnlessTooLarge(["totals", "a"], count)).rejects.toThrow("statement timeout");
    expect(await countUnlessTooLarge(["totals", "a"], count)).toBeNull();
    expect(count).toHaveBeenCalledTimes(2);
    now.mockRestore();
    // Another list is its own.
    expect(await countUnlessTooLarge(["totals", "b"], async () => 5)).toBe(5);
    const broken = vi.fn(async (): Promise<number> => {
      throw Object.assign(new Error("canceling statement due to user request"), { code: "57014" });
    });
    await expect(countUnlessTooLarge(["totals", "c"], broken)).rejects.toThrow("user request");
    await expect(countUnlessTooLarge(["totals", "c"], broken)).rejects.toThrow("user request");
    expect(broken).toHaveBeenCalledTimes(2);
  });
});
