// The Ask Kestrel drawer's words (K-737). Neon wrote the prose; it is applied verbatim here.
import { ASK_HEADER_COPY, fill } from "../header-copy";

/** The first-load words stay in ../header-copy.ts; re-exported for the drawer's own copy. */
export { ASK_HEADER_COPY, fill };

export const ASK_COPY = {
  title: ASK_HEADER_COPY.title,
  close: ASK_HEADER_COPY.close,
  close_label: ASK_HEADER_COPY.close_label,
  button: ASK_HEADER_COPY.title,
  input_label: "Your question",
  placeholder: "Ask about a bill, legislator, vote, or dashboard",
  send: "Send",
  stop: "Stop",
  working: "Working...",
  stopped: "Stopped.",
  step: "Step {step} of {max}",
  tool_default: "Read a record",
  tool_refused: "Refused: {line}.",
  sources: "Sources",
  checks_heading: "Checks on this answer",
  checks_links: "Links not in the records read are shown as text: {count}.",
  checks_numbers: "Numbers not found in the records read: {count}.",
  checks_vote_words: "Votes say Aye and Nay.",
  model: "Model",
  as_of: "As of",
  suggestion: "Ask about {subject}",
  signed_out: "Sign in to use Ask Kestrel.",
  signed_out_action: "Sign in",
  no_model: "Add an API key to use Ask Kestrel.",
  no_model_action: "AI model settings",
  daily_limit: "You have reached today's question limit.",
  daily_limit_action: "Close",
  tool_cap: "You have reached today's tool limit.",
  tool_cap_action: "Close",
  provider_error: "The model provider failed to answer or refused this question.",
  provider_error_action: "Try again",
  too_large: "This question is too large to send.",
  too_large_action: "Close",
  internal: "Could not send this question.",
  internal_action: "Close",
} as const;

/**
 * The Ask Kestrel drawer's on-device words (K-766). Neon wrote this prose; it is applied verbatim.
 * The whole file is Neon's copy, so no inline ownership marker is needed here (the K-737 review
 * check keeps the inline marker out of this module).
 */
export const ON_DEVICE_COPY = {
  limited: "Limited: up to 500 steps a question, with caps on queries and cost, and shorter answers.",
  download_progress: "Downloading the on-device model: {percent}%",
  too_large: "Too large for the on-device model. Use your own key for this question.",
  steps: "The on-device model ran out of steps for this question.",
  invalid: "The on-device model gave an answer Kestrel could not read.",
  downloadable: "The on-device model needs a one-time download.",
  still_downloading: "The on-device model is still downloading. Try again in a few minutes.",
  failed: "Chrome's built-in model is not available in this browser.",
  download: "Download",
} as const;

/** What a turn says when its last step was a tool refusal and no answer followed (K-797). */
export const NEXT_STEP_COPY = "I could not find that record. Try the bill number with its state, such as WA HB 1960.";

/** The saved chat list in the drawer (K-743). */
export const CHAT_COPY = {
  chats: "Chats",
  title: "Chats",
  back: "Back",
  new_chat: "New chat",
  loading: "Loading saved chats...",
  empty: "No saved chats yet.",
  error: "Could not load saved chats.",
  retry: "Try again",
  session_ended: "Your session ended.",
  session_ended_action: "Sign in again",
  more: "More",
  near_cap: "The oldest chats are removed once you pass 5,000.",
  rename: "Rename",
  rename_label: "Chat name",
  rename_failed: "Could not rename this chat.",
  delete: "Delete",
  delete_all: "Delete all",
  delete_confirm: "Delete {title}?",
  delete_all_confirm: "Delete all saved chats?",
  delete_failed: "Could not delete this chat.",
  delete_all_failed: "Could not delete saved chats.",
  cancel: "Cancel",
  save_failed: "Could not save this chat.",
  load_failed: "Could not load this chat.",
} as const;


/** One plain line for each tool, so a step says what was read rather than the tool's own name. */
export const TOOL_LINES: Record<string, string> = {
  search_bills: "Searched bills",
  find_bills: "Searched bills",
  count_bills: "Counted bills",
  get_bill: "Read a bill",
  get_bill_text: "Read bill text",
  get_vote: "Read a roll call",
  search_people: "Searched legislators",
  get_person: "Read a legislator",
  get_person_votes: "Read a voting record",
  get_committee: "Read a committee",
  get_hearings: "Read hearings",
  get_dashboard: "Read a dashboard",
  get_trends: "Read trends",
  get_district: "Read a district",
  get_ai_answers: "Read saved answers",
  list_workspaces: "Listed workspaces",
  get_list: "Read a list",
  recent_events: "Read recent events",
  get_workspace_insights: "Read workspace insights",
  get_workspace_trends: "Read workspace trends",
  compare_votes: "Compared votes",
  find_lobbying: "Searched lobbying records",
  find_rules: "Searched agency rules",
  get_rule: "Read a rule filing",
  get_organization: "Read an organization",
  get_agency: "Read an agency",
  query: "Ran a query",
  run_code: "Ran code",
};

/** The lines for the chart tools (K-1071), apart from TOOL_LINES, whose words are final. */
export const CHART_TOOL_LINES: Record<string, string> = {
  show_chart: "Drew a chart",
  get_topic_law: "Read state law",
};
