import { Notes, Section, StackedBars } from "../components/Section";

const C = { both: "#4f46e5", web: "#7c3aed", workers: "#0f766e", unused: "#cbd5e1" };

const usage = [
  { label: "ingest · pipeline bookkeeping", both: 5, web: 0, workers: 14, unused: 0 },
  { label: "core · legislative truth", both: 76, web: 3, workers: 19, unused: 2 },
  { label: "ml · precomputed figures", both: 21, web: 2, workers: 6, unused: 4 },
  { label: "app · workspaces", both: 27, web: 17, workers: 1, unused: 1 },
];

const schemas = [
  { name: "os", tables: "~13 read", writer: "Open States container", what: "Open States' own Django tables. Kestrel reads them with SQL only." },
  { name: "ingest", tables: "19", writer: "Ingestion workers", what: "runs, raw_objects, cursors, jobs, host_pacing, freshness_targets, adapter_health, coverage" },
  { name: "core", tables: "100", writer: "Normalizer and text jobs", what: "jurisdictions, sessions, people, committees, bills and children, votes, hearings, text, statutes, lobbying, events" },
  { name: "ml", tables: "33", writer: "ML and rollup jobs", what: "dashboards, counts, member voting stats, district maps; a few reserved for deferred prediction" },
  { name: "app", tables: "46", writer: "Web app (dispatcher writes deliveries)", what: "users, workspaces, memberships, lists, positions, notes, drafts, alert rules, deliveries, reports, billing, audit log, AI chats" },
  { name: "partman", tables: "extension", writer: "pg_partman", what: "Partition upkeep for time-partitioned tables such as core.bill_events" },
];

const domains: [string, string][] = [
  ["Places and sessions", "jurisdictions, chambers, sessions, session_cutoffs, districts, district_tiles"],
  ["People", "people, person_source_ids, person_roles, committees, committee_members"],
  ["Bills", "bills, bill_source_ids, bill_relations, bill_sponsors, bill_actions, bill_versions, amendments, enactments"],
  ["Votes and hearings", "votes, vote_casts, hearings, hearing_items, testimony, testimony_counts"],
  ["Text and AI output", "bill_version_sections, bill_version_diffs, summaries, policy_directions, bill_minhash, related_bills, bill_text_search"],
  ["Events", "event_keys (dedupe), bill_events (partitioned), rule_events, follow_events"],
  ["Law and rules", "statutes, statute_nodes, statute_bill_links, rule_codes, rulemakings, rule_filings"],
  ["Money and influence", "fiscal_notes, fiscal_rollups, lobby_reports, lda_*, pacs, pac_contributions, orgs"],
];

const stores: [string, string, string][] = [
  ["Cloudflare R2", "Raw payloads, extracted text, rendered reports, map tiles", "Workers; the web app reads"],
  ["Workers KV", "MCP OAuth grants, MCP daily usage, assistant checkpoints", "Web app"],
  ["Cloudflare D1", "Next.js cache tags, so a purge reaches every data center", "Web app (OpenNext)"],
  ["R2 (Next cache)", "Next.js incremental data cache", "Web app (OpenNext)"],
  ["Browser localStorage", "A reader's own AI model key", "Browser only"],
];

export function Database() {
  return (
    <Section
      id="db"
      n={3}
      title="Database: one Postgres, six schemas, 198 tables"
      lead="There is one database: Postgres 17 on Supabase. Each schema acts like its own logical database with exactly one writer (rule 2). The web role has no write access to core or ml."
    >
      <h3>Tables per schema, and who uses them</h3>
      <p class="small muted">
        A table counts as used when non-test code names it as schema.table. 191 of 198 are used. The 7 unused are placeholders, mostly for
        the deferred prediction work.
      </p>
      <StackedBars
        unit="tables"
        rows={usage.map((u) => ({
          label: u.label,
          segs: [
            { value: u.both, color: C.both, label: "Web and workers" },
            { value: u.web, color: C.web, label: "Web only" },
            { value: u.workers, color: C.workers, label: "Workers only" },
            { value: u.unused, color: C.unused, label: "Not referenced" },
          ],
        }))}
      />
      <table>
        <thead>
          <tr>
            <th>Schema</th>
            <th class="r">Tables</th>
            <th>Only writer</th>
            <th>What it holds</th>
          </tr>
        </thead>
        <tbody>
          {schemas.map((s) => (
            <tr key={s.name}>
              <td>
                <code>{s.name}</code>
              </td>
              <td class="r">{s.tables}</td>
              <td>{s.writer}</td>
              <td>{s.what}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div class="two">
        <div>
          <h3>Inside core (100 tables)</h3>
          <table>
            <tbody>
              {domains.map(([k, v]) => (
                <tr key={k}>
                  <th style={{ width: "34%" }}>{k}</th>
                  <td class="small">{v}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div>
          <h3>State outside Postgres</h3>
          <table>
            <thead>
              <tr>
                <th>Store</th>
                <th>Holds</th>
                <th>Written by</th>
              </tr>
            </thead>
            <tbody>
              {stores.map(([a, b, c]) => (
                <tr key={a}>
                  <td>{a}</td>
                  <td class="small">{b}</td>
                  <td class="small">{c}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h3>Migrations</h3>
          <ul class="small">
            <li>
              Alembic for core, ingest, ml: 211 revisions, ids like <code>k158_task_status</code>, one head enforced by CI.
            </li>
            <li>Drizzle for app: 46 SQL migrations.</li>
            <li>
              Every migration also updates <code>schema.sql</code>; CI builds a fresh database and checks it matches.
            </li>
          </ul>
        </div>
      </div>
      <Notes>
        <ul>
          <li>"One database, but six schemas with one writer each. That gives the isolation of separate services without distributed transactions."</li>
          <li>Why not microservice databases: the normalizer needs one transaction across the data change, the event, and the job.</li>
          <li>
            Show <code>core.bill_events</code> as the interesting table: range-partitioned by detection time, with uniqueness kept in the small
            <code> event_keys</code> table because a unique index on a partitioned table must include the partition key.
          </li>
        </ul>
      </Notes>
    </Section>
  );
}
