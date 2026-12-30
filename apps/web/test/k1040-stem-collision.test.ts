// K-1040 (decision 0910), second round: one housing/house rule shared by bill search, boards,
// topic pages, previews and alerts. The cases come from the same JSON fixture the Python worker
// tests read (packages/schema/fixtures/stem_collision_cases.json), so the two copies cannot drift.
// Also checks topic pages agree, topic previews match every case, and a query without the rule
// ("house") sends the same SQL and parameters as origin/main.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { billListWhere, billSearchSql, countBills, listBillsInOrder, searchMarks } from "@/lib/data/public";
import { topicBills, topicCube, topicFulltext, topicStateSide } from "@/lib/data/topicCompare";
import { validateStartBills } from "@/lib/data/startTopics";
import { shortTitleMatch } from "@/lib/data/stemCollision";
import { voteRecord } from "@/lib/data/voteRecord";
import { previewTopicAlert } from "@/lib/data/topicAlerts";
import { interpretTopic } from "@/lib/topics/interpret";
import { admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

type Case = {
  name: string;
  query: string;
  title: string;
  description: string | null;
  subjects: string[];
  expected: boolean;
};
const fixture = JSON.parse(
  readFileSync(
    fileURLToPath(new URL("../../../packages/schema/fixtures/stem_collision_cases.json", import.meta.url)),
    "utf8",
  ),
) as { cases: Case[] };

const t = tag();
const slug = `k1040-stem-${t}`;
const TODAY = "2027-02-10";
let c: Client;
let core: Core;
let owner: { id: string };
let runId: string;
const billIds: string[] = [];
let sessionId = "";

async function addBill(i: number, f: Case): Promise<string> {
  const n = 2000 + i;
  const r = await c.query<{ id: string }>(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                             title, description, subjects, stage, introduced_on, last_action_on,
                             content_hash, changed_at)
     values ($1, $2, $3, 'HB', $4::int, 'HB ' || $4::int, $5, $6, $7, 'in_committee', $8, $8, '\\x00', now())
     returning id`,
    [core.jurisdictionId, sessionId, core.lower, n, f.title, f.description, f.subjects, TODAY],
  );
  return r.rows[0]!.id;
}

beforeAll(async () => {
  c = await admin();
  core = await makeCore(t);
  await c.query("update core.jurisdictions set kind = 'territory' where id = $1", [core.jurisdictionId]);
  sessionId = (
    await c.query<{ session_id: string }>("select session_id from core.bills where id = $1", [core.bills[0]!.id])
  ).rows[0]!.session_id;
  for (const [i, one] of fixture.cases.entries()) billIds.push(await addBill(i, one));
  owner = await makeUser(t, "Stem");
  await makeWorkspace(owner.id, slug, "Stem firm");
  runId = (
    await c.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
       values ('k1040-test', $1, 'live', 'succeeded', 'test') returning id`,
      [core.jurisdictionId],
    )
  ).rows[0]!.id;
  // One bill has indexed text, so topicFulltext runs its main-filter query too.
  const version = (
    await c.query<{ id: string }>(
      `insert into core.bill_versions
         (bill_id, source_version_key, version_label, version_date, ordinal, url, text_sha256, text_object_key)
       values ($1, $2, 'Original', '2026-01-01', 1, 'https://example.test/text',
               sha256(convert_to($3, 'UTF8')), 'text/test')
       returning id`,
      [billIds[0]!, `k1040-${t}`, "A House bill about housing"],
    )
  ).rows[0]!.id;
  await c.query(
    `insert into core.bill_text_search
       (version_id, chunk, bill_id, session_id, stage, version_date, ordinal, latest,
        text_sha256, chunker, char_start, char_end, doc)
     values ($1, 0, $2, $3, 'in_committee', '2026-01-01', 1, true,
             sha256(convert_to($4, 'UTF8')), 1, 0, $5, to_tsvector('english', $4))`,
    [version, billIds[0]!, sessionId, "A House bill about housing", "A House bill about housing".length],
  );
}, 60_000);

afterAll(async () => {
  await c.query("delete from core.bill_events where run_id = $1", [runId]);
  await c.query("delete from ingest.runs where id = $1", [runId]);
  await c.end();
  await cleanup(t);
});

describe("the shared housing/house cases", () => {
  it("has every required case and unique names", () => {
    const names = fixture.cases.map((x) => x.name);
    expect(names.length).toBeGreaterThanOrEqual(18);
    expect(new Set(names).size).toBe(names.length);
    for (const q of ["housing", '"affordable housing"', "housing or rent", "housing -tax", "house", "house or housing", "housing's", "unhoused", "warehouse"]) {
      expect(fixture.cases.some((x) => x.query === q), q).toBe(true);
    }
    expect(fixture.cases.some((x) => x.subjects.includes("SPEAKER OF THE HOUSE"))).toBe(true);
    expect(fixture.cases.some((x) => x.title === "House Bill 1201")).toBe(true);
    expect(fixture.cases.some((x) => /House and housing/i.test(x.title))).toBe(true);
  });

  for (const [i, one] of fixture.cases.entries()) {
    it(one.name, async () => {
      const filters = { abbrs: [core.abbr], q: one.query };
      const rows = (await listBillsInOrder(c, { ...filters, limit: 100 })).rows;
      expect(rows.map((r) => r.id).includes(billIds[i]!)).toBe(one.expected);
      expect(rows.length).toBe(await countBills(c, filters));
    });
  }
});

describe("the shared cases in the other bill searches", () => {
  for (const [i, one] of fixture.cases.entries()) {
    it(`${one.name}: vote search and starter bills`, async () => {
      const params: unknown[] = [billIds[i]!];
      const where = billSearchSql(one.query, core.abbr, params);
      const found = await c.query(
        `select 1 from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id where b.id = $1 and ${where}`,
        params,
      );
      expect(found.rows.length === 1).toBe(one.expected);
      const topic = { ...interpretTopic(one.query), bills: one.query };
      const ok = await validateStartBills(c, { topic, ids: [billIds[i]!], abbrs: [core.abbr], today: TODAY });
      expect(ok).toBe(one.expected);
    });
  }
});

describe("the short title arm of the voting record", () => {
  it("tests the short title's own words, whatever the official title says", async () => {
    const match = async (q: string, shortTitle: string | null) =>
      (
        await c.query<{ m: boolean }>(
          `select ${shortTitleMatch("b", q, "websearch_to_tsquery('english', $1)")} as m
             from (select $2::text as short_title, 'Directing the Speaker of the House' as title) b`,
          [q, shortTitle],
        )
      ).rows[0]!.m;
    expect(await match("housing", "Affordable Housing Act")).toBe(true);
    expect(await match("housing", "House and Housing Act")).toBe(true);
    expect(await match("housing", "House Rules Act")).toBe(false);
    expect(await match("housing", null)).toBe(false);
    expect(await match("house", "House Rules Act")).toBe(true);
  });
});

describe("topic pages agree for housing and skip House-only bills", () => {
  it("cube, rows and state side have the same bills and count", async () => {
    const q = "housing";
    const houseOnly = billIds[fixture.cases.findIndex((x) => x.name === "housing skips House Bill")]!;
    const both = billIds[fixture.cases.findIndex((x) => x.name === "housing finds a bill with both words")]!;
    // The same query may also match a case whose own query was different (for example
    // "housing -tax" with its title "Housing and tax credits").
    const cube = await topicCube(c, q, TODAY);
    const rows = await topicBills(c, { q, abbr: core.abbr, pageSize: 100, today: TODAY });
    const side = await topicStateSide(c, { q, headingsQuery: "", abbr: core.abbr, today: TODAY });
    expect(side).not.toBeNull();
    const cubeCount = cube.cells.filter((x) => x.abbr === core.abbr).reduce((n, x) => n + x.bills, 0);
    expect(cubeCount).toBe(rows.total);
    expect(side!.enacted + side!.open + side!.ended).toBe(rows.total);
    expect(side!.bills.map((r) => r.id)).not.toContain(houseOnly);
    expect(rows.rows.map((r) => r.id)).not.toContain(houseOnly);
    expect(rows.rows.map((r) => r.id)).toContain(both);
    expect(rows.total).toBeGreaterThan(0);
  });
});

describe("topic preview agrees with every shared case", () => {
  for (const [i, one] of fixture.cases.entries()) {
    it(one.name, async () => {
      const billId = billIds[i]!;
      const key = await c.query<{ id: string }>(
        "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'stage.changed', $2) returning id",
        [billId, `k1040-${t}-${i}`],
      );
      const event = await c.query<{ event_id: string }>(
        `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
         values ($1, $2, 'stage.changed', current_date, now(), '{}', $3) returning event_id`,
        [key.rows[0]!.id, billId, runId],
      );
      try {
        const preview = await inWorkspace(owner.id, slug, (tx) =>
          previewTopicAlert(tx, {
            said: one.query,
            q: one.query,
            text: false,
            places: [core.abbr],
            types: ["stage.changed"],
            channels: ["in_app"],
          }),
        );
        expect(preview.count).toBe(one.expected ? 1 : 0);
        expect(preview.examples.some((e) => e.id === billId)).toBe(one.expected);
      } finally {
        await c.query("delete from core.bill_events where event_id = $1", [event.rows[0]!.event_id]);
        await c.query("delete from core.event_keys where id = $1", [key.rows[0]!.id]);
      }
    });
  }
});

type Seen = { text: string; values: unknown[] };
function record(client: Client): { proxy: Client; seen: Seen[] } {
  const seen: Seen[] = [];
  const proxy = new Proxy(client, {
    get(target, prop, receiver) {
      if (prop !== "query") return Reflect.get(target, prop, receiver);
      return (text: string, values?: unknown[]) => {
        seen.push({ text, values: values ?? [] });
        return target.query(text, values);
      };
    },
  });
  return { proxy, seen };
}
const uuidLike = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const norm = (values: unknown[]): unknown[] =>
  values.map((v) =>
    typeof v === "string" && uuidLike.test(v)
      ? "<uuid>"
      : v === core.abbr
        ? "<abbr>"
        : Array.isArray(v)
          ? norm(v)
          : v,
  );
const onlySearch = (seen: Seen[]) => seen.filter((x) => x.text.includes("b.search @@")).map((x) => ({ text: x.text, values: norm(x.values) }));

describe("inactive queries (house) keep the old SQL and parameters", () => {
  it("billListWhere and billSearchSql", () => {
    const params: unknown[] = [];
    expect({ where: billListWhere({ q: "house" }, params), params }).toMatchSnapshot();
    const p2: unknown[] = [];
    expect({ sql: billSearchSql("house", null, p2), params: p2 }).toMatchSnapshot();
  });

  it("searchMarks", async () => {
    const rec = record(c);
    await searchMarks(rec.proxy, [billIds[fixture.cases.findIndex((x) => x.name === "housing skips House Bill")]!], "house");
    expect(rec.seen.map((x) => ({ text: x.text, values: norm(x.values) }))).toMatchSnapshot();
  });

  it("topicCube, topicBills and topicFulltext", async () => {
    const rc = record(c);
    await topicCube(rc.proxy, "house", TODAY);
    expect(onlySearch(rc.seen)).toMatchSnapshot();
    const rb = record(c);
    await topicBills(rb.proxy, { q: "house", abbr: core.abbr, pageSize: 5, today: TODAY });
    expect(rb.seen.map((x) => ({ text: x.text, values: norm(x.values) }))).toMatchSnapshot();
    const rf = record(c);
    await topicFulltext(rf.proxy, { q: "house", mainQuery: "house", pageSize: 5 });
    expect(onlySearch(rf.seen)).toMatchSnapshot();
  });

  it("topicStateSide", async () => {
    const r = record(c);
    await topicStateSide(r.proxy, { q: "house", headingsQuery: "", abbr: core.abbr, today: TODAY });
    expect(onlySearch(r.seen)).toMatchSnapshot();
  });

  it("validateStartBills", async () => {
    const r = record(c);
    const topic = interpretTopic("house");
    await validateStartBills(r.proxy, {
      topic,
      ids: ["00000000-0000-0000-0000-000000000001"],
      abbrs: [core.abbr],
      today: TODAY,
    });
    expect(r.seen.map((x) => ({ text: x.text, values: norm(x.values) }))).toMatchSnapshot();
  });

  it("voteRecord, including the short_title arm", async () => {
    const person = (
      await c.query<{ id: string }>(
        "insert into core.people (full_name, sort_name) values ($1, $1) returning id",
        [`K1040 voter ${t}`],
      )
    ).rows[0]!.id;
    try {
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date)
         values ($1, $2, 'Democratic', '2027-01-11')`,
        [person, core.lower],
      );
      await c.query(
        `insert into ml.member_vote_refreshes (jurisdiction_id, refreshed_at)
         values ($1, now()) on conflict (jurisdiction_id) do update set refreshed_at = now()`,
        [core.jurisdictionId],
      );
      await c.query(
        `insert into ml.member_session_votes
           (person_id, session_id, jurisdiction_id, roll_calls, last_voted_on, aye, nay, not_voting, broke, computed_at)
         values ($1, $2, $3, 1, '2027-02-01', 1, 0, 0, 0, now())`,
        [person, sessionId, core.jurisdictionId],
      );
      const r = record(c);
      await voteRecord(r.proxy, person, { session: sessionId, filter: "all", q: "house", before: null });
      expect(
        r.seen
          .filter((x) => x.text.includes("b.search @@"))
          .map((x) => ({ text: x.text, values: norm(x.values) })),
      ).toMatchSnapshot();
    } finally {
      await c.query("delete from ml.member_session_votes where person_id = $1", [person]);
      await c.query("delete from core.person_roles where person_id = $1", [person]);
      await c.query("delete from core.people where id = $1", [person]);
    }
  });

  it("topic preview", async () => {
    const r = record(c);
    await inWorkspace(owner.id, slug, (tx) =>
      previewTopicAlert({ ...tx, client: r.proxy }, {
        said: "house",
        q: "house",
        text: false,
        places: [core.abbr],
        types: ["stage.changed"],
        channels: ["in_app"],
      }),
    );
    expect(r.seen.map((x) => ({ text: x.text, values: norm(x.values) }))).toMatchSnapshot();
  });
});

