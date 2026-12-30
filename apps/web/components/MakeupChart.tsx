"use client";
// The people page's "Makeup of the legislature" seat chart with its "Color seats by" switch
// (design spec sections 2 and 6). A color choice redraws only the chart and its legend, in place:
// no request, no scroll, and the address follows with history.replaceState so it stays a working
// link (UI test 2026-11-25, F-07; decision 0126). Each choice is still a link to the same view, so
// a modified click opens it and the switch works with scripts off. The color shown follows the live
// address, so Back and Forward bring back the color their page had.
//
// The "Highlight committee" menu redraws in place too (K-427, decision 0485): the page sends each
// committee's seats once with the chart, so a pick redraws the seats, the "N of M members" line,
// and the committee link at once, and the address follows with history.replaceState. When the
// highlight is the list's own `committee` filter, the list below follows in a transition after
// the chart has redrawn; a later pick replaces an earlier one still on its way. With scripts off,
// the menu is a native select in a GET form with its own button, as before (decision 0067).
import Form from "next/form";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState, useTransition, type ReactNode } from "react";
import { CommitteeSelect } from "./CommitteeSelect";
import { LiveHidden } from "./QueryLink";
import { Segmented } from "./Segmented";
import { SeatChart } from "./SeatChart";
import { replaceQuery } from "@/lib/liveQuery";
import { highlightSeats, type ColorMode, type CommitteeSeats, type Seat, type SeatCount } from "@/lib/seats";

/** The color the address asks for: its `color` key when that is one of `modes`, and Party (the
 * default the server leaves out of the address) otherwise. With no live address (rendering
 * outside the router), the server's `fallback`. */
export function modeFromAddress(
  live: { get(k: string): string | null } | null,
  modes: readonly { value: ColorMode }[],
  fallback: ColorMode,
): ColorMode {
  if (!live) return fallback;
  const v = live.get("color");
  const hit = modes.find((m) => m.value === v);
  if (hit) return hit.value;
  return modes.some((m) => m.value === "party") ? "party" : fallback;
}

/** The committee the address highlights: its `name` key when that is one of `committees`, else none.
 * With no live address (rendering outside the router), the server's `fallback`. */
export function committeeFromAddress(
  live: { get(k: string): string | null } | null,
  name: string,
  committees: readonly { id: string }[],
  fallback: string | null,
): string | null {
  if (!live) return fallback;
  const v = live.get(name);
  return v && committees.some((c) => c.id === v) ? v : null;
}

/** What the chart needs to highlight a committee in place, and the GET form for readers without scripts. */
export type Highlight = {
  /** The address key: the list's `committee`, so the list filters too, or the chart's own `hl`. */
  name: "committee" | "hl";
  committees: { id: string; name: string }[];
  /** Each committee's seats as indexes into `seats` (lib/seats.ts committeeIndex). */
  memberships: CommitteeSeats[];
  /** The committee the server drew, or null. */
  picked: string | null;
  /** The form's action and the other settings it sends, for readers without scripts. */
  action: string;
  hidden: [string, string][];
  /** The color the server drew, which the form takes from the live address. */
  color?: string;
};

type ChartProps = {
  seats: Seat[];
  mode: ColorMode;
  /** Each color choice and its address, for the link with scripts off. */
  modes: { value: ColorMode; label: string; href: string }[];
  label: string;
  center?: string | null;
  /** The chamber's seats, vacancies, and delegates (decision 0263). */
  count?: SeatCount;
  /** Members without a floor vote, listed apart under the chart. */
  delegates?: Seat[];
  /** Other controls on the switch's line, such as the committee picker. */
  controls?: ReactNode;
  /** A line between the controls and the chart. */
  note?: ReactNode;
  /** What shows instead of a chart with no seats. */
  empty: ReactNode;
  /** A committee highlight drawn in place, with its own menu and line (K-427). */
  highlight?: Highlight;
};

export function MakeupChart(props: ChartProps) {
  return props.highlight ? <HighlightChart {...props} highlight={props.highlight} /> : <ChartBody {...props} />;
}

/** The address without its fragment, so the list request never jumps to an anchor. */
function hereWith(changes: Record<string, string | null>): string {
  const url = new URL(window.location.href);
  for (const [k, v] of Object.entries(changes)) {
    if (v) url.searchParams.set(k, v);
    else url.searchParams.delete(k);
  }
  return url.pathname + url.search;
}

function HighlightChart({ highlight, seats, controls, note, ...rest }: ChartProps & { highlight: Highlight }) {
  const { name, committees, memberships, picked: served, action, hidden, color } = highlight;
  const router = useRouter();
  const [listPending, startList] = useTransition();
  const address = committeeFromAddress(useSearchParams(), name, committees, served);
  // A pick shows at once and holds until the address names it. Its own earlier picks, and the
  // address it started from, may still pass through the address meanwhile; anything else (Back,
  // Forward, a link) is the reader's new choice, and the address decides again.
  const [own, setOwn] = useState<{ value: string | null; from: string | null; picks: (string | null)[] } | null>(null);
  useEffect(() => {
    setOwn((o) => (!o || o.value === address || (o.from !== address && !o.picks.includes(address)) ? null : o));
  }, [address]);
  const picked = own ? own.value : address;
  const shown = useMemo(() => highlightSeats(seats, memberships, picked), [seats, memberships, picked]);
  const pick = (value: string) => {
    const id = committees.some((c) => c.id === value) ? value : null;
    if (id === picked) return;
    setOwn((o) => ({ value: id, from: o ? o.from : address, picks: [...(o?.picks ?? []), id] }));
    // The list's committee filter sends the list back to its first page.
    const changes: Record<string, string | null> = name === "committee" ? { committee: id, page: null } : { hl: id };
    replaceQuery(changes);
    if (name === "committee") {
      const href = hereWith(changes);
      // After the chart's redraw: the list follows in a transition, and the router drops a request
      // a later pick replaces, so the last pick's list is the one that lands.
      startList(() => router.replace(href, { scroll: false }));
    }
  };
  // A color switch while the list is on its way replaces the pending request in the router's
  // queue (it is a navigation too), so ask for the list again at the address it now names.
  const onColor = () => {
    if (name === "committee" && listPending) startList(() => router.replace(hereWith({}), { scroll: false }));
  };
  const pickedName = committees.find((c) => c.id === picked)?.name;
  const onCommittee = shown.filter((s) => s.onCommittee).length;
  return (
    <ChartBody
      {...rest}
      seats={shown}
      onColor={onColor}
      controls={
        <>
          {controls}
          {committees.length > 0 ? (
            <Form action={action} scroll={false} data-keep-scroll="" className="inline-form menu-form">
              {hidden.map(([k, v]) => (
                <input key={k} type="hidden" name={k} value={v} />
              ))}
              {/* The color changes on the client, so the form reads it from the address. */}
              <LiveHidden name="color" value={color} />
              <CommitteeSelect name={name} picked={picked} committees={committees} onChange={pick} />
              <noscript>
                <button className="btn" type="submit">
                  Show
                </button>
              </noscript>
            </Form>
          ) : null}
        </>
      }
      note={
        <>
          {note}
          {/* The line is kept with no committee picked, so picking one never moves the chart (K-198). */}
          {committees.length > 0 ? (
            <p className="note seat-note">
              {picked ? (
                <>
                  <Link href={`/committees/${picked}`}>{pickedName}</Link>: {onCommittee} of {shown.length} members
                  highlighted; the chair is ringed.
                </>
              ) : null}
            </p>
          ) : null}
        </>
      }
    />
  );
}

function ChartBody({
  seats,
  mode: initialMode,
  modes,
  label,
  center,
  count,
  delegates,
  controls,
  note,
  empty,
  onColor,
}: Omit<ChartProps, "highlight"> & { onColor?: () => void }) {
  const addressMode = modeFromAddress(useSearchParams(), modes, initialMode);
  // A click shows its color at once; once the address moves (the click's own replaceState, or Back
  // and Forward), the address decides again.
  const [picked, setPicked] = useState<ColorMode | null>(null);
  useEffect(() => setPicked(null), [addressMode]);
  const mode = picked ?? addressMode;
  const choose = (href: string) => {
    const value = modes.find((m) => m.href === href)?.value ?? addressMode;
    setPicked(value);
    // Party is the default and stays out of the address, as the server writes it.
    replaceQuery({ color: value === "party" ? null : value });
    onColor?.();
  };
  return (
    <>
      <div className="seat-controls">
        <Segmented label="Color seats by" current={mode} scroll={false} onNavigate={choose} options={modes} />
        {controls}
      </div>
      {note}
      {seats.length === 0 ? empty : <SeatChart seats={seats} mode={mode} label={label} center={center} count={count} delegates={delegates} ring="chair" />}
    </>
  );
}
