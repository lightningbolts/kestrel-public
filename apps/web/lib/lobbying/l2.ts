// The Washington PDC L-2 (Lobbyist Monthly Expense Report) fields, filled from a month of
// lobbying log entries (K-63, spec section 18 B2, decision 0247). Pure: no database here.
//
// The section names are the PDC's own, from its "Preparing the report" and "Entertainment" pages
// (pdc.wa.gov, read 2026-11-26). The rules the builder follows:
// - Compensation and personal expenses are one total per employer (source of funds) a month.
// - Entertainment of more than $100 per occasion is itemized with its date, description, place,
//   and who attended; $100 or less is added up into one non-itemized line per employer.
// - Subcontractor payments, election expenses, direct lobbying, and grassroots lobbying are
//   itemized: date, amount, and the payee or recipient in the description.
// - Lobbying activity is one line per employer and bill (or subject, with no bill): the bill
//   number, the subject, and every lawmaker, committee, or agency lobbied on it that month.
// Kestrel never files the report: the user enters these rows on the PDC's own site.
import type { LobbyExpenseKind } from "@kestrel/schema/app";

export const EXPENSE_LABELS: Record<LobbyExpenseKind, string> = {
  compensation: "Compensation",
  subcontractor: "Subcontractor payments",
  personal: "Personal expenses",
  entertainment: "Entertainment Expenses",
  election: "Election expenses",
  direct: "Direct lobbying",
  grassroots: "Indirect/Grassroots Lobbying",
};

/** The L-2's own order of sections. */
export const EXPENSE_ORDER: LobbyExpenseKind[] = [
  "compensation",
  "subcontractor",
  "personal",
  "entertainment",
  "election",
  "direct",
  "grassroots",
];

export const ACTIVITY_SECTION = "Lobbying activity";

/** Entertainment above this, per occasion, is itemized (WAC 390-20-020A; adjustable by 390-20-150). */
export const ENTERTAINMENT_ITEMIZE_CENTS = 10000;

/** The page's intro: the user files the report, and Kestrel never files for them. */
export const FILES_LINE =
  "This page builds Washington's Public Disclosure Commission L-2 monthly report from your log; you file it yourself, and Kestrel never files for you.";

/** The report qualifier under "Report for [period]" (copy C-13, K-324). */
export const L2_QUALIFIER =
  "This report is Washington's Public Disclosure Commission L-2 monthly report; Kestrel does not format other states' reports yet.";

/** The one state whose lobbying report Kestrel fills in: the L-2 is Washington's form. */
export const L2_STATE = "wa";

/**
 * Whether a workspace is offered the L-2 (decision 0397). A workspace has no home state of its
 * own, so it counts as a Washington workspace when it tracks a Washington bill, or tracks no bill
 * yet (Washington is the home state). One that tracks only other states' bills sees C-13 and no
 * L-2.
 */
export function offersL2(tracked: { any: boolean; washington: boolean }): boolean {
  return !tracked.any || tracked.washington;
}

/** The employer column for an expense from the lobbyist's own funds. */
export const OWN_FUNDS = "Own funds";

const TOTALLED: Partial<Record<LobbyExpenseKind, string>> = {
  compensation: "Compensation earned this month",
  personal: "Personal expenses for travel, food and refreshments",
};
const LUMP_ENTERTAINMENT = "Non-itemized entertainment ($100 or less per occasion)";

export function isExpenseKind(v: unknown): v is LobbyExpenseKind {
  return typeof v === "string" && (EXPENSE_ORDER as string[]).includes(v);
}

/** One log entry as the report reads it. */
export type L2Entry = {
  id: string;
  activityOn: string;
  /** The employer; null for the lobbyist's own funds. */
  clientName: string | null;
  contact: string | null;
  billIdentifier: string | null;
  billTitle: string | null;
  subject: string | null;
  expenseKind: LobbyExpenseKind | null;
  amountCents: number | null;
  description: string | null;
  place: string | null;
  attendees: string | null;
};

export type L2Row = {
  section: string;
  employer: string;
  /** The day for an itemized expense; "" for a total or a lobbying activity line. */
  date: string;
  billNumber: string;
  subject: string;
  /** The lawmakers, committees, or agencies lobbied, for a lobbying activity line. */
  lobbied: string;
  description: string;
  place: string;
  attendees: string;
  amountCents: number | null;
  /** Whether an expense line is itemized; null for a lobbying activity line. */
  itemized: boolean | null;
};

export type L2Report = {
  rows: L2Row[];
  /** One total per expense section that has rows, in the L-2's order. */
  totals: { section: string; amountCents: number }[];
  /** Log entries in the period. */
  entryCount: number;
};

export type Period = {
  /** "2027-02" */
  key: string;
  /** "February 2027" */
  label: string;
  /** First day, inclusive. */
  start: string;
  /** First day of the next month, exclusive. */
  end: string;
  /** The filing deadline: the 15th of the following month. */
  due: string;
};

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

/** A calendar month from "YYYY-MM", or null. */
export function periodOf(key: string | undefined | null): Period | null {
  const m = /^(\d{4})-(\d{2})$/.exec(key ?? "");
  if (!m) return null;
  const year = Number(m[1]);
  const month = Number(m[2]);
  if (month < 1 || month > 12) return null;
  const pad = (v: number) => String(v).padStart(2, "0");
  const ny = month === 12 ? year + 1 : year;
  const nm = month === 12 ? 1 : month + 1;
  return {
    key: `${year}-${pad(month)}`,
    label: `${MONTHS[month - 1]} ${year}`,
    start: `${year}-${pad(month)}-01`,
    end: `${ny}-${pad(nm)}-01`,
    due: `${ny}-${pad(nm)}-15`,
  };
}

/** The month before `key` or after it, for the period pager. */
export function shiftPeriod(p: Period, by: -1 | 1): Period {
  const [y, m] = p.key.split("-").map(Number) as [number, number];
  const idx = y * 12 + (m - 1) + by;
  return periodOf(`${Math.floor(idx / 12)}-${String((idx % 12) + 1).padStart(2, "0")}`)!;
}

const blank = (): Omit<L2Row, "section" | "employer"> => ({
  date: "",
  billNumber: "",
  subject: "",
  lobbied: "",
  description: "",
  place: "",
  attendees: "",
  amountCents: null,
  itemized: null,
});

/** Named employers in name order, then own funds. */
function employerOrder(a: string, b: string): number {
  if (a === b) return 0;
  if (a === OWN_FUNDS) return 1;
  if (b === OWN_FUNDS) return -1;
  return a.localeCompare(b);
}

function distinctJoin(values: (string | null)[]): string {
  const seen: string[] = [];
  for (const v of values) {
    const t = v?.trim();
    if (t && !seen.includes(t)) seen.push(t);
  }
  return seen.join("; ");
}

/** The L-2 rows for one lobbyist's entries in one period (entries outside it are left out). */
export function buildL2(all: L2Entry[], period: Period): L2Report {
  const entries = all
    .filter((e) => e.activityOn >= period.start && e.activityOn < period.end)
    .sort((a, b) => a.activityOn.localeCompare(b.activityOn) || a.id.localeCompare(b.id));
  const rows: L2Row[] = [];
  const totals: L2Report["totals"] = [];

  for (const kind of EXPENSE_ORDER) {
    const section = EXPENSE_LABELS[kind];
    const of = entries.filter((e) => e.expenseKind === kind && e.amountCents !== null);
    if (of.length === 0) continue;
    const employers = [...new Set(of.map((e) => e.clientName ?? OWN_FUNDS))].sort(employerOrder);
    for (const employer of employers) {
      const mine = of.filter((e) => (e.clientName ?? OWN_FUNDS) === employer);
      const sum = (list: L2Entry[]) => list.reduce((s, e) => s + (e.amountCents ?? 0), 0);
      const totalled = TOTALLED[kind];
      if (totalled) {
        rows.push({ section, employer, ...blank(), description: totalled, amountCents: sum(mine), itemized: false });
        continue;
      }
      const small =
        kind === "entertainment" ? mine.filter((e) => (e.amountCents ?? 0) <= ENTERTAINMENT_ITEMIZE_CENTS) : [];
      for (const e of mine) {
        if (small.includes(e)) continue;
        rows.push({
          section,
          employer,
          ...blank(),
          date: e.activityOn,
          description: e.description?.trim() ?? "",
          place: e.place?.trim() ?? "",
          attendees: e.attendees?.trim() ?? "",
          amountCents: e.amountCents,
          itemized: true,
        });
      }
      if (small.length) {
        rows.push({ section, employer, ...blank(), description: LUMP_ENTERTAINMENT, amountCents: sum(small), itemized: false });
      }
    }
    totals.push({ section, amountCents: of.reduce((s, e) => s + (e.amountCents ?? 0), 0) });
  }

  // Lobbying activity: one line per employer and bill, or employer and subject with no bill.
  type Group = { employer: string; bill: string; key: string; entries: L2Entry[] };
  const groups = new Map<string, Group>();
  for (const e of entries) {
    if (!e.billIdentifier && !e.subject?.trim()) continue;
    const employer = e.clientName ?? OWN_FUNDS;
    const bill = e.billIdentifier ?? "";
    const key = bill ? `b:${bill}` : `s:${e.subject!.trim().toLowerCase()}`;
    const id = `${employer}\u0000${key}`;
    const g = groups.get(id) ?? { employer, bill, key, entries: [] };
    g.entries.push(e);
    groups.set(id, g);
  }
  const ordered = [...groups.values()].sort(
    (a, b) =>
      employerOrder(a.employer, b.employer) ||
      Number(!a.bill) - Number(!b.bill) ||
      a.bill.localeCompare(b.bill, "en", { numeric: true }) ||
      a.key.localeCompare(b.key),
  );
  for (const g of ordered) {
    rows.push({
      section: ACTIVITY_SECTION,
      employer: g.employer,
      ...blank(),
      billNumber: g.bill,
      subject: distinctJoin(g.entries.flatMap((e) => [e.billTitle, e.subject])),
      lobbied: distinctJoin(g.entries.map((e) => e.contact)),
    });
  }

  return { rows, totals, entryCount: entries.length };
}

/** Cents as dollars with two decimals, "184.50". */
export function dollars(cents: number): string {
  return (cents / 100).toFixed(2);
}

/** Cents for display, "$1,200.00". */
export function money(cents: number): string {
  return `$${(cents / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

const HEADER = [
  "Period",
  "Lobbyist",
  "Section",
  "Employer",
  "Date",
  "Bill number",
  "Subject",
  "Lawmaker, committee, or agency",
  "Description",
  "Place",
  "Attendees",
  "Amount",
  "Itemized",
];

/** One CSV cell: a leading = + - @ is escaped so a spreadsheet never runs it as a formula. */
function cell(v: string): string {
  const safe = /^[=+\-@\t\r]/.test(v) ? `'${v}` : v;
  return /[",\r\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

/** The report as CSV (RFC 4180, CRLF line ends), one line per L-2 row. */
export function l2Csv(report: L2Report, meta: { period: Period; lobbyist: string }): string {
  const lines = [HEADER.map(cell).join(",")];
  for (const r of report.rows) {
    lines.push(
      [
        meta.period.key,
        meta.lobbyist,
        r.section,
        r.employer,
        r.date,
        r.billNumber,
        r.subject,
        r.lobbied,
        r.description,
        r.place,
        r.attendees,
        r.amountCents === null ? "" : dollars(r.amountCents),
        r.itemized === null ? "" : r.itemized ? "Yes" : "No",
      ]
        .map(cell)
        .join(","),
    );
  }
  return lines.join("\r\n") + "\r\n";
}
