// K-1072: who is behind a topic's bills (decision 0936). The rows are made in one transaction that
// is rolled back, so nothing is left in the database.
import type { Client } from "pg";
import { PassThrough } from "node:stream";
import { renderToPipeableStream } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { matchedIds, topicOrgs, topicSponsors, topicTestimony, type TopicOrg, type TopicSponsors, type TopicTestimony } from "@/lib/data/topicPeople";
import type { PeopleReads } from "@/lib/topics/reads";
import { TopicPeoplePanel } from "@/components/topics/TopicPeople";
import { parseTopicAddress } from "@/lib/topics/address";
import { admin, tag } from "./fixtures";

const t = tag();
const word = `zq${t.replace(/[^a-z0-9]/gi, "")}`;
let c: Client;
let read: TopicSponsors & { orgs: TopicOrg[]; testimony: TopicTestimony[] };
const ids: Record<string, string> = {};

const one = async (sql: string, values: unknown[]) => (await c.query<{ id: string }>(sql, values)).rows[0]!.id;

beforeAll(async () => {
  c = await admin();
  await c.query("begin");
  const jur = `ocd-jurisdiction/test:k1072-${t}/government`;
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name) values ($1, 'state', 'Alpha', $2, 'America/Los_Angeles', 'Alpha Legislature')`,
    [jur, `z${t.slice(0, 3)}`],
  );
  await c.query("insert into core.chambers (id, jurisdiction_id, kind, name, member_title) values ($1, $2, 'lower', 'House', 'Member')", [`k1072-${t}`, jur]);
  const session = await one(
    `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date) values ($1, '2025-2026', '2025-2026', 'biennium', true, '2025-01-13') returning id`, [jur]);
  // Dana changed party in 2026: a bill counts under the party held when it was introduced.
  for (const [name, roles] of [
    ["Dana", [["Democratic", "2025-01-01", "2026-01-01"], ["Republican", "2026-01-01", null]]],
    ["Rae", [["Republican", "2025-01-01", null]]],
  ] as const) {
    ids[name] = await one("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [`${name} ${t}`]);
    for (const [party, start, end] of roles) {
      await c.query("insert into core.person_roles (person_id, chamber_id, party, start_date, end_date) values ($1, $2, $3, $4, $5)", [ids[name], `k1072-${t}`, party, start, end]);
    }
  }
  const bill = async (key: string, n: number, introduced: string, title = `${word} act ${n}`) => {
    ids[key] = await one(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
       values ($1, $2, $3, 'HB', $4, $5, $6, 'introduced', $7, $7, $8, now()) returning id`,
      [jur, session, `k1072-${t}`, n, `HB ${n}`, title, introduced, Buffer.from([n])]);
  };
  await bill("b1", 1, "2025-02-01");
  await bill("b2", 2, "2026-02-01");
  await bill("b3", 3, "2025-02-01");
  await bill("off", 4, "2025-02-01", "Something else");
  const sponsor = (b: string, person: string | null, ordinal: number, kind = "primary", removed: string | null = null) =>
    c.query("insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, removed_on) values ($1, $2, 'X', $3, $4, $5)", [ids[b], person && ids[person], kind, ordinal, removed]);
  await sponsor("b1", "Dana", 1);
  await sponsor("b1", "Rae", 2);
  await sponsor("b2", "Dana", 1);
  await sponsor("b3", null, 1);
  await sponsor("b3", "Rae", 2, "cosponsor");
  await sponsor("off", "Rae", 1);
  ids.org = await one("insert into core.orgs (name, normalized_name) values ($1, $1) returning id", [`org ${t}`]);
  for (const b of ["b1", "b2", "off"]) {
    await c.query(
      `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods, filing_count) values ($1, $2, $3, '2025-01-01', '2025-01-01', '2025-01-31', 1, 1)`,
      [ids.org, ids[b], jur]);
  }
  const hearing = await one(
    `insert into core.hearings (jurisdiction_id, starts_at, source_key, content_hash) values ($1, now(), $2, $3) returning id`, [jur, `k1072-${t}`, Buffer.from([1])]);
  for (const [i, [b, pro, con]] of ([["b1", 5, 40], ["b2", 60, 2]] as const).entries()) {
    const item = await one("insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, $2, $3, 'public_hearing') returning id", [hearing, i, ids[b]]);
    await c.query("insert into core.testimony_counts (hearing_item_id, position, mode, individual_count) values ($1, 'pro', 'testify', $2), ($1, 'con', 'testify', $3)", [item, pro, con]);
    if (b === "b1") await c.query("insert into core.testimony (hearing_item_id, bill_id, org_id, position, mode, people_count, source_key) values ($1, $2, $3, 'con', 'testify', 3, $4)", [item, ids[b], ids.org, `k1072-${t}`]);
  }
  const matched = await matchedIds(c, word);
  read = { ...(await topicSponsors(c, matched)), orgs: await topicOrgs(c, matched), testimony: await topicTestimony(c, matched) };
});

afterAll(async () => {
  await c?.query("rollback");
  await c?.end();
});

describe("who is behind a topic's bills", () => {
  it("counts each bill once, by its first sponsor's party when it was introduced", () => {
    expect(read.parties).toEqual([expect.objectContaining({ name: "Alpha", dem: 1, rep: 1, other: 0, unknown: 1 })]);
  });
  it("counts the bills that became law, by the same party (K-1080)", async () => {
    await c.query("savepoint law");
    await c.query("update core.bills set stage = 'enacted' where id = any($1::uuid[])", [[ids.b1, ids.b3]]);
    const { parties } = await topicSponsors(c, await matchedIds(c, word));
    await c.query("rollback to savepoint law");
    expect(read.parties[0]).toMatchObject({ demLaw: 0, repLaw: 0, law: 0 });
    expect(parties[0]).toMatchObject({ dem: 1, rep: 1, unknown: 1, demLaw: 1, repLaw: 0, law: 2 });
  });
  it("ranks primary sponsors on matching bills only", () => {
    expect(read.sponsors.map((s) => [s.id, s.party, s.bills])).toEqual([[ids.Dana, "Republican", 2], [ids.Rae, "Republican", 1]]);
  });
  it("counts an organization's matching bills", () => {
    expect(read.orgs.map((o) => [o.id, o.bills])).toEqual([[ids.org, 2]]);
  });
  it("keeps testimony with its own bill, organizations and individuals together", () => {
    expect(read.testimony.map((x) => [x.billId, x.pro, x.con])).toEqual([[ids.b2, 60, 2], [ids.b1, 5, 43]]);
  });
});

describe("the section", () => {
  const addr = parseTopicAddress({ q: "abortion" }, "/dashboards/topics");
  const ok = <T,>(value: T) => Promise.resolve({ kind: "ok" as const, value });
  const slow = () => Promise.resolve({ kind: "timeout" as const });
  const reads = (over: Partial<PeopleReads> = {}): PeopleReads => ({ sponsors: ok(read), orgs: ok(read.orgs), testimony: ok(read.testimony), ...over });
  const draw = (r: PeopleReads, over = {}) =>
    new Promise<string>((resolve, reject) => {
      const out = new PassThrough();
      let html = "";
      out.on("data", (d: Buffer) => (html += d.toString())).on("end", () => resolve(html));
      const stream = renderToPipeableStream(<TopicPeoplePanel reads={r} addr={addr} sources={null} {...over} />, { onAllReady: () => stream.pipe(out), onError: reject });
    });
  it("links each name and each count to its bills, and draws no bar for a few bills", async () => {
    const html = await draw(reads());
    expect(html).toContain(`sponsor=${ids.Dana}`);
    expect(html).toContain(`/lobbying/orgs/${ids.org}#bills`);
    expect(html).toContain("They are not added up");
    expect(html).not.toContain("topic-party-bar");
  });
  it("keeps bill links in the workspace, and says when a topic is too broad", async () => {
    const html = await draw(reads(), { billBase: "/w/x/bills", billsListBase: "/w/x/bills" });
    expect(html).toContain(`href="/w/x/bills/${ids.b1}"`);
    expect(html).toContain('href="/w/x/bills?q=');
    expect(await draw(reads({ sponsors: slow() }))).toContain("too many bills to read their sponsors");
  });
  it("keeps the other parts when one is too slow or fails (K-1074)", async () => {
    const html = await draw(reads({ sponsors: slow(), testimony: Promise.resolve(null) }));
    expect(html).toContain(`/lobbying/orgs/${ids.org}#bills`);
    expect(html).not.toContain("Testimony, bill by bill");
    const other = await draw(reads({ orgs: slow() }));
    expect(other).toContain(`sponsor=${ids.Dana}`);
    expect(other).toContain("too many bills to read its lobbying reports");
    expect(other).toContain("Testimony, bill by bill");
  });
  it("shows nothing when no bill matches", async () => {
    expect(await draw(reads({ sponsors: ok({ parties: [], sponsors: [] }) }))).not.toContain("Who is behind");
  });
});
