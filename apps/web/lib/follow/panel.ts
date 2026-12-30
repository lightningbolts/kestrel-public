// What the one Follow button shows and sends, for a legislator and for every other thing that can be
// followed (decision 0993). No database code, so client components can import it.
import { FOLLOW_CHANNELS, FOLLOW_EVENT_KEYS, FOLLOW_EVENTS, type FollowAlertSetting } from "@/lib/followAlertKinds";
import {
  alertChoices,
  LOBBYING_PLACES,
  parseTarget,
  RULE_CHANNELS,
  type FollowTargetKind,
  type RuleAlertSetting,
} from "@/lib/follow/kinds";
import { plural } from "@/lib/format";

export type FollowKind = "person" | FollowTargetKind;
export type FollowRef = { kind: FollowKind; target: string };

/** One workspace the reader is in, and whether it follows the thing. It carries no name (K-919). */
export type FollowPlace = { slug: string; canEdit: boolean; following: boolean };

export type AlertSetting = { on: boolean; events: string[]; channels: string[]; cadence: "instant" | "daily" };
/** The reader's own alert in one workspace, with every choice it offers there. */
export type AlertPanel = AlertSetting & {
  eventChoices: [key: string, label: string][];
  /** `off` is a channel the plan does not include. */
  channelChoices: { key: string; label: string; off?: boolean }[];
  /** Whether email and Slack may wait for one message a day. */
  daily: boolean;
};
export type PanelPlace = FollowPlace & { name: string; alert: AlertPanel | null };
/** Everything the open menu shows, read as the signed-in reader when they open it. */
export type FollowPanel = { places: PanelPlace[]; note: string | null };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** A followed thing read from a request, or null when it has the wrong shape. */
export function parseFollow(kind: unknown, target: unknown): FollowRef | null {
  if (kind === "person") return typeof target === "string" && UUID.test(target) ? { kind, target } : null;
  return parseTarget(kind, target);
}

export function personPanel(s: FollowAlertSetting, freePlan: boolean): AlertPanel {
  return {
    ...s,
    cadence: "instant",
    eventChoices: FOLLOW_EVENT_KEYS.map((k) => [k, FOLLOW_EVENTS[k].label]),
    channelChoices: [
      { key: "in_app", label: FOLLOW_CHANNELS.in_app },
      { key: "email", label: FOLLOW_CHANNELS.email, off: freePlan },
    ],
    daily: false,
  };
}

export function targetPanel(
  kind: FollowTargetKind,
  s: RuleAlertSetting,
  opts: { paid: boolean; slack: string | null; namesBills: boolean },
): AlertPanel {
  return {
    on: s.on,
    events: s.events,
    channels: s.channels,
    cadence: s.cadence,
    eventChoices: alertChoices(kind, opts.namesBills),
    channelChoices: [
      { key: "in_app", label: RULE_CHANNELS.in_app },
      { key: "email", label: RULE_CHANNELS.email, off: !opts.paid },
      ...(opts.slack === null ? [] : [{ key: "slack", label: `${RULE_CHANNELS.slack}, ${opts.slack}` }]),
    ],
    daily: true,
  };
}

/** Whether the alert sends anything: it is on, for something, somewhere. */
export function alertSends(a: AlertPanel): boolean {
  return (
    a.on &&
    a.eventChoices.some(([k]) => a.events.includes(k)) &&
    a.channelChoices.some((c) => !c.off && a.channels.includes(c.key))
  );
}

/** One line for a closed alert: "Votes and sponsorships, in Kestrel", or "Alerts off". */
export function alertLine(a: AlertPanel): string {
  if (!alertSends(a)) return "Alerts off";
  const events = a.eventChoices.filter(([k]) => a.events.includes(k)).map(([, label]) => label);
  const what = events.length > 2 && events.length === a.eventChoices.length ? "Every change" : events.length > 2 ? plural(events.length, "kind of change", "kinds of change") : events.join(" and ");
  const where = a.channelChoices.filter((c) => !c.off && a.channels.includes(c.key)).map((c) => c.label.replace(/^./, (x) => x.toLowerCase()));
  return `${what}, ${where.join(" and ")}`;
}

/** What an organization's or lobbyist's alerts cover, in one line, or null for anything else. */
export function lobbyingNote(places: string[]): string | null {
  const known = places.flatMap((p) => LOBBYING_PLACES[p] ?? []);
  if (known.length === 0) return null;
  const read = known.filter((p) => p.every !== null);
  if (read.length === 0) return `${known[0]!.name} is not read on a schedule yet, so it sends no alerts.`;
  if (known.length === 1) return `${known[0]!.name} filings, read ${known[0]!.every}.`;
  const skipped = known.length - read.length;
  return skipped ? `${plural(skipped, "place")} it files in ${skipped === 1 ? "is" : "are"} not read on a schedule yet.` : null;
}
