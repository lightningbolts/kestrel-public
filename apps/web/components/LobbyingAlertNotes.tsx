// What a followed organization's or lobbyist's alerts cover: each place it files in, how often that
// place is read, and what its source gives (K-1098, decision 0956).
import { LOBBYING_PLACES } from "@/lib/follow/kinds";

export function LobbyingAlertNotes({ places }: { places: string[] }) {
  const known = places.flatMap((p) => (LOBBYING_PLACES[p] ? [{ abbr: p, ...LOBBYING_PLACES[p] }] : []));
  if (known.length === 0) return null;
  const states = known.some((p) => p.every !== null && p.abbr !== "us" && p.abbr !== "wa");
  return (
    <div className="note">
      {known.map((p) => (
        <p key={p.abbr}>
          {p.every === null
            ? `${p.name}: not read on a schedule yet, so it sends no alerts.`
            : `${p.name}: read ${p.every}. The source gives ${p.gives}${p.bills ? ", with the bills lobbied" : " and names no bills"}.`}
        </p>
      ))}
      {states ? <p>A state alerts on new filings for its current reporting period, not on older ones or corrections.</p> : null}
    </div>
  );
}
