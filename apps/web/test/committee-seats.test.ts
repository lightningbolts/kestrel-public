// Committee seats on member and committee pages (UI test 2026-11-25, F-01): a member's seats come
// from their newest session, and a session with no start date (the Washington feed's two-year
// session has none) still shows its seats.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { committeesFor } from "@/lib/data/people";
import { committeeById } from "@/lib/data/public";
import { admin, tag, webClient } from "./fixtures";

const t = tag();
const jid = `ocd-jurisdiction/test:k87-${t}/government`;
const lower = `k87-${t}-lower`;
const ids: Record<string, string> = {};
let web: Client;

beforeAll(async () => {
  const c = await admin();
  try {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'city', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
      [jid, `Test ${t}`, `t${t}`],
    );
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
       values ($1, $2, 'lower', 'House of Representatives', 'Representative', 98)`,
      [lower, jid],
    );
    // Two undated two-year sessions, as the Washington feed writes them.
    const session = async (identifier: string) =>
      (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)
           values ($1, $2, $2, 'biennium', true) returning id`,
          [jid, identifier],
        )
      ).rows[0]!.id;
    ids.old = await session("2023-2024");
    ids.now = await session("2025-2026");
    ids.person = (
      await c.query<{ id: string }>(
        "insert into core.people (full_name, sort_name) values ($1, $1) returning id",
        [`Pat Member ${t}`],
      )
    ).rows[0]!.id;
    const committee = async (name: string) =>
      (
        await c.query<{ id: string }>(
          `insert into core.committees (jurisdiction_id, chamber_id, name, kind) values ($1, $2, $3, 'policy') returning id`,
          [jid, lower, name],
        )
      ).rows[0]!.id;
    ids.housing = await committee("Housing");
    ids.finance = await committee("Finance");
    ids.labor = await committee("Labor");
    await c.query(
      `insert into core.committee_members (committee_id, person_id, session_id, role) values
       ($1, $4, $5, 'chair'), ($1, $4, $5, 'member'), ($2, $4, $5, 'member'), ($3, $4, $6, 'member')`,
      [ids.housing, ids.finance, ids.labor, ids.person, ids.now, ids.old],
    );
  } finally {
    await c.end();
  }
  web = await webClient();
});

afterAll(async () => {
  await web?.end();
  const c = await admin();
  try {
    await c.query("delete from core.committee_members where person_id = $1", [ids.person]);
    await c.query("delete from core.committees where jurisdiction_id = $1", [jid]);
    await c.query("delete from core.people where id = $1", [ids.person]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [jid]);
    await c.query("delete from core.chambers where jurisdiction_id = $1", [jid]);
    await c.query("delete from core.jurisdictions where id = $1", [jid]);
  } finally {
    await c.end();
  }
});

describe("committee seats with undated sessions", () => {
  // The chair's seat has both the roster's member row and the report's chair row.
  it("lists the member's seats in the newest session, chair first, each seat once", async () => {
    const seats = (await committeesFor(web, [ids.person!])).get(ids.person!) ?? [];
    expect(seats.map((s) => [s.name, s.role])).toEqual([
      ["Housing", "chair"],
      ["Finance", "member"],
    ]);
  });

  it("lists a committee's members on its page", async () => {
    const page = await committeeById(web, ids.housing!);
    expect(page?.members.map((m) => m.personId)).toEqual([ids.person]);
    expect(page?.sessionName).toBe("2025-2026");
  });
});
