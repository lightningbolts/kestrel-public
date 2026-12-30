import { useState } from "preact/hooks";
import { canonicalJson, sha256 } from "../lib/sha256";

interface Action {
  date: string;
  chamber: string;
  description: string;
}
interface Snapshot {
  jurisdiction: string;
  session: string;
  chamber: string;
  number: number;
  title: string;
  stage: string;
  actions: Action[];
  votes: { motion: string; aye: number; nay: number }[];
}

const BASE: Snapshot = {
  jurisdiction: "wa",
  session: "2025-2026",
  chamber: "lower",
  number: 1000,
  title: "Concerning school meals",
  stage: "in_committee",
  actions: [{ date: "2025-01-13", chamber: "lower", description: "First reading, referred to Education." }],
  votes: [],
};

const clone = (s: Snapshot): Snapshot => JSON.parse(JSON.stringify(s)) as Snapshot;
const hashOf = (s: Snapshot) => sha256(canonicalJson(s));
const actionHash = (a: Action) => sha256(`${a.date}|${a.chamber}|${a.description.toLowerCase().replace(/\s+/g, " ").trim()}`);
const short = (h: string) => `${h.slice(0, 16)}…`;

interface Result {
  kind: "same" | "changed";
  text: string;
  events: { type: string; key: string; written: boolean }[];
}

export function HashDemo() {
  const [stored, setStored] = useState<Snapshot>(clone(BASE));
  const [incoming, setIncoming] = useState<Snapshot>(clone(BASE));
  const [fetchedAt, setFetchedAt] = useState("2025-01-13T16:02:11Z");
  const [keys, setKeys] = useState<string[]>([]);
  const [backfill, setBackfill] = useState(false);
  const [result, setResult] = useState<Result | null>(null);

  const commit = (next: Snapshot) => {
    setIncoming(next);
    setFetchedAt(new Date().toISOString().replace(/\.\d+Z$/, "Z"));
    if (hashOf(next) === hashOf(stored)) {
      setResult({ kind: "same", text: "Hash unchanged → transaction rolled back. Nothing is written except the run log (rule 4), so changed_at does not move and no alert can fire.", events: [] });
      return;
    }
    const candidates: { type: string; key: string }[] = [];
    if (next.stage !== stored.stage) candidates.push({ type: `stage.changed (${stored.stage} → ${next.stage})`, key: `stage:${next.stage}` });
    next.votes.slice(stored.votes.length).forEach((v) => candidates.push({ type: `vote.recorded (${v.motion}: ${v.aye} aye, ${v.nay} nay)`, key: `vote:${v.motion}` }));
    const have = new Set(keys);
    const events = candidates.map((c) => ({ ...c, written: !backfill && !have.has(c.key) }));
    if (!backfill) setKeys([...have, ...candidates.map((c) => c.key)]);
    setStored(clone(next));
    setResult({
      kind: "changed",
      text: backfill
        ? "Hash changed, but this is a backfill run: rows are upserted and no events are written (rule 5), so history never alerts."
        : "Hash changed → upsert the bill and its children, set changed_at, then record events and enqueue jobs in the same transaction.",
      events,
    });
  };

  const committeePasses = () => {
    const s = clone(stored);
    if (s.stage === "in_committee") {
      s.actions.push({ date: "2025-02-03", chamber: "lower", description: "EDU - Majority; do pass." });
      s.stage = "passed_committee";
    }
    commit(s);
  };
  const housePasses = () => {
    const s = clone(stored);
    if (!s.votes.length) {
      if (s.stage === "in_committee") s.actions.push({ date: "2025-02-03", chamber: "lower", description: "EDU - Majority; do pass." });
      s.actions.push({ date: "2025-03-04", chamber: "lower", description: "Third reading, passed; yeas, 60; nays, 37." });
      s.votes.push({ motion: "Final passage", aye: 60, nay: 37 });
      s.stage = "passed_origin";
    }
    commit(s);
  };
  const replayEventKey = () => {
    const last = keys[keys.length - 1];
    if (!last) {
      setResult({ kind: "same", text: "No event recorded yet. Pass the bill in committee first.", events: [] });
      return;
    }
    setResult({
      kind: "same",
      text: "Same event reprocessed (for example after a restage): core.record_event inserts into event_keys with ON CONFLICT DO NOTHING, gets no id back, and returns before touching bill_events.",
      events: [{ type: "repeat of the last event", key: last, written: false }],
    });
  };
  const reset = () => {
    setStored(clone(BASE));
    setIncoming(clone(BASE));
    setKeys([]);
    setResult(null);
  };

  const last = incoming.actions[incoming.actions.length - 1]!;
  return (
    <div class="demo">
      <div class="ctrl">
        <button onClick={() => commit(clone(stored))}>Re-fetch: nothing changed</button>
        <button onClick={committeePasses}>Committee passes it</button>
        <button onClick={housePasses}>House passes it (roll call)</button>
        <button onClick={replayEventKey}>Reprocess the same event</button>
        <span class="sep" />
        <label class="small">
          <input type="checkbox" checked={backfill} onChange={(e) => setBackfill(e.currentTarget.checked)} /> Backfill run
        </label>
        <button onClick={reset}>Reset</button>
      </div>
      <div class="two">
        <div>
          <b>Incoming snapshot</b> <span class="small muted">canonical JSON: keys sorted at every level</span>
          <pre>
            <code>{JSON.stringify(JSON.parse(canonicalJson(incoming)), null, 2)}</code>
          </pre>
          <div class="small muted">
            Fetch metadata is kept out of the snapshot, so it never changes the hash: fetched_at {fetchedAt}
          </div>
        </div>
        <div>
          <table>
            <tbody>
              <tr>
                <th>Stored hash (bill_source_ids)</th>
                <td class="hash"><code>{short(hashOf(stored))}</code></td>
              </tr>
              <tr>
                <th>Incoming hash</th>
                <td class="hash"><code>{short(hashOf(incoming))}</code></td>
              </tr>
              <tr>
                <th>Newest action_hash</th>
                <td class="hash">
                  <code>{short(actionHash(last))}</code>
                  <div class="small muted">date, chamber, lower-cased description with spaces collapsed; the source's ordinal is left out (rule 8)</div>
                </td>
              </tr>
            </tbody>
          </table>
          {result ? (
            <>
              <div class={`verdict ${result.kind === "same" ? "ok" : "bad"}`}>{result.text}</div>
              {result.events.length > 0 && (
                <ul class="log">
                  {result.events.map((e, i) => (
                    <li key={i} class={e.written ? "bad" : "ok"}>
                      {e.written ? "Event written: " : "No event: "}
                      {e.type} <span class="muted">· dedupe key {e.key}</span>
                    </li>
                  ))}
                </ul>
              )}
            </>
          ) : (
            <div class="verdict">Try "Re-fetch: nothing changed" first, then pass the bill.</div>
          )}
        </div>
      </div>
    </div>
  );
}
