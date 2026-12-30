// K-425 (decision 0483): a panel's feed is dated by the newest successful live check of that feed
// for the legislature, when no bill of the legislature changed after the panel was counted.
import type { Client, ClientBase } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { OtherLegislatures } from "@/components/OtherLegislatures";
import { dashboard, legislatures } from "@/lib/data/dashboards";
import { liveReads } from "@/lib/data/public";
import { admin, tag, webClient } from "./fixtures";

const t = tag();
// The count time T. The feed's run before it is the time the job stored.
const T = "2026-11-20T12:00:00.000Z";
const BEFORE = "2026-11-20T11:00:00.000Z";
const AT_30 = "2026-11-20T12:30:00.000Z";
const AT_55 = "2026-11-20T12:55:00.000Z";
const CENSUS = "2026-11-01T00:00:00.000Z";
// Three legislatures: one whose bills did not change after T, one with a bill changed at T+40m,
// and one whose feed ran later than both (another state's run never dates this one).
const quiet = { id: `ocd-jurisdiction/test:k425q-${t}/government`, abbr: `q${t}` };
const busy = { id: `ocd-jurisdiction/test:k425b-${t}/government`, abbr: `b${t}` };
const other = { id: `ocd-jurisdiction/test:k425o-${t}/government`, abbr: `o${t}` };
const all = [quiet, busy, other];
const PANELS = ["summary", "makeup", "pace", "topics", "bottlenecks", "passage_time", "sponsors"];
const stored = [
  { adapter: "census-population", asOf: CENSUS },
  { adapter: "wa-wslws", asOf: BEFORE },
];
let web: Client;

beforeAll(async () => {
  const c = await admin();
  try {
    for (const j of all) {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'territory', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
        [j.id, `Test ${j.abbr}`, j.abbr],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
         values ($1, $2, 'unicameral', 'Legislature', 'Senator', 15)`,
        [`k425-${j.abbr}`, j.id],
      );
      const s = await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, '2025-2026', '2025-26 session', 'biennium', true, '2025-01-13') returning id`,
        [j.id],
      );
      // A bill that last changed before the count, in every legislature.
      await c.query(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, introduced_on, content_hash, changed_at)
         values ($1, $2, $3, 'B', 1, 'B 1', 'Concerning water', 'introduced', '2025-01-14', '\\x00', $4)`,
        [j.id, s.rows[0]!.id, `k425-${j.abbr}`, "2026-11-19T00:00:00Z"],
      );
      // The run the job saw, two checks after the count that found nothing, a failed run after
      // those, and a backfill.
      await c.query(
        `insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version) values
         ('wa-wslws', $1, 'live', 'succeeded', $2::timestamptz - interval '1 minute', $2, 'test'),
         ('wa-wslws', $1, 'live', 'succeeded', $3::timestamptz - interval '1 minute', $3, 'test'),
         ('wa-wslws', $1, 'live', 'succeeded', $4::timestamptz - interval '1 minute', $4, 'test'),
         ('wa-wslws', $1, 'live', 'failed', '2026-11-20 13:05Z', '2026-11-20 13:06Z', 'test'),
         ('wa-wslws', $1, 'backfill', 'succeeded', '2026-11-20 13:10Z', '2026-11-20 13:20Z', 'test'),
         ('census-population', $1, 'live', 'succeeded', '2026-11-20 13:00Z', '2026-11-20 13:01Z', 'test')`,
        [j.id, BEFORE, AT_30, AT_55],
      );
      for (const panel of PANELS) {
        await c.query(
          `insert into ml.dashboard_panels (scope, panel, jurisdiction_id, session_id, computed_at, sources, facts)
           values ($1, $2, $3, $4, $5, $6::jsonb, '{}')`,
          [j.abbr, panel, j.id, s.rows[0]!.id, T, JSON.stringify(stored)],
        );
      }
    }
    // The busy legislature's bill changed at T+40m: its count is behind that change.
    await c.query(`update core.bills set changed_at = '2026-11-20 12:40Z' where jurisdiction_id = $1`, [busy.id]);
    // The other legislature's feed ran later still.
    await c.query(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
       values ('wa-wslws', $1, 'live', 'succeeded', '2026-11-20 13:29Z', '2026-11-20 13:30Z', 'test')`,
      [other.id],
    );
  } finally {
    await c.end();
  }
  web = await webClient();
});

afterAll(async () => {
  await web?.end();
  const c = await admin();
  try {
    const ids = all.map((j) => j.id);
    await c.query("delete from ml.dashboard_panels where jurisdiction_id = any($1)", [ids]);
    await c.query("delete from core.bills where jurisdiction_id = any($1)", [ids]);
    await c.query("delete from core.sessions where jurisdiction_id = any($1)", [ids]);
    await c.query("delete from core.chambers where jurisdiction_id = any($1)", [ids]);
    await c.query("delete from ingest.runs where jurisdiction_id = any($1)", [ids]);
    await c.query("delete from core.jurisdictions where id = any($1)", [ids]);
  } finally {
    await c.end();
  }
});

const wslws = (sources: { adapter: string | null; asOf: string | null }[]) =>
  sources.find((s) => s.adapter === "wa-wslws")?.asOf;
const census = (sources: { adapter: string | null; asOf: string | null }[]) =>
  sources.find((s) => s.adapter === "census-population")?.asOf;

/** A client that counts its queries, and serves `national` for the stored national row. */
function counting(client: ClientBase, national?: unknown): { client: ClientBase; sql: string[] } {
  const sql: string[] = [];
  const proxy = new Proxy(client, {
    get(target, prop, receiver) {
      if (prop !== "query") return Reflect.get(target, prop, receiver);
      return (text: string, ...rest: unknown[]) => {
        sql.push(text);
        if (national && text.includes("from ml.dashboard_national")) return Promise.resolve({ rows: [{ payload: national }] });
        return (target.query as (...a: unknown[]) => unknown).call(target, text, ...rest);
      };
    },
  });
  return { client: proxy, sql };
}

describe("a panel's feed dated by its newest check that found nothing new", () => {
  it("moves to the newest successful live run after the count when no bill changed", async () => {
    const d = await dashboard(web, quiet.abbr);
    const summary = d!.panels.find((p) => p.name === "summary")!.panel!;
    expect(wslws(summary.sources)).toBe(AT_55);
    // Not the failed run at 13:06 or the backfill at 13:20, nor the other state's run at 13:30.
    expect(summary.computedAt.toISOString()).toBe(T);
  });

  it("keeps the count's time when a bill changed after the count", async () => {
    const d = await dashboard(web, busy.abbr);
    for (const { panel } of d!.panels.filter((p) => p.panel)) expect(wslws(panel!.sources)).toBe(BEFORE);
  });

  it("leaves static sources at their stored time", async () => {
    const d = await dashboard(web, quiet.abbr);
    expect(census(d!.panels[0]!.panel!.sources)).toBe(CENSUS);
  });

  it("never dates a count by a failed run, a backfill, or another state's run", async () => {
    const c = await admin();
    try {
      // Only failed and backfill runs after the count: nothing moves.
      await c.query(
        `update ingest.runs set status = 'failed' where jurisdiction_id = $1 and adapter = 'wa-wslws' and finished_at > $2`,
        [other.id, T],
      );
      const [r] = await liveReads(web, [{ computedAt: T, sources: stored }], () => other.id);
      expect(wslws(r!.sources)).toBe(BEFORE);
      // A run of this feed for another legislature leaves the quiet one at its own newest check.
      await c.query(`update ingest.runs set status = 'succeeded' where jurisdiction_id = $1 and finished_at = '2026-11-20 13:30Z'`, [
        other.id,
      ]);
      const [q] = await liveReads(web, [{ computedAt: T, sources: stored }], () => quiet.id);
      expect(wslws(q!.sources)).toBe(AT_55);
    } finally {
      await c.end();
    }
  });

  it("never moves a source back or past the newest successful run", async () => {
    const later = [{ adapter: "wa-wslws", asOf: "2026-11-20T13:00:00.000Z" }];
    const [r] = await liveReads(web, [{ computedAt: T, sources: later }], () => quiet.id);
    expect(wslws(r!.sources)).toBe("2026-11-20T13:00:00.000Z");
  });

  it("adds one query to a dashboard page, not one per panel", async () => {
    const { client, sql } = counting(web);
    await dashboard(client, quiet.abbr);
    expect(sql.filter((q) => q.includes("jsonb_to_recordset")).length).toBe(1);
    // Without a feed among the sources the page makes no added query.
    const { client: plain, sql: none } = counting(web);
    await liveReads(plain, [{ computedAt: T, sources: [{ adapter: "census-population", asOf: CENSUS }] }], () => quiet.id);
    expect(none).toEqual([]);
  });

  it("shows the moved time in the home page's source list for that legislature", async () => {
    const row = (j: { abbr: string }) => ({
      abbr: j.abbr,
      name: `Test ${j.abbr}`,
      title: "Test Legislature",
      kind: "territory",
      sessionName: "2025-26 session",
      computedAt: T,
      sources: stored,
      facts: { billCounts: {} },
      timeZone: "America/Los_Angeles",
    });
    const figure = (j: { abbr: string }) => ({
      scope: j.abbr,
      id: `00000000-0000-4000-8000-${j === quiet ? "000000000001" : "000000000002"}`,
      chamberId: null,
      grp: "*",
      label: "Introduced",
      measure: "introduced",
      value: 10,
      kind: "bills",
      ord: 1,
    });
    const national = {
      rows: [row(quiet), row(busy)],
      figures: [figure(quiet), figure(busy)],
      chambers: [],
      makeup: [{ scope: quiet.abbr, control: null, computedAt: T, sources: stored }],
      seats: [],
      senators: [],
    };
    const { client, sql } = counting(web, national);
    const { states, congress } = await legislatures(client);
    expect(sql.filter((q) => q.includes("jsonb_to_recordset")).length).toBe(1);
    const q = states.find((l) => l.abbr === quiet.abbr)!;
    expect(wslws(q.sources)).toBe(AT_55);
    expect(wslws(q.makeup!.sources)).toBe(AT_55);
    expect(wslws(states.find((l) => l.abbr === busy.abbr)!.sources)).toBe(BEFORE);
    // 12:55 UTC is 4:55 AM Pacific; the busy legislature keeps 3:00 AM. The caption lists each
    // source once at its newest time (decision 0462), so each legislature is drawn alone.
    const html = (abbr: string) =>
      renderToStaticMarkup(<OtherLegislatures states={states.filter((l) => l.abbr === abbr)} congress={congress} />);
    expect(html(quiet.abbr)).toContain("As of Nov 20, 2026, 4:55 AM PST, from Washington Legislative Web Services");
    expect(html(busy.abbr)).toContain("As of Nov 20, 2026, 3:00 AM PST, from Washington Legislative Web Services");
  });
});
