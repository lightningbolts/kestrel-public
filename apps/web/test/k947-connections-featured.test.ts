// K-947: the default Connections graph picks its bill from the bills_list_latest index.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { Client, type ClientBase } from "pg";
import { loadFeaturedConnectionsGraph } from "@/lib/data/connections";
import { STRONG_ANSWER } from "@/lib/connections/questions";
import { admin } from "./fixtures";

const db = new Client({ connectionString: process.env.KESTREL_WEB_DATABASE_URL });
beforeAll(() => db.connect());
afterAll(() => db.end());

/** The SQL the loader sends to choose its bill, taken from the loader itself. */
async function pickQueries(): Promise<string[]> {
  const seen: string[] = [];
  const spy = {
    query: async (text: string) => {
      if (/from core\.bills b/.test(text) && /limit 1/.test(text)) seen.push(text);
      return { rows: [] };
    },
  };
  await loadFeaturedConnectionsGraph(spy as unknown as ClientBase);
  return seen;
}

describe("the featured bill pick", () => {
  it("walks bills_list_latest, with no sort and no full read of bills", async () => {
    const queries = await pickQueries();
    expect(queries).toHaveLength(3);
    for (const text of queries) {
      await db.query("begin");
      try {
        // In small test tables a full read or a sort is cheapest, and the choice moves with the rows
        // other tests add. This asks what does not move: can the index serve the order by itself? A
        // query whose order matches no index still shows a Sort, since "off" only makes one costly.
        await db.query("set local enable_seqscan = off");
        await db.query("set local enable_bitmapscan = off");
        await db.query("set local enable_sort = off");
        const { rows } = await db.query<{ "QUERY PLAN": string }>(`explain ${text}`);
        const plan = rows.map((r) => r["QUERY PLAN"]).join("\n");
        expect(plan).toContain("bills_list_latest on bills b");
        expect(plan).not.toMatch(/\bSort\b/);
      } finally {
        await db.query("rollback");
      }
    }
  });
});

describe("K-1012: the bill the page opens on", () => {
  const J = "ocd-jurisdiction/test:k1012/government";
  let root: Client;
  beforeAll(async () => {
    root = await admin();
  });
  afterAll(() => root.end());

  it("prefers a recent bill with several related bills in its own state to a newer one with a single link", async () => {
    await root.query("begin");
    try {
      // Only the rows the pick and the map's center read: no versions behind them.
      await root.query("set local session_replication_role = replica");
      await root.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'state', 'Test', 'k1012', 'UTC', 'Test Legislature')`,
        [J],
      );
      await root.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values ($1, $1, 'lower', 'House', 'Representative', 98)`,
        [J],
      );
      const session = (
        await root.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, '2025-2026', '2025-26', 'biennium', true, '2025-01-01') returning id`,
          [J],
        )
      ).rows[0]!.id;
      const bill = async (n: number, day: string) =>
        (
          await root.query<{ id: string }>(
            `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                                     classification, stage, last_action_on, content_hash, changed_at)
             values ($1, $4, $1, 'HB', $2::int, 'HB ' || $2::int, 'A bill', array['bill'], 'introduced', $3, '\\x00', now())
             returning id`,
            [J, n, day, session],
          )
        ).rows[0]!.id;
      const others: string[] = [];
      for (let n = 10; n < 14; n++) others.push(await bill(n, "1900-01-01"));
      const connect = async (id: string, own: number, elsewhere: number, similarity = 0.9) => {
        await root.query(
          `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values ($1, uuid_v7(), 'A member', 'primary', 1)`,
          [id],
        );
        await root.query(
          `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id)
           values ($1, 'Test 1', 'amends', $2, uuid_v7(), uuid_v7())`,
          [J, id],
        );
        for (let i = 0; i < own + elsewhere; i++) {
          await root.query(
            `insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank, similarity, version_id, related_version_id, method)
             values ($1, $2, $3, $4, $5, uuid_v7(), uuid_v7(), 'k1012-test')`,
            [id, others[i], i < own, i + 1, similarity],
          );
        }
      };
      const single = await bill(1, "2999-03-03");
      const elsewhere = await bill(2, "2999-03-02");
      const several = await bill(3, "2999-03-01");
      await connect(single, 1, 0);
      await connect(elsewhere, 1, 3);
      expect((await loadFeaturedConnectionsGraph(root))?.center.id).toBe(single);
      // Four related bills, none similar enough for the map to draw: it opened on two names (K-1035).
      const faint = await bill(4, "2999-03-04");
      await connect(faint, 4, 0, 0.3);
      await connect(several, 3, 0);
      const opened = (await loadFeaturedConnectionsGraph(root))!;
      expect(opened.center.id).toBe(several);
      // What the map draws is what was counted, so "What is like it?" has a strong answer.
      const like = opened.edges.filter((e) => e.kind === "similar" && [e.from, e.to].includes(opened.center.key));
      expect(like.length).toBeGreaterThanOrEqual(STRONG_ANSWER);
      // Three are enough: a bill with ten is not read past its third (K-1035 review).
      for (let n = 14; n < 20; n++) others.push(await bill(n, "1900-01-01"));
      const crowd = await bill(5, "2999-03-05");
      await connect(crowd, 10, 0);
      const sent: string[] = [];
      const spy = { query: (sql: string, params?: unknown[]) => (sent.push(sql), root.query(sql, params)) };
      expect((await loadFeaturedConnectionsGraph(spy as unknown as ClientBase))?.center.id).toBe(crowd);
      const rich = sent.find((q) => q.includes("related_bills") && q.includes("bill_sponsors"))!;
      for (const off of ["seqscan", "hashjoin", "mergejoin", "sort"]) await root.query(`set local enable_${off} = off`);
      type Node = { Alias?: string; "Actual Loops": number; Plans?: Node[] };
      const walk = (n: Node): Node[] => [n, ...(n.Plans ?? []).flatMap(walk)];
      const { rows } = await root.query<{ "QUERY PLAN": { Plan: Node }[] }>(`explain (analyze, format json) ${rich}`);
      const looked = walk(rows[0]!["QUERY PLAN"][0]!.Plan).find((n) => n.Alias === "o")!;
      expect(looked["Actual Loops"]).toBe(STRONG_ANSWER);
      await root.query("delete from core.bills where id = $1", [crowd]);
      // A related bill that was removed is not drawn, so it does not count either.
      await root.query("update core.bills set removed_at = now() where id = $1", [others[0]]);
      expect((await loadFeaturedConnectionsGraph(root))?.center.id).not.toBe(several);
    } finally {
      await root.query("rollback");
    }
  });
});
