// K-929 (decision 0829), part C: the cutoff rules exist twice, in the worker (insights/cutoffs.py
// and compute.py's _cutoff_panel) and here (lib/data/triage.ts). Both suites run the one fixture,
// packages/schema/fixtures/cutoff_cases.json, so the two cannot drift: a case added or changed
// there is checked on both sides (services/ingest/tests/test_k929_cutoff_cases.py is the other).
// The rules and panel cases need no database. The `days` cases run the production SQL itself
// (CUTOFF_TODAY_SQL and CUTOFF_DAYS_LEFT_SQL in triage.ts, which `cutoffInputs` uses) in Postgres
// at each case's fixed instant, zone and date, so a change to that expression (UTC, say) fails here.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { admin } from "./fixtures";
import {
  CUTOFF_DAYS_LEFT_SQL,
  CUTOFF_TODAY_SQL,
  CUTOFF_WARN_DAYS,
  cutoffApplies,
  cutoffBinds,
  cutoffCleared,
  cutoffTriage,
  type CutoffFacts,
  type SessionCutoff,
  type TrackedBill,
} from "@/lib/data/triage";

type Step = [string | null, string];
type Facts = { stage: string; origin: string | null; passed?: Step[]; referred?: Step[] };
type Rule = { name: string; kind: string; chamber: string | null; facts: Facts; applies: boolean; cleared?: boolean; bound: boolean };
type Row = { bill: string; label: string; on: string; exempt_note: string | null };
type Panel = {
  name: string;
  bills: { id: string; session: string; in_session: boolean; facts: Facts }[];
  cutoffs: { session: string; kind: string; chamber: string | null; on: string; days_left: number; live: boolean; label: string; exempt_note: string | null }[];
  missed: Row[];
  near: Row[];
};
type Day = { name: string; now: string; zone: string; cutoff_on: string; days_left: number };

const fixture = JSON.parse(
  readFileSync(fileURLToPath(new URL("../../../packages/schema/fixtures/cutoff_cases.json", import.meta.url)), "utf8"),
) as { rules: Rule[]; panel: Panel[]; days: Day[] };

const toFacts = (f: Facts): CutoffFacts => ({
  stage: f.stage,
  origin: f.origin,
  passed: (f.passed ?? []).map(([chamber, kind]) => ({ chamber, kind })),
  referred: (f.referred ?? []).map(([chamber, kind]) => ({ chamber, kind })),
});

describe("the shared cutoff cases: rules", () => {
  it("has the cases", () => {
    expect(fixture.rules.length).toBeGreaterThan(50);
    expect(new Set(fixture.rules.map((r) => r.name)).size).toBe(fixture.rules.length);
  });

  for (const c of fixture.rules) {
    it(c.name, () => {
      const f = toFacts(c.facts);
      expect(cutoffApplies(c.kind, c.chamber, f), "applies").toBe(c.applies);
      if (c.applies) expect(cutoffCleared(c.kind, c.chamber, f), "cleared").toBe(c.cleared);
      expect(cutoffBinds(c.kind, c.chamber, f), "bound").toBe(c.bound);
    });
  }
});

describe("the shared cutoff cases: near and missed", () => {
  for (const c of fixture.panel) {
    it(c.name, () => {
      const bills: TrackedBill[] = c.bills.map((b) => ({ billId: b.id, identifier: b.id, sessionId: b.session, inSession: b.in_session }));
      const facts = new Map(c.bills.map((b) => [b.id, toFacts(b.facts)]));
      const cutoffs: SessionCutoff[] = c.cutoffs.map((x) => ({
        sessionId: x.session,
        kind: x.kind,
        chamber: x.chamber,
        chamberName: null,
        on: x.on,
        label: x.label,
        exemptNote: x.exempt_note,
        daysLeft: x.days_left,
        live: x.live,
      }));
      const out = cutoffTriage(bills, cutoffs, facts);
      const rows = (list: typeof out.near): Row[] =>
        list.map((r) => ({ bill: r.billId, label: r.label, on: r.on, exempt_note: r.exemptNote })).sort((a, b) => a.bill.localeCompare(b.bill));
      const sorted = (list: Row[]) => [...list].sort((a, b) => a.bill.localeCompare(b.bill));
      expect(rows(out.missed), "missed").toEqual(sorted(c.missed));
      expect(rows(out.near), "near").toEqual(sorted(c.near));
    });
  }
});

describe("the shared cutoff cases: days left, in the legislature's own zone", () => {
  // The production expressions themselves (triage.ts), run by Postgres with the case's fixed
  // instant, zone and cutoff date: the same lateral join and days-left expression `cutoffInputs` uses.
  const sql = `select ${CUTOFF_DAYS_LEFT_SQL} as days
                 from (select $1::date as cutoff_on) c
                 cross join (select $3::text as timezone) j
                 ${CUTOFF_TODAY_SQL}`;
  let db: Client;
  beforeAll(async () => {
    db = await admin();
  });
  afterAll(async () => {
    await db.end();
  });

  for (const c of fixture.days) {
    it(c.name, async () => {
      const { rows } = await db.query<{ days: number }>(sql, [c.cutoff_on, c.now, c.zone]);
      expect(rows[0]!.days).toBe(c.days_left);
    });
  }

  it("puts the warning at the same 3 days the worker's fixture assumes", () => {
    expect(CUTOFF_WARN_DAYS).toBe(3);
    const near = fixture.days.filter((d) => d.days_left >= 0 && d.days_left <= CUTOFF_WARN_DAYS);
    expect(near.length).toBeGreaterThan(0);
  });
});
