import { useState } from "preact/hooks";

type Status = "pending" | "running" | "done" | "dead";
interface Job {
  id: number;
  kind: string;
  key: string;
  priority: number;
  status: Status;
  attempts: number;
  runAfter: number;
  lockedBy: string | null;
  lockedAt: number | null;
}
interface WorkerState {
  job: number | null;
  attempt: number | null;
  alive: boolean;
}
type W = "A" | "B";

const LEASE = 30;
const MAX = 6;
const SEED: Omit<Job, "status" | "attempts" | "runAfter" | "lockedBy" | "lockedAt">[] = [
  { id: 101, kind: "match_event", key: "event:881", priority: 5 },
  { id: 102, kind: "fetch_text", key: "version:5512", priority: 5 },
  { id: 103, kind: "fetch_text", key: "version:204", priority: 7 },
];

const SQL = {
  claim: `-- expire_leases() runs first, then:
with pick as (
  select id from ingest.jobs
  where kind = any($kinds) and status = 'pending' and run_after <= now()
  order by priority, run_after, id
  for update skip locked limit 1
)
update ingest.jobs j set status = 'running', locked_by = $me,
  locked_at = now(), attempts = attempts + 1
from pick where j.id = pick.id returning j.*;`,
  complete: `update ingest.jobs set status = 'done', finished_at = now()
where id = $id and status = 'running' and attempts = $my_attempt;  -- fencing`,
  fail: `update ingest.jobs set status = 'pending', locked_by = null,
  run_after = now() + make_interval(mins => 2 ^ (attempts - 1)), last_error = $err
where id = $id and status = 'running' and attempts = $my_attempt;`,
  expire: `update ingest.jobs set status = case when attempts >= max_attempts
  then 'dead' else 'pending' end, locked_by = null
where status = 'running' and locked_at < now() - interval '30 minutes';`,
  enqueue: `insert into ingest.jobs (kind, dedupe_key, payload, priority)
values ($kind, $key, $payload, $priority)
on conflict (kind, dedupe_key) where status in ('pending', 'running') do nothing;`,
};

export function QueueSim() {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [clock, setClock] = useState(0);
  const [workers, setWorkers] = useState<Record<W, WorkerState>>({
    A: { job: null, attempt: null, alive: true },
    B: { job: null, attempt: null, alive: true },
  });
  const [sql, setSql] = useState("-- press Enqueue to start");
  const [log, setLog] = useState<{ t: string; c?: string }[]>([]);
  const say = (t: string, c?: string) => setLog((l) => [{ t, c }, ...l].slice(0, 14));

  const expire = (list: Job[], now: number): Job[] =>
    list.map((j) => {
      if (j.status !== "running" || j.lockedAt === null || now - j.lockedAt < LEASE) return j;
      const dead = j.attempts >= MAX;
      say(`expire_leases: #${j.id} lease is over ${LEASE} min old → ${dead ? "dead" : "pending"}`, "bad");
      return { ...j, status: dead ? "dead" : "pending", lockedBy: null, lockedAt: null };
    });

  const enqueue = () => {
    if (jobs.length) return say("Jobs already enqueued. Reset to start over.");
    setJobs(SEED.map((s) => ({ ...s, status: "pending", attempts: 0, runAfter: 0, lockedBy: null, lockedAt: null })));
    setSql(SQL.enqueue);
    say("Normalizer enqueued 3 jobs in the same transaction as the bill change", "ok");
  };
  const duplicate = () => {
    setSql(SQL.enqueue);
    const open = jobs.find((j) => j.key === "event:881" && (j.status === "pending" || j.status === "running"));
    if (open) return say(`Duplicate match_event for event:881 skipped: unique index jobs_open_dedupe allows one open job per key (#${open.id} is ${open.status})`, "ok");
    const id = Math.max(100, ...jobs.map((j) => j.id)) + 1;
    setJobs([...jobs, { id, kind: "match_event", key: "event:881", priority: 5, status: "pending", attempts: 0, runAfter: clock, lockedBy: null, lockedAt: null }]);
    say(`No open job for event:881, so the new one is inserted as #${id}`, "ok");
  };

  const claim = (w: W) => {
    const me = workers[w];
    if (!me.alive) return say(`Worker ${w} is down.`, "bad");
    if (me.job !== null) return say(`Worker ${w} already holds #${me.job}.`);
    setSql(SQL.claim);
    const list = expire(jobs, clock);
    const skipped = list.filter((j) => j.status === "running").map((j) => `#${j.id}`);
    const pick = list
      .filter((j) => j.status === "pending" && j.runAfter <= clock)
      .sort((a, b) => a.priority - b.priority || a.runAfter - b.runAfter || a.id - b.id)[0];
    if (!pick) {
      setJobs(list);
      const waiting = list.filter((j) => j.status === "pending");
      return say(waiting.length ? `Worker ${w}: nothing due yet (backoff: next run_after at minute ${Math.min(...waiting.map((j) => j.runAfter))})` : `Worker ${w}: queue is empty`);
    }
    const attempts = pick.attempts + 1;
    setJobs(list.map((j) => (j.id === pick.id ? { ...j, status: "running", attempts, lockedBy: w, lockedAt: clock } : j)));
    setWorkers({ ...workers, [w]: { job: pick.id, attempt: attempts, alive: true } });
    say(`Worker ${w} claimed #${pick.id} (${pick.kind}, priority ${pick.priority}), attempt ${attempts}${skipped.length ? `; SKIP LOCKED passed over ${skipped.join(", ")}` : ""}`, "ok");
  };

  const finish = (w: W, ok: boolean, wake = false) => {
    const me = workers[w];
    if (!me.alive && !wake) return say(`Worker ${w} is down.`, "bad");
    if (me.job === null || me.attempt === null) return say(`Worker ${w} holds no job.`);
    setSql(ok ? SQL.complete : SQL.fail);
    const j = jobs.find((x) => x.id === me.job)!;
    const nextWorkers = { ...workers, [w]: { job: null, attempt: null, alive: true } };
    setWorkers(nextWorkers);
    if (j.status !== "running" || j.attempts !== me.attempt) {
      return say(`Worker ${w}: 0 rows updated. Fenced: #${j.id} is now on attempt ${j.attempts} (${j.status}${j.lockedBy ? ` by ${j.lockedBy}` : ""}), not ${w}'s attempt ${me.attempt}.`, "bad");
    }
    if (ok) {
      setJobs(jobs.map((x) => (x.id === j.id ? { ...x, status: "done", lockedBy: null } : x)));
      return say(`Worker ${w} completed #${j.id}`, "ok");
    }
    if (j.attempts >= MAX) {
      setJobs(jobs.map((x) => (x.id === j.id ? { ...x, status: "dead", lockedBy: null } : x)));
      return say(`#${j.id} failed attempt ${j.attempts} of ${MAX} → dead`, "bad");
    }
    const wait = 2 ** (j.attempts - 1);
    setJobs(jobs.map((x) => (x.id === j.id ? { ...x, status: "pending", lockedBy: null, lockedAt: null, runAfter: clock + wait } : x)));
    say(`#${j.id} failed → pending again, run_after = now + ${wait} min (backoff 1, 2, 4, 8, 16)`, "bad");
  };

  const crash = (w: W) => {
    if (workers[w].job === null) return say(`Worker ${w} holds no job; crash it after a claim to see lease expiry.`);
    setWorkers({ ...workers, [w]: { ...workers[w], alive: false } });
    say(`Worker ${w} froze while holding #${workers[w].job}. The row stays running until its lease expires.`, "bad");
  };
  const advance = (m: number) => {
    const now = clock + m;
    setClock(now);
    setSql(SQL.expire);
    say(`Clock +${m} min → minute ${now}`);
  };
  const reset = () => {
    setJobs([]);
    setClock(0);
    setWorkers({ A: { job: null, attempt: null, alive: true }, B: { job: null, attempt: null, alive: true } });
    setSql("-- press Enqueue to start");
    setLog([]);
  };

  const wbtns = (w: W) => (
    <>
      <b class="small">Worker {w}{workers[w].alive ? "" : " (down)"}:</b>
      <button onClick={() => claim(w)}>claim</button>
      <button onClick={() => finish(w, true)}>complete</button>
      <button onClick={() => finish(w, false)}>fail</button>
      {w === "A" && (
        <>
          <button onClick={() => crash("A")}>crash</button>
          <button onClick={() => finish("A", true, true)}>wake up and complete</button>
        </>
      )}
    </>
  );

  return (
    <div class="demo">
      <div class="ctrl">
        <button class="primary" onClick={enqueue}>Enqueue 3 jobs</button>
        <button onClick={duplicate}>Enqueue a duplicate</button>
        <span class="sep" />
        <button onClick={() => advance(5)}>Clock +5 min</button>
        <button onClick={() => advance(31)}>Clock +31 min</button>
        <button onClick={reset}>Reset</button>
        <span class="count">minute {clock}</span>
      </div>
      <div class="ctrl">{wbtns("A")}</div>
      <div class="ctrl">{wbtns("B")}</div>
      <div class="two" style={{ gridTemplateColumns: "3fr 2fr" }}>
        <div>
          <table>
            <thead>
              <tr>
                <th>id</th>
                <th>kind</th>
                <th class="r">priority</th>
                <th>status</th>
                <th class="r">attempts</th>
                <th>locked_by</th>
                <th class="r">run_after</th>
              </tr>
            </thead>
            <tbody>
              {jobs.length ? (
                jobs.map((j) => (
                  <tr key={j.id}>
                    <td>#{j.id}</td>
                    <td><code>{j.kind}</code></td>
                    <td class="r">{j.priority}</td>
                    <td><span class={`badge ${j.status}`}>{j.status}</span></td>
                    <td class="r">{j.attempts}</td>
                    <td>{j.lockedBy ?? ""}</td>
                    <td class="r">{j.runAfter}</td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={7} class="muted">ingest.jobs is empty</td>
                </tr>
              )}
            </tbody>
          </table>
          <ul class="log" aria-live="polite">
            {log.map((l, i) => (
              <li key={i} class={l.c}>{l.t}</li>
            ))}
          </ul>
        </div>
        <div>
          <b class="small">Last SQL (simplified)</b>
          <pre><code>{sql}</code></pre>
          <p class="small muted">
            Try: enqueue; A claims #101; B claims (SKIP LOCKED passes over A's row) and completes; crash A; clock +31; B claims again and gets #101 back from the expired lease; then "wake up and complete" on A is fenced.
          </p>
        </div>
      </div>
    </div>
  );
}
