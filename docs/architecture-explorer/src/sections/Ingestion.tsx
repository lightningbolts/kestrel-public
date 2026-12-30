import { Graph, type GEdge, type GNode, type GZone } from "../components/Graph";
import { HashDemo } from "../components/HashDemo";
import { Notes, Section } from "../components/Section";

const types: [string, string, string][] = [
  ["Bills, with actions, versions, sponsors, roll calls, hearings, related bills", "Each bill adapter's parse() returns one BillSnapshot per bill; pipeline/commit.py commits it", "core.bills and children, votes, vote_casts, hearings, bill_relations, events"],
  ["Roll calls published separately", "Vote feeds (congress votes, pa_palegis.votes) via commit_bill_votes", "core.votes, vote_casts"],
  ["Legislators and committees", "backfill legislators, people-all, committees, state rosters", "core.people, person_roles, committees, committee_members"],
  ["Districts and maps", "Census TIGER backfills, districts.tiles, maptiles", "core.districts, district_tiles, R2 tiles"],
  ["Bill text", "fetch_text jobs, the text fleet, state text loaders", "R2 text, bill_versions text, sections, diffs"],
  ["Fiscal notes", "fiscal.live, fiscal.states_live, fiscal.cbo", "core.fiscal_note_packages, fiscal_notes"],
  ["Lobbying", "lobby_poll pdc/lda, lobbying.states.live per state", "core.lobby_*, lda_*"],
  ["Testimony (organizations by name, individuals as counts only)", "Witness-list sources such as tx_witness, written by testimony/store.py", "core.hearings, hearing_items, testimony, testimony_counts"],
  ["Statutes and agency rules", "statutes rcw/us-code, rules wsr/wac/fr/cfr", "core.statute_*, rule_*"],
  ["Early signals", "early_feeds, early_captions (hint sources)", "core.early_actions only"],
];

const stages = ["introduced", "in_committee", "passed_committee", "passed_origin", "in_second_chamber", "passed_both", "to_executive"];

const gplZones: GZone[] = [
  { x: 8, y: 20, w: 620, h: 150, label: "infra/openstates · GPL-3.0", g: "src" },
  { x: 648, y: 20, w: 452, h: 150, label: "Kestrel code · not GPL", g: "vm" },
];
const gplNodes: GNode[] = [
  { id: "cron", x: 22, y: 70, w: 120, h: 56, label: "cron hourly\nscheduled-all.sh", g: "vm" },
  { id: "run", x: 168, y: 70, w: 130, h: 56, label: "scheduled-run.sh\nlock + pace per state", g: "vm" },
  { id: "dock", x: 325, y: 70, w: 150, h: 56, label: "openstates-scrapers\nDocker, pinned SHA", g: "src" },
  { id: "os", x: 500, y: 56, w: 115, h: 84, label: "os schema\nopencivicdata_*", g: "store", shape: "db" },
  { id: "src", x: 665, y: 70, w: 150, h: 56, label: "openstates/source.py\nSQL reader", g: "vm" },
  { id: "snap", x: 840, y: 70, w: 105, h: 56, label: "BillSnapshot", g: "vm" },
  { id: "commit", x: 970, y: 70, w: 115, h: 56, label: "commit.py", g: "vm", shape: "pill" },
];
const gplEdges: GEdge[] = [
  { id: "cron>run" },
  { id: "run>dock" },
  { id: "dock>os", label: "writes" },
  { id: "os>src", label: "SQL only" },
  { id: "src>snap" },
  { id: "snap>commit" },
];

export function Ingestion() {
  return (
    <Section
      id="ingest"
      n={6}
      title="Ingestion"
      lead="Ingestion is split by data type: no single job fetches everything. But every bill source, fast adapter or Open States, ends at the same normalizer, so there is one definition of a change."
    >
      <h3>Which job ingests what</h3>
      <table>
        <thead>
          <tr>
            <th>Data</th>
            <th>Pipeline</th>
            <th>Writes</th>
          </tr>
        </thead>
        <tbody>
          {types.map(([a, b, c]) => (
            <tr key={a}>
              <td>{a}</td>
              <td class="small">{b}</td>
              <td class="small">
                <code>{c}</code>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3>The adapter contract</h3>
      <div class="two">
        <pre>
          <code>{`class SourceAdapter(Protocol):
    name: str
    jurisdictions: list[str]
    def changed_since(self, cursor) -> Iterator[RawRef]: ...
    def fetch(self, ref: RawRef) -> RawObject: ...      # bytes as received
    def parse(self, raw: RawObject) -> list[BillSnapshot]: ...  # pure`}</code>
        </pre>
        <ul class="small">
          <li><b>parse is pure</b>: it runs on stored bytes, so a parser fix is applied by re-parsing from R2 (restage, daily), never by re-crawling. Tests use recorded real payloads.</li>
          <li><b>The cursor</b> is JSON in <code>ingest.cursors</code> that only the adapter understands. It is saved only after a run with no errors, so a failed bill is retried.</li>
          <li><b>Errors are per bill</b>: one bad bill rolls back alone and the run ends as <code>partial</code>.</li>
        </ul>
      </div>
      <h3>The run, step by step (pipeline/runner.py)</h3>
      <div class="pipeline">
        <div class="st"><b>1. Start run</b>Row in ingest.runs; load the cursor.</div>
        <div class="st"><b>2. changed_since</b>Cheap list of changed bills.</div>
        <div class="st"><b>3. fetch + store raw</b>Paced, conditional GET; bytes to R2; raw_objects row with SHA-256.</div>
        <div class="st"><b>4. parse</b>Pure function to BillSnapshot.</div>
        <div class="st"><b>5. commit_snapshot</b>Own transaction: hash, upsert, events, jobs.</div>
      </div>
      <h3>Change detection and event deduplication: try it</h3>
      <p class="small muted">
        A real SHA-256 runs in your browser. The snapshot fields and dedupe keys are simplified for the demo.
      </p>
      <HashDemo />
      <h3>What else the normalizer enforces</h3>
      <div class="cards">
        <div class="card"><h4>Bill identity (rule 6)</h4><p>Jurisdiction, two-year session, chamber, base number. ESSB 5001 and SB 5001 are one bill; HB 1000 of 2025 and of 2027 are two.</p></div>
        <div class="card"><h4>Dates (rule 7)</h4><p>Legislative dates are a date in the jurisdiction's own time zone. A WA action at 11:30 PM Pacific keeps its Pacific date.</p></div>
        <div class="card"><h4>Votes (rule 9)</h4><p>Yea, yes, and Y become aye. A committee report signature stays a signature, never an aye.</p></div>
        <div class="card"><h4>Soft deletes</h4><p>Rows a source stops publishing get removed_at. A source only removes rows it owns.</p></div>
      </div>
      <p class="small">
        <b>Stage machine:</b> {stages.join(" → ")} → enacted, vetoed, or dead. Each transition records <code>stage.changed</code>.
      </p>
      <h3>Open States and the GPL boundary</h3>
      <Graph title="Open States path" w={1110} h={185} zones={gplZones} nodes={gplNodes} edges={gplEdges} labels />
      <p class="small muted">No Kestrel package imports Open States code, and CI fails on a GPL package in any lockfile outside infra/openstates/. The two sides share only SQL tables.</p>
      <Notes>
        <ul>
          <li>"Store raw first, parse later. Parsing is a pure function, so I can replay history after a bug fix without hitting the legislature again."</li>
          <li>"A change is defined in one place: the hash of the canonical snapshot. That killed the false-alert bug the old product had with timestamps."</li>
          <li>"Event uniqueness lives in event_keys because bill_events is partitioned, and a unique index on a partitioned table has to include the partition key."</li>
          <li>"The first run of any source is a silent baseline, so turning on a new state never sends 10,000 alerts."</li>
        </ul>
      </Notes>
    </Section>
  );
}
