// The choices a follow alert offers (K-38, decision 0046), with no database code, so client
// components can import them. lib/data/followAlerts.ts stores them as app.alert_rules rows.

/** Activity on a followed legislator, and the core.bill_events types each covers (alerts/match.py). */
export const FOLLOW_EVENTS = {
  votes: { label: "Roll call votes", phrase: "votes", types: ["vote.recorded"] },
  sponsorships: { label: "Sponsorships", phrase: "sponsorships", types: ["bill.introduced", "sponsor.changed"] },
} as const;
export type FollowEvent = keyof typeof FOLLOW_EVENTS;
export const FOLLOW_EVENT_KEYS = Object.keys(FOLLOW_EVENTS) as FollowEvent[];

/** The channels a follow alert can use. Slack rules post to a firm channel and stay admin-made (decision 0021). */
export const FOLLOW_CHANNELS = { in_app: "In Kestrel", email: "By email" } as const;
export type FollowChannel = keyof typeof FOLLOW_CHANNELS;
export const FOLLOW_CHANNEL_KEYS = Object.keys(FOLLOW_CHANNELS) as FollowChannel[];

export type FollowAlertSetting = { on: boolean; events: FollowEvent[]; channels: FollowChannel[] };

export function isFollowEvent(v: unknown): v is FollowEvent {
  return typeof v === "string" && Object.hasOwn(FOLLOW_EVENTS, v);
}

export function isFollowChannel(v: unknown): v is FollowChannel {
  return typeof v === "string" && Object.hasOwn(FOLLOW_CHANNELS, v);
}

/** The event types for a choice of activity, in a fixed order. */
export function typesFor(events: FollowEvent[]): string[] {
  return FOLLOW_EVENT_KEYS.filter((e) => events.includes(e)).flatMap((e) => [...FOLLOW_EVENTS[e].types]);
}

/** The setting that one user's rule rows for one person describe. */
export function settingOf(rows: { channel: string; eventTypes: string[]; paused: boolean }[]): FollowAlertSetting {
  const chosen = rows.filter((r) => r.eventTypes.length > 0 && isFollowChannel(r.channel));
  const types = new Set(chosen.flatMap((r) => r.eventTypes));
  const on = chosen.some((r) => !r.paused);
  return {
    on,
    events: FOLLOW_EVENT_KEYS.filter((e) => FOLLOW_EVENTS[e].types.some((t) => types.has(t))),
    channels: FOLLOW_CHANNEL_KEYS.filter((c) => chosen.some((r) => r.channel === c && (!on || !r.paused))),
  };
}

/** "votes and sponsorships, in Kestrel and by email", or "off". */
export function alertSummary(s: FollowAlertSetting): string {
  if (!s.on || s.events.length === 0 || s.channels.length === 0) return "off";
  const what = s.events.map((e) => FOLLOW_EVENTS[e].phrase).join(" and ");
  const where = s.channels.map((c) => FOLLOW_CHANNELS[c].replace(/^./, (x) => x.toLowerCase())).join(" and ");
  return `${what}, ${where}`;
}
