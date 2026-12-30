// K-720 (decision 0699): the workspace dashboard's optional reads each run in a savepoint, so one
// that fails (a 2 s statement timeout under load) gives its fallback and leaves the transaction
// usable for the reads after it, instead of aborting them all. And the live-as-of lookup reads
// each feed's newest succeeded run from runs_succeeded_jurisdiction, the index made for it.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { asUser, optional } from "@/lib/db";
import { liveReads } from "@/lib/data/public";
import { admin, webClient } from "./fixtures";

let c: Client;
let web: Client;

beforeAll(async () => {
  c = await admin();
  web = await webClient();
});

afterAll(async () => {
  await c.end();
  await web.end();
});

describe("an optional read", () => {
  it("gives its fallback on failure and leaves the transaction usable", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const out = await asUser(
      null,
      async (_db, client) => {
        const failed = await optional(client, "test read", async () => {
          await client.query("select 1/0");
          return "never";
        }, "fallback");
        const ok = await optional(client, "next read", async () => (await client.query<{ n: number }>("select 2 as n")).rows[0]!.n, 0);
        return { failed, ok };
      },
      { client: web, readOnly: true },
    );
    expect(out).toEqual({ failed: "fallback", ok: 2 });
    expect(logged).toHaveBeenCalledTimes(1);
    expect(String(logged.mock.calls[0]![0])).toContain("test read");
    logged.mockRestore();
  });

  it("returns the read's value when it succeeds", async () => {
    const v = await asUser(null, (_db, client) => optional(client, "r", async () => 7, 0), { client: web, readOnly: true });
    expect(v).toBe(7);
  });
});

describe("the live-as-of lookup", () => {
  it("reads each feed's newest run from runs_succeeded_jurisdiction", async () => {
    const texts: { text: string; values: unknown[] }[] = [];
    const capture = {
      query: async (text: string, values: unknown[]) => {
        texts.push({ text, values });
        return { rows: [] };
      },
    } as unknown as Client;
    const computedAt = new Date("2026-12-09T12:00:00Z").toISOString();
    await liveReads(
      capture,
      [{ computedAt, sources: [{ adapter: "wa-wslws", asOf: null }] }] as never,
      () => "wa",
    );
    const { text, values } = texts[0]!;
    await c.query("begin");
    try {
      // Enough runs that the right index is clearly the cheapest. On the few rows other tests
      // leave behind, the planner sometimes chose runs_finished, which costs the same there.
      await c.query(`insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
        select 'k720-' || (i % 50), 'k720', 'live', 'succeeded', at, at, 'k720'
          from generate_series(1, 20000) i, lateral (select timestamptz '2026-12-10' + i * interval '1 minute' as at) t`);
      await c.query("analyze ingest.runs");
      await c.query("set local enable_seqscan = off");
      await c.query(`prepare k720_live as ${text}`);
      const params = values.map((v) => c.escapeLiteral(Array.isArray(v) ? `{${v.join(",")}}` : String(v))).join(", ");
      const { rows } = await c.query<{ "QUERY PLAN": string }>(`explain (costs off) execute k720_live(${params})`);
      const plan = rows.map((r) => r["QUERY PLAN"]).join("\n");
      expect(plan).toMatch(/runs_succeeded_jurisdiction on runs/);
      expect(plan).not.toMatch(/runs_adapter_started/);
    } finally {
      await c.query("rollback");
      await c.query("deallocate all");
    }
  });
});
