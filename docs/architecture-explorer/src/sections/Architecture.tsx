import type { ComponentChildren } from "preact";
import { Graph } from "../components/Graph";
import { Notes, Section } from "../components/Section";
import { ARCH_H, ARCH_W, archEdges, archFlows, archNodes, archZones } from "../data/architecture";

const d = (title: string, items: ComponentChildren[], angle?: string) => ({
  title,
  body: (
    <>
      <ul>
        {items.map((x, i) => (
          <li key={i}>{x}</li>
        ))}
      </ul>
      {angle && <div class="angle">Interview angle: {angle}</div>}
    </>
  ),
});

const details = {
  src1: d("State legislatures", [
    "Official sites, SOAP and REST services, FTP drops, and PDFs, one shape per state.",
    "Free data only: no paid APIs. Free keys are allowed and skipped if missing.",
    "Read politely: 1 request per second per host, robots.txt, an identifying User-Agent.",
  ], "Free data is a product rule, and it is why there are many adapters to maintain."),
  src2: d("Congress", ["govinfo BILLSTATUS bulk data, congress.gov, House and Senate floor and vote feeds.", "Polled by their own hour-long pollers."]),
  src3: d("Public data files", ["Census TIGER district shapes, Washington PDC and federal LDA lobbying, fiscal notes, statutes, and rules.", "Loaded by daily or weekly jobs in the catch-up lane."]),
  cron: d("cron", [
    "About 145 entries; there is no daemon or orchestrator.",
    "57 entries start every minute; 49 of those are hour-long pollers.",
    "flock -n keeps one copy of each job, so a crashed poller is replaced within a minute.",
  ], "Why cron and not Kubernetes: one VM, self-healing by schedule, deploy is git pull."),
  slot: d("flock and slot.sh", [
    "Admission control: a job runs only while it holds a database slot in its lane.",
    "Catch-up lane: 2 slots (backfills, Open States, lobbying, ML). Live lane: 20 slots.",
    "No free slot: exit 75 and try again at the next start. A slot is a file lock, so it frees itself when the process dies.",
  ], "Backfills can never starve live updates or exhaust database connections."),
  ops: d("Operations jobs", [
    "health every 5 minutes against freshness targets; coverage daily.",
    "stale_runs closes runs open over 4 hours; restage re-parses stored payloads.",
    "backup: nightly pg_dump to S3-compatible storage. warm keeps the shared cache fresh.",
  ]),
  fast: d("Fast adapters", [
    "57 adapter packages, Kestrel's own code for official feeds (for example wa_wslws, tx_tlo, ny_nysenate).",
    "Contract: changed_since(cursor), fetch(ref), parse(raw) where parse is a pure function.",
    "Each is the primary source for its state, with its own freshness target and idle pace.",
  ], "Raw bytes are stored before parsing, so a parser bug never needs a new crawl."),
  osr: d("Open States container", [
    "The open-source Open States scrapers (GPL-3.0) run in their own Docker image.",
    "One hourly cron line loops over about 47 states, at most 2 at once; each state runs every 6 hours in session and daily out of session.",
    "Writes only the os schema. No Kestrel code imports it.",
  ], "License isolation: the only interface is SQL tables."),
  norm: d("Normalizer (pipeline/commit.py)", [
    "The only writer of core.bills and its children, whatever the source.",
    "Hashes the snapshot's canonical JSON; writes nothing when the hash is unchanged.",
    "Applies bill identity, action identity, time zones, Aye and Nay, and the stage machine.",
    "Records events through core.record_event() and enqueues jobs in the same transaction.",
  ], "This is where correctness lives: no false alerts and no duplicates."),
  queue: d("ingest.jobs", [
    "A plain Postgres table used as a queue: claim with FOR UPDATE SKIP LOCKED.",
    "30-minute lease, fencing by attempt number, backoff of 1, 2, 4, 8, 16 minutes, then dead.",
    "Partial unique index allows one open job per (kind, dedupe_key).",
  ], "Transactional enqueue: an event can never exist without its alert job."),
  alerts: d("Alerts", [
    "Three processes, each looping 55 seconds and restarted every minute: match, send, purge.",
    "One delivery per (user, event, channel), enforced by a unique key.",
    "Target: under 60 seconds from detection to email.",
  ]),
  text: d("Text workers", [
    "fetch_text downloads PDF, HTML, or DOCX, stores it, and extracts text.",
    "Then: version diffs, Gemini summaries, MinHash related bills, full-text search chunks, embeddings.",
    "Spread across hosts by per-site pacing; an optional second machine adds fetch capacity.",
  ]),
  reports: d("Report worker", ["Claims render_report jobs, builds the document from workspace lists and positions, renders PDF, DOCX, or CSV, and uploads it to R2.", "Heavy work stays off Cloudflare Workers."]),
  ml: d("ML rollups", ["Hourly precomputation of dashboards, counts, district maps, and member voting statistics into ml tables.", "Prediction is deferred; pages only read these tables."], "Dashboards never run a heavy aggregate when someone opens them."),
  pg: d("Postgres 17 on Supabase", [
    "One database, six schemas: os, ingest, core, ml, app, plus partman.",
    "198 tables in schema.sql (191 used by code), 8 views, 38 functions.",
    "One writer per schema; the web role cannot write core or ml.",
    "Extensions: PostGIS, pgvector, pg_trgm, btree_gin, btree_gist, citext, pg_partman.",
  ], "Treat each schema as a bounded context with one owner."),
  r2: d("Cloudflare R2", ["Raw payloads (with a SHA-256 row in ingest.raw_objects), extracted text, rendered reports, map tiles.", "No egress fees, so storing everything raw is cheap."]),
  llm: d("LLM API", ["Gemini Flash-Lite writes bill summaries with Kestrel's key, input capped at 32,000 characters, current sessions only.", "Ask Kestrel can also use the reader's own model key, kept in the browser."]),
  edge: d("Edge cache", ["Anonymous public HTML only, kept 60 seconds.", "Keyed by URL plus deploy version, so a deploy never serves old HTML."]),
  next: d("Next.js on Cloudflare Workers", [
    "80 pages and 53 API route handlers, built with OpenNext.",
    "Every route needs a session and a rate limit unless wrapped in public() (74 public routes).",
    "All queries go through one helper in lib/db that sets the user per transaction.",
  ], "Workers have a CPU limit, so pages only read precomputed data."),
  hyper: d("Hyperdrive", ["Pools connections close to Postgres.", "Query caching is off because results depend on app.user_id.", "Two configs for two roles: kestrel_web and kestrel_billing."]),
  dcache: d("Shared data cache", ["sharedRead: fresh for 300 seconds, then served stale while it refreshes (1 hour, or 24 hours when tagged).", "A signed purge from the alerts worker calls revalidateTag('bill:<id>'). Tags live in D1."]),
  dobj: d("Durable Object, KV, D1", ["WORKSPACE_LIVE Durable Object handles live workspace WebSockets.", "KV keeps MCP OAuth grants and daily usage. D1 keeps Next.js cache tags."]),
  reader: d("Public readers", ["Anyone can read bills, votes, legislators, and dashboards without signing in.", "Rate limit: 120 requests per minute per IP on public paths."]),
  member: d("Workspace members", ["Roles: owner, admin, editor, guest. A client guest sees only their own client's records.", "Lists, positions, notes, amendment drafts, alert rules, reports. Rate limit: 300 per minute per user."]),
  mcp: d("MCP clients", ["External AI tools connect over MCP with OAuth.", "They get read tools over Kestrel's data, with daily usage limits."]),
  mail: d("Email and Slack", ["Resend sends email; Slack gets webhook posts; in-app needs no send.", "Retries at 1, 2, 4, 8, and 16 minutes, then failed."]),
};

export function Architecture() {
  return (
    <Section
      id="arch"
      n={1}
      title="High-level architecture"
      lead="Five zones: public sources, the worker server that writes, the storage in the middle, Cloudflare that serves reads, and the people who use it. Pick a flow to light up its path, or click any box."
    >
      <Graph
        title="Kestrel architecture"
        w={ARCH_W}
        h={ARCH_H}
        zones={archZones}
        nodes={archNodes}
        edges={archEdges}
        flows={archFlows}
        details={details}
      />
      <Notes>
        <ul>
          <li>Start left to right: "Sources on the left, a Python write side, one Postgres in the middle, a TypeScript read side on Cloudflare."</li>
          <li>Name the two boundaries: writes happen on the VM, reads happen at the edge. They meet only in Postgres and R2.</li>
          <li>Then name the three things that make it reliable: raw-first storage, hash-based change detection, and a transactional Postgres queue.</li>
          <li>If asked about scale: about 50 sources polled continuously, thousands of jobs an hour, read traffic absorbed by caches.</li>
        </ul>
      </Notes>
    </Section>
  );
}
