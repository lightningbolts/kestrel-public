// Every source in plain words, and each panel's own read time (K-320, decision 0393).
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { LegislatureTable } from "@/components/NationalMap";
import { OtherLegislatures } from "@/components/OtherLegislatures";
import { WeighIn } from "@/components/WeighIn";
import { billVotes, sourcesFor as billSources } from "@/lib/data/bills";
import type { Legislature } from "@/lib/data/dashboards";
import { sourcesFor } from "@/lib/data/people";
import { chamberMakeup } from "@/lib/data/votePage";
import { LEGISLATURE_FEEDS, newestBillRead, sourceName } from "@/lib/sources";
import { admin, tag, webClient } from "./fixtures";

const SCHEMA = fileURLToPath(new URL("../../../packages/schema/schema.sql", import.meta.url));

/** Every adapter named in schema.sql's ingest.freshness_targets rows. */
function freshnessAdapters(): string[] {
  const sql = readFileSync(SCHEMA, "utf8");
  const blocks = sql.match(/insert into ingest\.freshness_targets[\s\S]*?on conflict/g) ?? [];
  const out = new Set<string>();
  for (const b of blocks) for (const m of b.matchAll(/^\s*\('([^']+)',/gm)) out.add(m[1]!);
  return [...out];
}

/** The words a reader sees, without the markup. */
const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'");

describe("source names", () => {
  it("names every adapter with a freshness target in plain words", () => {
    const adapters = freshnessAdapters();
    expect(adapters.length).toBeGreaterThan(50);
    const unnamed = adapters.filter((a) => sourceName(a) === a);
    expect(unnamed).toEqual([]);
  });

  it("lists every state fast adapter that reads bills, actions, or hearings among the legislature feeds", () => {
    // Feeds that read only roll calls, text, or early action hints, and targets that are not one feed.
    const notBillFeeds = new Set([
      "us-votes",
      "us-house-floor",
      "us-senate-floor",
      "us-senate-press",
      "bill-text",
      "bill-data",
      "federal-register-eo",
      "wa-governor-eo",
      "ne-governor-eo",
      "nj-governor-eo",
      "mt-governor-eo",
      "sd-governor-eo",
      "ia-governor-eo",
      "la-governor-eo",
      "md-governor-eo",
      "nv-governor-eo",
      "nm-governor-eo",
      "ct-governor-eo",
      "hi-governor-eo",
      "az-governor-eo",
      "de-governor-eo",
      "fl-governor-eo",
      "ga-governor-eo",
      "mi-governor-eo",
      "pr-governor-eo",
      "al-governor-eo",
      "ak-governor-eo",
      "ar-governor-eo",
      "ca-governor-eo",
      "mo-governor-eo",
      "ny-governor-eo",
      "nc-governor-eo",
      "va-governor-eo",
      "wi-governor-eo",
      "sc-governor-eo",
      "ut-governor-eo",
      "vt-governor-eo",
      "wv-governor-eo",
      "wa-ofm-fiscal-notes",
      "wa-rcw",
      "us-code",
      "pa-palegis-votes",
      "ok-okhouse",
      "ri-rilegislature",
      "vt-legislature-milestones",
    ]);
    const missing = freshnessAdapters().filter((a) => !notBillFeeds.has(a) && !LEGISLATURE_FEEDS.includes(a));
    expect(missing).toEqual([]);
  });

  it("names each state's bulk text loader without its slug", () => {
    expect(sourceName("bulk-text-wa")).not.toContain("bulk-text");
  });
});

const legislature = (abbr: string, sources: Legislature["sources"]): Legislature => ({
  abbr,
  reasons: {},
  name: `State ${abbr}`,
  title: "Legislature",
  kind: "state",
  sessionName: "2027 session",
  computedAt: new Date("2026-11-30T15:00:00Z"),
  sources,
  timeZone: "America/Chicago",
  notCurrent: [],
  figures: { introduced: { value: 10, bills: 10 } as never },
  chambers: [],
  makeup: null,
  representation: {},
  senators: [],
});

describe("the national table and the home tile map", () => {
  // The roster and the census run after the bill feed, as the daily people run does in production.
  const ok = legislature("ok", [
    { adapter: "openstates", asOf: "2026-11-30T10:00:00Z" },
    { adapter: "openstates-people", asOf: "2026-11-30T12:00:00Z" },
    { adapter: "census-population", asOf: "2026-11-30T13:00:00Z" },
  ]);

  it("cites the bill feed in a row's Source column, not the roster or the census", () => {
    const html = renderToStaticMarkup(<LegislatureTable rows={[ok]} sort="name" dir="asc" />);
    const row = text(html.match(/<tr data-abbr="ok">([\s\S]*?)<\/tr>/)![1]!);
    expect(row).toContain("Open States, as of Nov 30, 2026, 4:00 AM CST");
    expect(row).not.toContain("people data");
    expect(row).not.toContain("Census");
  });

  it("falls back to the newest read when a row has no bill feed", () => {
    expect(newestBillRead([{ adapter: "census-population", asOf: "2026-11-30T13:00:00Z" }])?.adapter).toBe(
      "census-population",
    );
    expect(newestBillRead([])).toBeNull();
  });

  it("names each source once on the tile map, with its newest read", () => {
    const tx = legislature("tx", [
      { adapter: "openstates", asOf: "2026-11-30T11:00:00Z" },
      { adapter: "openstates-people", asOf: "2026-11-30T12:30:00Z" },
    ]);
    const html = renderToStaticMarkup(<OtherLegislatures states={[ok, tx]} congress={null} />);
    const line = text(html.match(/<p class="source">([\s\S]*?)<\/p>/)![1]!);
    expect(line.match(/Open States/g)).toHaveLength(1);
    expect(line).toBe("As of Nov 30, 2026, 3:00 AM PST, from Open States.");
    expect(line).not.toContain("people data");
    expect(line).not.toContain("Census");
  });
});

describe("How to weigh in", () => {
  it("cites the legislature's newest read when no hearing is set", () => {
    const html = renderToStaticMarkup(
      <WeighIn
        billIdentifier="HB 1"
        hearing={null}
        close={null}
        signupUrl={null}
        hasSignupLink={false}
        commentUrl={null}
        seats={null}
        timeZone="America/Los_Angeles"
        fallback={{ adapter: "wa-wslws", asOf: "2026-11-30T18:05:00Z" }}
      />,
    );
    expect(html).toContain("No hearing scheduled.");
    expect(text(html)).toContain("As of Nov 30, 2026, 10:05 AM PST, from Washington Legislative Web Services.");
    expect(html).not.toContain("No source is recorded yet.");
  });
});

describe("each panel's own legislature's read", () => {
  const t = tag();
  const ok = `ocd-jurisdiction/test:k320ok-${t}/government`;
  const tx = `ocd-jurisdiction/test:k320tx-${t}/government`;
  const chamber = `k320-${t}-lower`;
  let web: Client;
  let billId: string;
  let personId: string;

  beforeAll(async () => {
    const c = await admin();
    try {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name) values
         ($1, 'city', $3, $4, 'America/Chicago', 'Test Legislature'),
         ($2, 'city', $5, $6, 'America/Chicago', 'Test Legislature')`,
        [ok, tx, `Okla ${t}`, `o${t}`, `Tex ${t}`, `x${t}`],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
         values ($1, $2, 'lower', 'House of Representatives', 'Representative', 101)`,
        [chamber, ok],
      );
      const session = (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, '2027', '2027 session', 'regular', true, '2027-02-01') returning id`,
          [ok],
        )
      ).rows[0]!.id;
      // Oklahoma's people and bill runs; then a bulk text load, newer than both; then a Texas
      // Open States run, newer than all of them.
      const run = async (adapter: string, jid: string, at: string) =>
        (
          await c.query<{ id: string }>(
            `insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
             values ($1, $2, 'live', 'succeeded', $3::timestamptz - interval '5 minutes', $3, 'test') returning id`,
            [adapter, jid, at],
          )
        ).rows[0]!.id;
      const people = await run("openstates-people", ok, "2026-11-30 08:00Z");
      const bills = await run("openstates", ok, "2026-11-30 10:00Z");
      await run("bulk-text-ok", ok, "2026-11-30 11:00Z");
      await run("openstates", tx, "2026-11-30 14:00Z");
      personId = (
        await c.query<{ id: string }>(
          "insert into core.people (full_name, sort_name, last_run_id) values ($1, $1, $2) returning id",
          [`Pat Member ${t}`, people],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, 'Republican', '2025-01-01')`,
        [personId, chamber],
      );
      billId = (
        await c.query<{ id: string }>(
          `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                   identifier, title, stage, content_hash, changed_at, last_run_id)
           values ($1, $2, $3, 'HB', 1, 'HB 1', 'A test bill', 'introduced', '\\x00', now(), $4) returning id`,
          [ok, session, chamber, bills],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                                 record_kind, result, reported_counts, counts_match, source_key, last_run_id)
         values ($1, $2, $3, '2027-02-20', 'Final passage', 'passage', 'majority_elected', 'roll_call',
                 'pass', '{"aye": 0, "nay": 0}', true, $4, $5)`,
        [session, chamber, billId, `k320-${t}-vote`, bills],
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
      await c.query("delete from core.votes where bill_id = $1", [billId]);
      await c.query("delete from core.bills where id = $1", [billId]);
      await c.query("delete from core.person_roles where person_id = $1", [personId]);
      await c.query("delete from core.people where id = $1", [personId]);
      await c.query("delete from core.sessions where jurisdiction_id = $1", [ok]);
      await c.query("delete from core.chambers where jurisdiction_id = $1", [ok]);
      await c.query("delete from ingest.runs where jurisdiction_id = any($1::text[])", [[ok, tx]]);
      await c.query("delete from core.jurisdictions where id = any($1::text[])", [[ok, tx]]);
    } finally {
      await c.end();
    }
  });

  it("cites the roster's read on the makeup chart, not a newer bill text load", async () => {
    const makeup = await chamberMakeup({ client: web }, chamber, null, { unity: false });
    expect(makeup?.head.adapter).toBe("openstates-people");
    expect(new Date(makeup!.head.asOf!).toISOString()).toBe("2026-11-30T08:00:00.000Z");
  });

  it("keeps Oklahoma's as-of when Open States reads Texas later", async () => {
    const votes = await billVotes({ client: web }, billId);
    expect(new Date(votes.votes[0]!.asOf!).toISOString()).toBe("2026-11-30T10:00:00.000Z");
    const [bills] = await billSources({ client: web }, [billId]);
    expect(bills?.adapter).toBe("openstates");
    expect(new Date(bills!.asOf!).toISOString()).toBe("2026-11-30T10:00:00.000Z");
    const [scoped] = await sourcesFor(web, ["openstates"], [ok]);
    expect(new Date(scoped!.asOf!).toISOString()).toBe("2026-11-30T10:00:00.000Z");
  });
});
