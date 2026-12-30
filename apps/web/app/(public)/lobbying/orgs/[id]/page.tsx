// An organization's lobbying (K-939, decision 0840): spending over time in Washington and in
// Congress (never added together), its lobbyists and firms, the bills its reports name, issues,
// agencies and offices contacted, federal covered positions, its testimony sign-ins by position,
// and its filings with links to the source. One shared entry of the rollup tables (rule 25).
//
// The bills table says support or oppose only as a state's reports state it
// (SOURCE_STATES_POSITIONS), shown as reported (K-978).
// Testimony's positions are counts.
import type { Metadata } from "next";
import Link from "next/link";
import { notFound, permanentRedirect } from "next/navigation";
import * as route from "@/lib/route";
import { nameCase } from "@/lib/nameCase";
import { PageShell } from "@/components/PageShell";
import { FollowButton } from "@/lib/workspace-slots/client";
import { ShareButton } from "@/lib/workspace-slots/client";
import { followProps } from "@/lib/workspace-slots/server";
import { More } from "@/components/More";
import { OutLink } from "@/components/OutLink";
import { SourceLine } from "@/components/SourceLine";
import { LdaNotice, LobbySource, LobbySources } from "@/components/lobbying/LobbySource";
import { ReportedPositions } from "@/components/lobbying/ReportedPositions";
import { SpendOverTime } from "@/components/lobbying/SpendOverTime";
import { LobbyPager, pageOf, type PageSearch } from "@/components/lobbying/LobbyPaging";
import { POSITION_LABEL } from "@/components/WhoSignedIn";
import { formatCount, formatDate, plural } from "@/lib/format";
import { loadLobbyOrg } from "@/lib/data/lobbyingLoads";
import { noPositionNote, placeOrder, statesPositions } from "@/lib/data/lobbyingLabels";
import {
  placeName,
  NO_AMOUNT_HERE,
  ORG_BILLS_SHOWN,
  NO_ORG_AMOUNTS,
  NO_ORG_AMOUNT_NOTE,
  amountWords,
  filerHref,
  filerNouns,
  filingKind,
  filingLabel,
  isUuid,
  periodLabel,
  periodRange,
  placeList,
  noAmountCell,
  noAmounts,
  BILLS_NOT_COUNTED,
  noBillsNote,
  bareWords,
  spendingNotes,
  wholeSpendingYear,
  type LobbyOrg,
  type LobbyPlace,
  countNouns,
} from "@/lib/data/lobbyingPublic";
import { capitalizeFirst } from "@/lib/sources";

export const dynamic = "force-dynamic";

type Params = { params: Promise<{ id: string }>; searchParams?: Promise<PageSearch> };

/** Every long table's address parameter: ?filers=2&bills=3. */
const PAGES = ["filers", "bills", "positions", "signins-pro", "signins-con", "signins-other", "filings"] as const;

async function load(id: string): Promise<LobbyOrg | null> {
  if (!isUuid(id)) return null;
  const data = await loadLobbyOrg(id.toLowerCase());
  if (data && "redirect" in data) permanentRedirect(`/lobbying/orgs/${data.redirect}`);
  return data;
}

export async function generateMetadata({ params }: Params): Promise<Metadata> {
  const data = await load((await params).id);
  return { title: data ? `${nameCase(data.name)}: lobbying` : "Organization not found" };
}

/** Congress, then Washington, then every other place the data names, by name. */
const byPlace = (names: Record<string, string>) => (a: string, b: string) => {
  const rank = (j: string) => (j === "us" ? 0 : j === "wa" ? 1 : 2);
  return rank(a) - rank(b) || placeName(names, a).localeCompare(placeName(names, b));
};

/** A page of a long table (decision 0869). */
const ROWS = 25;

export default route.public(async function LobbyOrgPage({ params, searchParams }: Params) {
  const sp = (await searchParams) ?? {};
  const data = await load((await params).id);
  if (!data) notFound();
  const s = data.summary;
  // A summary row may be missing while the periods exist: the facts count what the periods hold.
  const reportCount = s?.reports ?? data.periods.reduce((n, p) => n + p.reports, 0);
  const billCount = s?.billCount ?? data.bills.length;
  const preparing = data.preparing.length > 0;
  const none = (words: string) => (preparing ? "Not added up yet." : words);
  const registrationsOnly = (j: LobbyPlace) => data.sources.some((x) => x.j === j && x.registrations === true);
  // Whether the place's amounts are left out: its source gives none, or, before its first totals are
  // written, this organization's own rows have none (K-978).
  const bare = (j: LobbyPlace) =>
    NO_ORG_AMOUNTS.has(j) ||
    noAmounts(
      data.sources.find((x) => x.j === j)?.registrations,
      data.periods.filter((p) => p.place === j).map((p) => ({ exact: p.spend, low: p.spendLow, noAmount: p.noAmount, reports: p.reports })),
    );
  // Registrations, as apart from reports that give no amount (Ohio's name the bills).
  const registers = (j: LobbyPlace) => NO_ORG_AMOUNTS.has(j) || (registrationsOnly(j) && bareWords(j, "").report === "registration");
  // The years a place's amounts cover only in part, from the filings that give them (K-1005).
  const halfYears = (j: LobbyPlace) =>
    new Set((s?.filings ?? []).filter((f) => f.j === j && f.amount !== null && !wholeSpendingYear(j, f.end)).map((f) => `${f.start.slice(0, 4)}-01-01`));
  const readOf = (j: LobbyPlace) => data.sources.find((x) => x.j === j)?.readAt ?? null;
  const names = data.names;
  const places = [...new Set(data.periods.map((p) => p.place))].sort(byPlace(names));
  const nameOf = (j: string) => placeName(names, j);
  const listed = (list: LobbyPlace[]) => placeList(list.map((j) => ({ abbr: j, name: nameOf(j) })));
  // Every place it reports in has no bill to count, so "no report names one" would mislead.
  const noBills = billCount === 0 && places.length > 0 && places.every((j) => data.sources.some((x) => x.j === j && x.namesBills === false));
  // What this page's rows are called: Iowa's alone are declarations (decision 0903).
  const rowWord = countNouns(places, "report").one;
  const filed = countNouns(places, "filing");
  // No period of it has a count to give: each is of a session Kestrel does not hold, or of a source that names none.
  const uncounted =
    billCount === 0 &&
    data.periods.length > 0 &&
    data.periods.every((p) => p.bills === null || data.sources.some((x) => x.j === p.place && x.namesBills === false));
  const noBillsWords = noBills ? noBillsNote(places.map((j) => ({ abbr: j, name: nameOf(j) }))) : uncounted ? BILLS_NOT_COUNTED : `No ${rowWord} names a bill Kestrel holds`;
  // The places whose reports state a position on a bill this page shows.
  const stating = [...new Set(data.bills.filter((b) => b.positions?.length).map((b) => b.place))];
  const billPlaces = [...new Set(data.bills.map((b) => b.place))];
  // Every one by name, never "elsewhere" or "2 more": a place that can state a position but shows
  // none here is not one that states none.
  const silent = placeOrder(billPlaces.filter((j) => !statesPositions(j)).map((j) => ({ abbr: j, name: nameOf(j) })));
  const silentNames = silent.length < 2 ? silent.join("") : `${silent.slice(0, -1).join(", ")} and ${silent.at(-1)}`;
  // Each lobbyist or firm once per jurisdiction: its periods and the newest one.
  const filers = new Map<string, { key: string; name: string; place: LobbyPlace; periods: number; last: string; sub: boolean; self: boolean }>();
  for (const p of data.periods) {
    for (const x of p.filerList) {
      const had = filers.get(x.key);
      filers.set(x.key, {
        key: x.key,
        name: had && had.last > p.start ? had.name : nameCase(x.name),
        place: p.place,
        periods: (had?.periods ?? 0) + 1,
        last: had && had.last > p.start ? had.last : p.start,
        sub: (had?.sub ?? false) || x.sub,
        self: (had?.self ?? false) || x.self,
      });
    }
  }
  const filerRows = [...filers.values()].sort((a, b) => b.last.localeCompare(a.last) || b.periods - a.periods || a.name.localeCompare(b.name));
  const signedIn = data.signIns.reduce((n, x) => n + x.signIns, 0);
  const range = (j: LobbyPlace) => {
    const ps = data.periods.filter((p) => p.place === j).map((p) => p.start).sort();
    if (!ps.length) return null;
    const a = periodLabel(j, ps[0]!);
    const b = periodLabel(j, ps.at(-1)!);
    return { name: nameOf(j), years: a === b ? a : `${a} to ${b}` };
  };

  const path = `/lobbying/orgs/${data.id}`;
  const pager = (param: (typeof PAGES)[number], anchor: string, noun: { one: string; many: string }, slice: ReturnType<typeof pageOf>, total: number) => (
    <LobbyPager path={path} sp={sp} keys={PAGES} param={param} anchor={anchor} noun={noun} slice={slice} total={total} />
  );
  /** The sources of the places the page shows, in a panel's head: one line, however many (K-1049). */
  const sourcesOf = (list: LobbyPlace[]) => <LobbySources sources={list.map((j) => ({ place: j, name: nameOf(j), readAt: readOf(j), adapter: data.sources.find((x) => x.j === j)?.adapter }))} />;
  const allPlaces = places.length ? places : data.sources.map((x) => x.j).sort(byPlace(names));
  // One place's own words for who files; the general ones where the places differ.
  const words = [...new Set(allPlaces.filter((j) => j !== "us").map((j) => filerNouns(j).one))];
  const nouns = filerNouns(words.length === 1 && !allPlaces.includes("us") ? allPlaces[0]! : "");
  const filerPage = pageOf(filerRows, sp, "filers", ROWS);
  const billPage = pageOf(data.bills, sp, "bills", ROWS);
  const positions = s?.positions ?? [];
  const positionPage = pageOf(positions, sp, "positions", ROWS);
  const filings = s?.filings ?? [];
  const filingPage = pageOf(filings, sp, "filings", ROWS);
  const newest = places.map((j) => data.periods.filter((p) => p.place === j).map((p) => p.start).sort().at(-1)!);

  const follow = await followProps({ kind: "org", target: data.id }, `/lobbying/orgs/${data.id}`);
  return (
    <PageShell
      subjectId={data.id}
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href="/lobbying">Lobbying</Link> / {nameCase(data.name)}
        </>
      }
      // A dot between the places, not the site's comma: with two of them, commas ran places and years
      // together (K-978, decision 0875).
      eyebrow={["Organization", ...places.map((j) => `${range(j)!.name} ${range(j)!.years}`)].join(" \u00b7 ")}
      title={nameCase(data.name)}
      actions={
        <>
          <FollowButton small {...follow} name={nameCase(data.name)} />
          <Link className="btn small" href={`/connections?kind=organization&id=${data.id}`} prefetch={false}>
            See connections
          </Link>
          <ShareButton
            small
            target={{
              type: "lobbying_org",
              id: data.id,
              url: `/lobbying/orgs/${data.id}`,
              title: nameCase(data.name),
            }}
          />
        </>
      }
      meta={
        reportCount > 0
          ? `${plural(reportCount, countNouns(places, "lobbying report").one)} name it as a client or filer${uncounted ? "" : `; they name ${plural(billCount, "bill")}`}.`
          : preparing
            ? "Kestrel has not finished adding up its lobbying reports yet."
            : "No lobbying report names this organization."
      }
    >
      <div className="dash bands">
        <section className="section" aria-labelledby="facts-h">
          <div className="section-head">
            <h2 id="facts-h">Organization</h2>
            {sourcesOf(allPlaces)}
          </div>
          <dl className="facts">
            <dt>Name</dt>
            <dd>{nameCase(data.name)}</dd>
            <dt>Lobbying in</dt>
            <dd>
              {places.length === 0
                ? none("No lobbying report names it as a client.")
                : places.map((j, i) => (
                    <span key={j} className="block">
                      {range(j)!.name}, {range(j)!.years}
                      {newest[i] ? <span className="note">, newest {periodLabel(j, newest[i]!)}</span> : null}
                    </span>
                  ))}
            </dd>
            <dt>{capitalizeFirst(`${rowWord}s`)}</dt>
            <dd>{reportCount > 0 ? `${plural(reportCount, rowWord)} name${reportCount === 1 ? "s" : ""} it as a client or filer` : none("None on file")}</dd>
            <dt>Bills</dt>
            <dd>
              {billCount > 0 ? (
                <a href="#bills">{plural(billCount, "bill")} named in its {rowWord}s</a>
              ) : (
                none(noBillsWords)
              )}
            </dd>
            <dt>Sign-ins</dt>
            <dd>{signedIn > 0 ? <a href="#signins-h">{plural(signedIn, "committee sign-in")}</a> : "None recorded"}</dd>
            <dt>Connections</dt>
            <dd>
              <Link href={`/connections?kind=organization&id=${data.id}`} prefetch={false}>
                Who it is connected to
              </Link>
            </dd>
          </dl>
        </section>

        <section className="section" aria-labelledby="spend-h">
          <div className="section-head">
            <h2 id="spend-h">{places.length > 0 && places.every(registers) ? "Registrations over time" : places.length > 0 && places.every((j) => registrationsOnly(j) || bare(j)) ? `${capitalizeFirst(`${rowWord}s`)} over time` : "Spending over time"}</h2>
            {sourcesOf(allPlaces)}
          </div>
          {places.length === 0 ? (
            <p className="empty">
              {preparing ? "Any totals appear here once that is done." : "No lobbying report names it as a client."}
            </p>
          ) : (
            places.map((j) => (
              <div key={j} className="lobby-place">
                <h3>{nameOf(j)}, by {j === "us" ? "quarter" : "year"}</h3>
                {registrationsOnly(j) ? <p className="note">{bareWords(j, nameOf(j)).label}. {bareWords(j, nameOf(j)).note}</p> : NO_ORG_AMOUNTS.has(j) ? <p className="note">{NO_ORG_AMOUNT_NOTE}</p> : bare(j) ? <p className="note">{NO_AMOUNT_HERE}</p> : null}
                <SpendOverTime place={j} periods={data.periods.filter((p) => p.place === j)} bills={s?.billCounts[j] ?? 0} registrations={registers(j)} amounts={!bare(j)} half={halfYears(j)} />
                {!noBills && data.sources.some((x) => x.j === j && x.namesBills === false) ? <p className="note">{noBillsNote([{ abbr: j, name: nameOf(j) }])}.</p> : null}
              </div>
            ))
          )}
          {places.length > 1 ? <p className="note">{places.length === 2 && places.includes("us") && places.includes("wa") ? "Federal and Washington figures measure different things over different periods" : `Figures from ${listed(places)} measure different things`}, so they are never added together.</p> : null}
          {allPlaces.length === 0 ? <p className="source">No source is recorded yet.</p> : null}
        </section>

        <section className="section" id="filers" aria-labelledby="filers-h">
          <div className="section-head">
            <h2 id="filers-h">{capitalizeFirst(nouns.many)}</h2>
            {sourcesOf(allPlaces)}
          </div>
          {filerRows.length === 0 ? (
            <p className="empty">{none(`No ${nouns.one} reported for it.`)}</p>
          ) : (
            <>
              <FilerTable rows={filerPage.rows} names={names} head={capitalizeFirst(nouns.one)} />
              {pager("filers", "filers", { one: capitalizeFirst(nouns.one), many: capitalizeFirst(nouns.many) }, filerPage, filerRows.length)}
            </>
          )}
        </section>

        <section className="section" id="bills" aria-labelledby="bills-h">
          <div className="section-head">
            <h2 id="bills-h">Bills its {rowWord}s name</h2>
            {s && s.billCount > ORG_BILLS_SHOWN ? <span className="k-src">The newest {ORG_BILLS_SHOWN} of {formatCount(s.billCount)}</span> : null}
            {sourcesOf(allPlaces)}
          </div>
          {data.bills.length === 0 ? (
            <p className="empty">{none(`${noBillsWords}.`)}</p>
          ) : (
            <>
              {stating.length === 0 ? (
                <p className="note">{noPositionNote(billPlaces, "the bills listed here", "A report names the bills lobbied on. It does not say whether the organization supported or opposed them.")}</p>
              ) : (
                <p className="note">
                  A position is shown as {listed(stating)}&apos;s {countNouns(stating, "report").many} state it.
                  {silent.length ? ` Reports filed in ${silentNames} name a bill and do not say whether the organization supported or opposed it.` : null}
                </p>
              )}
              <div className="scroll-x">
                <table className="t lobby-table stack">
                  <thead>
                    <tr>
                      <th scope="col">Bill</th>
                      <th scope="col">Title</th>
                      {stating.length ? <th scope="col">Position</th> : null}
                      <th scope="col">Reported</th>
                      <th scope="col">Newest {filed.one}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {billPage.rows.map((b) => {
                      const f = b.filings[0];
                      return (
                        <tr key={b.billId}>
                          <td className="nowrap">
                            <Link className="bill-no" href={b.path} prefetch={false}>
                              {b.identifier}
                            </Link>
                          </td>
                          <td data-label="Title">{b.title}</td>
                          {stating.length ? (
                            <td data-label="Position">
                              {statesPositions(b.place) ? <ReportedPositions positions={b.positions} /> : <span className="note">Not in these reports</span>}
                            </td>
                          ) : null}
                          <td data-label="Reported">
                            {periodRange(b.place, b.first, b.last)}
                            {b.filingCount > 1 ? <span className="note">, {plural(b.filingCount, countNouns(b.place, "filing").one)}</span> : null}
                          </td>
                          <td data-label={`Newest ${filed.one}`}>
                            {f ? (
                              <>
                                <OutLink href={f.url} fallback={nameCase(f.filer)}>
                                  {nameCase(f.filer)}
                                </OutLink>
                                <span className="note">, {filingLabel(b.place, f.start, f.end)}</span>
                                {b.filings.length > 1 ? (
                                  <More label={`Show all ${formatCount(b.filingCount)} ${countNouns(b.place, "filing").many}`}>
                                    <ul className="lobby-list">
                                      {b.filings.slice(1).map((x, i) => (
                                        <li key={`${x.url}-${i}`}>
                                          <OutLink href={x.url} fallback={nameCase(x.filer)}>
                                            {nameCase(x.filer)}
                                          </OutLink>
                                          <span className="note">, {filingLabel(b.place, x.start, x.end)}</span>
                                        </li>
                                      ))}
                                    </ul>
                                  </More>
                                ) : null}
                              </>
                            ) : null}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              {pager("bills", "bills", { one: "Bill", many: "Bills" }, billPage, data.bills.length)}
            </>
          )}
        </section>

        <section className="section" aria-labelledby="issues-h">
          <div className="section-head">
            <h2 id="issues-h">Issues and who was lobbied</h2>
            {sourcesOf(allPlaces)}
          </div>
          {!s || (s.issues.length === 0 && s.agencies.length === 0) ? (
            <p className="empty">{none("No report names an issue or an office contacted.")}</p>
          ) : (
            <div className="lobby-two">
              <div>
                <h3>Issues</h3>
                {s.issues.length === 0 ? (
                  <p className="empty">None named.</p>
                ) : (
                  <ul className="lobby-list">
                    {s.issues.map((i) => (
                      <li key={`${i.j}-${i.code}`}>
                        <Link href={`/lobbying?j=${i.j}&issue=${encodeURIComponent(i.code)}`} prefetch={false}>
                          {i.label}
                        </Link>{" "}
                        <span className="note">
                          {nameOf(i.j)}, {plural(i.reports, countNouns(i.j, "report").one)}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div>
                <h3>Agencies and offices contacted</h3>
                {s.agencies.length === 0 ? (
                  <p className="empty">None named.</p>
                ) : (
                  <ul className="lobby-list">
                    {s.agencies.map((a) => (
                      <li key={`${a.j}-${a.name}`}>
                        {a.name}{" "}
                        <span className="note">
                          {nameOf(a.j)}, {plural(a.reports, countNouns(a.j, "report").one)}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}
        </section>

        {places.includes("us") ? (
          <section className="section" aria-labelledby="covered-h">
            <div className="section-head">
              <h2 id="covered-h">Covered positions</h2>
              <span className="k-src">Past government jobs its federal lobbyists disclosed</span>
              <LobbySource place="us" readAt={readOf("us")} />
            </div>
            {positions.length === 0 ? (
              <p className="empty">{none("No lobbyist on its federal reports disclosed a covered position.")}</p>
            ) : (
              <>
                <div className="scroll-x" id="positions">
                  <table className="t lobby-table stack">
                    <thead>
                      <tr>
                        <th scope="col">Lobbyist</th>
                        <th scope="col">Position as filed</th>
                        <th scope="col">Newest report</th>
                      </tr>
                    </thead>
                    <tbody>
                      {positionPage.rows.map((x) => (
                        <tr key={`${x.key}-${x.position}`}>
                          <td>
                            <Link href={filerHref(x.key)} prefetch={false}>
                              {nameCase(x.name)}
                            </Link>
                          </td>
                          <td data-label="Position as filed">{x.position}</td>
                          <td data-label="Newest report">{periodLabel("us", x.last)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {pager("positions", "positions", { one: "Position", many: "Positions" }, positionPage, positions.length)}
              </>
            )}
          </section>
        ) : null}

        <section className="section" aria-labelledby="signins-h">
          <div className="section-head">
            <h2 id="signins-h">Sign-ins at hearings</h2>
            {data.signInsRead ? <SourceLine sources={[data.signInsRead]} timeZone={data.signInsRead.timeZone} /> : null}
          </div>
          {signedIn === 0 ? (
            <p className="empty">Kestrel has no committee sign-in records that name this organization.</p>
          ) : (
            <>
              <div className="lobby-figures">
                {data.signIns.map((x) => (
                  <p key={x.position}>
                    <a href={`#signins-${x.position}`}>
                      <b className={x.position === "pro" ? "pos-support" : x.position === "con" ? "pos-oppose" : undefined}>{formatCount(x.signIns)}</b>
                    </a>
                    <span>
                      {POSITION_LABEL[x.position]}, {plural(x.people, "person", "people")}
                    </span>
                  </p>
                ))}
              </div>
              <p className="note">Sign-ins as this organization at committee hearings, by the position taken. Each bill page lists them.</p>
              {data.signIns.map((x) => {
                const bills = data.signInBills.filter((b) => b.position === x.position);
                if (bills.length === 0) return null;
                const param = `signins-${x.position}` as (typeof PAGES)[number];
                const slice = pageOf(bills, sp, param, ROWS);
                return (
                  <div key={x.position} className="lobby-signins-bills">
                    <h3 id={`signins-${x.position}`}>{POSITION_LABEL[x.position]}: bills behind these sign-ins</h3>
                    <div className="scroll-x">
                      <table className="t lobby-table stack">
                        <thead>
                          <tr>
                            <th scope="col">Bill</th>
                            <th scope="col">Title</th>
                            <th scope="col" className="num">
                              Sign-ins
                            </th>
                            <th scope="col" className="num">
                              People
                            </th>
                            <th scope="col">Newest</th>
                          </tr>
                        </thead>
                        <tbody>
                          {slice.rows.map((b) => (
                            <tr key={b.billId}>
                              <td className="nowrap">
                                <Link className="bill-no" href={b.path} prefetch={false}>
                                  {b.identifier}
                                </Link>
                              </td>
                              <td data-label="Title">{b.title}</td>
                              <td className="num" data-label="Sign-ins">
                                {formatCount(b.signIns)}
                              </td>
                              <td className="num" data-label="People">
                                {formatCount(b.people)}
                              </td>
                              <td data-label="Newest">{formatDate(b.last)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    {pager(param, `signins-${x.position}`, { one: "Bill", many: "Bills" }, slice, bills.length)}
                  </div>
                );
              })}
            </>
          )}
        </section>

        <section className="section" id="filings" aria-labelledby="filings-h">
          <div className="section-head">
            <h2 id="filings-h">{capitalizeFirst(filed.many)}</h2>
            {s && s.filings.length < s.reports ? <span className="k-src">The newest {s.filings.length} of {formatCount(s.reports)}</span> : null}
            {sourcesOf(allPlaces)}
          </div>
          {filings.length === 0 ? (
            <p className="empty">{none(`No ${filed.one} is on file.`)}</p>
          ) : (
            <>
              <FilingTable filings={filingPage.rows} registrationsOnly={registrationsOnly} bare={bare} />
              {pager("filings", "filings", { one: capitalizeFirst(filed.one), many: capitalizeFirst(filed.many) }, filingPage, filings.length)}
            </>
          )}
          {places.includes("us") ? <LdaNotice readAt={readOf("us")} /> : null}
        </section>
      </div>
    </PageShell>
  );
});

function FilerTable({ head, names, rows }: { head: string; names: Record<string, string>; rows: { key: string; name: string; place: LobbyPlace; periods: number; last: string; sub: boolean; self: boolean }[] }) {
  return (
    <div className="scroll-x">
      <table className="t lobby-table stack">
        <thead>
          <tr>
            <th scope="col">{head}</th>
            <th scope="col">Reported for it</th>
            <th scope="col">Newest</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key}>
              <td>
                <Link href={filerHref(r.key)} prefetch={false}>
                  {nameCase(r.name)}
                </Link>
                {r.self ? <span className="note">, files for itself</span> : r.sub ? <span className="note">, subcontracted</span> : null}
              </td>
              <td data-label="Reported for it">
                {placeName(names, r.place)}, {plural(r.periods, r.place === "us" ? "quarter" : "year")}
              </td>
              <td data-label="Newest">{periodLabel(r.place, r.last)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FilingTable({ filings, registrationsOnly, bare }: { filings: NonNullable<LobbyOrg["summary"]>["filings"]; registrationsOnly: (j: LobbyPlace) => boolean; bare: (j: LobbyPlace) => boolean }) {
  // A column every row of the page would leave empty is not drawn (K-978).
  const amounts = filings.some((f) => !bare(f.j));
  const links = filings.some((f) => f.url);
  return (
    <div className="scroll-x">
      <table className="t lobby-table stack">
        <thead>
          <tr>
            <th scope="col">Period</th>
            <th scope="col">Filed by</th>
            <th scope="col">Form</th>
            {amounts ? (
              <th scope="col" className="num">
                Amount
              </th>
            ) : null}
            {links ? <th scope="col">Source</th> : null}
          </tr>
        </thead>
        <tbody>
          {filings.map((f, i) => (
            <tr key={`${f.url}-${i}`}>
              <td className="nowrap">{filingLabel(f.j, f.start, f.end, f.low === null || f.low === undefined ? f.amount : undefined)}</td>
              <td data-label="Filed by">
                {f.key ? (
                  <Link href={filerHref(f.key)} prefetch={false}>
                    {nameCase(f.filer)}
                  </Link>
                ) : (
                  nameCase(f.filer)
                )}
              </td>
              <td data-label="Form">{f.j === "us" ? `LD-2 ${f.form}` : (f.form ?? filingKind(f.j, f.amount))}</td>
              {amounts ? (
                <td className="num" data-label="Amount">
                  {registrationsOnly(f.j) ? bareWords(f.j, "").label : amountWords({ exact: f.amount, low: f.low, high: f.high }, noAmountCell(f.j))}
                </td>
              ) : null}
              {links ? (
                <td data-label="Source">
                  <OutLink href={f.url} fallback="No link">
                    {f.j === "us" ? "LDA.gov" : f.j === "wa" ? "PDC" : "Source"}
                  </OutLink>
                </td>
              ) : null}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
