import { useState } from "preact/hooks";
import { Graph, type GEdge, type GNode } from "../components/Graph";
import { Notes, Section, StackedBars } from "../components/Section";

const groups: [string, number, string][] = [
  ["Fast adapters (bills, votes, hearings)", 59, "mostly every minute, as 1-hour pollers"],
  ["State lobbying", 19, "daily or weekly, one shared lock"],
  ["Text pipeline", 10, "every 1 to 10 minutes"],
  ["Operations", 10, "health, coverage, backup, warm, update"],
  ["Rules and statutes", 7, "daily or weekly"],
  ["Fiscal notes", 6, "daily"],
  ["People, committees, districts", 6, "daily or weekly"],
  ["Alerts", 3, "every minute, 55-second loops"],
  ["ML rollups", 2, "hourly"],
  ["Reports", 1, "every minute, ~1-hour loop"],
  ["Open States (all states)", 1, "hourly; loops over ~47 states"],
];

const tierNodes: GNode[] = [
  { id: "fast", x: 20, y: 25, w: 230, h: 58, label: "Fast adapter, e.g. wa_wslws\nown cron line · primary source", g: "vm" },
  { id: "os", x: 20, y: 140, w: 230, h: 58, label: "Open States\none hourly line · ~47 states", g: "vm" },
  { id: "prec", x: 360, y: 82, w: 200, h: 58, label: "precedence.py\nprimary wins", g: "vm" },
  { id: "norm", x: 640, y: 82, w: 180, h: 58, label: "Normalizer\ndedupe by action_hash", g: "vm" },
  { id: "core", x: 860, y: 66, w: 130, h: 90, label: "core.bills\n+ children", g: "store", shape: "db" },
];
const tierEdges: GEdge[] = [
  { id: "fast>prec", label: "full snapshot" },
  { id: "os>prec", label: "fills empty fields only" },
  { id: "prec>norm", label: "merged" },
  { id: "norm>core" },
];

function Pacing() {
  const [inSession, setInSession] = useState(false);
  return (
    <div class="demo">
      <div class="seg">
        <button class={inSession ? "on" : ""} onClick={() => setInSession(true)}>
          In session
        </button>
        <button class={!inSession ? "on" : ""} onClick={() => setInSession(false)}>
          Out of session
        </button>
      </div>
      <div class="minutes">
        {Array.from({ length: 15 }, (_, m) => {
          const run = inSession || m % 5 === 0;
          return (
            <div key={m} class={run ? "run" : ""}>
              :{String(m).padStart(2, "0")}
              <br />
              {run ? "runs" : "not due"}
            </div>
          );
        })}
      </div>
      <p class="small muted">
        Each fast adapter checks <code>in_session</code> against dated <code>core.sessions</code> rows in its own time zone. Out of session it
        runs at its <code>idle_every</code> pace (usually 5 minutes); other starts print "not due" and write nothing.
      </p>
    </div>
  );
}

export function Scheduling() {
  return (
    <Section
      id="sched"
      n={5}
      title="Scheduling: 145 cron entries"
      lead="Yes, each state has its own scheduled job, in two tiers: Kestrel's own fast adapter where one exists, and Open States for every state, run from one hourly line."
    >
      <h3>What the crontab schedules (approximate groups)</h3>
      <StackedBars
        unit="entries"
        rows={groups.map(([label, v, note]) => ({ label, note, segs: [{ value: v, color: "#0f766e", label: "entries" }] }))}
      />
      <p class="small muted">Groups add up to about 124; the rest are one-off loaders, insights, and maintenance lines.</p>
      <h3>Two tiers of sources per state</h3>
      <Graph title="Source precedence" w={1010} h={220} nodes={tierNodes} edges={tierEdges} labels />
      <ul class="small">
        <li>
          Open States runs per state from <code>scheduled-all.sh</code>, at most 2 at once; each state keeps its own lock, pace (6 hours in
          session, daily out), and log.
        </li>
        <li>Not scheduled through Open States: wa (robots.txt; the fast adapter is live), dc (robots.txt), ca (needs MySQL).</li>
        <li>When both tiers cover a state, the secondary only fills empty fields and adds actions and roll calls the primary lacks.</li>
      </ul>
      <h3>Session-aware pacing</h3>
      <Pacing />
      <h3>Politeness</h3>
      <div class="cards">
        <div class="card"><h4>1 request/second per host</h4><p>Shared across every process and both machines: each request reserves its slot in ingest.host_pacing with one SQL statement.</p></div>
        <div class="card"><h4>robots.txt</h4><p>Obeyed per RFC 9309, with documented exceptions.</p></div>
        <div class="card"><h4>Identifying User-Agent</h4><p><code>Kestrel/&lt;version&gt; (+https://&lt;domain&gt;/bot; &lt;email&gt;)</code></p></div>
        <div class="card"><h4>Conditional GET</h4><p>ETag and Last-Modified turn an unchanged poll into a cheap 304.</p></div>
      </div>
      <Notes>
        <ul>
          <li>"The schedule is just a crontab in the repo: reviewable in a pull request, deployed by git pull."</li>
          <li>"Most lines start every minute but are idempotent: flock and in-session pacing decide whether anything happens."</li>
          <li>Improvement to offer: generate the crontab from the fast-adapter registry so a new source cannot be forgotten.</li>
        </ul>
      </Notes>
    </Section>
  );
}
