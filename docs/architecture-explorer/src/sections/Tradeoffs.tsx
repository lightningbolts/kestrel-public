import { Notes, Section } from "../components/Section";

const rows: [string, string, string][] = [
  ["Store raw payloads first (rule 3)", "A parser bug never needs a new crawl; restage re-parses", "Storage cost in R2, which is cheap and has no egress fees"],
  ["Content hash change detection (rule 4)", "No false alerts (the StatePulse bug); cheap idempotency", "Canonical JSON must be stable; fetch metadata kept out"],
  ["One writer per schema (rule 2)", "Clear ownership; easy reasoning about who changed what", "Cross-schema features need a job hand-off, not a direct write"],
  ["Postgres queue with SKIP LOCKED", "Transactional enqueue; no extra infrastructure", "Less throughput than Kafka, which is plenty here"],
  ["Event dedupe via event_keys", "Idempotent reprocessing; partitioned events", "Two writes per event"],
  ["Backfill writes no events (rule 5)", "Never alert on history", "A source's first run must be marked as a backfill"],
  ["Cron and flock, not an orchestrator", "Simple, self-healing, cheap", "Observability is home-grown (ingest.runs, health)"],
  ["Two lanes of DB slots", "Live updates never wait behind backfills", "Slot counts need tuning"],
  ["Shared per-host pacing in the database", "Polite crawling across processes and machines", "One SQL round trip per request"],
  ["Precomputed ml tables (rule 25)", "Fast pages; predictable database load", "Figures are up to an hour old"],
  ["RLS plus app filter, set_config per transaction", "Safe multi-tenancy on pooled connections", "Every query runs in a transaction"],
  ["Edge cache keyed by deploy", "No stale HTML after a deploy", "The cache is cold after each deploy"],
  ["GPL isolation via SQL only", "Kestrel code stays non-GPL", "Open States data reaches Kestrel only through the os schema"],
  ["Free data only (rule 1)", "No vendor lock-in; no data bill", "Many adapters to maintain, one per legislature"],
];

export function Tradeoffs() {
  return (
    <Section id="tradeoffs" n={10} title="Design choices and trade-offs" lead="Every choice solved a concrete problem and cost something. Name both.">
      <table>
        <thead>
          <tr><th>Choice</th><th>Problem it solves</th><th>Trade-off</th></tr>
        </thead>
        <tbody>
          {rows.map(([a, b, c]) => (
            <tr key={a}><td><b>{a}</b></td><td class="small">{b}</td><td class="small">{c}</td></tr>
          ))}
        </tbody>
      </table>
      <Notes>
        <p>Pattern for any "why X?" question: the problem, the choice, what it costs, and when you would change it. For example, "Postgres queue: atomic with the data change and one less system; I would move hot kinds to a log at 100 times the volume."</p>
      </Notes>
    </Section>
  );
}
