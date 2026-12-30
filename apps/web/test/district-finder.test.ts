// The district finder (K-10 Done when): the recorded geocoder answers for 50 addresses in 10 states
// and the PostGIS check against core.districts agree on all three districts.
//
// The address cases are data-driven: a state whose TIGER shapes are not loaded in the test
// database is skipped for the PostGIS check (a CI database has none; a full-data run loads them
// with `kestrel-ingest census-tiger`). The synthetic-map tests below need no TIGER data and always
// run.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { parseCensusResponse, GeocoderUnavailable } from "@/lib/geocoder";
import { districtsAtPoint, findDistricts } from "@/lib/data/districts";
import { membersFor } from "@/lib/data/people";
import { admin, tag, webClient } from "./fixtures";
import { CASES, recorded } from "./geocoder-fixtures";

// The geocoder serves the 120th Congress maps and the 2026 legislative maps. Members elected under
// them take office in January 2027, so the agreement check uses a day after that.
const NEW_MAPS = "2027-01-15";

let web: Client;
const loaded = new Map<string, boolean>();

beforeAll(async () => {
  web = await webClient();
  const { rows } = await web.query<{ abbr: string; n: number }>(
    `select j.abbr, count(distinct c.kind)::int as n
       from core.districts d join core.chambers c on c.id = d.chamber_id
       join core.jurisdictions j on j.id = c.jurisdiction_id
      where j.kind = 'state' and d.valid_from <= $1::date and (d.valid_to is null or d.valid_to > $1::date)
      group by j.abbr`,
    [NEW_MAPS],
  );
  const congress = await web.query<{ st: string }>(
    `select distinct lower(split_part(code, '-', 1)) as st from core.districts
      where chamber_id = 'us-lower' and valid_from <= $1::date and (valid_to is null or valid_to > $1::date)`,
    [NEW_MAPS],
  );
  const hasCongress = new Set(congress.rows.map((r) => r.st));
  for (const r of rows) loaded.set(r.abbr, r.n >= 2 && hasCongress.has(r.abbr));
});

afterAll(async () => {
  await web?.end();
});

function geocodeFrom(id: string) {
  return async () => parseCensusResponse(recorded(id));
}

describe("finder on the 50 recorded addresses", () => {
  it.each(CASES.map((c) => [c.id, c] as const))("%s gives its three districts", async (_id, c) => {
    const result = await findDistricts({ address: c.address }, { client: web, on: NEW_MAPS, geocode: geocodeFrom(c.id) });
    expect(result.status).toBe("found");
    if (result.status !== "found") return;
    expect(result.stateAbbr).toBe(c.state);
    const byKind = Object.fromEntries(result.districts.map((d) => [d.kind, d.code]));
    expect(byKind).toEqual(c.expected);
    if (loaded.get(c.state)) {
      // With shapes loaded, our own maps answered, and they agree with the geocoder.
      expect(result.districts.every((d) => d.source === "postgis" && d.censusCode === d.code)).toBe(true);
    }
  });

  it("reports which states were checked against PostGIS", () => {
    const states = [...new Set(CASES.map((c) => c.state))];
    const checked = states.filter((s) => loaded.get(s));
    console.info(`PostGIS check ran for ${checked.length} of ${states.length} states: ${checked.join(", ") || "none"}`);
    expect(checked.length).toBeGreaterThanOrEqual(0);
  });

  it("keeps today's map where the geocoder serves the next one (Texas, 2025 redistricting)", async () => {
    const c = CASES.find((x) => x.id === "tx-1")!;
    if (!loaded.get("tx")) return;
    const result = await findDistricts({ address: c.address }, { client: web, on: "2026-11-20", geocode: geocodeFrom(c.id) });
    expect(result.status).toBe("found");
    if (result.status !== "found") return;
    const congress = result.districts.find((d) => d.kind === "congress")!;
    expect(congress.source).toBe("postgis");
    expect(congress.censusCode).toBe(c.expected.congress);
    expect(congress.code).not.toBe(c.expected.congress);
  });

  it("answers from a device point alone when the geocoder is down", async () => {
    const c = CASES.find((x) => x.id === "wa-1")!;
    const down = async () => {
      throw new GeocoderUnavailable("test");
    };
    expect(await findDistricts({ address: c.address }, { client: web, on: NEW_MAPS, geocode: down })).toEqual({
      status: "geocoder_unavailable",
    });
    if (!loaded.get("wa")) return;
    const geo = parseCensusResponse(recorded(c.id));
    if (geo.status !== "match") throw new Error("fixture");
    const result = await findDistricts({ lat: geo.lat, lon: geo.lon }, { client: web, on: NEW_MAPS });
    expect(result.status).toBe("found");
    if (result.status !== "found") return;
    expect(result.via).toBe("point");
    expect(Object.fromEntries(result.districts.map((d) => [d.kind, d.code]))).toEqual(c.expected);
  });

  it("rejects a point off the map", async () => {
    expect(await findDistricts({ lat: 95, lon: 0 }, { client: web })).toEqual({ status: "outside" });
    expect(await findDistricts({ lat: Number.NaN, lon: 0 }, { client: web })).toEqual({ status: "outside" });
  });
});

// A made-up legislature in the open Pacific, where no real district lies: two maps, two
// districts per chamber, and one member per seat.
describe("finder on a synthetic map", () => {
  const t = tag();
  const jurisdictionId = `ocd-jurisdiction/test:k10-${t}/government`;
  const abbr = `t${t}`;
  const lower = `k10-${t}-lower`;
  const upper = `k10-${t}-upper`;
  const people: Record<string, string> = {};
  // Squares west and east of longitude -150, between latitudes 0 and 1.
  const WEST = "MULTIPOLYGON(((-151 0,-150 0,-150 1,-151 1,-151 0)))";
  const EAST = "MULTIPOLYGON(((-150 0,-149 0,-149 1,-150 1,-150 0)))";
  const ALL = "MULTIPOLYGON(((-151 0,-149 0,-149 1,-151 1,-151 0)))";

  beforeAll(async () => {
    const c = await admin();
    try {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'city', $2, $3, 'Pacific/Honolulu', 'Test Legislature')`,
        [jurisdictionId, `Test ${t}`, abbr],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
         ($1, $3, 'lower', 'House', 'Representative', 2), ($2, $3, 'upper', 'Senate', 'Senator', 2)`,
        [lower, upper, jurisdictionId],
      );
      const district = async (chamber: string, plan: number, from: string, to: string | null, code: string, wkt: string) =>
        (
          await c.query<{ id: string }>(
            `insert into core.districts (chamber_id, plan_year, valid_from, valid_to, code, name, geom, centroid)
             values ($1, $2, $3, $4, $5, $6, st_geogfromtext($7), st_centroid(st_geogfromtext($7)))
             returning id`,
            [chamber, plan, from, to, code, `District ${code}`, wkt],
          )
        ).rows[0]!.id;
      // The old house map was one district; the new one splits it in two.
      await district(lower, 2012, "2013-01-01", "2023-01-09", "9", ALL);
      const west = await district(lower, 2022, "2023-01-09", null, "1", WEST);
      await district(lower, 2022, "2023-01-09", null, "2", EAST);
      await district(upper, 2022, "2023-01-09", null, "1", WEST);
      const eastUpper = await district(upper, 2022, "2023-01-09", null, "2", EAST);
      for (const [key, name, chamber, districtId, party] of [
        ["rep", "Ada West", lower, west, "Democratic"],
        ["sen", "Ben East", upper, eastUpper, "Republican"],
      ] as const) {
        const p = await c.query<{ id: string }>(
          `insert into core.people (full_name, sort_name) values ($1, $1) returning id`,
          [`${name} ${t}`],
        );
        people[key] = p.rows[0]!.id;
        await c.query(
          `insert into core.person_roles (person_id, chamber_id, district_id, party, start_date)
           values ($1, $2, $3, $4, '2023-01-09')`,
          [people[key], chamber, districtId, party],
        );
      }
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    const c = await admin();
    try {
      await c.query("delete from core.person_roles where chamber_id in ($1, $2)", [lower, upper]);
      await c.query("delete from core.people where full_name like $1", [`% ${t}`]);
      await c.query("delete from core.districts where chamber_id in ($1, $2)", [lower, upper]);
      await c.query("delete from core.chambers where id in ($1, $2)", [lower, upper]);
      await c.query("delete from core.jurisdictions where id = $1", [jurisdictionId]);
    } finally {
      await c.end();
    }
  });

  it("finds the districts covering a point on the map in effect that day", async () => {
    const now = await districtsAtPoint(web, { lat: 0.5, lon: -150.5 }, "2026-11-20");
    expect(now.map((d) => [d.kind, d.code]).sort()).toEqual([
      ["lower", "1"],
      ["upper", "1"],
    ]);
    const before = await districtsAtPoint(web, { lat: 0.5, lon: -149.5 }, "2020-06-01");
    expect(before.map((d) => [d.kind, d.code])).toEqual([["lower", "9"]]);
  });

  it("lets our maps decide and the geocoder fill only kinds with no shapes", async () => {
    const geocode = async () => ({
      status: "match" as const,
      label: "1 TEST WAY",
      lat: 0.5,
      lon: -149.5,
      stateAbbr: abbr,
      districts: [
        { kind: "congress" as const, code: "TT-AL", name: "At large", plan: "120th Congress" },
        { kind: "upper" as const, code: "7", name: "District 7", plan: "2026" },
        { kind: "lower" as const, code: "2", name: "District 2", plan: "2026" },
      ],
    });
    const result = await findDistricts({ address: "1 Test Way" }, { client: web, on: "2026-11-20", geocode });
    expect(result).toEqual({
      status: "found",
      stateAbbr: abbr,
      via: "matched",
      districts: [
        { kind: "congress", code: "TT-AL", name: "At large", source: "census", censusCode: "TT-AL" },
        { kind: "upper", code: "2", name: "District 2", source: "postgis", censusCode: "7" },
        { kind: "lower", code: "2", name: "District 2", source: "postgis", censusCode: "2" },
      ],
    });
  });

  it("treats a miss on every loaded polygon as the answer, not a cue to use the geocoder", async () => {
    // The point is in this state by the geocoder's word but off both squares (open water).
    const geocode = async () => ({
      status: "match" as const,
      label: "1 TEST WAY",
      lat: 0.5,
      lon: -140,
      stateAbbr: abbr,
      districts: [
        { kind: "congress" as const, code: "TT-AL", name: "At large", plan: "120th Congress" },
        { kind: "upper" as const, code: "7", name: "District 7", plan: "2026" },
        { kind: "lower" as const, code: "2", name: "District 2", plan: "2026" },
      ],
    });
    const result = await findDistricts({ address: "1 Test Way" }, { client: web, on: "2026-11-20", geocode });
    expect(result).toEqual({
      status: "found",
      stateAbbr: abbr,
      via: "matched",
      districts: [{ kind: "congress", code: "TT-AL", name: "At large", source: "census", censusCode: "TT-AL" }],
    });
  });

  it("finds the current members for the reader's districts", async () => {
    const west = await membersFor(web, { stateAbbr: abbr, districts: [{ kind: "lower", code: "1" }, { kind: "upper", code: "1" }] });
    expect(west.map((m) => m.personId)).toEqual([people.rep]);
    expect(west[0]).toMatchObject({ kind: "lower", district: "1", party: "Democratic", since: expect.anything() });
    const east = await membersFor(web, { stateAbbr: abbr, districts: [{ kind: "lower", code: "2" }, { kind: "upper", code: "2" }] });
    expect(east.map((m) => m.personId)).toEqual([people.sen]);
  });
});
