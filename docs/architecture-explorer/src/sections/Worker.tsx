import { useState } from "preact/hooks";
import { Notes, Section } from "../components/Section";

function HourTimeline() {
  const x = (m: number) => 150 + m * 13.5;
  const crash = 23;
  const minutes = Array.from({ length: 60 }, (_, i) => i);
  return (
    <svg class="graph" viewBox="0 0 990 190" role="img" aria-label="One hour of a poller under cron and flock">
      <text x={10} y={44} class="mtext">cron start</text>
      <text x={10} y={64} class="mtext muted">(every minute)</text>
      {minutes.map((m) => (
        <line key={m} x1={x(m)} x2={x(m)} y1={34} y2={52} stroke={m === 0 || m === crash + 1 ? "#d97706" : "#94a3b8"} stroke-width={m === 0 || m === crash + 1 ? 3 : 1.2} />
      ))}
      <text x={10} y={112} class="mtext">poller process</text>
      <rect x={x(0)} y={96} width={x(crash) - x(0)} height={22} rx={5} fill="#0f766e" />
      <text x={x(crash)} y={112} text-anchor="middle" font-size="18" font-weight="700" fill="#b45309">×</text>
      <rect x={x(crash + 1)} y={96} width={x(60) - x(crash + 1)} height={22} rx={5} fill="#0f766e" />
      <text x={x(4)} y={111} fill="#fff" font-size="12">holds /tmp/wa.lock · polls every few seconds</text>
      <text x={x(crash + 5)} y={111} fill="#fff" font-size="12">replacement poller (holds the lock)</text>
      <text x={10} y={160} class="mtext">other starts</text>
      {minutes.map((m) =>
        m === 0 || m === crash + 1 ? null : <circle key={m} cx={x(m)} cy={155} r={3} fill="#cbd5e1" />,
      )}
      <text x={x(crash) - 8} y={142} text-anchor="end" font-size="11.5" fill="#b45309">crash at :23</text>
      <text x={x(crash + 1) + 8} y={142} font-size="11.5" fill="#92400e">:24 finds the lock free → starts a new poller</text>
      <text x={x(30)} y={182} text-anchor="middle" font-size="11.5" fill="#5a6573">grey dots: flock -n finds the lock held, so that start exits at once</text>
      {[0, 15, 30, 45, 60].map((m) => (
        <text key={m} x={x(m)} y={26} text-anchor="middle" font-size="11" fill="#5a6573">:{String(m).padStart(2, "0")}</text>
      ))}
    </svg>
  );
}

const CATCH = ["backfill tx", "openstates ny", "lobbying co", "statutes rcw", "ml dashboards", "maintenance"];
const LIVE = ["text.worker", "alerts match", "congress votes", "report worker", "text.fleet", "health", "similarity", "search index", "fiscal tx", "text requests"];

function SlotSimulator() {
  const [live, setLive] = useState<(string | null)[]>(Array(20).fill(null));
  const [catchUp, setCatchUp] = useState<(string | null)[]>(Array(2).fill(null));
  const [log, setLog] = useState<{ t: string; c?: string }[]>([]);
  const [n, setN] = useState(0);
  const say = (t: string, c?: string) => setLog((l) => [{ t, c }, ...l].slice(0, 12));

  const start = (lane: "live" | "catch-up") => {
    const arr = lane === "live" ? live : catchUp;
    const names = lane === "live" ? LIVE : CATCH;
    const name = names[n % names.length]!;
    setN(n + 1);
    const i = arr.indexOf(null);
    if (i < 0) {
      say(`${name}: no free ${lane} slot after waiting → exit 75 ("not now"). cron starts it again next time.`, "bad");
      return;
    }
    const next = arr.slice();
    next[i] = name;
    (lane === "live" ? setLive : setCatchUp)(next);
    say(`${name}: took ${lane} slot ${i + 1} of ${arr.length} (flock on a slot file)`, "ok");
  };
  const finish = () => {
    const busy = [...live.map((v, i) => ["live", i, v] as const), ...catchUp.map((v, i) => ["catch-up", i, v] as const)].filter((x) => x[2]);
    if (!busy.length) return say("Nothing is running.");
    const [lane, i, name] = busy[Math.floor(Math.random() * busy.length)]!;
    const arr = (lane === "live" ? live : catchUp).slice();
    arr[i] = null;
    (lane === "live" ? setLive : setCatchUp)(arr);
    say(`${name} exited → the kernel released its flock, slot ${i + 1} is free at once`, "ok");
  };

  const Slots = ({ arr, color }: { arr: (string | null)[]; color: string }) => (
    <div class="slots">
      {arr.map((v, i) => (
        <div key={i} class={`slot${v ? " busy" : ""}`} style={{ "--c": color }} title={v ?? "free"} />
      ))}
    </div>
  );

  return (
    <div class="demo">
      <div class="ctrl">
        <button onClick={() => start("catch-up")}>Start a catch-up job</button>
        <button onClick={() => start("live")}>Start a live job</button>
        <button onClick={() => say("wa_wslws.live is idle between polls: matches KC_FREE_RE, runs with no slot and holds no database connection.", "ok")}>
          Idle hour-long poller
        </button>
        <button onClick={finish}>A job exits</button>
        <button
          onClick={() => {
            setLive(Array(20).fill(null));
            setCatchUp(Array(2).fill(null));
            setLog([]);
          }}
        >
          Reset
        </button>
      </div>
      <div class="two">
        <div>
          <b>Catch-up lane</b> <span class="muted small">2 slots · backfills, Open States, lobbying, statutes, ML, maintenance</span>
          <Slots arr={catchUp} color="#b45309" />
          <b>Live lane</b> <span class="muted small">20 slots · everything else</span>
          <Slots arr={live} color="#0f766e" />
        </div>
        <ul class="log" aria-live="polite">
          {log.length ? log.map((l, i) => <li key={i} class={l.c}>{l.t}</li>) : <li>Start a few catch-up jobs to see the third one turned away.</li>}
        </ul>
      </div>
    </div>
  );
}

export function Worker() {
  return (
    <Section
      id="worker"
      n={4}
      title="The worker server"
      lead="One Azure VM with no daemon and no orchestrator. Every process is started by cron, kept to one copy by flock, admitted by a slot, and run with the same wrapper."
    >
      <h3>Anatomy of one job start</h3>
      <div class="pipeline">
        <div class="st"><b>1. cron</b>A crontab line fires, for example every minute.</div>
        <div class="st"><b>2. flock -n</b>One copy per job: if its lock is held, exit at once.</div>
        <div class="st"><b>3. slot.sh</b>Take a database slot in the job's lane, or exit 75.</div>
        <div class="st"><b>4. run.sh</b>Load /etc/kestrel/worker.env, set shared pacing and the transaction pooler, wait for the boot update.</div>
        <div class="st"><b>5. python -m</b><code>kestrel_ingest.&lt;module&gt;</code> runs through uv.</div>
      </div>
      <h3>One hour of a poller</h3>
      <HourTimeline />
      <h3>How many processes?</h3>
      <div class="cards">
        <div class="card"><h4>~50–60 at steady state</h4><p>Mostly hour-long pollers, one per fast source, plus the alert roles, report worker, text fleet, and Congress pollers.</p></div>
        <div class="card"><h4>Bursts on top</h4><p>The hourly Open States pass (2 states at once), text every 5 min, similarity every 10 min, ML hourly, nightly lobbying, fiscal, statutes, backups.</p></div>
        <div class="card"><h4>Deploy = git pull</h4><p><code>update.sh</code> runs every 10 minutes and at boot. Jobs wait for the boot update, so stale code never runs. A second host can take over; <code>worker.disabled</code> turns a host off.</p></div>
      </div>
      <h3>Lanes and slots: try it</h3>
      <SlotSimulator />
      <Notes>
        <ul>
          <li>"Cron plus flock is a poor man's supervisor: a crashed poller is back within a minute, and one source's crash never touches another."</li>
          <li>"The slot lanes are admission control. Backfills get 2 slots, so a big catch-up can never starve live updates or exhaust Postgres connections."</li>
          <li>Why a file lock for a slot: the kernel releases it when the process dies, so there is no leaked lease to clean up.</li>
          <li>Trade-off to admit: no global view of the fleet. ingest.runs, the health check, coverage, and stale_runs fill that gap.</li>
        </ul>
      </Notes>
    </Section>
  );
}
