// The panels of the legislature and Congress dashboards (spec section 7, "Public dashboards").
// Each one renders the figures the dashboard job stored; every count is a Fig link to the bills
// (or members) behind it, and PanelSection closes each panel with its source line.
import Link from "next/link";
import type { ReactNode } from "react";
import type { Chamber, Figure, Panel, PanelName } from "@/lib/data/dashboards";
import { formatDate, formatPercent } from "@/lib/format";
import { behindAmong, type BehindSource } from "@/lib/sources";
import { NotCurrent } from "./NotCurrent";
import { partyKey, partySuffix } from "@/lib/party";
import { PersonName } from "./PersonName";
import { soleChamber, stageLabel, TWO_CHAMBER_STAGES, type Stage } from "@/lib/stages";
import { COPY } from "@/lib/map/copy";
import { BarChart, billCount, DateText, Fig, PanelSection, partyPlural, showsOne, type BarRow } from "./Dashboard";
import { SeatBar, seatShares } from "./SeatBar";
import { BILL_TYPE_NOUNS, billListQuery, type BillTypeGroup } from "@/lib/map/billTypes";

/**
 * `scope`: the dashboard's legislature ("us", "dc", "wa"), for words that differ by scope.
 * `noParty`: why no member is in a major party (Nebraska is nonpartisan), from the makeup panel.
 * `billType`: the bill-type group the figures count (K-453), for the links into /bills.
 */
type Props = { panel: Panel | null; chambers: Chamber[]; scope?: string; noParty?: NoParty | null; billType?: BillTypeGroup };

export type NoParty = "nonpartisan" | "no_major_parties";

/**
 * Why party scores do not apply to a legislature, from its makeup figures (grp is the party): no
 * member has a party (Nebraska), or none is a Democrat or a Republican. Null otherwise, or with no
 * members loaded. The same test as the dashboard job's (maps.py).
 */
export function noPartyReason(makeup: Panel | null): NoParty | null {
  const seats = (makeup?.figures ?? []).filter((f) => f.measure === "seats" && f.grp !== "*");
  if (seats.length === 0) return null;
  if (seats.every((f) => !f.grp?.trim() || /non.?partisan/i.test(f.grp))) return "nonpartisan";
  return seats.some((f) => partyKey(f.grp) !== "ind") ? null : "no_major_parties";
}

const EMPTY = <p className="empty box">Nothing to count yet for this session.</p>;

function byChamber(figures: Figure[], chambers: Chamber[]): { chamber: Chamber; figures: Figure[] }[] {
  return chambers
    .map((chamber) => ({ chamber, figures: figures.filter((f) => f.chamberId === chamber.id) }))
    .filter((g) => g.figures.length > 0);
}

/** The seat facts the dashboard job stores per chamber (decision 0263). */
type ChamberControl = {
  majority: string | null;
  seats?: number | null;
  filled?: number;
  vacant?: number | null;
  needed?: number | null;
  delegates?: number;
};

/**
 * "Republicans hold a majority: 218 of 435 seats needed." With no stated total, the count is of
 * the seats filled, and the note says so.
 */
export function controlNote(
  majority: string | null,
  c: ChamberControl | undefined,
  num: (n: number) => ReactNode = (n) => String(n),
): ReactNode {
  const needed = c?.needed ?? null;
  const of =
    needed !== null && c?.seats ? (
      <>
        {" "}
        {num(needed)} of {num(c.seats)} seats make a majority.
      </>
    ) : null;
  if (majority)
    return (
      <>
        {partyPlural(majority)} hold a majority.{of}
      </>
    );
  return c?.seats ? <>No party holds a majority.{of}</> : "No party holds a majority of the seats filled.";
}

/** The chamber's seat chart on the People page, which draws every seat, the vacant ones too. */
export function seatChartHref(chamber: Chamber): string {
  const side = chamber.kind === "lower" ? "lower" : "upper";
  return `/people?leg=${chamber.id.split("-")[0]}${side === "upper" ? "&makeup=upper" : ""}`;
}

/** Seats by party in each chamber, with a bar in party colors, and which party holds a majority. */
/** The makeup panel states who holds power; a trifecta line would name a governor, a President, or
 * a Mayor Kestrel does not load, so the panel leaves it out (audit 2026-12-06, finding 25). */
export function MakeupPanel({ panel, chambers, noParty }: Props) {
  const control = (panel?.facts.control ?? {}) as Record<string, ChamberControl>;
  const groups = byChamber(panel?.figures ?? [], chambers);
  return (
    <PanelSection name="makeup" panel={panel}>
      {groups.length === 0 ? (
        <p className="empty box">No current members are loaded.</p>
      ) : (
        <div className="makeup dash-cols">
          {groups.map(({ chamber, figures }) => {
            const parties = figures.filter((f) => f.grp !== "*" && f.measure === "seats");
            const all = figures.find((f) => f.grp === "*" && f.measure === "seats");
            const delegates = figures.find((f) => f.measure === "delegates");
            const c = control[chamber.id];
            const majority = c?.majority ?? null;
            const stated = c?.seats ?? null;
            const shares = seatShares(parties);
            return (
              <div key={chamber.id} className="makeup-chamber">
                <h3>{chamber.name}</h3>
                {/* The bar in the box's padding, the table edge to edge under it (design spec section 4, "Containers"; K-321). */}
                <div className="box">
                  <div className="pad">
                    <SeatBar seats={parties} label={`${chamber.name}: seats by party`} showKey={false} />
                  </div>
                  <div className="scroll-x">
                    <table className="t">
                      <caption className="sr-only">{`${chamber.name}: seats by party`}</caption>
                      <thead>
                        <tr>
                          <th scope="col">Party</th>
                          <th scope="col" className="num">
                            Seats
                          </th>
                          <th scope="col" className="num">
                            Share
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {parties.map((f, i) => (
                          <tr key={f.id}>
                            <td className={partyKey(f.grp)}>{partyPlural(f.grp, f.value)}</td>
                            <td className="num">
                              <Fig f={f} />
                            </td>
                            <td className="num">
                              <Fig f={f}>{formatPercent(shares[i]!)}</Fig>
                            </td>
                          </tr>
                        ))}
                        {all ? (
                          <tr>
                            <td>{stated === null ? "Seats filled" : "Members sitting"}</td>
                            <td className="num">
                              <Fig f={all} />
                            </td>
                            <td />
                          </tr>
                        ) : null}
                        {stated !== null && c?.vacant ? (
                          <tr>
                            <td>Vacant</td>
                            <td className="num">
                              <Link href={seatChartHref(chamber)}>{c.vacant}</Link>
                            </td>
                            <td />
                          </tr>
                        ) : null}
                        {stated !== null ? (
                          <tr>
                            <td>Seats</td>
                            <td className="num">
                              <Link href={seatChartHref(chamber)}>{stated}</Link>
                            </td>
                            <td />
                          </tr>
                        ) : null}
                        {delegates ? (
                          <tr>
                            <td>Delegates (non-voting)</td>
                            <td className="num">
                              <Fig f={delegates} />
                            </td>
                            <td />
                          </tr>
                        ) : null}
                      </tbody>
                    </table>
                  </div>
                </div>
                {/* A nonpartisan unicameral (Nebraska) has no party to hold a majority, so the
                    note is left out rather than stating a meaningless threshold (audit
                    2026-12-06, finding 30). */}
                {noParty === "nonpartisan" ||
                (parties.length > 0 && parties.every((f) => /non.?partisan/i.test(f.grp))) ? null : (
                  <p className="note">
                    {controlNote(majority, c, (n) => (
                      <Link href={seatChartHref(chamber)}>{n}</Link>
                    ))}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </PanelSection>
  );
}

/** One naming pattern for sessions in a panel: an older feed's "2023-2024 Biennium" reads as the
 * current session's "2023-2024 Regular Session" (audit 2026-12-06, finding 25). */
export function sessionName(name: string): string {
  return name.replace(/\bBiennium\b/g, "Regular Session");
}

/** Bills introduced and passed so far, against the same day of earlier sessions. */
export function PacePanel({ panel, chambers }: Props) {
  const figures = panel?.figures ?? [];
  const through = panel?.facts.through as string | undefined;
  const cutoffs = (panel?.facts.cutoffs ?? {}) as Record<string, string>;
  const label = (f: Figure) =>
    cutoffs[f.grp] && f.ord > 1
      ? `${sessionName(f.label)}, through ${formatDate(cutoffs[f.grp])}`
      : sessionName(f.label ?? f.grp);
  const rows = (measure: string): BarRow[] =>
    figures.filter((f) => f.measure === measure).map((f) => ({ fig: f, label: label(f) }));
  return (
    <PanelSection
      name="pace"
      panel={panel}
      note={through ? <>Through <DateText d={through} />, against the same day of earlier sessions</> : undefined}
    >
      {figures.length === 0 ? (
        EMPTY
      ) : (
        <div className="pace">
          <div>
            <h3>Introduced</h3>
            <BarChart
              rows={rows("introduced")}
              billCount={billCount(panel!, null, "introduced")}
              caption="Bills introduced by this day of each session"
              valueHeading="Bills introduced"
            />
          </div>
          <div>
            <h3>Final passage</h3>
            <BarChart
              rows={rows("passed")}
              billCount={billCount(panel!, null, "passed")}
              caption={`Bills that passed ${soleChamber(chambers) ? `the ${soleChamber(chambers)}` : "both chambers"} by this day of each session`}
              valueHeading="Bills passed"
            />
          </div>
        </div>
      )}
    </PanelSection>
  );
}

/** Topics (decision 0066 word lists): bills by topic, and each topic's change in share of all bills
 * against the same day of the session before, with its bills acted on this week (decision 0070). */
export function TopicsPanel({ panel, billType = "all" }: Props) {
  const figures = panel?.figures ?? [];
  const priorSession = panel?.facts.priorSession as string | null | undefined;
  const priorThrough = panel?.facts.priorThrough as string | null | undefined;
  const topics = [...new Set(figures.map((f) => f.grp))];
  const get = (grp: string, measure: string) => figures.find((f) => f.grp === grp && f.measure === measure);
  const bills = figures.filter((f) => f.measure === "bills" && f.value > 0);
  // The trend table leaves out a topic with nothing to show: a change in share that is missing
  // (no earlier session to compare) or rounds to 0.0 points, and no bill acted on this week
  // (design spec section 10, F-28).
  const trend = topics.filter(
    (t) => Math.round((get(t, "share_change")?.value ?? 0) * 10) !== 0 || (get(t, "acted_7d")?.value ?? 0) > 0,
  );
  // A column of zeros says nothing, so "Acted on in the last week" shows only when some topic moved
  // (audit 2026-12-06, finding 25).
  const anyActed = trend.some((t) => (get(t, "acted_7d")?.value ?? 0) > 0);
  // The topic's bills in this session, as counted here (not every session of the legislature).
  const topicHref = (t: string) =>
    `/bills?state=${panel?.scope}${panel?.sessionIdentifier ? `&session=${encodeURIComponent(panel.sessionIdentifier)}` : ""}&topic=${t}${billListQuery(billType)}`;
  return (
    <PanelSection name="topics" panel={panel} note="A bill counts under every topic its title and subjects match">
      {figures.length === 0 ? (
        <p className="empty box">No bills this session match a topic yet.</p>
      ) : (
        <>
          <BarChart
            rows={bills.map((f) => ({ fig: f, label: f.label, href: topicHref(f.grp) }))}
            billCount={billCount(panel!, null, "bills")}
            caption="Bills this session, by topic"
            valueHeading="Bills"
          />
          {trend.length > 0 ? (
            <>
              <h3>Trend</h3>
              <div className="box scroll-x">
                <table className="t" data-topic-trend="">
                  <caption className="sr-only">Each topic&apos;s change in share of all bills, and its bills acted on this week</caption>
                  <thead>
                    <tr>
                      <th scope="col">Topic</th>
                      <th scope="col" className="num">
                        Change in share of bills
                      </th>
                      {anyActed ? (
                        <th scope="col" className="num">
                          Acted on in the last week
                        </th>
                      ) : null}
                    </tr>
                  </thead>
                  <tbody>
                    {trend.map((t) => {
                      const change = get(t, "share_change");
                      const recent = get(t, "acted_7d");
                      const label = (change ?? recent ?? get(t, "bills"))!.label;
                      return (
                        <tr key={t}>
                          <td>
                            <Link href={topicHref(t)}>{label}</Link>
                          </td>
                          <td className="num">{change ? <Fig f={change} /> : <span className="muted">None</span>}</td>
                          {anyActed ? <td className="num">{recent ? <Fig f={recent} /> : null}</td> : null}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          ) : null}
          <p className="note">
            {priorSession ? (
              <>
                Change in percentage points of this session&apos;s bills, compared with{" "}
                <span data-label="">{priorSession}</span>
                {priorThrough ? (
                  <>
                    {" "}
                    through <DateText d={priorThrough} />
                  </>
                ) : null}
                .
              </>
            ) : (
              "No comparable earlier session is recorded, so no change is shown."
            )}
          </p>
        </>
      )}
    </PanelSection>
  );
}

/** Figures grouped by chamber, then the ones with no chamber under `nullTitle`. */
function groups(figures: Figure[], chambers: Chamber[], nullTitle: string): { key: string; title: string; chamberId: string | null; figures: Figure[] }[] {
  const out = byChamber(figures, chambers).map((g) => ({
    key: g.chamber.id,
    title: g.chamber.name,
    chamberId: g.chamber.id as string | null,
    figures: g.figures,
  }));
  const none = figures.filter((f) => f.chamberId === null);
  if (none.length > 0) out.push({ key: "none", title: nullTitle, chamberId: null, figures: none });
  return out;
}

const NO_SPONSORS = (
  <p className="empty box">
    Sponsor records are not available for this session yet.
  </p>
);

/** Where bills stop: bills by the furthest stage reached, and each committee's referrals and how
 * many it reported out (decision 0070). */
export function BottlenecksPanel({ panel, chambers }: Props) {
  const figures = panel?.figures ?? [];
  const stages = figures.filter((f) => f.measure === "bills");
  const committees = figures.filter((f) => f.measure !== "bills");
  const abbr = panel?.scope;
  // One chamber: no stage names a second chamber, and final passage reads "Passed the Council".
  const sole = soleChamber(chambers);
  const shown = (fs: Figure[]) => (sole ? fs.filter((f) => !TWO_CHAMBER_STAGES.includes(f.grp as Stage) || f.value > 0) : fs);
  return (
    <PanelSection name="bottlenecks" panel={panel} note="This session's bills, by chamber of origin">
      {figures.length === 0 ? (
        EMPTY
      ) : (
        <>
          {stages.length > 0 ? (
          <div className="dash-cols">
          {groups(stages, chambers, "Bills with no chamber of origin").map((g) => (
            <div key={g.key}>
              <h3>{`${g.title}: furthest stage reached`}</h3>
              <BarChart
                rows={shown(g.figures).map((f) => ({ fig: f, label: stageLabel(f.grp as Stage, abbr, sole) }))}
                billCount={billCount(panel!, g.chamberId, "bills")}
                caption={`${g.title}: bills by the furthest stage reached`}
                valueHeading="Bills"
              />
            </div>
          ))}
          </div>
          ) : null}
          {committees.length > 0 ? (
          <div className="dash-cols">
          {groups(committees, chambers, "Joint committees").map((g) => {
            const ids = [...new Set(g.figures.map((f) => f.grp))];
            const get = (id: string, m: string) => g.figures.find((f) => f.grp === id && f.measure === m);
            return (
              <div key={`c-${g.key}`}>
                <h3>{/committees$/i.test(g.title) ? g.title : `${g.title}: committees`}</h3>
                <div className="box scroll-x">
                  <table className="t" data-committee-flow="">
                    <caption className="sr-only">{`${g.title}: bills referred to each committee and reported out`}</caption>
                    <thead>
                      <tr>
                        <th scope="col">Committee</th>
                        <th scope="col" className="num">
                          Referred
                        </th>
                        <th scope="col" className="num">
                          Reported out
                        </th>
                        <th scope="col" className="num">
                          Share reported
                        </th>
                        <th scope="col" className="num">
                          Still in committee
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {ids.map((id) => {
                        const cells = ["referred", "reported", "reported_share", "waiting"].map((m) => get(id, m));
                        return (
                          <tr key={id}>
                            <td data-label="">
                              <Link className="person-link" href={`/committees/${id}`}>
                                {cells.find(Boolean)!.label}
                              </Link>
                            </td>
                            {cells.map((f, i) => (
                              <td key={i} className="num">
                                {f ? <Fig f={f} /> : null}
                              </td>
                            ))}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            );
          })}
          </div>
          ) : null}
          {committees.length > 0 ? (
            <p className="note">
              A committee reports a bill out when the bill has a committee report or a floor passage in the
              committee&apos;s chamber after the referral. The committees with the most referrals are listed.
            </p>
          ) : null}
        </>
      )}
    </PanelSection>
  );
}

/** Median days from introduction to the first passage in the chamber of origin (decision 0070). */
export function PassageTimePanel({ panel, chambers }: Props) {
  const figures = panel?.figures ?? [];
  const order = [...chambers.map((c) => c.id), null];
  const rows = order
    .map((id) => ({
      id,
      days: figures.find((f) => f.chamberId === id && f.measure === "median_days"),
      passed: figures.find((f) => f.chamberId === id && f.measure === "passed"),
    }))
    .filter((r) => r.days || r.passed);
  return (
    <PanelSection name="passage_time" panel={panel} note="Bills this session that passed their first chamber">
      {rows.length === 0 ? (
        <p className="empty box">No bill this session has passed its first chamber yet.</p>
      ) : (
        <div className="box scroll-x">
          <table className="t">
            <caption className="sr-only">Median days from introduction to passing the first chamber</caption>
            <thead>
              <tr>
                <th scope="col">Chamber of origin</th>
                <th scope="col" className="num">
                  Median days to pass
                </th>
                <th scope="col" className="num">
                  Bills that passed
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id ?? "all"}>
                  <td data-label="">{(r.days ?? r.passed)!.label}</td>
                  <td className="num">{r.days ? <Fig f={r.days} /> : null}</td>
                  <td className="num">{r.passed ? <Fig f={r.passed} /> : null}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </PanelSection>
  );
}

type People = Record<string, { party: string | null; district: string | null }>;

/** A member's name, linked, with a party suffix in party color. */
function Member({ id, name, people }: { id: string; name: string; people: People }) {
  const p = people[id];
  return (
    <td data-label="">
      <PersonName id={id} name={name} party={p?.party ?? null} district={p?.district ?? null} />
    </td>
  );
}

/** Each member's bills as prime sponsor and the share that passed their chamber, with the
 * leader in each topic (decision 0070). */
export function SponsorSuccessPanel({ panel, chambers }: Props) {
  const figures = panel?.figures ?? [];
  const people = (panel?.facts.people ?? {}) as People;
  const topicNames = (panel?.facts.topics ?? {}) as Record<string, string>;
  const members = figures.filter((f) => !f.grp.includes("|"));
  const leaders = figures.filter((f) => f.grp.includes("|"));
  const leaderKeys = [...new Set(leaders.map((f) => f.grp))];
  return (
    <PanelSection name="sponsor_success" panel={panel} note="Members with five or more bills as prime sponsor">
      {figures.length === 0 ? (
        NO_SPONSORS
      ) : (
        <>
          {members.length > 0 ? (
          <div className="dash-cols">
          {byChamber(members, chambers).map(({ chamber, figures: fs }) => {
            const ids = [...new Set(fs.map((f) => f.grp))];
            const get = (id: string, m: string) => fs.find((f) => f.grp === id && f.measure === m);
            return (
              <div key={chamber.id}>
                <h3>{chamber.name}</h3>
                <div className="box scroll-x">
                  <table className="t">
                    <caption className="sr-only">{`${chamber.name}: share of each member's bills that passed their chamber`}</caption>
                    <thead>
                      <tr>
                        <th scope="col">Member</th>
                        <th scope="col" className="num">
                          Passed their chamber
                        </th>
                        <th scope="col" className="num">
                          Bills sponsored
                        </th>
                        <th scope="col" className="num">
                          Enacted
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {ids.map((id) => {
                        const cells = ["passed_share", "sponsored", "enacted"].map((m) => get(id, m));
                        return (
                          <tr key={id}>
                            <Member id={id} name={cells.find(Boolean)!.label} people={people} />
                            {cells.map((f, i) => (
                              <td key={i} className="num">
                                {f ? <Fig f={f} /> : null}
                              </td>
                            ))}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            );
          })}
          </div>
          ) : null}
          {leaderKeys.length > 0 ? (
            <>
              <h3>Leader in each topic</h3>
              <div className="box scroll-x">
                <table className="t" data-topic-leaders="">
                  <caption className="sr-only">The member whose bills on each topic passed most often</caption>
                  <thead>
                    <tr>
                      <th scope="col">Topic</th>
                      <th scope="col">Member</th>
                      <th scope="col" className="num">
                        Passed their chamber
                      </th>
                      <th scope="col" className="num">
                        Bills on the topic
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {leaderKeys.map((k) => {
                      const [topic, id] = k.split("|") as [string, string];
                      const share = leaders.find((f) => f.grp === k && f.measure === "passed_share");
                      const n = leaders.find((f) => f.grp === k && f.measure === "sponsored");
                      return (
                        <tr key={k}>
                          <td>{topicNames[topic] ?? topic}</td>
                          <Member id={id} name={(share ?? n)!.label} people={people} />
                          <td className="num">{share ? <Fig f={share} /> : null}</td>
                          <td className="num">{n ? <Fig f={n} /> : null}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          ) : null}
          <p className="note">
            A bill counts as passed once it passed its chamber of origin or went further. A topic leader needs three or
            more bills on the topic.
          </p>
        </>
      )}
    </PanelSection>
  );
}

/** Bills with two or more matched sponsors, and the share with sponsors from both major parties
 * (decision 0070). */
export function BipartisanPanel({ panel, chambers, noParty }: Props) {
  const figures = panel?.figures ?? [];
  const people = (panel?.facts.people ?? {}) as People;
  const totals = figures.filter((f) => f.grp === "*");
  const members = figures.filter((f) => f.grp !== "*");
  // With one chamber the all-chambers row would repeat it (decision 0406).
  const order = soleChamber(chambers) ? chambers.map((c) => c.id) : [...chambers.map((c) => c.id), null];
  const rows = order
    .map((id) => ({
      id,
      share: totals.find((f) => f.chamberId === id && f.measure === "bipartisan_share"),
      multi: totals.find((f) => f.chamberId === id && f.measure === "multi_sponsor"),
    }))
    .filter((r) => r.share || r.multi);
  return (
    <PanelSection name="bipartisan" panel={panel} note="Party on the day each bill was introduced">
      {figures.length === 0 ? (
        noParty ? (
          // The sponsors are loaded; the share does not apply (the map's reason, decision 0406).
          <p className="empty box" data-no-party="">
            {COPY.blank.reasons[`${noParty}_cosponsor`]}
          </p>
        ) : (
          NO_SPONSORS
        )
      ) : (
        <>
          <div className="box scroll-x">
            <table className="t">
              <caption className="sr-only">Share of bills with sponsors from both major parties</caption>
              <thead>
                <tr>
                  <th scope="col">Chamber of origin</th>
                  <th scope="col" className="num">
                    Bipartisan share
                  </th>
                  <th scope="col" className="num">
                    Bills with two or more sponsors
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id ?? "all"}>
                    <td data-label="">{(r.share ?? r.multi)!.label}</td>
                    <td className="num">{r.share ? <Fig f={r.share} /> : null}</td>
                    <td className="num">{r.multi ? <Fig f={r.multi} /> : null}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {members.length > 0 ? (
          <div className="dash-cols">
          {byChamber(members, chambers).map(({ chamber, figures: fs }) => {
            const ids = [...new Set(fs.map((f) => f.grp))];
            const get = (id: string, m: string) => fs.find((f) => f.grp === id && f.measure === m);
            return (
              <div key={chamber.id}>
                <h3>{`${chamber.name}: prime sponsors`}</h3>
                <div className="box scroll-x">
                  <table className="t">
                    <caption className="sr-only">{`${chamber.name}: share of each member's bills with sponsors from both parties`}</caption>
                    <thead>
                      <tr>
                        <th scope="col">Member</th>
                        <th scope="col" className="num">
                          Bipartisan share
                        </th>
                        <th scope="col" className="num">
                          Bills with two or more sponsors
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {ids.map((id) => {
                        const cells = ["bipartisan_share", "multi_sponsor"].map((m) => get(id, m));
                        return (
                          <tr key={id}>
                            <Member id={id} name={cells.find(Boolean)!.label} people={people} />
                            {cells.map((f, i) => (
                              <td key={i} className="num">
                                {f ? <Fig f={f} /> : null}
                              </td>
                            ))}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            );
          })}
          </div>
          ) : null}
          <p className="note">
            Counts only sponsors linked to member records. A bill is bipartisan when its sponsors include both a Democrat and a
            Republican.
          </p>
        </>
      )}
    </PanelSection>
  );
}

export function SponsorsPanel({ panel, chambers }: Props) {
  const people = (panel?.facts.people ?? {}) as Record<string, { party: string | null; district: string | null }>;
  const groups = byChamber(panel?.figures ?? [], chambers);
  return (
    <PanelSection name="sponsors" panel={panel} note="Bills as prime sponsor">
      {groups.length === 0 ? (
        EMPTY
      ) : (
        <div className="dash-cols">
          {groups.map(({ chamber, figures }) => (
            <div key={chamber.id}>
              <h3>{chamber.name}</h3>
              <BarChart
                rows={figures.map((f) => {
                  const p = people[f.grp];
                  const text = partySuffix(p?.party, p?.district);
                  return {
                    fig: f,
                    label: f.label,
                    href: `/people/${f.grp}`,
                    suffix: text ? { text, party: p?.party ?? null } : undefined,
                  };
                })}
                billCount={billCount(panel!, chamber.id, "sponsored")}
                caption={`${chamber.name}: bills this session as prime sponsor`}
                valueHeading="Bills sponsored"
              />
            </div>
          ))}
        </div>
      )}
    </PanelSection>
  );
}

export function CommitteesPanel({ panel, chambers }: Props) {
  const figures = panel?.figures ?? [];
  const groups = byChamber(figures, chambers);
  const joint = figures.filter((f) => f.chamberId === null);
  const chart = (title: string, chamberId: string | null, fs: Figure[]) => (
    <div key={chamberId ?? "joint"}>
      <h3>{title}</h3>
      <BarChart
        rows={fs.map((f) => ({ fig: f, label: f.label, href: `/committees/${f.grp}`, entity: true }))}
        billCount={billCount(panel!, chamberId, "bills")}
        caption={`${title}: bills each committee acted on this session`}
        valueHeading="Bills"
      />
    </div>
  );
  return (
    <PanelSection name="committees" panel={panel} note="Bills each committee acted on">
      {figures.length === 0 ? (
        EMPTY
      ) : (
        <div className="dash-cols">
          {groups.map(({ chamber, figures: fs }) => chart(chamber.name, chamber.id, fs))}
          {joint.length > 0 ? chart("Joint committees", null, joint) : null}
        </div>
      )}
    </PanelSection>
  );
}

/** Party unity (spec section 15): a table, since each row has two numbers. */
export function UnityPanel({ panel, chambers }: Props) {
  const groups = byChamber(panel?.figures ?? [], chambers);
  return (
    <PanelSection
      name="unity"
      panel={panel}
      note="Floor roll calls where a party's majority voted one way"
    >
      {groups.length === 0 ? (
        <p className="empty box">No floor roll calls are recorded for this session yet.</p>
      ) : (
        <div className="dash-cols">
        {groups.map(({ chamber, figures }) => {
          const parties = [...new Set(figures.map((f) => f.grp))];
          return (
            <div key={chamber.id}>
              <h3>{chamber.name}</h3>
              <div className="box scroll-x">
                <table className="t">
                  <caption className="sr-only">{`${chamber.name}: party unity`}</caption>
                  <thead>
                    <tr>
                      <th scope="col">Party</th>
                      <th scope="col" className="num">
                        Average unity
                      </th>
                      <th scope="col" className="num">
                        Roll calls counted
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {parties.map((party) => {
                      const u = figures.find((f) => f.grp === party && f.measure === "unity");
                      const n = figures.find((f) => f.grp === party && f.measure === "unity_votes");
                      return (
                        <tr key={party}>
                          <td className={partyKey(party)}>{partyPlural(party)}</td>
                          <td className="num">{u ? <Fig f={u} /> : null}</td>
                          <td className="num">{n ? <Fig f={n} /> : null}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          );
        })}
        </div>
      )}
      {groups.length > 0 ? (
        <p className="note">
          A member&apos;s unity is the share of roll calls in which they voted with their party&apos;s majority, among
          those where they voted Aye or Nay. A tie within the party counts as no majority.
        </p>
      ) : null}
    </PanelSection>
  );
}

/** The legislature's session in one sentence of linked figures (the national map's line). */
export function SummaryPanel({ panel, billType = "all" }: Props) {
  const [one, many] = BILL_TYPE_NOUNS[billType];
  const by = new Map((panel?.figures ?? []).map((f) => [f.measure, f]));
  // Only the sources this panel counts from, each with its own last read (UI test F-26, N-09).
  const notCurrent = panel ? behindAmong(panel.facts.notCurrent as BehindSource[] | undefined, panel.sources) : [];
  const intro = by.get("introduced");
  const enacted = by.get("enacted");
  const rate = by.get("enactment_rate");
  const recent = by.get("acted_7d");
  const pace = by.get("actions_per_week");
  const days = by.get("median_days");
  const bipartisan = by.get("bipartisan_share");
  const multi = by.get("multi_sponsor");
  const topic = by.get("top_topic");
  return (
    <PanelSection name="summary" panel={panel}>
      {notCurrent.length > 0 ? (
        <p className="source" data-not-current="">
          <NotCurrent behind={notCurrent} timeZone={panel?.timeZone} />
        </p>
      ) : null}
      {!intro ? (
        <p className="empty box">No {many} are recorded for this legislature yet.</p>
      ) : (
        <>
          {/* The State board's three figures (K-378), then the rest of the line under them. */}
          <div className="k-three">
            <div className="k-stat">
              <b>
                <Fig f={intro} />
              </b>{" "}
              <span>{showsOne(intro) ? one : many} this session</span>
            </div>
            {enacted ? (
              <div className="k-stat">
                <b>
                  <Fig f={enacted} />
                </b>{" "}
                <span>enacted{rate ? <> (<Fig f={rate} />)</> : null}</span>
              </div>
            ) : null}
            {recent ? (
              <div className="k-stat">
                <b>
                  <Fig f={recent} />
                </b>{" "}
                <span>acted on in the last seven days</span>
              </div>
            ) : null}
          </div>
          {pace || days || (bipartisan && multi) || topic ? (
            <p className="figures-line">
              {pace ? (
                <>
                  <Fig f={pace} /> {showsOne(pace) ? "action" : "actions"} a week over the last four weeks, across all sessions.
                </>
              ) : null}
              {days ? (
                <>
                  {pace ? " " : null}
                  Bills that passed their first chamber took a median of <Fig f={days} /> {showsOne(days) ? "day" : "days"}.
                </>
              ) : null}
              {bipartisan && multi ? (
                <>
                  {pace || days ? " " : null}
                  <Fig f={bipartisan} /> of the <Fig f={multi} /> {showsOne(multi) ? "bill" : "bills"} with two or more sponsors are bipartisan.
                </>
              ) : null}
              {topic ? (
                <>
                  {pace || days || (bipartisan && multi) ? " " : null}
                  Rising topic: {topic.label}, <Fig f={topic} /> in share of bills compared with the prior session.
                </>
              ) : null}
            </p>
          ) : null}
        </>
      )}
    </PanelSection>
  );
}

/** The State board's words for the lede under a dashboard's title (K-378, decision 0449), by Neon
 * (Gemini), applied verbatim. */
export const DASHBOARD_COPY = {
  billsAndResolutions: "bills and resolutions",
  enacted: "enacted",
  holdBoth: "hold both chambers",
} as const;

/**
 * The lede under a dashboard's title, from the panels the page already read: "2,692 bills and
 * resolutions, 102 enacted; Republicans hold both chambers." Each count links to its bills. The
 * party clause shows only when one party holds the majority in both chambers of a two-chamber
 * legislature. The board's vetoed count is left out: the job stores vetoed bills by chamber of
 * origin, so no one list stands behind the total (decision 0449).
 */
export function DashboardLede({ summary, makeup, chambers }: { summary: Panel | null; makeup: Panel | null; chambers: Chamber[] }) {
  const by = new Map((summary?.figures ?? []).map((f) => [f.measure, f]));
  const intro = by.get("introduced");
  if (!intro) return null;
  const enacted = by.get("enacted");
  const control = (makeup?.facts.control ?? {}) as Record<string, ChamberControl>;
  const majorities = chambers.map((c) => control[c.id]?.majority ?? null);
  const both = chambers.length === 2 && majorities[0] && majorities.every((m) => m === majorities[0]) ? majorities[0] : null;
  return (
    <p className="k-lede">
      <Fig f={intro} /> {DASHBOARD_COPY.billsAndResolutions}
      {enacted ? (
        <>
          , <Fig f={enacted} /> {DASHBOARD_COPY.enacted}
        </>
      ) : null}
      {both ? (
        <>
          ; {partyPlural(both)} {DASHBOARD_COPY.holdBoth}
        </>
      ) : null}
      .
    </p>
  );
}

export const PANEL_COMPONENTS: Record<Exclude<PanelName, "district_map">, (p: Props) => ReactNode> = {
  makeup: MakeupPanel,
  pace: PacePanel,
  topics: TopicsPanel,
  bottlenecks: BottlenecksPanel,
  passage_time: PassageTimePanel,
  sponsor_success: SponsorSuccessPanel,
  bipartisan: BipartisanPanel,
  sponsors: SponsorsPanel,
  committees: CommitteesPanel,
  unity: UnityPanel,
  summary: SummaryPanel,
};
