// An empty panel still says when Kestrel last looked and where (UI test 2026-11-25, F-15,
// AGENTS.md section 8): the newest live read of the legislature stands in for the rows' sources.
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { PanelSource } from "@/components/Dashboard";
import { SourceLine } from "@/components/SourceLine";
import { figurePage } from "@/lib/data/dashboards";
import { latestRead } from "@/lib/data/public";
import { admin, tag, webClient } from "./fixtures";

const t = tag();
const jid = `ocd-jurisdiction/test:k87s-${t}/government`;
let web: Client;
let figureId: string;

beforeAll(async () => {
  const c = await admin();
  try {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'city', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
      [jid, `Test ${t}`, `s${t}`],
    );
    // A failed run and a backfill are skipped, as is the governor's order list, which reads no
    // bills. The last bill read finished after the dashboard count below.
    await c.query(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version) values
       ('wa-wslws', $1, 'live', 'succeeded', '2026-11-25 17:50Z', '2026-11-25 17:57Z', 'test'),
       ('wa-wslws', $1, 'live', 'failed', '2026-11-25 18:00Z', '2026-11-25 18:01Z', 'test'),
       ('openstates', $1, 'backfill', 'succeeded', '2026-11-25 18:05Z', '2026-11-25 18:10Z', 'test'),
       ('wa-wslws', $1, 'live', 'running', '2026-11-25 18:20Z', null, 'test'),
       ('wa-governor-eo', $1, 'live', 'succeeded', '2026-11-25 18:30Z', '2026-11-25 18:31Z', 'test'),
       ('wa-wslws', $1, 'live', 'succeeded', '2026-11-25 21:50Z', '2026-11-25 22:00Z', 'test')`,
      [jid],
    );
    // A dashboard panel the job counted with no run behind its rows, as while a load runs.
    await c.query(
      `insert into ml.dashboard_panels (scope, panel, jurisdiction_id, computed_at, sources)
       values ($1, 'sponsors', $2, '2026-11-25 21:42Z', '[]')`,
      [`s${t}`, jid],
    );
    figureId = (
      await c.query<{ id: string }>(
        `insert into ml.dashboard_figures (id, scope, panel, grp, label, measure, value, bill_ids, ord)
         values (gen_random_uuid(), $1, 'sponsors', '*', 'Pat', 'sponsored', 0, '{}', 1) returning id`,
        [`s${t}`],
      )
    ).rows[0]!.id;
  } finally {
    await c.end();
  }
  web = await webClient();
});

afterAll(async () => {
  await web?.end();
  const c = await admin();
  try {
    await c.query("delete from ml.dashboard_panels where jurisdiction_id = $1", [jid]);
    await c.query("delete from ingest.runs where jurisdiction_id = $1", [jid]);
    await c.query("delete from core.jurisdictions where id = $1", [jid]);
  } finally {
    await c.end();
  }
});

describe("source line on an empty panel", () => {
  it("finds the newest finished live read of the legislature's bill feeds", async () => {
    const read = await latestRead(web, jid);
    expect(read?.adapter).toBe("wa-wslws");
    expect(read?.asOf.toISOString()).toBe("2026-11-25T22:00:00.000Z");
    const earlier = await latestRead(web, jid, { before: new Date("2026-11-25T21:42:00Z") });
    expect(earlier?.adapter).toBe("wa-wslws");
    expect(earlier?.asOf.toISOString()).toBe("2026-11-25T17:57:00.000Z");
    expect(await latestRead(web, jid, { before: new Date("2026-11-25T12:00:00Z") })).toBeNull();
    expect(await latestRead(web, `${jid}-none`)).toBeNull();
  });

  it("shows the fallback only when the panel has no rows", () => {
    const fallback = { adapter: "wa-wslws", asOf: "2026-11-25T17:57:00Z" };
    const empty = renderToStaticMarkup(<SourceLine sources={[]} fallback={fallback} />);
    expect(empty).toContain("As of Nov 25, 2026, 9:57 AM PST, from Washington Legislative Web Services.");
    expect(empty).not.toContain("No source is recorded yet.");
    const rows = renderToStaticMarkup(
      <SourceLine sources={[{ adapter: "openstates", asOf: "2026-11-24T12:00:00Z" }]} fallback={fallback} />,
    );
    expect(rows).toContain("from Open States");
    expect(rows).not.toContain("Washington Legislative Web Services");
    expect(renderToStaticMarkup(<SourceLine sources={[]} />)).toContain("No source is recorded yet.");
  });
});

describe("source line read times", () => {
  it("keeps each source's newest read time, whatever the row order", () => {
    const html = renderToStaticMarkup(
      <SourceLine
        sources={[
          { adapter: "wa-wslws", asOf: null },
          { adapter: "wa-wslws", asOf: "2026-11-24T17:00:00Z" },
          { adapter: "wa-wslws", asOf: "2026-11-25T17:57:00Z" },
          { adapter: "wa-wslws", asOf: "2026-11-23T17:00:00Z" },
        ]}
      />,
    );
    expect(html).toContain("As of Nov 25, 2026, 9:57 AM PST, from Washington Legislative Web Services.");
  });
});

describe("dashboard panel with no run behind its rows", () => {
  it("cites the newest live read, and says when it was counted", async () => {
    const page = await figurePage(web, figureId, 1);
    // The read before the count (17:57) stands in for the sources; the legislature has no bill
    // changed since the count, so the 22:00 check that found nothing new dates it (K-425,
    // decision 0483).
    expect(page?.panel.sources).toEqual([{ adapter: "wa-wslws", asOf: "2026-11-25T22:00:00.000Z" }]);
    const html = renderToStaticMarkup(<PanelSource panel={page!.panel} />);
    expect(html).toContain("from Washington Legislative Web Services");
    expect(html).toContain("Counted Nov 25, 2026");
    expect(html).not.toContain("No data is on file");
  });

  it("says no source is recorded, with the count time, when the legislature has no live read", () => {
    const html = renderToStaticMarkup(
      <PanelSource panel={{ sources: [], computedAt: new Date("2026-11-25T21:42:00Z") } as never} />,
    );
    expect(html).toContain("No source is recorded yet. Counted Nov 25, 2026, 1:42 PM PST.");
  });
});
