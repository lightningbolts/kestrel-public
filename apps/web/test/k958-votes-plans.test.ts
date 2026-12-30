// K-958 (decision 0860): every votes read is indexed. Seeds one legislature of 400 members and 1,500
// roll calls (600,000 casts) with its rollup rows, inside one transaction that is rolled back, runs a
// legislator, a bill, a member with no votes, and the path finder through a recording client, and
// explains every query the votes module sent: no full scan, and core.vote_casts only by vote, or by
// person and vote. The measured rows, time, and buffers go beside the screenshots for the PR.
import { mkdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { Client, ClientBase } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { findConnectionPath, loadConnectionsGraph } from "@/lib/data/connections";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

const t = tag();
const MEMBERS = 400;
const VOTES = 1500;
let core: Core;
let c: Client;
const ids = { rare: "", rebel: "", early: "", loyal: "", silent: "", bill: "" };

// Small lists (districts, chambers, sessions) are read whole at any size.
const BIG = new Set(["people", "person_roles", "bills", "votes", "vote_casts", "member_vote_pairs", "member_party_breaks", "member_newest_breaks", "member_session_votes"]);

type Logged = { sql: string; params: unknown[]; read: string };
type PlanNode = {
  "Node Type": string; "Relation Name"?: string; "Index Name"?: string; "Index Cond"?: string; "Actual Rows": number;
  "Shared Hit Blocks": number; "Shared Read Blocks": number; Plans?: PlanNode[];
};
const walk = (n: PlanNode): PlanNode[] => [n, ...(n.Plans ?? []).flatMap(walk)];

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  await c.query("begin");
  const session = (await c.query<{ id: string }>("select session_id as id from core.bills where id = $1", [core.bills[0]!.id])).rows[0]!.id;
  const j = core.jurisdictionId;
  await c.query("create temp table m on commit drop as select g as n, gen_random_uuid() as id from generate_series(1, $1::int) g", [MEMBERS + 1]);
  await c.query("insert into core.people (id, full_name, sort_name) select id, 'Member ' || n, 'Member ' || n from m");
  // Everyone else the table holds, so the planner sees a real table's size.
  await c.query("insert into core.people (full_name, sort_name) select 'Other ' || g, 'Other ' || g from generate_series(1, 20000) g");
  await c.query(
    `insert into core.person_roles (person_id, chamber_id, party, start_date) select id, $1, case when n % 2 = 0 then 'Democratic' else 'Republican' end, '2027-01-01' from m`,
    [core.lower],
  );
  await c.query(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
     select $1, $2, $3, 'HB', g, 'HB ' || g, 'Plan bill ' || g, 'introduced', '\\x00', now() from generate_series(1001, 2500) g`,
    [j, session, core.lower],
  );
  await c.query("create temp table v on commit drop as select row_number() over (order by base_number)::int as n, id as bill_id, gen_random_uuid() as id from core.bills where jurisdiction_id = $1 and base_number > 1000", [j]);
  await c.query(
    `insert into core.votes (id, session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind, result, reported_counts, counts_match, source_key)
     select id, $1, $2, bill_id, '2027-01-15'::date + n / 15, 'Final passage', 'passage', 'majority_elected', 'roll_call', 'pass', '{"aye": 1, "nay": 1}', true, 'plan-' || $3 || '-' || n from v`,
    [session, core.lower, t],
  );
  // K-1031: the bill read below has passed both chambers and come back: six deciding votes of 400
  // members each, with 60 more votes that are not read.
  await c.query(
    `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind, result, reported_counts, counts_match, source_key)
     select $1, case when g % 2 = 0 then $2 else $3 end, (select bill_id from v where n = 700), '2027-06-01'::date + g, 'Motion',
            case when g > 60 then 'passage' else 'amendment' end, 'majority_elected', 'roll_call', 'pass', '{"aye": 1, "nay": 1}', true, 'plan-more-' || $4 || '-' || g
       from generate_series(1, 65) g`,
    [session, core.lower, core.upper, t],
  );
  // 40,000 more roll calls of an earlier session, so the planner sees a real table's size.
  await c.query(
    `with s as (insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
                values ($1, '2025-2026', '2025-26 session', 'biennium', true, '2025-01-13') returning id)
     insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind, threshold, record_kind, result, reported_counts, counts_match, source_key)
     select s.id, $2, '2025-01-15'::date + g / 100, 'Motion', 'procedural', 'majority_elected', 'roll_call', 'pass', '{"aye": 1, "nay": 1}', true, 'plan-old-' || $3 || '-' || g
       from s, generate_series(1, 40000) g`,
    [j, core.upper, t],
  );
  // Member 2 breaks with their party on every vote, member 4 on one in 100, member 6 only on the
  // oldest 200, member 8 never, others on a few.
  await c.query(
    `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote)
     select v.id, m.id, 'M', case when (m.n % 2 = 0) <> (m.n = 2 or (m.n = 4 and v.n % 100 = 0) or (m.n = 6 and v.n <= 200) or (m.n > 4 and m.n not in (6, 8) and (m.n * 7 + v.n) % 61 = 0)) then 'aye' else 'nay' end,
            case when m.n % 2 = 0 then 'Democratic' else 'Republican' end
       from v cross join m where m.n <= $1::int`,
    [MEMBERS],
  );
  await c.query(
    `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote)
     select x.id, m.id, 'M', case when (m.n % 2 = 0) <> ((m.n * 7 + x.nth) % 11 = 0) then 'aye' else 'nay' end, case when m.n % 2 = 0 then 'Democratic' else 'Republican' end
       from (select id, row_number() over (order by voted_on)::int as nth from core.votes where source_key like 'plan-more-' || $2 || '-%' and motion_kind = 'passage') x
       cross join m where m.n <= $1::int`,
    [MEMBERS, t],
  );
  await c.query(
    `insert into ml.member_party_breaks (person_id, session_id, vote_id, jurisdiction_id)
     select c.person_id, $1, c.vote_id, $2 from core.vote_casts c join v on v.id = c.vote_id where (c.party_at_vote = 'Democratic') <> (c.position = 'aye')`,
    [session, j],
  );
  // As the votes job keeps them: each member's newest eight.
  await c.query(
    `insert into ml.member_newest_breaks (person_id, session_id, voted_on, vote_id, jurisdiction_id)
     select person_id, session_id, voted_on, vote_id, jurisdiction_id
       from (select b.*, v.voted_on, row_number() over (partition by b.person_id order by v.voted_on desc, v.id desc) as nth
               from ml.member_party_breaks b join core.votes v on v.id = b.vote_id where b.jurisdiction_id = $1) x
      where nth <= 8`,
    [j],
  );
  await c.query(
    `insert into ml.member_session_votes (person_id, session_id, jurisdiction_id, roll_calls, last_voted_on, aye, nay, not_voting, broke, computed_at)
     select m.id, $1, $2, 1500, '2027-04-25', 750, 750, 0, (select count(*) from ml.member_party_breaks b where b.person_id = m.id), now() from m where n <= $3::int`,
    [session, j, MEMBERS],
  );
  await c.query(
    `insert into ml.member_vote_pairs (person_id, other_id, session_id, chamber_id, jurisdiction_id, same, compared, kind, rank)
     select a.id, b.id, $1, $2, $3, 900, 1500, k.kind, k.rank
       from m a cross join (select 'closest' as kind, g as rank from generate_series(1, 5) g union all select 'cross_party', g from generate_series(1, 5) g union all select 'furthest', g from generate_series(1, 3) g) k
       join m b on b.n = 1 + (a.n + k.rank * 7 + length(k.kind)) % $4::int
      where a.n <= $4::int and a.id <> b.id`,
    [session, core.lower, j, MEMBERS],
  );
  for (const table of ["core.people", "core.person_roles", "core.bills", "core.votes", "core.vote_casts", "ml.member_party_breaks", "ml.member_newest_breaks", "ml.member_session_votes", "ml.member_vote_pairs"]) await c.query(`analyze ${table}`);
  const member = async (n: number) => (await c.query<{ id: string }>("select id from m where n = $1", [n])).rows[0]!.id;
  Object.assign(ids, { rebel: await member(2), rare: await member(4), early: await member(6), loyal: await member(8), silent: await member(MEMBERS + 1) });
  ids.bill = (await c.query<{ bill_id: string }>("select bill_id from v where n = 700")).rows[0]!.bill_id;
}, 120_000);

afterAll(async () => {
  if (c) {
    await c.query("rollback");
    await c.end();
  }
  await cleanup(t);
});

describe("K-958 query plans on a large set", () => {
  it("reads votes through indexes only, and casts only by vote or by person and vote", async () => {
    const log: Logged[] = [];
    let read = "";
    const client = {
      query: async (sql: string, params?: unknown[]) => {
        const sp = /^savepoint (\w+)/.exec(sql);
        if (sp) read = sp[1]!;
        else if (/^\s*(select|with)\b/i.test(sql)) log.push({ sql, params: params ?? [], read });
        return c.query(sql, params);
      },
    } as unknown as ClientBase;
    const count = async (id: string, kind: "person" | "bill") => {
      const g = (await loadConnectionsGraph(client, kind, id))!;
      return [g.edges.filter((e) => e.kind === "votes_with").length, g.edges.filter((e) => e.kind === "vote_break").length];
    };
    expect((await count(ids.rare, "person"))[1]).toBe(8);
    expect((await count(ids.early, "person"))[1]).toBe(8);
    expect((await count(ids.loyal, "person"))[1]).toBe(0);
    const rebel = await count(ids.rebel, "person");
    expect(rebel[0]).toBeGreaterThan(5);
    expect(rebel[1]).toBe(8);
    expect(await count(ids.silent, "person")).toEqual([0, 0]);
    const onBill = await count(ids.bill, "bill");
    expect(onBill[1]).toBeGreaterThan(100);
    const path = await findConnectionPath(client, { kind: "person", id: ids.rare }, { kind: "bill", id: ids.bill });
    expect(path!.steps[1]!.via!.kind).toBe("voted");

    const ours = new Set(["conn_bill_votes", "conn_member_pairs", "conn_member_session", "conn_member_breaks", "conn_member_chamber", "conn_direct_cast"]);
    const mine = log.filter((q) => ours.has(q.read));
    expect(new Set(mine.map((q) => q.read))).toEqual(ours);
    const best = new Map<string, string>();
    for (const q of mine) {
      const { rows } = await c.query<{ "QUERY PLAN": { Plan: PlanNode; "Execution Time": number }[] }>(`explain (analyze, buffers, format json) ${q.sql}`, q.params);
      const top = rows[0]!["QUERY PLAN"][0]!;
      const nodes = walk(top.Plan);
      const who = Object.entries(ids).find(([, id]) => id === q.params[0])?.[0];
      const name = `${q.read}${q.read === "conn_member_breaks" ? ` (${who})` : ""}`;
      expect(nodes.filter((n) => n["Node Type"] === "Seq Scan" && BIG.has(n["Relation Name"] ?? "")).map((n) => n["Relation Name"]), name).toEqual([]);
      for (const n of nodes.filter((x) => x["Index Name"]?.startsWith("vote_casts"))) expect(n["Index Cond"], name).toContain("vote_id");
      const buffers = top.Plan["Shared Hit Blocks"] + top.Plan["Shared Read Blocks"];
      const steps = nodes.map((n) => `${n["Node Type"]} ${n["Index Name"] ?? n["Relation Name"] ?? ""} ${n["Actual Rows"]} rows, ${n["Shared Hit Blocks"] + n["Shared Read Blocks"]} buffers`);
      expect(buffers, `${name}\n${steps.join("\n")}`).toBeLessThan(500);
      best.set(name, `${name}: ${top.Plan["Actual Rows"]} rows, ${top["Execution Time"].toFixed(2)} ms, ${buffers} buffers; ${nodes.flatMap((n) => n["Index Name"] ?? []).join(", ")}`);
    }
    try {
      const dir = join(homedir(), "kestrel-runs", "shots", "K-958");
      mkdirSync(dir, { recursive: true });
      writeFileSync(join(dir, "plans.txt"), [...best.values()].join("\n") + "\n");
    } catch {
      // The report is for the pull request; the expectations above are the check.
    }
  }, 60_000);
});
