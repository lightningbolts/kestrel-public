// K-643: the national map's state house and senate layers read their districts in batches of
// whole maps, so no one statement sends megabytes, and the map loads them as parts, one batch
// each (?part=n), drawing each as it arrives (decision 0655). The batches joined, and the parts
// joined, must be exactly the rows one read gives, in the same order. The reads run on
// the dashboard seed (test/dashboards-setup.ts) as kestrel_web.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { Client, type QueryConfig, type QueryResult } from "pg";
import { DISTRICT_ROWS_PER_READ, LAYER_STATEMENT_TIMEOUT, districtBatches, joinParts, layerData, layerPart } from "@/lib/data/dashboards";
import type { LayerPart } from "@/lib/map/layerParts";
import { DASHBOARD_DB } from "./dashboards-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
let db: Client;

beforeAll(async () => {
  db = new Client({ connectionString: `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}` });
  await db.connect();
});

afterAll(async () => {
  await db.end();
});

/** The row count of every statement that read district shapes with their figures. */
function countShapeReads(client: Client): { rows: number[]; restore: () => void } {
  const rows: number[] = [];
  const query = client.query.bind(client) as (q: string | QueryConfig, v?: unknown[]) => Promise<QueryResult>;
  (client as unknown as { query: typeof query }).query = async (q, v) => {
    const result = await query(q, v);
    const text = typeof q === "string" ? q : q.text;
    if (text.includes("s.members") && text.includes("ml.district_shapes")) rows.push(result.rows.length);
    return result;
  };
  return { rows, restore: () => ((client as unknown as { query: typeof query }).query = query) };
}

describe("districtBatches", () => {
  it("keeps maps whole and in order, each batch under the limit unless one map alone is over", () => {
    const maps = [
      { key: "a", districts: 300 },
      { key: "b", districts: 300 },
      { key: "c", districts: 300 },
      { key: "d", districts: 900 },
      { key: "e", districts: 10 },
    ];
    expect(districtBatches(maps, 750)).toEqual([["a", "b"], ["c"], ["d"], ["e"]]);
    expect(districtBatches(maps, 10_000)).toEqual([["a", "b", "c", "d", "e"]]);
    expect(districtBatches([], 750)).toEqual([]);
  });

  it("reads about 250 KB at most per statement, which crossed in 0.65 s at the slowest rate seen", () => {
    expect(DISTRICT_ROWS_PER_READ).toBeLessThanOrEqual(250);
  });
});

describe("layerData in batches", () => {
  // The seed has one map per layer, so each test adds copies of the seed's maps under other keys
  // inside a transaction it rolls back: no other test file ever sees them. Keys with a hyphen and
  // without one, and names that sort apart from their keys, check that the batches follow one
  // order, the maps' names, in every read.
  const COPIES = ["aa-x", "wa", "wa-lower-b", "wb", "zz"];
  let su: Client;

  beforeAll(async () => {
    su = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${DASHBOARD_DB}` });
    await su.connect();
  });

  afterAll(async () => {
    await su.end();
  });

  async function withCopies(fn: () => Promise<void>): Promise<void> {
    await su.query("begin");
    try {
      for (const [i, suffix] of COPIES.entries()) {
        await su.query(
          `insert into ml.district_maps (map_key, jurisdiction_id, chamber_id, name, computed_at, bbox)
           select map_key || '-' || $1, jurisdiction_id, chamber_id, name || ' copy ' || $2, computed_at, bbox
             from ml.district_maps where map_key not like '%-%-%-%'`,
          [suffix, i],
        );
        await su.query(
          `insert into ml.district_shapes (map_key, district_id, code, name, seats, members, bbox, figures, type_figures)
           select s.map_key || '-' || $1, s.district_id, s.code, s.name, s.seats, s.members, s.bbox, s.figures, s.type_figures
             from ml.district_shapes s where s.map_key || '-' || $1 in (select map_key from ml.district_maps)`,
          [suffix],
        );
      }
      await fn();
    } finally {
      await su.query("rollback");
    }
  }

  for (const layer of ["lower", "upper", "congress"] as const) {
    for (const type of ["all", "bills"] as const) {
      it(`${layer}, ${type}: batches give the rows of one read, in order`, async () => {
        await withCopies(async () => {
          const whole = await layerData(su, layer, type, Number.MAX_SAFE_INTEGER);
          const perMap = new Map<string, number>();
          for (const d of whole.districts) perMap.set(d.map, (perMap.get(d.map) ?? 0) + 1);
          expect(perMap.size).toBeGreaterThan(COPIES.length);
          // A limit of one forces one statement per map.
          const counted = countShapeReads(su);
          let batched;
          try {
            batched = await layerData(su, layer, type, 1);
          } finally {
            counted.restore();
          }
          expect(batched).toEqual(whole);
          expect(counted.rows).toEqual([...perMap.values()]);
          // The default limit reads this small layer in one statement.
          const one = countShapeReads(su);
          try {
            expect(await layerData(su, layer, type)).toEqual(whole);
          } finally {
            one.restore();
          }
          expect(one.rows).toHaveLength(1);
        });
      });
    }
  }

  for (const layer of ["lower", "upper", "congress"] as const) {
    for (const type of ["all", "bills"] as const) {
      it(`${layer}, ${type}: the parts cover the layer once, in order, and join to the whole layer`, async () => {
        await withCopies(async () => {
          const whole = await layerData(su, layer, type);
          // A limit of one makes a part of each map.
          for (const limit of [1, 2, DISTRICT_ROWS_PER_READ]) {
            const first = await layerPart(su, layer, 0, type, limit);
            expect(first).not.toBeNull();
            const parts: LayerPart[] = [first!];
            for (let n = 1; n < first!.parts; n++) parts.push((await layerPart(su, layer, n, type, limit))!);
            if (limit === DISTRICT_ROWS_PER_READ) expect(first!.parts).toBe(1);
            else expect(first!.parts).toBeGreaterThan(1);
            for (const [n, p] of parts.entries()) {
              expect(p.part).toBe(n);
              expect(p.parts).toBe(first!.parts);
              expect(p.mapCount).toBe(whole.maps.length);
              expect(p.maps.length).toBeGreaterThan(0);
              // Each part's districts belong to its own maps, kept whole.
              const keys = new Set(p.maps.map((m) => m.key));
              expect(p.districts.every((d) => keys.has(d.map))).toBe(true);
            }
            // Every map and district once, in the whole layer's order.
            const joined = joinParts(parts);
            expect(joined).toEqual(whole);
            expect(new Set(joined.maps.map((m) => m.key)).size).toBe(joined.maps.length);
            expect(new Set(joined.districts.map((d) => `${d.map}|${d.id}`)).size).toBe(joined.districts.length);
            // Past the last part there is none.
            expect(await layerPart(su, layer, first!.parts, type, limit)).toBeNull();
          }
        });
      });
    }
  }

  it("a layer read may run longer than the 2 s web ceiling, inside its own transaction only", async () => {
    await withCopies(async () => {
      await su.query("set local statement_timeout = '2s'");
      await layerPart(su, "lower", 0);
      expect((await su.query<{ statement_timeout: string }>("show statement_timeout")).rows[0]!.statement_timeout).toBe(LAYER_STATEMENT_TIMEOUT);
    });
    expect(LAYER_STATEMENT_TIMEOUT).toBe("10s");
  });
});
