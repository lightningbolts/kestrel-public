import { Graph, type GEdge, type GNode } from "../components/Graph";
import { QueueSim } from "../components/QueueSim";
import { Notes, Section } from "../components/Section";

const smNodes: GNode[] = [
  { id: "enq", x: 10, y: 95, w: 110, h: 44, label: "enqueue", g: "ext", shape: "pill" },
  { id: "pending", x: 300, y: 95, w: 130, h: 44, label: "pending", g: "cf", shape: "pill" },
  { id: "running", x: 560, y: 95, w: 130, h: 44, label: "running", g: "vm", shape: "pill" },
  { id: "done", x: 840, y: 30, w: 130, h: 44, label: "done", g: "store", shape: "pill" },
  { id: "dead", x: 840, y: 160, w: 130, h: 44, label: "dead", g: "ppl", shape: "pill" },
];
const smEdges: GEdge[] = [
  { id: "enq>pending", label: "dedupe: one open per key" },
  { id: "pending>running", label: "claim · SKIP LOCKED", fo: -10, to: -10, ly: -8 },
  { id: "running>pending", label: "fail → backoff · lease expired", fs: "b", ts: "b", lx: 0, ly: 22 },
  { id: "running>done", label: "complete (fenced)" },
  { id: "running>dead", label: "6th failure · permanent error" },
];

const kinds: [string, string, string][] = [
  ["match_event", "Normalizer, per event", "alerts --only match"],
  ["purge_cache", "Normalizer", "alerts --only purge"],
  ["fetch_text", "Normalizer (new version URL); backfill at priority 6–8", "text.fleet, text.worker, second host"],
  ["diff_versions, summarize, policy_direction, parse_enactment", "After text is fetched", "text.worker"],
  ["related_bills, prior_session", "After text and summary", "text.related_runner"],
  ["index_text", "Schema triggers on text change", "text.search_index"],
  ["compare_bills, text_request", "Web app (reader request, daily limit)", "text.worker, text.requests"],
  ["render_report", "Web app, reports.schedule", "kestrel_ingest.reports"],
];

export function Queue() {
  return (
    <Section
      id="queue"
      n={7}
      title="The job queue: Postgres, not Kafka"
      lead="ingest.jobs is a plain table. Many workers claim from it at once with FOR UPDATE SKIP LOCKED; leases recover from crashes; attempt numbers fence stale workers."
    >
      <Graph title="Job state machine" w={990} h={250} nodes={smNodes} edges={smEdges} labels />
      <h3>Simulate it</h3>
      <QueueSim />
      <div class="two">
        <div>
          <h3>Indexes: partial, covering only what is hot</h3>
          <table>
            <tbody>
              <tr><td><code>jobs_kind_claim (kind, priority, run_after, id) where status = 'pending'</code></td><td class="small">the normal claim</td></tr>
              <tr><td><code>jobs_running_lease (locked_at) where status = 'running'</code></td><td class="small">finding expired leases</td></tr>
              <tr><td><code>jobs_host_claim (host, …) where pending and host is not null</code></td><td class="small">spreading fetches across sites</td></tr>
              <tr><td><code>jobs_open_dedupe unique (kind, dedupe_key) where pending or running</code></td><td class="small">one open job per key</td></tr>
            </tbody>
          </table>
          <h3>Why Postgres as the queue</h3>
          <ul class="small">
            <li><b>Transactional enqueue</b>: the bill change and its match_event job commit together (outbox pattern for free).</li>
            <li><b>One system to run</b>: no Redis, SQS, or Kafka to operate.</li>
            <li><b>Visible</b>: the backlog is a SQL query away.</li>
            <li><b>Enough throughput</b>: thousands of jobs an hour, not millions a second.</li>
          </ul>
        </div>
        <div>
          <h3>Job kinds</h3>
          <table>
            <thead>
              <tr><th>Kind</th><th>Enqueued by</th><th>Consumed by</th></tr>
            </thead>
            <tbody>
              {kinds.map(([k, a, b]) => (
                <tr key={k}>
                  <td><code>{k}</code></td>
                  <td class="small">{a}</td>
                  <td class="small">{b}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p class="small">Priority: live work 5, backlog 6–8, similarity rebuild 9. Lower runs first, so live work always overtakes catch-up.</p>
        </div>
      </div>
      <Notes>
        <ul>
          <li>"SKIP LOCKED lets N workers claim concurrently without blocking each other or taking the same row."</li>
          <li>"A lease, not a heartbeat: if a worker dies, the next claim returns its job after 30 minutes."</li>
          <li>"Fencing by attempt number: a worker that wakes up after its lease expired updates zero rows, so it cannot overwrite the new owner's result."</li>
          <li>At 100 times the volume: archive done rows (there is no retention job today), partition by kind, or move the hottest kinds to a log.</li>
        </ul>
      </Notes>
    </Section>
  );
}
