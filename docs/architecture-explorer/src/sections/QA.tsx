import type { ComponentChildren } from "preact";
import { useRef } from "preact/hooks";
import { Section } from "../components/Section";

const qa: [string, ComponentChildren][] = [
  [
    "Walk me through what happens when a Washington committee passes a bill.",
    <ol>
      <li>The WA poller (hour-long, started by cron) asks GetLegislativeStatusChangesByDateRange since its cursor and sees a new status line.</li>
      <li>It fetches the bill's payloads at 1 request per second, stores each in R2 with an ingest.raw_objects row, and parses a BillSnapshot.</li>
      <li>commit_snapshot computes the content hash. It differs, so the normalizer writes the action, moves the stage to passed_committee, and calls core.record_event.</li>
      <li>In the same transaction it enqueues match_event and purge_cache.</li>
      <li>Within seconds match writes deliveries, send emails them through Resend, and purge revalidates bill:&lt;id&gt;.</li>
    </ol>,
  ],
  ["How do you avoid duplicate alerts?", <p>Three layers: an unchanged hash writes nothing; core.event_keys makes each event unique by bill, type, and dedupe key; app.deliveries is unique on user, event, channel. Backfill runs write no events at all.</p>],
  ["Why not Kafka or SQS?", <p>Thousands of jobs an hour, not millions a second. Postgres gives transactional enqueue with the data change and one system to run. SKIP LOCKED for concurrent consumers, leases for crash recovery, attempt fencing for correctness. At 100 times the volume: partition by kind, archive done rows, or move hot kinds to a log.</p>],
  ["What happens if a worker crashes mid-job?", <p>The job stays running until its 30-minute lease expires. The next claim returns it to pending, or dead after 6 attempts. If the old worker wakes up it cannot complete the job, because updates match on the attempt number.</p>],
  ["How do you handle two sources for the same bill?", <p>Each source keeps its own hash in bill_source_ids, and the registry names a primary per state. The secondary only fills empty fields and adds actions and votes the primary lacks, matched by action_hash. A source never removes rows another source owns.</p>],
  ["How is multi-tenancy secured?", <p>RLS on every app table keyed by app.user_id, set per transaction; a second workspace filter in the one shared helper; no table owned by a login role; tests for pooled-connection leakage, workspace isolation, the client guest boundary, and the auth sweep.</p>],
  ["How do you stay polite to legislature servers?", <p>1 request per second per host, coordinated across processes and machines through ingest.host_pacing; robots.txt obeyed; an identifying User-Agent; conditional GETs; a slower idle pace out of session.</p>],
  ["How does the site stay fast on Workers with their CPU limits?", <p>Heavy work runs on the VM as jobs. Pages read precomputed ml tables with indexed queries under a 5 s statement timeout. An edge HTML cache plus a tag-invalidated data cache, and Hyperdrive pools connections near the database.</p>],
  ["How do you find similar bills across 50 states cheaply?", <p>MinHash signatures on 5-word shingles, banded for LSH. Candidates come from shared bands; the score estimates Jaccard similarity. Top 10 per group precomputed, only changed rows written. No embeddings or network calls needed.</p>],
  ["How is bill identity decided?", <p>Jurisdiction, two-year session, chamber, and base number. Washington prefixes such as ESSB are version labels, so ESSB 5001 and SB 5001 are one bill, while HB 1000 of 2025 and of 2027 are two.</p>],
  ["Why store dates as date and not timestamptz?", <p>A legislative date belongs to the jurisdiction's own day. A Washington action at 11:30 PM Pacific converted to UTC would land on the next day. Only fetch and detection times are timestamptz.</p>],
  ["What would you improve?", <ul><li>Observability: structured logs, metrics, alerting on ingest.runs failures.</li><li>Queue hygiene: retention for done rows; a dead-letter view.</li><li>Generate the crontab from the adapter registry.</li><li>Automate failover off the single VM.</li></ul>],
];

export function QA() {
  const ref = useRef<HTMLDivElement>(null);
  const setAll = (open: boolean) => ref.current?.querySelectorAll("details").forEach((d) => (d.open = open));
  return (
    <Section id="qa" n={11} title="Interview questions" lead="Answer out loud first, then open the card to check.">
      <div class="seg">
        <button onClick={() => setAll(true)}>Expand all</button>
        <button onClick={() => setAll(false)}>Collapse all</button>
      </div>
      <div ref={ref}>
        {qa.map(([q, a]) => (
          <details class="qa" key={q}>
            <summary>{q}</summary>
            <div>{a}</div>
          </details>
        ))}
      </div>
    </Section>
  );
}
