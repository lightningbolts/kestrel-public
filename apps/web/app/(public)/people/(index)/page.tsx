// The people directory (decisions 0039, 0055, and 0060): sitting or former members by legislature,
// chamber, party, and committee (several legislatures and committees at once), searchable by name, district, or committee, and sorted by name,
// district, tenure, bills sponsored or cosponsored, or latest activity. Every setting is in the
// address, so it survives paging and Back. It reads no cookie, so the whole page comes from the
// shared cache, keyed by the parsed query alone.
import { CONGRESS } from "@/lib/congress";
import Form from "next/form";
import type { Metadata } from "next";
import Link from "next/link";
import { perRequest } from "@/lib/requestCache";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { PageShell } from "@/components/PageShell";
import { legislatureLabel } from "@/lib/data/bill-filters";
import { sideLabels, suffixDistrict } from "@/lib/chambers";
import { partyKey } from "@/lib/party";
import { Pager } from "@/components/Pager";
import { PeopleFilterPanel } from "@/components/PeopleFilters";
import { PersonName } from "@/components/PersonName";
import { SourceLine } from "@/components/SourceLine";
import { roleWord } from "@/components/MemberCard";
import { MakeupChart } from "@/components/MakeupChart";
import { LiveHidden, LiveSegmented, QueryLink } from "@/components/QueryLink";
import { MenuSelect } from "@/components/MenuSelect";
import { PhoneRows } from "@/components/PhoneRows";
import { later } from "@/lib/phoneRows";
import {
  chartCommittee,
  chartLegislature,
  DIRECTORY_PAGE,
  directoryKey,
  directoryPage,
  directorySentence,
  hasDirectoryFilters,
  legislatures,
  legislaturesPhrase,
  makeupTarget,
  parseDirectory,
  parseMakeup,
  SORT_LABELS,
  SORTS,
  type DirectoryQuery,
  type DirectoryRow,
} from "@/lib/data/directory";
import { manyParam } from "@/lib/filter-values";
import { one } from "@/lib/page";
import { loadMakeup, makeupPick } from "@/lib/data/pageLoads";
import { yearsSince } from "@/lib/data/people";
import { withPublic } from "@/lib/data/public";
import { readDistrictCookie } from "@/lib/data/reps";
import { clampedPage } from "@/lib/params";
import { knownLegislatures } from "@/lib/data/known";
import type { ChamberMakeup } from "@/lib/data/votePage";
import type { Highlight } from "@/components/MakeupChart";
import { formatCount, formatDate, plural, sharedZone } from "@/lib/format";
import { rangeSummary, withQuery } from "@/lib/paging";
import { colorMode, PUBLIC_CHAMBER_MODES, type ColorMode } from "@/lib/seats";

export const dynamic = "force-dynamic";

const DESCRIPTION =
  "Every sitting and former state legislator and member of Congress, with district, years in office, committees, and bills sponsored.";

/**
 * One directory page from the shared cache. The legislature list behind every page's filters is
 * its own shared read, so a cold page reads only its own rows (K-188).
 */
function readDirectory(f: DirectoryQuery) {
  return readDirectoryOnce(JSON.stringify(f));
}

/**
 * React `cache` gives the tab title and the page body one read of each entry per request (decision
 * 0414). It compares arguments by identity, so the query is passed as its JSON text.
 */
const readLegislatures = perRequest(() => sharedRead(["directory-legislatures"], (client) => legislatures(client)));
const readDirectoryOnce = perRequest(async (query: string) => {
  const parsed = JSON.parse(query) as DirectoryQuery;
  const [all, known] = await Promise.all([readLegislatures(), knownLegislatures()]);
  // Only legislatures Kestrel covers reach a key (K-413); others are dropped.
  const f = { ...parsed, leg: parsed.leg.filter((a) => known.includes(a)) };
  // Only checked values name an entry (K-413). Search words are free text that rarely repeats, so a
  // search goes straight to the database, as on /bills (decision 0035). A page past the last shows
  // the last page, read under that page's own key.
  const read = (page: number) => {
    const g = { ...f, page };
    return g.q
      ? withPublic((client) => directoryPage(client, g, DIRECTORY_PAGE, all))
      : sharedRead(directoryKey(g), (client) => directoryPage(client, g, DIRECTORY_PAGE, all));
  };
  return (await clampedPage(f.page, read, (d) => d.pages)).data;
});

/**
 * Starts the chart's read beside the list's (K-427): the chart's legislature and chamber come from
 * the address and the legislature list alone, except when the side follows a highlighted committee
 * in the other chamber, which the page then reads once it knows. loadMakeup is a React cache, so the
 * page's own call for the same chamber waits on this read instead of starting another.
 */
async function preloadMakeup(sp: Record<string, string | string[] | undefined>, f: DirectoryQuery) {
  const [all, known] = await Promise.all([readLegislatures(), knownLegislatures()]);
  const chartPick = chartLegislature(sp);
  const picker = chartPick ? all.find((l) => l.abbr === chartPick) : undefined;
  const first = picker ?? f.leg.filter((a) => known.includes(a)).flatMap((a) => all.filter((l) => l.abbr === a))[0] ?? null;
  // A reader's own state from the district cookie, else Congress (audit 2026-12-06, finding 18).
  const choice = await readDistrictCookie();
  const home = choice && all.some((l) => l.abbr === choice.stateAbbr) ? choice.stateAbbr : "us";
  const target = makeupTarget(all, first, parseMakeup(sp).side, home);
  if (target) await loadMakeup(target.leg.abbr, target.side);
}

/** The page title, which is also the h1: one chosen legislature names it. */
function peopleTitle(legs: readonly { abbr: string; name: string }[]): string {
  const leg = legs.length === 1 ? legs[0]! : null;
  return !leg ? "People" : leg.abbr === "us" ? "Members of Congress" : `${leg.name} legislators`;
}

/** The tab title matches the h1. The read is the page's own shared read, so it is served from cache. */
export async function generateMetadata({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}): Promise<Metadata> {
  const f = parseDirectory(await searchParams);
  const data = await readDirectory(f);
  return { title: peopleTitle(data.legs), description: DESCRIPTION };
}

const PATH = "/people";

/** The district column: the code for a seat with one, the state for a U.S. senator. */
function district(r: DirectoryRow): string {
  if (r.kind === "us-senate") return r.seatLabel?.split(",")[0] ?? "Statewide";
  const code = r.district ?? "";
  return r.seatLabel && r.kind !== "congress" ? `${code}, ${r.seatLabel.toLowerCase()}` : code;
}

function tenure(since: string, until: string | null): string {
  const years = until ? yearsSince(since, new Date(`${until}T00:00:00Z`)) : yearsSince(since);
  return years === 0 ? "Under a year" : plural(years, "year");
}

/**
 * A member's name and party. A party with no color key ("Whig", or the stored "W") shows its word
 * instead of a one-letter suffix that explains nothing (finding F17).
 */
function DirectoryName({ r }: { r: DirectoryRow }) {
  const known = partyKey(r.party) !== "ind" || /^ind/i.test(r.party) || r.party.length <= 1;
  if (known) return <PersonName id={r.personId} name={r.name} party={r.party} district={suffixDistrict(r)} prefetch={false} />;
  return (
    <span>
      <Link className="person-link" href={`/people/${r.personId}`} prefetch={false}>
        {r.name}
      </Link>{" "}
      <span className="note">{r.party}</span>
    </span>
  );
}

/**
 * Bills sponsored and cosponsored, each linked to the bill list of exactly those bills, and the
 * latest activity. A count the job has not made says so, and so does a 0 from a legislature whose
 * sponsor records are not loaded (F-04 and Neon N-05, decision 0115). A former member's empty
 * counts are left out rather than printed as three zeroes (finding F17).
 */
function Activity({ r }: { r: DirectoryRow }) {
  if (!r.current && r.sponsored === 0 && r.cosponsored === 0) return null;
  if (r.sponsored === null || r.cosponsored === null) return <span className="note">Not counted yet</span>;
  const active = r.lastActiveOn ? <div className="note">Last active {formatDate(r.lastActiveOn)}</div> : null;
  if (r.sponsorsNotLoaded) {
    return (
      <>
        <span className="note">Sponsors not loaded</span>
        <div className="note">Sponsor records are not loaded for this session yet.</div>
        {active}
      </>
    );
  }
  return (
    <>
      <Link href={withQuery("/bills", {}, { sponsor: r.personId })} prefetch={false}>{plural(r.sponsored, "bill")}</Link> sponsored
      <div className="note">
        <Link href={withQuery("/bills", {}, { sponsor: r.personId, role: "cosponsor" })} prefetch={false}>{formatCount(r.cosponsored)}</Link>{" "}
        cosponsored
      </div>
      {active}
    </>
  );
}

export default route.public(async function PeoplePage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const sp = await searchParams;
  const f = parseDirectory(sp);
  // The chart's read runs beside the list's; an error surfaces where the page awaits the chart.
  preloadMakeup(sp, f).catch(() => {});
  const data = await readDirectory(f);
  const legs = data.legs;
  // One chosen legislature, which names the page and the table's chamber column.
  const leg = legs.length === 1 ? legs[0]! : null;
  // The chamber and committees as applied, which drop ones the chosen legislatures do not have.
  const chamber = data.chamber;
  const picked = data.picked;
  // "Makeup of the legislature" (design spec section 6): one chamber of one legislature, the first
  // chosen, with its own chamber and color. With exactly one committee chosen, and it in that
  // legislature, the chart highlights the members the list shows, on the committee's own side
  // unless the reader picked one.
  const m = parseMakeup(sp);
  // The chart's own picker (K-198) beats the list's first chosen legislature.
  const chartPick = chartLegislature(sp);
  const picker = chartPick ? (data.legislatures.find((l) => l.abbr === chartPick) ?? null) : null;
  const firstLeg = picker ?? legs[0] ?? null;
  // The chart opens on the reader's own state from the district cookie, else Congress (finding 18).
  const choice = await readDistrictCookie();
  const chartHome =
    choice && data.legislatures.some((l) => l.abbr === choice.stateAbbr) ? choice.stateAbbr : "us";
  const chartLeg = makeupTarget(data.legislatures, firstLeg, m.side, chartHome)?.leg;
  const highlight = picked.length === 1 && picked[0]!.abbr === chartLeg?.abbr ? picked[0]! : null;
  // A chart on a legislature the list's filter leaves out highlights a committee by its own `hl`,
  // since the list's committee filter drops a committee outside its legislatures (K-198).
  const chartApart = !!chartLeg && legs.length > 0 && !legs.some((l) => l.abbr === chartLeg.abbr);
  const ownPick = chartApart ? chartCommittee(sp) : null;
  const side = one(sp.makeup) ? m.side : (highlight?.side ?? m.side);
  const target = makeupTarget(data.legislatures, firstLeg, side, chartHome);
  // One entry per chamber with every committee's seats (K-427): the highlight is drawn from it.
  const makeup = target ? await loadMakeup(target.leg.abbr, target.side) : null;
  const chartPicked = makeup ? makeupPick(makeup, ownPick ?? highlight?.id ?? null) : null;
  const mode = colorMode(m.color, PUBLIC_CHAMBER_MODES);
  // The query as this page understood it, so every link keeps the other filters.
  const current: Record<string, string | undefined> = {
    leg: manyParam(legs.map((l) => l.abbr)) ?? undefined,
    chamber: chamber === "all" ? undefined : chamber,
    party: f.party === "all" ? undefined : f.party,
    status: f.status === "current" ? undefined : f.status,
    sort: f.sort === "name" ? undefined : f.sort,
    q: f.q || undefined,
    page: data.page > 1 ? String(data.page) : undefined,
    chart: picker?.abbr,
    makeup: target && target.side === "upper" ? "upper" : undefined,
    color: mode === "party" ? undefined : mode,
    committee: manyParam(picked.map((c) => c.id)) ?? undefined,
    hl: ownPick && chartPicked === ownPick ? ownPick : undefined,
  };
  const pageHref = (n: number) => withQuery(PATH, current, { page: n > 1 ? String(n) : null }) + "#directory";
  const showChamber = legs.length === 0 || legs.some((l) => l.chambers.length > 1);
  // The chamber filter names the chambers the list can show by their own names: "House" and
  // "Senate" for Washington, "Assembly" for California, "House / Assembly" when the legislatures in
  // view name them differently (decision 0124).
  const chamberNames = sideLabels(legs.length > 0 ? legs : data.legislatures);
  const title = peopleTitle(legs);
  const sitting = legs.length > 0 ? legs : data.legislatures;
  // The meta line's "in ...": nothing for one legislature, which the title names.
  const among = leg
    ? ""
    : legs.length > 0
      ? ` ${legislaturesPhrase(legs, data.legislatures.length)}`
      : ` in ${plural(data.legislatures.length, "legislature")}`;
  const filtered = hasDirectoryFilters(f, data);
  // Clear filters keeps the legislature, the order, and the chart's settings.
  const clearHref = withQuery(
    PATH,
    {
      leg: current.leg,
      sort: current.sort,
      chart: current.chart,
      hl: current.hl,
      makeup: current.makeup,
      color: current.color,
    },
    {},
  );
  const activitySort = f.sort === "sponsored" || f.sort === "cosponsored" || f.sort === "activity";
  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / People
        </>
      }
      title={title}
      meta={
        <>
          {plural(sitting.reduce((n, l) => n + l.members, 0), "sitting member")}
          {among}. To see who represents an address, use{" "}
          <Link href="/reps">Your legislators</Link>.
        </>
      }
    >
      {/* The chamber's makeup leads the page, above the directory (owner, 2026-12-07; K-614). */}
      {target && makeup && f.status !== "former" ? (
        <Makeup
          legName={legislatureLabel(target.leg)}
          timeZone={target.leg.timeZone}
          legAbbr={target.leg.abbr}
          legislatures={data.legislatures.map((l) => ({ value: l.abbr, label: l.name }))}
          sides={target.leg.chambers}
          sideNames={sideLabels([target.leg])}
          side={target.side}
          mode={mode}
          makeup={makeup}
          picked={chartPicked}
          current={current}
          committeeKey={chartApart ? "hl" : "committee"}
        />
      ) : null}

      <div className="pp-sec">
      <PeopleFilterPanel
        className="box filters people-filters"
        current={current}
        chamberNames={chamberNames}
        legislatures={data.legislatures.map((l) => ({ value: l.abbr, label: l.name, help: plural(l.members, "sitting member") }))}
        showChamber={showChamber}
        committees={data.committees.map((c) => {
          // With several legislatures chosen, the help line names the committee's legislature too.
          const help = legs.length > 1 ? [c.legislature, c.chamberName].filter(Boolean).join(", ") : c.chamberName;
          return { value: c.id, label: c.name, ...(help ? { help } : {}) };
        })}
        sorts={SORTS.map((s) => ({ value: s, label: SORT_LABELS[s].label }))}
        sentence={directorySentence(f, data, data.legislatures.length, chamberNames)}
        clearHref={filtered ? clearHref : null}
      >
        {data.rows.length === 0 ? (
          <p className="empty box">
            {f.status === "current" && !f.q && picked.length === 0
              ? "No sitting members match these filters."
              : "No members match these filters."}
            {filtered ? (
              <>
                {" "}
                <QueryLink href={clearHref} keep={["color"]} data-hold-nav="">
                  Clear filters
                </QueryLink>
                .
              </>
            ) : null}
            {f.status === "current" && f.q ? (
              <>
                {" "}
                <QueryLink href={withQuery(PATH, current, { status: "all", page: null })} keep={["color"]} data-hold-nav="">
                  Search former members too
                </QueryLink>
                .
              </>
            ) : null}
          </p>
        ) : (
          <PhoneRows total={data.rows.length} noun="members on this page">
            <div className="scroll-x pp-flat">
              <table className="t stack people-list">
                <thead>
                  <tr>
                    <th className="col-member">Member</th>
                    <th className="col-district">District</th>
                    <th className="col-where">{leg ? "Chamber" : "Legislature"}</th>
                    <th className="col-tenure">In office</th>
                    <th className="col-bills">Bills</th>
                    <th>Committees</th>
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((r, i) => (
                    <tr key={r.roleId} {...later(i)}>
                      <td className="col-name">
                        <DirectoryName r={r} />
                        {r.title ? <div className="note">{r.title}</div> : null}
                      </td>
                      <td data-label="District">{district(r)}</td>
                      <td data-label={leg ? "Chamber" : "Legislature"}>
                        {leg ? (
                          r.chamberName
                        ) : (
                          <>
                            {r.legislature}
                            <div className="note">{r.chamberName}</div>
                          </>
                        )}
                      </td>
                      <td data-label="In office">
                        {tenure(r.since, r.endDate)}
                        <div className="note">
                          {r.endDate ? `${formatDate(r.since)} to ${formatDate(r.endDate)}` : `Since ${formatDate(r.since)}`}
                        </div>
                      </td>
                      <td data-label="Bills">
                        <Activity r={r} />
                      </td>
                      <td data-label="Committees">
                        {r.committees.length === 0 ? (
                          r.current ? <span className="note">None recorded</span> : null
                        ) : (
                          r.committees.map((c, i) => (
                            <span key={c.committeeId}>
                              {i > 0 ? ", " : ""}
                              <Link className="person-link" href={`/committees/${c.committeeId}`} prefetch={false}>
                                {c.name}
                              </Link>
                              {c.role !== "member" ? <span className="note"> ({roleWord(c.role).toLowerCase()})</span> : null}
                            </span>
                          ))
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </PhoneRows>
        )}
        <Pager
          summary={rangeSummary({ one: "Member", many: "Members" }, data.first, data.rows.length, data.total)}
          firstHref={data.page > 1 ? pageHref(1) : null}
          prevHref={data.page > 1 ? pageHref(data.page - 1) : null}
          nextHref={data.page < data.pages ? pageHref(data.page + 1) : null}
          keep={["color"]}
        />
        {data.rows.length > 0 ? (
          <SourceLine
            sources={[
              ...data.sources,
              // The bill counts and latest activity, which kestrel_ml.members counts each hour.
              ...(data.activityAsOf || activitySort ? [{ adapter: "member-activity", asOf: data.activityAsOf }] : []),
            ]}
            timeZone={sharedZone(data.rows.map((r) => ({ legislature: r.abbr, timeZone: r.timeZone })))}
          />
        ) : null}
      </PeopleFilterPanel>
      </div>

    </PageShell>
  );
});

/**
 * "Makeup of the legislature" (design spec section 6): the seat chart of one chamber, colored by
 * party, committee type, or tenure, with one committee highlighted. Every control is a link or a
 * GET form, so it works without script and the server draws it. Party unity is left out on the
 * public site until it has a precomputed per-member source (decision 0048).
 *
 * The chart names its legislature in a picker of its own on the chamber switch's line (K-198,
 * decision 0283): one choice shows another legislature's makeup, and the list's filters below stay
 * as they are. Every legislature draws the same lines above the chart, so the chart never moves.
 */
function Makeup({
  legName,
  timeZone,
  legAbbr,
  legislatures,
  sides,
  sideNames,
  side,
  mode,
  makeup,
  picked,
  current,
  committeeKey,
}: {
  legName: string;
  /** The chart's legislature's zone, for its source line. */
  timeZone?: string;
  /** The chart's legislature, the picker's value. */
  legAbbr: string;
  /** Every legislature, for the chart's picker. */
  legislatures: { value: string; label: string }[];
  sides: string[];
  /** The chart's chamber names: "Assembly" and "Senate" for California. */
  sideNames: Record<"lower" | "upper", string>;
  side: "lower" | "upper";
  mode: ColorMode;
  makeup: ChamberMakeup;
  /** The highlighted committee, one of the chamber's, or null. */
  picked: string | null;
  current: Record<string, string | undefined>;
  /**
   * The highlight menu's key: the list's `committee` when the list can show the chart's
   * legislature, so the highlight also filters the list, or the chart's own `hl` when it cannot.
   */
  committeeKey: "committee" | "hl";
}) {
  const { head, seats, delegates, count, committees, memberships } = makeup;
  // Only a change to the list's committee filter sends the list back to its first page.
  const href = (changes: Record<string, string | null>) =>
    withQuery(PATH, current, { ...("committee" in changes ? { page: null } : {}), ...changes }) + "#makeup";
  const hidden = Object.entries(current).filter(
    (e): e is [string, string] => !!e[1] && e[0] !== committeeKey && e[0] !== "color" && (committeeKey === "hl" || e[0] !== "page"),
  );
  // The chart draws the highlight and its menu and line itself, so a pick redraws in place (K-427).
  const highlight: Highlight = {
    name: committeeKey,
    committees,
    memberships,
    picked,
    action: PATH,
    hidden,
    color: current.color,
  };
  return (
    <section id="makeup" className="pp-sec pp-band" aria-labelledby="makeup-h">
      <div className="section-head makeup-head">
        <h2 id="makeup-h">Makeup of the legislature</h2>
        <span className="note">
          {/* "House of Representatives, 119th Congress": the session already names Congress (Neon, K-87). */}
          {legName === CONGRESS && head.sessionName ? head.name : `${legName}, ${head.name}`}
          {head.sessionName ? `, ${head.sessionName}` : ""}
        </span>
      </div>
      {/* The picker and the chamber switch share one line for every legislature, so changing
          legislatures never moves the chart or the filters below it (K-183, K-198). */}
      <div className="view-switch makeup-pick">
        <Form action={PATH} scroll={false} data-keep-scroll="" className="menu-form">
          {Object.entries(current)
            // The list's page stays: the chart's legislature does not change the list. Its own
            // highlight belongs to the legislature it leaves.
            .filter(([k, v]) => v && k !== "chart" && k !== "hl" && k !== "color")
            .map(([k, v]) => (
              <input key={k} type="hidden" name={k} value={v} />
            ))}
          <LiveHidden name="color" value={current.color} />
          <span className="label-inline">Chart legislature</span>
          <MenuSelect name="chart" label="Legislature shown in the chart" defaultValue={legAbbr} submitOnChange options={legislatures} />
          <noscript>
            <button className="btn" type="submit">
              Show
            </button>
          </noscript>
        </Form>
        {sides.length > 1 ? (
          <LiveSegmented
            label="Chamber"
            current={side}
            scroll={false}
            keep={["color"]}
            options={[
              { value: "lower", label: sideNames.lower },
              { value: "upper", label: sideNames.upper },
            ].map((o) => ({
              ...o,
              // A highlighted committee sits in one chamber, so switching chambers drops it. Without
              // one, the list's committee filter has nothing to do with the chart and stays.
              href: href({
                makeup: o.value === "lower" ? null : o.value,
                ...(picked ? (committeeKey === "hl" ? { hl: null } : { committee: null }) : {}),
              }),
            }))}
          />
        ) : (
          <span className="note">One chamber</span>
        )}
      </div>
      <div>
        <MakeupChart
          seats={seats}
          mode={mode}
          modes={PUBLIC_CHAMBER_MODES.map((o) => ({
            value: o.value,
            label: o.label,
            href: href({ color: o.value === "party" ? null : o.value }),
          }))}
          label={`${legName} ${head.name} seats`}
          count={count}
          delegates={delegates}
          highlight={highlight}
          empty={<p>No sitting members are recorded for this chamber yet.</p>}
        />
      </div>
      {/* The as-of line sits under its box, as on every other panel (Neon N-17). */}
      <SourceLine sources={[{ adapter: head.adapter, asOf: head.asOf }]} timeZone={timeZone} />
    </section>
  );
}
