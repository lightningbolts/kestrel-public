// The district finder's messages for incomplete and ambiguous addresses. Wording by Neon
// (Gemini), applied verbatim.
export const FINDER_COPY = {
  empty: "Type a street address, city, and state.",
  incomplete: "The Census Bureau could not find that address. Add the city and state or ZIP code, or use your location.",
  choicesHeading: "Several addresses match. Pick yours.",
  choicesMore: "More addresses match. Add the city or ZIP code to narrow the list.",
  otherStateTag: "Outside {state}",
  cancel: "Cancel",
  // Address suggestions and the OpenStreetMap fallback (decision 0133).
  didYouMean: "No exact match. Did you mean one of these?",
  noMatch: "We could not find that address. Add the city and state or ZIP code, or use your location.",
  // The one-line address promise under every field, then a link to the full explanation on /reps
  // (audit 2026-12-06, finding 17). Wording by Neon, applied verbatim.
  privacyNote: "We never store or log your address; we only save your district numbers in a cookie.",
  privacyLink: "How address lookup works",
  howItWorks:
    "As you type, Kestrel's server requests address suggestions from Photon, a free OpenStreetMap search service, so your browser never contacts a third party. When you submit, the Census Bureau's geocoder turns your address into a point on the map, and Kestrel checks that point against the official Census district maps in our database for the maps in effect today. If the Census Bureau cannot find the address, Kestrel checks OpenStreetMap once to suggest close matches. If the geocoder is unavailable, you can share your location and Kestrel matches it directly against official Census district boundaries.",
} as const;

// The address box's suggestion list (components/AddressCombobox.tsx). Wording by Neon (Gemini),
// applied verbatim. "attribution" credits the data, as OpenStreetMap's license requires.
export const SUGGEST_COPY = {
  listLabel: "Address suggestions",
  countOne: "1 address suggestion. Use arrow keys to choose, then press Enter.",
  countMany: "{n} address suggestions. Use arrow keys to choose, then press Enter.",
  attribution: "Address data © OpenStreetMap contributors",
} as const;
