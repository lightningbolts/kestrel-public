// Hearings (spec sections 8 and 17, design spec section 9): one section per day, a table of time,
// committee, and bills, and a testimony link where the state has one on file. K-450 (decision 0506)
// adds the hearings that already happened (Past, newest first, paged by keyset) and the bill list's
// way of filtering: chamber, committee, status, bills on the agenda, dates, and search words over
// the committee and the agenda's bills. The address holds every filter.
import type { Metadata } from "next";
import Link from "next/link";
import { Fragment } from "react";
import type { ClientBase } from "pg";
import * as route from "@/lib/route";
import { safeExternalUrl } from "@/lib/url";
import { sharedRead } from "@/lib/cache";
import { HearingFilterPanel } from "@/components/HearingFilters";
import { PageShell } from "@/components/PageShell";
import { Segmented } from "@/components/Segmented";
import { Pager } from "@/components/Pager";
import { SourceLine } from "@/components/SourceLine";
import { RuleDatesList } from "@/components/RuleDatesList";
import { publicRuleDates } from "@/lib/data/ruleDates";
import { dayParam, legislatureParam } from "@/lib/params";
import { keysetPage, PAGE_SIZE, uuidCursor, withQuery } from "@/lib/paging";
import { knownLegislature } from "@/lib/data/known";
import {
  hearingSignups,
  fillLink,
  hearingMenus,
  hearingTotals,
  jurisdiction,
  jurisdictionsWithBills,
  latestRead,
  latestReadNational,
  pastHearingCount,
  pastHearings,
  takesTestimony,
  upcomingHearings,
  withPublic,
  type HearingMenus,
  type HearingRow,
} from "@/lib/data/public";
import { legislatureLabel } from "@/lib/data/bill-filters";
import { committeesFor, membersFor } from "@/lib/data/people";
import { readDistrictCookie } from "@/lib/data/reps";
import type { DistrictChoice } from "@/lib/data/districts";
import { agendaItems, dedupeHearings } from "@/lib/hearingRows";
import { optionalTotal } from "@/lib/optionalTotal";
import { formatCount, formatDate, sharedZone, zoneName } from "@/lib/format";
import {
  AGENDA_KIND_WORDS,
  HEARING_STATUSES,
  hasHearingFilters,
  hearingQuery,
  hearingsHref,
  NO_HEARING_FILTERS,
  parseHearingFilters,
  type HearingFilters,
} from "@/lib/hearing-filters";

export const dynamic = "force-dynamic";

type SP = Record<string, string | string[] | undefined>;

/** The legislature asked for, or null for all legislatures (matching /bills and /executive-orders). */
async function wantedState(sp: SP): Promise<string | null> {
  // Checked first (K-413): an unknown value is dropped, never a cache key.
  return knownLegislature(sp.state);
}

/** "Hearings in Washington", "Hearings in Congress", or "Hearings" for all legislatures. */
export async function generateMetadata({ searchParams }: { searchParams: Promise<SP> }): Promise<Metadata> {
  const wanted = await wantedState(await searchParams);
  if (!wanted) return { title: "Hearings" };
  const state = await sharedRead(["jurisdiction", wanted], (client) => jurisdiction(client, wanted));
  return { title: state ? `Hearings in ${legislatureLabel(state)}` : "Hearings" };
}

/**
 * The reader's own legislators' lists (K-919): ?mine=committees is the hearings of the committees
 * they sit on; ?mine=legislators adds those with a bill they sponsor, the two kinds /reps lists.
 */
type MineList = "committees" | "legislators";
const MINE_WORDS: Record<MineList, string> = {
  committees: "of your legislators' committees",
  legislators: "of your legislators' committees or with a bill they sponsor",
};
/**
 * The most hearings such a list holds, the same ceiling as every other upcoming list (K-930,
 * decision 0831). It was 300 for each committee plus one: thousands of rows for a reader whose
 * legislators sit on a dozen committees, read and printed on every visit.
 */
const MINE_LIMIT = 300;

/**
 * Whose hearings `list` holds, from the finder's cookie: the committees and, for legislators, the
 * sponsors. Read on the page's own connection, not one of its own (K-930).
 */
async function readerHearings(client: ClientBase, choice: DistrictChoice, list: MineList): Promise<{ committeeIds: string[]; sponsorIds: string[] }> {
  const people = (await membersFor(client, choice)).map((m) => m.personId);
  const seats = await committeesFor(client, people);
  return {
    committeeIds: [...new Set([...seats.values()].flat().map((c) => c.committeeId))],
    sponsorIds: list === "legislators" ? people : [],
  };
}

const KIND_WORDS = AGENDA_KIND_WORDS;
/** The note once over the first floor session, which is not a hearing the public may speak at. */
const FLOOR_NOTE = "Floor sessions are listed here, but the public cannot testify at them.";
/** An agenda longer than this folds its rest under one line naming the full count. */
const AGENDA_FOLD_AFTER = 5;

export default route.public(async function HearingsPage({
  searchParams,
}: {
  searchParams: Promise<SP>;
}) {
  const sp = await searchParams;
  const wanted = await wantedState(sp);
  const parsed = parseHearingFilters(sp);
  const asked = parsed.filters;
  const past = asked.view === "past";
  // The same for every reader of this state, so it comes from the shared cache (decision 0037).
  // Upcoming: one week per page (design spec section 4). The first page starts now; a later page
  // starts at local midnight of its first day. `from` must be a real date after today and within a
  // year (K-413): anything else, such as 2026-13-45, shows the first page, before it names an
  // entry. A `to` reads every day from the start through it, at most 92 days, with no week pager.
  // Past (K-450): every hearing from before the upcoming list's start, newest first, 50 a page.
  const known = wanted ? await sharedRead(["jurisdiction", wanted], (client) => jurisdiction(client, wanted)) : null;
  const localToday = wanted && !known ? null : localDay(known?.timezone ?? "America/New_York");
  const from = !localToday
    ? null
    : past
      ? dayParam(asked.from ?? undefined, { max: localToday })
      : dayParam(asked.from ?? undefined, { min: addDays(localToday, 1), max: addDays(localToday, MAX_AHEAD) });
  const upFrom = from ?? localToday;
  const to = !localToday
    ? null
    : past
      ? dayParam(asked.to ?? undefined, { min: from ?? undefined })
      : dayParam(asked.to ?? undefined, { min: upFrom!, max: addDays(upFrom!, MAX_RANGE - 1) });
  const after = past ? uuidCursor(sp.after) : null;
  const filters: HearingFilters = { ...asked, from, to };
  // The reader's own legislators' lists (K-919): the upcoming list alone, and only with the finder's cookie.
  // The cookie is the reader's own, so this list is read fresh and never enters the shared cache;
  // lib/edgeCache.ts already keeps a request with that cookie out of the edge cache.
  // The pills are an extra: a request whose cookies cannot be read gets the plain list.
  const choice = await readDistrictCookie().catch(() => null);
  const mineList: MineList | null = choice && !past && (sp.mine === "committees" || sp.mine === "legislators") ? sp.mine : null;
  const mine = Boolean(choice && mineList);
  const listFilters = {
    chamber: filters.chamber,
    committeeId: filters.committee,
    statuses: filters.statuses,
    withBill: filters.withBill,
    testimony: filters.testimony,
    q: filters.q || null,
  };
  // On the upcoming list, `from` alone only picks the week (the pager's own value), not a filter.
  const filtered = hasHearingFilters(past ? filters : { ...filters, from: null });
  const read = async (client: ClientBase) => {
    const state = wanted ? await jurisdiction(client, wanted) : null;
    if (wanted && !state) return null;
    const today = localDay(state?.timezone ?? "America/New_York");
    const reader = choice && mineList ? await readerHearings(client, choice, mineList) : null;
    const upcoming = async (window: Parameters<typeof upcomingHearings>[1]) => {
      const rows = await upcomingHearings(client, {
        ...window,
        ...listFilters,
        // One query for every committee, up to the list ceiling.
        ...(reader ? { anyOf: reader, limit: MINE_LIMIT } : {}),
      });
      // The query already asks for these; the shared rule has the last word on what takes testimony.
      return filters.testimony ? rows.filter(takesTestimony) : rows;
    };
    const hearings = past
      ? await pastHearings(client, { abbr: state?.abbr ?? null, jurisdictionId: state?.id ?? null, fromDay: from, toDay: to, after, limit: PAGE_SIZE + 1, ...listFilters })
      : to
        ? await upcoming({
            abbr: state?.abbr ?? null,
            ...(from ? { fromDay: from } : { wholeDays: true }),
            days: dayCount(from ?? today, to),
          })
        : await upcoming({ abbr: state?.abbr ?? null, days: WEEK, fromDay: from, wholeDays: true });
    // Every matching past hearing, all pages together: the line over the list says an exact number,
    // never "50 or more" (owner, 2026-12-07; K-625). A count that runs out of time (a broad search
    // over every legislature) leaves the number out instead of failing the page: the savepoint keeps
    // the read's transaction usable for the reads after it.
    let pastTotal: number | null = null;
    if (past) {
      await client.query("savepoint past_count");
      try {
        pastTotal = await pastHearingCount(client, { abbr: state?.abbr ?? null, jurisdictionId: state?.id ?? null, fromDay: from, toDay: to, ...listFilters });
        await client.query("release savepoint past_count");
      } catch {
        await client.query("rollback to savepoint past_count");
      }
    }
    const links = past ? [] : await hearingSignups(client);
    const states = await jurisdictionsWithBills(client);
    const read = state ? await latestRead(client, state.id) : await latestReadNational(client);
    const menus: HearingMenus = state
      ? await hearingMenus(client, state.id)
      : {
          chambers: [
            { kind: "lower", name: "House / Assembly" },
            { kind: "upper", name: "Senate" },
          ],
          committees: [],
        };
    // K-944: the next week's rule hearings and comment deadlines, on the plain upcoming week.
    const rules = !past && !to && !from && !filtered && !mine ? await publicRuleDates(client, state?.abbr ?? null) : null;
    return { state, hearings, pastTotal, links, states, today, from, to, read, menus, rules };
  };
  // Search words go straight to the database, as on the bill list: they rarely repeat. Every other
  // list is a shared entry keyed by checked values only; the plain upcoming week keeps its old key.
  const key = [
    "hearings",
    wanted ?? "all",
    from,
    ...(past || to || filtered
      ? [filters.view, "n", to, filters.chamber, filters.committee, filters.statuses.join(","), filters.withBill, Boolean(filters.testimony), after]
      : []),
  ];
  const data = wanted && !known ? null : filters.q || mine ? await withPublic(read) : await sharedRead(key, read);
  if (!data) {
    return (
      <PageShell crumbs="Kestrel / Hearings" title="Hearings">
        <p className="empty box">We do not cover that legislature.</p>
      </PageShell>
    );
  }
  const menus: HearingMenus = data.menus ?? { chambers: [], committees: [] };
  const page = past ? keysetPage(data.hearings, PAGE_SIZE) : { rows: data.hearings, more: false };
  // A meeting the source lists twice shows once (K-619).
  const hearings: HearingRow[] = dedupeHearings(page.rows);
  // Every hearing Kestrel holds, for the line under the title, as People counts its members.
  // Optional (K-647): when the count fails, the line is left out and the hearings still show.
  const totals = await optionalTotal("/hearings", () =>
    sharedRead(["hearing-totals", data.state?.abbr ?? "all"], (client) => hearingTotals(client, data.state?.id ?? null)),
  );
  // A past hearing takes no testimony, so the Past list has no sign-up column.
  const patterns = new Map<string, string>();
  for (const l of data.links as Array<{ abbr?: string; kind?: string; urlPattern: string }>) {
    if (l.kind && l.kind !== "testimony_signup") continue;
    const abbr = l.abbr ?? data.state?.abbr;
    if (abbr) patterns.set(abbr, l.urlPattern);
  }
  const signup = !past && (data.state ? patterns.has(data.state.abbr) : hearings.some((h) => patterns.has(h.abbr)));
  const days = [...new Set(hearings.map((h) => h.day))];
  // The one note over the page's first floor session (K-596, decision 0624).
  const firstFloorId = hearings.find((h) => h.kind === "floor")?.id ?? null;
  const start = data.from ?? data.today;
  const stateParam = data.state && legislatureParam(sp.state) === data.state.abbr ? data.state.abbr : undefined;
  const query = { ...hearingQuery(stateParam, filters), mine: mineList ?? undefined };
  const week = { ...query, from: undefined, to: undefined };
  const prev = data.from ? addDays(data.from, -WEEK) : null;
  const ranged = Boolean(data.to);
  const place = data.state ? legislatureLabel(data.state) : null;
  // The zone in plain words: "Alaska", not the old parenthetical (finding F29).
  const zone = data.state?.timezone ? zoneName(data.state.timezone).replace(/ Time$/, "") : null;
  const last = page.rows[page.rows.length - 1];
  // One title, as on People and Bills; the week or range is in the line over the list (K-619).
  const title = place ? `Hearings in ${place}` : "Hearings";
  const totalLine =
    totals && totals.hearings > 0
      ? `${formatCount(totals.hearings)} ${totals.hearings === 1 ? "hearing" : "hearings"} ${
          place ? `in ${place}` : `in ${formatCount(totals.legislatures)} ${totals.legislatures === 1 ? "legislature" : "legislatures"}`
        }${totals.since ? ` since ${monthYear(totals.since)}` : ""}.`
      : null;
  const meta = zone ? `All times are in ${zone} time.` : "All times are in each legislature's local time.";
  const byAbbr = new Map(data.states.map((s) => [s.abbr, legislatureLabel(s)]));
  const sourceZone =
    data.state?.timezone ??
    sharedZone(hearings.map((h) => ({ legislature: h.abbr, timeZone: h.timeZone })));
  const committeeName = filters.committee ? (menus.committees.find((c) => c.id === filters.committee)?.name ?? null) : null;
  // The week or range the title used to name (K-619): "in the next 7 days", "week of Dec 14, 2026",
  // or the upcoming range from its first day, which the reader may not have typed.
  const window = past
    ? ""
    : ranged
      ? `, ${formatDate(start)} to ${formatDate(data.to!)}`
      : filtered
        ? ""
        : data.from
          ? `, week of ${formatDate(data.from)}`
          : " in the next 7 days";
  const sentence = hearingSentence(
    past || !ranged ? filters : { ...filters, from: null, to: null },
    past ? (data.pastTotal ?? null) : hearings.length,
    past,
    committeeName,
    menus,
    window,
    mineList ? MINE_WORDS[mineList] : null,
  );
  const clearHref = filtered || mine
    ? hearingsHref(stateParam, { ...filters, chamber: null, committee: null, statuses: [], withBill: false, testimony: false, q: "", from: null, to: null })
    : null;
  return (
    <PageShell
      crumbs="Kestrel / Hearings"
      // The title names the legislature, so no line above it repeats the name (design spec section 10).
      title={title}
      meta={meta}
      below={totalLine ? <p className="k-lede">{totalLine}</p> : undefined}
    >
      <HearingFilterPanel
        state={stateParam}
        filters={filters}
        typed={parsed.typed}
        errors={parsed.errors}
        menus={{
          legislatures: data.states.map((s) => ({ value: s.abbr, label: legislatureLabel(s) })),
          currentState: data.state?.abbr ?? "",
          chambers: menus.chambers,
          committees: menus.committees.map((c) => ({ value: c.id, label: c.name, help: c.chamberName ?? "Joint committee" })),
        }}
        sentence={sentence}
        clearHref={clearHref}
      >
        {/* Plain links, so they work with scripts off. A change of any other filter starts from the
            full list again: the filter form does not know this choice. */}
        {choice && !past ? (
          <Segmented
            label="Your legislature"
            current={mineList ?? (data.state?.abbr === choice.stateAbbr ? "state" : "all")}
            options={[
              { value: "all", label: "All", href: hearingsHref(undefined, NO_HEARING_FILTERS) },
              { value: "state", label: "My state", href: hearingsHref(choice.stateAbbr, NO_HEARING_FILTERS) },
              { value: "committees", label: "My legislators' committees", href: withQuery("/hearings", {}, { mine: "committees" }) },
              // The list /reps continues into: shown while the reader is on it.
              ...(mineList === "legislators"
                ? [{ value: "legislators", label: "Their committees and bills", href: withQuery("/hearings", {}, { mine: "legislators" }) }]
                : []),
            ]}
          />
        ) : null}
        {/* The Hearings board (K-381): each day under its date, a ruled list with no box, and the
            source line beside the week links under it. Every row of every day lays out on one grid
            (K-407, decision 0465): a fixed time column, the committee, its agenda, and the testimony
            button, so the columns line up from day to day. With no sign-up link on file for the
            legislature, and on the Past list, the button's column is left out. */}
        <div className={signup ? "hearings-page" : "hearings-page no-testify"}>
          {place && !signup && !past ? <p className="note">We have no testimony sign-up link on file for {place} yet.</p> : null}
          {mine && data.hearings.length >= MINE_LIMIT ? (
            <p className="note">Showing the first {MINE_LIMIT} hearings. Pick another week or narrow the filters to see the rest.</p>
          ) : null}
          {days.length === 0 ? (
            // The pager under the list links the next week, so the box does not (Neon N-17).
            <p className="empty box">
              {after ? (
                "No earlier hearings."
              ) : mine && !filtered ? (
                `No hearings scheduled ${mineList === "legislators" ? "for your legislators' committees or the bills they sponsor" : "for your legislators' committees"}.`
              ) : filtered ? (
                "No hearings match these filters."
              ) : past ? (
                "No past hearings recorded."
              ) : (
                <>
                  No hearings scheduled.{" "}
                  <Link href={hearingsHref(stateParam, filters, { view: "past" })} data-hold-nav="">
                    See past hearings
                  </Link>
                  .
                </>
              )}
            </p>
          ) : (
            // One table with one header row; each day is a divider row in it, so the columns line up
            // down the whole list, as on People and Bills (K-619, decision 0644).
            <table role="table" className="t log hearings">
              <thead role="rowgroup">
                <tr role="row">
                  <th role="columnheader" className="col-time">Time</th>
                  <th role="columnheader" className="col-committee">Committee</th>
                  <th role="columnheader" className="col-bills">Bills</th>
                  {signup ? (
                    <th role="columnheader">
                      <span className="sr-only">Testimony</span>
                    </th>
                  ) : null}
                </tr>
              </thead>
              {days.map((day) => (
                <tbody role="rowgroup" key={day}>
                  <tr role="row" className="hearing-day-row">
                    <th role="rowheader" scope="colgroup" colSpan={signup ? 4 : 3}>
                      <h2 className="day">{formatDate(day, { weekday: true })}</h2>
                    </th>
                  </tr>
                  {hearings
                    .filter((h) => h.day === day)
                    .map((h) => {
                      const pattern = patterns.get(h.abbr);
                      const url = pattern && takesTestimony(h) ? safeExternalUrl(fillLink(pattern, { hearing: h.sourceKey })) : null;
                      const agenda = safeExternalUrl(h.agendaUrl);
                      const items = agendaItems(h);
                      // The bill numbers take a column of their own only where the agenda names one.
                      const numbered = items.some((i) => i.identifier && i.path);
                      const listClass = numbered ? "plain-list agenda numbered" : "plain-list agenda";
                      const agendaItem = (i: HearingRow["items"][number], n: number) => {
                        // "Other" is the default, unknown kind: it says nothing after the bill.
                        const kindWord = i.kind === "other" ? null : KIND_WORDS[i.kind];
                        return (
                          <li key={n}>
                            {numbered ? (
                              <span className="agenda-bill">
                                {i.identifier && i.path ? (
                                  <Link className="bill-no" href={i.path} prefetch={false}>
                                    {i.identifier}
                                  </Link>
                                ) : null}
                              </span>
                            ) : null}
                            <span className="agenda-what">
                              {i.title ? <span className="clamp-3" title={i.title}>{i.title}</span> : i.description}
                              {kindWord ? <> <span className="note">{kindWord}</span></> : null}
                            </span>
                          </li>
                        );
                      };
                      const firstItems = items.slice(0, AGENDA_FOLD_AFTER);
                      const moreItems = items.slice(AGENDA_FOLD_AFTER);
                      const where = [!data.state ? (byAbbr.get(h.abbr) ?? h.abbr.toUpperCase()) : null, h.chamberName, h.location]
                        .filter(Boolean)
                        .join(" · ");
                      return (
                        <Fragment key={h.id}>
                          {firstFloorId === h.id ? (
                            <tr className="hearing-floor-note">
                              <td role="cell" colSpan={signup ? 4 : 3}>
                                {FLOOR_NOTE}
                              </td>
                            </tr>
                          ) : null}
                          <tr role="row">
                            {/* The row's anchor: a bill page and search link to one hearing here. */}
                            <td role="cell" className="col-time" id={`hearing-${h.id}`}>
                              {h.time}
                              {h.status === "cancelled" ? <div className="result-bad">Cancelled</div> : null}
                              {h.status === "changed" ? <div className="note">Schedule changed</div> : null}
                              {h.status === "held" ? <div className="note">Held</div> : null}
                            </td>
                            <td role="cell" className="col-committee log-main">
                              <span className="hearing-name">
                                {h.committeeId ? (
                                  <Link className="person-link" href={`/committees/${h.committeeId}`} prefetch={false}>
                                    {h.committeeName ?? "Floor session"}
                                  </Link>
                                ) : (
                                  (h.committeeName ?? "Floor session")
                                )}
                              </span>
                              {/* Their own line under the name, at every width (K-927). */}
                              <div className="hearing-links">
                                {agenda ? (
                                  <a className="hearing-agenda" href={agenda} rel="noopener">
                                    Agenda
                                  </a>
                                ) : null}
                                <a className="hearing-agenda" href={`/api/hearings/${h.id}/ics`}>
                                  Add to calendar
                                </a>
                              </div>
                              {where ? <div className="note">{where}</div> : null}
                            </td>
                            <td role="cell" className="col-bills log-end">
                              {items.length === 0 ? (
                                <p className="note">
                                  {agenda ? "No bills listed." : past ? "No agenda available." : "No agenda published yet."}
                                </p>
                              ) : (
                                <>
                                  <ul className={listClass}>{firstItems.map(agendaItem)}</ul>
                                  {moreItems.length > 0 ? (
                                    <details className="agenda-more">
                                      <summary>Show all {formatCount(items.length)} bills</summary>
                                      <ul className={listClass}>
                                        {moreItems.map((i, n) => agendaItem(i, n + AGENDA_FOLD_AFTER))}
                                      </ul>
                                    </details>
                                  ) : null}
                                </>
                              )}
                            </td>
                            {signup ? (
                              <td role="cell" className="col-testify log-end">
                                {url ? (
                                  <a className="btn small" href={url} rel="noopener">
                                    Sign up to testify
                                  </a>
                                ) : null}
                              </td>
                            ) : null}
                          </tr>
                        </Fragment>
                      );
                    })}
                </tbody>
              ))}
            </table>
          )}
          <div className="hearings-foot">
            <SourceLine sources={hearings} fallback={data.read} timeZone={sourceZone} />
            {past ? (
              <Pager
                firstHref={after ? hearingsHref(stateParam, filters) : null}
                firstLabel="Newest hearings"
                nextHref={page.more && last ? withQuery("/hearings", query, { after: last.id }) : null}
                nextLabel="Earlier hearings"
              />
            ) : ranged ? null : (
              <Pager
                firstHref={prev ? withQuery("/hearings", week, {}) : null}
                firstLabel="This week"
                // Past hearings are the Upcoming and Past switch's job (K-927).
                prevHref={prev && prev > data.today ? withQuery("/hearings", week, { from: prev }) : null}
                prevLabel="Earlier week"
                nextHref={withQuery("/hearings", week, { from: addDays(start, WEEK) })}
                nextLabel="Next week"
              />
            )}
          </div>
        </div>
      </HearingFilterPanel>
      {data.rules && data.rules.rows.length > 0 ? (
        <RuleDatesList title="Rule hearings and comment deadlines" rows={data.rules.rows} reads={data.rules.reads} empty="" />
      ) : null}
    </PageShell>
  );
});

/**
 * The line over the list, as the bill list writes one: how many hearings it holds and what narrows
 * them, such as "12 past hearings of Ways and Means, cancelled, matching "water"."
 */
function hearingSentence(
  f: HearingFilters,
  shown: number | null,
  past: boolean,
  committeeName: string | null,
  menus: HearingMenus,
  window = "",
  mine: string | null = null,
): string {
  // With no count (it ran out of time), the line names the list without a number, never a guess.
  let text =
    shown === null
      ? `${past ? "Past hearings" : "Hearings"}${window}`
      : `${shown === 0 ? "No" : formatCount(shown)} ${past ? "past " : ""}${shown === 1 ? "hearing" : "hearings"}${window}`;
  if (mine) text += ` ${mine}`;
  if (committeeName) text += ` of ${committeeName}`;
  else if (f.chamber) text += ` in the ${menus.chambers.find((c) => c.kind === f.chamber)?.name ?? (f.chamber === "lower" ? "House" : "Senate")}`;
  if (f.from && f.to) text += `, ${formatDate(f.from)} to ${formatDate(f.to)}`;
  else if (f.from) text += `, from ${formatDate(f.from)}`;
  else if (f.to) text += `, through ${formatDate(f.to)}`;
  const statuses = f.statuses.map((s) => HEARING_STATUSES.find((x) => x.value === s)!.label.toLowerCase());
  if (statuses.length) text += `, ${statuses.join(" or ")}`;
  if (f.withBill) text += ", with a bill on the agenda";
  if (f.testimony) text += ", open for testimony";
  if (f.q) text += `, matching "${f.q}"`;
  return `${text}.`;
}

/** Whole days from `from` through `to`, both counted. */
function dayCount(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000) + 1;
}

const WEEK = 7;
/** The furthest week ahead a reader may ask for, in days (K-413). */
const MAX_AHEAD = 365;
/** The longest date range the upcoming list reads at once, in days (K-450). */
const MAX_RANGE = 92;

/** "April 2024" from a YYYY-MM-DD date. */
function monthYear(day: string): string {
  return new Date(`${day.slice(0, 7)}-01T00:00:00Z`).toLocaleDateString("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
}

/** Today's date in a time zone, as YYYY-MM-DD. */
function localDay(timeZone: string): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
}

/** A YYYY-MM-DD date moved by whole days. */
function addDays(day: string, n: number): string {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}
