// The sections of the public vote page below the result box (design spec section 5): every seat,
// members who broke with their party, members who changed sides on the bill, the full roll call,
// and other votes on the bill. They read the rows of lib/data/votePage, so they show the same
// members and counts as the workspace vote page.
//
// K-326 (decision 0399): the vote page's switches (seat view, seat color, committee, roll call
// filter, and name search) render here from the rows already on the page. With `onNavigate` and
// the other handlers, which VoteViews passes, a click redraws in place; without them every
// control is a plain link or GET form, the no-script fallback.
import Link from "next/link";
import type { ReactNode, Ref } from "react";
import type { ChangedSides, CommitteeOption, RollRow, VoteHead } from "@/lib/data/votePage";
import { formatDate } from "@/lib/format";
import {
  colorMode,
  MAP_MODES,
  mapUnit,
  seatCenterLine,
  seatCount,
  shortTitle,
  VOTE_MODES,
  type ColorMode,
  type Seat,
  type Tile,
} from "@/lib/seats";
import { AskAboutButton } from "@/lib/workspace-slots/client";
import { DistrictMapPanel } from "./DistrictMapPanel";
import { CommitteeSelect } from "./CommitteeSelect";
import { PartyGroups } from "./PartyGroups";
import { PersonName } from "./PersonName";
import { SeatChart } from "./SeatChart";
import { Segmented } from "./Segmented";
import { positionWord, VoteMark } from "./Votes";


export const SEAT_VIEWS = [
  { value: "chamber", label: "Chamber" },
  { value: "map", label: "District map" },
  { value: "party", label: "Grouped by party" },
] as const;

export type SeatView = (typeof SEAT_VIEWS)[number]["value"];

export const ROLL_FILTERS = [
  { value: "all", label: "All" },
  { value: "aye", label: "Aye" },
  { value: "nay", label: "Nay" },
  { value: "nv", label: "Not voting" },
  { value: "broke", label: "Broke with party" },
] as const;

export type RollFilter = (typeof ROLL_FILTERS)[number]["value"];

/** The roll call rows drawn before the rest fold under "Show N more members" (K-602). */
export const ROLL_SHOWN = 50;

// A Washington amendment's motion is the clerk's code: "1769 Dye Pg 4 Ln 33". The number names
// the amendment, the next words name its sponsor, and the page, line, or section that the
// amendment changes follows.
const AMENDMENT_CODE =
  /^(\d{1,6})\s+([\p{Lu}][\p{L}'’.-]*(?:\s+[\p{Lu}][\p{L}'’.-]*)*)\s+(?:Pg|Page|Ln|Line|Sec|Section)\.?\s+\d+/u;

/**
 * An amendment vote's title from its motion code (K-602): "Amendment 1769 by Rep. Dye to HB 2034".
 * Null when the motion is not an amendment, names no bill, or cannot be read; the page then keeps
 * the motion as it came. It never guesses what the amendment would do.
 */
export function amendmentTitle(
  motion: string,
  bill: string | null | undefined,
  memberTitle: string | null | undefined,
  motionKind: string,
): string | null {
  if (motionKind !== "amendment" || !bill) return null;
  const match = motion.trim().match(AMENDMENT_CODE);
  if (!match) return null;
  const [, number, sponsor] = match;
  const title = shortTitle(memberTitle);
  return `Amendment ${number} by ${title ? `${title} ` : ""}${sponsor!.replace(/\s+/g, " ")} to ${bill}`;
}

/**
 * The named reasons inside "Not voting" on the roll call filter (finding #15): " (Excused 2)" or
 * " (Excused 1, Absent 1)"; empty when no reason is stored.
 */
export function notVotingBreakdown(seats: readonly { position: string | null }[]): string {
  const parts: string[] = [];
  for (const [position, word] of [
    ["excused", "Excused"],
    ["absent", "Absent"],
    ["present", "Present"],
  ] as const) {
    const n = seats.filter((s) => s.position === position).length;
    if (n > 0) parts.push(`${word} ${n}`);
  }
  return parts.length > 0 ? ` (${parts.join(", ")})` : "";
}

export function side(p: string | null): "aye" | "nay" | "nv" {
  if (p === "aye" || p === "paired_aye") return "aye";
  if (p === "nay" || p === "paired_nay") return "nay";
  return "nv";
}

/**
 * The roll call rows a filter and a name, district, or state search keep. A name search matches
 * when every word is in the printed name or the chart label, so "Anna Moreno", "anna", and
 * "A. Moreno" all find A. Moreno. A search that is a seat's state code ("FL") keeps only that
 * state's senators, so it never also finds a Fletcher (K-330).
 */
export function filterRoll(seats: RollRow[], filter: RollFilter, q: string): RollRow[] {
  const needle = q.trim().toLowerCase();
  const words = needle.split(/\s+/).filter(Boolean);
  // A search with no letters is a district number, not part of a name.
  const byName = /\p{L}/u.test(needle);
  const byState = needle.length === 2 && seats.some((s) => !s.district && s.state?.toLowerCase() === needle);
  const named = (s: RollRow) => {
    if (!byName) return false;
    const hay = `${s.fullName} ${s.name}`.toLowerCase();
    return hay.includes(needle) || words.every((w) => hay.includes(w));
  };
  const found = (s: RollRow) =>
    byState ? !s.district && s.state?.toLowerCase() === needle : named(s) || (s.district ?? "").toLowerCase() === needle;
  return seats.filter(
    (s) => (filter === "all" || (filter === "broke" ? s.brokeWithParty : side(s.position) === filter)) && (!needle || found(s)),
  );
}

/** Where a seat sits: its district, or a U.S. senator's state code, which has no district. */
export function seatPlace(s: RollRow): string | null {
  return s.district ?? s.state ?? null;
}

/**
 * The roll call's place column: "District" where any seat has a district, "State" for a chamber
 * whose seats have states and no districts (the U.S. Senate), and none where no seat has either.
 */
export function placeHeader(seats: RollRow[]): "District" | "State" | null {
  if (seats.some((s) => s.district)) return "District";
  if (seats.some((s) => s.state)) return "State";
  return null;
}

/** The members a roll call filter keeps, as a phrase: "members who voted aye" (K-330). */
const FILTER_MEMBERS: Record<RollFilter, string> = {
  all: "members",
  aye: "members who voted aye",
  nay: "members who voted nay",
  nv: "members who did not vote",
  broke: "members who broke with their party",
};

export function rollCount(seats: RollRow[], f: RollFilter): number {
  return filterRoll(seats, f, "").length;
}

/** A vote's own page: the public one unless a page passes its own (the workspace keeps its links inside). */
const publicVoteHref = (id: string) => `/votes/${id}`;

/** The vote page's query settings as the page parsed them; each form carries the ones it does not edit. */
export type VoteQuery = { view: string; color: string; committee: string | null; filter: string; q: string };

/** The settings as the page reads them, each one checked: unknown values fall back to the defaults. */
export type VoteViewQuery = { view: SeatView; color: ColorMode; committee: string | null; filter: RollFilter; q: string };

/**
 * Reads the vote page's settings from its address (`get` returns a query value or null). The
 * server page and the client switches (K-326) read them alike, so a shared or reloaded link opens
 * the view the reader left. A committee counts only when it is one of the chamber's.
 */
export function parseVoteQuery(get: (key: string) => string | null | undefined, committees: CommitteeOption[]): VoteViewQuery {
  const view = SEAT_VIEWS.find((v) => v.value === get("view"))?.value ?? "chamber";
  const color = colorMode(get("color") ?? undefined, view === "map" ? MAP_MODES : VOTE_MODES);
  const asked = (get("committee") ?? "").toLowerCase();
  const committee = committees.find((c) => c.id.toLowerCase() === asked)?.id ?? null;
  const filter = ROLL_FILTERS.find((f) => f.value === get("filter"))?.value ?? "all";
  const q = (get("q") ?? "").trim().slice(0, 40);
  return { view, color, committee, filter, q };
}

/** The address of the vote page at `base` with `query`, changed by `over`; defaults are left out. */
export function voteHref(base: string, query: VoteViewQuery, over: Record<string, string | null>): string {
  const p = new URLSearchParams();
  const cur: Record<string, string | null> = { ...query, q: query.q || null, ...over };
  for (const [k, v] of Object.entries(cur)) {
    if (!v || DEFAULTS[k] === v) continue;
    p.set(k, v);
  }
  const s = p.toString();
  return s ? `${base}?${s}` : base;
}

/** A link that, given `go`, hands a plain click to it; a modified click opens the link as usual. */
function SwitchLink({ href, go, children }: { href: string; go?: (href: string) => void; children: ReactNode }) {
  return (
    <Link
      href={href}
      scroll={false} data-keep-scroll=""
      onClick={
        go
          ? (e) => {
              if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
              e.preventDefault();
              go(href);
            }
          : undefined
      }
    >
      {children}
    </Link>
  );
}

// The first color of both mode lists (VOTE_MODES and MAP_MODES), which an address leaves out.
const DEFAULTS: Record<string, string> = { view: "chamber", filter: "all", color: "party_vote" };

/** Hidden inputs for every setting in `state` except `own`, leaving out empty values and defaults. */
export function KeepInputs({ state, own }: { state: VoteQuery; own: (keyof VoteQuery)[] }) {
  return (
    <>
      {Object.entries(state)
        .filter(([k, v]) => v && !own.includes(k as keyof VoteQuery) && DEFAULTS[k] !== v)
        .map(([k, v]) => (
          <input key={k} type="hidden" name={k} value={v as string} />
        ))}
    </>
  );
}

function Member({ s }: { s: Seat }) {
  // A roll call lists up to 435 members: no prefetch per name (decision 0398, K-340).
  return (
    <PersonName
      id={s.personId}
      name={`${s.title ? `${s.title} ` : ""}${s.name}`}
      party={s.party}
      district={s.district ?? s.state}
      prefetch={false}
    />
  );
}

/**
 * The Ask Kestrel questions for a roll call (K-920, decision 0821): who broke with their party and
 * the committees they sit on, and how a committee's members voted. Each names the roll call and the
 * bill by the ids the assistant's get_vote and get_bill take, so it never has to guess which vote
 * is meant. The committee is the highlighted one, else the vote's own, else those the bill was sent to.
 */
export function voteQuestions(
  head: Pick<VoteHead, "id" | "abbr" | "sessionName" | "billId" | "billIdentifier" | "committeeId" | "committeeName">,
  broke: boolean,
  picked: CommitteeOption | null,
): { label: string; question: string }[] {
  const facts = [
    head.abbr?.toUpperCase(),
    head.sessionName,
    head.billIdentifier,
    head.billId ? `bill_id ${head.billId}` : null,
    `vote_id ${head.id}`,
  ].filter(Boolean);
  const at = `Roll call: ${facts.join(", ")}.`;
  const own = head.committeeId && head.committeeName ? { id: head.committeeId, name: head.committeeName } : null;
  const committee = picked ?? own;
  const out: { label: string; question: string }[] = [];
  if (broke) {
    out.push({
      label: "Ask about party breaks",
      question: `Which members broke with their party on this roll call, and which committees do they sit on? ${at}`,
    });
  }
  if (committee || head.billId) {
    out.push({
      label: "Ask about committee members",
      question: committee
        ? `How did each member of the ${committee.name} committee (committee_id ${committee.id}) vote on this roll call? ${at}`
        : `How did the members of each committee this bill was referred to vote on this roll call? ${at}`,
    });
  }
  return out;
}

export function EverySeat({
  head,
  seats,
  tiles,
  shapeMap = null,
  split,
  committees,
  picked,
  view,
  mode,
  modes,
  base,
  href,
  state,
  tilesBase,
  onNavigate,
  onCommittee,
  stageRef,
}: {
  head: VoteHead;
  seats: RollRow[];
  tiles: Tile[];
  shapeMap?: string | null;
  split: { district: string; aye: number; nay: number }[];
  committees: CommitteeOption[];
  picked: string | null;
  view: SeatView;
  mode: ColorMode;
  modes: { value: ColorMode; label: string }[];
  base: string;
  href: (over: Record<string, string | null>) => string;
  state: VoteQuery;
  /** The map tiles' base URL, read on the server (lib/map/tiles); left out, the panel reads it. */
  tilesBase?: string | null;
  /** Redraws the view an address names, in place (K-326). */
  onNavigate?: (href: string) => void;
  /** Highlights a committee (its id, or "" for none) in place (K-326). */
  onCommittee?: (id: string) => void;
  /** The box the views share, whose height the switches hold (K-326). */
  stageRef?: Ref<HTMLDivElement>;
}) {
  const onCommitteeSeats = picked ? seats.filter((s) => s.onCommittee) : [];
  // A floor vote's arc is the chamber's voting seats, with its vacant seats dashed (K-602); a
  // committee vote draws only the committee's members, so it has no chamber count.
  const count = head.committeeId || head.committeeName ? undefined : seatCount(head.chamberSeats, seats.length);
  // The recorded totals, so the line agrees with the threshold sentence even when a member is unmatched.
  const voting = head.aye + head.nay;
  // The color and committee controls keep their row in every view, hidden where they do not
  // apply, so a switch to Grouped by party never pulls the seats up (K-326).
  const colorOff = view === "party";
  const committeeOff = view !== "chamber";
  const questions = voteQuestions(
    head,
    seats.some((s) => s.brokeWithParty),
    committees.find((c) => c.id === picked) ?? null,
  );
  return (
    <section className="section" id="seats" aria-labelledby="seats-h">
      <div className="section-head">
        <h2 id="seats-h">Every seat</h2>
        {questions.length > 0 ? (
          <div className="row">
            {questions.map((q) => (
              <AskAboutButton key={q.label} small label={q.label} question={q.question} />
            ))}
          </div>
        ) : null}
      </div>
      {/* One row of controls, each with its label above it (K-381): the seat view, then the color
          and committee controls, which keep their own box so a view they do not apply to hides them. */}
      <div className="seat-bar">
        <div className="view-switch seat-control">
          <span className="k-label" aria-hidden="true">
            Seat view
          </span>
          <Segmented
            label="Seat view"
            current={view}
            scroll={false}
            onNavigate={onNavigate}
            options={SEAT_VIEWS.map((v) => ({ value: v.value, label: v.label, href: href({ view: v.value, color: null }) }))}
          />
        </div>
        {/* A control that does not apply is inert as well as unseen, so no click reaches it (K-330). */}
        <div className="seat-controls" data-off={colorOff ? "" : undefined} inert={colorOff || undefined}>
          <div className="seat-control">
            <span className="k-label" aria-hidden="true">
              Color seats by
            </span>
            <Segmented
              label="Color seats by"
              current={mode}
              scroll={false}
              onNavigate={onNavigate}
              options={modes.map((m) => ({ value: m.value, label: m.label, href: href({ color: m.value }) }))}
            />
          </div>
          {committees.length > 0 ? (
            <form
              method="get"
              action={`${base}#seats`}
              className="inline-form menu-form"
              data-off={committeeOff ? "" : undefined}
              inert={committeeOff || undefined}
              onSubmit={
                onCommittee
                  ? (e) => {
                      e.preventDefault();
                      onCommittee(String(new FormData(e.currentTarget).get("committee") ?? ""));
                    }
                  : undefined
              }
            >
              <KeepInputs state={{ ...state, view, color: mode }} own={["committee"]} />
              <CommitteeSelect picked={picked} committees={committees} onChange={onCommittee} />
              {/* With the menu redrawing in place, the button is only for readers without scripts (decision 0067). */}
              {onCommittee ? (
                <noscript>
                  <button className="btn" type="submit">
                    Show
                  </button>
                </noscript>
              ) : (
                <button className="btn" type="submit">
                  Show
                </button>
              )}
            </form>
          ) : null}
        </div>
      </div>
      <div className="seat-body">
        {/* The line is kept with no committee picked, so picking one never moves the chart (K-198),
            and in every view, so a view switch never moves it either (K-326). */}
        {committees.length > 0 ? (
          <p className="note seat-note">
            {view === "chamber" && picked ? `${onCommitteeSeats.length} of ${seats.length} members highlighted.` : null}
          </p>
        ) : null}
        <div className="seat-stage" ref={stageRef}>
          {view === "chamber" ? (
            <SeatChart
              seats={seats}
              mode={mode}
              label={`${head.chamberName} seats, ${head.aye} aye and ${head.nay} nay`}
              center={seatCenterLine(head.threshold, head.needed, voting)}
              count={count}
            />
          ) : view === "map" ? (
            <DistrictMapPanel
              voteId={head.id}
              tiles={tiles}
              seats={seats}
              mode={mode}
              label={`${head.chamberName} ${mapUnit(head.chamberId) === "state" ? "states" : "districts"}`}
              shapeMap={shapeMap}
              split={split}
              unit={mapUnit(head.chamberId)}
              tilesBase={tilesBase}
            />
          ) : (
            <PartyGroups seats={seats} />
          )}
        </div>
      </div>
    </section>
  );
}

/**
 * Broke with their party: each member, their vote, and their party's majority. The public page
 * leaves out the party-break count this session, which needs the session-wide party unity view
 * (decision 0048); the workspace page reads it and passes `sessionBreaks`.
 */
export function BrokeWithParty({ seats, sessionBreaks = false }: { seats: RollRow[]; sessionBreaks?: boolean }) {
  const breaks = seats.filter((s) => s.brokeWithParty);
  return (
    <section className="section" aria-labelledby="breaks-h">
      <div className="section-head">
        <h2 id="breaks-h">Broke with their party</h2>
        {breaks.length > 0 ? <p className="k-src">{`${breaks.length} ${breaks.length === 1 ? "member" : "members"}`}</p> : null}
      </div>
      {breaks.length === 0 ? (
        <p className="empty box">None on this roll call.</p>
      ) : (
        <div className="box scroll-x">
          <table className="t stack">
            <thead>
              <tr>
                <th>Member</th>
                <th>Vote</th>
                <th>Party majority</th>
                {sessionBreaks ? <th className="num">Party breaks this session</th> : null}
              </tr>
            </thead>
            <tbody>
              {breaks.map((s) => (
                <tr key={s.key}>
                  <td>
                    <Member s={s} />
                  </td>
                  <td data-label="Vote">
                    <VoteMark position={s.position ?? ""} />
                  </td>
                  <td data-label="Party majority">{s.partyMajority ? positionWord(s.partyMajority) : ""}</td>
                  {sessionBreaks ? (
                    <td className="num" data-label="Party breaks this session">
                      {s.breaksThisSession}
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function ChangedSidesTable({
  changed,
  voteHref = publicVoteHref,
}: {
  changed: ChangedSides;
  voteHref?: (id: string) => string;
}) {
  if (changed.members.length === 0) return null;
  return (
    <section className="section" aria-labelledby="changed-h">
      <div className="section-head">
        <h2 id="changed-h">Changed sides on this bill</h2>
        <span className="note">{changed.members.length}</span>
      </div>
      <div className="box scroll-x">
        <table className="t">
          <thead>
            <tr>
              <th>Member</th>
              {changed.rollCalls.map((r) => (
                <th key={r.id} title={r.motion}>
                  <Link href={voteHref(r.id)} prefetch={false}>{formatDate(r.votedOn)}</Link>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {changed.members.map((m) => (
              <tr key={m.personId}>
                <td>
                  <PersonName id={m.personId} name={m.name} party={m.party} district={m.district} prefetch={false} />
                </td>
                {changed.rollCalls.map((r) => (
                  <td key={r.id}>{m.positions[r.id] ? <VoteMark position={m.positions[r.id]!} /> : ""}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export function FullRollCall({
  seats,
  filter,
  q,
  view,
  base,
  href,
  state,
  onNavigate,
  onSearch,
  rowsRef,
}: {
  seats: RollRow[];
  filter: RollFilter;
  q: string;
  view: SeatView;
  base: string;
  href: (over: Record<string, string | null>) => string;
  state: VoteQuery;
  /** Redraws the roll call an address names, in place (K-326). */
  onNavigate?: (href: string) => void;
  /** Searches the roll call in place (K-326). */
  onSearch?: (q: string) => void;
  /** The box the rows sit in, whose height a filter holds until the reader scrolls (K-326). */
  rowsRef?: Ref<HTMLDivElement>;
}) {
  const rows = filterRoll(seats, filter, q);
  const more = Math.max(rows.length - ROLL_SHOWN, 0);
  const place = placeHeader(seats);
  const members = FILTER_MEMBERS[filter];
  const noneText = !q ? "No members match this filter." : `No ${members} match "${q}".`;
  // A way back from an empty list: a search clears the search, a filter shows every member. With
  // every member already shown, there is nothing to go back to.
  const back = q ? (
    <>
      <SwitchLink href={href({ q: null }) + "#roll-call"} go={onNavigate}>
        Clear search
      </SwitchLink>
      .
    </>
  ) : filter !== "all" ? (
    <>
      <SwitchLink href={href({ filter: "all" }) + "#roll-call"} go={onNavigate}>
        Show all members
      </SwitchLink>
      .
    </>
  ) : null;
  const none = back ? (
    <>
      {noneText} {back}
    </>
  ) : (
    noneText
  );
  return (
    <section className="section" aria-labelledby="roll-call">
      <div className="section-head">
        <h2 id="roll-call">Full roll call</h2>
      </div>
      <div className="seat-controls">
        <Segmented
          label="Filter the roll call"
          current={filter}
          scroll={false}
          onNavigate={onNavigate}
          options={ROLL_FILTERS.map((f) => ({
            value: f.value,
            label: `${f.label} ${rollCount(seats, f.value)}${f.value === "nv" ? notVotingBreakdown(seats) : ""}`,
            href: href({ filter: f.value }) + "#roll-call",
          }))}
        />
        <form
          method="get"
          action={`${base}#roll-call`}
          className="inline-form menu-form"
          onSubmit={
            onSearch
              ? (e) => {
                  e.preventDefault();
                  onSearch(String(new FormData(e.currentTarget).get("q") ?? ""));
                }
              : undefined
          }
        >
          <KeepInputs state={{ ...state, view, filter }} own={["q"]} />
          {/* The label is read aloud and shown as the field's placeholder (K-381, as the Vote board). */}
          <label htmlFor="rc-q" className="sr-only">
            Name or district
          </label>
          {/* Keyed by the search, so clearing it elsewhere empties the field. */}
          <input
            key={q}
            id="rc-q"
            name="q"
            type="search"
            defaultValue={q}
            size={16}
            maxLength={40}
            placeholder="Name or district"
          />
          <button className="btn" type="submit">
            Search
          </button>
        </form>
      </div>
      <div className="roll-rows" ref={rowsRef}>
        {rows.length === 0 ? (
          <p className="empty box">{none}</p>
        ) : (
          <>
            <div className="box scroll-x">
              {/* Keyed by the filter and search, so a new filter draws new rows rather than sliding the
                  members both keep into new places (K-326). */}
              <table className="t stack roll-call" key={`${filter}:${q}`}>
                <thead>
                  <tr>
                    <th className="col-member">Member</th>
                    {place ? <th className="num col-district">{place}</th> : null}
                    <th className="col-vote">Vote</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((s, i) => (
                    <tr
                      key={s.key}
                      className={
                        [s.brokeWithParty ? "broke" : "", i >= ROLL_SHOWN ? "roll-extra" : ""].filter(Boolean).join(" ") || undefined
                      }
                    >
                      <td>
                        <Member s={s} />
                      </td>
                      {place ? (
                        <td className="num" data-label={place}>
                          {seatPlace(s) ?? ""}
                        </td>
                      ) : null}
                      <td data-label="Vote">
                        <VoteMark position={s.position ?? ""} />
                        {s.brokeWithParty ? <span className="note">, broke with party</span> : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {/* The rows stay in the page so readers without scripts see every member; with scripts
                on, CSS hides the rest until this disclosure opens (K-602). */}
            {more > 0 ? (
              <details className="roll-more">
                <summary className="btn">{`Show ${more} more members`}</summary>
              </details>
            ) : null}
          </>
        )}
        {/* The filter counts say how many each filter keeps; only a search needs its own count. */}
        {q && rows.length > 0 ? (
          <p className="note mt-2">
            {`${rows.length} of ${filter === "all" ? seats.length : rollCount(seats, filter)} ${members} ${rows.length === 1 ? "matches" : "match"} "${q}".`}
          </p>
        ) : null}
      </div>
    </section>
  );
}

export function OtherVotes({
  others,
  voteHref = publicVoteHref,
}: {
  others: {
    id: string;
    votedOn: string;
    motion: string;
    chamberName: string;
    committeeName?: string | null;
    aye: number;
    nay: number;
    recordKind: string;
  }[];
  voteHref?: (id: string) => string;
}) {
  if (others.length === 0) return null;
  return (
    <section className="section" aria-labelledby="others-h">
      <div className="section-head">
        <h2 id="others-h">Other votes on this bill</h2>
      </div>
      <div className="box scroll-x">
        <table className="t">
          <thead>
            <tr>
              <th>Date</th>
              <th>Where</th>
              <th>Motion</th>
              <th className="num">Aye</th>
              <th className="num">Nay</th>
            </tr>
          </thead>
          <tbody>
            {others.map((o) => (
              <tr key={o.id}>
                <td className="nowrap">{formatDate(o.votedOn)}</td>
                <td>{o.committeeName ?? o.chamberName}</td>
                <td>
                  <Link href={voteHref(o.id)}>{o.motion}</Link>
                </td>
                <td className="num">{o.recordKind === "roll_call" ? o.aye : ""}</td>
                <td className="num">{o.recordKind === "roll_call" ? o.nay : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
