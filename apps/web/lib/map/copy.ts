// The map's own words (K-27). Written by Neon, the site's copy writer, and applied as given
// (docs/decisions/0082-maplibre-map.md); the mode, layer, overlay, and score words are in modes.ts.
import { formatDate } from "@/lib/format";

/** The Census estimate date of the residents-per-seat figures, in the site's date style (decision 0038). */
export const POPULATION_DATE = formatDate("2025-07-01");

export const COPY = {
  viewLabel: "Map view",
  // K-475: the toolbar's name for screen readers; plain words, listed for the copy writer in the PR.
  toolbarLabel: "Map controls",
  // The time slider's words for each mode it applies to (K-475); {from} and {to} are dates. Flagged
  // for the copywriter.
  span: {
    bills: { count: "Bills introduced from {from} to {to}.", rate: "Bills introduced from {from} to {to}, divided by filled seats across all chambers." },
    pace: { count: "Actions a week from {from} to {to}.", rate: "Actions a week from {from} to {to}, divided by filled seats across all chambers." },
    enacted: { count: "Bills enacted from {from} to {to}.", rate: "Share of the bills introduced from {from} to {to} that were enacted." },
    labels: { introduced: "Bills introduced", enacted: "Enacted", enactment_rate: "Enactment rate", actions_per_week: "Actions a week" },
  },
  views: { states: "States", districts: "Districts" },
  modeLabel: "Mode",
  chamberLabel: "Chamber",
  layerLabel: "Districts",
  overlayLabel: "Shade by",
  scoreLabel: "Score",
  // K-163: the count or rate switch, and the score range switch. The range words and the legend
  // extent are by Neon (Gemini), applied verbatim; so are the rate words in modes.ts.
  scaleLabel: "Scale",
  count: "Count",
  rangeLabel: "Score range",
  range: {
    absolute: "Shades mark four equal steps from 0 to 100%.",
    relative: "Each shade holds about a quarter of the districts shown, so small differences stand out. The legend gives each step's actual values.",
  },
  seatsByParty: "seats by party",
  mapLabel: "Map",
  panelLabel: "Details",
  // K-728: the map's side panel's links to the page's Ask AI panel.
  askAiWeeks: "Ask AI about these weeks",
  askAiDistrict: "Ask AI about this district",
  close: "Close",
  loading: "Loading map.",
  // By Neon (Gemini), applied verbatim (UI test 2026-11-25, C-1).
  allUnderMinimum: "No state is shaded because each has fewer than 20 bills behind this figure. See the counts in the table below.",
  // A national layer comes in parts (K-643, decision 0655); the status says how far it has got.
  layerParts: {
    loading: "Loading districts.",
    progress: "Loading districts: {n} of {total} {noun}.",
    shown: "Showing districts for {n} of {total} {noun}.",
    failedFirst: "The districts did not load.",
    failedParts: "Part{s} {parts} of {total} did not load.",
    retry: "Try again",
    nouns: { congress: "maps", upper: "legislatures", lower: "legislatures" },
  },
  findLabel: "Address",
  findPlaceholder: "Street address, city, state",
  find: "Find",
  finding: "Searching.",
  dropPin: "Drop a pin",
  pinPrompt: "Click or tap the map to drop a pin.",
  locate: {
    no_match: "No match for that address. Check the spelling or drop a pin.",
    // The next six by Neon (Gemini), applied verbatim.
    incomplete: "No match for that address. Add the city and state or ZIP code, or drop a pin.",
    choicesHeading: "Several addresses match. Pick yours.",
    choicesMore: "More addresses match. Add the city or ZIP code to narrow the list.",
    otherStateTag: "Outside {state}",
    otherStateMap: "That address is in {found}, not {state}.",
    choicesCancel: "Cancel",
    // By Neon (Gemini), applied verbatim (decision 0133).
    didYouMean: "Did you mean one of these?",
    geocoder_unavailable: "Address lookup is unavailable right now. Try again shortly, or drop a pin.",
    outside: "That point is outside the loaded district maps.",
    empty: "Enter an address.",
    noDistrict: "No district covers that point for this chamber.",
  },
  fallback: {
    nowebgl: "This browser cannot display the map. The table below lists every figure.",
    notiles: "The map is not available right now. The table below lists every figure.",
    failed: "The map did not load. Reload to try again. The table below lists every figure.",
  },
  legend: {
    dem: "Democratic",
    rep: "Republican",
    ind: "Independent",
    splitStates: "Split control",
    splitDistricts: "Split between parties",
    noMajority: "No party holds all chambers",
    vacant: "Vacant",
    noPopulation: "Population estimate not loaded",
    noTopic: "No rising topic",
    noShape: "No shape score",
    stale: "Not current",
    senateSplit: "Split delegation",
    senateNone: "Not loaded",
    extent: "Shaded scores: {min} to {max}",
  },
  senatePanelHeading: "U.S. senators",
  bordersOn: "Hide borders",
  bordersOff: "Show borders",
  fullScreen: "Full screen",
  exitFullScreen: "Exit full screen",
  noMembers: "No legislators are loaded yet.",
  vacant: "Vacant.",
  residentsPerSeat: `Estimated residents per seat (${POPULATION_DATE})`,
  noPopulationShort: "Population estimate not loaded yet",
  none: "none",
  openDashboard: "Open dashboard",
  openDistrictMap: "Open district map",
  asOf: "as of",
  counted: "Counted",
  noSource: "No source on file yet.",
  // K-173: why a map has no figure for a score, and the session words of the source line. By
  // Neon (Gemini), applied verbatim.
  blank: {
    heading: "Why some chambers have no score",
    votesSession: "Votes:",
    billsSession: "Bills:",
    reasons: {
      no_bills: "No bills are stored for any session that has started.",
      no_roll_calls: "No floor roll calls are stored for this chamber in any session that has started.",
      no_casts: "Floor roll calls are stored, but not how each member voted.",
      casts_unlinked: "Member votes are stored, but not yet matched to legislators.",
      casts_not_current: "None of the stored votes were cast by current members.",
      nonpartisan_unity: "This chamber is nonpartisan, so party unity does not apply.",
      nonpartisan_cosponsor: "This chamber is nonpartisan, so bipartisan cosponsorship does not apply.",
      no_major_parties_unity: "No members are Democrats or Republicans, so party unity does not apply.",
      no_major_parties_cosponsor: "No members are Democrats or Republicans, so bipartisan cosponsorship does not apply.",
      no_party_majority: "No floor roll call had a party majority to vote with.",
      // K-348: by Neon (Gemini), applied verbatim.
      no_sponsors: "This session's bills are stored, but no sponsors have been loaded.",
      // K-348: by Neon (Gemini), applied verbatim.
      committee_sponsors: "Most bills this session are sponsored by committees, leaving too few legislator-sponsored bills to score.",
      sponsors_unlinked: "Bill sponsors are stored, but not yet matched to legislators.",
      no_cosponsored_bills: "No current member is the prime sponsor of a bill with a cosponsor.",
      // K-182, by Neon (Gemini), applied verbatim.
      no_passed_bills: "No bill sponsored by a current member has passed its first chamber this session.",
      prime_only: "The source lists only each bill's prime sponsor, so no bill has two sponsors to compare.",
      // Review of K-182, by Neon (Gemini), applied verbatim.
      no_sponsored_bills: "No current member is the prime sponsor of a bill this session.",
    },
  },
  // K-182: why the national map leaves a state blank, and the notes under it. By Neon (Gemini),
  // applied verbatim.
  stateBlank: {
    heading: "Why some states are unshaded",
    reasons: {
      no_passed_bills: "No bill has passed its first chamber this session.",
      prime_only: "The state's source lists only each bill's prime sponsor, so no bill has two sponsors to compare.",
      // K-348: by Neon (Gemini), applied verbatim.
      no_sponsors: "This session's bills are stored with no sponsors loaded, so bipartisan sponsorship cannot be counted.",
      // K-348: by Neon (Gemini), applied verbatim.
      committee_sponsors: "Most of the state's bills are sponsored by committees, leaving too few legislator-sponsored bills to count.",
      sponsors_unlinked: "Bill sponsors are stored but not yet matched to legislators, so bipartisan sponsorship cannot be counted.",
      no_cosponsored_bills: "No bill this session has two or more matched sponsors.",
      // K-344: by Neon (Gemini), applied verbatim.
      no_major_parties: "No members are Democrats or Republicans, so bipartisan sponsorship does not apply.",
    },
  },
  // "{states}" is plural("n", "unshaded state") (K-322): "1 unshaded state", "3 unshaded states".
  idle: "{states} recorded no bill actions in {period}; the stored count is zero, not missing.",
  idlePeriod: { acted_7d: "the last seven days", actions_per_week: "the last four weeks" },
  // K-322: the national table's cell for a figure it does not show, by reason (C-8), and its
  // caption (C-9). By Neon (Gemini), applied verbatim. `bills` is written with plural().
  missing: {
    nonpartisan: "Nonpartisan legislature",
    // K-344: by Neon (Gemini), applied verbatim.
    no_major_parties: "No Democrats or Republicans",
    sponsors_unlinked: "Sponsors not yet matched",
    prime_only: "Prime sponsors only",
    stateDistricts: "State districts only",
    notLoaded: "Not loaded yet",
    // K-344: a loaded legislature with no rising topic stored. By Neon (Gemini), applied verbatim.
    noRisingTopic: "No rising topic",
  },
  tableCaption:
    'Every legislature, with figures for the listed session except "Acted on, last 7 days" and "Actions a week", which count every session; select a heading to sort.',
  noTopicDistricts: "Rising topic is shown only by state, because a single district has too few bills to compare topics.",
} as const;
