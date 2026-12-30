// K-741: Neon's final card copy, applied verbatim. The expected strings are inlined here because
// Neon's list (.oc-neon-copy.json) is untracked; each applied string must match its constant
// exactly. report_queued keeps the draft because Neon's line drops its timing fact (see
// .oc-copy-table.md), so the retained draft is pinned too.
import { describe, expect, it } from "vitest";
import { PROPOSAL_COPY, PROPOSAL_TOOL_LINES } from "@/lib/assistant/client/proposal-copy";

const APPLIED = {
  heading: "{workspace}",
  confirm: "Confirm",
  not_now: "Not now",
  running: "Working...",
  skipped: "Skipped",
  done: "Done",
  undo: "Undo",
  undone: "Undone",
  note_added: "Note added",
  draft_created: "Draft started",
  draft_open: "Open draft",
  report_queued: "Report queued. It will be ready on the Reports page in a minute or two.",
  report_arrives: "It will arrive by email or on the Reports page.",
  failed: "Could not run this action.",
  nothing_checked: "Select at least one action.",
  proposed: "Proposed {count} actions",
  proposed_one: "Proposed 1 action",
  add_label: "Add {bill} to {list}",
  position_label: "Set {bill} to {grade}",
  alert_label: "Set alert for {what}",
  note_label: "Add note to {bill}",
  draft_label: "Start {bill} draft: {title}",
  report_label: "Queue the {report} report",
} as const;

describe("Neon's final action-card copy", () => {
  it("pins every applied reader-facing string", () => {
    for (const [key, value] of Object.entries(APPLIED)) {
      expect(PROPOSAL_COPY[key as keyof typeof APPLIED]).toBe(value);
    }
  });

  it("pins every proposal tool's step line", () => {
    expect(PROPOSAL_TOOL_LINES).toEqual({
      propose_add_to_list: "Proposed a list change",
      propose_position: "Proposed a position",
      propose_alert: "Proposed an alert",
      propose_note: "Proposed a note",
      propose_draft: "Proposed a draft",
      propose_report: "Proposed a report",
    });
  });

  it("leaves the model's summary lines out of the reader copy", () => {
    for (const key of Object.keys(PROPOSAL_COPY).filter((k) => k.startsWith("summary_"))) {
      expect(PROPOSAL_COPY[key as keyof typeof PROPOSAL_COPY]).toMatch(/^Card shown to the reader: /);
    }
  });
});
