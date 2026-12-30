// Pure helpers for the rules pages (K-941, decision 0842): filing kinds and their plain
// definitions, stage names, the Washington kind codes (CR-101 and so on), cite addresses,
// filter parsing, and the Pacific-date boundary for comment periods. No database here.
import { parseDay } from "@/lib/bill-filters";
import { legislatureParam } from "@/lib/params";
import { pageNumber } from "@/lib/paging";

export const RULES_PATH = "/rules";

export const FILING_KINDS = [
  "preproposal",
  "proposed",
  "supplemental",
  "expedited",
  "emergency",
  "final",
  "withdrawal",
  "notice",
  "other",
] as const;
export type FilingKind = (typeof FILING_KINDS)[number];

/** Whether `kind` is one of the closed filing kinds core.rule_filings allows. */
export const isFilingKind = (kind: string | null | undefined): kind is FilingKind =>
  !!kind && (FILING_KINDS as readonly string[]).includes(kind);

type KindWords = { code: string; label: string; definition: string };

const WA_KINDS: Record<FilingKind, KindWords> = {
  preproposal: {
    code: "CR-101",
    label: "Preproposal statement of inquiry",
    definition: "An agency says it may write or change a rule and asks for early comment.",
  },
  proposed: {
    code: "CR-102",
    label: "Notice of proposed rule making",
    definition: "An agency proposes a rule and takes public comment before adopting it.",
  },
  supplemental: {
    code: "CR-102 (supplemental)",
    label: "Supplemental notice of proposed rule making",
    definition: "An agency changes a rule it already proposed and gives notice again.",
  },
  expedited: {
    code: "CR-105",
    label: "Expedited rule making",
    definition: "An agency proposes a rule without a hearing unless someone objects.",
  },
  emergency: {
    code: "CR-103E",
    label: "Emergency rule",
    definition: "An agency adopts a rule at once for a limited time, without prior notice.",
  },
  final: {
    code: "CR-103",
    label: "Permanent rule adopted",
    definition: "An agency adopts or repeals a permanent rule.",
  },
  withdrawal: {
    code: "Withdrawal",
    label: "Withdrawal",
    definition: "An agency withdraws a filing it made earlier.",
  },
  notice: {
    code: "Notice",
    label: "Notice of public meeting",
    definition: "An agency gives notice of a public meeting about rule making.",
  },
  other: {
    code: "Other",
    label: "Other filing",
    definition: "A register filing that is not a rule-making notice, such as an agenda or a notice of appeal.",
  },
};

const FEDERAL_KINDS: Record<FilingKind, KindWords> = {
  preproposal: {
    code: "Preproposal",
    label: "Preproposal statement of inquiry",
    definition: "An agency says it may write or change a rule and asks for early comment.",
  },
  proposed: {
    code: "Proposed rule",
    label: "Notice of proposed rulemaking",
    definition: "An agency proposes a rule and takes public comment before adopting it.",
  },
  supplemental: {
    code: "Supplemental proposed rule",
    label: "Supplemental notice of proposed rulemaking",
    definition: "An agency changes a rule it already proposed and gives notice again.",
  },
  expedited: {
    code: "Expedited rule",
    label: "Expedited rule making",
    definition: "An agency proposes a rule without a hearing unless someone objects.",
  },
  emergency: {
    code: "Emergency rule",
    label: "Emergency rule",
    definition: "An agency adopts a rule at once for a limited time, without prior notice.",
  },
  final: {
    code: "Final rule",
    label: "Final rule",
    definition: "An agency adopts a rule.",
  },
  withdrawal: {
    code: "Withdrawal",
    label: "Withdrawal",
    definition: "An agency withdraws a proposed rule it published earlier.",
  },
  notice: {
    code: "Notice",
    label: "Federal Register notice",
    definition:
      "A Federal Register notice about rulemaking, such as a correction, withdrawal, or comment-period extension.",
  },
  other: {
    code: "Other document",
    label: "Other document",
    definition: "A Federal Register document that is not a proposed rule, final rule, withdrawal, or rulemaking notice.",
  },
};

const KIND_TITLES: Record<FilingKind, string> = {
  preproposal: "Preproposal statement of inquiry",
  proposed: "Notice of proposed rulemaking",
  supplemental: "Supplemental notice of proposed rulemaking",
  expedited: "Expedited rule making",
  emergency: "Emergency rule",
  final: "Final rule",
  withdrawal: "Withdrawal",
  notice: "Notice",
  other: "Other document",
};

/** The kind's code (CR-102 for Washington), name or federal action text, and plain definition. */
export function kindInfo(kind: string, abbr = "wa", action?: string | null): KindWords {
  const k = isFilingKind(kind) ? kind : "other";
  if (abbr === "wa") return WA_KINDS[k];
  const base = abbr === "us" ? FEDERAL_KINDS[k] : { ...FEDERAL_KINDS[k], code: KIND_TITLES[k] };
  const stored = action?.trim();
  return stored ? { ...base, label: stored } : base;
}

/**
 * Whether the kind's code says something its label does not. "Final rule" is both the code and the label
 * of a federal final rule, and a stored federal action often starts with the code (K-1049).
 */
export function kindShowsCode(kind: string, abbr: string, action?: string | null): boolean {
  const { code, label } = kindInfo(kind, abbr, action);
  if (abbr !== "wa" && action?.trim()) return !label.toLowerCase().startsWith(code.toLowerCase());
  return label.toLowerCase() !== code.toLowerCase();
}

export function kindLabel(kind: string, abbr = "wa", action?: string | null): string {
  return kindInfo(kind, abbr, action).code;
}

export function kindDefinition(kind: string, abbr = "wa"): string {
  return kindInfo(kind, abbr).definition;
}

/** The publication named on a filing, by jurisdiction. */
export function registerName(abbr: string | null | undefined): string {
  if (abbr?.toLowerCase() === "us") return "Federal Register";
  return "State Register";
}

/** A stage or filing kind in plain words, for a heading or table cell. */
export function stageLabel(stage: string): string {
  switch (stage) {
    case "preproposal":
      return "Preproposal";
    case "proposed":
      return "Proposed";
    case "supplemental":
      return "Supplemental notice";
    case "expedited":
      return "Expedited";
    case "emergency":
      return "Emergency";
    case "final":
      return "Final rule";
    case "withdrawn":
    case "withdrawal":
      return "Withdrawn";
    case "notice":
      return "Notice";
    default:
      return "Other filing";
  }
}

export function actionLabel(action: string): string {
  switch (action) {
    case "adds":
      return "Adds";
    case "amends":
      return "Amends";
    case "repeals":
      return "Repeals";
    case "mentions":
      return "Mentions";
    default:
      return action;
  }
}

/**
 * An agency name in natural order for display: the register writes "Agriculture,
 * Department of" and "Accountancy, Board of", which read "Department of Agriculture" and
 * "Board of Accountancy". Only the "X, Department of / Board of / Office of ..." shape is
 * turned around; every other name stays as the source writes it. Sorting stays on the source
 * name in SQL.
 */
export function naturalAgencyName(name: string): string {
  const text = name.trim();
  const m = /^(.+?),\s*((?:Department|Board|Office) of\b[^()]*)(\s*\([^)]*\))?$/.exec(text);
  if (!m) return name;
  const head = m[1]!.trim();
  const tail = m[2]!.trim();
  const suffix = m[3]?.trim() ?? "";
  if (!head || tail.includes(" - ")) return name;
  return `${tail} ${head}${suffix ? ` ${suffix}` : ""}`;
}

/** A local calendar day (YYYY-MM-DD) in a time zone, from a moment. */
export function localDay(timeZone: string, now: Date = new Date()): string {
  let parts: Intl.DateTimeFormatPart[];
  try {
    parts = new Intl.DateTimeFormat("en-US", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(now);
  } catch {
    parts = new Intl.DateTimeFormat("en-US", {
      timeZone: "America/Los_Angeles",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(now);
  }
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "00";
  return `${get("year")}-${get("month")}-${get("day")}`;
}

/**
 * Whether a comment period is open on `today` (the jurisdiction's own calendar day, YYYY-MM-DD).
 * The deadline day itself is still open: comments close at the end of that day in the
 * jurisdiction, not at midnight UTC.
 */
const RULE_ZONES: Record<string, string> = {
  wa: "America/Los_Angeles",
  us: "America/New_York",
};

const ALL_RULE_ZONES = [
  "America/Los_Angeles",
  "America/Denver",
  "America/Chicago",
  "America/New_York",
  "America/Anchorage",
  "Pacific/Honolulu",
];

/**
 * The local calendar day for a rules cache key. A known jurisdiction uses its own zone; an
 * unknown one (an agency or filing before its jurisdiction is read) combines every zone's date,
 * so the key still turns at that jurisdiction's local midnight.
 */
export function rulesDayKey(abbr: string | null | undefined, now: Date = new Date()): string {
  const key = abbr?.toLowerCase();
  if (key && RULE_ZONES[key]) return localDay(RULE_ZONES[key]!, now);
  return ALL_RULE_ZONES.map((zone) => `${zone}=${localDay(zone, now)}`).join(",");
}

export function commentState(closeOn: string | null | undefined, today: string): "open" | "closed" | "none" {
  if (!closeOn) return "none";
  return closeOn >= today ? "open" : "closed";
}

/** The path segment for a rule cite: "WAC 16-104-150" -> "WAC-16-104-150",
 * "3 CFR part 100" -> "3-CFR-part-100". */
export function ruleCiteSlug(cite: string): string {
  return cite
    .trim()
    .replace(/\s+/g, "-")
    .replace(/[^A-Za-z0-9._~-]/g, (c) => encodeURIComponent(c));
}

const CFR_STRUCTURAL = /^(subtitle|ch\.|subch\.|part|subpt\.|subjgrp\.)$/i;
const CFR_VALUE = /^[A-Za-z0-9]+(?:-\d+)?$/;
const CFR_SECTION = /^[A-Za-z0-9][A-Za-z0-9._()\-]*$/;

/**
 * Parse the CFR citation grammar: "<title> CFR", a structural chain such as
 * "3 CFR ch. I" or "3 CFR part 100" (including a part range "3 CFR part 103-199"), or a
 * section cite ("3 CFR 100.1", "3 CFR 102.104-102.109"). Structural words and values are
 * separated by a hyphen in a slug and by whitespace in a raw cite; section cites are one
 * token with hyphens only inside a range. Returns null when the rest is not that grammar.
 */
function parseCfrRest(title: string, rest: string, slug: boolean): string | null {
  const trimmed = rest.trim();
  if (!trimmed) return `${title} CFR`;
  if (/^\d/.test(trimmed)) {
    if (!CFR_SECTION.test(trimmed)) return null;
    return `${title} CFR ${trimmed}`;
  }
  let text = trimmed;
  const tokens: string[] = [];
  while (text) {
    if (slug) {
      const at = text.indexOf("-");
      const word = at < 0 ? text : text.slice(0, at);
      if (!CFR_STRUCTURAL.test(word)) return null;
      const value = at < 0 ? "" : text.slice(at + 1);
      if (!value) return null;
      const next = value.indexOf("-");
      let candidate = next < 0 ? value : value.slice(0, next);
      // A part range ("part 103-199") has one hyphen inside its value.
      if (/^part$/i.test(word) && next >= 0) {
        const after = value.slice(next + 1);
        if (/^\d+$/.test(candidate) && /^\d+$/.test(after.split("-")[0] ?? "")) {
          candidate = `${candidate}-${after.split("-")[0]}`;
        }
      }
      if (!CFR_VALUE.test(candidate)) return null;
      tokens.push(word, candidate);
      text = value.slice(candidate.length).replace(/^-/, "");
      if (value.length > candidate.length && value[candidate.length] !== "-") return null;
    } else {
      const parts = text.split(/\s+/);
      const word = parts.shift() ?? "";
      if (!CFR_STRUCTURAL.test(word) || parts.length === 0) return null;
      const value = parts.shift() ?? "";
      if (!CFR_VALUE.test(value)) return null;
      tokens.push(word, value);
      text = parts.join(" ");
    }
  }
  if (tokens.length === 0 || tokens.length % 2 !== 0) return null;
  let cite = `${title} CFR`;
  for (let i = 0; i < tokens.length; i += 2) {
    cite += ` ${tokens[i]!.toLowerCase()} ${tokens[i + 1]!}`;
  }
  return cite;
}

/** The stored cite a path segment names, or null when it is not a cite shape. */
export function parseRuleCiteSlug(slug: string): string | null {
  let decoded: string;
  try {
    decoded = decodeURIComponent(slug);
  } catch {
    return null;
  }
  decoded = decoded.trim();
  if (!decoded || decoded.length > 200 || /[\/\\?#\u0000-\u001f]/.test(decoded) || decoded.includes("..")) return null;
  const numeric = /^(\d{1,3})([- ])(.+)$/.exec(decoded);
  if (numeric) {
    const title = numeric[1]!;
    const rest = numeric[3]!;
    if (!/^cfr(?:[-\s]|$)/i.test(rest)) return null;
    const body = rest.replace(/^cfr/i, "").replace(/^[-\s]+/, "");
    // A raw cite ("3 CFR 100.1") keeps spaces; a slug ("3-CFR-100.1") uses hyphens.
    return parseCfrRest(title, body, numeric[2] === "-");
  }
  const m = /^([A-Za-z]{1,12})[- ]([A-Za-z0-9][A-Za-z0-9._-]*)$/.exec(decoded);
  if (!m) return null;
  return `${m[1]!.toUpperCase()} ${m[2]!}`;
}

/** The path of a rule node. */
/** What a code calls a part: a CFR node's level is only title, chapter, or section, and its cite says more. */
export function ruleLevelWord(n: { cite: string; level: string }): string {
  if (n.level === "section") return "Section";
  if (n.level === "title") return "Title";
  if (/\bsubpt\./.test(n.cite)) return "Subpart";
  if (/\bsubjgrp\./.test(n.cite)) return "Subject group";
  if (/\bsubch\./.test(n.cite)) return "Subchapter";
  if (/\bsubtitle\b/.test(n.cite)) return "Subtitle";
  if (/\bpart\b/.test(n.cite)) return "Part";
  return "Chapter";
}

export function rulePath(abbr: string, cite: string): string {
  return `/rules/${abbr}/${ruleCiteSlug(cite)}`;
}

export function ruleFilingPath(id: string): string {
  return `/rules/filings/${id}`;
}

export function ruleAgencyPath(id: string): string {
  return `/rules/agencies/${id}`;
}

/** "10:00" -> "10:00 AM"; null when no time was stated. */
export function formatRuleTime(time24: string | null | undefined): string | null {
  if (!time24) return null;
  const m = /^(\d{1,2}):(\d{2})/.exec(time24);
  if (!m) return null;
  const h = Number(m[1]);
  const minute = m[2]!;
  const hour = h % 12 === 0 ? 12 : h % 12;
  return `${hour}:${minute} ${h < 12 ? "AM" : "PM"}`;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export const isUuid = (value: string | null | undefined): value is string => !!value && UUID.test(value);

export type RulesFilters = {
  /** A legislature's two-letter abbreviation, or null for every one (K-1049). */
  state: string | null;
  agency: string | null;
  /** The filing kind (withdrawal for a withdrawal filing; withdrawn is accepted and mapped). */
  stage: FilingKind | null;
  title: string;
  date: string | null;
  /** A bill id, for the link from a bill page. */
  bill: string | null;
  page: number;
};

export type RulesSearchParams = Record<string, string | string[] | undefined>;

const first = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);
export const MAX_RULES_TITLE = 100;

/** The legislature `/rules` opened on before "All legislatures" (K-1049): the first by name with a code. */
const RULES_BEFORE_ALL = "us";

/**
 * The legislature an address shows, or null for all of them. One from before "All legislatures" that names
 * none, with a filter or a page that belongs to one register, meant RULES_BEFORE_ALL, so it still does.
 */
export function rulesPlace(sp: RulesSearchParams & { all?: string | string[] }): string | null {
  const state = legislatureParam(sp.state);
  if (state || (first(sp.state) ?? "").trim().toLowerCase() === "all") return state;
  return [sp.agency, sp.stage, sp.bill, sp.page, sp.all].some((v) => first(v)?.trim()) ? RULES_BEFORE_ALL : null;
}

export function parseRulesFilters(sp: RulesSearchParams): {
  filters: RulesFilters;
  typed: { state: string; title: string; date: string };
  errors: string[];
} {
  const rawState = (first(sp.state) ?? "").trim();
  const rawTitle = (first(sp.title) ?? "").trim().slice(0, MAX_RULES_TITLE * 2);
  const rawDate = (first(sp.date) ?? "").trim().slice(0, 20);
  const rawAgency = (first(sp.agency) ?? "").trim();
  const rawStage = (first(sp.stage) ?? "").trim().toLowerCase();
  const rawBill = (first(sp.bill) ?? "").trim();
  const errors: string[] = [];
  const state = legislatureParam(sp.state);
  if (rawState && !state && rawState.toLowerCase() !== "all") errors.push(`“${rawState.slice(0, 20)}” is not a jurisdiction. Use a two-letter code such as wa.`);
  const agency = isUuid(rawAgency) ? rawAgency : null;
  if (rawAgency && !agency) errors.push("That agency is not a valid id.");
  const stageWord = rawStage === "withdrawn" ? "withdrawal" : rawStage;
  const stage = isFilingKind(stageWord) ? stageWord : null;
  if (rawStage && !stage) errors.push(`“${rawStage.slice(0, 20)}” is not a filing kind.`);
  const date = parseDay(rawDate);
  if (rawDate && !date) errors.push(`“${rawDate}” is not a date. Use YYYY-MM-DD.`);
  const title = rawTitle.replace(/\s+/g, " ").trim().slice(0, MAX_RULES_TITLE);
  const bill = isUuid(rawBill) ? rawBill : null;
  return {
    filters: { state, agency, stage, title, date, bill, page: pageNumber(sp.page) },
    typed: { state: rawState.slice(0, 20), title: rawTitle.slice(0, MAX_RULES_TITLE), date: rawDate },
    errors,
  };
}

/** The query string for a set of filters, defaults left out. */
export function rulesQuery(f: RulesFilters): Record<string, string | undefined> {
  return {
    state: f.state ?? undefined,
    agency: f.agency ?? undefined,
    stage: f.stage ?? undefined,
    title: f.title || undefined,
    date: f.date ?? undefined,
    bill: f.bill ?? undefined,
    page: f.page > 1 ? String(f.page) : undefined,
  };
}

export function hasRulesFilters(f: RulesFilters): boolean {
  return Boolean(f.agency || f.stage || f.title || f.date || f.bill);
}

/** Codes whose load is stopped partway, so some chapters are missing: the pages say so (K-1043). */
const INCOMPLETE_RULE_CODES: ReadonlySet<string> = new Set([
  // Paused 2026-12-23 during the pass that fills the chapters the first one missed.
  "wac",
]);
export const isIncompleteRuleCode = (code: string): boolean => INCOMPLETE_RULE_CODES.has(code);
