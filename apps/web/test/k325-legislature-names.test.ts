// K-325 (decision 0398): one dashboard's page names every legislature from legislatureNames, a
// read of the stored national row without its figures. It must list exactly what legislatures()
// lists, from the stored row and from the live fallback alike.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { legislatureNames, legislatures } from "@/lib/data/dashboards";
import { admin, cleanup, makeCore, tag } from "./fixtures";

const t = tag();
let c: Client;

beforeAll(async () => {
  await makeCore(t);
  c = await admin();
});

afterAll(async () => {
  await c?.end();
  await cleanup(t);
});

const names = (r: Awaited<ReturnType<typeof legislatures>>) => ({
  states: r.states.map(({ abbr, name, kind }) => ({ abbr, name, kind })),
  congress: r.congress ? { abbr: r.congress.abbr, name: r.congress.name, kind: r.congress.kind } : null,
});

describe("legislatureNames", () => {
  it("lists the same legislatures, in the same order, as legislatures()", async () => {
    // Inside a transaction rolled back after, so the shared database keeps its own stored row.
    // Repeatable read gives every read below one snapshot: other test files add and remove their
    // own legislatures on the shared database while this runs, and in read committed a legislature
    // added between two reads made the two lists differ (CI, PR 480, 2026-12-02).
    await c.query("begin isolation level repeatable read");
    try {
      await c.query("delete from ml.dashboard_national");
      const live = await legislatureNames(c);
      expect(live).toEqual(names(await legislatures(c)));
      expect(live.states.length).toBeGreaterThan(0);

      await c.query("insert into ml.dashboard_national (payload, computed_at) values (ml.national_legislatures(), now())");
      const stored = await legislatureNames(c);
      expect(stored).toEqual(names(await legislatures(c)));
      expect(stored).toEqual(live);
    } finally {
      await c.query("rollback");
    }
  });
});
