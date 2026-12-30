// The words on the workspace district map (K-239, decision 0315). Placeholder words until Neon's
// (Gemini) arrive; the pull request lists them. Site prose is applied verbatim once it does.
export const WS_DISTRICT_COPY = {
  note: "Where your tracked bills' sponsors, committee members, and votes sit",
  layers: {
    congress: "U.S. House",
    upper: "State senate",
    lower: "State house",
  },
  layerLabel: "Map",
  legislatureLabel: "State",
  modeLabel: "Shade map by",
  modes: {
    sponsored: "Sponsored",
    gatekeeper: "In their committee",
    with_us: "Voted with you",
    against_us: "Voted against you",
  },
  words: {
    sponsored: "Shaded by tracked bills a district's member sponsors or cosponsors. Select a district to view them.",
    gatekeeper:
      "Shaded by tracked bills held in a committee a district's member sits on. Select a district to view them.",
    with_us:
      "Shaded by tracked bills where a district's member last voted with your position. Select a district to view them.",
    against_us:
      "Shaded by tracked bills where a district's member last voted against your position. Select a district to view them.",
  },
  reached: "{n} {have} at least one.",
  noneReached: "No district has one yet.",
  most: "Most:",
  unshaded: "0 bills",
  mapLabel: "District map shaded by tracked bill counts. Full counts are in the table below.",
  loading: "Loading map…",
  fallback: {
    notiles: "The map is not available. Use the table below for all counts.",
    nowebgl: "This browser cannot display the map. Use the table below for all counts.",
    failed: "The map failed to load. Use the table below for all counts.",
  },
  tooFew: "The map appears at 5 tracked bills in this legislature. All counts are in the table below.",
  empty: "No sponsors, committee members, or recorded votes on your tracked bills yet.",
  table: {
    caption: "Tracked bills by district and member",
    district: "District",
    member: "Member",
    sponsored: "Sponsored",
    prime: "Prime sponsor",
    gatekeeper: "In their committee",
    chair: "As chair",
    with_us: "Voted with you",
    against_us: "Voted against you",
  },
  unlinked: "{n} recorded votes have no linked member and are not counted.",
  senators: "U.S. senators have no district, so they are not on this map.",
  open: "View bills in {name}",
  more: "Show all {n} members",
} as const;
