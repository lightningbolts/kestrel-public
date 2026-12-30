// Party letters and colors (design spec section 3: blue Democrats, red Republicans, neutral
// for everyone else; red and blue mean nothing else).
export type PartyKey = "dem" | "rep" | "ind";

export function partyKey(party: string | null | undefined): PartyKey {
  const p = (party ?? "").toLowerCase();
  if (p.startsWith("dem") || p === "d") return "dem";
  if (p.startsWith("rep") || p === "r") return "rep";
  return "ind";
}

// Parties with a usual short form other than their first letter, matched on the name without
// accents and in lower case, in Spanish (as Open States stores Puerto Rico's) or in English.
// All of them keep the neutral color (decision 0406).
const PARTY_ABBR: [RegExp, string][] = [
  [/^(partido nuevo progresista|new progressive)/, "PNP"],
  [/^(partido popular democratico|popular democratic)/, "PPD"],
  [/^(partido independentista puertorriqueno|puerto rican independence)/, "PIP"],
  [/^(proyecto dignidad|project dignity)/, "PD"],
  [/^(movimiento victoria ciudadana|citizens'? victory movement)/, "MVC"],
  [/^progressive/, "Prog"],
];

export function partyLetter(party: string | null | undefined): string {
  const k = partyKey(party);
  if (k === "dem") return "D";
  if (k === "rep") return "R";
  if (!party) return "I";
  const plain = party.normalize("NFD").replace(/[\u0300-\u036f]/g, "").trim().toLowerCase();
  for (const [re, abbr] of PARTY_ABBR) if (re.test(plain)) return abbr;
  return party.slice(0, 1).toUpperCase();
}

/** "D-15", or "D" with no district, or "" with no party. */
export function partySuffix(party: string | null | undefined, district?: string | null): string {
  if (!party) return "";
  return district ? `${partyLetter(party)}-${district}` : partyLetter(party);
}

export const PARTY_GROUPS: { key: PartyKey; name: string }[] = [
  { key: "dem", name: "Democrats" },
  { key: "ind", name: "Independents" },
  { key: "rep", name: "Republicans" },
];
