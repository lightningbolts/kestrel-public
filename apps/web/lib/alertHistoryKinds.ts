// The alert history's types, cursor, and wording (K-716, decision 0696), with no database code,
// so tests and client components can import them.
import { followHref, KIND_WORDS, parseTarget } from "@/lib/follow/kinds";

/** Alerts per page. */
export const ALERT_HISTORY_PAGE_SIZE = 25;

/** Where an alert went, and how that went. */
export type AlertChannel = { channel: string; status: string };

/** One alert setting (rule) that matched, as the history names it. */
export type AlertRuleLabel = {
  id: string;
  /** "Topic alert", "List alert", and so on. */
  kind: string;
  /** What it watches: the sentence, list, bill, legislator, client, or legislatures. */
  name: string;
  /** Its setting's place: the Your alerts section, or the Slack tab for a Slack rule. */
  href: string;
  /** "on", "off" (turned off), or "removed". */
  state: "on" | "off" | "removed";
  channel: string;
  /** Set for a followed rule or organization: "kind:target" (K-944). */
  target?: string;
};

/** One alert: one event, on every channel it went out on, with every rule that matched it. */
export type AlertHistoryRow = {
  eventId: string;
  /** The event's type, so a lobbying or sign-in row opens its section of the bill (K-1041). */
  type?: string;
  /** The delivery time in microseconds since 1970, for the keyset cursor. */
  us: string;
  /** When the alert was made (ISO). */
  at: string;
  /** Which events `eventId` counts: "" for a bill's, else a followed rule or organization's (K-944). */
  stream: AlertStream;
  /** The page a rule or organization alert leads to; a bill alert links to its bill. */
  href?: string;
  /** "" for a rule or organization alert. */
  billId: string;
  identifier: string;
  title: string;
  timeZone: string;
  text: string;
  /** The source line under the action (lib/eventText.ts eventSource); absent for the official record. */
  source?: string;
  actedOn: string | null;
  seenAt: string | null;
  channels: AlertChannel[];
  rules: AlertRuleLabel[];
};

/** Bill events, a followed rule's own events, and follow events each number on their own. */
export type AlertStream = "" | "follow" | "rule";

export type AlertHistoryCursor = { us: string; eventId: string; stream?: "follow" | "rule" };

/** The cursor after a row: its time in microseconds, its event id, and its stream when not a bill's. */
export function alertHistoryCursor(row: Pick<AlertHistoryRow, "us" | "eventId"> & { stream?: AlertStream }): string {
  return `${row.us}_${row.eventId}${row.stream ? `_${row.stream}` : ""}`;
}

/** A cursor from the query string, or null when it is missing or malformed. */
export function parseAlertHistoryCursor(value: string | string[] | undefined): AlertHistoryCursor | null {
  const v = Array.isArray(value) ? value[0] : value;
  const m = /^(\d{1,18})_(\d{1,18})(?:_(follow|rule))?$/.exec(v ?? "");
  if (!m) return null;
  return { us: m[1]!, eventId: m[2]!, ...(m[3] ? { stream: m[3] as "follow" | "rule" } : {}) };
}

const CHANNEL_NAMES: Record<string, string> = { in_app: "In Kestrel", email: "Email", slack: "Slack" };

/** A channel in words, with how the send went when it did not simply go out. */
export function channelText(c: AlertChannel): string {
  const name = CHANNEL_NAMES[c.channel] ?? c.channel;
  if (c.status === "sent") return name;
  if (c.status === "pending") return `${name}, waiting to send`;
  if (c.status === "failed") return `${name}, failed`;
  if (c.status === "suppressed") return `${name}, not sent`;
  return name;
}

/** A rule row as the data layer reads it. */
export type RuleScopeRow = {
  id: string;
  scope: Record<string, unknown> | null;
  channel: string;
  paused: boolean;
  removed: boolean;
  slackChannel: string | null;
};

function ids(v: unknown): string[] {
  return Array.isArray(v) ? v.map(String) : typeof v === "string" ? [v] : [];
}

function named(list: string[], names: Map<string, string>, missing: string): string {
  const got = list.map((id) => names.get(id)).filter((n): n is string => !!n);
  if (got.length === 0) return missing;
  return got.length <= 2 ? got.join(", ") : `${got.slice(0, 2).join(", ")} and ${got.length - 2} more`;
}

/** How the history names one rule, and where its setting lives. */
export function ruleOf(r: RuleScopeRow, names: Map<string, string>, slug: string): AlertRuleLabel {
  const scope = r.scope ?? {};
  const settings = `/w/${slug}/settings/alerts`;
  const state = r.removed ? "removed" : r.paused ? "off" : "on";
  const base = { id: r.id, state, channel: r.channel } as const;
  const ref = parseTarget(scope.rule_kind, scope.rule_target);
  if (ref) {
    // A followed rule or organization: its setting is on its own follow page (K-944).
    const target = `${ref.kind}:${ref.target}`;
    const what = names.get(target) ?? "a record no longer here";
    return {
      ...base,
      target,
      kind: `${KIND_WORDS[ref.kind]} alert`,
      name: r.channel === "slack" && r.slackChannel ? `#${r.slackChannel}: ${what}` : what,
      href: followHref(ref.kind, ref.target),
    };
  }
  if (r.channel === "slack") {
    const what = scope.client
      ? named(ids(scope.client), names, "a client")
      : named(ids(scope.watchlists), names, "workspace lists");
    return { ...base, kind: "Slack alert", name: `${r.slackChannel ? `#${r.slackChannel}: ` : ""}${what}`, href: `/w/${slug}/settings/slack` };
  }
  const filter = scope.filter;
  if (filter && typeof filter === "object") {
    const f = filter as Record<string, unknown>;
    const said = typeof f.said === "string" && f.said.trim() ? f.said.trim() : typeof f.q === "string" ? f.q : "";
    return { ...base, kind: "Topic alert", name: said ? `“${said}”` : "a topic", href: `${settings}#topics` };
  }
  if (scope.people) {
    return { ...base, kind: "Followed legislator", name: named(ids(scope.people), names, "a legislator"), href: `${settings}#people` };
  }
  if (scope.watchlists) {
    return { ...base, kind: "List alert", name: named(ids(scope.watchlists), names, "a list"), href: `${settings}#lists` };
  }
  if (scope.bills) {
    return { ...base, kind: "Bill alert", name: named(ids(scope.bills), names, "a bill"), href: `${settings}#bills` };
  }
  if (scope.client) {
    return { ...base, kind: "Client alert", name: named(ids(scope.client), names, "a client"), href: settings };
  }
  if (scope.jurisdictions) {
    const where = ids(scope.jurisdictions).map((j) => {
      const state = /(?:state|district|territory):([a-z]{2})/.exec(j)?.[1];
      return (state ?? (j.startsWith("ocd-jurisdiction/country:us") ? "us" : j)).toUpperCase();
    });
    return { ...base, kind: "Legislature alert", name: where.join(", ") || "every legislature", href: settings };
  }
  return { ...base, kind: "Alert", name: "an alert setting", href: settings };
}

/** A rule's state in words, after its name; empty when it is on. */
export function ruleStateText(state: AlertRuleLabel["state"]): string {
  return state === "off" ? "turned off" : state === "removed" ? "removed" : "";
}
