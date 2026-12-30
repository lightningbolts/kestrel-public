// K-958 (decision 0860): votes in the connections explorer, against the real schema. Each new edge
// from both ends, its words and proof link, the quotas and exact counts left out, the path finder's
// own-vote edge, and the plain sentence a member or a bill without named votes gets.
import type { Client, ClientBase } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { findConnectionPath, loadConnectionsGraph, type ConnectionEdge, type ConnectionsGraph } from "@/lib/data/connections";
import { motionWords } from "@/lib/data/connectionVotes";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let root: Client;
let web: Client;
const people: string[] = []; // 0..11 Democrats, 12..23 Republicans, 24 an independent
let lone = ""; // sits in the Senate, where no roll call names a vote
let quiet = ""; // sits in the House, never voted
let session = "";
let passage = ""; // bill 1's newest floor roll call: members 0 to 2 and 12 break with their party
let unity = ""; // bill 2's: nobody broke
let noNames = ""; // bill 3's: tallies only

const edges = (g: ConnectionsGraph | null, kind: ConnectionEdge["kind"]) => g!.edges.filter((e) => e.kind === kind);
const between = (g: ConnectionsGraph | null, key: string, kind: ConnectionEdge["kind"]) =>
  edges(g, kind).find((e) => e.to === key || e.from === key) ?? null;

async function inTx<T>(run: () => Promise<T>): Promise<T> {
  await web.query("begin");
  try {
    return await run();
  } finally {
    await web.query("rollback");
  }
}

const sessionName = async () => (await root.query<{ name: string }>("select name from core.sessions where id = $1", [session])).rows[0]!.name;

async function vote(bill: string, on: string, motion: string, kind: string, key: string, extra = ""): Promise<string> {
  const r = await root.query<{ id: string }>(
    `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind,
                             result, reported_counts, counts_match, source_key${extra ? ", removed_at" : ""})
     values ($1, $2, $3, $4, $5, $6, 'majority_elected', 'roll_call', 'pass', '{"aye": 1, "nay": 1}', true, $7${extra ? ", now()" : ""})
     returning id`,
    [session, core.lower, bill, on, motion, kind, `k958-${t}-${key}`],
  );
  return r.rows[0]!.id;
}
const partyOf = (i: number) => (i < 12 ? "Democratic" : i < 24 ? "Republican" : "Independent");
async function casts(voteId: string, side: (i: number) => "aye" | "nay" | "excused") {
  for (let i = 0; i < people.length; i++) {
    await root.query(
      `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote)
       values ($1, $2, $3, $4, $5, $6)`,
      [voteId, people[i], `M${i}`, side(i), partyOf(i), String(i)],
    );
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  root = await admin();
  web = await webClient();
  const j = core.jurisdictionId;
  session = (await root.query<{ id: string }>("select session_id as id from core.bills where id = $1", [core.bills[0]!.id])).rows[0]!.id;
  const person = async (name: string, chamber: string, party: string) => {
    const id = (
      await root.query<{ id: string }>(
        `insert into core.people (full_name, sort_name) values ($1, $1) returning id`,
        [`${name} ${t}`],
      )
    ).rows[0]!.id;
    await root.query(
      `insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, $3, '2025-01-01')`,
      [id, chamber, party],
    );
    return id;
  };
  for (let i = 0; i < 25; i++) people.push(await person(`Member ${String(i).padStart(2, "0")}`, core.lower, partyOf(i)));
  lone = await person("Lone Senator", core.upper, "Democratic");
  quiet = await person("Quiet Member", core.lower, "Republican");

  const [b1, b2, b3] = core.bills.map((b) => b.id) as [string, string, string];
  // The fixture's own bill 1 vote is 2027-02-20 with unlinked names. This one is newer.
  passage = await vote(b1, "2027-03-03", "Third reading", "passage", "passage");
  await casts(passage, (i) => (i < 3 ? "nay" : i < 12 ? "aye" : i === 12 ? "aye" : i < 24 ? "nay" : "aye"));
  // A later removed vote never shows.
  await vote(b1, "2027-03-09", "Removed", "passage", "removed", "removed");
  unity = await vote(b2, "2027-03-04", "Third reading", "passage", "unity");
  await casts(unity, (i) => (i < 12 ? "aye" : i < 24 ? "nay" : "aye"));
  noNames = await vote(b3, "2027-03-05", "Third reading", "passage", "nonames");
  const amend = await vote(b2, "2027-03-01", "Amendment 12", "amendment", "amend");
  await casts(amend, (i) => (i === 0 ? "aye" : i < 12 ? "nay" : "aye"));

  // What kestrel_ml.members would write for member 0.
  const me = people[0]!;
  await root.query(
    `insert into ml.member_session_votes (person_id, session_id, jurisdiction_id, roll_calls, last_voted_on, aye, nay, not_voting, broke, computed_at)
     values ($1, $2, $3, 30, '2027-03-04', 10, 20, 0, 11, now())`,
    [me, session, j],
  );
  await root.query(
    `insert into ml.member_party_breaks (person_id, session_id, vote_id, jurisdiction_id) values ($1, $2, $3, $5), ($1, $2, $4, $5)`,
    [me, session, passage, amend, j],
  );
  await root.query(
    `insert into ml.member_newest_breaks (person_id, session_id, voted_on, vote_id, jurisdiction_id)
     select $1, $2, voted_on, id, $3 from core.votes where id = any($4::uuid[])`,
    [me, session, j, [passage, amend]],
  );
  const pair = (other: string, kind: string, rank: number, same: number, compared: number) =>
    root.query(
      `insert into ml.member_vote_pairs (person_id, other_id, session_id, chamber_id, jurisdiction_id, same, compared, kind, rank)
       values ($1, $2, $3, $4, $5, $6, $7, $8, $9)`,
      [me, other, session, core.lower, j, same, compared, kind, rank],
    );
  await pair(people[1]!, "closest", 1, 178, 212);
  await pair(people[12]!, "closest", 2, 170, 1212);
  await pair(people[12]!, "cross_party", 1, 170, 1212);
  await pair(people[13]!, "furthest", 1, 20, 212);
}, 60_000);

afterAll(async () => {
  const j = core.jurisdictionId;
  for (const table of ["member_vote_pairs", "member_newest_breaks", "member_party_breaks", "member_session_votes", "member_vote_refreshes"]) {
    await root.query(`delete from ml.${table} where jurisdiction_id = $1`, [j]);
  }
  await root.query("delete from core.votes where session_id = $1", [session]);
  await root.query("delete from core.person_roles where chamber_id = any($1)", [[core.lower, core.upper]]);
  await root.query("delete from core.people where id = any($1)", [[...people, lone, quiet]]);
  await root.end();
  await web.end();
  await cleanup(t);
});

describe("K-958 votes from a legislator", () => {
  it("says who votes most like them, across parties, with the count and a link", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "person", people[0]!));
    const near = between(g, `person:${people[1]}`, "votes_with")!;
    expect(near.label).toBe("Votes together: 84% of 212 contested votes");
    expect(near.detail).toContain("Among the closest in the chamber");
    expect(near.proof).toEqual({ label: "Their voting record", href: `/people/${people[1]}?vsession=${session}&vote=voted#votes` });
    const across = between(g, `person:${people[12]}`, "votes_with")!;
    expect(across.label).toBe("Votes together: 14% of 1,212 contested votes");
    expect(across.detail).toContain("and among the closest from another party");
    expect(g!.nodes.find((n) => n.key === `person:${people[12]}`)!.party).toBe("rep");
    expect(edges(g, "votes_with")).toHaveLength(3);
  });

  it("lists the newest bills where they broke with their party, with the vote linked and the rest counted", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "person", people[0]!));
    const broke = edges(g, "vote_break");
    expect(broke.map((e) => e.label)).toEqual(["Broke with party: Nay on final passage", "Broke with party: Aye on an amendment"]);
    expect(broke[0]!.proof).toEqual({ label: "Roll call", href: `/votes/${passage}` });
    expect(broke[0]!.detail).toBe("March 3, 2027; most of their party voted Aye");
    expect(g!.more).toContainEqual(expect.objectContaining({ edge: "vote_break", shown: 2, total: 11 }));
    expect(g!.voteNotes).toBeUndefined();
    expect(g!.sources).toContainEqual(expect.objectContaining({ adapter: "kestrel-member-votes" }));
  });

  it("says in one sentence why a legislator has no votes", async () => {
    const senator = await inTx(() => loadConnectionsGraph(web, "person", lone));
    expect(senator!.voteNotes).toEqual([
      `Kestrel has counted no roll call vote by this legislator. No floor roll call is stored for the Test ${t} Senate.`,
    ]);
    const silent = await inTx(() => loadConnectionsGraph(web, "person", quiet));
    expect(silent!.voteNotes).toEqual(["Kestrel has counted no roll call vote by this legislator."]);
    for (const g of [senator, silent]) expect(edges(g, "votes_with").length + edges(g, "vote_break").length).toBe(0);
  });

  it("speaks only of the roll calls it looked at", async () => {
    await undone(async (c) => {
      const added: string[] = [];
      for (let i = 0; i < 6; i++) {
        added.push((await root.query<{ id: string }>(
          `insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind, threshold, record_kind, result, source_key)
           values ($1, $2, '2027-04-01'::date + $3::int, 'Motion', 'procedural', 'majority_elected', 'roll_call', 'pass', $4) returning id`,
          [session, core.upper, i, `k958-${t}-upper-${i}`],
        )).rows[0]!.id);
      }
      // The oldest of the six names a senator; the newest five name nobody.
      await root.query("insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote) values ($1, $2, 'S', 'aye', 'Democratic')", [added[0], people[1]]);
      const g = await loadConnectionsGraph(c, "person", lone);
      expect(g!.voteNotes).toEqual([
        `Kestrel has counted no roll call vote by this legislator. The newest 5 floor roll calls stored for the Test ${t} Senate name no legislator Kestrel can match.`,
      ]);
    });
  });
});

/** Runs in a transaction that is undone, so no other test sees the change. */
async function undone(run: (c: ClientBase) => Promise<void>) {
  await root.query("begin");
  try {
    await run(root as unknown as ClientBase);
  } finally {
    await root.query("rollback");
  }
}
const recast = (voteId: string, who: string[], position: string) =>
  root.query("update core.vote_casts set position = $3 where vote_id = $1 and person_id = any($2)", [voteId, who, position]);

describe("K-958 a vote corrected after the last count", () => {
  it("is no break once it is not an Aye or a Nay, or is the party's own side", async () => {
    // Aye in the source at first, against a party that voted Nay; then Present, Excused, and Nay.
    const amend = (await root.query<{ id: string }>("select id from core.votes where source_key = $1", [`k958-${t}-amend`])).rows[0]!.id;
    for (const position of ["present", "excused", "nay"]) {
      await undone(async (c) => {
        await recast(amend, [people[0]!], position);
        const g = await loadConnectionsGraph(c, "person", people[0]!);
        expect(edges(g, "vote_break").map((e) => e.proof!.href), position).toEqual([`/votes/${passage}`]);
        // Neither is it one of "the rest".
        expect(g!.more, position).toContainEqual(expect.objectContaining({ edge: "vote_break", shown: 1, total: 10 }));
      });
    }
  });

  it("is no break once the party's majority is on the member's side, or split", async () => {
    await undone(async (c) => {
      await recast(passage, people.slice(3, 9), "nay"); // nine Democrats Nay, three Aye
      const g = await loadConnectionsGraph(c, "person", people[0]!);
      expect(edges(g, "vote_break").map((e) => e.label)).toEqual(["Broke with party: Aye on an amendment"]);
    });
    await undone(async (c) => {
      await recast(passage, people.slice(3, 6), "nay"); // six and six
      expect(edges(await loadConnectionsGraph(c, "person", people[0]!), "vote_break")).toHaveLength(1);
      const r = await findConnectionPath(c, { kind: "person", id: people[0]! }, { kind: "bill", id: core.bills[0]!.id });
      expect(r!.steps[1]!.via!.label).toBe("Voted Nay on House passage, March 3, 2027");
      expect(r!.steps[1]!.via!.detail).toBeUndefined();
    });
  });

  it("says no vote against the party is stored when the only one was corrected", async () => {
    await undone(async (c) => {
      await root.query("update ml.member_session_votes set broke = 1 where person_id = $1", [people[0]]);
      await root.query("delete from ml.member_newest_breaks where person_id = $1 and vote_id <> $2", [people[0], passage]);
      await recast(passage, [people[0]!], "present");
      const g = await loadConnectionsGraph(c, "person", people[0]!);
      expect(edges(g, "vote_break")).toEqual([]);
      expect(g!.more ?? []).toEqual([]);
      expect(g!.voteNotes).toEqual([`No vote against their party's majority is stored for the ${await sessionName()}.`]);
    });
  });

  it("counts breaks it cannot list yet, before the job has filled the newest ones", async () => {
    await undone(async (c) => {
      await root.query("delete from ml.member_newest_breaks where person_id = $1", [people[0]]);
      const g = await loadConnectionsGraph(c, "person", people[0]!);
      expect(edges(g, "vote_break")).toEqual([]);
      expect(g!.voteNotes).toBeUndefined();
      expect(g!.more).toContainEqual(expect.objectContaining({ edge: "vote_break", shown: 0, total: 11 }));
    });
  });
});

describe("K-958 votes from a bill", () => {
  it("counts a legislator with no linked record who broke with their party", async () => {
    const unlinked = (voteId: string, party: string | null, position: string) =>
      root.query("insert into core.vote_casts (vote_id, name_raw, position, party_at_vote) values ($1, 'Unmatched', $2, $3)", [voteId, position, party]);
    const notes = async (c: ClientBase, n: number) => (await loadConnectionsGraph(c, "bill", core.bills[n]!.id))!.voteNotes;
    // Every linked member kept to their party; one name Kestrel has not linked did not.
    await undone(async (c) => {
      await unlinked(unity, "Democratic", "nay");
      expect(await notes(c, 1)).toEqual([
        "1 legislator voted against their party on House passage, March 4, 2027, but Kestrel has not matched that name to a legislator's page.",
      ]);
      // Beside linked members who broke, the count is of both.
      await unlinked(passage, "Democratic", "nay");
      await unlinked(passage, "Republican", "aye");
      const g = await loadConnectionsGraph(c, "bill", core.bills[0]!.id);
      expect(edges(g, "vote_break")).toHaveLength(4);
      expect(g!.voteNotes).toEqual([
        "6 legislators voted against their party on House passage, March 3, 2027, but Kestrel has not matched 2 of those names to a legislator's page.",
        // The fixture's own older passage vote, whose names are linked to nobody.
        "1 legislator voted against their party on House passage, February 20, 2027, but Kestrel has not matched that name to a legislator's page.",
      ]);
      // An unlinked member who kept to their party changes nothing said.
      await unlinked(noNames, "Democratic", "aye");
      expect(await notes(c, 2)).toEqual(["Nobody broke with their party in the House on passage, March 5, 2027."]);
    });
    // A vote with no party printed may be a break, so "nobody" is not said.
    await undone(async (c) => {
      await unlinked(unity, null, "nay");
      expect(await notes(c, 1)).toEqual([
        "No vote against a party's majority is stored on House passage, March 4, 2027, but the record gives no party for 1 of the 26 votes.",
      ]);
    });
  });

  it("shows only those who broke with their party on a deciding vote, and links the rest", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "bill", core.bills[0]!.id));
    const broke = edges(g, "vote_break");
    expect(broke.map((e) => e.to).sort()).toEqual([people[0], people[1], people[2], people[12]].map((p) => `person:${p}`).sort());
    expect(between(g, `person:${people[12]}`, "vote_break")!.label).toBe("Broke with party: Aye on House passage");
    expect(broke.every((e) => e.proof!.href === `/votes/${passage}`)).toBe(true);
    expect(g!.rollCalls![0]).toEqual({ label: "How every member voted on House passage, March 3, 2027", href: `/votes/${passage}` });
    expect(edges(g, "votes_with")).toHaveLength(0);
  });

  // The count past the quota is in k1031-bill-votes.test.ts, on a larger chamber.
  it("draws both parties, taking turns", async () => {
    await root.query("begin");
    try {
      // Five of each party now break: ten in all.
      await root.query(`update core.vote_casts set position = case when party_at_vote = 'Democratic' then 'aye' else 'nay' end where vote_id = $1`, [passage]);
      await root.query(`update core.vote_casts set position = 'nay' where vote_id = $1 and person_id = any($2)`, [passage, people.slice(0, 5)]);
      await root.query(`update core.vote_casts set position = 'aye' where vote_id = $1 and person_id = any($2)`, [passage, people.slice(12, 17)]);
      const g = await loadConnectionsGraph(root as unknown as ClientBase, "bill", core.bills[0]!.id);
      const parties = edges(g, "vote_break").map((e) => g!.nodes.find((n) => n.key === e.to)!.party);
      expect(parties).toEqual(["dem", "rep", "dem", "rep", "dem", "rep", "dem", "rep", "dem", "rep"]);
    } finally {
      await root.query("rollback");
    }
  });

  it("says when nobody broke, when no name is stored, and leaves votes out of the bill panel's read", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "bill", core.bills[1]!.id));
    expect(g!.voteNotes).toEqual(["Nobody broke with their party in the House on passage, March 4, 2027."]);
    expect(g!.rollCalls![0]!.href).toBe(`/votes/${unity}`);
    const bare = await inTx(() => loadConnectionsGraph(web, "bill", core.bills[2]!.id));
    expect(bare!.voteNotes).toEqual(["The stored record of the floor vote on House passage, March 5, 2027 does not say how each member voted."]);
    expect(bare!.rollCalls![0]!.href).toBe(`/votes/${noNames}`);
    const panel = await inTx(() => loadConnectionsGraph(web, "bill", core.bills[0]!.id, "state", { lobbyRulesOnly: true }));
    expect(panel!.edges.filter((e) => e.kind === "vote_break")).toEqual([]);
    expect(panel!.rollCalls).toBeUndefined();
  });
});

describe("K-958 the path finder", () => {
  it("links a legislator and a bill by the member's own vote, from both ends", async () => {
    // Member 5 voted with their party, so no neighborhood holds an edge between the two.
    const from = { kind: "person" as const, id: people[5]! };
    const to = { kind: "bill" as const, id: core.bills[0]!.id };
    for (const [a, b] of [[from, to], [to, from]] as const) {
      const r = await inTx(() => findConnectionPath(web, a, b));
      expect(r!.found).toBe(true);
      expect(r!.steps).toHaveLength(2);
      const via = r!.steps[1]!.via!;
      expect(via.kind).toBe("voted");
      expect(via.label).toBe("Voted Aye on House passage, March 3, 2027");
      expect(via.proof).toEqual({ label: "Roll call", href: `/votes/${passage}` });
      expect(via.detail).toBeUndefined();
    }
  });

  it("says a vote broke with the party, and keeps a sponsorship beside the vote", async () => {
    const r = await inTx(() => findConnectionPath(web, { kind: "bill", id: core.bills[0]!.id }, { kind: "person", id: people[0]! }));
    expect(r!.steps[1]!.via!.label).toBe("Voted Nay on House passage, March 3, 2027");
    expect(r!.steps[1]!.via!.detail).toBe("Broke with party: most of their party voted Aye");
    await root.query("begin");
    try {
      await root.query(
        `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values ($1, $2, 'M5', 'primary', 1)`,
        [core.bills[0]!.id, people[5]],
      );
      const s = await findConnectionPath(root as unknown as ClientBase, { kind: "bill", id: core.bills[0]!.id }, { kind: "person", id: people[5]! });
      expect(s!.steps[1]!.via!.kind).toBe("sponsor");
      expect(s!.steps[1]!.also!.map((e) => e.label)).toEqual(["Voted Aye on House passage, March 3, 2027"]);
    } finally {
      await root.query("rollback");
    }
  });

  it("names a motion in plain words, and keeps the source's own when the kind is not known", () => {
    expect(motionWords("passage", "x")).toBe("final passage");
    expect(motionWords("other", "Do pass  as amended")).toBe("“Do pass as amended”");
    expect(motionWords("other", " ")).toBe("a motion");
  });
});
