// K-1089: "Who is behind these bills" reads each matching bill once. The search hands on what the
// sponsor read needs, so a topic with thousands of bills does not go back to core.bills for them.
import type { ClientBase } from "pg";
import { expect, it } from "vitest";
import { matchedIds, topicSponsors } from "@/lib/data/topicPeople";

const bills = { ids: ["a", "b"], places: ["us-wa", "us-or"], introduced: ["2025-01-10", null], enacted: [true, false] };

it("reads core.bills in the search alone", async () => {
  const asked: { sql: string; values?: unknown[] }[] = [];
  const client = {
    query: async (sql: string, values?: unknown[]) => {
      asked.push({ sql, values });
      return { rows: [/array_agg\(b\.id/.test(sql) ? bills : { parties: [], sponsors: [] }] };
    },
  } as unknown as ClientBase;
  await topicSponsors(client, await matchedIds(client, "tax"));
  const reads = asked.filter((a) => /core\.bills\b/.test(a.sql));
  expect(reads).toHaveLength(1);
  expect(reads[0]!.values).toEqual(["tax"]);
  expect(asked.at(-1)!.values).toEqual([bills.ids, bills.places, bills.introduced, bills.enacted]);
});
