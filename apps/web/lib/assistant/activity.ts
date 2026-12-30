import type { AssistantSubject } from "./rules";
import { isPlainObject } from "./handles";

export type Activity = { id: string; label: string; active: string; status: "running" | "done" | "failed"; reason?: string };
export class ToolActivity {
  private records = new Map<string, Record<string, unknown>>();
  constructor(private subject?: AssistantSubject | null) {}
  remember(value: unknown) {
    if (!isPlainObject(value)) return;
    for (const key of ["bill_id", "person_id", "vote_id", "version_id"]) {
      if (typeof value[key] === "string") this.records.set(value[key], { ...this.records.get(value[key]), ...value });
    }
    for (const key of ["versions", "roll_calls"]) {
      if (Array.isArray(value[key])) for (const row of value[key].filter(isPlainObject)) {
        const id = row.version_id ?? row.vote_id;
        if (typeof id === "string") this.records.set(id, { ...row, identifier: value.identifier });
      }
    }
  }
  args(name: string, args: Record<string, unknown>) {
    if (name !== "get_bill_text") return args;
    const next = { ...args };
    // A model may copy a version label instead of the returned UUID.
    const bill = this.records.get(String(args.bill_id));
    if (typeof args.version_id === "string" && Array.isArray(bill?.versions)) {
      const version = bill.versions.filter(isPlainObject).find((v) =>
        String(v.label).toLowerCase() === String(args.version_id).toLowerCase());
      if (version) next.version_id = version.version_id;
    }
    if (next.version_id === "latest" || next.version_id === "") delete next.version_id;
    return next;
  }
  describe(name: string, args: Record<string, unknown>, id: string): Activity {
    const key = String(args.bill_id ?? args.person_id ?? args.vote_id ?? args.committee_id ?? "");
    const record = this.records.get(key);
    const target = String(record?.identifier ?? record?.name ??
      (key === this.subject?.id ? this.subject.title : "")).trim();
    const bill = target || "the bill";
    const version = this.records.get(String(args.version_id))?.label ?? record?.version_label;
    let label: string;
    let active: string;
    if (name === "get_bill_text") {
      const what = bill + (version ? " (" + version + ")" : "");
      label = "Read the text of " + what; active = "Reading the text of " + what;
    } else if (name === "get_vote") {
      const chamber = String(record?.chamber ?? "");
      const what = [chamber ? chamber[0]!.toUpperCase() + chamber.slice(1) : "", "vote", target ? "on " + target : ""].filter(Boolean).join(" ");
      label = "Looked up the " + what; active = "Looking up the " + what;
    } else if (name === "show_chart") {
      const what = args.kind === "map" ? "a map" : args.kind === "table" ? "a table" : "a chart";
      label = "Drew " + what; active = "Drawing " + what;
    } else if (name === "get_topic_law") {
      const what = "state law" + (typeof args.topic === "string" ? " on " + args.topic : "");
      label = "Read " + what; active = "Reading " + what;
    } else if (/^(search|find)_/.test(name)) {
      const words = args.query ?? args.identifier ?? args.keywords;
      const what = name.replace(/^(search|find)_/, "").replace(/_/g, " ") + (words ? " for '" + String(words) + "'" : "");
      label = "Searched " + what; active = "Searching " + what;
    } else {
      const what = target || name.replace(/^(get|count|compare)_/, "").replace(/_/g, " ");
      label = "Read " + what; active = "Reading " + what;
    }
    return { id, label, active: active + "...", status: "running" };
  }
}

export function activityRows(steps: readonly Activity[]) {
  const rows: (Activity & { count: number })[] = [];
  for (const step of steps) {
    const last = rows.at(-1);
    if (last && last.label === step.label && (last.reason === step.reason || step.status === "running")) {
      last.count++; last.status = step.status; last.active = step.active; last.reason = step.reason;
    }
    else rows.push({ ...step, count: 1 });
  }
  return rows;
}
