// K-1033 (decision 0904): a topic's total comes from ml.bill_topic_counts and equals the bills its
// list pages through; its first page reads only the days its newest bills acted in, and is the page
// the walk finds; and a topic's total waits for its rows.
import type { Client, ClientBase, QueryConfig } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import type { ReactNode } from "react";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

/** Which of the page's two reads started and ended, in order. */
const reads = vi.hoisted(() => [] as string[]);
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/bills",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/cache", async (orig) => {
  const real = await orig<typeof import("@/lib/cache")>();
  return {
    ...real,
    sharedRead: (async (key, read, opts) => {
      const name = String(key[0]);
      if (!["bills-v2", "bills-total"].includes(name)) return real.sharedRead(key, read, opts);
      reads.push(`${name} starts`);
      try {
        return await real.sharedRead(key, read, opts);
      } finally {
        reads.push(`${name} ends`);
      }
    }) as typeof real.sharedRead,
  };
});

import { BILL_TOPICS, topicQuery } from "@/lib/bill-filters";
import { billListWhere, countBills, listBills, SORT_LIMIT, type BillListFilters } from "@/lib/data/public";
import { collides, stemCollisionCondition, topicKey } from "@/lib/data/stemCollision";
import { admin } from "./fixtures";

const A = { id: "ocd-jurisdiction/test:k1033a/government", abbr: "k1033a" };
const B = { id: "ocd-jurisdiction/test:k1033b/government", abbr: "k1033b" };
// Shares A's abbreviation, as one abbreviation names one legislature.
const TWIN = { id: "ocd-jurisdiction/test:k1033t/government", abbr: "k1033a" };
let c: Client;

/** The job's count (services/ml kestrel_ml.dashboards count_topics) for one legislature. */
async function countTopics(jur: string) {
  await c.query("delete from ml.bill_topic_counts where jurisdiction_id = $1", [jur]);
  for (const t of BILL_TOPICS) {
    const query = `to_tsquery('english', $3)`;
    const match = collides(t.query)
      ? `(b.search @@ ${query} and ${stemCollisionCondition("b", query)})`
      : `b.search @@ ${query}`;
    await c.query(
      `insert into ml.bill_topic_counts (topic, jurisdiction_id, query, bills, newest, counted_at)
       select $1, $2, $4, count(*)::int,
              coalesce((array_agg(b.last_action_on order by b.last_action_on desc) filter (where b.last_action_on is not null))[1:64], '{}'),
              now()
         from core.bills b
        where b.jurisdiction_id = $2 and b.removed_at is null and not coalesce(b.classification && array['appointment'], false)
          and ${match}`,
      [t.value, jur, t.query, topicKey(t.query)],
    );
  }
}

/** The client, with the text of each statement it sends kept in `seen`. */
const spy = (seen: string[]): ClientBase =>
  ({
    query: (text: string | QueryConfig, values?: unknown[]) => {
      seen.push(typeof text === "string" ? text : text.text);
      return c.query(text as string, values);
    },
  }) as unknown as ClientBase;

async function liveCount(f: BillListFilters): Promise<number> {
  const params: unknown[] = [];
  const where = billListWhere(f, params);
  const { rows } = await c.query<{ n: number }>(`select count(*)::int as n from core.bills b where ${where.join(" and ")}`, params);
  return rows[0]!.n;
}

beforeAll(async () => {
  c = await admin();
  // One snapshot: other files add bills to the shared database while this one runs.
  await c.query("begin isolation level repeatable read");
  for (const j of [A, B, TWIN]) {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, $3, $1, $2, 'UTC', 'Test Legislature')`,
      [j.id, j.abbr, j === TWIN ? "territory" : "state"],
    );
    await c.query(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2025-2026', '2025-26', 'biennium', true, '2025-01-01')`,
      [j.id],
    );
    // Farm bills are common; every 20th is a tribal bill. Several share a day. One in 50 has no
    // action, one in 45 is removed, and one in 35 is an appointment.
    await c.query(
      `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, classification,
                               stage, last_action_on, removed_at, content_hash, changed_at)
       select $1, s.id, 'HB', n, 'HB ' || n, case when n % 20 = 0 then 'A tribal compact' else 'A farm bill' end,
              case when n % 35 = 0 then array['appointment'] else array['bill'] end, 'introduced',
              case when n % 50 <> 0 then date '2025-01-01' + n / 7 end, case when n % 45 = 0 then now() end, '\\x00', now()
         from core.sessions s, generate_series(1, $2::int) n where s.jurisdiction_id = $1`,
      [j.id, j === TWIN ? 90 : 1400],
    );
  }
  await c.query("analyze core.bills");
});
afterAll(async () => {
  await c.query("rollback");
  await c.end();
});

const SCOPES: string[][] = [[], [A.abbr], [B.abbr], [A.abbr, B.abbr]];

describe("a topic's stored total", () => {
  it("equals the bills its list holds, with every legislature counted, some, and none", async () => {
    for (const counted of [[], [A], [A, B, TWIN]]) {
      for (const j of counted) await countTopics(j.id);
      for (const abbrs of SCOPES)
        for (const t of BILL_TOPICS) {
          const f = { abbrs, topics: [t.value] };
          expect(await countBills(c, f), JSON.stringify([counted.length, f])).toBe(await liveCount(f));
        }
    }
    const f = { abbrs: [A.abbr], topics: ["tribal"] };
    expect(await countBills(c, f)).toBe((await listBills(c, { ...f, limit: 5000 })).length);
  });

  it("counts no bill of a counted legislature", async () => {
    const seen: string[] = [];
    await countBills(spy(seen), { abbrs: [A.abbr, B.abbr], topics: ["agriculture"] });
    expect(seen).toHaveLength(1);
    expect(seen[0]).toContain("ml.bill_topic_counts");
    expect(seen[0]).not.toContain("search @@");
  });

  it("is not used for other words, two topics, or another filter", async () => {
    await c.query("savepoint words");
    await c.query("update ml.bill_topic_counts set query = 'old', bills = 9999999");
    for (const abbrs of SCOPES) {
      const f = { abbrs, topics: ["agriculture"] };
      expect(await countBills(c, f)).toBe(await liveCount(f));
      expect((await listBills(c, f)).map((b) => b.id)).toEqual((await listBills(c, { ...f, plan: "walk" })).map((b) => b.id));
    }
    await c.query("rollback to savepoint words");
    for (const f of [
      { topics: ["agriculture", "tribal"] },
      { topics: ["agriculture"], from: "2025-03-01" },
      { topics: ["agriculture"], stages: ["introduced"] },
      { topics: ["agriculture"], billTypes: ["appointment"] },
      { topics: ["agriculture"], abbrs: [A.abbr], session: "2025-2026" },
    ])
      expect(await countBills(c, f), JSON.stringify(f)).toBe(await liveCount(f));
  });
});

describe("a topic's first page", () => {
  const ids = async (f: Parameters<typeof listBills>[1], client: ClientBase = c) => (await listBills(client, f)).map((b) => b.id);
  const probe = (q: string) => q.includes(`limit ${SORT_LIMIT + 1}`);

  // The stored days are used only when every legislature with bills is counted, so those other test
  // files left in the shared database are counted too.
  beforeAll(async () => {
    const { rows } = await c.query<{ id: string }>(
      `select g.id from core.jurisdictions g
        where exists (select 1 from core.bills b where b.jurisdiction_id = g.id and b.removed_at is null)
          and not exists (select 1 from ml.bill_topic_counts t where t.jurisdiction_id = g.id)`,
    );
    for (const j of rows) await countTopics(j.id);
  });

  it("is the page the walk finds, read once from its newest days, without a count first", async () => {
    expect(await liveCount({ topics: ["agriculture"] })).toBeGreaterThan(SORT_LIMIT);
    for (const topic of ["agriculture", "tribal"]) {
      const f = { topics: [topic], limit: 51 };
      const seen: string[] = [];
      const page = await ids(f, spy(seen));
      expect(page).toHaveLength(51);
      expect(page).toEqual(await ids({ ...f, plan: "walk" }));
      expect(seen).toHaveLength(2);
      expect(seen[1]).toContain("b.last_action_on >=");
    }
  });

  it("holds bills with no action when the dated ones do not fill it", async () => {
    const f = { topics: ["tribal"], limit: 1000 };
    const page = await ids(f);
    expect(page).toHaveLength(await liveCount(f));
    expect(page).toEqual(await ids({ ...f, plan: "walk" }));
  });

  it("counts a later page from its cursor, and another order only when the topic is rare", async () => {
    for (const [topic, common] of [["agriculture", true], ["tribal", false]] as const) {
      const first = await ids({ topics: [topic], limit: 51 });
      for (const [more, probes] of [[{ after: first[49] }, 1], [{ sort: "earliest" as const }, common ? 0 : 1]] as const) {
        const f = { topics: [topic], limit: 51, ...more };
        const seen: string[] = [];
        expect(await ids(f, spy(seen))).toEqual(await ids({ ...f, plan: "walk" }));
        expect(seen.filter(probe)).toHaveLength(probes);
      }
    }
  });

  it("does not use the stored days while a legislature with bills is uncounted", async () => {
    await c.query("savepoint uncounted");
    await c.query("delete from ml.bill_topic_counts where jurisdiction_id = $1", [B.id]);
    const f = { topics: ["agriculture"], limit: 51 };
    const seen: string[] = [];
    expect(await ids(f, spy(seen))).toEqual(await ids({ ...f, plan: "walk" }));
    expect(seen.join()).not.toContain("b.last_action_on >=");
    await c.query("rollback to savepoint uncounted");
  });

  it("still holds the newest bills after bills are removed, added, or moved since the count", async () => {
    await c.query("savepoint moved");
    const f = { topics: ["agriculture"], limit: 51 };
    const same = async () => expect(await ids(f)).toEqual(await ids({ ...f, plan: "walk" }));
    const first = await ids(f);
    await c.query("update core.bills set last_action_on = '2026-06-01' where id = $1", [first[50]]);
    expect((await ids(f))[0]).toBe(first[50]);
    await same();
    await c.query("update core.bills set removed_at = now() where id = any($1::uuid[])", [first.slice(0, 5)]);
    await same();
    // More than the spare rows: too few bills are left since the stored day, so the list walks.
    await c.query("update core.bills set removed_at = now() where id = any($1::uuid[])", [first]);
    const seen: string[] = [];
    await ids(f, spy(seen));
    expect(seen.length).toBeGreaterThan(2);
    await same();
    await c.query("rollback to savepoint moved");
  });
});

describe("/bills with a topic", () => {
  beforeEach(() => void (reads.length = 0));
  const open = async (sp: Record<string, string>) => {
    const { default: Page } = await import("@/app/(public)/bills/(index)/page");
    renderToStaticMarkup((await Page({ searchParams: Promise.resolve(sp) })) as ReactNode as React.ReactElement);
  };

  it("starts the total only after the rows are read", async () => {
    for (const sp of [{ topic: "agriculture", from: "2025-03-01" }, { topic: "agriculture" }]) {
      reads.length = 0;
      await open(sp as Record<string, string>);
      expect(reads).toEqual(["bills-v2 starts", "bills-v2 ends", "bills-total starts", "bills-total ends"]);
    }
  });

  it("reads the total of a list without a topic beside its rows", async () => {
    await open({ from: "2025-03-01" });
    expect(reads.slice(0, 2)).toEqual(["bills-v2 starts", "bills-total starts"]);
  });
});

it("every topic has words", () => {
  for (const t of BILL_TOPICS) expect(topicQuery(t.value)).toBeTruthy();
});
