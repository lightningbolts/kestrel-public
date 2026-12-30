// A person's voting record (K-32, decision 0039): the session figures, the Aye or Nay, Aye, Nay,
// Not voting, and Broke with party filters, search by bill number or title words, and keyset paging.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { parseVoteRecord, statsParts, statsSentence, voteRecord, voteSearch } from "@/lib/data/voteRecord";
import { recentVotes } from "@/lib/data/people";
import { admin, tag, webClient } from "./fixtures";

describe("voting record query string", () => {
  it("uses the defaults for missing or junk values", () => {
    expect(parseVoteRecord({})).toEqual({ session: null, filter: "all", q: "", before: null, start: 1 });
    expect(parseVoteRecord({ vsession: "x", vote: "yes", votesBefore: "1", votesN: "7" })).toEqual({
      session: null,
      filter: "all",
      q: "",
      before: null,
      start: 1,
    });
  });

  it("keeps valid values", () => {
    const id = "0190f0aa-0000-7000-8000-000000000001";
    expect(parseVoteRecord({ vote: "voted" }).filter).toBe("voted");
    expect(parseVoteRecord({ vsession: id, vote: "broke", vq: " HB 1427 ", votesBefore: id, votesN: "41" })).toEqual({
      session: id,
      filter: "broke",
      q: "HB 1427",
      before: id,
      start: 41,
    });
  });

  it("cuts search words down to letters, digits, and simple punctuation", () => {
    expect(voteSearch("ESSB 5001; drop")).toBe("ESSB 5001 drop");
    expect(voteSearch("  water   rights ")).toBe("water rights");
    expect(voteSearch("x".repeat(200))).toHaveLength(80);
  });

  it("says the figures in one sentence", () => {
    const stats = { total: 418, voted: 412, aye: 300, nay: 112, missed: 6, broke: 18 };
    expect(statsSentence(stats, "2027-28 session")).toBe(
      "Voted on 412 roll calls in the 2027-28 session, missed 6, and broke with party on 18.",
    );
    expect(statsSentence({ ...stats, voted: 1, missed: 0, broke: 0 }, "2027-28 session")).toBe(
      "Voted on 1 roll call in the 2027-28 session, missed none, and never broke with party.",
    );
  });

  it("links every count in the sentence to the filter behind it", () => {
    const stats = { total: 16, voted: 14, aye: 10, nay: 4, missed: 2, broke: 1 };
    const linked = statsParts(stats, "2027-28 session").filter((p) => p.filter);
    expect(linked).toEqual([
      { text: "14 roll calls", filter: "voted" },
      { text: "2", filter: "nv" },
      { text: "1", filter: "broke" },
    ]);
    // "none" and a zero count have no roll calls behind them, so they are not links.
    expect(statsParts({ ...stats, voted: 0, missed: 0, broke: 0 }, "2027-28 session").some((p) => p.filter)).toBe(false);
  });
});

let web: Client;

beforeAll(async () => {
  web = await webClient();
});

afterAll(async () => {
  await web?.end();
});

describe("voting record reads", () => {
  const t = tag();
  const abbr = `y${t.slice(0, 6)}`;
  const jid = `ocd-jurisdiction/country:us/state:k32v-${t}/government`;
  const chamber = `k32v-${t}-lower`;
  const people: Record<string, string> = {};
  const votes: Record<string, string> = {};
  const sessions: Record<string, string> = {};

  beforeAll(async () => {
    const c = await admin();
    try {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'state', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
        [jid, `Votestate ${t}`, abbr],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
         values ($1, $2, 'lower', 'House', 'Representative', 4)`,
        [chamber, jid],
      );
      for (const [key, ident, name, start] of [
        ["old", "2025-2026", "2025-26 session", "2025-01-13"],
        ["new", "2027-2028", "2027-28 session", "2027-01-11"],
      ] as const) {
        sessions[key] = (
          await c.query<{ id: string }>(
            `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
             values ($1, $2, $3, 'biennium', true, $4) returning id`,
            [jid, ident, name, start],
          )
        ).rows[0]!.id;
      }
      for (const name of ["member", "dem2", "dem3", "rep1"]) {
        people[name] = (
          await c.query<{ id: string }>("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [
            `${name} ${t}`,
          ])
        ).rows[0]!.id;
      }
      const bill = async (n: number, title: string, shortTitle: string | null = null) =>
        (
          await c.query<{ id: string }>(
            `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                                     title, short_title, stage, last_action_on, content_hash, changed_at)
             values ($1, $2, $3, 'HB', $4, $5, $6, $7, 'passed_origin', '2027-02-20', '\\x00', now()) returning id`,
            [jid, sessions.new, chamber, n, `HB ${n}`, title, shortTitle],
          )
        ).rows[0]!.id;
      const hb1 = await bill(1, "Concerning tenant protections");
      // The short title holds a word the full title does not, as in SB 6024 ("DD res. service providers").
      const hb2 = await bill(2, "Concerning water rights", "Irrigation districts");
      const party: Record<string, string> = { member: "Democratic", dem2: "Democratic", dem3: "Democratic", rep1: "Republican" };
      const vote = async (
        key: string,
        session: string,
        day: string,
        billId: string | null,
        motion: string,
        casts: Record<string, string>,
        kind = "roll_call",
      ) => {
        votes[key] = (
          await c.query<{ id: string }>(
            `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind,
                                     result, source_key)
             values ($1, $2, $3, $4, $5, 'passage', 'majority_voting', $6, 'pass', $7) returning id`,
            [sessions[session], chamber, billId, day, motion, kind, `k32v-${t}-${key}`],
          )
        ).rows[0]!.id;
        for (const [who, position] of Object.entries(casts)) {
          await c.query(
            `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote)
             values ($1, $2, $3, $4, $5, '1')`,
            [votes[key], people[who], who, position, party[who]],
          );
        }
      };
      await vote("old", "old", "2025-03-03", null, "Old roll call", { member: "aye", dem2: "aye" });
      await vote("v1", "new", "2027-02-01", hb1, "Final passage", { member: "aye", dem2: "aye", dem3: "aye", rep1: "nay" });
      await vote("v2", "new", "2027-02-02", hb1, "Amendment 4", { member: "nay", dem2: "aye", dem3: "aye", rep1: "nay" });
      await vote("v3", "new", "2027-02-03", hb2, "Final passage", { member: "excused", dem2: "aye", dem3: "aye", rep1: "aye" });
      await vote("v4", "new", "2027-02-04", null, "Adopt the rules", { member: "aye", dem2: "aye", dem3: "nay", rep1: "nay" });
      // A committee report: signatures are not votes (rule 9) and stay out of every count.
      await vote("report", "new", "2027-02-05", hb2, "Do pass", { member: "do_pass" }, "committee_report");
      // The member's seat: recent votes walk the roll calls of the chambers a member sat in.
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, 'Democratic', '2025-01-13')`,
        [people.member, chamber],
      );
      // The voting-record job's rows (kestrel_ml.members, K-192), standing in for the job: the
      // counts services/ml/tests/test_member_votes.py checks against core.vote_cast_flags.
      await c.query(
        `insert into ml.member_session_votes
           (person_id, session_id, jurisdiction_id, roll_calls, last_voted_on, aye, nay, not_voting, broke, computed_at)
         values ($1, $2, $4, 4, '2027-02-04', 2, 1, 1, 1, now()), ($1, $3, $4, 1, '2025-03-03', 1, 0, 0, 0, now())`,
        [people.member, sessions.new, sessions.old, jid],
      );
      await c.query(
        `insert into ml.member_party_breaks (person_id, session_id, vote_id, jurisdiction_id) values ($1, $2, $3, $4)`,
        [people.member, sessions.new, votes.v2, jid],
      );
      await c.query("insert into ml.member_vote_refreshes (jurisdiction_id, refreshed_at) values ($1, now())", [jid]);
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    const c = await admin();
    try {
      await c.query("delete from ml.member_vote_refreshes where jurisdiction_id = $1", [jid]);
      await c.query("delete from ml.member_party_breaks where jurisdiction_id = $1", [jid]);
      await c.query("delete from ml.member_session_votes where jurisdiction_id = $1", [jid]);
      await c.query("delete from core.votes where chamber_id = $1", [chamber]);
      await c.query("delete from core.person_roles where chamber_id = $1", [chamber]);
      await c.query("delete from core.bills where jurisdiction_id = $1", [jid]);
      await c.query("delete from core.people where full_name like $1", [`% ${t}`]);
      await c.query("delete from core.sessions where jurisdiction_id = $1", [jid]);
      await c.query("delete from core.chambers where id = $1", [chamber]);
      await c.query("delete from core.jurisdictions where id = $1", [jid]);
    } finally {
      await c.end();
    }
  });

  const base = parseVoteRecord({});
  const ids = (rows: { voteId: string }[]) => rows.map((r) => Object.keys(votes).find((k) => votes[k] === r.voteId));

  it("opens on the session of the latest roll call, with its figures", async () => {
    const r = await voteRecord(web, people.member!, base);
    expect(r.sessions.map((s) => s.name)).toEqual(["2027-28 session", "2025-26 session"]);
    expect(r.session?.id).toBe(sessions.new);
    expect(r.stats).toEqual({ total: 4, voted: 3, aye: 2, nay: 1, missed: 1, broke: 1 });
    expect(r.counts).toEqual({ all: 4, voted: 3, aye: 2, nay: 1, nv: 1, broke: 1 });
    expect(ids(r.rows)).toEqual(["v4", "v3", "v2", "v1"]);
    expect(r.more).toBe(false);
  });

  it("gives each row its vote, party break, bill, and tally", async () => {
    const r = await voteRecord(web, people.member!, base);
    const v2 = r.rows.find((x) => x.voteId === votes.v2)!;
    expect(v2).toMatchObject({
      position: "nay",
      broke: true,
      partyMajority: "aye",
      billIdentifier: "HB 1",
      billTitle: "Concerning tenant protections",
      billPath: `/bills/${abbr}/2027-2028/hb-1`,
      aye: 2,
      nay: 2,
      chamberName: "House",
    });
    expect(r.rows.find((x) => x.voteId === votes.v4)).toMatchObject({ broke: false, billIdentifier: null });
  });

  it.each([
    ["voted", ["v4", "v2", "v1"]],
    ["aye", ["v4", "v1"]],
    ["nay", ["v2"]],
    ["nv", ["v3"]],
    ["broke", ["v2"]],
  ] as const)("filters to %s", async (filter, expected) => {
    expect(ids((await voteRecord(web, people.member!, { ...base, filter })).rows)).toEqual(expected);
  });

  it("searches by bill number and by title words, and counts within the search", async () => {
    const byNumber = await voteRecord(web, people.member!, { ...base, q: "HB 1" });
    expect(ids(byNumber.rows)).toEqual(["v2", "v1"]);
    expect(byNumber.counts).toEqual({ all: 2, voted: 2, aye: 1, nay: 1, nv: 0, broke: 1 });
    expect(byNumber.stats.total).toBe(4);
    expect(ids((await voteRecord(web, people.member!, { ...base, q: "water" })).rows)).toEqual(["v3"]);
    expect(ids((await voteRecord(web, people.member!, { ...base, q: "rules" })).rows)).toEqual([]);
  });

  it("matches a word found only in the short title the row shows", async () => {
    const r = await voteRecord(web, people.member!, { ...base, q: "irrigation" });
    expect(ids(r.rows)).toEqual(["v3"]);
    expect(r.rows[0]!.billTitle).toBe("Irrigation districts");
    expect(r.counts.all).toBe(1);
  });

  it("tallies every cast on the roll call, linked to a person or not", async () => {
    const c = await admin();
    try {
      await c.query(
        `insert into core.vote_casts (vote_id, person_id, name_raw, position) values ($1, null, 'Unlinked', 'aye')`,
        [votes.v2],
      );
    } finally {
      await c.end();
    }
    const r = await voteRecord(web, people.member!, base);
    expect(r.rows.find((x) => x.voteId === votes.v2)).toMatchObject({ aye: 3, nay: 2 });
    expect(r.rows.find((x) => x.voteId === votes.v1)).toMatchObject({ aye: 3, nay: 1 });
  });

  it("pages by keyset, newest first", async () => {
    const first = await voteRecord(web, people.member!, base, 2);
    expect(ids(first.rows)).toEqual(["v4", "v3"]);
    expect(first.more).toBe(true);
    expect(first.older).toBe(votes.v3);
    const second = await voteRecord(web, people.member!, { ...base, before: first.older }, 2);
    expect(ids(second.rows)).toEqual(["v2", "v1"]);
    expect(second.more).toBe(false);
    expect(second.older).toBeNull();
  });

  it("pages through untimed votes in source order even when the cursor id is earlier", async () => {
    const c = await admin();
    try {
      await c.query("begin");
      await c.query(
        `update core.votes set voted_on = '2027-02-04',
                day_seq = case id when $1 then 15 when $2 then 14 when $3 then 13 end
          where id in ($1, $2, $3, $4)`,
        [votes.v1, votes.v2, votes.v3, votes.v4],
      );
      const first = await voteRecord(c, people.member!, base, 2);
      expect(ids(first.rows)).toEqual(["v1", "v2"]);
      const next = await voteRecord(c, people.member!, { ...base, before: first.older }, 2);
      expect(ids(next.rows)).toEqual(["v3", "v4"]);
      expect(next.older).toBeNull();
    } finally {
      await c.query("rollback");
      await c.end();
    }
  });

  it("gives an empty page for a cursor that names no vote", async () => {
    const r = await voteRecord(web, people.member!, { ...base, before: "00000000-0000-0000-0000-000000000000" });
    expect(r.rows).toEqual([]);
    expect(r.stats.total).toBe(4);
  });

  it("opens an earlier session, and ignores a session the member has no votes in", async () => {
    const old = await voteRecord(web, people.member!, { ...base, session: sessions.old! });
    expect(old.session?.id).toBe(sessions.old);
    expect(old.stats).toEqual({ total: 1, voted: 1, aye: 1, nay: 0, missed: 0, broke: 0 });
    const other = await voteRecord(web, people.member!, { ...base, session: "00000000-0000-0000-0000-000000000000" });
    expect(other.session?.id).toBe(sessions.new);
  });

  it("lists a member's newest roll calls across sessions, and leaves out reports", async () => {
    const recent = await recentVotes(web, [people.member!, people.dem2!], 3);
    expect(recent.filter((v) => v.personId === people.member).map((v) => ids([v])[0])).toEqual(["v4", "v3", "v2"]);
    expect(recent.find((v) => v.voteId === votes.v2 && v.personId === people.member)).toMatchObject({
      position: "nay",
      billIdentifier: "HB 1",
      billPath: `/bills/${abbr}/2027-2028/hb-1`,
    });
    // dem2 holds no seat in the fixture, so no chamber is walked for them.
    expect(recent.some((v) => v.personId === people.dem2)).toBe(false);
    const all = await recentVotes(web, [people.member!], 15);
    expect(ids(all)).toEqual(["v4", "v3", "v2", "v1", "old"]);
  });

  it("counts on open, the same way, before the job has counted the legislature", async () => {
    const counted = await voteRecord(web, people.member!, base);
    const brokeCounted = ids((await voteRecord(web, people.member!, { ...base, filter: "broke" })).rows);
    const oldCounted = await voteRecord(web, people.member!, { ...base, session: sessions.old! });
    const c = await admin();
    try {
      // No refresh row and no counted rows: the record must not read as empty.
      await c.query("delete from ml.member_vote_refreshes where jurisdiction_id = $1", [jid]);
      await c.query("delete from ml.member_party_breaks where jurisdiction_id = $1", [jid]);
      await c.query("delete from ml.member_session_votes where jurisdiction_id = $1", [jid]);
      const live = await voteRecord(web, people.member!, base);
      expect(live.sessions).toEqual(counted.sessions);
      expect(live.stats).toEqual(counted.stats);
      expect(live.counts).toEqual(counted.counts);
      expect(ids(live.rows)).toEqual(ids(counted.rows));
      expect(ids((await voteRecord(web, people.member!, { ...base, filter: "broke" })).rows)).toEqual(brokeCounted);
      expect((await voteRecord(web, people.member!, { ...base, session: sessions.old! })).stats).toEqual(oldCounted.stats);
    } finally {
      await c.query(
        `insert into ml.member_session_votes
           (person_id, session_id, jurisdiction_id, roll_calls, last_voted_on, aye, nay, not_voting, broke, computed_at)
         values ($1, $2, $4, 4, '2027-02-04', 2, 1, 1, 1, now()), ($1, $3, $4, 1, '2025-03-03', 1, 0, 0, 0, now())`,
        [people.member, sessions.new, sessions.old, jid],
      );
      await c.query(
        `insert into ml.member_party_breaks (person_id, session_id, vote_id, jurisdiction_id) values ($1, $2, $3, $4)`,
        [people.member, sessions.new, votes.v2, jid],
      );
      await c.query("insert into ml.member_vote_refreshes (jurisdiction_id, refreshed_at) values ($1, now())", [jid]);
      await c.end();
    }
  });

  it("lists a member's casts on the legislature's joint roll calls", async () => {
    const joint = `k32v-${t}-joint`;
    const c = await admin();
    try {
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
         values ($1, $2, 'joint', 'Joint Session', 'Member', 8)`,
        [joint, jid],
      );
      const { rows } = await c.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind, threshold, record_kind,
                                 result, source_key)
         values ($1, $2, '2027-02-06', 'Elect the regent', 'other', 'majority_voting', 'roll_call', 'pass', $3)
         returning id`,
        [sessions.new, joint, `k32v-${t}-joint`],
      );
      await c.query(
        `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote)
         values ($1, $2, 'member', 'aye', 'Democratic', '1')`,
        [rows[0]!.id, people.member],
      );
      const recent = await recentVotes(web, [people.member!], 3);
      expect(recent.map((v) => (v.voteId === rows[0]!.id ? "joint" : ids([v])[0]))).toEqual(["joint", "v4", "v3"]);
    } finally {
      await c.query("delete from core.votes where chamber_id = $1", [joint]);
      await c.query("delete from core.chambers where id = $1", [joint]);
      await c.end();
    }
  });

  it("has no session and no rows for a member with no roll calls", async () => {
    const c = await admin();
    let none = "";
    try {
      none = (
        await c.query<{ id: string }>("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [`none ${t}`])
      ).rows[0]!.id;
    } finally {
      await c.end();
    }
    const r = await voteRecord(web, none, base);
    expect(r.session).toBeNull();
    expect(r.rows).toEqual([]);
    expect(r.stats.total).toBe(0);
  });
});
