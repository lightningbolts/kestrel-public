// The choices a bill or list alert offers (spec section 10; K-87, decision 0128), with no database
// code, so client components can import them. lib/data/billAlerts.ts stores them as
// app.alert_rules rows. Slack rules offer the same event types (lib/data/slack.ts).
import { FOLLOW_CHANNELS, type FollowChannel } from "@/lib/followAlertKinds";

/**
 * Event types a bill alert can carry (core.event_keys.type); the defaults are the busy ones. Each
 * must be one the normalizer emits, or a rule on it never fires (test/k87-bill-alerts.test.ts
 * checks this against services/ingest). Amendment events are not emitted yet, so that choice is
 * left out until they are. Fiscal notes come from K-94 (#162).
 */
export const BILL_EVENT_TYPES: { value: string; label: string; default: boolean; note?: string }[] = [
  { value: "stage.changed", label: "Moves to a new stage", default: true },
  { value: "hearing.scheduled", label: "Hearing scheduled", default: true },
  { value: "hearing.changed", label: "Hearing changed or cancelled", default: true },
  { value: "vote.recorded", label: "Roll call vote", default: true },
  { value: "version.added", label: "New text version", default: true },
  { value: "action.added", label: "Every new action", default: false },
  { value: "fiscal_note.added", label: "Fiscal note", default: false },
  { value: "bill.enacted", label: "Signed into law", default: true },
  { value: "bill.vetoed", label: "Vetoed", default: true },
  // A session law's effective and expiry dates, on the day (K-68, decision 0256).
  { value: "law.effective", label: "Takes effect", default: false },
  { value: "law.expires", label: "Expires", default: false },
  // An organization's lobbying names the bill for the first time in its session, and committee
  // sign-ins (K-1041, decision 0911). Sign-ins exist for Arizona and Texas only; Washington's are
  // not available (decision 0113), so the choice says where they come from.
  { value: "lobbying.reported", label: "New lobbying report", default: false },
  { value: "testimony.added", label: "Committee sign-ins", default: false, note: "Arizona and Texas" },
];

/**
 * The channels a bill or list alert offers: In Kestrel, read from the alert bell (decision 0132),
 * and by email (decision 0128).
 */
export const BILL_ALERT_CHANNELS: FollowChannel[] = ["in_app", "email"];

export const BILL_EVENT_KEYS = BILL_EVENT_TYPES.map((e) => e.value);

/** After-enactment dates are an Advocate feature (spec section 18, B7): not on the Free plan. */
export const PAID_BILL_EVENTS = ["law.effective", "law.expires"];

export function billEventAllowed(type: string, plan: string): boolean {
  return plan !== "public" || !PAID_BILL_EVENTS.includes(type);
}
export const DEFAULT_BILL_EVENTS = BILL_EVENT_TYPES.filter((e) => e.default).map((e) => e.value);

/** What a bill or list alert is on: one list (scope `watchlists`) or one bill (scope `bills`). */
export type AlertTargetKind = "list" | "bill";

export type BillAlertSetting = { on: boolean; types: string[]; channels: FollowChannel[] };

export function isBillEventType(v: unknown): v is string {
  return typeof v === "string" && BILL_EVENT_KEYS.includes(v);
}

/** The setting that one user's rule rows for one list or bill describe. */
export function billSettingOf(rows: { channel: string; eventTypes: string[]; paused: boolean }[]): BillAlertSetting {
  const chosen = rows.filter((r) => r.eventTypes.length > 0 && (BILL_ALERT_CHANNELS as string[]).includes(r.channel));
  const types = new Set(chosen.flatMap((r) => r.eventTypes));
  const on = chosen.some((r) => !r.paused);
  return {
    on,
    types: BILL_EVENT_KEYS.filter((t) => types.has(t)),
    channels: BILL_ALERT_CHANNELS.filter((c) => chosen.some((r) => r.channel === c && (!on || !r.paused))),
  };
}

/** A short summary of the setting, or "off". */
export function billAlertSummary(s: BillAlertSetting): string {
  if (!s.on || s.types.length === 0 || s.channels.length === 0) return "off";
  // "in Kestrel and by email", as a follow alert's summary says it (lib/followAlertKinds.ts).
  const where = s.channels.map((c) => FOLLOW_CHANNELS[c].replace(/^./, (x) => x.toLowerCase())).join(" and ");
  return `activity ({n} chosen), {where}`.replace("{n}", String(s.types.length)).replace("{where}", where);
}
