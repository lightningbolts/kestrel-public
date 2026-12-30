import { Notes, Section } from "../components/Section";
import { SeqPlayer, type Actor, type Step } from "../components/SeqPlayer";

const actors: Actor[] = [
  { id: "src", label: "WA Legislature\nweb service", g: "src" },
  { id: "poll", label: "wa_wslws.live\npoller", g: "vm" },
  { id: "r2", label: "R2", g: "store" },
  { id: "norm", label: "Normalizer\ncommit.py", g: "vm" },
  { id: "pg", label: "Postgres\ncore · ingest · app", g: "store" },
  { id: "alerts", label: "Alert workers\nmatch · send · purge", g: "vm" },
  { id: "web", label: "Next.js\non Workers", g: "cf" },
  { id: "user", label: "Lobbyist", g: "ppl" },
];

const steps: Step[] = [
  { from: "poll", to: "poll", msg: "cron keeps one hour-long poller alive", note: <>A cron line runs every minute with <code>flock -n</code>. If the poller is alive the new start exits at once; if it crashed, this start replaces it.</> },
  { from: "poll", to: "src", msg: "status changes since my cursor?", note: <>A cheap change list: <code>GetLegislativeStatusChangesByDateRange</code> from the cursor in <code>ingest.cursors</code>. Conditional GET makes an unchanged poll a 304.</> },
  { from: "src", to: "poll", msg: "HB 1000 changed", reply: true },
  { from: "poll", to: "src", msg: "fetch the bill's payloads (1 req/s)", note: <>The per-host pace is shared across every process and both machines through one SQL statement on <code>ingest.host_pacing</code>.</> },
  { from: "poll", to: "r2", msg: "store raw bytes first", note: <>Rule 3: every payload goes to R2 with an <code>ingest.raw_objects</code> row (URL, fetch time, SHA-256) before any parsing. A parser bug is fixed by re-parsing, never by re-crawling.</> },
  { from: "poll", to: "poll", msg: "parse into a BillSnapshot (pure)" },
  { from: "poll", to: "norm", msg: "commit_snapshot, own transaction", note: <>One bill per transaction: if this bill fails, it rolls back and the run continues as <code>partial</code>. The cursor is saved only when the run had no errors.</> },
  { from: "norm", to: "pg", msg: "hash differs: upsert action, stage → passed_committee", note: <>SHA-256 of the canonical snapshot JSON is compared with <code>core.bill_source_ids.content_hash</code>. Equal means roll back and write nothing (rule 4).</> },
  { from: "norm", to: "pg", msg: "core.record_event('stage.changed')", note: <>Writes the dedupe key into <code>core.event_keys</code> first with <code>on conflict do nothing</code>; only a new key inserts into the partitioned <code>core.bill_events</code>.</> },
  { from: "norm", to: "pg", msg: "enqueue match_event + purge_cache, COMMIT", note: <>Same transaction as the data change: the transactional-outbox pattern for free. An event never exists without its alert job.</> },
  { from: "alerts", to: "pg", msg: "match: claim jobs, insert deliveries", note: <>Claim with <code>FOR UPDATE SKIP LOCKED</code>. Deliveries are unique on (user, event, channel), so three matching rules give one email.</> },
  { from: "alerts", to: "user", msg: "send: email via Resend, under 60 s", note: <>Groups deliveries for the same user, rule, and bill over 5 seconds. Retries at 1, 2, 4, 8, 16 minutes.</> },
  { from: "alerts", to: "web", msg: "purge: signed POST /api/cache/purge", note: <>HMAC-SHA256 with a 5-minute clock skew window. The web app calls <code>revalidateTag('bill:&lt;id&gt;')</code>.</> },
  { from: "user", to: "web", msg: "opens the bill page" },
  { from: "web", to: "pg", msg: "BEGIN; set_config('app.user_id', id, true); read", note: <>Through Hyperdrive. Transaction-local, so a pooled connection never carries this user into the next request.</> },
  { from: "web", to: "user", msg: "fresh page with the client's position and notes", reply: true },
];

export function EndToEnd() {
  return (
    <Section
      id="e2e"
      n={2}
      title="End-to-end: a committee passes a bill"
      lead="The one story that touches every component: Washington's House Education committee passes HB 1000, and a lobbyist gets an email and a fresh page within a minute."
    >
      <SeqPlayer title="Committee vote to alert sequence" actors={actors} steps={steps} />
      <Notes>
        <ol>
          <li>Tell this story when asked "walk me through the system". It hits polling, raw storage, change detection, events, the queue, alerts, caching, and multi-tenancy.</li>
          <li>Stress steps 8 to 10: they happen in one database transaction, which is why alerts are exactly-once from the user's point of view.</li>
          <li>Latency budget: poll interval (seconds in session) + fetch at 1 req/s + match and send within a minute.</li>
        </ol>
      </Notes>
    </Section>
  );
}
