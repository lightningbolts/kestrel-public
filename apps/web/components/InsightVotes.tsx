// The K-240 panels of the workspace dashboard (decision 0316): recorded votes on tracked bills in
// the last 7 days, and the sponsor strength of the open bills a holder supports. Every count links
// to its bills (InsightCount), each vote to its roll call, each sponsor to their public page, and
// every panel ends with its sources and as-of time (InsightPanelSection). Party colors mark party
// only; whether a vote went your way is said in words, never in red or blue (AGENTS.md section 8).
// Labels are Neon's (Gemini), applied verbatim (K-456).
import Link from "next/link";
import {
  SPONSOR_GROUPS,
  sponsorsIn,
  VOTE_GROUPS,
  votesIn,
  type FigureQuery,
  type Insights,
  type SponsorGroup,
  type VoteGroup,
  type VoteRow,
} from "@/lib/data/insights";
import { formatDate, plural } from "@/lib/format";
import { PersonName } from "./PersonName";
import { FoldedCount, PhoneRows } from "./PhoneRows";
import { DASHBOARD_ROWS, later } from "@/lib/phoneRows";
import { isStage, stageLabel } from "@/lib/stages";
import { InsightCount, InsightPanelSection, PositionFor } from "./InsightPanel";

type Ctx = { slug: string; client: string | null; j: string | null };

/** Roll calls listed before a link to the rest on the bills page. */
export const VOTE_ROWS = 25;

const VOTE_GROUP_LABELS: Record<VoteGroup, string> = {
  our_way: "Went your way",
  against: "Went against you",
  close: "Close votes",
  splits: "Members broke with their party",
};
const SPONSOR_GROUP_LABELS: Record<SponsorGroup, string> = {
  minority_only: "Only minority-party sponsors",
  majority_prime: "Majority-party prime sponsor",
};

function q(ctx: Ctx): Pick<FigureQuery, "client" | "j"> {
  return { client: ctx.client, j: ctx.j };
}

function Outcome({ v }: { v: VoteRow }) {
  const result = v.result === "pass" ? "Passed" : v.result === "fail" ? "Failed" : "No result recorded";
  return (
    <>
      {result}
      {v.our_way === true ? <div data-way="ours">Went your way</div> : null}
      {v.our_way === false ? (
        <div className="warn-text" data-way="against">
          Against you
        </div>
      ) : null}
    </>
  );
}

export function VotesPanel({ view, ctx }: { view: Insights; ctx: Ctx }) {
  const rows = view.votes;
  const many = view.legislatures.length > 1 && !ctx.j;
  const billCount = new Set(rows.map((v) => v.bill_id)).size;
  return (
    <InsightPanelSection name="votes" meta={view.meta.votes} note="Roll calls on tracked bills in the last 7 days">
      {rows.length === 0 ? (
        <p className="empty box">No recorded votes on tracked bills in the last 7 days.</p>
      ) : (
        <div className="stack">
          <div className="box scroll-x">
            <table className="t" data-vote-groups="">
              <tbody>
                {VOTE_GROUPS.map((g) => (
                  <tr key={g} data-group={g}>
                    <td data-label="">{VOTE_GROUP_LABELS[g]}</td>
                    <td className="num">
                      <InsightCount
                        slug={ctx.slug}
                        n={new Set(votesIn(rows, g).map((v) => v.bill_id)).size}
                        q={{ panel: "votes", group: g, ...q(ctx) }}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <PhoneRows
            show={DASHBOARD_ROWS}
            total={Math.min(rows.length, VOTE_ROWS)}
            noun="votes"
            more={rows.length > VOTE_ROWS ? `Show ${VOTE_ROWS - DASHBOARD_ROWS} more votes` : undefined}
          >
            <div className="box scroll-x">
              <table className="t stack" data-votes="">
                <thead>
                  <tr>
                    <th scope="col">Vote</th>
                    <th scope="col">Bill</th>
                    <th scope="col">Position</th>
                    <th scope="col" className="num">
                      Aye
                    </th>
                    <th scope="col" className="num">
                      Nay
                    </th>
                    <th scope="col">Result</th>
                    <th scope="col">Broke with party</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.slice(0, VOTE_ROWS).map((v, i) => (
                    <tr key={`${v.vote_id}|${v.position}`} data-vote={v.vote_id} {...later(i, DASHBOARD_ROWS)}>
                      <td data-label="">
                        <time dateTime={v.voted_on}>{formatDate(v.voted_on)}</time>{" "}
                        <Link href={`/w/${ctx.slug}/votes/${v.vote_id}`}>{v.committee ?? v.chamber ?? "Vote"}</Link>
                        {many ? <span className="note"> {v.abbr.toUpperCase()}</span> : null}
                        <div className="note">{v.motion}</div>
                      </td>
                      <td data-label="Bill">
                        <Link className="bill-no" href={`/w/${ctx.slug}/bills/${v.bill_id}`}>
                          {v.identifier}
                        </Link>
                        <span className="clamp-3" title={v.title}>
                          {v.title}
                        </span>
                      </td>
                      <td data-label="Position">
                        <PositionFor value={v.position} clientName={v.clientName} />
                      </td>
                      <td className="num" data-label="Aye">
                        <Link href={`/w/${ctx.slug}/votes/${v.vote_id}`}>{v.ayes}</Link>
                      </td>
                      <td className="num" data-label="Nay">
                        <Link href={`/w/${ctx.slug}/votes/${v.vote_id}`}>{v.nays}</Link>
                      </td>
                      <td data-label="Result">
                        <Outcome v={v} />
                        {v.close && v.ayes + v.nays > 0 ? (
                          <div className="note" data-close="">
                            Close: {plural(v.margin, "vote")}
                          </div>
                        ) : null}
                      </td>
                      <td data-label="Broke with party">
                        {v.splits.length === 0 ? (
                          <span className="note">None</span>
                        ) : (
                          <>
                            {v.splits.map((s, i) => (
                              <span key={s.person_id}>
                                {i > 0 ? ", " : ""}
                                <PersonName id={s.person_id} name={s.name ?? "Member"} party={s.party} />{" "}
                                {s.position === "aye" ? "Aye" : "Nay"}
                              </span>
                            ))}
                            {v.split_count > v.splits.length ? (
                              <span className="note"> and {v.split_count - v.splits.length} more</span>
                            ) : null}
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {rows.length > VOTE_ROWS ? (
              <p className="note">
                Showing <FoldedCount folded={DASHBOARD_ROWS} full={VOTE_ROWS} /> of {rows.length} votes.{" "}
                <InsightCount slug={ctx.slug} n={billCount} q={{ panel: "votes", ...q(ctx) }} />{" "}
                {billCount === 1 ? "bill" : "bills"} in all.
              </p>
            ) : null}
          </PhoneRows>
        </div>
      )}
    </InsightPanelSection>
  );
}

export function SponsorsPanel({ view, ctx }: { view: Insights; ctx: Ctx }) {
  const rows = view.sponsors;
  const many = view.legislatures.length > 1 && !ctx.j;
  return (
    <InsightPanelSection
      name="sponsors"
      meta={view.meta.sponsors}
      note="Who carries the open bills you support, and whether they sit in the majority"
    >
      {rows.length === 0 ? (
        <p className="empty box">No open bills you support.</p>
      ) : (
        <div className="stack">
          <div className="box scroll-x">
            <table className="t" data-sponsor-groups="">
              <tbody>
                {SPONSOR_GROUPS.map((g) => (
                  <tr key={g} data-group={g}>
                    <td data-label="">{SPONSOR_GROUP_LABELS[g]}</td>
                    <td className="num">
                      <InsightCount
                        slug={ctx.slug}
                        n={new Set(sponsorsIn(rows, g).map((r) => r.bill_id)).size}
                        q={{ panel: "sponsors", group: g, ...q(ctx) }}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <PhoneRows show={DASHBOARD_ROWS} total={rows.length} noun="bills">
            <div className="box scroll-x">
              <table className="t stack" data-sponsors="">
                <thead>
                  <tr>
                    <th scope="col">Bill</th>
                    <th scope="col">Position</th>
                    <th scope="col">Prime sponsor</th>
                    <th scope="col" className="num">
                      Their bills past origin
                    </th>
                    <th scope="col" className="num">
                      Cosponsors in the majority
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r, i) => (
                    <tr key={`${r.bill_id}|${r.position}`} data-bill={r.bill_id} {...later(i, DASHBOARD_ROWS)}>
                      <td data-label="">
                        <Link className="bill-no" href={`/w/${ctx.slug}/bills/${r.bill_id}`}>
                          {r.identifier}
                        </Link>{" "}
                        {r.title}
                        <div className="note">
                          {isStage(r.stage) ? stageLabel(r.stage, r.abbr) : r.stage}
                          {many ? `, ${r.abbr.toUpperCase()}` : ""}
                        </div>
                        {r.minority_only ? (
                          <div className="warn-text" data-minority-only="">
                            Only minority-party sponsors
                          </div>
                        ) : null}
                      </td>
                      <td data-label="Position">
                        <PositionFor value={r.position} clientName={r.clientName} />
                      </td>
                      <td data-label="Prime sponsor">
                        {r.prime ? (
                          <>
                            <PersonName id={r.prime.person_id} name={r.prime.name} party={r.prime.party} />
                            <div className="note">
                              {r.prime.majority === true
                                ? "Majority party"
                                : r.prime.majority === false
                                  ? "Minority party"
                                  : "Majority unknown"}
                            </div>
                          </>
                        ) : (
                          <span className="note">Prime sponsor not matched</span>
                        )}
                      </td>
                      <td className="num" data-label="Their bills past origin">
                        {r.prime ? (
                          <>
                            <Link href={`/people/${r.prime.person_id}`}>
                              {r.prime.passed} of {r.prime.sponsored}
                            </Link>
                          </>
                        ) : (
                          <span className="note">—</span>
                        )}
                      </td>
                      <td className="num" data-label="Cosponsors in the majority">
                        {r.majority_cosponsors} of {r.cosponsors}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </PhoneRows>
        </div>
      )}
    </InsightPanelSection>
  );
}
