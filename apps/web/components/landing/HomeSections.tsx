// The home page's examples (decision 0857), drawn on the server from the dated snapshots in
// lib/landing: the 2026 map, one bill's connections, its versions, where Washington's bills stop,
// and one legislator's votes. Words by Neon.
import Link from "next/link";
import { Fragment, type CSSProperties, type ReactNode } from "react";
import { StageTrack } from "@/components/StageBar";
import { VoteBar } from "@/components/Votes";
import { formatCount } from "@/lib/format";
import { EXAMPLE, VERSIONS, YEAR_2026 } from "@/lib/landing";
import { BillLinks } from "./BillLinks";
import { StageSquares } from "./StageSquares";
import { VersionSteps } from "./VersionSteps";
import { YearMap } from "./YearMap";

const TITLE = "See what’s moving in every statehouse";
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAY = 86_400_000;

const RAMP = [
  [0x23, 0x40, 0x5f],
  [0x45, 0x6b, 0x98],
  [0x93, 0xaa, 0xca],
  [0xf4, 0xf2, 0xee],
];
/** A state's shade by bills acted on, the same ramp the canvas uses. */
function shade(bills: number): string {
  const at = (Math.sqrt(Math.min(1, bills / 9000)) * 0.96 + 0.02) * 3;
  const i = Math.min(2, Math.floor(at));
  const mixed = RAMP[i]!.map((a, c) => Math.round(a + (RAMP[i + 1]![c]! - a) * (at - i)));
  return `rgb(${mixed.join(",")})`;
}

const MAP_STATES = YEAR_2026.states.map(({ key, name, bills, enacted, weeks, law, center }) => ({ key, name, bills, enacted, weeks, law, center }));

export function MapHero({ signedIn = false }: { signedIn?: boolean }) {
  let letter = 0;
  return (
    <YearMap
      states={MAP_STATES}
      weeks={YEAR_2026.weeks}
      map={
        <svg className="rise-map" viewBox="0 0 4875 3050" role="group" aria-label="Bills acted on in 2026, by state">
          {YEAR_2026.states.map((s) =>
            s.path ? (
              <Link key={s.key} prefetch={false} href={`/dashboards/${s.key}`} aria-label={`${s.name}: ${formatCount(s.bills)} bills acted on in 2026`}>
                <path data-key={s.key} fill={shade(s.bills)} d={s.path} />
              </Link>
            ) : null,
          )}
        </svg>
      }
      copy={
        <div className="rise-copy">
          <h1 id="rise-h">
            <span className="sr-only">{TITLE}</span>
            <span aria-hidden="true" className="rise-w">
              {TITLE.split(" ").map((word, w) => (
                <Fragment key={word}>
                  {w ? " " : ""}
                  <span>
                    {[...word].map((c, i) => (
                      <i key={i} style={{ "--i": letter++ } as CSSProperties}>{c}</i>
                    ))}
                  </span>
                </Fragment>
              ))}
            </span>
          </h1>
          <div className="rise-side">
            <p className="k-lede">
              Follow bills, hearings, roll calls, and lawmakers in all 50 states, D.C., Puerto Rico, and Congress. It’s free on the public site.
            </p>
            <div className="rise-ctas">
              {signedIn ? (
                <Link className="k-btn" href="/w">Go to your workspaces</Link>
              ) : (
                <Link className="k-btn" href="/sign-up">Sign up for free</Link>
              )}
              <Link className="k-ghost" href="/for-organizations">For organizations</Link>
            </div>
          </div>
        </div>
      }
      months={
        <div className="rise-mon" aria-hidden="true">
          {MONTHS.map((m, i) => (
            <span key={m} style={{ left: `${(((Date.UTC(2026, i, 1) - Date.UTC(2025, 11, 29)) / DAY / 364) * 100).toFixed(2)}%` }}>{m}</span>
          ))}
        </div>
      }
      source={
        <p className="source">
          Height and shading reflect 2026 bills acted on. Puerto Rico and Congress are in the totals, just not on the map. Official legislative records
          as of Dec 22, 2026.
        </p>
      }
    />
  );
}

const billLink = (id: string, path: string) => <Link className="bill-no" href={`${EXAMPLE.bills}/${path}`}>{id}</Link>;

export function Connections() {
  return (
    <BillLinks
      steps={[
        {
          heading: "Take a bill",
          body: <p>Washington’s {billLink("SB 6228", "sb-6228")} ends a tax exemption for warehousing and reselling prescription drugs. It became law in 2026.</p>,
        },
        {
          heading: "Its sponsors",
          body: (
            <p>
              <Link href={EXAMPLE.frame}>Noel Frame</Link> (District 36) is the primary sponsor, joined by cosponsors{" "}
              <Link href={EXAMPLE.dhingra}>Manka Dhingra</Link> (District 45) and <Link href={EXAMPLE.hasegawa}>Bob Hasegawa</Link> (District 11).
            </p>
          ),
        },
        {
          heading: "The code it changes",
          body: (
            <p>
              It adds to the business and occupation tax in <Link href="/law/wa/RCW-82.04">RCW 82.04</Link>, while
              amending <Link href="/law/wa/RCW-82.04.250">RCW 82.04.250</Link> and
              repealing <Link href="/law/wa/RCW-82.04.272">RCW 82.04.272</Link>.
            </p>
          ),
        },
        { heading: "The matching bill", body: <p>Over in the House, {billLink("HB 2707", "hb-2707")} shares 76% of the same text.</p> },
        {
          heading: "A step further out",
          body: (
            <>
              <p>Within two steps of that single bill, you reach 40 bills, 16 legislators, 3 sections of law, and 7 committees.</p>
              <p className="links-go">
                <Link className="k-btn" href={EXAMPLE.graph}>Dig into these connections</Link>
              </p>
            </>
          ),
        },
      ]}
    >
      <h2 id="links-h" className="k-h1">Follow a bill’s connections</h2>
      <>
        <p className="links-key" aria-hidden="true">
          <span><b className="is-bill" />Bill</span>
          <span><b className="is-dem" />Democrat</span>
          <span><b className="is-law" />Statute</span>
          <span><b className="is-committee" />Committee</span>
        </p>
        <p className="source">From Kestrel’s connections for SB 6228 and its seven direct links, as of Dec 22, 2026, 10:07 AM PST.</p>
      </>
    </BillLinks>
  );
}

/** One change of a version comparison, in the bill page's own redline markup. */
function VersionChange({ n, summary }: { n: 0 | 1; summary: string }) {
  const change = VERSIONS[n]!;
  const query = `from=${EXAMPLE.versions[n]}&to=${EXAMPLE.versions[n + 1]}`;
  return (
    <div className="diffview" data-layout="split">
      <p className="diff-sum">{summary}</p>
      <article className="hunk">
        <header className="hunk-head">
          <span className="place-no">Change {change.change}:</span> {change.place}
        </header>
        <div className="hunk-cols">
          {change.sides.map((side) => (
            <div key={side.side} className={`hunk-side ${side.side}`} data-label={side.label}>
              <p className="redline">
                {side.text.map(([op, words], i) => (op === "+" ? <ins key={i}>{words}</ins> : op === "-" ? <del key={i}>{words}</del> : <span key={i}>{words}</span>))}
              </p>
            </div>
          ))}
        </div>
      </article>
      <p className="home-more">
        <Link className="k-quiet" href={`${EXAMPLE.bill}/text?${query}#diff`}>See what changed in this step</Link>
      </p>
    </div>
  );
}

function Head({ id, title, source }: { id: string; title: string; source: ReactNode }) {
  return (
    <div className="section-head k-head">
      <h2 id={id}>{title}</h2>
      <p className="source">{source}</p>
    </div>
  );
}

export function Versions() {
  return (
    <section className="home-pad" aria-labelledby="vers-h">
      <div className="k-wrap">
        <Head id="vers-h" title="Compare any two bill versions" source="As of Dec 22, 2026, 9:41 AM PST, from Washington Legislative Web Services." />
        <p className="k-lede vers-lede">
          Read the full text of any version, or compare any two to see what changed. New words are underlined, removed words are struck through, and
          every edit appears right on the printed page.
        </p>
        <StageTrack stage="enacted" abbr="wa" introducedOn="2026-01-20" changes={[]} />
        <VersionSteps
          bill={<p className="vers-bill">{billLink("SB 6228", "sb-6228")}, Washington. Prescription drugs/taxes</p>}
          names={["Original to engrossed", "Engrossed to passed"]}
          steps={[
            <VersionChange key="0" n={0} summary="178 words added and 7 words removed, in 3 places." />,
            <VersionChange key="1" n={1} summary="459 words added and 66 words removed, in 4 places." />,
          ]}
        />
        <div className="vers-end">
          <p>
            The Senate passed the final version <Link href={`${EXAMPLE.bill}#votes`}>26 to 23</Link> on Mar 12, 2026, needing 25 to pass. The
            governor signed it on Apr 1.
          </p>
          <div>
            <VoteBar small aye={26} nay={23} total={49} />
            <span className="note">26 to 23</span>
          </div>
        </div>
      </div>
    </section>
  );
}

/** Washington's 2025-2026 bills and resolutions by the furthest stage each reached. */
const STAGES: [string, number][] = [
  ["Introduced", 7],
  ["In committee", 1650],
  ["Passed committee", 768],
  ["Passed origin chamber", 372],
  ["In second chamber", 245],
  ["Passed both chambers", 24],
  ["Enacted", 690],
  ["Vetoed", 1],
];
const STAGE_COUNTS = STAGES.map(([, n]) => n);

export function WhereBillsStop() {
  const most = Math.max(...STAGE_COUNTS);
  return (
    <section className="home-pad" aria-labelledby="stages-h">
      <div className="k-wrap">
        <Head
          id="stages-h"
          title="How far bills get"
          source="Counted Dec 22, 2026, 3:20 AM PST, from Washington Legislative Web Services and Open States."
        />
        <p className="k-lede stages-lede">
          Every square stands for one of the 3,757 bills and resolutions from Washington’s 2025-2026 session, placed at the furthest stage it reached. Of those, 690 became law.
        </p>
        <StageSquares counts={STAGE_COUNTS} enacted={6}>
          <ol>
            {STAGES.map(([label, n]) => (
              <li key={label}>
                <span>{label}</span>
                <Link className="fig" href="/dashboards/wa#panel-bottlenecks">{formatCount(n)}</Link>
                <span className="stages-dots" aria-hidden="true">
                  <span className="bar" style={{ "--w": (n / most).toFixed(4) } as CSSProperties} />
                </span>
              </li>
            ))}
          </ol>
        </StageSquares>
        <p className="home-more">
          <Link className="k-quiet" href="/dashboards/wa">Open the Washington dashboard</Link>
        </p>
      </div>
    </section>
  );
}

/** Frame's latest party breaks: date, bill, motion, and the roll call. */
const BREAKS: [string, string, string, string][] = [
  ["Mar 12, 2026", "SB 6347", "Final Passage as Amended by the House", "01a2029c-4966-7090-94ff-426fabeebabe"],
  ["Feb 17, 2026", "SB 6239", "3rd Reading & Final Passage", "01a20284-6b46-7472-8b4a-b91594c06c43"],
  ["Feb 16, 2026", "SB 6347", "3rd Reading & Final Passage", "01a2029c-41e7-7af8-9d6a-c8f8b9b7678e"],
  ["Feb 13, 2026", "SB 5968", "3rd Reading & Final Passage", "01a20245-8e12-70f8-a3e1-b1149007f49a"],
  ["Feb 13, 2026", "SB 6160", "3rd Reading & Final Passage", "01a20272-9f97-758a-aa89-56fdda80ae7a"],
];

export function LegislatorVotes() {
  const votes = (kind: "voted" | "broke") => `${EXAMPLE.frame}?vsession=${EXAMPLE.session}&vote=${kind}#votes`;
  return (
    <section className="band home-pad" aria-labelledby="member-h">
      <div className="k-wrap">
        <Head id="member-h" title="Check a legislator’s voting record" source="Votes through Mar 12, 2026, from official roll calls." />
        <div className="member">
          <div>
            <p className="k-lede">
              <Link href={EXAMPLE.frame}>Noel Frame</Link>, a District 36 Democrat, sponsored SB 6228. Across the 2025-2026 session, Frame cast
              1,251 Aye or Nay votes and broke with most Democrats 9 times.
            </p>
            <div className="pp-stats profile-summary">
              <div>
                <b><Link href={votes("voted")}>1,251</Link></b>
                <span>Aye or Nay votes</span>
              </div>
              <div>
                <b><Link href={votes("broke")}>9</Link></b>
                <span>Party breaks</span>
              </div>
            </div>
            <p className="home-more">
              <Link className="k-quiet" href="/reps">Look up your legislators</Link>
            </p>
          </div>
          <div>
            <h3 id="member-t">Latest five of those 9 party breaks</h3>
            <div className="scroll-x">
              <table role="table" className="t log" aria-labelledby="member-t">
                <thead role="rowgroup">
                  <tr role="row">
                    <th role="columnheader">Date</th>
                    <th role="columnheader">Bill</th>
                    <th role="columnheader">Roll call</th>
                    <th role="columnheader">Frame</th>
                    <th role="columnheader">Most Democrats</th>
                  </tr>
                </thead>
                <tbody role="rowgroup">
                  {BREAKS.map(([date, bill, motion, vote]) => (
                    <tr role="row" key={vote}>
                      <td role="cell" className="nowrap">{date}</td>
                      <td role="cell" className="nowrap">{billLink(bill, bill.toLowerCase().replace(" ", "-"))}</td>
                      <td role="cell"><Link href={`/votes/${vote}`}>{motion}</Link></td>
                      <td role="cell"><span className="member-k">Frame </span>Nay</td>
                      <td role="cell"><span className="member-k">Most Democrats </span>Aye</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}

const ACTIONS: [string, string][] = [
  ["Apr 1, 2026", "Governor signed."],
  ["Mar 12, 2026", "Passed final passage; yeas, 26; nays, 23; absent, 0; excused, 0."],
  ["Mar 12, 2026", "Senate concurred in House amendments."],
  ["Mar 11, 2026", "Third reading, passed; yeas, 52; nays, 42; absent, 0; excused, 4."],
  ["Mar 7, 2026", "FIN - Majority; do pass with amendment(s)."],
];

export function Organizations({ signedIn = false }: { signedIn?: boolean }) {
  return (
    <section className="org-band dark-band" aria-labelledby="org-h">
      <div className="k-wrap">
        <div>
          <h2 className="k-h1" id="org-h">Kestrel for your organization</h2>
          <p className="k-lede">
            Track who owns each bill, where your organization and each client stand, and what moved since you last checked. You’ll also see which
            legislators to call before a vote.
          </p>
          <div className="rise-ctas">
            <Link className="k-btn" href={signedIn ? "/w" : "/sign-up?redirect_url=/w"}>Set up a workspace</Link>
            <Link className="k-ghost" href="/for-organizations#plans">View plans</Link>
          </div>
        </div>
        <div>
          <table role="table" className="t log">
            <thead role="rowgroup">
              <tr role="row">
                <th role="columnheader">Date</th>
                <th role="columnheader">Bill</th>
                <th role="columnheader">Action</th>
              </tr>
            </thead>
            <tbody role="rowgroup">
              {ACTIONS.map(([date, action]) => (
                <tr role="row" key={action}>
                  <td role="cell" className="nowrap">{date}</td>
                  <td role="cell" className="nowrap">{billLink("SB 6228", "sb-6228")}</td>
                  <td role="cell" className="log-main">{action}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="source">Showing five of the 30 actions on one Washington bill. Open States data as of Nov 26, 2026, 12:50 PM PST.</p>
        </div>
      </div>
    </section>
  );
}
