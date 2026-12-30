// Every floor roll call in one legislature (UI test 2026-11-25, N-10; decision 0131): newest first,
// 50 to a page. Each row opens the full roll call at /votes/[id]. The home page's "Recent floor
// votes" links here. K-858 (decision 0766) lays it out as the bill list and the hearings page are:
// the search across the top, the filters (legislature, chamber, vote type, result, dates) folded in
// a column on the left, and the list beside them. Every filter is in the address. A change keeps the
// old rows in place, dimmed, until the new ones arrive, and the columns keep their widths (K-326,
// decision 0399).
import type { Metadata } from "next";
import type { CSSProperties } from "react";
import Link from "next/link";
import { Fragment } from "react";
import type { ClientBase } from "pg";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { FloorVoteFilterPanel } from "@/components/FloorVoteFilters";
import { PageShell } from "@/components/PageShell";
import { Pager } from "@/components/Pager";
import { SourceLine } from "@/components/SourceLine";
import { FloorVoteTally } from "@/components/FloorVoteTally";
import { one } from "@/lib/page";
import { clampedPage, lastPageOf, legislatureParam } from "@/lib/params";
import { rangeSummary, withQuery } from "@/lib/paging";
import { knownLegislature } from "@/lib/data/known";
import {
  FLOOR_ORDER,
  FLOOR_ROLL_CALL_SQL,
  floorVoteRowsSql,
  jurisdiction,
  jurisdictionsWithBills,
  latestRead,
  withPublic,
  type FloorVoteRow,
} from "@/lib/data/public";
import { ALL_FLOOR_VOTES, FLOOR_VOTES_PAGE, floorChambers, floorVotePage, hasAppointmentVotes, parsePage } from "@/lib/data/floorVotes";
import { isNomination, nominationNumber, resultWords } from "@/lib/floorVoteWords";
import { AllFloorVotes } from "./AllFloorVotes";
import { legislatureLabel } from "@/lib/data/bill-filters";
import { readDistrictCookie } from "@/lib/data/reps";
import { formatCount, formatDate } from "@/lib/format";
import { shownTally } from "@/lib/votes";
import { chamberShortName } from "@/lib/chambers";
import {
  FLOOR_VOTE_RESULTS,
  floorVoteQuery,
  floorVotesHref,
  hasFloorVoteFilters,
  NO_FLOOR_VOTE_FILTERS,
  parseFloorVoteFilters,
  type FloorVoteFilters,
} from "@/lib/vote-filters";

export const dynamic = "force-dynamic";

type Search = Record<string, string | string[] | undefined>;

/** The legislature the page lists: the address's, else the reader's district cookie's, else Congress. */
async function wantedState(sp: Search): Promise<string> {
  const cookieState = (await readDistrictCookie())?.stateAbbr;
  // Each value is checked first (K-413): an unknown one is dropped, never a cache key.
  return (await knownLegislature(sp.state)) ?? (await knownLegislature(cookieState)) ?? "us";
}

/** The two ready-made lists behind the quick links (K-919): ?list=close and ?list=breaks. */
type QuickList = "close" | "breaks";
const QUICK_LISTS: { value: QuickList; label: string }[] = [
  { value: "close", label: "Close votes" },
  { value: "breaks", label: "Party breaks" },
];
/** Decided by this many votes or fewer: the workspace's own close-vote rule (insights/votes.py). */
const CLOSE_MARGIN = 3;
/** A ready-made list looks through this many of the newest floor roll calls, and says so. */
const QUICK_SCAN = 500;

/**
 * A ready-made list's roll calls, newest first, at most one page, with how many matched. It reads
 * the newest roll calls from the floor index, the tally each row shows (shownTally: the counted
 * casts, else the printed counts), and the precomputed party breaks, and the page keeps it in the
 * shared cache.
 */
async function quickVotes(client: ClientBase, jurisdictionId: string, list: QuickList): Promise<{ rows: FloorVoteRow[]; matched: number }> {
  const { rows: newest } = await client.query<{ id: string; counts: Record<string, unknown> | null }>(
    `select p.id, p.reported_counts as counts from core.chambers ch
      cross join lateral (
        select v.id, v.reported_counts, v.voted_on, v.voted_at, v.day_seq from core.votes v
         where v.chamber_id = ch.id and ${FLOOR_ROLL_CALL_SQL}
         order by ${FLOOR_ORDER} limit $2) p
      where ch.jurisdiction_id = $1
      order by ${FLOOR_ORDER} limit $2`,
    [jurisdictionId, QUICK_SCAN],
  );
  const matches = new Set<string>();
  if (list === "breaks") {
    const { rows } = await client.query<{ id: string }>(
      "select distinct vote_id as id from ml.member_party_breaks where jurisdiction_id = $1 and vote_id = any($2::uuid[])",
      [jurisdictionId, newest.map((v) => v.id)],
    );
    for (const r of rows) matches.add(r.id);
  } else {
    const close = (t: { aye: number; nay: number }) => t.aye + t.nay > 0 && Math.abs(t.aye - t.nay) <= CLOSE_MARGIN;
    const { rows: counted } = await client.query<{ id: string; aye: number; nay: number; casts: number }>(
      `select vote_id as id, count(*) filter (where position = 'aye')::int as aye,
              count(*) filter (where position = 'nay')::int as nay, count(*)::int as casts
         from core.vote_casts where vote_id = any($1::uuid[]) group by vote_id`,
      [newest.map((v) => v.id)],
    );
    const castsOf = new Map(counted.map((r) => [r.id, r]));
    for (const v of newest) {
      if (close(shownTally({ aye: 0, nay: 0, casts: 0, ...castsOf.get(v.id), reportedCounts: v.counts }))) matches.add(v.id);
    }
  }
  const ids = newest.map((v) => v.id).filter((id) => matches.has(id));
  if (ids.length === 0) return { rows: [], matched: 0 };
  const { rows } = await client.query<FloorVoteRow>(
    floorVoteRowsSql("select v.id, v.voted_on, v.voted_at, v.day_seq from core.votes v where v.id = any($1::uuid[])"),
    [ids.slice(0, FLOOR_VOTES_PAGE)],
  );
  return { rows, matched: ids.length };
}

/** "12 close floor roll calls in Washington, each decided by 3 votes or fewer, among the newest 500." */
function quickSentence(list: QuickList, matched: number, place: string): string {
  const calls = matched === 1 ? "roll call" : "roll calls";
  const what =
    list === "close"
      ? `close floor ${calls} in ${place}, decided by ${CLOSE_MARGIN} votes or fewer`
      : `floor ${calls} in ${place} where a member voted against most of their party`;
  const shown = matched > FLOOR_VOTES_PAGE ? ` This list shows the newest ${FLOOR_VOTES_PAGE}.` : "";
  return `${matched === 0 ? "No" : formatCount(matched)} ${what}, among the newest ${QUICK_SCAN} floor roll calls.${shown}`;
}

/** "Washington floor votes" when the address names a legislature we cover, else "Floor votes" (K-330). */
export async function generateMetadata({ searchParams }: { searchParams: Promise<Search> }): Promise<Metadata> {
  const sp = await searchParams;
  // An unknown legislature is dropped, so the title is the one with none named (K-413).
  if (!(await knownLegislature(sp.state))) return { title: "Floor votes" };
  const wanted = await wantedState(sp);
  const state = await sharedRead(["jurisdiction", wanted], (client) => jurisdiction(client, wanted));
  return { title: state ? `${legislatureLabel(state)} floor votes` : "Floor votes" };
}

export default route.public(async function FloorVotesPage({
  searchParams,
}: {
  searchParams: Promise<Search>;
}) {
  const sp = await searchParams;
  // K-1044: "All legislatures" lists every legislature's floor roll calls, a page at a time by keyset.
  if (one(sp.state)?.trim().toLowerCase() === ALL_FLOOR_VOTES) return <AllFloorVotes sp={sp} />;
  const wanted = await wantedState(sp);
  // A ready-made list takes no other filter; the filter form starts from the full list again.
  const quick = QUICK_LISTS.find((l) => l.value === one(sp.list))?.value ?? null;
  const parsed = parseFloorVoteFilters(quick ? {} : sp);
  const f = parsed.filters;
  const asked = f.chamber;
  const narrowed = Boolean(f.result || f.from || f.to);
  const read = (page: number) => async (client: ClientBase) => {
    const state = await jurisdiction(client, wanted);
    if (!state) return null;
    const chambers = await floorChambers(client, state.id);
    const chamber = chambers.length > 1 ? (chambers.find((c) => c.kind === asked) ?? null) : null;
    // A legislature with no appointment roll call shows every vote, whatever the address asks
    // (decision 0768).
    const appointments = await hasAppointmentVotes(client, state.id);
    const kind = appointments ? f.kind : "all";
    const list = await floorVotePage(client, state.id, {
      chamberId: chamber?.id ?? null,
      page,
      kind,
      result: f.result,
      from: f.from,
      to: f.to,
      q: f.q || null,
      abbr: state.abbr,
    });
    const states = await jurisdictionsWithBills(client);
    const latest = await latestRead(client, state.id);
    return { state, chambers, chamber, appointments, kind, ...list, states, read: latest };
  };
  // The same for every reader of this legislature, so it comes from the shared cache (decision 0037),
  // keyed by checked values only. Search words go straight to the database, as on the bill list and
  // the hearings page: they rarely repeat. A page past the last shows the last page, read under that
  // page's own key (K-413).
  const readQuick = (list: QuickList) => async (client: ClientBase) => {
    const state = await jurisdiction(client, wanted);
    if (!state) return null;
    const chambers = await floorChambers(client, state.id);
    const appointments = await hasAppointmentVotes(client, state.id);
    const found = await quickVotes(client, state.id, list);
    const states = await jurisdictionsWithBills(client);
    const latest = await latestRead(client, state.id);
    return {
      state, chambers, chamber: null, appointments, kind: "all" as const, rows: found.rows, total: found.matched,
      page: 1, limit: FLOOR_VOTES_PAGE, states, read: latest,
    };
  };
  const readPage = (page: number) =>
    quick
      ? sharedRead(["floor-votes-quick", wanted, quick], readQuick(quick))
      : f.q
      ? withPublic(read(page))
      : sharedRead(
          [
            "floor-votes",
            wanted,
            asked,
            page,
            ...(f.kind === "appointments" ? [f.kind] : []),
            ...(narrowed ? ["n", f.result, f.from, f.to] : []),
          ],
          read(page),
        );
  const { data } = await clampedPage(quick ? 1 : parsePage(one(sp.page)), readPage, (d) => lastPageOf(d.total, d.limit));
  if (!data) {
    return (
      <PageShell crumbs="Kestrel / Floor votes" title="Floor votes">
        <p className="empty box">We do not cover that legislature.</p>
      </PageShell>
    );
  }
  const stateParam = legislatureParam(sp.state) === data.state.abbr ? data.state.abbr : undefined;
  // The filters as the list applied them: a chamber the legislature lacks is dropped.
  const filters: FloorVoteFilters = {
    ...f,
    chamber: data.chamber ? (data.chamber.kind as FloorVoteFilters["chamber"]) : null,
    // An entry cached before decision 0768 has neither field: it keeps the address's type.
    kind: data.kind ?? f.kind,
  };
  // Congress confirms nominations; the states confirm appointments (decision 0768).
  const appointmentWord = data.state.abbr === "us" ? "nomination" : "appointment";
  const query = floorVoteQuery(stateParam, filters);
  const at = (n: number) => withQuery("/votes", query, { page: n > 1 ? String(n) : null });
  const last = Math.max(1, Math.ceil(data.total / data.limit));
  // The Chamber column stays when one chamber is chosen, so the switch never moves a column (K-326).
  const showChamber = data.chambers.length > 1;
  // K-1044: the Chamber column is as wide as the legislature's longest chamber name ("Assembly",
  // "House of Delegates"), so no name breaks inside a word; a value from data, so it is inline.
  const chamberCh = Math.max(6, ...data.chambers.map((c) => chamberShortName(c.name).length));
  const place = legislatureLabel(data.state);
  const searched = Boolean(filters.result || filters.q || filters.from || filters.to);
  const appointments = filters.kind === "appointments";
  const clearHref = quick || hasFloorVoteFilters(filters) ? floorVotesHref(stateParam, NO_FLOOR_VOTE_FILTERS, {}) : null;
  const empty = quick
    ? `None of the newest ${QUICK_SCAN} floor roll calls match.`
    : searched
    ? "No floor roll calls match these filters."
    : data.chamber
      ? `No ${data.chamber.name} ${appointments ? `${appointmentWord} ` : ""}floor roll calls are on file.`
      : appointments
        ? `No ${appointmentWord} floor roll calls are on file for this legislature.`
        : "No floor roll calls are on file for this legislature.";
  return (
    <PageShell
      crumbs="Kestrel / Floor votes"
      // The title names the legislature, as on Bills and Hearings (design spec section 10).
      title={`${place} floor votes`}
      meta="Every floor roll call, newest first. Each row opens the full roll call."
    >
      <FloorVoteFilterPanel
        state={stateParam}
        filters={filters}
        typed={parsed.typed}
        errors={parsed.errors}
        // "All legislatures" first, as on the bill, hearing, and people lists (K-1044).
        legislatures={[{ value: ALL_FLOOR_VOTES, label: "All legislatures" }, ...data.states.map((s) => ({ value: s.abbr, label: legislatureLabel(s) }))]}
        currentState={data.state.abbr}
        // The switch names each chamber as the bill and hearing filters do: "House", not "House of
        // Representatives".
        chambers={data.chambers.map((c) => ({ kind: c.kind, name: chamberShortName(c.name) }))}
        appointmentsLabel={data.appointments !== false ? (appointmentWord === "nomination" ? "Nominations" : "Appointments") : null}
        sentence={
          quick
            ? quickSentence(quick, data.total, place)
            : voteSentence(data.total, filters, data.chamber?.name ?? null, place, appointmentWord)
        }
        clearHref={clearHref}
      >
        {/* No box around the list (K-381): a ruled table on the page, as the redesign's other lists. */}
        <div className="floor-votes-page">
          <p className="note">
            Quick links:{" "}
            {QUICK_LISTS.map((l, i) => (
              <Fragment key={l.value}>
                {i > 0 ? ", " : null}
                <Link
                  href={withQuery("/votes", {}, { state: stateParam ?? null, list: l.value })}
                  prefetch={false}
                  aria-current={quick === l.value ? "page" : undefined}
                  data-hold-nav=""
                >
                  {l.label}
                </Link>
              </Fragment>
            ))}
          </p>
          {data.rows.length === 0 ? (
            <p className="empty box">{empty}</p>
          ) : (
            <div className="scroll-x">
              {/* Keyed by the filters and page, so a new list replaces the old one rather than sliding
                  the roll calls the two share into new places (K-326). */}
              <table
                role="table"
                className="t floor-votes"
                key={quick ?? at(data.page)}
                style={showChamber ? ({ "--chamber-ch": chamberCh } as CSSProperties) : undefined}
              >
                <thead role="rowgroup">
                  <tr role="row">
                    <th role="columnheader" className="col-date">Date</th>
                    {showChamber ? <th role="columnheader" className="col-chamber">Chamber</th> : null}
                    <th role="columnheader" className="col-bill">Bill</th>
                    <th role="columnheader" className="col-motion">Motion</th>
                    <th role="columnheader" className="col-result">Result</th>
                    <th role="columnheader" className="col-bar">
                      Aye and Nay
                    </th>
                  </tr>
                </thead>
                <tbody role="rowgroup">
                  {data.rows.map((v) => {
                    const result = resultWords(v);
                    return (
                    <tr role="row" key={v.id}>
                      <td role="cell" className="col-date nowrap">
                        {formatDate(v.votedOn)}
                      </td>
                      {showChamber ? (
                        <td role="cell" className="col-chamber">
                          {chamberShortName(v.chamberName)}
                        </td>
                      ) : null}
                      <td role="cell" className="col-bill">
                        {v.billPath ? (
                          <Link className="bill-no" href={v.billPath} prefetch={false}>
                            {v.billIdentifier}
                          </Link>
                        ) : isNomination(v) ? (
                          <span className="note">
                            {nominationNumber(v.motion) ? `Nomination ${nominationNumber(v.motion)}` : "Nomination"}
                          </span>
                        ) : (
                          <span className="note">No bill</span>
                        )}
                      </td>
                      <td role="cell" className="log-main">
                        <Link href={`/votes/${v.id}`} prefetch={false}>{v.motion}</Link>
                      </td>
                      <td role="cell" className="col-result nowrap">
                        {result ? <span className={result.ok ? "result-ok" : "result-bad"}>{result.text}</span> : null}
                      </td>
                      <td role="cell" className="log-end col-bar">
                        <FloorVoteTally v={v} />
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          <Pager
            summary={rangeSummary({ one: "Roll call", many: "Roll calls" }, (data.page - 1) * data.limit + 1, data.rows.length, data.total)}
            firstHref={data.page > 1 ? at(1) : null}
            prevHref={data.page > 1 ? at(data.page - 1) : null}
            nextHref={!quick && data.page < last ? at(data.page + 1) : null}
          />
          <SourceLine sources={data.rows} fallback={data.read} timeZone={data.state.timezone} />
        </div>
      </FloorVoteFilterPanel>
    </PageShell>
  );
});

/**
 * The line over the list, as the bill list and the hearings page write one: how many roll calls it
 * holds and what narrows them, such as "1,204 floor roll calls in the Senate, failed or not
 * adopted, matching "tariff"."
 */
function voteSentence(
  total: number,
  f: FloorVoteFilters,
  chamberName: string | null,
  place: string,
  appointmentWord = "appointment",
): string {
  const noun = `${f.kind === "appointments" ? `${appointmentWord} ` : ""}floor ${total === 1 ? "roll call" : "roll calls"}`;
  let text = `${total === 0 ? "No" : formatCount(total)} ${noun}`;
  text += chamberName ? ` in the ${chamberName}` : ` in ${place}`;
  if (f.result) text += `, ${FLOOR_VOTE_RESULTS.find((r) => r.value === f.result)!.label.toLowerCase()}`;
  if (f.from && f.to) text += `, ${formatDate(f.from)} to ${formatDate(f.to)}`;
  else if (f.from) text += `, from ${formatDate(f.from)}`;
  else if (f.to) text += `, through ${formatDate(f.to)}`;
  if (f.q) text += `, matching "${f.q}"`;
  return `${text}.`;
}
