// K-1237 (decision 1004): the dot beside Followed legislators reads the bills the followed people
// sponsor from an index that holds the bill ids, not from a table page for each one. This takes the
// query the dot really sends and plans it over a private copy of core.bill_sponsors, with the
// schema's own indexes and enough rows to matter. A temporary table's old rows depend on no other
// session, so what the other test files do at the same time cannot change the plan.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import { peopleNewCount } from "@/lib/data/follows";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k1237-${t}`;
let core: Core;
let user: { id: string };
let person: string;
let run: string;
let c: Client;

type Plan = { "Node Type": string; "Index Name"?: string; "Heap Fetches"?: number; Alias?: string; Plans?: Plan[] };
const nodes = (p: Plan): Plan[] => [p, ...(p.Plans ?? []).flatMap(nodes)];

beforeAll(async () => {
  core = await makeCore(t);
  user = await makeUser(t, "Alice");
  const ws = await makeWorkspace(user.id, slug, "K1237");
  c = await admin();
  person = (await c.query<{ id: string }>("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [`K1237 ${t}`]))
    .rows[0]!.id;
  await c.query("insert into app.follows (workspace_id, person_id, added_by) values ($1, $2, $3)", [ws, person, user.id]);
  // One event newer than the follow that is no news of this person's, so the newest do not answer.
  run = (await c.query<{ id: string }>(
    `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
     values ('k1237-test', $1, 'live', 'succeeded', 'test') returning id`,
    [core.jurisdictionId],
  )).rows[0]!.id;
  const k = await c.query<{ id: string }>(
    "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'bill.introduced', 'k1237') returning id",
    [core.bills[0]!.id],
  );
  await c.query(
    `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
     values ($1, $2, 'bill.introduced', '2027-01-20', now() + interval '1 hour', '{}', $3)`,
    [k.rows[0]!.id, core.bills[0]!.id, run],
  );
  // 200 people with 100 bills each, their rows spread over the whole table as they are in production.
  await c.query("create temp table k1237_sponsors (like core.bill_sponsors including all)");
  await c.query(
    `insert into k1237_sponsors (bill_id, person_id, name_raw, kind, ordinal)
     select gen_random_uuid(), case when p = 0 then $1::uuid else md5('k1237' || p)::uuid end, 'A Sponsor', 'cosponsor', 1
       from generate_series(1, 100) b, generate_series(0, 199) p`,
    [person],
  );
  await c.query("vacuum (analyze) k1237_sponsors");
}, 60_000);

afterAll(async () => {
  await c.query("delete from core.bill_events where run_id = $1", [run]);
  await c.end();
  await cleanup(t);
  const d = await admin();
  try {
    await d.query("delete from core.people where id = $1", [person]);
    await d.query("delete from ingest.runs where id = $1", [run]);
  } finally {
    await d.end();
  }
}, 60_000);

describe("K-1237 the followed people's bills", () => {
  it("come from the index alone, without a table page for each", async () => {
    const asked: [string, unknown[]][] = [];
    await inWorkspace(user.id, slug, async (tx) => {
      const client = new Proxy(tx.client, {
        get(target, name) {
          if (name !== "query") return Reflect.get(target, name);
          return (sql: string, params: unknown[]) => {
            asked.push([sql, params]);
            return target.query(sql, params);
          };
        },
      });
      await peopleNewCount({ ...tx, client }, 1, undefined, 1);
    }, { readOnly: true });
    const older = asked.filter(([sql]) => sql.includes("mine as materialized"));
    expect(older).toHaveLength(1);
    const [sql, params] = older[0]!;
    const { rows } = await c.query<{ "QUERY PLAN": { Plan: Plan }[] }>(
      `explain (analyze, format json) ${sql.replaceAll("core.bill_sponsors", "pg_temp.k1237_sponsors")}`,
      params,
    );
    const live = nodes(rows[0]!["QUERY PLAN"][0]!.Plan).find((n) => n.Alias === "sp" && n["Node Type"].includes("Scan"))!;
    expect(live["Node Type"]).toBe("Index Only Scan");
    expect(live["Heap Fetches"]).toBe(0);
  });
});
