import { Graph, type GEdge, type GNode } from "../components/Graph";
import { Notes, Section } from "../components/Section";
import { SeqPlayer, type Actor, type Step } from "../components/SeqPlayer";

const alertNodes: GNode[] = [
  { id: "ev", x: 15, y: 90, w: 150, h: 56, label: "bill_events\n+ match_event job", g: "store" },
  { id: "match", x: 215, y: 25, w: 150, h: 56, label: "match\nclaims ≤100 jobs", g: "vm" },
  { id: "deliv", x: 415, y: 25, w: 170, h: 56, label: "app.deliveries\nunique · skip repeats", g: "store" },
  { id: "send", x: 635, y: 25, w: 150, h: 56, label: "send\n5 s grouping · retries", g: "vm" },
  { id: "mail", x: 835, y: 25, w: 150, h: 56, label: "Email · Slack\nResend", g: "ppl" },
  { id: "purge", x: 215, y: 160, w: 150, h: 56, label: "purge\nbatch changed ids", g: "vm" },
  { id: "api", x: 415, y: 160, w: 170, h: 56, label: "POST /api/cache/purge\nHMAC-SHA256", g: "cf" },
  { id: "tag", x: 635, y: 160, w: 150, h: 56, label: "revalidateTag\n('bill:<id>')", g: "cf" },
  { id: "reader", x: 835, y: 160, w: 150, h: 56, label: "next reader\ngets fresh data", g: "ppl" },
];
const alertEdges: GEdge[] = [
  { id: "ev>match" },
  { id: "match>deliv" },
  { id: "deliv>send" },
  { id: "send>mail", label: "< 60 s" },
  { id: "ev>purge" },
  { id: "purge>api" },
  { id: "api>tag" },
  { id: "tag>reader" },
];

const textNodes: GNode[] = [
  { id: "v", x: 15, y: 130, w: 150, h: 52, label: "New version URL\nbill_versions", g: "store" },
  { id: "f", x: 215, y: 130, w: 160, h: 52, label: "fetch_text\npaced per host", g: "vm" },
  { id: "r2", x: 225, y: 240, w: 140, h: 70, label: "R2\nraw + text", g: "store", shape: "db" },
  { id: "d", x: 450, y: 10, w: 170, h: 44, label: "diff_versions", g: "vm" },
  { id: "s", x: 450, y: 70, w: 170, h: 44, label: "summarize\nGemini Flash-Lite", g: "vm" },
  { id: "rb", x: 450, y: 130, w: 170, h: 44, label: "related_bills\nMinHash LSH", g: "vm" },
  { id: "ix", x: 450, y: 190, w: 170, h: 44, label: "index_text\ntsvector chunks", g: "vm" },
  { id: "em", x: 450, y: 250, w: 170, h: 44, label: "embed_bill\npgvector", g: "vm" },
  { id: "sd", x: 700, y: 40, w: 170, h: 40, label: "summarize_detail", g: "vm" },
  { id: "pd", x: 700, y: 90, w: 170, h: 40, label: "policy_direction", g: "vm" },
  { id: "ps", x: 700, y: 140, w: 170, h: 40, label: "prior_session links", g: "vm" },
];
const textEdges: GEdge[] = [
  { id: "v>f" },
  { id: "f>r2", label: "bytes" },
  { id: "f>d" },
  { id: "f>s" },
  { id: "f>rb" },
  { id: "f>ix" },
  { id: "f>em" },
  { id: "s>sd" },
  { id: "s>pd" },
  { id: "rb>ps" },
];

const repActors: Actor[] = [
  { id: "user", label: "Member", g: "ppl" },
  { id: "web", label: "Next.js", g: "cf" },
  { id: "pg", label: "Postgres", g: "store" },
  { id: "wk", label: "Report worker\n(VM)", g: "vm" },
  { id: "r2", label: "R2\nkestrel-reports", g: "store" },
];
const repSteps: Step[] = [
  { from: "user", to: "web", msg: "Run client report (PDF)" },
  { from: "web", to: "pg", msg: "insert report_runs + render_report job, one tx", note: <>Atomic: there is never a run row without a job, or a job without a run.</> },
  { from: "web", to: "user", msg: "202: queued", reply: true },
  { from: "wk", to: "pg", msg: "claim job (SKIP LOCKED); run → running" },
  { from: "wk", to: "wk", msg: "build from lists and positions; render", note: <>Heavy CPU work stays on the VM (rule 24); a Worker request must stay well under the CPU limit.</> },
  { from: "wk", to: "r2", msg: "upload the file" },
  { from: "wk", to: "pg", msg: "record object key; run → done" },
  { from: "user", to: "web", msg: "download" },
  { from: "web", to: "r2", msg: "read the object (workspace checked)" },
];

export function Downstream() {
  return (
    <Section
      id="down"
      n={8}
      title="Downstream workers"
      lead="Everything after the normalizer is a consumer of the queue: alerts, bill text and AI, ML rollups, and reports."
    >
      <h3>Alerts: three roles, each restarted every minute and looping 55 seconds</h3>
      <Graph title="Alert flow" w={1000} h={235} nodes={alertNodes} edges={alertEdges} labels />
      <div class="cards">
        <div class="card accent" style={{ "--c": "#0f766e" }}>
          <h4>Layer 1: content hash</h4>
          <p>An unchanged snapshot writes nothing, so no event exists to alert on.</p>
        </div>
        <div class="card accent" style={{ "--c": "#4f46e5" }}>
          <h4>Layer 2: event_keys</h4>
          <p>Each event is unique by bill, type, and dedupe key. A replay inserts nothing.</p>
        </div>
        <div class="card accent" style={{ "--c": "#7c3aed" }}>
          <h4>Layer 3: deliveries</h4>
          <p>Unique on user, event, channel. Three matching rules still give one email.</p>
        </div>
        <div class="card accent" style={{ "--c": "#d97706" }}>
          <h4>Plus: backfill silence</h4>
          <p>Backfill runs write no events, so history never alerts.</p>
        </div>
      </div>
      <h3>Text pipeline</h3>
      <Graph title="Text pipeline" w={890} h={320} nodes={textNodes} edges={textEdges} labels />
      <div class="cards">
        <div class="card"><h4>Summaries</h4><p>Gemini Flash-Lite with Kestrel's key; input capped at 32,000 characters; current sessions only to bound cost.</p></div>
        <div class="card"><h4>Related bills</h4><p>MinHash over 5-word shingles, banded for locality-sensitive hashing. Top 10 in the same state and 10 elsewhere; only changed rows are written.</p></div>
        <div class="card"><h4>Full-text search</h4><p>Chunks of up to 4,000 words with a 40-word overlap, stored as tsvector, so quoted phrases match across chunk cuts.</p></div>
        <div class="card"><h4>ML rollups</h4><p>Hourly precomputation of dashboards, counts, district maps, and member voting statistics. Prediction is deferred.</p></div>
      </div>
      <h3>Reports</h3>
      <SeqPlayer title="Report sequence" actors={repActors} steps={repSteps} w={900} />
      <Notes>
        <ul>
          <li>"Alerts are split into three processes so a slow email provider never delays matching or cache purges."</li>
          <li>"MinHash finds similar bills across 50 states without embeddings or network calls: candidates share an LSH band, and the signature estimates Jaccard similarity."</li>
          <li>"Every heavy thing, PDFs, summaries, aggregates, happens on the VM as a job. The edge only reads."</li>
        </ul>
      </Notes>
    </Section>
  );
}
