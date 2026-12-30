// K-1045 (decision 0916): the Housing topic does not count "House" as housing, while other
// topics keep the SQL and parameters they sent before, old stored topic counts are ignored, and
// the stored topic key marks a colliding topic.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { BILL_TOPICS, topicQuery } from "@/lib/bill-filters";
import { billListWhere, countBills, listBills, type BillListFilters } from "@/lib/data/public";
import { topicKey } from "@/lib/data/stemCollision";
import { admin } from "./fixtures";

const A = { id: "ocd-jurisdiction/test:k1045a/government", abbr: "k1045a" };
const B = { id: "ocd-jurisdiction/test:k1045b/government", abbr: "k1045b" };
const ids: Record<string, string> = {};
let c: Client;

async function liveCount(f: BillListFilters): Promise<number> {
  const params: unknown[] = [];
  const where = billListWhere(f, params);
  const { rows } = await c.query<{ n: number }>(
    `select count(*)::int as n from core.bills b where ${where.join(" and ")}`,
    params,
  );
  return rows[0]!.n;
}

async function storeTopic(
  jur: string,
  topic: string,
  query: string,
  bills: number,
  newest: string[],
): Promise<void> {
  await c.query(
    `insert into ml.bill_topic_counts (topic, jurisdiction_id, query, bills, newest, counted_at)
     values ($1, $2, $3, $4, $5::date[], now())
     on conflict (topic, jurisdiction_id) do update set
       query = excluded.query, bills = excluded.bills, newest = excluded.newest,
       counted_at = excluded.counted_at`,
    [topic, jur, query, bills, newest],
  );
}

/** Store the topic's live count and newest days for one legislature, as the job would. */
async function storeLiveTopic(jur: string, topic: string, key: string): Promise<void> {
  const params: unknown[] = [jur];
  const where = billListWhere({ topics: [topic] }, params);
  const cond = where.join(" and ");
  const count = (
    await c.query<{ n: number }>(
      `select count(*)::int as n from core.bills b where b.jurisdiction_id = $1 and ${cond}`,
      params,
    )
  ).rows[0]!.n;
  const newest = (
    await c.query<{ days: string[] }>(
      `select coalesce(array_agg(d order by d desc), '{}') as days
         from (select b.last_action_on::text as d from core.bills b
                where b.jurisdiction_id = $1 and ${cond} and b.last_action_on is not null
                order by b.last_action_on desc limit 64) x`,
      params,
    )
  ).rows[0]!.days;
  await storeTopic(jur, topic, key, count, newest);
}

async function addBill(jur: string, sessionId: string, n: number, title: string, day: number): Promise<string> {
  const { rows } = await c.query<{ id: string }>(
    `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title,
                             stage, last_action_on, content_hash, changed_at)
     values ($1, $2, 'HB', $3::int, 'HB ' || $3::int, $4, 'in_committee',
             date '2025-02-01' + $5::int, '\\x00', now())
     returning id`,
    [jur, sessionId, n, title, day],
  );
  return rows[0]!.id;
}

beforeAll(async () => {
  c = await admin();
  await c.query("begin isolation level repeatable read");
  for (const j of [A, B]) {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'territory', $1, $2, 'America/Chicago', 'Test Legislature')`,
      [j.id, j.abbr],
    );
    await c.query(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2025-2026', '2025-26', 'biennium', true, '2025-01-01')`,
      [j.id],
    );
  }
  const session = async (jur: string) =>
    (await c.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [jur])).rows[0]!.id;
  const a = await session(A.id);
  const b = await session(B.id);
  ids.housePublic = await addBill(A.id, a, 1, "House rules for public records", 1);
  ids.publicHousing = await addBill(A.id, a, 2, "Public housing authority", 2);
  ids.tenantHouse = await addBill(A.id, a, 3, "Tenant protections; Speaker of the House", 3);
  ids.bothWords = await addBill(A.id, a, 4, "House and public housing policy", 4);
  ids.housePublicTax = await addBill(A.id, a, 5, "House rules for public tax records", 5);
  ids.houseOnly = await addBill(A.id, a, 6, "Speaker of the House", 6);
  ids.bHousePublic = await addBill(B.id, b, 1, "House public works committee", 1);
  ids.bPublicHousing = await addBill(B.id, b, 2, "Public housing program", 2);
  ids.bTenant = await addBill(B.id, b, 3, "Tenant protections", 3);
  await c.query("analyze core.bills");
}, 60_000);

afterAll(async () => {
  try {
    await c.query("rollback");
  } finally {
    await c.end();
  }
});

const keysFixture = JSON.parse(
  readFileSync(
    fileURLToPath(new URL("../../../packages/schema/fixtures/topic_keys.json", import.meta.url)),
    "utf8",
  ),
) as { keys: Record<string, string> };

describe("inactive topics keep the old SQL and parameters", () => {
  it("single inactive topic", () => {
    const params: unknown[] = [];
    expect({ where: billListWhere({ topics: ["agriculture"] }, params), params }).toMatchSnapshot();
  });

  it("several inactive topics", () => {
    const params: unknown[] = [];
    expect({ where: billListWhere({ topics: ["education", "taxes"] }, params), params }).toMatchSnapshot();
  });
});

describe("the stored topic key", () => {
  it("marks only the colliding topic and matches the shared keys for all 22 topics", () => {
    expect(Object.keys(keysFixture.keys)).toHaveLength(22);
    for (const t of BILL_TOPICS) {
      expect(topicKey(t.query), t.value).toBe(keysFixture.keys[t.value]);
    }
    expect(topicKey(topicQuery("housing")!)).toBe(`${topicQuery("housing")} [housing is not house]`);
    expect(topicKey(topicQuery("taxes")!)).toBe(topicQuery("taxes"));
  });
});

describe("/bills topic Housing is not House", () => {
  it("skips a House-and-public bill and keeps public housing, a tenant bill saying House, and both words", async () => {
    const f = { abbrs: [A.abbr], topics: ["housing"] };
    const rows = await listBills(c, { ...f, limit: 100 });
    const found = new Set(rows.map((r) => r.id));
    expect(found.has(ids.housePublic!)).toBe(false);
    expect(found.has(ids.houseOnly!)).toBe(false);
    expect(found.has(ids.publicHousing!)).toBe(true);
    expect(found.has(ids.tenantHouse!)).toBe(true);
    expect(found.has(ids.bothWords!)).toBe(true);
    const total = await countBills(c, f);
    expect(total).toBe(rows.length);
    expect(total).toBe(await liveCount(f));
    const paged: string[] = [];
    let after: string | null = null;
    for (let i = 0; i < 20; i += 1) {
      const page = await listBills(c, { ...f, limit: 1, after });
      if (page.length === 0) break;
      paged.push(...page.map((r) => r.id));
      after = page[page.length - 1]!.id;
    }
    expect(paged).toEqual(rows.map((r) => r.id));
    expect(paged).toHaveLength(total);
  });

  it("keeps a House bill that matches another chosen topic", async () => {
    for (const topics of [["housing", "taxes"], ["taxes", "housing"]]) {
      const f = { abbrs: [A.abbr], topics };
      const rows = await listBills(c, { ...f, limit: 100 });
      const found = new Set(rows.map((r) => r.id));
      expect(found.has(ids.housePublicTax!), topics.join("+")).toBe(true);
      expect(found.has(ids.publicHousing!), topics.join("+")).toBe(true);
      expect(found.has(ids.housePublic!), topics.join("+")).toBe(false);
      expect(found.has(ids.houseOnly!), topics.join("+")).toBe(false);
      expect(await countBills(c, f)).toBe(rows.length);
    }
  });
});

describe("stored topic rows with the old key", () => {
  it("are ignored in totals and the first page with old rows, none, and only some recounted", async () => {
    const words = topicQuery("housing")!;
    const newKey = topicKey(words);
    const jurs = (
      await c.query<{ id: string }>(
        `select g.id from core.jurisdictions g
          where exists (select 1 from core.bills b where b.jurisdiction_id = g.id and b.removed_at is null)`,
      )
    ).rows;
    const fAll = { topics: ["housing"] };
    const fAB = { abbrs: [A.abbr, B.abbr], topics: ["housing"] };
    const firstPage = async () => ({
      auto: (await listBills(c, { topics: ["housing"], limit: 2 })).map((r) => r.id),
      walk: (await listBills(c, { topics: ["housing"], limit: 2, plan: "walk" })).map((r) => r.id),
    });
    const expectLive = async () => {
      expect(await countBills(c, fAll)).toBe(await liveCount(fAll));
      expect(await countBills(c, fAB)).toBe(await liveCount(fAB));
      const pages = await firstPage();
      expect(pages.auto).toEqual(pages.walk);
    };

    await c.query("savepoint k1045_stored");
    try {
      // Old rows: the plain words, as the job wrote before this change.
      for (const j of jurs) await storeTopic(j.id, "housing", words, 9999999, ["2099-01-01"]);
      await expectLive();

      // No rows at all.
      await c.query("delete from ml.bill_topic_counts where topic = 'housing'");
      await expectLive();

      // Some legislatures recounted with the new key, B still on the old row.
      for (const j of jurs) if (j.id !== B.id) await storeLiveTopic(j.id, "housing", newKey);
      await storeTopic(B.id, "housing", words, 9999999, ["2099-01-01"]);
      await expectLive();

      // Every legislature recounted with the new key.
      for (const j of jurs) await storeLiveTopic(j.id, "housing", newKey);
      await expectLive();
    } finally {
      await c.query("rollback to savepoint k1045_stored");
      await c.query("release savepoint k1045_stored");
    }
  });
});
