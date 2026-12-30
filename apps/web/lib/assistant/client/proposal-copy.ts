// The action card's words (K-739, K-740), apart from copy.ts so Neon's finished drawer copy stays
// as it was applied (K-738). Neon's final reader copy is applied verbatim (K-741); the summary_*
// lines go to the model, not the reader, and keep their marker until Neon writes those.
import { fill } from "./copy";

export { fill };

/** The action card in a turn (K-739). */
export const PROPOSAL_COPY = {
  heading: "{workspace}",
  confirm: "Confirm",
  not_now: "Not now",
  running: "Working...",
  skipped: "Skipped",
  done: "Done",
  undo: "Undo",
  undone: "Undone",
  /** The Undo of a held removal (K-912): the reader confirms the positions it deletes. */
  undo_delete: "Undo and delete them",
  note_added: "Note added",
  draft_created: "Draft started",
  draft_open: "Open draft",
  // COPY: Neon
  report_queued: "Report queued. It will be ready on the Reports page in a minute or two.",
  report_arrives: "It will arrive by email or on the Reports page.",
  failed: "Could not run this action.",
  // COPY: Neon
  stale: "Kestrel was updated while this page was open. Reload the page and confirm again. Nothing was changed.",
  nothing_checked: "Select at least one action.",
  proposed: "Proposed {count} actions",
  proposed_one: "Proposed 1 action",
  add_label: "Add {bill} to {list}",
  position_label: "Set {bill} to {grade}",
  alert_label: "Set alert for {what}",
  note_label: "Add note to {bill}",
  draft_label: "Start {bill} draft: {title}",
  report_label: "Queue the {report} report",
  // COPY: Neon
  summary_add_one: "Card shown to the reader: add 1 bill to {list}.",
  summary_add_many: "Card shown to the reader: add {count} bills to {list}.",
  summary_position: "Card shown to the reader: set the position on {bill}.",
  summary_alert: "Card shown to the reader: set an alert on {what}.",
  summary_note: "Card shown to the reader: add a note to {bill}.",
  summary_draft: "Card shown to the reader: start a draft on {bill}.",
  summary_report: "Card shown to the reader: make the {report} report.",
} as const;

/** The step line for each proposal tool. */
export const PROPOSAL_TOOL_LINES: Record<string, string> = {
  propose_add_to_list: "Proposed a list change",
  propose_position: "Proposed a position",
  propose_alert: "Proposed an alert",
  propose_note: "Proposed a note",
  propose_draft: "Proposed a draft",
  propose_report: "Proposed a report",
};
