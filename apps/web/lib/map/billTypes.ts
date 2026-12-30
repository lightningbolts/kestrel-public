// The Bill type choice on the dashboards (K-453, decision 0509): the groups the dashboard job
// counts every figure for (services/ml kestrel_ml.dashboards.figures.BILL_TYPES, same order), their
// menu labels, and the /bills type filter each group stands for. Pure, so the server pages, the
// client map, and the tests share it.
import { billTypeSlug, type BillType } from "@/lib/bill-filters";

export const BILL_TYPE_GROUPS = [
  "all",
  "bills",
  "resolutions",
  "joint-resolutions",
  "concurrent-resolutions",
  "simple-resolutions",
  "memorials",
] as const;
export type BillTypeGroup = (typeof BILL_TYPE_GROUPS)[number];

export const BILL_TYPE_LABELS: Record<BillTypeGroup, string> = {
  all: "All",
  bills: "Bills",
  resolutions: "Resolutions",
  "joint-resolutions": "Joint resolutions",
  "concurrent-resolutions": "Concurrent resolutions",
  "simple-resolutions": "Simple resolutions",
  memorials: "Memorials",
};

/** What one of a group's measures is called in a count ("768 resolutions this session"), one and many (K-460). */
export const BILL_TYPE_NOUNS: Record<BillTypeGroup, [string, string]> = {
  all: ["bill", "bills"],
  bills: ["bill", "bills"],
  resolutions: ["resolution", "resolutions"],
  "joint-resolutions": ["joint resolution", "joint resolutions"],
  "concurrent-resolutions": ["concurrent resolution", "concurrent resolutions"],
  "simple-resolutions": ["simple resolution", "simple resolutions"],
  memorials: ["memorial", "memorials"],
};

/** The menu's label. */
export const BILL_TYPE_LABEL = "Bill type";

export function isBillTypeGroup(s: unknown): s is BillTypeGroup {
  return typeof s === "string" && (BILL_TYPE_GROUPS as readonly string[]).includes(s);
}

/** The group a page's `type` parameter asks for; anything else is "all". */
export function readBillType(v: string | string[] | undefined): BillTypeGroup {
  const s = Array.isArray(v) ? v[0] : v;
  return isBillTypeGroup(s) ? s : "all";
}

/** The groups always offered; the finer kinds only where the data has them. */
const ALWAYS: readonly BillTypeGroup[] = ["all", "bills", "resolutions"];

/**
 * The menu's options: All, Bills, and Resolutions, then each finer kind that one of the
 * legislatures or maps has (their facts.billTypes), and the current choice so it never vanishes
 * from its own menu. In menu order.
 */
export function billTypeOptions(present: Iterable<unknown>, current: BillTypeGroup = "all"): { value: BillTypeGroup; label: string }[] {
  const have = new Set<string>([...ALWAYS, current]);
  for (const t of present) if (isBillTypeGroup(t)) have.add(t);
  return BILL_TYPE_GROUPS.filter((t) => have.has(t)).map((t) => ({ value: t, label: BILL_TYPE_LABELS[t] }));
}

/** The groups a panel's facts list (facts.billTypes), for billTypeOptions. */
export function factsBillTypes(facts: Record<string, unknown> | null | undefined): string[] {
  const t = facts?.billTypes;
  return Array.isArray(t) ? t.filter((x): x is string => typeof x === "string") : [];
}

const RESOLUTION_KINDS: BillType[] = [
  "resolution",
  "joint resolution",
  "concurrent resolution",
  "memorial",
  "joint memorial",
  "concurrent memorial",
];

const LIST_TYPES: Record<BillTypeGroup, BillType[]> = {
  all: [],
  bills: ["bill"],
  resolutions: RESOLUTION_KINDS,
  "joint-resolutions": ["joint resolution"],
  "concurrent-resolutions": ["concurrent resolution"],
  "simple-resolutions": ["resolution"],
  memorials: ["memorial", "joint memorial", "concurrent memorial"],
};

/** The /bills `type` values (slugs) a group stands for; none for "all". */
export function billListTypes(group: BillTypeGroup): string[] {
  return LIST_TYPES[group].map(billTypeSlug);
}

/** `&type=...` for a /bills link, one parameter per kind (the list matches any of them). */
export function billListQuery(group: BillTypeGroup): string {
  return billListTypes(group)
    .map((t) => `&type=${t}`)
    .join("");
}

/**
 * A panel's or map's facts as the group sees them: the bills behind each figure
 * (facts.typeBillCounts) and the reasons a figure is missing (facts.typeReasons) take the place of
 * the "All" ones. A group with no entry has no bills behind any figure.
 */
export function factsForType<F extends Record<string, unknown> | null | undefined>(facts: F, group: BillTypeGroup): F {
  if (group === "all" || !facts) return facts;
  const pick = (k: string) => ((facts[k] ?? {}) as Record<string, unknown>)[group] ?? {};
  return { ...facts, billCounts: pick("typeBillCounts"), reasons: { ...((facts.reasons ?? {}) as object), ...(pick("typeReasons") as object) } };
}
