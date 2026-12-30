// The live sync notice (K-438, decision 0496). After a workspace change commits, the action sends
// the workspace's Durable Object one notice, and the object passes it to the open tabs. A notice
// names what kind of thing changed and its ids, never its data: a tab that gets one re-reads
// through the normal authorized paths, so row-level security stays the only gate on what anyone
// sees. Shared by the action side (notify.ts), the object (hub.ts) and the browser (client.ts).

/** What changed. A closed set, so a notice cannot carry free text. */
export const NOTICE_KINDS = [
  "track", // a bill tracked, untracked, added to or removed from a list
  "list", // a list made
  "follow", // a legislator followed or unfollowed, or a follow alert saved
  "seen", // Mark all as seen
  "position", // a position's grade, fields or review flag
  "alert", // a list or bill alert setting
  "note", // a note on bill text added or deleted
  "draft", // a draft's sections, details, status, comments or version
  "report", // a saved report made, run or deleted, or a draft export queued
  "lobbying", // a lobbying log entry, carry forward, or filed mark
  "conflict", // a client conflict acknowledged
  "history", // recently viewed bills cleared
  "member", // an invitation sent, resent or revoked; a role changed; a member removed
  "client", // a client added
  "settings", // domain joining turned on or off
  "slack", // a Slack channel connected or turned off, or a Slack alert saved
  "inbox", // an alert in the bell marked read
] as const;

export type NoticeKind = (typeof NOTICE_KINDS)[number];

/** Who in the workspace gets a notice. */
export type Audience =
  /** Every member except client guests. */
  | { to: "members" }
  /** Members, and the client guests of this one client (an object that client's scope can read). */
  | { to: "client"; client: string }
  /** Only the acting user's own tabs (their alerts, their seen marks, their bell). */
  | { to: "self"; user: string };

/** What a tab receives: the whole message, and the only one the object sends. */
export type Notice = { kind: NoticeKind; ids: string[]; actorTab: string | null };

/** What an action sends the object: the notice and who gets it. */
export type Envelope = Notice & { audience: Audience };

export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
/** A tab's id: random, made in the browser, never anything else. */
export const TAB_ID = /^[A-Za-z0-9_-]{8,40}$/;
/** The header a tab's server action requests carry its id in (client.ts adds it). */
export const TAB_HEADER = "x-kestrel-tab";
export const MAX_IDS = 50;

function isKind(v: unknown): v is NoticeKind {
  return typeof v === "string" && (NOTICE_KINDS as readonly string[]).includes(v);
}

/** Only ids that look like row ids, at most MAX_IDS: a notice never carries anything else. */
export function cleanIds(ids: readonly unknown[]): string[] {
  return [...new Set(ids.filter((id): id is string => typeof id === "string" && UUID.test(id)))].slice(0, MAX_IDS);
}

export function cleanTab(tab: unknown): string | null {
  return typeof tab === "string" && TAB_ID.test(tab) ? tab : null;
}

/** The notice built field by field from known values, so nothing else can ride along. */
export function notice(kind: NoticeKind, ids: readonly unknown[], actorTab: unknown): Notice {
  return { kind, ids: cleanIds(ids), actorTab: cleanTab(actorTab) };
}

function audienceOf(v: unknown): Audience | null {
  if (typeof v !== "object" || v === null) return null;
  const a = v as Record<string, unknown>;
  if (a.to === "members") return { to: "members" };
  if (a.to === "client" && typeof a.client === "string" && UUID.test(a.client)) return { to: "client", client: a.client };
  if (a.to === "self" && typeof a.user === "string" && UUID.test(a.user)) return { to: "self", user: a.user };
  return null;
}

/** An envelope from untrusted JSON, or null when any part is not what an action sends. */
export function parseEnvelope(raw: unknown): Envelope | null {
  if (typeof raw !== "object" || raw === null) return null;
  const r = raw as Record<string, unknown>;
  const audience = audienceOf(r.audience);
  if (!isKind(r.kind) || !Array.isArray(r.ids) || !audience) return null;
  return { ...notice(r.kind, r.ids, r.actorTab), audience };
}

/** A notice from a socket message, or null when it is not one. */
export function parseNotice(raw: string): Notice | null {
  let v: unknown;
  try {
    v = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof v !== "object" || v === null) return null;
  const r = v as Record<string, unknown>;
  if (!isKind(r.kind) || !Array.isArray(r.ids)) return null;
  return notice(r.kind, r.ids, r.actorTab);
}
