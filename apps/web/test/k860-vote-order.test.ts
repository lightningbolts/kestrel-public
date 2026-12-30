import { expect, it } from "vitest";
import { FLOOR_ORDER } from "@/lib/data/public";
import { admin } from "./fixtures";

it("lists the March 12 Senate appointments in reverse roll order, independent of insertion", async () => {
  const c = await admin();
  try {
    const { rows } = await c.query<{ day_seq: number }>(
      `select * from (values (1,11), (2,15), (3,13), (4,14), (5,12)) as calls(id, day_seq)
       cross join (select date '2026-03-12' as voted_on, null::timestamptz as voted_at) d
       order by ${FLOOR_ORDER}`,
    );
    expect(rows.map((r) => r.day_seq)).toEqual([15, 14, 13, 12, 11]);
    const indexes = await c.query<{ indexdef: string }>(
      `select indexdef from pg_indexes where schemaname = 'core' and tablename = 'votes'
       and indexname in ('votes_floor_roll_calls', 'votes_chamber_roll_calls', 'votes_session_roll_calls')`,
    );
    expect(indexes.rows).toHaveLength(3);
    for (const index of indexes.rows) expect(index.indexdef.toLowerCase()).toContain(`, ${FLOOR_ORDER})`);
  } finally {
    await c.end();
  }
});
