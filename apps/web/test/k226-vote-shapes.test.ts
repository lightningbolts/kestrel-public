// K-226: the District map on a roll call draws real district shapes (states on the U.S. Senate),
// shaded by the seats' votes in the seat chart's color groups, hatched where a feature's seats
// split, with each cast placed by the member's role on the vote date rather than the cast's own
// (often empty) district and party columns.
// docs/decisions/0305-vote-map-district-shapes.md
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { mapSource, voteMapData, type VoteMapSeat } from "@/lib/data/voteMap";
import { patterns, seatLine, shadeUnits, unplaced, voteLegend } from "@/lib/map/voteShading";
import { voteStyle } from "@/lib/map/voteStyle";
import type { MapColors, TileManifest } from "@/lib/map/style";
import { PUBLIC_ROUTES } from "@/lib/route";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const seat = (over: Partial<VoteMapSeat>): VoteMapSeat => ({
  personId: null,
  name: "A. Moreno",
  title: "Rep.",
  party: "Democratic",
  position: "aye",
  district: "15",
  unit: "d15",
  unitName: "District 15",
  ...over,
});

describe("shading", () => {
  it("gives a one-member district its seat's color group", () => {
    const [u] = shadeUnits([seat({})], "party_vote");
    expect(u).toMatchObject({ id: "d15", name: "District 15", fills: ["var(--dem)"], stroke: null });
  });

  it("uses the vote colors, not party colors, in the vote-only view", () => {
    const units = shadeUnits([seat({}), seat({ unit: "d3", position: "nay", party: "Republican" })], "vote");
    expect(units.map((u) => u.fills[0])).toEqual(["var(--yea)", "var(--nay)"]);
  });

  it("hatches a multi-member district in its two largest groups", () => {
    const seats = [
      seat({ name: "A. One" }),
      seat({ name: "B. Two", position: "nay", party: "Republican" }),
      seat({ name: "C. Three", position: "nay", party: "Republican" }),
      seat({ name: "D. Four", position: "excused" }),
    ];
    const [u] = shadeUnits(seats, "vote");
    expect(u!.fills).toEqual(["var(--nay)", "var(--yea)"]);
    expect(u!.seats.map((s) => s.name)).toEqual(["A. One", "B. Two", "C. Three", "D. Four"]);
    expect(patterns([u!])).toEqual([
      { image: "vote-hatch:var(--nay)|var(--yea)", kind: "hatch", fills: ["var(--nay)", "var(--yea)"], ids: ["d15"] },
    ]);
  });

  it("keeps one fill where every seat of a district voted alike", () => {
    const [u] = shadeUnits([seat({ name: "A" }), seat({ name: "B" })], "party_vote");
    expect(u!.fills).toHaveLength(1);
  });

  it("splits a state whose two senators voted apart, named in full", () => {
    const senators = [
      seat({ title: "Sen.", name: "S. Collins", party: "Republican", district: "ME", unit: "me", unitName: "ME" }),
      seat({ title: "Sen.", name: "A. King", party: "Independent", position: "nay", district: "ME", unit: "me", unitName: "ME" }),
    ];
    const [u] = shadeUnits(senators, "party_vote", true);
    expect(u!.name).toBe("Maine");
    expect(u!.fills).toHaveLength(2);
    expect(u!.fills[0]).toBe("var(--rep)");
  });

  it("draws a not-voting seat as paper edged in its party's color", () => {
    const [u] = shadeUnits([seat({ position: "not_voting", party: "Republican" })], "party_vote");
    expect(u!.stroke).toBeTruthy();
  });

  it("lists the seats it cannot place and counts every seat in the legend", () => {
    const seats = [seat({}), seat({ name: "C. St. Clair", unit: null, district: null, party: null })];
    expect(unplaced(seats).map((s) => s.name)).toEqual(["C. St. Clair"]);
    expect(voteLegend(seats, "vote").reduce((n, r) => n + r.count, 0)).toBe(2);
    expect(seatLine(seats[0]!)).toBe("Rep. A. Moreno (D): Aye");
  });

  it("picks the tile layer for each chamber", () => {
    expect(mapSource("us-upper", "upper")).toBe("states");
    expect(mapSource("us-lower", "lower")).toBe("congress");
    expect(mapSource("nh-lower", "lower")).toBe("lower");
    expect(mapSource("ca-upper", "upper")).toBe("upper");
  });

  it("is a listed public route", () => {
    expect(PUBLIC_ROUTES).toContain("/votes/[id]/map");
  });
});

describe("style", () => {
  const manifest: TileManifest = {
    basemap: { key: "basemap/t.pmtiles", build: "t", built_at: "x" },
    glyphs: "fonts/{fontstack}/{range}.pbf",
    shapes: {
      layers: { states: "s.pmtiles", congress: "c.pmtiles", upper: "u.pmtiles", lower: "l.pmtiles" },
      hash: "a",
      built_at: "x",
    },
  };
  const colors = new Proxy({}, { get: () => "#808080" }) as MapColors;

  it("reads each shape's fill from feature state and adds one pattern layer per hatch", () => {
    const style = voteStyle("https://tiles.test", manifest, colors, "lower", [
      { image: "vote-hatch:a|b", ids: ["x", "y"] },
      { image: "vote-hatch:c|d", ids: ["z"] },
    ]) as { layers: { id: string; paint?: Record<string, unknown>; filter?: unknown }[] };
    const ids = style.layers.map((l) => l.id);
    expect(ids).toContain("shade");
    expect(ids).toContain("hatch-0");
    expect(ids).toContain("hatch-1");
    expect(ids).not.toContain("hatch");
    expect(ids.indexOf("vote-edge")).toBe(ids.indexOf("outline") + 1);
    const shade = style.layers.find((l) => l.id === "shade")!;
    expect(JSON.stringify(shade.paint)).toContain('"feature-state","c"');
    expect(style.layers.find((l) => l.id === "hatch-0")!.filter).toEqual(["in", ["get", "id"], ["literal", ["x", "y"]]]);
  });
});

describe("voteMapData", () => {
  const t = tag();
  let core: Core;
  let voteId: string;
  const ids: { people: string[]; districts: string[] } = { people: [], districts: [] };

  beforeAll(async () => {
    core = await makeCore(t);
    const c = await admin();
    try {
      const square = "MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))";
      for (const code of ["4", "9"]) {
        const d = await c.query<{ id: string }>(
          `insert into core.districts (chamber_id, plan_year, valid_from, code, name, seats, geom, centroid)
           values ($1, 2022, '2022-01-01', $2, $3, 2, st_geogfromtext($4), st_centroid(st_geogfromtext($4))) returning id`,
          [core.lower, code, `District ${code}`, square],
        );
        ids.districts.push(d.rows[0]!.id);
      }
      const session = await c.query<{ id: string }>("select session_id as id from core.votes where id = $1", [core.voteId]);
      const v = await c.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind, threshold, record_kind,
                                 result, reported_counts, source_key)
         values ($1, $2, '2027-03-02', 'Final passage', 'passage', 'majority_elected', 'roll_call', 'pass',
                 '{"aye": 2, "nay": 1}', $3) returning id`,
        [session.rows[0]!.id, core.lower, `k226-${t}`],
      );
      voteId = v.rows[0]!.id;
      // Two members of District 4 and one of District 9; the casts carry no district and no party.
      const members: [string, string, string, string, string][] = [
        ["Ana", "Moreno", "Democratic", ids.districts[0]!, "aye"],
        ["Ben", "Lee", "Republican", ids.districts[0]!, "nay"],
        ["Cy", "Park", "Republican", ids.districts[1]!, "aye"],
      ];
      for (const [given, family, party, district, position] of members) {
        const p = await c.query<{ id: string }>(
          `insert into core.people (full_name, given_name, family_name, sort_name) values ($1, $2, $3, $4) returning id`,
          [`${given} ${family}`, given, family, `${family}, ${given}`],
        );
        const pid = p.rows[0]!.id;
        ids.people.push(pid);
        // A role that ended before the vote, in another district and party, must not be used.
        await c.query(
          `insert into core.person_roles (person_id, chamber_id, party, district_id, start_date, end_date)
           values ($1, $2, 'Independent', $3, '2023-01-01', '2025-01-01'),
                  ($1, $2, $4, $5, '2025-01-01', null)`,
          [pid, core.lower, ids.districts[1]!, party, district],
        );
        await c.query(`insert into core.vote_casts (vote_id, person_id, name_raw, position) values ($1, $2, $3, $4)`, [
          voteId,
          pid,
          family,
          position,
        ]);
      }
      // A cast with no person: its own district column is the fallback.
      await c.query(
        `insert into core.vote_casts (vote_id, name_raw, position, party_at_vote, district_at_vote)
         values ($1, 'Diaz', 'excused', 'Democratic', '9'), ($1, 'Nobody', 'absent', null, null),
                ($1, 'Ross (D-WA)', 'aye', null, null)`,
        [voteId],
      );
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
      await c.query("delete from core.districts where id = any($1::uuid[])", [ids.districts]);
    } finally {
      await c.end();
    }
    await cleanup(t);
  });

  it("places each cast by the member's role on the vote date, as the web role", async () => {
    const c = await webClient();
    try {
      const data = await voteMapData(c, voteId);
      expect(data).toMatchObject({ chamberId: core.lower, source: "lower", current: true });
      const by = Object.fromEntries(data!.seats.map((s) => [s.name.split(" ").pop(), s]));
      expect(by.Moreno).toMatchObject({ party: "Democratic", district: "4", unit: ids.districts[0], unitName: "District 4", title: "Rep." });
      expect(by.Lee).toMatchObject({ party: "Republican", district: "4", unit: ids.districts[0] });
      expect(by.Park).toMatchObject({ party: "Republican", district: "9", unit: ids.districts[1] });
      expect(by.Diaz).toMatchObject({ party: "Democratic", district: "9", unit: ids.districts[1] });
      expect(by.Nobody).toMatchObject({ unit: null, party: null });
      // Congress prints the party after an unlinked name.
      expect(by["(D-WA)"]).toMatchObject({ party: "D", unit: null });
      const units = shadeUnits(data!.seats, "vote");
      expect(units.find((u) => u.id === ids.districts[0])!.fills).toHaveLength(2);
    } finally {
      await c.end();
    }
  });

  it("returns null for a vote that is not a roll call", async () => {
    const c = await webClient();
    try {
      expect(await voteMapData(c, "00000000-0000-0000-0000-000000000000")).toBeNull();
    } finally {
      await c.end();
    }
  });
});
