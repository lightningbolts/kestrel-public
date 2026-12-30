// The words on the workspace map (decision 0145). Site prose is Neon's (Gemini), applied verbatim.
export const WS_MAP_COPY = {
  note: "Tracked bills across Congress and the states",
  modeLabel: "Shade map by",
  modes: {
    tracked: "Tracked bills",
    moved: "Moved this week",
    supported: "Supporting",
    opposed: "Opposing",
    ungraded: "No position",
  },
  words: {
    tracked: "Tracked bills by state. Select a state for its breakdown.",
    moved: "Tracked bills that advanced a stage in the last 7 days.",
    supported: "Tracked bills with a support position in each state.",
    opposed: "Tracked bills with an oppose position in each state.",
    ungraded: "Tracked bills without a position yet in each state.",
  },
  unshaded: "0 bills",
  mapLabel: "US map shaded by state bill counts. Full counts, including Congress, are in the table below.",
  loading: "Loading map…",
  fallback: {
    notiles: "The map is not available. Use the table below for all counts.",
    nowebgl: "This browser cannot display the map. Use the table below for all counts.",
    failed: "The map failed to load. Use the table below for all counts.",
  },
  tooFew: "The map appears at 20 tracked bills. All counts are in the table below.",
  empty: "Not tracking any bills yet.",
  table: {
    caption: "Tracked bills by legislature and position",
    legislature: "Legislature",
    tracked: "Tracked",
    moved: "Moved forward this week",
  },
  open: "View bills in {name}",
} as const;
