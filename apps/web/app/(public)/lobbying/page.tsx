// Public lobbying (K-939, decision 0840): one jurisdiction's lobbying at a time, for one period: the
// totals, the largest spenders, what changed, and the issues lobbied most. K-972 (decision 0869) lays
// it out as the other law pages are: title and one line, the search across the top, the Filters rail
// on the left (Jurisdiction, Period, Issue), and on the right the result sentence, quick links, the
// figures, the spenders table with the shared pager, then what changed and the issues. Every choice
// is in the address (j, period, issue, q, page), so it survives paging and Back. With no jurisdiction
// chosen it shows every place (AllLobbying.tsx, K-1049). The page reads one
// shared entry of the rollup tables (rule 25), the same for every reader.
//
// Federal and Washington figures are never added together: they measure different things over
// different periods (a quarter's LD-2 income or expenses against a year of L-2 reports).
import type { Metadata } from "next";
import Link from "next/link";
import * as route from "@/lib/route";
import { nameCase } from "@/lib/nameCase";
import { PageShell } from "@/components/PageShell";
import { Pager } from "@/components/Pager";
import { LobbyFilters } from "@/components/lobbying/LobbyFilters";
import { LdaNotice, LobbySource, money } from "@/components/lobbying/LobbySource";
import { OneReport } from "@/components/lobbying/OneReport";
import { formatCount, formatDate, plural } from "@/lib/format";
import { rangeSummary, withQuery } from "@/lib/paging";
import { pageParam } from "@/lib/params";
import { AllLobbying } from "./AllLobbying";
import { loadLobbyOverview } from "@/lib/data/lobbyingLoads";
import { localDay } from "@/lib/data/rulesKinds";
import {
  ALL_PLACES,
  LOBBY_CSV_CAP,
  LOBBY_PAGE_SIZE,
  HALF_YEAR_NOTE,
  BILLS_NOT_COUNTED,
  LOBBY_PLACES,
  NO_ORG_AMOUNTS,
  amountNote,
  bareWords,
  amountWords,
  basisWords,
  billCountWords,
  comparableAfter,
  comparesBothYears,
  comparedThrough,
  filerNouns,
  filingCalendar,
  hasYearBefore,
  partYearNote,
  filingDueOn,
  filingLabel,
  nextDue,
  noBillsNote,
  openYearNote,
  reportedThrough,
  countNouns,
  reportNouns,
  reportsInParts,
  wholeSpendingYear,
  orgHref,
  periodLabel,
  periodParam,
  listedByFilers,
  lobbyHref,
  periodSlug,
  placeList,
  pagePlace,
  spendingNotes,
  rangeTotalLabel,
  totalLabel,
  textParam,
  type LobbyFilters as Filters,
  type Overview,
} from "@/lib/data/lobbyingPublic";

export const dynamic = "force-dynamic";

const PATH = "/lobbying";
type Search = Record<string, string | string[] | undefined>;

function filtersOf(sp: Search, place: string): Filters {
  return {
    place,
    period: periodParam(place, sp.period),
    q: textParam(sp.q),
    issue: textParam(sp.issue, 200),
    page: pageParam(sp.page),
  };
}

const titleOf = (abbr: string, name: string) => (abbr === "us" ? "Federal lobbying" : `${name} lobbying`);

/**
 * The overview for the address, or null for every place: when none is chosen, or the address names one
 * with no lobbying data (a junk `j`). That read is a miss, which the cache never stores (decision 0471).
 */
async function load(sp: Search): Promise<{ f: Filters; data: Overview } | null> {
  const place = pagePlace(sp);
  if (place === ALL_PLACES) return null;
  const f = filtersOf(sp, place);
  const data = await loadLobbyOverview(JSON.stringify(f));
  return data ? { f, data } : null;
}

export async function generateMetadata({ searchParams }: { searchParams: Promise<Search> }): Promise<Metadata> {
  const found = await load(await searchParams);
  if (!found) return { title: "Lobbying", description: "Who reports lobbying to each legislature Kestrel reads, and what their reports say." };
  const { data } = found;
  return {
    title: titleOf(data.place.abbr, data.place.name),
    description: `Who reports lobbying in ${placeList(data.places)}, and what their reports say.`,
  };
}

/** The address of this page with the filters, less or plus some (the period only when chosen). */
function href(f: Filters, period: string | null, change: Record<string, string | null> = {}): string {
  return lobbyHref({ place: f.place, period: period && f.period ? period : null, issue: f.issue, q: f.q }, change);
}

const monthOf = (day: string): string => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-US", { month: "long", timeZone: "UTC" });

/** "Q3 2026 against Q2 2026", "January to October 2026 against the same months of 2025". */
function changeBasis(place: string, start: string, through: string, basis: string): string {
  if (basis === "quarter") {
    const d = new Date(`${start}T00:00:00Z`);
    d.setUTCMonth(d.getUTCMonth() - 3);
    return `${periodLabel(place, start)} against ${periodLabel(place, d.toISOString().slice(0, 10))}`;
  }
  const year = Number(start.slice(0, 4));
  const month = monthOf(comparedThrough(place, through));
  // A yearly total (Maryland's) covers its whole year, whatever month its newest registration starts in.
  if (month === "December" || filingCalendar(place).unit === "year") return `${year} against ${year - 1}`;
  return `January to ${month} ${year} against the same months of ${year - 1}`;
}

/**
 * Said on a period whose reports are still due, from the filing calendar. A period with no deadline
 * passed yet says reports are still coming in; a monthly source's year under way says so and when
 * the next month's reports are due.
 */
function dueNote(place: string, p: { start: string; end: string; started: boolean }, today: string): string {
  const open = openYearNote(place, periodLabel(place, p.start), formatDate(p.end));
  if (open) return open;
  const next = nextDue(place, p.start, p.end, today);
  if (reportsInParts(place) && p.started && next) {
    return `${periodLabel(place, p.start)} is still in progress. The next reports, for ${next.label}, are due by ${formatDate(next.due)}. These totals can still grow.`;
  }
  return `Reports are still coming in for this period. They are due by ${formatDate(filingDueOn(place, p.end))}, so these totals can still grow.`;
}

/**
 * Which months a year-to-date comparison holds, and what it leaves out: the months after the
 * last one with reports are not in it, and a last month whose reports are not all due yet can
 * still grow.
 */
function monthsNote(place: string, last: string, end: string, today: string): string {
  const through = comparedThrough(place, last);
  const month = monthOf(through);
  const parts: string[] = [];
  if (through.slice(0, 7) < end.slice(0, 7)) parts.push(`Reports for the months after ${month} are not in this comparison.`);
  const due = filingDueOn(place, reportedThrough(place, through));
  if (due >= today) parts.push(`${filingCalendar(place).unit === "quarter" ? filingLabel(place, through) : month}'s reports are not all due until ${formatDate(due)}, so its figures can still grow.`);
  return parts.join(" ");
}

export default route.public(async function LobbyingPage({ searchParams }: { searchParams: Promise<Search> }) {
  const sp = await searchParams;
  const found = await load(sp);
  if (!found) return <AllLobbying q={textParam(sp.q)} />;
  const { f, data } = found;
  const place = data.place.abbr;
  const name = data.place.name;
  const p = data.period;
  const filtered = Boolean(f.q || f.issue);
  const pages = Math.max(1, Math.ceil(data.total / LOBBY_PAGE_SIZE));
  const pageHref = (n: number) => (p ? href(f, p.start, { page: n > 1 ? String(n) : null }) : PATH) + "#spenders";
  const csvHref = p
    ? withQuery("/lobbying/csv", {}, {
        j: place,
        period: periodSlug(place, p.start),
        issue: f.issue,
        q: f.q,
      })
    : null;
  const first = (data.page - 1) * LOBBY_PAGE_SIZE + 1;
  const issueLabel = p?.issues.find((i) => i.code === f.issue)?.label ?? f.issue;
  const federal = place === "us";
  const calendar = filingCalendar(place);
  // The place's local day, as the read took it (it is in the cache key).
  const today = localDay(calendar.zone);
  const readAt = p?.readAt ?? data.readAt;
  // What changed compares a period with the one before: only once the period is done, or, for a
  // monthly source, once it is under way (it compares the same months of both years).
  // It compares exact amounts, so a place of ranges or registrations has none to compare.
  // Nor has one whose amounts are never an organization's, or a year known only in part (K-1005).
  const wholeYears = wholeSpendingYear(place, p?.spendThrough) && wholeSpendingYear(place, p?.priorThrough);
  // Nor has the first year held of a place that never compares an amount with nothing (K-1022).
  const hasBefore = !comparesBothYears(place) || Boolean(p && data.periods.some((q) => q.start < p.start));
  const showChanges = Boolean(p && data.amounts === "exact" && !NO_ORG_AMOUNTS.has(place) && wholeYears && hasBefore && (p.complete || (p.started && reportsInParts(place))) && (p.changes?.basis !== "year-to-date" || hasYearBefore(data.periods.map((x) => x.start), p.start)));
  const partYear = p ? partYearNote(place, p.complete, p.changes?.through) : null;
  // A quarter still coming in would be set against a whole one (K-995).
  const comparesAfter = p?.changes?.basis === "year-to-date" ? comparableAfter(place, p.changes.through, today) : null;
  const nouns = filerNouns(place);
  const adapter = data.place.adapter;
  // What the place's reports hold, from its own totals (K-978): exact amounts, ranges or neither, and
  // whether any names a bill. A column that would be empty for every row is left out.
  const registrations = data.amounts === "none";
  const ranges = data.amounts === "range";
  const builtIn = place in LOBBY_PLACES;
  const namesBills = data.namesBills !== false;
  // A period of a session Kestrel does not hold (California's 2022) has no count of bills to show.
  const countsBills = namesBills && p?.bills !== null;
  const showIssues = builtIn || Boolean(p?.issues.length) || Boolean(f.issue);
  const bare = bareWords(place, name);
  // The list has no amounts, though the place's total may have one (Nevada: decision 0887).
  const byFilers = registrations || Boolean(p && listedByFilers(place, data.amounts, p.spend));
  const listHead = byFilers ? bare.listHead : "Largest spenders";
  const counted = reportNouns(place);
  // A place that says which organizations it has no amount for never counts one as nothing.
  const changeRows = (p?.changes?.rows ?? []).filter((c) => !comparesBothYears(place) || (c.now !== null && c.before !== null));
  // The list and this count are read together, so the figure over the list always matches it.
  const orgCount = !filtered && data.total > 0 ? data.total : (p?.orgs ?? 0);

  // The result sentence over the list, as the other law pages write theirs.
  const narrowed = `${issueLabel ? ` on ${issueLabel}` : ""}${f.q ? `${issueLabel ? "," : ""} named like “${f.q}”` : ""}`;
  const sayName = federal ? "federal" : name;
  const sentence = p
    ? registrations
      ? `${data.total === 0 ? "No organization" : plural(data.total, "organization")} ${bare.did} in ${name} in ${periodLabel(place, p.start)}${narrowed}.`
      : `${data.total === 0 ? "No organization" : plural(data.total, "organization")} reported lobbying in ${name} in ${periodLabel(place, p.start)}${narrowed}.`
    : `No totals for ${name} yet.`;
  // No totals: say only what the source table knows. A source that has been read may have reports
  // waiting to be added up, so none of these says there are none, or that there are some.
  const theirs = federal ? "the federal" : `${name}'s`;
  const emptyWords =
    data.source === "read"
      ? `Kestrel has read ${theirs} lobbying source, but its totals are not ready yet.`
      : data.source === "unread"
        ? `Kestrel has not finished reading ${theirs} lobbying reports yet.`
        : `No ${sayName} lobbying reports are on file yet.`;
  const clearHref = filtered && p ? href(f, p.start, { issue: null, q: null }) : null;

  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / Lobbying
        </>
      }
      title={titleOf(place, name)}
      meta={
        federal
          ? "Lobbying Disclosure Act reports filed with Congress, by quarter."
          : place === "wa"
            ? "Lobbyists' monthly L-2 reports to the Washington Public Disclosure Commission, by year."
            : `Lobbying ${registrations && bare.meta !== "reports" ? bare.meta : "reports filed"} in ${name}, by year.`
      }
    >
      <LobbyFilters
        place={place}
        places={data.places.map((x) => ({ value: x.abbr, label: x.name }))}
        period={p?.start ?? null}
        periodChosen={Boolean(f.period && p)}
        periods={data.periods.map((x) => ({ value: periodSlug(place, x.start), label: `${periodLabel(place, x.start)}${x.complete ? "" : " (in progress)"}` }))}
        periodValue={p ? periodSlug(place, p.start) : null}
        issue={f.issue}
        issues={[
          ...(f.issue && !p?.issues.some((i) => i.code === f.issue) ? [{ value: f.issue, label: f.issue }] : []),
          ...(p?.issues ?? []).map((i) => ({ value: i.code, label: i.label })),
        ]}
        q={f.q}
        sentence={sentence}
        clearHref={clearHref}
      >
        {p ? (
          <>
            <p className="note">
              Quick links: <a href="#spenders">{listHead}</a>
              {showChanges ? (
                <>
                  , <a href="#changes-h">What changed</a>
                </>
              ) : null}
              {showIssues ? (
                <>
                  , <a href="#issues-h">Issues lobbied most</a>
                </>
              ) : null}
            </p>
            <section className="section" aria-labelledby="totals-h">
              <div className="section-head">
                <h2 id="totals-h">{`${name}, ${periodLabel(place, p.start)}`}</h2>
                <LobbySource place={place} readAt={readAt} adapter={adapter} />
              </div>
              {p.complete ? null : (
                <p className="note" role="status">
                  {dueNote(place, p, today)}
                </p>
              )}
              {p.updating ? (
                <p className="note" role="status">
                  Newer reports are being added up. Until that is done, the list below can be ahead of these totals.
                </p>
              ) : null}
              <div className="lobby-figures">
                <p>
                  <b>{registrations ? bare.label : amountWords({ exact: p.spend, low: p.spendLow, high: p.spendHigh }, place === "md" ? "Not published yet" : "None reported")}</b>
                  <span>
                    {registrations
                      ? "No amounts are given"
                      : federal
                        ? "Spent on lobbying, each dollar once"
                        : ranges
                          ? rangeTotalLabel(place)
                          : totalLabel(place)}
                  </span>
                </p>
                <p>
                  <b>
                    <a href="#spenders">{formatCount(orgCount)}</a>
                  </b>
                  <span>{orgCount === 1 ? "Organization" : "Organizations"}</span>
                </p>
                {countsBills ? (
                  <p>
                    <b>{billCountWords(p.bills)}</b>
                    <span>{`${p.bills === 1 ? "Bill" : "Bills"} named in ${countNouns(place, "report").many}`}</span>
                  </p>
                ) : null}
              </div>
              {registrations ? <p className="note">{bare.note}</p> : null}
              {partYear ? <p className="note">{partYear}</p> : null}
              {countsBills ? null : <p className="note">{namesBills ? BILLS_NOT_COUNTED : noBillsNote([{ abbr: place, name: data.place.name }])}.</p>}
              {!registrations && p.noAmount && amountNote({ exact: p.spend, low: p.spendLow }, p.noAmount, place) ? <p className="note">{amountNote({ exact: p.spend, low: p.spendLow }, p.noAmount, place)}</p> : null}
              {!builtIn && data.amounts === "exact" ? (
                <p className="note">
                  {spendingNotes(place).total}
                  {p.spend !== null && !wholeSpendingYear(place, p.spendThrough) ? ` ${HALF_YEAR_NOTE} It is not compared with the year before.` : null}
                </p>
              ) : null}
              <p className="note">
                {plural(p.reports, registrations ? bare.report : counted.one, registrations ? undefined : counted.many)} from {plural(p.filers, nouns.one, nouns.many)}.{" "}
                {filtered ? "These figures are for the whole period, not for the filtered list below." : null}
              </p>
            </section>

            <section className="section" id="spenders" aria-labelledby="spenders-h">
              <div className="section-head">
                <h2 id="spenders-h">{listHead}</h2>
                <LobbySource place={place} readAt={readAt} adapter={adapter} />
              </div>
              {data.spenders.length === 0 ? (
                <p className="empty">
                  {data.total === 0 && filtered ? "No organization matches these filters." : byFilers ? bare.none : "No organization reported spending this period."}
                </p>
              ) : (
                <div className="scroll-x">
                  <table className={`t lobby-table stack${federal ? " lobby-fed" : ""}${nouns.head.length > 18 ? " lobby-wide" : ""}`}>
                    <thead>
                      <tr>
                        <th scope="col">Organization</th>
                        {byFilers ? null : (
                          <th scope="col" className="num">
                            Spending
                          </th>
                        )}
                        {federal ? <th scope="col" className="lobby-basis">Counted from</th> : null}
                        <th scope="col" className="num">
                          {nouns.head}
                        </th>
                        {countsBills ? (
                          <th scope="col" className="num">
                            Bills
                          </th>
                        ) : null}
                      </tr>
                    </thead>
                    <tbody>
                      {data.spenders.map((s, i) => (
                        <tr key={s.orgId}>
                          <td className="lobby-org">
                            <span className="lobby-rank">{formatCount(first + i)}.</span>
                            <Link href={orgHref(s.orgId)} prefetch={false}>
                              {nameCase(s.name)}
                            </Link>
                          </td>
                          {byFilers ? null : (
                            <td className="num" data-label="Spending">
                              {amountWords({ exact: s.spend, low: s.spendLow, high: s.spendHigh })}
                              {amountNote({ exact: s.spend, low: s.spendLow }, s.noAmount, place) ? (
                                <span className="note block">{amountNote({ exact: s.spend, low: s.spendLow }, s.noAmount, place)}</span>
                              ) : null}
                              <OneReport place={place} report={s.one} />
                            </td>
                          )}
                          {federal ? <td className="lobby-basis" data-label="Counted from">{basisWords(s.basis)}</td> : null}
                          <td className="num" data-label={nouns.head}>
                            {formatCount(s.filers)}
                          </td>
                          {countsBills ? (
                            <td className="num" data-label="Bills">
                              {s.bills ? <Link href={`${orgHref(s.orgId)}#bills`} prefetch={false}>{formatCount(s.bills)}</Link> : billCountWords(s.bills)}
                            </td>
                          ) : null}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <Pager
                summary={rangeSummary({ one: "Organization", many: "Organizations" }, first, data.spenders.length, data.total)}
                firstHref={pages > 1 ? (data.page > 1 ? pageHref(1) : null) : undefined}
                prevHref={pages > 1 ? (data.page > 1 ? pageHref(data.page - 1) : null) : undefined}
                nextHref={pages > 1 ? (data.page < pages ? pageHref(data.page + 1) : null) : undefined}
              />
              {csvHref && data.total > 0 ? (
                <p className="note">
                  <a href={csvHref} download>
                    Download this list as CSV
                  </a>
                  {data.total > LOBBY_CSV_CAP ? ` (the first ${formatCount(LOBBY_CSV_CAP)} of ${formatCount(data.total)} rows)` : ""}.
                </p>
              ) : null}
              <p className="note">
                {registrations || (byFilers && !NO_ORG_AMOUNTS.has(place))
                  ? bare.order
                  : ranges
                  ? "Pay is reported in ranges, so an organization's figure adds the low ends and the high ends of its reports. The list goes by the low end. “Or more” means that a report's range has no upper limit."
                  : !builtIn
                  ? spendingNotes(place).list
                  : federal
                  ? "An organization that files for itself reports its whole lobbying spend as expenses, outside firms included, so that figure stands alone. Otherwise its spending is the income its firms report. A firm paid by another firm is not counted again."
                  : "Spending is what lobbyists reported for the organization: compensation and expenses. A subcontracted lobbyist's pay is inside the firm's and is not counted twice. A lobbyist's own funds count toward the total, not toward an organization."}
              </p>
            </section>

            {showChanges ? (
            <section className="section" aria-labelledby="changes-h">
              <div className="section-head">
                <h2 id="changes-h">What changed</h2>
                {p.changes && !comparesAfter ? <span className="k-src">{changeBasis(place, p.start, p.changes.through, p.changes.basis)}</span> : null}
                <LobbySource place={place} readAt={readAt} adapter={adapter} />
              </div>
              {p.changes && p.changes.basis === "year-to-date" && !p.complete && !comparesAfter ? (
                <p className="note">{monthsNote(place, p.changes.through, p.end, today)}</p>
              ) : null}
              {p.changes && comparesAfter ? (
                <p className="empty">
                  Reports for {filingLabel(place, p.changes.through)} are still coming in. The comparison with {Number(p.start.slice(0, 4)) - 1} returns after they are due, on {formatDate(comparesAfter)}.
                </p>
              ) : !p.changes || changeRows.length === 0 ? (
                <p className="empty">No organization&apos;s spending changed against the period before.</p>
              ) : (
                <div className="scroll-x">
                  <table className="t lobby-table stack">
                    <thead>
                      <tr>
                        <th scope="col">Organization</th>
                        <th scope="col" className="num">
                          This period
                        </th>
                        <th scope="col" className="num">
                          Before
                        </th>
                        <th scope="col" className="num">
                          Change
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {changeRows.map((c) => {
                        const delta = (c.now ?? 0) - (c.before ?? 0);
                        return (
                          <tr key={c.orgId}>
                            <td>
                              <Link href={orgHref(c.orgId)} prefetch={false}>
                                {nameCase(c.name)}
                              </Link>
                            </td>
                            <td className="num" data-label="This period">
                              {money(c.now, "None")}
                            </td>
                            <td className="num" data-label="Before">
                              {money(c.before, "None")}
                            </td>
                            <td className="num" data-label="Change">
                              {delta > 0 ? "+" : delta < 0 ? "−" : ""}
                              {money(Math.abs(delta))}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
            ) : null}

            {showIssues ? (
            <section className="section" aria-labelledby="issues-h">
              <div className="section-head">
                <h2 id="issues-h">Issues lobbied most</h2>
                <span className="k-src">{federal ? "LDA issue areas, by reports" : `Subjects as reported, by ${registrations ? bare.meta : "reports"}`}</span>
                <LobbySource place={place} readAt={readAt} adapter={adapter} />
              </div>
              {p.issues.length === 0 ? (
                <p className="empty">No {registrations ? "registration" : "report"} this period names an issue.</p>
              ) : (
                <ol className="lobby-issues">
                  {p.issues.map((i) => (
                    <li key={i.code}>
                      <Link href={href(f, p.start, { issue: i.code, q: null })}>{i.label}</Link>{" "}
                      <span className="note">{plural(i.reports, countNouns(place, "report").one)}</span>
                    </li>
                  ))}
                </ol>
              )}
              {federal ? <LdaNotice readAt={readAt} /> : null}
            </section>
            ) : null}
          </>
        ) : (
          <section className="section" aria-labelledby="totals-h">
            <div className="section-head">
              <h2 id="totals-h">{name}</h2>
              <LobbySource place={place} readAt={readAt} adapter={adapter} />
            </div>
            <p className="empty">{emptyWords}</p>
          </section>
        )}
      </LobbyFilters>
    </PageShell>
  );
});
