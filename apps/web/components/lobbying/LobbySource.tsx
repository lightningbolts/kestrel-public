// The source lines of the lobbying pages (K-939, decision 0840). Washington's cite the Public
// Disclosure Commission through the site's SourceLine. Federal ones name LDA.gov with the date the
// filings were read, as LDA.gov's terms ask (decision 0324), and the page carries the Office of
// Public Records' sentence once, in LdaNotice. No Senate seal anywhere.
import { SourceLine, SourceRows } from "@/components/SourceLine";
import { formatAsOf } from "@/lib/format";
import { sourceName } from "@/lib/sources";
import { LDA_DISCLAIMER, LOBBY_PLACES, filingCalendar } from "@/lib/data/lobbyingLabels";

const EASTERN = "America/New_York";

export const placeZone = (place: string) => filingCalendar(place).zone;

/**
 * One panel's source line. Congress names LDA.gov; every other place cites its source's adapter,
 * which a state added as data brings with its `core.lobby_sources` row (`adapter`).
 */
export function LobbySource({
  place,
  readAt,
  adapter,
}: {
  place: string;
  readAt: Date | string | null | undefined;
  adapter?: string | null;
}) {
  if (place !== "us") {
    return <SourceLine sources={[{ adapter: adapter ?? (place === "wa" ? LOBBY_PLACES.wa!.adapter : null), asOf: readAt ?? null }]} timeZone={placeZone(place)} />;
  }
  return (
    <p className="source">
      {readAt ? `As of ${formatAsOf(readAt, EASTERN)}, retrieved from LDA.gov.` : "Retrieved from LDA.gov; the read time is not recorded."}
    </p>
  );
}

type PlaceSource = { place: string; name: string; readAt: Date | string | null | undefined; adapter?: string | null };

/** "Colorado: the Colorado Secretary of State's lobbying records, as of Dec 24, 2026, 6:00 AM MST". */
function placeSource({ place, name, readAt, adapter }: PlaceSource): string {
  const when = readAt ? formatAsOf(readAt, placeZone(place)) : null;
  // LDA.gov's terms ask for its name with the date it was read (decision 0324).
  if (place === "us") return `${name}: LDA.gov, ${when ? `retrieved ${when}` : "read time not recorded"}`;
  return `${name}: ${sourceName(adapter ?? LOBBY_PLACES[place]?.adapter)}, ${when ? `as of ${when}` : "last read time not recorded"}`;
}

/**
 * The sources of a panel that several places report into: one line with the span of their read times, and
 * "View all N sources", which names each place's own, as on a bill page (K-1049, decision 0918). One place
 * has its plain line.
 */
export function LobbySources({ sources }: { sources: PlaceSource[] }) {
  if (sources.length === 0) return null;
  if (sources.length === 1) return <LobbySource {...sources[0]!} />;
  const at = (s: PlaceSource) => new Date(s.readAt!).getTime();
  const read = sources.filter((s) => s.readAt).sort((a, b) => at(a) - at(b));
  const [oldest, newest] = [read[0], read.at(-1)].map((s) => (s ? formatAsOf(s.readAt, placeZone(s.place)) : null));
  const summary = oldest ? `As of ${oldest === newest ? oldest : `${oldest} to ${newest}`}, from ${sources.length} sources.` : `From ${sources.length} sources.`;
  return <SourceRows rows={sources.map((s) => ({ key: s.place, text: placeSource(s) }))} summary={summary} />;
}

/** Once on a page that shows federal filings. */
export function LdaNotice({ readAt }: { readAt: Date | string | null | undefined }) {
  return (
    <p className="note lobby-lda-note">
      Federal filings are Lobbying Disclosure Act reports retrieved from{" "}
      <a href="https://lda.gov/" rel="noopener">
        LDA.gov
      </a>
      {readAt ? `, most recently on ${formatAsOf(readAt, EASTERN)}` : ""}. {LDA_DISCLAIMER}
    </p>
  );
}

export { money } from "@/lib/data/lobbyingLabels";
