// K-885: verify Universal Connections SQL against the real schema (core.person_roles,
// core.bill_sponsors, core.committee_members, core.statute_bill_links, core.bill_relations)
// and verify findConnectionPath works cleanly inside a transaction without SAVEPOINT collisions.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { findConnectionPath, loadConnectionsGraph } from "@/lib/data/connections";
import { admin, tag, webClient } from "./fixtures";

describe("K-885 universal connections queries", () => {
  let root: Client;
  let web: Client;
  const suffix = tag();
  const jxId = `t${suffix.slice(-5)}`;
  const chamberId = `${jxId}-lower`;
  let sessionId = "";
  let billId = "";
  let companionBillId = "";
  let personId = "";
  let committeeId = "";
  let statuteId = "";

  beforeAll(async () => {
    root = await admin();
    web = await webClient();

    await root.query(
      `insert into core.jurisdictions (id, abbr, name, kind, legislature_name, timezone)
       values ($1, $2, 'Testland', 'state', 'Testland Legislature', 'America/Los_Angeles')`,
      [jxId, jxId],
    );
    await root.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title)
       values ($1, $2, 'lower', 'House', 'Representative')`,
      [chamberId, jxId],
    );
    const sess = await root.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)
       values ($1, '2025-2026', '2025-2026 Regular Session', 'biennium', true)
       returning id`,
      [jxId],
    );
    sessionId = sess.rows[0]!.id;

    const p = await root.query<{ id: string }>(
      `insert into core.people (full_name, sort_name)
       values ('Alex Rivera', 'Rivera, Alex')
       returning id`,
    );
    personId = p.rows[0]!.id;

    await root.query(
      `insert into core.person_roles (person_id, chamber_id, party, start_date)
       values ($1, $2, 'Democratic', '2025-01-01')`,
      [personId, chamberId],
    );

    const c = await root.query<{ id: string }>(
      `insert into core.committees (jurisdiction_id, chamber_id, name)
       values ($1, $2, 'Ways & Means')
       returning id`,
      [jxId, chamberId],
    );
    committeeId = c.rows[0]!.id;

    await root.query(
      `insert into core.committee_members (committee_id, person_id, session_id, role)
       values ($1, $2, $3, 'chair')`,
      [committeeId, personId, sessionId],
    );

    const b1 = await root.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
       values ($1, $2, $3, 'HB', 101, 'HB 101', 'Clean Grid Modernization', 'introduced', E'\\\\x01', now())
       returning id`,
      [jxId, sessionId, chamberId],
    );
    billId = b1.rows[0]!.id;

    const b2 = await root.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
       values ($1, $2, $3, 'SB', 202, 'SB 202', 'Clean Grid Companion', 'introduced', E'\\\\x02', now())
       returning id`,
      [jxId, sessionId, chamberId],
    );
    companionBillId = b2.rows[0]!.id;

    const ver = await root.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'intro', 'Introduced', 1, 'https://example.gov/hb101')
       returning id`,
      [billId],
    );
    const sec = await root.query<{ id: string }>(
      `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
       values ($1, 1, 'Sec. 1', 'Amends 19.65.010', 0, 16)
       returning id`,
      [ver.rows[0]!.id],
    );

    await root.query(
      `insert into core.bill_relations (bill_id, related_bill_id, kind, source)
       values ($1, $2, 'companion', 'source')`,
      [billId, companionBillId],
    );

    await root.query(
      `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
       values ($1, $2, 'Alex Rivera', 'primary', 1)`,
      [billId, personId],
    );

    const st = await root.query<{ id: string }>(
      `insert into core.statute_nodes (jurisdiction_id, cite, level, sort_key, heading, source_url, official_url)
       values ($1, '19.65.010', 'section', '19.65.010', 'Clean Energy Standards', 'https://example.gov/s', 'https://example.gov/s')
       returning id`,
      [jxId],
    );
    statuteId = st.rows[0]!.id;

    await root.query(
      `insert into core.statute_bill_links (jurisdiction_id, cite, bill_id, version_id, section_id, kind)
       values ($1, '19.65.010', $2, $3, $4, 'amends')`,
      [jxId, billId, ver.rows[0]!.id, sec.rows[0]!.id],
    );
  });

  afterAll(async () => {
    if (root) {
      await root.query("delete from core.statute_bill_links where jurisdiction_id = $1", [jxId]);
      await root.query("delete from core.statute_nodes where jurisdiction_id = $1", [jxId]);
      if (billId || companionBillId) {
        const ids = [billId, companionBillId].filter(Boolean);
        await root.query("delete from core.bill_sponsors where bill_id = any($1::uuid[])", [ids]);
        await root.query("delete from core.bill_relations where bill_id = any($1::uuid[])", [ids]);
      }
      await root.query("delete from core.bills where jurisdiction_id = $1", [jxId]);
      if (committeeId) {
        await root.query("delete from core.committee_members where committee_id = $1", [committeeId]);
        await root.query("delete from core.committees where id = $1", [committeeId]);
      }
      if (personId) {
        await root.query("delete from core.person_roles where person_id = $1", [personId]);
        await root.query("delete from core.people where id = $1", [personId]);
      }
      if (sessionId) await root.query("delete from core.sessions where id = $1", [sessionId]);
      await root.query("delete from core.chambers where id = $1", [chamberId]);
      await root.query("delete from core.jurisdictions where id = $1", [jxId]);
      await root.end();
    }
    if (web) await web.end();
  });

  it("loads bill, person, committee, and statute neighborhoods cleanly", async () => {
    await web.query("begin");
    try {
      const billGraph = await loadConnectionsGraph(web, "bill", billId);
      expect(billGraph).not.toBeNull();
      expect(billGraph!.edges.some((e) => e.kind === "sponsor" && e.to === `person:${personId}`)).toBe(true);
      expect(billGraph!.edges.some((e) => e.kind === "statute" && e.to === `statute:${statuteId}`)).toBe(true);
      expect(billGraph!.edges.some((e) => e.kind === "companion" && e.to === `bill:${companionBillId}`)).toBe(true);

      const personGraph = await loadConnectionsGraph(web, "person", personId);
      expect(personGraph).not.toBeNull();
      expect(personGraph!.center.party).toBe("dem");
      expect(personGraph!.edges.some((e) => e.kind === "sponsor" && e.to === `bill:${billId}`)).toBe(true);
      expect(personGraph!.edges.some((e) => e.kind === "committee_member" && e.to === `committee:${committeeId}`)).toBe(true);

      const commGraph = await loadConnectionsGraph(web, "committee", committeeId);
      expect(commGraph).not.toBeNull();
      expect(commGraph!.edges.some((e) => e.kind === "committee_member" && e.to === `person:${personId}`)).toBe(true);

      const statGraph = await loadConnectionsGraph(web, "statute", statuteId);
      expect(statGraph).not.toBeNull();
      expect(statGraph!.edges.some((e) => e.kind === "statute" && e.to === `bill:${billId}`)).toBe(true);
    } finally {
      await web.query("rollback");
    }
  });

  it("finds 1-hop and 2-hop paths inside a transaction without SAVEPOINT collisions", async () => {
    await web.query("begin");
    try {
      // 1-hop: Bill -> Statute
      const direct = await findConnectionPath(
        web,
        { kind: "bill", id: billId },
        { kind: "statute", id: statuteId },
      );
      expect(direct).not.toBeNull();
      expect(direct!.found).toBe(true);
      expect(direct!.steps).toHaveLength(2);

      // 2-hop: Person -> Bill -> Statute
      const twoHop = await findConnectionPath(
        web,
        { kind: "person", id: personId },
        { kind: "statute", id: statuteId },
      );
      expect(twoHop).not.toBeNull();
      expect(twoHop!.found).toBe(true);
      expect(twoHop!.steps).toHaveLength(3);
      expect(twoHop!.steps[1]!.node.key).toBe(`bill:${billId}`);
    } finally {
      await web.query("rollback");
    }
  });
});
