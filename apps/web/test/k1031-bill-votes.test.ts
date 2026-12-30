// K-1031 (decision 0902): a bill's party breaks come from every deciding vote in both chambers. The
// first bill is H.R. 1 of the 119th Congress as production holds it: House passage (Massie and
// Davidson), Senate passage, 50 to 50 and passed (Collins, Paul, and Tillis), and House concurrence
// (Fitzpatrick and Massie), with 13 amendment and 31 procedural votes that stay off the map.
import type { Client, ClientBase } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { combineConnectionsGraphs, mapPart, moreNote } from "@/lib/connections/graphView";
import { findConnectionPath, loadConnectionsGraph, type ConnectionsGraph } from "@/lib/data/connections";
import { VOTE_QUOTAS } from "@/lib/data/connectionVotes";
import { latestFloorRollCall } from "@/app/(public)/bills/[state]/[session]/[id]/picks";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
let session = "";
let n = 0;
const ids = new Map<string, string>();
const client = () => c as unknown as ClientBase;

async function person(name: string): Promise<string> {
  const known = ids.get(name);
  if (known) return known;
  const id = (await c.query<{ id: string }>("insert into core.people (full_name, sort_name) values ($1, $2) returning id", [name, name.split(" ").at(-1)])).rows[0]!.id;
  ids.set(name, id);
  return id;
}
async function vote(bill: number, chamber: string, on: string, kind: string, motion = kind): Promise<string> {
  return (await c.query<{ id: string }>(
    `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind, result, reported_counts, counts_match, source_key)
     values ($1, $2, $3, $4, $5, $6, 'majority_voting', 'roll_call', 'pass', '{"aye": 50, "nay": 50}', true, $7) returning id`,
    [session, chamber, core.bills[bill]!.id, on, motion, kind, `k1031-${t}-${n++}`],
  )).rows[0]!.id;
}
/** Republicans vote aye and Democrats nay, but for the named Republicans and Democrats. */
async function casts(id: string, side: string, nays: string[], ayes: string[] = [], size = 20) {
  const cast = async (name: string, party: string, position: string) =>
    c.query("insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote) values ($1, $2, $3, $4, $5)", [id, await person(name), name, position, party]);
  for (let i = 0; i < size; i++) {
    await cast(`${side} R${i}`, "Republican", "aye");
    await cast(`${side} D${i}`, "Democratic", "nay");
  }
  for (const name of nays) await cast(name, "Republican", "nay");
  for (const name of ayes) await cast(name, "Democratic", "aye");
}
const load = async (bill: number) => (await loadConnectionsGraph(client(), "bill", core.bills[bill]!.id))!;
const breaks = (g: ConnectionsGraph) =>
  g.edges.filter((e) => e.kind === "vote_break").map((e) => ({ name: g.nodes.find((x) => x.key === e.to)!.label, edge: e }));

let house = "", senate = "", concur = "";

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  await c.query("begin");
  session = (await c.query<{ id: string }>("select session_id as id from core.bills where id = $1", [core.bills[0]!.id])).rows[0]!.id;
  await c.query("delete from core.votes where session_id = $1", [session]);
  house = await vote(0, core.lower, "2025-05-22", "passage");
  await casts(house, "Rep", ["Thomas Massie", "Warren Davidson"]);
  senate = await vote(0, core.upper, "2025-07-01", "passage");
  await casts(senate, "Sen", ["Susan Collins", "Rand Paul", "Thom Tillis"]);
  concur = await vote(0, core.lower, "2025-07-03", "concurrence");
  await casts(concur, "Rep", ["Thomas Massie", "Brian Fitzpatrick"]);
  for (let i = 0; i < 13; i++) await vote(0, core.upper, "2025-06-30", "amendment");
  // The newest roll call of all is procedural, and it does not stand for the bill.
  for (let i = 0; i < 31; i++) await vote(0, i ? core.upper : core.lower, i ? "2025-06-28" : "2025-07-04", "procedural");
}, 60_000);

afterAll(async () => {
  await c.query("rollback");
  await c.end();
  await cleanup(t);
});

describe("K-1031 H.R. 1", () => {
  it("names every member who broke with their party, in both chambers", async () => {
    const g = await load(0);
    expect(breaks(g).map((b) => b.name).sort()).toEqual([
      "Brian Fitzpatrick", "Rand Paul", "Susan Collins", "Thom Tillis", "Thomas Massie", "Warren Davidson",
    ]);
    const of = (name: string) => breaks(g).find((b) => b.name === name)!.edge;
    expect(of("Rand Paul").label).toBe("Broke with party: Nay on Senate passage");
    expect(of("Rand Paul").proof).toEqual({ label: "Roll call", href: `/votes/${senate}` });
    expect(of("Brian Fitzpatrick").label).toBe("Broke with party: Nay on House concurrence");
    expect(of("Warren Davidson").label).toBe("Broke with party: Nay on House passage");
    // The chambers take turns, each by last name.
    expect(breaks(g).map((b) => b.name)).toEqual([
      "Warren Davidson", "Susan Collins", "Brian Fitzpatrick", "Rand Paul", "Thomas Massie", "Thom Tillis",
    ]);
    expect(breaks(g).some((b) => b.edge.tableOnly)).toBe(false);
  });

  it("lists each vote of a member who broke twice, on one line of the map", async () => {
    const g = await load(0);
    const massie = breaks(g).filter((b) => b.name === "Thomas Massie");
    expect(massie).toHaveLength(1);
    expect(massie[0]!.edge.label).toBe("Broke with party: Nay on House concurrence");
    expect(massie[0]!.edge.votes).toEqual([
      { label: "Nay on House concurrence, July 3, 2025", href: `/votes/${concur}` },
      { label: "Nay on House passage, May 22, 2025", href: `/votes/${house}` },
    ]);
  });

  it("links each deciding vote, and counts the votes it leaves out", async () => {
    const g = await load(0);
    expect(g.rollCalls).toEqual([
      { label: "How every member voted on House concurrence, July 3, 2025", href: `/votes/${concur}` },
      { label: "How every member voted on Senate passage, July 1, 2025", href: `/votes/${senate}` },
      { label: "How every member voted on House passage, May 22, 2025", href: `/votes/${house}` },
    ]);
    expect(g.otherVotes!.text).toBe("13 amendment votes and 31 procedural votes");
    expect(g.otherVotes!.href).toMatch(/^\/bills\/.+#votes$/);
    // A vote tied before the Vice President's is no failure and splits no party.
    expect(g.voteNotes).toBeUndefined();
  });

  it("gives a member's own deciding vote on the path, not a later procedural one", async () => {
    const later = (await c.query<{ id: string }>("select id from core.votes where bill_id = $1 and voted_on = '2025-07-04'", [core.bills[0]!.id])).rows[0]!.id;
    await c.query("savepoint later");
    await c.query("insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote) values ($1, $2, 'x', 'aye', 'Republican')", [later, ids.get("Thomas Massie")]);
    const r = await findConnectionPath(client(), { kind: "person", id: ids.get("Thomas Massie")! }, { kind: "bill", id: core.bills[0]!.id });
    expect(r!.steps[1]!.via!.label).toBe("Voted Nay on House concurrence, July 3, 2025");
    await c.query("rollback to savepoint later");
  });
});

describe("K-1031 other bills", () => {
  const undone = async (run: () => Promise<void>) => {
    await c.query("savepoint one");
    try {
      await run();
    } finally {
      await c.query("rollback to savepoint one");
    }
  };

  it("speaks only for the chamber that voted", () => undone(async () => {
    await casts(await vote(1, core.lower, "2025-03-04", "passage"), "Rep", []);
    const g = await load(1);
    expect(g.voteNotes).toEqual(["Nobody broke with their party in the House on passage, March 4, 2025."]);
    expect(g.rollCalls).toHaveLength(1);
    expect(g.otherVotes).toBeUndefined();
    await casts(await vote(1, core.upper, "2025-03-09", "passage"), "Sen", ["Rand Paul"]);
    await casts(await vote(1, core.lower, "2025-03-12", "concurrence"), "Rep", []);
    expect((await load(1)).voteNotes).toEqual([
      "Nobody broke with their party in the House on concurrence, March 12, 2025 or passage, March 4, 2025.",
    ]);
  }));

  it("tells apart two votes a chamber took on one day, for every member and link (K-1035)", () => undone(async () => {
    const first = await vote(1, core.lower, "2025-03-04", "passage");
    const second = await vote(1, core.lower, "2025-03-04", "passage");
    await c.query("update core.votes set day_seq = case id when $1 then 1 else 2 end where id in ($1, $2)", [first, second]);
    await casts(first, "Rep", ["Thomas Massie", "Warren Davidson"]);
    await casts(second, "Rep", ["Thomas Massie", "Brian Fitzpatrick"]);
    const g = await load(1);
    const of = (name: string) => breaks(g).find((b) => b.name === name)!.edge;
    expect(of("Thomas Massie").votes).toEqual([
      { label: "Nay on House passage, March 4, 2025 (2 of 2)", href: `/votes/${second}` },
      { label: "Nay on House passage, March 4, 2025 (1 of 2)", href: `/votes/${first}` },
    ]);
    // One break each, on different votes.
    expect(of("Warren Davidson").detail).toContain("March 4, 2025 (1 of 2);");
    expect(of("Brian Fitzpatrick").detail).toContain("March 4, 2025 (2 of 2);");
    expect(g.rollCalls!.map((r) => r.label)).toEqual([
      "How every member voted on House passage, March 4, 2025 (2 of 2)", "How every member voted on House passage, March 4, 2025 (1 of 2)",
    ]);
  }));

  it("says which party split evenly, beside the note that nobody broke", () => undone(async () => {
    const some = (p: string, k: number) => Array.from({ length: k }, (_, i) => `${p} ${i}`);
    const id = await vote(1, core.lower, "2025-03-04", "passage");
    await casts(id, "Rep", [], some("Even D", 20)); // twenty Democrats each way
    const clean = "Nobody broke with their party in the House on passage, March 4, 2025.";
    expect((await load(1)).voteNotes).toEqual([
      clean, "The Democrats split evenly on House passage, March 4, 2025, so no one broke with the party.",
    ]);
    await casts(id, "Other", some("Even R", 40), [], 0);
    // Forty Republicans against and twenty for: a majority again, with breakers, and the split is still told.
    const g = await load(1);
    expect(breaks(g).length).toBeGreaterThan(0);
    expect(g.voteNotes).toEqual(["The Democrats split evenly on House passage, March 4, 2025, so no one broke with the party."]);
    // A party where nobody voted has not split.
    await c.query("update core.vote_casts set position = 'absent' where vote_id = $1 and party_at_vote = 'Democratic'", [id]);
    expect((await load(1)).voteNotes).toBeUndefined();
  }));

  it("counts one left out in the singular", () => {
    const one = { edge: "vote_break" as const, kind: "person" as const, shown: 12, total: 13, label: "" };
    expect(moreNote([one])).toBe("1 more legislator broke with their party. They are listed in the table.");
    expect(moreNote([{ ...one, total: 14, center: "bill:2", subject: "HB 2" }], "bill:1")).toBe("2 more legislators broke with their party (HB 2). All are listed in the table.");
  });

  it("names no chamber where a legislature has one", () => undone(async () => {
    await c.query("delete from core.votes where chamber_id = $1", [core.upper]);
    await c.query("update core.chambers set kind = 'unicameral', name = 'Legislature' where id = $1", [core.lower]);
    await casts(await vote(1, core.lower, "2025-03-04", "passage"), "Rep", ["Rand Paul"]);
    await casts(await vote(1, core.lower, "2025-03-05", "override"), "Rep", []);
    const g = await load(1);
    expect(breaks(g)[0]!.edge.label).toBe("Broke with party: Nay on final passage");
    expect(g.voteNotes).toEqual(["Nobody broke with their party on a veto override, March 5, 2025."]);
  }));

  it("falls back to each chamber's newest floor vote on a bill with no deciding vote", () => undone(async () => {
    await casts(await vote(2, core.lower, "2025-03-04", "amendment"), "Rep", ["Thomas Massie"]);
    await casts(await vote(2, core.upper, "2025-02-04", "procedural"), "Sen", ["Rand Paul"]);
    await vote(2, core.upper, "2025-02-03", "cloture");
    const g = await load(2);
    expect(breaks(g).map((b) => b.edge.label)).toEqual([
      "Broke with party: Nay on an amendment in the House",
      "Broke with party: Nay on a procedural motion in the Senate",
    ]);
    expect(g.otherVotes!.text).toBe("1 procedural vote");
  }));

  it("keeps a place for the other chamber's only deciding vote among many", () => undone(async () => {
    await casts(await vote(2, core.upper, "2025-01-04", "passage"), "Sen", ["Rand Paul"]);
    for (let i = 1; i < 9; i++) await vote(2, core.lower, `2025-02-0${i}`, "passage");
    const g = await load(2);
    expect(g.rollCalls).toHaveLength(6);
    expect(g.rollCalls!.at(-1)!.label).toContain("Senate passage");
    expect(g.otherVotes!.text).toBe("3 older deciding votes");
  }));

  it("draws the quota with every chamber and party in it, counts the rest, and lists them all", () => undone(async () => {
    const many = (side: string, k: number) => Array.from({ length: k }, (_, i) => `${side} ${String(i).padStart(2, "0")}`);
    await casts(await vote(2, core.lower, "2025-03-04", "passage"), "Rep", many("HR", 15), many("HD", 15));
    await casts(await vote(2, core.upper, "2025-02-04", "passage"), "Sen", many("SR", 2), many("SD", 9));
    const g = await load(2);
    const all = breaks(g);
    expect(all).toHaveLength(41);
    const drawn = all.filter((b) => !b.edge.tableOnly).map((b) => b.name.slice(0, 2));
    expect(drawn).toHaveLength(VOTE_QUOTAS.breaksOnBill);
    for (const group of ["HR", "HD", "SR", "SD"]) expect(drawn.filter((x) => x === group).length, group).toBeGreaterThanOrEqual(2);
    expect(moreNote(g.more!, g.center.key)).toContain(`${41 - VOTE_QUOTAS.breaksOnBill} more legislators broke with their party. All are listed in the table.`);
    expect(mapPart(g).nodes.length).toBe(g.nodes.length - (41 - VOTE_QUOTAS.breaksOnBill));
    // Another record opened beside it loses none of them, and none takes a place under the cap.
    const other = await load(0);
    const both = combineConnectionsGraphs(other, [], 150);
    expect(both.edges).toHaveLength(other.edges.length);
    const tight = combineConnectionsGraphs(g, [], mapPart(g).nodes.length);
    expect(tight.capped).toBe(false);
    expect(tight.edges.filter((e) => e.kind === "vote_break")).toHaveLength(41);
  }));
});

describe("K-1031 the vote the bill page draws", () => {
  const v = (motionKind: string, more = {}) => ({ recordKind: "roll_call", committeeName: null as string | null, motionKind, ...more });
  it("is the newest deciding one, or the newest of any kind", () => {
    const passage = v("passage");
    expect(latestFloorRollCall([v("procedural"), passage, v("passage")])).toBe(passage);
    const amendment = v("amendment");
    expect(latestFloorRollCall([v("passage", { committeeName: "Rules" }), amendment, v("procedural")])).toBe(amendment);
    expect(latestFloorRollCall([])).toBeNull();
  });
});
