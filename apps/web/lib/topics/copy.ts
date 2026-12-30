// Wording for the topic comparison page (K-951), from ~/kestrel-runs/briefs/copy.json verbatim.
// The few short labels the brief allows, and the one link sentence the brief supplies that the copy
// file lacks, sit below the copy object.

export const COPY = {
  page_title: "Topics across legislatures",
  page_lede:
    "Search bill titles, short descriptions, subjects, and code section headings to compare activity across Congress and every state.",
  box_label: "Topic",
  box_placeholder: "Abortion or AI",
  box_button: "Search",
  empty_prompt:
    "Enter a topic to see bill counts, outcomes, and code section headings across legislatures.",
  searched_for: "Searched for: {terms}",
  bills_link: "List every matching bill",
  group_enacted: "Enacted",
  group_open: "Still open",
  group_ended: "Ended, not enacted",
  group_ended_help:
    "Bills with no recorded enactment: vetoed or failed bills, bills whose session ended, and most resolutions.",
  headings_column: "Code sections",
  total_column: "Bills",
  most_in: "Most are in",
  rest: "Show {count} more legislatures",
  how_counted: "How these are counted",
  headings_help:
    "Counts code sections with matching headings. The full wording of each section is not searched.",
  map_title: "Map by legislature",
  table_title: "Counts by legislature",
  none_in_state: "No matching bills or code headings found in Kestrel's records.",
  none_in_state_filtered:
    "No bills match this topic under the selected filters; clearing them may show more.",
  others_none: "{count} legislatures with no matching bills in Kestrel's records are listed last.",
  others_filtered:
    "{count} legislatures have no matching bills under the selected filters and are listed last.",
  no_match_title: "No matching bills or code headings",
  no_match_body:
    "No bills or code headings in Kestrel matched those words. Try fewer words or other terms.",
  no_match_filtered: "Bills match this topic, but none under the selected filters.",
  clear_filters: "Clear filters",
  places_only: "Only the legislatures you named are shown: {states}.",
  wider_title: "Wider topics, not matches",
  wider_help: "These topics are wider than what you typed, and their bills are not counted above.",
  wider_count_one: "{count} bill",
  wider_count_many: "{count} bills",
  wider_none: "No bills in Kestrel",
  fulltext_title: "Bills matching in full text",
  fulltext_help: "Bills whose full text uses every searched word, though the title does not.",
  local_note:
    "Rules on this topic are often set by cities and counties. Kestrel does not hold city or county law.",
  codes_missing: "Codes are not loaded yet for {states}, so their sections cannot match.",
  codes_unheaded:
    "Codes for {states} are loaded without section headings, so their sections cannot match.",
  coverage_note:
    "Loaded session years vary by legislature, so a higher count can reflect more sessions held. Use the session filter to compare the same years.",
  few_bills: "Fewer than 20 bills matched, so the table is shown instead of the map.",
  state_bills_title: "Matching bills: {state}",
  state_sections_title: "Matching code sections: {state}",
  close_state: "Close panel",
  dash_title: "Compare a topic across legislatures",
  dash_lede:
    "Compare matching bills, their status, and code section headings across Congress and every state.",
  timeout: "This topic is too broad and the count timed out. Try narrower words.",
  thinking_search: "Counting bills on {q}",
  thinking_filter: "Counting the bills again",
  thinking_later: "A broad topic can take up to 30 seconds the first time. After that it opens quickly.",
  thinking_people: "Finding who is behind these bills",
  ws_title: "Topic comparison",
  ws_lede: "Save topics, set new-bill alerts, add bills to lists, and compare states side by side.",
  ws_save: "Save topic",
  ws_saved_title: "Saved topics",
  ws_saved_empty: "No saved topics yet. Save a topic to return to it later.",
  ws_alert: "Create bill alert",
  ws_alert_help: "Get an alert when a new bill matches this topic.",
  ws_add: "Add {count} to bill list",
  ws_export_cap: "Export limited to {n} of {total} matching bills.",
  ws_add_gone: "None of the selected bills could be found. Reload the page and try again.",
  ws_add_no_list: "Choose a bill list first.",
  ws_side_title: "Side-by-side states",
  ws_side_help:
    "Choose up to 4 states to compare their matching bills and code sections side by side.",
  ws_export: "Export results",
} as const;

export type CopyKey = keyof typeof COPY;

/** Fill a copy template's {name} placeholders without treating the value as a pattern. */
export function fill(template: string, values: Record<string, string>): string {
  return template.replace(/\{(\w+)\}/g, (whole, key: string) =>
    Object.hasOwn(values, key) ? values[key]! : whole,
  );
}

/** The six example links under the topic field (brief, K-951). */
export const TOPIC_EXAMPLES = [
  "abortion",
  "AI",
  "energy",
  "immigration",
  "short-term rentals",
  "ice cream shop zoning",
] as const;

// Short labels allowed by the brief, and labels it names directly that copy.json lacks.
export const ALL_YEARS = "All years";
export const ALL = "All";
export const HOUSE = "House";
export const SENATE = "Senate";
export const ALL_LEGISLATURES = "All legislatures";
export const ALL_SECTIONS = "All sections";
export const NOT_LOADED = "Not loaded";
export const NO_HEADINGS = "No headings";
export const SORT_LABELS: Record<string, string> = {
  enacted: COPY.group_enacted,
  open: COPY.group_open,
  recent: "Recent",
  total: "Total",
  name: "Name",
};
