// K-606: a floterial House district overlaps its base districts, so the address lookup keeps both
// and the maps draw only the base shapes. A New Hampshire point returns its base and floterial
// House district; the cookie, /reps, the vote map, and the dashboards' district data keep them
// apart (decision 0634).
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { districtsAtPoint, decodeDistricts, encodeDistricts, findDistricts } from "@/lib/data/districts";
import { districtMap } from "@/lib/data/dashboards";
import { membersFor } from "@/lib/data/people";
import { voteMapData } from "@/lib/data/voteMap";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const SQUARE = "MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))";

async function district(
  c: Client,
  chamber: string,
  code: string,
  kind: "base" | "floterial",
  geoid: string | null,
): Promise<string> {
  const { rows } = await c.query<{ id: string }>(
    `insert into core.districts (chamber_id, plan_year, valid_from, code, name, seats, geoid,
                                 kind, geom, centroid)
     values ($1, 2022, '2022-01-01', $2, $3, 1, $4, $5,
             st_geogfromtext($6), st_centroid(st_geogfromtext($6)))
     returning id`,
    [chamber, code, `District ${code}`, geoid, kind, SQUARE],
  );
  return rows[0]!.id;
}

async function member(c: Client, chamber: string, districtId: string, name: string): Promise<string> {
  const { rows } = await c.query<{ id: string }>(
    "insert into core.people (full_name, sort_name) values ($1, $1) returning id",
    [name],
  );
  const id = rows[0]!.id;
  await c.query(
    `insert into core.person_roles (person_id, chamber_id, district_id, party, start_date)
     values ($1, $2, $3, 'Democratic', '2023-01-01')`,
    [id, chamber, districtId],
  );
  return id;
}

describe("the address lookup keeps a base and a floterial district", () => {
  const t = tag();
  let core: Core;
  let web: Client;
  let baseId: string;
  let floterialId: string;
  let baseMember: string;
  let floterialMember: string;

  beforeAll(async () => {
    core = await makeCore(t);
    web = await webClient();
    const c = await admin();
    try {
      // The finder's cookie holds a two-letter state abbreviation; a city's is free to be one.
      await c.query("update core.jurisdictions set abbr = 'kh' where id = $1", [core.jurisdictionId]);
      baseId = await district(c, core.lower, "1", "base", "99001");
      floterialId = await district(c, core.lower, "629", "floterial", null);
      baseMember = await member(c, core.lower, baseId, `Base Member ${t}`);
      floterialMember = await member(c, core.lower, floterialId, `Floterial Member ${t}`);
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    await web?.end();
    const c = await admin();
    try {
      await c.query("delete from core.person_roles where chamber_id = $1", [core.lower]);
      await c.query("delete from core.people where full_name like $1", [`% ${t}`]);
      await c.query("delete from core.districts where chamber_id = $1", [core.lower]);
    } finally {
      await c.end();
    }
    await cleanup(t);
  });

  it("returns the base district before the floterial one", async () => {
    const found = await districtsAtPoint(web, { lat: 0.5, lon: 0.5 }, "2026-11-20");
    expect(found.filter((d) => d.kind === "lower").map((d) => [d.districtKind, d.code])).toEqual([
      ["base", "1"],
      ["floterial", "629"],
    ]);
  });

  it("puts both codes in the cookie and lists both districts' members", async () => {
    const result = await findDistricts({ lat: 0.5, lon: 0.5 }, { client: web, on: "2026-11-20" });
    expect(result.status).toBe("found");
    if (result.status !== "found") return;
    expect(result.districts.map((d) => [d.kind, d.code])).toEqual([
      ["lower", "1"],
      ["lower", "629"],
    ]);
    const choice = decodeDistricts(encodeDistricts(result));
    expect(choice?.districts).toEqual([
      { kind: "lower", code: "1" },
      { kind: "lower", code: "629" },
    ]);
    const members = await membersFor(web, choice!);
    expect(members.map((m) => m.personId).sort()).toEqual([baseMember, floterialMember].sort());
  });
});

describe("the vote map places no seat on a floterial shape", () => {
  const t = tag();
  let core: Core;
  let web: Client;
  let voteId: string;
  let baseId: string;
  let floterialId: string;
  let people: string[] = [];

  beforeAll(async () => {
    core = await makeCore(t);
    web = await webClient();
    const c = await admin();
    try {
      baseId = await district(c, core.lower, "1", "base", "99001");
      floterialId = await district(c, core.lower, "629", "floterial", null);
      // District 2 is a base seat with no cast, so the empty list has a base row to check.
      await district(c, core.lower, "2", "base", "99002");
      people = [
        await member(c, core.lower, baseId, `Aye Base ${t}`),
        await member(c, core.lower, floterialId, `Aye Floterial ${t}`),
      ];
      const session = await c.query<{ id: string }>(
        "select session_id as id from core.votes where id = $1",
        [core.voteId],
      );
      const vote = await c.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind, threshold,
                                 record_kind, result, reported_counts, source_key)
         values ($1, $2, '2027-03-02', 'Final passage', 'passage', 'majority_elected', 'roll_call',
                 'pass', '{"aye": 2}', $3) returning id`,
        [session.rows[0]!.id, core.lower, `k606-${t}`],
      );
      voteId = vote.rows[0]!.id;
      for (const personId of people) {
        await c.query(
          "insert into core.vote_casts (vote_id, person_id, name_raw, position) values ($1, $2, 'Aye', 'aye')",
          [voteId, personId],
        );
      }
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    await web?.end();
    const c = await admin();
    try {
      await c.query("delete from core.vote_casts where vote_id = $1", [voteId]);
      await c.query("delete from core.votes where id = $1", [voteId]);
      await c.query("delete from core.person_roles where chamber_id = $1", [core.lower]);
      await c.query("delete from core.people where full_name like $1", [`% ${t}`]);
      await c.query("delete from core.districts where chamber_id = $1", [core.lower]);
    } finally {
      await c.end();
    }
    await cleanup(t);
  });

  it("shades the base seat and leaves the floterial seat off the map", async () => {
    const data = await voteMapData(web, voteId);
    expect(data).not.toBeNull();
    const by = Object.fromEntries(data!.seats.map((s) => [s.name, s]));
    expect(by[`Aye Base ${t}`]).toMatchObject({ unit: baseId, district: "1" });
    expect(by[`Aye Floterial ${t}`]).toMatchObject({ unit: null, district: "629" });
    expect(data!.empty.map((d) => d.code)).toContain("2");
    expect(data!.empty.map((d) => d.code)).not.toContain("629");
  });
});

describe("the dashboards' district data leaves floterial shapes out", () => {
  const t = tag();
  let core: Core;
  let web: Client;
  const key = `k606-${t}-map`;

  beforeAll(async () => {
    core = await makeCore(t);
    web = await webClient();
    const c = await admin();
    try {
      const baseId = await district(c, core.lower, "1", "base", "99001");
      const floterialId = await district(c, core.lower, "629", "floterial", null);
      await c.query(
        `insert into ml.district_maps (map_key, jurisdiction_id, chamber_id, name, computed_at, bbox)
         values ($1, $2, $3, 'Test map', now(), array[-1, -1, 1, 1])`,
        [key, core.jurisdictionId, core.lower],
      );
      for (const [id, code] of [
        [baseId, "1"],
        [floterialId, "629"],
      ] as const) {
        await c.query(
          `insert into ml.district_shapes (map_key, district_id, code, name, seats)
           values ($1, $2, $3, $4, 1)`,
          [key, id, code, `District ${code}`],
        );
      }
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    await web?.end();
    const c = await admin();
    try {
      await c.query("delete from ml.district_maps where map_key = $1", [key]);
      await c.query("delete from core.districts where chamber_id = $1", [core.lower]);
    } finally {
      await c.end();
    }
    await cleanup(t);
  });

  it("returns only the base district", async () => {
    const map = await districtMap(web, key);
    expect(map).not.toBeNull();
    expect(map!.data.districts.map((d) => d.code)).toEqual(["1"]);
  });
});
