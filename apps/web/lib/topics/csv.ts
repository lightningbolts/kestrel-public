// CSV export of the topic comparison (K-951): one row per legislature, or with a state chosen,
// that state's matching bills at most 1,000. Pure: no database or React here. Every cell is
// escaped, including cells that a spreadsheet would run as a formula.
import { COPY, fill } from "@/lib/topics/copy";

export const TOPIC_CSV_CAP = 1000;

/** One CSV cell: a leading = + - @ (or tab/CR) is escaped so a spreadsheet never runs it. */
export function csvCell(v: unknown): string {
  const s = v === null || v === undefined ? "" : String(v);
  const safe = /^[=+\-@\t\r]/.test(s) ? `'${s}` : s;
  return /[",\r\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

function line(cells: readonly unknown[]): string {
  return cells.map(csvCell).join(",");
}

export type TopicCsvLegislature = {
  name: string;
  enacted: number;
  open: number;
  ended: number;
  headings: string;
  latest: string;
  link: string;
};

export type TopicCsvBill = {
  identifier: string;
  title: string;
  stage: string;
  session: string;
  lastAction: string;
  link: string;
};

export function topicCsv(input: {
  topic: string;
  terms: string;
  filters: string;
  /** When this file was made; each source below carries its own as-of time. */
  exported: string;
  sources: readonly string[];
  legislatures?: readonly TopicCsvLegislature[];
  state?: {
    name: string;
    bills: readonly TopicCsvBill[];
    total: number;
    cap?: number;
  };
}): string {
  const lines: string[] = [
    line(["Topic", input.topic]),
    line(["Terms searched", input.terms]),
    line(["Filters", input.filters]),
    line(["Exported", input.exported]),
    ...input.sources.map((s) => line(["Source", s])),
  ];
  if (input.state) {
    const cap = input.state.cap ?? TOPIC_CSV_CAP;
    lines.push(line(["State", input.state.name]));
    lines.push(line(["Bill", "Title", "Stage", "Session", "Last action", "Link"]));
    for (const b of input.state.bills) {
      lines.push(line([b.identifier, b.title, b.stage, b.session, b.lastAction, b.link]));
    }
    if (input.state.total > input.state.bills.length) {
      const n = cap.toLocaleString("en-US");
      const total = input.state.total.toLocaleString("en-US");
      lines.push(line([fill(COPY.ws_export_cap, { n, total })]));
    }
  } else {
    lines.push(
      line([
        "Legislature",
        COPY.group_enacted,
        COPY.group_open,
        COPY.group_ended,
        COPY.headings_column,
        "Latest action",
        "Link",
      ]),
    );
    for (const r of input.legislatures ?? []) {
      lines.push(line([r.name, r.enacted, r.open, r.ended, r.headings, r.latest, r.link]));
    }
  }
  return `${lines.join("\r\n")}\r\n`;
}
