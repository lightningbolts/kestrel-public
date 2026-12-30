// Sponsor names as govinfo prints them, "Rep. McClain, Lisa C. [R-MI-9]", when the ingest has
// not matched the sponsor to a person yet. The page shows the name as a name with its party
// suffix (design spec section 4), never the raw string.

export type RawSponsor = {
  /** "Lisa C. McClain" */
  name: string;
  /** "McClain", for matching a person. */
  familyName: string;
  /** The party letter as printed: "R", "D", "I", "ID". */
  party: string;
  /** "MI" */
  state: string;
  /** "MI-9" for a House member, "MI" for a senator, "MI-AL" for an at-large seat. */
  district: string;
};

const RAW = /^(?:(?:Rep|Sen|Del|Mr|Mrs|Ms)\.\s+|Resident Commissioner\s+)?([^,[\]]+),\s*([^[\]]+?)\s*\[([A-Z]{1,3})-([A-Z]{2})(?:-(\d{1,2}|At Large|AL))?\]\s*$/;

/** The parts of a govinfo sponsor name, or null when it is in some other form. */
export function parseRawSponsor(raw: string): RawSponsor | null {
  const m = RAW.exec(raw.trim());
  if (!m) return null;
  const [, family, given, party, state, seat] = m;
  const district = seat ? `${state}-${/^\d+$/.test(seat) ? String(Number(seat)) : "AL"}` : state!;
  return { name: `${given!.trim()} ${family!.trim()}`, familyName: family!.trim(), party: party!, state: state!, district };
}
