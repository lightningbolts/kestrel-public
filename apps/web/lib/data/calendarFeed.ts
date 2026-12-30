// The calendar feed's data (K-940, decision 0841). A member makes, replaces, and revokes their own
// feed in a workspace (app.calendar_feeds, own rows only). The feed route has no session: it holds
// the token's hash and asks app.calendar_feed_owner(), which answers only for a live feed whose
// member is still a member (not a client guest) of an undeleted workspace. The route then reads
// the hearings as that member, under the same policies as any page. A revoked feed, a removed
// member, and a token that never existed all answer the same: nothing.
import { asUser, type WorkspaceTx } from "@/lib/db";
import { fillLink, hearingTimeKnown, takesTestimony } from "@/lib/data/public";
import { hashFeedToken, newFeedToken } from "@/lib/calendarFeed";
import type { IcsHearing } from "@/lib/ics";
import { safeExternalUrl } from "@/lib/url";
import { siteUrl } from "@/lib/site";
import { OPEN_ITEMS } from "@/lib/data/openItems";
import { ruleDates } from "@/lib/data/ruleDates";
import { zonedTimeToUtc } from "@/lib/data/rulesIcs";

export type FeedStatus = { active: boolean; since: string | null };

export async function feedStatus(tx: WorkspaceTx): Promise<FeedStatus> {
  const { rows } = await tx.client.query<{ since: string }>(
    `select created_at::text as since from app.calendar_feeds
      where workspace_id = $1 and user_id = $2 and revoked_at is null order by created_at desc limit 1`,
    [tx.ws.id, tx.ws.userId],
  );
  return { active: rows.length > 0, since: rows[0]?.since ?? null };
}

/** Serializes creating, replacing, and revoking one member's feed in this workspace. */
async function lockFeed(tx: WorkspaceTx): Promise<void> {
  await tx.client.query("select pg_advisory_xact_lock(hashtext($1 || $2 || $3))", [
    "kestrel.calendar-feed:",
    tx.ws.id,
    tx.ws.userId,
  ]);
}

/** Revokes this member's live feed here and makes a new one. The token comes back once and is never stored. */
export async function createFeed(tx: WorkspaceTx): Promise<string> {
  if (tx.ws.role === "guest") throw new Error("Client guests have no calendar feed.");
  const token = newFeedToken();
  const hash = await hashFeedToken(token);
  await lockFeed(tx);
  await tx.client.query(
    "update app.calendar_feeds set revoked_at = now() where workspace_id = $1 and user_id = $2 and revoked_at is null",
    [tx.ws.id, tx.ws.userId],
  );
  const { rows } = await tx.client.query<{ id: string }>(
    "insert into app.calendar_feeds (workspace_id, user_id, token_hash) values ($1, $2, $3) returning id",
    [tx.ws.id, tx.ws.userId, hash],
  );
  await tx.audit({ action: "calendar.feed_created", targetType: "calendar_feed", targetId: rows[0]!.id });
  return token;
}

/** Revokes this member's live feed here. Returns whether there was one. */
export async function revokeFeed(tx: WorkspaceTx): Promise<boolean> {
  await lockFeed(tx);
  const { rows } = await tx.client.query<{ id: string }>(
    `update app.calendar_feeds set revoked_at = now()
      where workspace_id = $1 and user_id = $2 and revoked_at is null returning id`,
    [tx.ws.id, tx.ws.userId],
  );
  for (const r of rows) await tx.audit({ action: "calendar.feed_revoked", targetType: "calendar_feed", targetId: r.id });
  return rows.length > 0;
}

export type FeedOwner = { userId: string; workspaceId: string; slug: string };

/** Who a token's feed belongs to, or null. No session is needed: only the hash is looked up. */
export async function feedOwner(token: string): Promise<FeedOwner | null> {
  const hash = await hashFeedToken(token);
  return asUser(
    null,
    async (_db, client) => {
      const { rows } = await client.query<{ userId: string; workspaceId: string; slug: string }>(
        `select user_id as "userId", workspace_id as "workspaceId", slug from app.calendar_feed_owner($1)`,
        [hash],
      );
      return rows[0] ?? null;
    },
    { readOnly: true },
  );
}

type Row = {
  id: string;
  sourceKey: string;
  kind: string;
  startsAt: Date | string;
  endsAt: Date | string | null;
  location: string | null;
  status: string;
  agendaUrl: string | null;
  chamberName: string | null;
  committeeName: string | null;
  jurisdictionName: string;
  timeZone: string;
  testimonyPattern: string | null;
  revision: number | string | null;
  tracked: { identifier: string; title: string | null; kind: string }[];
};

/** The window the feed covers: a month back, so a change to a recent hearing still reaches the calendar, and a year ahead. */
export const FEED_DAYS_BACK = 30;
export const FEED_DAYS_AHEAD = 365;

/**
 * Hearings with a tracked bill of this workspace on their agenda, as calendar events. "Tracked" is
 * a bill on any list the member can read (row-level security decides which), and the query also
 * names the workspace. A removed hearing is left out; a cancelled one stays, so the calendar
 * marks it cancelled instead of keeping a stale event.
 */
export async function trackedHearings(tx: WorkspaceTx): Promise<IcsHearing[]> {
  const { rows } = await tx.client.query<Row>(
    `with tracked as (select distinct wi.bill_id from ${OPEN_ITEMS} where wi.workspace_id = $1)
     select h.id, h.source_key as "sourceKey", h.kind, h.starts_at as "startsAt", h.ends_at as "endsAt",
            h.location, h.status, h.agenda_url as "agendaUrl",
            ch.name as "chamberName", cm.name as "committeeName",
            j.name as "jurisdictionName", j.timezone as "timeZone",
            cl.url_pattern as "testimonyPattern", coalesce(h.last_run_id, 0) as revision,
            json_agg(json_build_object('identifier', b.identifier, 'title', coalesce(b.short_title, b.title), 'kind', hi.item_kind)
                     order by hi.ordinal) as tracked
       from core.hearings h
       join core.hearing_items hi on hi.hearing_id = h.id
       join tracked t on t.bill_id = hi.bill_id
       join core.bills b on b.id = hi.bill_id
       join core.jurisdictions j on j.id = h.jurisdiction_id
       left join core.committees cm on cm.id = h.committee_id
       left join core.chambers ch on ch.id = h.chamber_id
       left join core.civic_links cl on cl.jurisdiction_id = h.jurisdiction_id and cl.kind = 'testimony_signup'
      where h.removed_at is null
        and h.starts_at >= now() - make_interval(days => $2)
        and h.starts_at <= now() + make_interval(days => $3)
      group by h.id, ch.name, cm.name, j.name, j.timezone, cl.url_pattern
      order by h.starts_at, h.id
      limit 1000`,
    [tx.ws.id, FEED_DAYS_BACK, FEED_DAYS_AHEAD],
  );
  return rows.map((row) => {
    const title = row.committeeName ?? (row.kind === "floor" ? "Floor session" : row.chamberName ? `${row.chamberName} session` : "Hearing");
    const testimony =
      row.testimonyPattern &&
      takesTestimony({
        status: row.status,
        kind: row.kind,
        items: row.tracked.map((i) => ({
          billId: null, identifier: i.identifier, path: null, title: i.title, kind: i.kind ?? "other",
          description: null, baseNumber: null, session: null,
        })),
      })
        ? fillLink(row.testimonyPattern, { hearing: row.sourceKey })
        : null;
    const agenda = safeExternalUrl(row.agendaUrl);
    const lines = [
      [row.jurisdictionName, row.chamberName, title].filter(Boolean).join(", "),
      "Tracked bills:",
      ...row.tracked.map((b) => `- ${b.identifier}${b.title ? `: ${b.title}` : ""}`),
    ];
    if (agenda) lines.push(`Agenda: ${agenda}`);
    if (testimony) lines.push(`Sign up to testify: ${testimony}`);
    const revision = Number(row.revision ?? 0);
    return {
      id: row.id,
      title,
      startsAt: row.startsAt,
      endsAt: row.endsAt,
      timeZone: row.timeZone,
      dateOnly: !hearingTimeKnown(row.startsAt, row.timeZone),
      location: row.location,
      status: row.status,
      sequence: Number.isFinite(revision) ? revision : 0,
      url: testimony ?? agenda ?? `${siteUrl()}/hearings#hearing-${row.id}`,
      description: lines.join("\n"),
    };
  });
}

/**
 * Comment deadlines and rule hearings for what the workspace follows or lists (K-944, decision
 * 0845), in the same window as the hearings. A deadline is an all-day event.
 */
export async function ruleEvents(tx: WorkspaceTx): Promise<IcsHearing[]> {
  const { rows } = await ruleDates(tx, { deadlines: FEED_DAYS_AHEAD, hearings: FEED_DAYS_AHEAD, back: FEED_DAYS_BACK });
  return rows.map((r) => {
    const deadline = r.kind === "comments";
    const startsAt = zonedTimeToUtc(r.on, r.time24 ?? "00:00", r.timeZone);
    const url = `${siteUrl()}${r.path}`;
    return {
      id: `rule-${r.kind}-${r.filingId}-${r.ordinal}`,
      title: `${deadline ? "Comments close" : "Rule hearing"}: ${r.number}`,
      startsAt,
      endsAt: null,
      timeZone: r.timeZone,
      dateOnly: deadline || r.time24 === null,
      location: r.place,
      status: "scheduled",
      sequence: 0,
      url,
      description: [r.title, r.agency, url].filter(Boolean).join("\n"),
    };
  });
}
