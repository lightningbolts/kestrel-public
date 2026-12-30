// K-233: no district on a roll call's District map is left looking unshaded by accident. A
// not-voting seat is drawn as thin lines of its party's color (the 2-pixel edge alone vanished at
// the national view, and the paper read as black in the dark theme), and the districts no cast is
// placed on are named under the map with the reason: vacant, a delegate's, or no vote on record.
// docs/decisions/0311-vote-map-hollow-and-empty-districts.md
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { voteMapData, type VoteMapSeat } from "@/lib/data/voteMap";
import { emptyNote, patterns, shadeUnits, thinSwatch, voteLegend } from "@/lib/map/voteShading";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const seat = (over: Partial<VoteMapSeat>): VoteMapSeat => ({
  personId: null,
  name: "A. Moreno",
  title: "Rep.",
  party: "Republican",
  position: "aye",
  district: "15",
  unit: "d15",
  unitName: "District 15",
  ...over,
});

describe("hollow seats", () => {
  it("draws a not-voting district as thin lines of its party's color, grouped by color", () => {
    const units = shadeUnits(
      [
        seat({ unit: "a", position: "not_voting" }),
        seat({ unit: "b", position: "not_voting" }),
        seat({ unit: "c", position: "not_voting", party: "Democratic" }),
        seat({ unit: "d" }),
      ],
      "party_vote",
    );
    const p = patterns(units);
    expect(p.map((x) => [x.kind, x.ids])).toEqual([
      ["thin", ["a", "b"]],
      ["thin", ["c"]],
    ]);
    expect(p[0]!.fills[0]).toBe("var(--rep)");
    // A plain Aye is a solid fill, with no pattern.
    expect(p.flatMap((x) => x.ids)).not.toContain("d");
  });

  it("keeps the split hatch for seats that voted apart", () => {
    const units = shadeUnits([seat({ name: "A" }), seat({ name: "B", position: "nay", party: "Democratic" })], "party_vote");
    expect(patterns(units).map((x) => x.kind)).toEqual(["hatch"]);
  });

  it("gives the legend's not-voting swatch the same lines", () => {
    const [row] = voteLegend([seat({ position: "not_voting" })], "party_vote");
    expect(row!.stroke).toBe("var(--rep)");
    expect(thinSwatch(row!.stroke!, row!.fill)).toContain("var(--rep)");
  });

  it("uses no pattern in the vote-only view, where not voting is its own solid color", () => {
    expect(patterns(shadeUnits([seat({ position: "not_voting" })], "vote"))).toEqual([]);
  });
});

describe("the note on empty districts", () => {
  it("names each unshaded district with its reason", () => {
    expect(
      emptyNote([
        { id: "1", code: "DC-AL", why: "delegate" },
        { id: "2", code: "FL-20", why: "vacant" },
        { id: "3", code: "TX-23", why: "vacant" },
        { id: "4", code: "OH-9", why: "no_cast" },
      ]),
    ).toBe(
      " 4 districts are not shaded: FL-20, TX-23 (vacant on the vote date); DC-AL (delegates, who have no floor vote); OH-9 (no vote on record for the member).",
    );
    expect(emptyNote([])).toBe("");
  });
});

describe("voteMapData empty districts", () => {
  const t = tag();
  let core: Core;
  let voteId: string;
  const ids: { people: string[]; districts: Record<string, string> } = { people: [], districts: {} };

  beforeAll(async () => {
    core = await makeCore(t);
    const c = await admin();
    try {
      const square = "MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))";
      for (const code of ["1", "2", "3", "4"]) {
        const d = await c.query<{ id: string }>(
          `insert into core.districts (chamber_id, plan_year, valid_from, code, name, seats, geom, centroid)
           values ($1, 2025, '2025-01-01', $2, $3, 1, st_geogfromtext($4), st_centroid(st_geogfromtext($4))) returning id`,
          [core.lower, code, `District ${code}`, square],
        );
        ids.districts[code] = d.rows[0]!.id;
      }
      const session = await c.query<{ id: string }>("select session_id as id from core.votes where id = $1", [core.voteId]);
      const v = await c.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind, threshold, record_kind,
                                 result, reported_counts, source_key)
         values ($1, $2, '2026-03-02', 'Final passage', 'passage', 'majority_elected', 'roll_call', 'pass',
                 '{"aye": 1}', $3) returning id`,
        [session.rows[0]!.id, core.lower, `k233-${t}`],
      );
      voteId = v.rows[0]!.id;
      // District 1: a member who voted. District 2: a member with no cast. District 3: only a
      // delegate. District 4: its member left before the vote, so it was vacant.
      const members: [string, string, boolean, string, string | null][] = [
        ["Ana", "1", true, "2025-01-01", null],
        ["Ben", "2", true, "2025-01-01", null],
        ["Cy", "3", false, "2025-01-01", null],
        ["Di", "4", true, "2025-01-01", "2026-01-15"],
      ];
      for (const [given, code, voting, start, end] of members) {
        const p = await c.query<{ id: string }>(
          `insert into core.people (full_name, given_name, family_name, sort_name) values ($1, $1, 'K233', $1) returning id`,
          [given],
        );
        const pid = p.rows[0]!.id;
        ids.people.push(pid);
        await c.query(
          `insert into core.person_roles (person_id, chamber_id, party, district_id, start_date, end_date, voting)
           values ($1, $2, 'Democratic', $3, $4, $5, $6)`,
          [pid, core.lower, ids.districts[code], start, end, voting],
        );
        if (code === "1") {
          await c.query(`insert into core.vote_casts (vote_id, person_id, name_raw, position) values ($1, $2, 'Ana', 'aye')`, [
            voteId,
            pid,
          ]);
        }
      }
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    const c = await admin();
    try {
      await c.query("delete from core.vote_casts where vote_id = $1", [voteId]);
      await c.query("delete from core.votes where id = $1", [voteId]);
      await c.query("delete from core.person_roles where person_id = any($1::uuid[])", [ids.people]);
      await c.query("delete from core.people where id = any($1::uuid[])", [ids.people]);
      await c.query("delete from core.districts where id = any($1::uuid[])", [Object.values(ids.districts)]);
    } finally {
      await c.end();
    }
    await cleanup(t);
  });

  it("lists each district with no cast and why, as the web role", async () => {
    const c = await webClient();
    try {
      const data = await voteMapData(c, voteId);
      expect(data!.current).toBe(true);
      expect(data!.seats.map((s) => s.unit)).toEqual([ids.districts["1"]]);
      expect(data!.empty).toEqual([
        { id: ids.districts["2"], code: "2", why: "no_cast" },
        { id: ids.districts["3"], code: "3", why: "delegate" },
        { id: ids.districts["4"], code: "4", why: "vacant" },
      ]);
    } finally {
      await c.end();
    }
  });
});
