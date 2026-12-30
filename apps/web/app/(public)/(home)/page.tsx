// Public home (spec section 17, design spec section 9, decision 0857; words by Neon): the 2026 map,
// the address search, this week's actions and hearings open to testimony, then what Kestrel shows
// about one bill (its connections, its versions, where bills stop, how a sponsor votes) around the
// latest floor votes. The lists are read live. The examples are dated snapshots (lib/landing). Every
// panel says when and where its data came from, and says so when it has no data (decision 0153).
import { legislatureName } from "@/lib/congress";
import type { Metadata } from "next";
import Link from "next/link";
import { Fragment } from "react";
import type { ClientBase } from "pg";
import * as route from "@/lib/route";
import { currentUserId } from "@/lib/workspace-slots/server";
import { sharedRead } from "@/lib/cache";
import { AddressForm } from "@/components/AddressForm";
import { HearingsMore, HOME_HEARINGS, HOME_VOTES, HOME_WEEK } from "@/components/HomeMore";
import { HeaderTone } from "@/components/landing/HeaderTone";
import { Connections, LegislatorVotes, MapHero, Organizations, Versions, WhereBillsStop } from "@/components/landing/HomeSections";
import { SeatChart } from "@/components/SeatChart";
import { partyPlural } from "@/components/Dashboard";
import { SourceLine } from "@/components/SourceLine";
import { VoteBar } from "@/components/Votes";
import { partyKey } from "@/lib/party";
import { reportedTally } from "@/lib/votes";
import { formatCount, formatDate, sharedZone } from "@/lib/format";
import { legislatures, type Legislature } from "@/lib/data/dashboards";
import {
  featuredVote,
  mixedFloorVotes,
  type FeaturedVote,
} from "@/lib/data/featuredVote";
import {
  homeNational,
  latestReadNational,
  recentActionsNational,
  takesTestimony,
  upcomingHearings,
} from "@/lib/data/public";
import "../landing.css";

export const dynamic = "force-dynamic";

// The home page is the site itself: its tab reads "Kestrel" alone, not "Kestrel, Kestrel"
// (decision 0396).
export const metadata: Metadata = { title: { absolute: "Kestrel" } };

/** How many bill actions the week's panel lists, and how many from any one legislature. They and
 * HOME_VOTES are ml.home_national()'s defaults (decision 0289); change both together. */
const HOME_ACTIONS = 12;
const HOME_ACTIONS_EACH = 2;

/** The week's actions read live, for a database the hourly job has not written the row on yet. */
async function liveActions(client: ClientBase) {
  return recentActionsNational(client, { days: 7, perLegislature: HOME_ACTIONS_EACH, limit: HOME_ACTIONS });
}

async function load() {
  return sharedRead(["home", "national"], async (client) => {
    // The week's actions come from the row the hourly job stores (rule 25). The vote list reads the
    // index per chamber so no one legislature fills it (audit finding 22), and the featured vote
    // reads the newest candidates per chamber (lib/data/featuredVote.ts).
    const stored = await homeNational(client);
    const actions = stored?.actions ?? (await liveActions(client));
    const votes = await mixedFloorVotes(client, HOME_VOTES, 2);
    const featured = await featuredVote(client);
    // Cancelled and already-held meetings stay on the calendar pages but take no testimony.
    const hearings = (await upcomingHearings(client, { days: 7, wholeDays: true })).filter(takesTestimony);
    const read = await latestReadNational(client);
    return { actions, hearings, votes, featured, read };
  });
}

/** "Passed, 86 to 9": the result word, then the ayes and nays. */
function resultLine(v: FeaturedVote): string {
  const word =
    v.result === null
      ? null
      : v.result === "pass"
        ? v.motionKind === "amendment"
          ? "Adopted"
          : "Passed"
        : v.motionKind === "amendment"
          ? "Not adopted"
          : "Failed";
  const tally = `${formatCount(v.aye)} to ${formatCount(v.nay)}`;
  return word ? `${word}, ${tally}` : tally;
}

/** The featured vote's party table: Aye, Nay, and Not voting by party. */
function FeaturedPartyTable({ vote }: { vote: FeaturedVote }) {
  return (
    <table className="t featured-party">
      <thead>
        <tr>
          <th scope="col">Party</th>
          <th scope="col" className="num">
            Aye
          </th>
          <th scope="col" className="num">
            Nay
          </th>
          <th scope="col" className="num">
            Not voting
          </th>
        </tr>
      </thead>
      <tbody>
        {vote.parties.map((p) => (
          <tr key={p.party}>
            <td className={partyKey(p.party)}>{partyPlural(p.party)}</td>
            <td className="num">{formatCount(p.aye)}</td>
            <td className="num">{formatCount(p.nay)}</td>
            <td className="num">{formatCount(p.notVoting)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default route.public(async function HomePage() {
  const [{ actions, hearings, votes, featured, read }, { states, congress }, userId] = await Promise.all([
    load(),
    // The /dashboards table's read, under its cache key, so both pages list the same legislatures.
    sharedRead(["legislatures"], (client) => legislatures(client)),
    currentUserId(),
  ]);
  const all: Legislature[] = [...(congress ? [congress] : []), ...states];
  const byAbbr = new Map(all.map((l) => [l.abbr, l]));
  const nameOf = (abbr: string) => legislatureName(byAbbr.get(abbr) ?? { abbr }, abbr.toUpperCase());
  const zoneOf = (rows: { abbr: string }[]) =>
    sharedZone(rows.map((r) => ({ legislature: r.abbr, timeZone: byAbbr.get(r.abbr)?.timeZone ?? null })));
  const hearingsShown = hearings.slice(0, HOME_HEARINGS);
  const actionsShown = actions.slice(0, HOME_WEEK);
  return (
    <main id="main" className="home landing" data-head="dark">
      {/* The full-width map, then the page's live lists between one bill's examples (decision 0857). */}
      <HeaderTone />
      <MapHero signedIn={userId !== null} />

      <section className="home-pad">
        <div className="k-wrap home-pair">
          <div>
            <div className="section-head k-head">
              <h2>Who represents you</h2>
            </div>
            <AddressForm />
            <section className="home-sec">
              <div className="k-wrap">
                <div className="section-head k-head">
                  <h2>Hearings where you can speak</h2>
                  <SourceLine sources={hearings} fallback={read} timeZone={zoneOf(hearings)} />
                </div>
                {hearings.length === 0 ? (
                  <p className="empty">No public hearings on the calendar for the next 7 days.</p>
                ) : (
                  <div className="scroll-x">
                    <table role="table" className="t log">
                      <thead role="rowgroup">
                        <tr role="row">
                          <th role="columnheader">When</th>
                          <th role="columnheader">Legislature</th>
                          <th role="columnheader">Committee</th>
                          <th role="columnheader">Bills</th>
                        </tr>
                      </thead>
                      <tbody role="rowgroup">
                        {hearingsShown.map((h) => (
                          <tr role="row" key={h.id}>
                            {/* K-1026: the date and the time, and a long legislature's name, may take two
                                lines, so the table fits its column at 1440 px without smaller text. */}
                            <td role="cell">
                              {`${formatDate(h.day, { weekday: true })}, ${h.time}`.split(", ").map((part, n, all) => (
                                <Fragment key={n}>
                                  <span className="nowrap">{n < all.length - 1 ? `${part},` : part}</span>
                                  {n < all.length - 1 ? " " : null}
                                </Fragment>
                              ))}
                            </td>
                            <td role="cell">{nameOf(h.abbr)}</td>
                            <td role="cell" className="log-main">
                              {h.committeeId ? (
                                <Link className="person-link" href={`/committees/${h.committeeId}`}>
                                  {h.committeeName}
                                </Link>
                              ) : (
                                h.committeeName
                              )}
                            </td>
                            <td role="cell" className="log-end">
                              {h.items
                                .filter((i) => i.kind === "public_hearing" && i.identifier)
                                .map((i, n) => (
                                  <span key={n}>
                                    {n > 0 ? ", " : ""}
                                    <Link className="bill-no" href={i.path!}>
                                      {i.identifier}
                                    </Link>
                                  </span>
                                ))}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                <HearingsMore shown={hearingsShown.length} total={hearings.length} />
                <p className="home-more">
                  <Link className="k-quiet" href="/hearings">
                    All hearings by legislature
                  </Link>
                </p>
              </div>
            </section>
          </div>
          <section id="this-week" aria-labelledby="week-h">
            <div className="section-head k-head">
              <h2 id="week-h">This week’s bill actions</h2>
              <SourceLine sources={actions} fallback={read} timeZone={zoneOf(actions)} />
            </div>
            {actions.length === 0 ? (
              <p className="empty">No bill actions logged in the last 7 days.</p>
            ) : (
              <div className="scroll-x">
                <table role="table" className="t log">
                  <thead role="rowgroup">
                    <tr role="row">
                      <th role="columnheader">Date and legislature</th>
                      <th role="columnheader">Bill</th>
                      <th role="columnheader">Action</th>
                    </tr>
                  </thead>
                  <tbody role="rowgroup">
                    {actionsShown.map((a, i) => (
                      <tr role="row" key={`${a.billId}-${i}`}>
                        <td role="cell">
                          {formatDate(a.actedOn)}, {nameOf(a.abbr)}
                        </td>
                        <td role="cell" className="nowrap">
                          <Link href={a.path} className="bill-no">
                            {a.identifier}
                          </Link>
                        </td>
                        <td role="cell" className="log-main">{a.description}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <p className="home-more">
              <Link className="k-quiet" href="/bills">
                Browse bills by legislature
              </Link>
            </p>
          </section>
        </div>
      </section>

      <Connections />
      <Versions />

      {/* The latest notable floor vote, its party table, and its seat arc (audit 2026-12-06, finding 22). */}
      <section className="band home-vote" aria-labelledby="featured-vote-h">
        <div className="k-wrap">
          <div className="section-head k-head">
            <h2 id="featured-vote-h">Latest floor vote of note</h2>
            {featured ? (
              <SourceLine sources={[{ adapter: featured.adapter, asOf: featured.asOf }]} fallback={read} timeZone={featured.timeZone} />
            ) : null}
          </div>
          {!featured ? (
            <p className="empty">No floor roll calls are recorded yet.</p>
          ) : (
            <div className="featured-vote">
              <div>
                <h3 className="featured-result">{resultLine(featured)}</h3>
                <p className="featured-motion">
                  {featured.billPath && featured.billIdentifier ? (
                    <>
                      <Link className="bill-no" href={featured.billPath}>
                        {featured.billIdentifier}
                      </Link>
                      {". "}
                    </>
                  ) : null}
                  {featured.motion}
                </p>
                <p className="note">
                  {featured.chamberName}, {formatDate(featured.votedOn, { weekday: true })}
                </p>
                <FeaturedPartyTable vote={featured} />
                <p className="home-more">
                  <Link className="k-quiet" href={`/votes/${featured.id}`}>
                    See the full roll call
                  </Link>
                  {featured.billPath && featured.billIdentifier ? (
                    <>
                      {", or "}
                      <Link className="k-quiet" href={featured.billPath}>
                        Read {featured.billIdentifier}
                      </Link>
                    </>
                  ) : null}
                </p>
              </div>
              {featured.seats.length > 0 ? (
                <SeatChart
                  seats={featured.seats}
                  mode="party_vote"
                  label={`${featured.chamberName} vote${featured.billIdentifier ? ` on ${featured.billIdentifier}` : ""}`}
                />
              ) : null}
            </div>
          )}
        </div>
      </section>

      <WhereBillsStop />
      <LegislatorVotes />

      <div className="home-pad">
        <section className="home-sec" id="votes">
          <div className="k-wrap">
            <div className="section-head k-head">
              <h2>Latest floor votes across legislatures</h2>
              <SourceLine sources={votes} fallback={read} timeZone={zoneOf(votes)} />
            </div>
            {votes.length === 0 ? (
              <p className="empty">No floor roll calls are recorded yet.</p>
            ) : (
              <div className="scroll-x">
                <table role="table" className="t log">
                  <thead role="rowgroup">
                    <tr role="row">
                      <th role="columnheader">Date</th>
                      <th role="columnheader">Legislature</th>
                      <th role="columnheader">Bill</th>
                      <th role="columnheader">Motion</th>
                      <th role="columnheader" className="col-result">Result</th>
                      <th role="columnheader" className="col-bar">Aye and Nay</th>
                    </tr>
                  </thead>
                  <tbody role="rowgroup">
                    {votes.map((v) => {
                      // A roll call stored with official totals but no named casts shows the totals, as its vote page does.
                      const count = v.casts > 0 ? { aye: v.aye, nay: v.nay } : reportedTally(v.reportedCounts);
                      return (
                      <tr role="row" key={v.id}>
                        <td role="cell" className="nowrap">{formatDate(v.votedOn)}</td>
                        <td role="cell" className="nowrap">{nameOf(v.abbr)}</td>
                        <td role="cell" className="nowrap">
                          {v.billPath ? (
                            <Link className="bill-no" href={v.billPath}>
                              {v.billIdentifier}
                            </Link>
                          ) : null}
                        </td>
                        <td role="cell" className="log-main">
                          <Link href={`/votes/${v.id}`}>{v.motion}</Link>
                        </td>
                        <td role="cell" className="col-result nowrap">
                          {v.result ? (
                            <span className={v.result === "pass" ? "result-ok" : "result-bad"}>
                              {v.result === "pass" ? (v.motionKind === "amendment" ? "Adopted" : "Passed") : v.motionKind === "amendment" ? "Not adopted" : "Failed"}
                            </span>
                          ) : null}
                        </td>
                        <td role="cell" className="log-end">
                          <VoteBar small aye={count.aye} nay={count.nay} total={v.chamberSeats ?? count.aye + count.nay} />
                          <span className="note">
                            {count.aye} to {count.nay}
                          </span>
                        </td>
                      </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
            <p className="home-more">
              <Link className="k-quiet" href="/votes">
                Browse floor votes by legislature
              </Link>
            </p>
          </div>
        </section>
      </div>

      <Organizations signedIn={userId !== null} />
    </main>
  );
});
