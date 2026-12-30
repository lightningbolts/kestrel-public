// Home "Other legislatures" (design spec section 9): Congress, then the other states on the tile
// map, as the figure beside the home page's headline (K-378). It lists what the /dashboards table
// lists as loaded, from the same read, so the two never disagree; the home state is left out, since the page above is about it. A state with nothing
// loaded, and the home state, keep an empty square so the map keeps the country's shape.
// docs/decisions/0125-home-tile-map.md
import Link from "next/link";
import type { Legislature, SummaryMeasure } from "@/lib/data/dashboards";
import { formatCount, sharedZone } from "@/lib/format";
import { MODES, activeBins, idleWords, quartileBins, type Bin } from "@/lib/map/modes";
import { STATE_TILES } from "@/lib/stateTiles";
import { distinctReads, newestBillRead, readSpanPhrase } from "@/lib/sources";
import { GrowWhen } from "./GrowList";
import { SourceLine, SourceList } from "./SourceLine";

/** A legislature the dashboards table shows figures for, not "Not loaded yet". */
export function isLoaded(l: Legislature): boolean {
  return l.figures.introduced !== undefined;
}

/** The legislatures this panel links: loaded ones, other than the home state when there is one. */
export function otherLegislatures(
  states: Legislature[],
  congress: Legislature | null,
  home: string | null = null,
): { congress: Legislature | null; states: Legislature[] } {
  return {
    congress: congress && isLoaded(congress) ? congress : null,
    states: states.filter((l) => l.abbr !== home && isLoaded(l)),
  };
}

type Read = { adapter: string | null; asOf: Date | string | null };

/**
 * The map's caption: the span of read times across its sources, oldest to newest, and every
 * source folded under "Show all N sources", so the national map never reads as one state's
 * (K-404, decision 0462; T-N9a). One source stays one sentence. Several legislatures: their
 * shared zone, else the site default (decision 0114).
 */
export function OtherSources({ sources, timeZone }: { sources: Read[]; timeZone: string }) {
  const reads = distinctReads(sources);
  const span = readSpanPhrase(reads, timeZone);
  if (reads.length <= 1 || span === null) return <SourceLine sources={sources} timeZone={timeZone} />;
  return (
    <>
      <p className="source">{span}.</p>
      <SourceList reads={reads} timeZone={timeZone} />
    </>
  );
}

/**
 * The figure the tiles are shaded by (K-404, decision 0462): bills with an action in the last
 * seven days when the summary job counted it for any state shown, else bills introduced this
 * session. Both come with legislatures() already; the words are the dashboards map's own.
 */
export function tileMeasure(states: Legislature[]): { measure: SummaryMeasure; words: string } {
  const recent = states.some((l) => l.figures.acted_7d !== undefined);
  return recent ? MODES.recent.scales.count : MODES.bills.scales.count;
}

/**
 * Each state's shade on the tile map, lightest first (s1 to s4). Bills introduced step by quartiles
 * of every state's count. Bills acted on in the last seven days step by quartiles of the active
 * states only: a state at 0 is idle, left unshaded and counted in the idle note, so the many idle
 * states between sessions no longer collapse the steps (K-431, decision 0489).
 */
export function tileShades(
  states: Legislature[],
  measure: SummaryMeasure,
): { bins: Bin[]; shade: (l: Legislature) => string | null; idle: string | null } {
  const values = states.map((l) => l.figures[measure]?.value).filter((v): v is number => v !== undefined);
  const recent = measure === "acted_7d";
  const bins = recent ? activeBins(values) : quartileBins(values);
  const shade = (l: Legislature) => {
    const v = l.figures[measure]?.value;
    if (v === undefined || bins.length === 0 || (recent && v === 0)) return null;
    return (bins.find((b) => v <= b.hi) ?? bins.at(-1)!).cls;
  };
  const idle = recent ? idleWords(values.filter((v) => v === 0).length, measure) : null;
  return { bins, shade, idle };
}

export function OtherLegislatures({
  states,
  congress,
  home = null,
  label = "Other states with bills loaded",
  empty = "No other legislature has bills loaded yet.",
}: {
  states: Legislature[];
  congress: Legislature | null;
  /** The state the page above covers, left out of the map; null on the national home (decision 0153). */
  home?: string | null;
  label?: string;
  empty?: string;
}) {
  const shown = otherLegislatures(states, congress, home);
  const byAbbr = new Map(shown.states.map((l) => [l.abbr, l]));
  const { measure, words } = tileMeasure(shown.states);
  const { bins, shade, idle } = tileShades(shown.states, measure);
  // "Ohio: 112 bills with an action in the last seven days", for the tile's name and title. A
  // count of one takes the singular (audit 2026-12-06, finding 26): "Maine: 1 bill with an action…".
  const what = words.charAt(0).toLowerCase() + words.slice(1).replace(/\.$/, "");
  const one = (v: number) => (v === 1 ? what.replace(/^bills\b/, "bill").replace(/^actions\b/, "action") : what);
  const tileName = (l: Legislature) => {
    const v = l.figures[measure]?.value;
    return v === undefined ? l.name : `${l.name}: ${formatCount(v)} ${one(v)}`;
  };
  const all = [...(shown.congress ? [shown.congress] : []), ...shown.states];
  // The tiles link to each legislature's bills, so each cites its newest bill feed read, not its
  // roster or the census; the caption names each source once, with its newest read, newest first
  // (decision 0393).
  const sources = all
    .map((l) => newestBillRead(l.sources))
    .filter((s): s is NonNullable<typeof s> => s !== null);
  // The hero's figure on the home page (K-378, decision 0449): the map, then its source line as the caption.
  return (
    <figure className="home-map">
      {all.length === 0 ? (
        <p className="note">{empty}</p>
      ) : (
        <>
          {shown.congress ? (
            <p className="home-map-congress">
              <Link href={`/bills?state=${shown.congress.abbr}`}>Congress</Link>
            </p>
          ) : null}
          {shown.states.length > 0 ? (
            <ul className="tilegrid" aria-label={label} data-tilegrid="">
              {STATE_TILES.map(([abbr, col, row]) => {
                const l = byAbbr.get(abbr);
                // Grid placement comes from the layout data, so it is the one inline style allowed.
                const place = { gridColumn: col + 1, gridRow: row + 1 };
                const s = l ? shade(l) : null;
                return l ? (
                  <li key={abbr} style={place} data-abbr={abbr}>
                    <Link href={`/bills?state=${abbr}`} className={s ? `tile-${s}` : undefined} aria-label={tileName(l)} title={tileName(l)}>
                      {abbr.toUpperCase()}
                    </Link>
                  </li>
                ) : (
                  <li key={abbr} style={place} className="tile-off" aria-hidden="true" />
                );
              })}
            </ul>
          ) : null}
          {bins.length > 0 ? (
            <div className="tile-legend">
              <p>{words}</p>
              <ul>
                {bins.map((b) => (
                  <li key={b.cls}>
                    <i className={`swatch tile-${b.cls}`} aria-hidden="true" />
                    {b.lo === b.hi ? formatCount(b.hi) : `${formatCount(b.lo)} to ${formatCount(b.hi)}`}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          <GrowWhen as="p" className="note" data-idle="">
            {idle}
          </GrowWhen>
        </>
      )}
      <figcaption>
        <OtherSources sources={sources} timeZone={sharedZone(all.map((l) => ({ legislature: l.abbr, timeZone: l.timeZone })))} />
      </figcaption>
    </figure>
  );
}
