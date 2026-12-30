// What can be followed beside bills and legislators (K-944, decision 0845), with no database code,
// so client and public components can import it.
import { FOLLOW_TARGET_KINDS, type FollowTargetKind } from "@kestrel/schema/app";

export { FOLLOW_TARGET_KINDS, type FollowTargetKind };

export type TargetRef = { kind: FollowTargetKind; target: string };

export const KIND_WORDS: Record<FollowTargetKind, string> = {
  rulemaking: "Rulemaking",
  chapter: "Code chapter",
  agency: "Agency",
  org: "Organization",
  lobbyist: "Lobbyist",
  orders: "Executive orders",
  law: "Code",
};

/** The alert choices for rules, and for organizations and lobbyists. */
export const RULE_ALERTS = {
  "rule.filed": "Filed",
  "rule.comment_open": "Comment period opens",
  "rule.closes_7": "Comments close in 7 days",
  "rule.closes_1": "Comments close in 1 day",
  "rule.hearing": "Rule hearing set or changed",
  "rule.adopted": "Adopted",
  "rule.effective": "Takes effect",
  "rule.withdrawn": "Withdrawn",
} as const;
export const ORG_ALERTS = { "org.filing": "New lobbying filing", "org.bill": "Newly named bill" } as const;

export const ORDER_ALERTS = { "order.signed": "New order", "order.status": "Status changes" } as const;
export const LAW_ALERTS = { "law.changed": "Its text changes" } as const;

/** The choices for one target. `namesBills` false leaves out "Newly named bill": no source of it names one. */
export function alertChoices(kind: FollowTargetKind, namesBills = true): [string, string][] {
  if (kind === "orders") return Object.entries(ORDER_ALERTS);
  if (kind === "law") return Object.entries(LAW_ALERTS);
  if (kind !== "org" && kind !== "lobbyist") return Object.entries(RULE_ALERTS);
  return Object.entries(ORG_ALERTS).filter(([type]) => namesBills || type !== "org.bill");
}

export const RULE_CHANNELS = { in_app: "In Kestrel", email: "By email", slack: "To Slack" } as const;
export type RuleChannel = keyof typeof RULE_CHANNELS;
export const RULE_CHANNEL_KEYS = Object.keys(RULE_CHANNELS) as RuleChannel[];
export const RULE_CADENCES = { instant: "As it happens", daily: "Once a day, at 7 AM Pacific" } as const;
export type RuleCadence = keyof typeof RULE_CADENCES;

export type RuleAlertSetting = { on: boolean; events: string[]; channels: RuleChannel[]; cadence: RuleCadence };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** A target read from an address or a form, or null when it has the wrong shape. */
export function parseTarget(kind: unknown, target: unknown): TargetRef | null {
  if (typeof kind !== "string" || typeof target !== "string" || target.length > 200) return null;
  if (!(FOLLOW_TARGET_KINDS as readonly string[]).includes(kind)) return null;
  const ok =
    kind === "agency" || kind === "org"
      ? UUID.test(target)
      : kind === "lobbyist"
        ? /^(pdc|lda-registrant|lda-lobbyist|[a-z]{2})-[A-Za-z0-9_.-]{1,80}$/.test(target)
        : kind === "orders"
          ? /^[a-z]{2}$/.test(target)
          : /^[^|]+\|[^|]+$/.test(target);
  return ok ? { kind: kind as FollowTargetKind, target } : null;
}

/**
 * How each place's lobbying filings are read and what its source gives (decision 0956). `every` null
 * is a state whose schedule is off. The schedules are in infra/cron/crontab.
 */
export const LOBBYING_PLACES: Record<
  string,
  { name: string; every: "daily" | "weekly" | "every 10 minutes" | null; gives: string; bills: boolean }
> = {
  al: { name: "Alabama", every: "weekly", gives: "registrations only", bills: false },
  ca: { name: "California", every: "weekly", gives: "quarterly reports", bills: true },
  co: { name: "Colorado", every: "daily", gives: "monthly reports", bills: true },
  ct: { name: "Connecticut", every: "weekly", gives: "registrations only", bills: false },
  ia: { name: "Iowa", every: "daily", gives: "lobbyists' declarations", bills: true },
  id: { name: "Idaho", every: "weekly", gives: "registrations and reports", bills: true },
  il: { name: "Illinois", every: "daily", gives: "registrations only", bills: false },
  ky: { name: "Kentucky", every: null, gives: "registrations and reports", bills: true },
  la: { name: "Louisiana", every: "weekly", gives: "registrations only", bills: false },
  md: { name: "Maryland", every: "weekly", gives: "registrations and half-year spending totals", bills: false },
  nc: { name: "North Carolina", every: "weekly", gives: "yearly spending reports", bills: false },
  ne: { name: "Nebraska", every: "weekly", gives: "quarterly reports", bills: true },
  nv: { name: "Nevada", every: "weekly", gives: "registrations and lobbyists' spending", bills: false },
  ny: { name: "New York", every: "daily", gives: "half-year reports", bills: true },
  oh: { name: "Ohio", every: "weekly", gives: "reports three times a year", bills: true },
  or: { name: "Oregon", every: "weekly", gives: "registrations and quarterly reports", bills: false },
  sd: { name: "South Dakota", every: "weekly", gives: "registrations only", bills: false },
  tn: { name: "Tennessee", every: "weekly", gives: "registrations only", bills: false },
  tx: { name: "Texas", every: "daily", gives: "registrations only", bills: false },
  us: { name: "Federal", every: "every 10 minutes", gives: "registrations and reports", bills: true },
  wa: { name: "Washington", every: "every 10 minutes", gives: "registrations and reports", bills: true },
};

/** The place a lobbyist's page key is of: 'pdc-12' is Washington, 'lda-…' federal, 'oh-…' Ohio. */
export const lobbyistPlace = (key: string): string =>
  key.startsWith("pdc-") ? "wa" : key.startsWith("lda-") ? "us" : key.slice(0, 2);

/** False only when every place is known to name no bill. */
export const placesNameBills = (places: string[]): boolean =>
  places.length === 0 || places.some((p) => LOBBYING_PLACES[p]?.bills ?? true);

/**
 * A lobbyist or firm of a state that is not read on a schedule: it can be followed, and the page
 * says that no alert is sent for it (K-978, K-1098).
 */
export const alertsWait = (ref: TargetRef): boolean =>
  ref.kind === "lobbyist" && LOBBYING_PLACES[lobbyistPlace(ref.target)]?.every === null;

/** The page where a signed-in reader follows a target and sets its alert. */
export function followHref(kind: FollowTargetKind, target: string): string {
  return `/account/follow?${new URLSearchParams({ kind, target })}`;
}
