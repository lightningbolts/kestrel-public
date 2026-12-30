// K-892 (decision 0795): the cross-state scope of the connections explorer against the real schema.
// Verifies that scope=state returns no other-state bill, scope=all returns other-state similar bills
// with their own quota, other-state legislators ranked by similar-bill pairs, and cross-jurisdiction
// statute references, and that the default scope is state.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { loadConnectionsGraph, type ConnectionsGraph } from "@/lib/data/connections";
import { admin, tag, webClient } from "./fixtures";

describe("K-892 cross-state scope queries", () => {
  let root: Client;
  let web: Client;
  const suffix = tag();
  const jxId = `t${suffix.slice(-5)}a`; // this state
  const jyId = `t${suffix.slice(-5)}b`; // the other state
  const jxLower = `${jxId}-lower`;
  const jyLower = `${jyId}-lower`;
  let sessionId = "";
  let otherSessionId = "";
  let billA = ""; // this state, has a same-state and an other-state similar bill
  let billB = ""; // this state, similar to A
  let billC = ""; // other state, similar to A
  let verA = "";
  let verB = "";
  let verC = "";
  let person1 = ""; // this state, sponsors A
  let person2 = ""; // other state, sponsors C
  let committee1 = ""; // this state, heard A
  let committee2 = ""; // other state, heard C
  let statute1 = ""; // this state, references statute2
  let statute2 = ""; // other state

  beforeAll(async () => {
    root = await admin();
    web = await webClient();

    for (const [id, abbr, name] of [
      [jxId, jxId, "This State"],
      [jyId, jyId, "Other State"],
    ] as const) {
      await root.query(
        `insert into core.jurisdictions (id, abbr, name, kind, legislature_name, timezone)
         values ($1, $2, $3, 'state', $3 || ' Legislature', 'America/Los_Angeles')`,
        [id, abbr, name],
      );
    }
    for (const [id, jid] of [
      [jxLower, jxId],
      [jyLower, jyId],
    ] as const) {
      await root.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title)
         values ($1, $2, 'lower', 'House', 'Representative')`,
        [id, jid],
      );
    }
    const s = await root.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)
       values ($1, '2025-2026', '2025-2026 Regular Session', 'biennium', true) returning id`,
      [jxId],
    );
    sessionId = s.rows[0]!.id;
    const s2 = await root.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)
       values ($1, '2025-2026', '2025-2026 Regular Session', 'biennium', true) returning id`,
      [jyId],
    );
    otherSessionId = s2.rows[0]!.id;

    const p1 = await root.query<{ id: string }>(
      `insert into core.people (full_name, sort_name) values ('Alex Rivera', 'Rivera, Alex') returning id`,
    );
    person1 = p1.rows[0]!.id;
    const p2 = await root.query<{ id: string }>(
      `insert into core.people (full_name, sort_name) values ('Blake Otero', 'Otero, Blake') returning id`,
    );
    person2 = p2.rows[0]!.id;
    await root.query(
      `insert into core.person_roles (person_id, chamber_id, party, start_date) values
       ($1, $2, 'Democratic', '2025-01-01'), ($3, $4, 'Republican', '2025-01-01')`,
      [person1, jxLower, person2, jyLower],
    );

    const c1 = await root.query<{ id: string }>(
      `insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, $2, 'Ways & Means') returning id`,
      [jxId, jxLower],
    );
    committee1 = c1.rows[0]!.id;
    const c2 = await root.query<{ id: string }>(
      `insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, $2, 'Finance') returning id`,
      [jyId, jyLower],
    );
    committee2 = c2.rows[0]!.id;

    const b1 = await root.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
       values ($1, $2, $3, 'HB', 101, 'HB 101', 'Clean Grid Modernization', 'introduced', E'\\\\x01', now()) returning id`,
      [jxId, sessionId, jxLower],
    );
    billA = b1.rows[0]!.id;
    const b2 = await root.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
       values ($1, $2, $3, 'HB', 102, 'HB 102', 'Grid Reliability Study', 'introduced', E'\\\\x02', now()) returning id`,
      [jxId, sessionId, jxLower],
    );
    billB = b2.rows[0]!.id;
    const b3 = await root.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
       values ($1, $2, $3, 'HB', 201, 'HB 201', 'Clean Energy Grid Act', 'introduced', E'\\\\x03', now()) returning id`,
      [jyId, otherSessionId, jyLower],
    );
    billC = b3.rows[0]!.id;

    const v1 = await root.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'intro', 'Introduced', 1, 'https://example.gov/a') returning id`,
      [billA],
    );
    verA = v1.rows[0]!.id;
    const v2 = await root.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'intro', 'Introduced', 1, 'https://example.gov/b') returning id`,
      [billB],
    );
    verB = v2.rows[0]!.id;
    const v3 = await root.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'intro', 'Introduced', 1, 'https://example.gov/c') returning id`,
      [billC],
    );
    verC = v3.rows[0]!.id;

    // A -> B same-state similar; A -> C other-state similar.
    await root.query(
      `insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank, similarity, version_id, related_version_id, method)
       values ($1, $2, true, 1, 0.8, $4, $5, 'k892-test'),
              ($1, $3, false, 1, 0.7, $4, $6, 'k892-test')`,
      [billA, billB, billC, verA, verB, verC],
    );

    await root.query(
      `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values
       ($1, $2, 'Alex Rivera', 'primary', 1), ($3, $4, 'Blake Otero', 'primary', 1)`,
      [billA, person1, billC, person2],
    );

    // Committee1 heard A; Committee2 heard C.
    const h1 = await root.query<{ id: string }>(
      `insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id, kind, starts_at, status, source_key, content_hash)
       values ($1, $2, $3, $4, 'committee', now(), 'held', 'h1', E'\\\\x01') returning id`,
      [jxId, sessionId, jxLower, committee1],
    );
    const h2 = await root.query<{ id: string }>(
      `insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id, kind, starts_at, status, source_key, content_hash)
       values ($1, $2, $3, $4, 'committee', now(), 'held', 'h2', E'\\\\x02') returning id`,
      [jyId, otherSessionId, jyLower, committee2],
    );
    await root.query(
      `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values
       ($1, 1, $3, 'executive_action'), ($2, 1, $4, 'executive_action')`,
      [h1.rows[0]!.id, h2.rows[0]!.id, billA, billC],
    );

    const st1 = await root.query<{ id: string }>(
      `insert into core.statute_nodes (jurisdiction_id, cite, level, sort_key, heading, source_url, official_url)
       values ($1, '19.65.010', 'section', '19.65.010', 'Clean Energy Standards', 'https://example.gov/s1', 'https://example.gov/s1') returning id`,
      [jxId],
    );
    statute1 = st1.rows[0]!.id;
    const st2 = await root.query<{ id: string }>(
      `insert into core.statute_nodes (jurisdiction_id, cite, level, sort_key, heading, source_url, official_url)
       values ($1, '26.1.1', 'section', '26.1.1', 'Federal Clean Energy', 'https://example.gov/s2', 'https://example.gov/s2') returning id`,
      [jyId],
    );
    statute2 = st2.rows[0]!.id;
    await root.query(
      `insert into core.statute_references (jurisdiction_id, from_cite, to_cite, to_jurisdiction_id, kind)
       values ($1, '19.65.010', '26.1.1', $2, 'cites')`,
      [jxId, jyId],
    );
  });

  afterAll(async () => {
    if (root) {
      await root.query("delete from core.statute_references where jurisdiction_id in ($1, $2)", [jxId, jyId]);
      await root.query("delete from core.statute_nodes where jurisdiction_id in ($1, $2)", [jxId, jyId]);
      await root.query("delete from core.hearing_items where hearing_id in (select id from core.hearings where jurisdiction_id in ($1, $2))", [jxId, jyId]);
      await root.query("delete from core.hearings where jurisdiction_id in ($1, $2)", [jxId, jyId]);
      await root.query("delete from core.bill_sponsors where bill_id in (select id from core.bills where jurisdiction_id in ($1, $2))", [jxId, jyId]);
      await root.query("delete from core.related_bills where bill_id in (select id from core.bills where jurisdiction_id in ($1, $2))", [jxId, jyId]);
      await root.query("delete from core.bill_versions where bill_id in (select id from core.bills where jurisdiction_id in ($1, $2))", [jxId, jyId]);
      await root.query("delete from core.bills where jurisdiction_id in ($1, $2)", [jxId, jyId]);
      await root.query("delete from core.committees where jurisdiction_id in ($1, $2)", [jxId, jyId]);
      await root.query("delete from core.person_roles where chamber_id in ($1, $2)", [jxLower, jyLower]);
      await root.query("delete from core.people where id in ($1, $2)", [person1, person2]);
      await root.query("delete from core.sessions where jurisdiction_id in ($1, $2)", [jxId, jyId]);
      await root.query("delete from core.chambers where id in ($1, $2)", [jxLower, jyLower]);
      await root.query("delete from core.jurisdictions where id in ($1, $2)", [jxId, jyId]);
      await root.end();
    }
    if (web) await web.end();
  });

  const billOtherState = (g: ConnectionsGraph | null) =>
    g?.edges.find((e) => e.to === `bill:${billC}`) ?? null;

  it("scope=state returns no other-state bill and default scope is state", async () => {
    await web.query("begin");
    try {
      const state = await loadConnectionsGraph(web, "bill", billA, "state");
      expect(state).not.toBeNull();
      expect(state!.edges.some((e) => e.to === `bill:${billB}`)).toBe(true);
      expect(billOtherState(state)).toBeNull();
      expect(state!.scopeAvailable).toBe(true);

      // Default scope is "state": no scope argument behaves exactly like "state".
      const implicit = await loadConnectionsGraph(web, "bill", billA);
      expect(billOtherState(implicit)).toBeNull();
      expect(implicit!.edges.some((e) => e.to === `bill:${billB}`)).toBe(true);
    } finally {
      await web.query("rollback");
    }
  });

  it("scope=all returns other-state similar bills with their own quota and edge text", async () => {
    await web.query("begin");
    try {
      const all = await loadConnectionsGraph(web, "bill", billA, "all");
      expect(all).not.toBeNull();
      const other = billOtherState(all);
      expect(other).not.toBeNull();
      expect(other!.kind).toBe("similar");
      expect(other!.label).toContain("Other state");
      expect(other!.label).toContain("70%");
      // Same-state bill still present alongside.
      expect(all!.edges.some((e) => e.to === `bill:${billB}`)).toBe(true);
    } finally {
      await web.query("rollback");
    }
  });

  it("scope=all adds other-state legislators ranked by similar-bill pairs", async () => {
    await web.query("begin");
    try {
      const all = await loadConnectionsGraph(web, "person", person1, "all");
      expect(all).not.toBeNull();
      const other = all!.edges.find((e) => e.to === `person:${person2}`);
      expect(other).not.toBeNull();
      expect(other!.kind).toBe("cosponsor_overlap");
      expect(other!.label).toBe("1 similar bill");

      const state = await loadConnectionsGraph(web, "person", person1, "state");
      expect(state!.edges.some((e) => e.to === `person:${person2}`)).toBe(false);
    } finally {
      await web.query("rollback");
    }
  });

  it("scope=all adds other-state committees that heard similar bills", async () => {
    await web.query("begin");
    try {
      const all = await loadConnectionsGraph(web, "committee", committee1, "all");
      expect(all).not.toBeNull();
      const other = all!.edges.find((e) => e.to === `committee:${committee2}`);
      expect(other).not.toBeNull();
      expect(other!.label).toBe("1 similar bill");

      const state = await loadConnectionsGraph(web, "committee", committee1, "state");
      expect(state!.edges.some((e) => e.to === `committee:${committee2}`)).toBe(false);
    } finally {
      await web.query("rollback");
    }
  });

  it("offers other states for a statute opened by its citation, as its page links it (K-982)", async () => {
    const cite = (await root.query<{ cite: string }>("select cite from core.statute_nodes where id = $1", [statute1])).rows[0]!.cite;
    await web.query("begin");
    try {
      expect((await loadConnectionsGraph(web, "statute", statute1, "state"))!.scopeAvailable).toBe(true);
      expect((await loadConnectionsGraph(web, "statute", `${jxId}:${cite}`, "state"))!.scopeAvailable).toBe(true);
    } finally {
      await web.query("rollback");
    }
  });

  it("scope=all adds cross-jurisdiction statute references and scope=state hides them", async () => {
    await web.query("begin");
    try {
      const all = await loadConnectionsGraph(web, "statute", statute1, "all");
      expect(all).not.toBeNull();
      expect(all!.edges.some((e) => e.to === `statute:${statute2}`)).toBe(true);

      const state = await loadConnectionsGraph(web, "statute", statute1, "state");
      expect(state!.edges.some((e) => e.to === `statute:${statute2}`)).toBe(false);
    } finally {
      await web.query("rollback");
    }
  });
});
