"use client";
// The vote page's switches (K-326, decision 0399): the seat view, the seat color, the highlighted
// committee, the roll call filter, and the name search redraw from the rows already on the page,
// with no request, and write the new settings into the address with history.replaceState, as
// LengthSwitch does, so a shared or reloaded link opens the same view. Every control is still a
// link or a GET form, so a modified click opens a new tab and the server render works with
// scripts off.
//
// Nothing moves under the reader: the seat views share one box whose height only grows while the
// reader stays (the CSS reserves the map's height), and a roll call filter holds the rows' box at
// its height until the reader scrolls it out of the way.
import { useCallback, useMemo, useRef, useState, type ReactNode } from "react";
import { useSearchParams } from "next/navigation";
import type { CommitteeOption, RollRow, VoteHead } from "@/lib/data/votePage";
import { committeeIndex, MAP_MODES, VOTE_MODES, type CommitteeSeat, type CommitteeSeats, type Tile } from "@/lib/seats";
import { EverySeat, FullRollCall, parseVoteQuery, voteHref, type VoteViewQuery } from "./VoteDetail";

/** Committee seats as the page sends them (seat indexes per committee), or as rows of seats. */
export type Memberships = CommitteeSeats[] | CommitteeSeat[];

const indexed = (seats: RollRow[], memberships: Memberships): CommitteeSeats[] =>
  memberships.length > 0 && "personId" in memberships[0]! ? committeeIndex(seats, memberships as CommitteeSeat[]) : (memberships as CommitteeSeats[]);

/** The seats with `committee` highlighted (or none), and the chair of it, else of the vote's own committee. */
export function withCommittee(
  seats: RollRow[],
  memberships: Memberships,
  committee: string | null,
  own: string | null,
): RollRow[] {
  const ringed = committee ?? own;
  const list = indexed(seats, memberships);
  const on = new Set(list.find((m) => m.id === committee)?.seats ?? []);
  const chairs = new Set(list.find((m) => m.id === ringed)?.chairs ?? []);
  return seats.map((s, i) => ({
    ...s,
    onCommittee: committee ? s.personId !== null && on.has(i) : null,
    chair: s.personId !== null && chairs.has(i),
  }));
}

/** The address without its fragment, so a switch never leaves an anchor that a reload would jump to. */
const bare = (href: string) => href.split("#")[0]!;

/**
 * Hold `el` at least as tall as it is now. With `release`, the hold ends on a scroll once the rows
 * reach below the window's bottom edge, so the box shrinks only out of sight.
 */
function hold(el: HTMLElement | null, release: boolean) {
  if (!el) return;
  const now = el.getBoundingClientRect().height;
  el.style.minHeight = `${Math.max(now, parseFloat(el.style.minHeight) || 0)}px`;
  if (!release || el.dataset.held) return;
  el.dataset.held = "";
  const onScroll = () => {
    if (!el.isConnected) return window.removeEventListener("scroll", onScroll);
    const last = el.lastElementChild ?? el;
    if (last.getBoundingClientRect().bottom < window.innerHeight) return;
    el.style.minHeight = "";
    delete el.dataset.held;
    window.removeEventListener("scroll", onScroll);
  };
  window.addEventListener("scroll", onScroll, { passive: true });
}

export function VoteViews({
  head,
  seats,
  tiles,
  shapeMap,
  split,
  committees,
  memberships,
  initial,
  tilesBase,
  between,
  base = `/votes/${head.id}`,
}: {
  head: VoteHead;
  seats: RollRow[];
  tiles: Tile[];
  shapeMap: string | null;
  split: { district: string; aye: number; nay: number }[];
  committees: CommitteeOption[];
  /** The voters' committee seats as seat indexes per committee (K-340). */
  memberships: Memberships;
  /** The settings the server read from the address, for a render with no live address. */
  initial: VoteViewQuery;
  tilesBase: string | null;
  /** The sections between the seats and the roll call, drawn on the server. */
  between?: ReactNode;
  /** The page's own address: the public vote page's unless a workspace passes its own. */
  base?: string;
}) {
  const search = useSearchParams();
  const [local, setLocal] = useState(initial);
  // The live address is the source of truth, as in LengthSwitch: after Back the restored address
  // shows its own view. `local` stands in where there is no live address.
  const query = useMemo(
    () => (search ? parseVoteQuery((k) => search.get(k), committees) : local),
    [search, committees, local],
  );
  const stage = useRef<HTMLDivElement>(null);
  const rollRows = useRef<HTMLDivElement>(null);

  const apply = useCallback((next: VoteViewQuery, href: string) => {
    setLocal(next);
    // No state of our own: Next.js copies its history entry state in, and keeps useSearchParams in
    // step only for a call whose state is not already its own entry's.
    window.history.replaceState(null, "", bare(href));
  }, []);
  const onNavigate = useCallback(
    (href: string) => {
      const url = new URL(href, "http://x");
      const next = parseVoteQuery((k) => url.searchParams.get(k), committees);
      if (next.view !== query.view || next.color !== query.color) hold(stage.current, false);
      if (next.filter !== query.filter || next.q !== query.q) hold(rollRows.current, true);
      apply(next, href);
    },
    [apply, committees, query],
  );
  const go = (over: Record<string, string | null>) => onNavigate(voteHref(base, query, over));
  // A new committee redraws the seats in place; an id the chamber does not have clears it.
  const onCommittee = (id: string) => go({ committee: committees.some((c) => c.id === id) ? id : null });
  const onSearch = (q: string) => go({ q: q.trim().slice(0, 40) || null });

  const shown = useMemo(
    () => withCommittee(seats, memberships, query.committee, head.committeeId),
    [seats, memberships, query.committee, head.committeeId],
  );
  const href = (over: Record<string, string | null>) => voteHref(base, query, over);
  const modes = query.view === "map" ? MAP_MODES : VOTE_MODES;

  return (
    <>
      <EverySeat
        head={head}
        seats={shown}
        tiles={tiles}
        shapeMap={shapeMap}
        split={split}
        committees={committees}
        picked={query.committee}
        view={query.view}
        mode={query.color}
        modes={modes}
        base={base}
        href={href}
        state={query}
        tilesBase={tilesBase}
        onNavigate={onNavigate}
        onCommittee={onCommittee}
        stageRef={stage}
      />
      {between}
      <FullRollCall
        seats={shown}
        filter={query.filter}
        q={query.q}
        view={query.view}
        base={base}
        href={href}
        state={query}
        onNavigate={onNavigate}
        onSearch={onSearch}
        rowsRef={rollRows}
      />
    </>
  );
}
