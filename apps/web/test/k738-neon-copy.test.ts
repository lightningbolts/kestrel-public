// K-738: Neon's final Ask Kestrel words, applied verbatim. The expected strings are inlined here
// because Neon's list (.oc-neon.json) is untracked; each one must match its constant exactly.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { AI_COPY } from "@/components/ai/account/copy";
import { ASK_COPY, CHAT_COPY, TOOL_LINES } from "@/lib/assistant/client/copy";
import { ASK_HEADER_COPY } from "@/lib/assistant/header-copy";
import { PRIVACY_SECTIONS, TERMS_SECTIONS } from "@/lib/legal-copy";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

const NEON = {
  header: {
    title: "Ask Kestrel",
    close: "Close",
    close_label: "Close Ask Kestrel",
    ask_row: "Ask Kestrel: {text}",
    ask_about: "Ask Kestrel about this",
    // K-1027: approved wording for the minimized bar's button (2026-12-23 review).
    reopen: "Open Ask Kestrel",
  },
  ask: {
    title: "Ask Kestrel",
    close: "Close",
    close_label: "Close Ask Kestrel",
    button: "Ask Kestrel",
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
  },
  chat: {
    chats: "Chats",
    title: "Chats",
    back: "Back",
    new_chat: "New chat",
    loading: "Loading saved chats...",
    empty: "No saved chats yet.",
    error: "Could not load saved chats.",
    retry: "Try again",
    // K-887 (decision 0788): the saved-chats list says so when the session has ended.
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
  },
  tools: {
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
    // K-944 (decision 0845): the rule and organization tools' lines.
    find_rules: "Searched agency rules",
    get_rule: "Read a rule filing",
    get_organization: "Read an organization",
    get_agency: "Read an agency",
    query: "Ran a query",
    run_code: "Ran code",
  },
  legal: {
    privacyTitle: "Saved chats",
    privacyP0: "When you use Ask Kestrel, your questions and answers are saved to your account so they follow you across devices.",
    privacyItem0: "**What is saved.** Your question, the final answer, the links it cited, one line per step, the answer's checks, and the provider, model, and mode. Tool results, code the model ran, and handles are not saved. Your API key is never stored. Kestrel reads your saved chats only to run the service for you.",
    privacyItem1: "**Where and how long.** Saved chats are stored in Kestrel's database in the United States. Any chat unused for 12 months is deleted. You can delete a single chat in Ask Kestrel, or delete all saved chats on the AI models account page.",
    termsSavedChats: "Saved chats keep your Ask Kestrel questions and answers on your account so they follow you across devices. A chat unused for 12 months is deleted. Your API key is never stored.",
  },
  savedChats: "Saved chats follow you across devices; each is kept until you delete it or leave it unused for 12 months.",
} as const;

describe("Neon's final Ask Kestrel copy", () => {
  it("matches header-copy.ts", () => {
    expect(ASK_HEADER_COPY).toEqual(NEON.header);
  });

  it("matches ASK_COPY", () => {
    expect(ASK_COPY).toEqual(NEON.ask);
  });

  it("matches CHAT_COPY", () => {
    expect(CHAT_COPY).toEqual(NEON.chat);
  });

  it("matches TOOL_LINES", () => {
    expect(TOOL_LINES).toEqual(NEON.tools);
  });

  it("matches the Saved chats section of the privacy policy", () => {
    const section = PRIVACY_SECTIONS.find((s) => s.id === "saved-chats");
    expect(section?.title).toBe(NEON.legal.privacyTitle);
    expect(section?.blocks).toEqual([
      { kind: "p", text: NEON.legal.privacyP0 },
      { kind: "ul", items: [NEON.legal.privacyItem0, NEON.legal.privacyItem1] },
    ]);
  });

  it("matches the saved chats line in the terms", () => {
    const section = TERMS_SECTIONS.find((s) => s.id === "ai");
    expect(section?.blocks[1]).toEqual({ kind: "p", text: NEON.legal.termsSavedChats });
  });

  it("matches the account heading and the Saved chats sentence", () => {
    expect(AI_COPY.saved_chats_heading).toBe("Saved chats");
    expect(read("components/ai/account/SavedChats.tsx")).toContain(NEON.savedChats);
  });
});
