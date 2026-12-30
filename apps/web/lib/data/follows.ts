// Followed legislators (owner decision of 2026-11-22, decision 0040). A workspace follows a
// person in app.follows; the Followed legislators folder shows a feed of their new activity:
// bills they sponsor being introduced, their sponsorships being added, and their roll call votes.
// Reads are per user and run through asUser or inWorkspace, never through lib/cache.ts.
import type { ClientBase } from "pg";
import { asUser, STATEMENT_TIMEOUT, type TxOptions, type WorkspaceTx } from "@/lib/db";
import type { Plan, Role } from "@kestrel/schema/app";
import { CHAMBER_KIND_SQL } from "@/lib/data/districts";
import { checkFollowLimit } from "@/lib/data/limits";
import { pauseFollowAlert, startFollowAlert } from "@/lib/data/followAlerts";
import { dayOf } from "@/lib/feedDays";
import { DEFAULT_TIME_ZONE } from "@/lib/format";
import type { FollowPlace } from "@/lib/follow/panel";
import { positionWord } from "@/lib/seats";

type RawFollows = { workspaces: { slug: string; name: string; plan: Plan; role: Role; canEdit: boolean; people: string[] }[] };

/** Every workspace the user belongs to, and which of these people each follows. */
export async function followTargets(userId: string, personIds: string[], options: TxOptions = {}): Promise<RawFollows> {
  return asUser(userId, (_db, client) => followTargetsOn(client, userId, personIds), { ...options, readOnly: true });
}

/** followTargets on a transaction the caller already holds as this reader (K-930). */
export async function followTargetsOn(client: ClientBase, userId: string, personIds: string[]): Promise<RawFollows> {
  // A client guest cannot read follows (follows_read), so their array is always empty.
  const { rows } = await client.query<{ slug: string; name: string; plan: Plan; role: Role; people: string[] }>(
    `select w.slug, w.name, w.plan, m.role,
            coalesce((select array_agg(f.person_id) from app.follows f
                       where f.workspace_id = w.id and f.person_id = any($2::uuid[])), '{}') as people
       from app.workspaces w
       join app.memberships m on m.workspace_id = w.id and m.user_id = $1
      where w.deleted_at is null
      order by w.name`,
    [userId, personIds],
  );
  return {
    workspaces: rows.map((w) => ({ ...w, canEdit: ["owner", "admin", "editor"].includes(w.role) })),
  };
}

/**
 * The menu for one person: each workspace checked when it follows them. It carries no workspace
 * name: only public pages draw it, and what they pass to a button is printed in their HTML (K-919,
 * decision 0820). The button asks for the names when its reader opens the menu.
 */
export function targetsForPerson(raw: RawFollows, personId: string): FollowPlace[] {
  return raw.workspaces.map((w) => ({ slug: w.slug, canEdit: w.canEdit, following: w.people.includes(personId) }));
}

/** "Rep." for a state house or U.S. House member, "Sen." for a senator, from the latest role. */
export function honorific(kind: string | null | undefined): string {
  if (kind === "upper" || kind === "us-senate") return "Sen.";
  if (kind === "lower" || kind === "congress") return "Rep.";
  return "";
}

/** "Rep. Jane Doe" for each person found, by id, in one read. */
export async function personLabels(client: ClientBase, personIds: string[]): Promise<Map<string, string>> {
  const { rows } = await client.query<{ id: string; name: string; kind: string | null }>(
    `select p.id, p.full_name as name,
            (select ${CHAMBER_KIND_SQL} from core.person_roles r join core.chambers c on c.id = r.chamber_id
              where r.person_id = p.id order by r.end_date is null desc, r.start_date desc limit 1) as kind
       from core.people p where p.id = any($1::uuid[])`,
    [personIds],
  );
  return new Map(rows.map((r) => [r.id, [honorific(r.kind), r.name].filter(Boolean).join(" ")]));
}

/** "Rep. Jane Doe", for the toast. */
export async function personLabel(client: ClientBase, personId: string): Promise<string> {
  const [label] = (await personLabels(client, [personId])).values();
  if (label === undefined) throw new Error("That legislator is not in Kestrel.");
  return label;
}

export async function followPerson(tx: WorkspaceTx, personId: string): Promise<string> {
  if (!tx.ws.canEdit) throw new Error("Your role does not allow following legislators.");
  const label = await personLabel(tx.client, personId);
  await checkFollowLimit(tx, personId);
  const { rows } = await tx.client.query<{ id: string }>(
    `insert into app.follows (workspace_id, person_id, added_by) values ($1, $2, $3)
     on conflict (workspace_id, person_id) do nothing returning id`,
    [tx.ws.id, personId, tx.ws.userId],
  );
  const id = rows[0]?.id;
  if (id) {
    await tx.audit({ action: "person.followed", targetType: "follow", targetId: id, after: { personId } });
    // The follower's own alert starts on (decision 0046). Other members set theirs in settings.
    await startFollowAlert(tx, personId);
  }
  return label;
}

export async function unfollowPerson(tx: WorkspaceTx, personId: string): Promise<string> {
  if (!tx.ws.canEdit) throw new Error("Your role does not allow unfollowing legislators.");
  const label = await personLabel(tx.client, personId);
  const { rows } = await tx.client.query<{ id: string }>(
    "delete from app.follows where workspace_id = $1 and person_id = $2 returning id",
    [tx.ws.id, personId],
  );
  const id = rows[0]?.id;
  if (id) {
    await tx.audit({ action: "person.unfollowed", targetType: "follow", targetId: id, before: { personId } });
    // Every member's follow alert stops matching now (alerts/match.py); this user's is paused too.
    await pauseFollowAlert(tx, personId);
  }
  return label;
}

export type FollowedPerson = {
  personId: string;
  name: string;
  party: string | null;
  kind: string | null;
  chamberName: string | null;
  district: string | null;
  addedAt: Date;
};

/**
 * The earliest floor of the reader's follows, as the cursor's microseconds (K-1063): an item
 * detected at or before it is new for no one, so a page that reaches it holds every new item.
 */
export async function peopleLowFloor(tx: WorkspaceTx): Promise<bigint | null> {
  const { rows } = await tx.client.query<{ low: string | null }>(
    `with ${FLOORS} select ((extract(epoch from fp.low) * 1000000)::bigint)::text as low from fp`,
    [tx.ws.id, tx.ws.userId],
  );
  return rows[0]?.low ? BigInt(rows[0].low) : null;
}

/**
 * The new items, counted from the feed's own first page instead of by walking every event since the
 * floor, which grew with every legislature added and took 10 s (K-1063, decision 0927). `exact` is
 * false when older pages may hold more new items.
 */
export function newOnFirstPage(
  rows: readonly Pick<FeedItem, "isNew" | "cursor">[],
  more: boolean,
  low: bigint | null,
): { count: number; exact: boolean } {
  const count = rows.filter((r) => r.isNew).length;
  const last = rows[rows.length - 1];
  return { count, exact: !more || !last || (low !== null && BigInt(last.cursor) <= low) };
}

/** Count of people this workspace follows. */
export async function followedPeopleCount(tx: WorkspaceTx): Promise<number> {
  const { rows } = await tx.client.query<{ n: number }>(
    `select count(*)::int as n from app.follows where workspace_id = $1`,
    [tx.ws.id],
  );
  return rows[0]?.n ?? 0;
}

/** The people this workspace follows, by name. Client guests read none (follows_read). */
export async function followedPeople(tx: WorkspaceTx): Promise<FollowedPerson[]> {
  const { rows } = await tx.client.query<FollowedPerson>(
    `select p.id as "personId", p.full_name as name, r.party, r.kind, r."chamberName", r.district,
            f.added_at as "addedAt"
       from app.follows f
       join core.people p on p.id = f.person_id
       left join lateral (
         select r.party, ${CHAMBER_KIND_SQL} as kind, c.name as "chamberName", d.code as district
           from core.person_roles r join core.chambers c on c.id = r.chamber_id
           left join core.districts d on d.id = r.district_id
          where r.person_id = p.id order by r.end_date is null desc, r.start_date desc limit 1) r on true
      where f.workspace_id = $1
      order by p.sort_name`,
    [tx.ws.id],
  );
  return rows;
}

export type FeedItem = {
  eventId: string;
  kind: "introduced" | "sponsor" | "vote";
  personId: string;
  personName: string;
  detectedAt: Date;
  occurredOn: string | null;
  billId: string;
  identifier: string;
  title: string;
  path: string;
  /** The sponsor kind for a sponsorship, the cast for a vote. */
  detail: string;
  motion: string | null;
  result: string | null;
  voteId: string | null;
  isNew: boolean;
  /** detected_at in microseconds since 1970, for the keyset cursor. */
  cursor: string;
};

export const FEED_PAGE = 100;

/**
 * One vote line, in the words the feed reads (K-600, audit W20): "Voted Aye on the cloture motion,
 * S.Res. 979 (passed)". A motion that only repeats the result ("Passed") is left out, so the line
 * reads "Voted Aye, HB 1 (passed)", never "on Passed" or "Passed, passed".
 */
export function voteFeedLine(
  position: string,
  motion: string | null,
  identifier: string,
  result: string | null,
): string {
  const word = positionWord(position);
  const resultWord = result === "pass" ? "passed" : result === "fail" ? "failed" : null;
  const cleaned = (motion ?? "").trim().replace(/^on\s+/i, "").trim();
  const onlyResult =
    cleaned.length === 0 ||
    /^(passed|failed)$/i.test(cleaned) ||
    (resultWord !== null && cleaned.toLowerCase() === resultWord);
  return onlyResult
    ? `Voted ${word}, ${identifier}${resultWord ? ` (${resultWord})` : ""}`
    : `Voted ${word} on ${cleaned}, ${identifier}${resultWord ? ` (${resultWord})` : ""}`;
}

/** "A", "A and B", "A, B, and C". */
export function joinNames(names: string[]): string {
  const unique = [...new Set(names)];
  if (unique.length <= 1) return unique[0] ?? "";
  if (unique.length === 2) return `${unique[0]} and ${unique[1]}`;
  return `${unique.slice(0, -1).join(", ")}, and ${unique[unique.length - 1]}`;
}

/** One feed row: one person's item, or the same bill and action kind on the same day merged. */
export type FeedGroup = {
  key: string;
  day: string;
  items: FeedItem[];
  names: string;
};

/**
 * Merge items for the same bill and action kind on the same day (K-600, audit W20), so two
 * cosponsors of one bill read as one line naming both. A vote keeps its motion, position, and
 * result in the key: two members on opposite sides of one vote are two lines, not one.
 */
export function groupFeed(items: readonly FeedItem[], timeZone = DEFAULT_TIME_ZONE): FeedGroup[] {
  const groups = new Map<string, FeedGroup>();
  for (const item of items) {
    const day = dayOf(item.detectedAt, timeZone);
    const key = [day, item.billId, item.kind, item.detail, item.motion ?? "", item.result ?? ""].join("|");
    const found = groups.get(key);
    if (found) found.items.push(item);
    else groups.set(key, { key, day, items: [item], names: item.personName });
  }
  return [...groups.values()].map((g) => ({ ...g, names: joinNames(g.items.map((i) => i.personName)) }));
}

/** A sponsor.changed event `a` that records sponsorship `sp` being added. */
function addsSponsor(sp: string, a: string): string {
  return `(${a}.type = 'sponsor.changed' and ${a}.payload->>'change' = 'add'
           and ${a}.payload->>'name' = ${sp}.name_raw and ${a}.payload->>'kind' = ${sp}.kind)`;
}

/**
 * True when sponsorship `sp` existed when the bill was introduced (event `i`), so the
 * introduction counts for that sponsor. A sponsor first recorded by a run after the one that
 * recorded the introduction is a later addition, even when its stored date (the source's, or
 * the detection date for an undated source such as Washington) is the introduction day.
 * Otherwise the stored date decides: added_on is null for the undated sponsors a new bill
 * arrived with, and a sponsor dated after the introduction is a later addition. A later sponsor
 * shows only as a sponsorship addition, never as the introduction.
 */
function atIntroduction(sp: string, i: string): string {
  // A floor sponsor carried the bill later, in one chamber: never part of its introduction (0434).
  return `(${sp}.kind <> 'floor' and not exists (select 1 from core.bill_events a
                        where a.bill_id = ${i}.bill_id and a.run_id <> ${i}.run_id and ${addsSponsor(sp, "a")})
           and (${sp}.added_on is null
                or (${i}.occurred_on is not null and ${sp}.added_on <= ${i}.occurred_on)))`;
}

/** Bill events that count as a followed sponsor's introduction or sponsorship addition. */
function sponsorEvent(sp: string, e: string): string {
  return `(${e}.type = 'bill.introduced' and ${atIntroduction(sp, e)})
          or (${addsSponsor(sp, e)}
              -- a sponsor the bill was introduced with is part of its introduction
              and not exists (select 1 from core.bill_events i
                               where i.bill_id = ${e}.bill_id and i.type = 'bill.introduced'
                                 and ${atIntroduction(sp, "i")}))`;
}

/**
 * The user's floor for each followed person (`f`), and the followed people as one array with the
 * earliest floor (`fp`). The floor is the later of when the workspace started following the
 * person, when the user joined, and the user's last "Mark all as seen" in the folder.
 */
const FLOORS = `f as (
       select f.person_id, greatest(f.added_at, m.joined_at, s.seen_at) as floor
         from app.follows f
         join app.memberships m on m.workspace_id = f.workspace_id and m.user_id = $2
         left join app.seen_marks s on s.workspace_id = f.workspace_id and s.user_id = $2
              and s.kind = 'people' and s.target_id = f.workspace_id
        where f.workspace_id = $1),
     fp as (select coalesce(array_agg(person_id), '{}') as ids, min(floor) as low from f)`;

/** The three event types the feed shows; the partial index bill_events_people holds only these (0495). */
const FEED_TYPES = `('bill.introduced', 'sponsor.changed', 'vote.recorded')`;

/**
 * The feed items of one event `e`, a lateral subquery: one row for each followed person the event
 * is about. The followed people are an array, so each event is checked once, not once a person.
 * Only events on a bill that is not removed count, in the feed and in the new count alike, so the
 * count always equals the new items the feed shows (owner, 2026-12-03; decision 0495).
 *   - A bill introduced, or a sponsor added: the bill's linked sponsors (bill_sponsors_person).
 *   - A roll call recorded: the event's key names the vote's source_key, or the source_key of a
 *     retired copy the vote replaced (core.votes.replaced_by, decision 0095), so the live vote is
 *     the keyed row itself or the row it points to; then the followed people's casts on it.
 * core.record_event writes an event's bill_id and type to both core.event_keys and
 * core.bill_events (AGENTS.md rule 26), so e.type stands for k.type.
 */
function eventItems(e: string): string {
  const live = (bill: string) => `and exists (select 1 from core.bills b where b.id = ${bill} and b.removed_at is null)`;
  return `(
       select case ${e}.type when 'bill.introduced' then 'introduced' else 'sponsor' end as kind,
              sp.person_id, sp.kind as detail, null::text as motion, null::text as result, null::uuid as vote_id
         from core.bill_sponsors sp
        where ${e}.type in ('bill.introduced', 'sponsor.changed')
          and sp.bill_id = ${e}.bill_id and sp.person_id = any((select ids from fp)::uuid[])
          and (${sponsorEvent("sp", e)})
          ${live("sp.bill_id")}
       union all
       select 'vote', c.person_id, c.position, v.motion, v.result, v.id
         from core.event_keys k
         join core.votes x on x.source_key = k.dedupe_key
         cross join lateral (select x.id union all select x.replaced_by where x.replaced_by is not null) cand(id)
         join core.votes v on v.id = cand.id and v.removed_at is null and v.record_kind = 'roll_call'
          and v.bill_id = k.bill_id
         join core.vote_casts c on c.vote_id = v.id and c.person_id = any((select ids from fp)::uuid[])
        where ${e}.type = 'vote.recorded' and k.id = ${e}.event_id and k.type = 'vote.recorded'
          ${live("v.bill_id")})`;
}

/**
 * Every feed item of the followed people (or of one of them, $3), read from the people instead of
 * from the events (K-1063, decision 0927): each person's sponsorships and casts, then their events.
 * Its cost is what those people did, so it does not grow with every legislature added, as a walk of
 * all events does. `low` bounds detected_at with one value, so older monthly partitions are never
 * opened. `offset 0` keeps the events an index lookup a sponsorship: left to choose, the planner
 * guessed 1,800 new events where there were a million, and read them all. The rules are
 * eventItems' own; test/k437-people-feed.test.ts holds the two equal.
 *
 * With `voteWalk` the casts come from that many of the newest roll calls instead (K-1066, decision
 * 0930). A person has a few hundred sponsorships and thousands of casts, and finding the new ones among
 * the casts read 1.3 GB. `walk` says whether older roll calls were left out, and from when.
 */
function personItems(bound: string, voteWalk: number | null = null): string {
  const who = "any((select ids from who)::uuid[])";
  const sponsors = (where: string) =>
    `select sp.* from core.bill_sponsors sp where sp.person_id = ${who} and sp.removed_on is ${where}`;
  const castsByPerson = `select e.event_id, e.detected_at, e.occurred_on, e.bill_id, 'vote',
              c.person_id, c.position, v.motion, v.result, v.id
         from core.vote_casts c
         join core.votes v on v.id = c.vote_id and v.removed_at is null and v.record_kind = 'roll_call'
         join core.bills b on b.id = v.bill_id and b.removed_at is null
         cross join lateral (select v.source_key union all
                             select r.source_key from core.votes r where r.replaced_by = v.id) vk(key)
         join core.event_keys k on k.bill_id = v.bill_id and k.type = 'vote.recorded' and k.dedupe_key = vk.key
         join core.bill_events e on e.event_id = k.id and ${bound}
        where c.person_id = ${who}`;
  const castsByEvent = `select e.event_id, e.detected_at, e.occurred_on, e.bill_id, m.* from walked e cross join lateral ${eventItems("e")} m`;
  const walked = `walked as materialized (
       select e.* from core.bill_events e
        where e.type in ${FEED_TYPES} and e.type = 'vote.recorded' and ${bound}
        order by e.detected_at desc, e.event_id desc limit ${voteWalk}),
     walk as (select count(*) = ${voteWalk} as cut, min(detected_at) as oldest from walked),`;
  return `who as (select coalesce(array_agg(person_id), '{}') as ids from f where $3::uuid is null or person_id = $3::uuid),
     ${voteWalk === null ? "" : walked}
     items as (
       select e.event_id, e.detected_at, e.occurred_on, e.bill_id,
              case e.type when 'bill.introduced' then 'introduced' else 'sponsor' end as kind,
              sp.person_id, sp.kind as detail, null::text as motion, null::text as result, null::uuid as vote_id
         from (${sponsors("null")} union all ${sponsors("not null")}) sp
         join core.bills b on b.id = sp.bill_id and b.removed_at is null
         cross join lateral (
           select e.event_id, e.type, e.detected_at, e.occurred_on, e.bill_id, e.payload, e.run_id
             from core.bill_events e
            where e.bill_id = sp.bill_id and e.type in ('bill.introduced', 'sponsor.changed') and ${bound}
           offset 0) e
        where (${sponsorEvent("sp", "e")})
       union all
       ${voteWalk === null ? castsByPerson : castsByEvent})`;
}

/**
 * New-activity feed for the workspace's followed legislators, newest first. An item is new when
 * it was detected after the user's floor for the person (FLOORS).
 * Keyset paging on (detected_at in microseconds, event_id, person_id).
 *
 * K-437 (decision 0495): the walk starts from the newest events of the three feed types
 * (bill_events_people) and stops once it has a page, instead of reading every cast and
 * sponsorship the followed people ever had. The bound on detected_at repeats the keyset's first
 * key so the index skips newer events; the keyset itself still decides.
 */
export async function peopleFeed(
  tx: WorkspaceTx,
  before: { at: string; eventId: string; personId: string } | null = null,
  limit = FEED_PAGE,
  personId: string | null = null,
  walks = WALKS,
): Promise<FeedItem[]> {
  // One legislator's page starts from that legislator. Dropping the others after the limit, as this
  // once did, showed only what they did among everyone's newest 100 items, with no way to older ones.
  if (!personId) {
    // Most pages fill within the newest events. People with little recent activity do not, and
    // walking on would read every legislature's events to find that out, so the rest starts from them.
    const rows = (await slowRead(tx, () => feedPage(tx, "events", before, limit, null, walks)))!;
    if (rows.length >= limit) return rows;
  }
  return slowRead(tx, async () => {
    if (!personId) {
      const rows = await feedPage(tx, "votes", before, limit, null, walks);
      if (rows) return rows;
    }
    return (await feedPage(tx, "people", before, limit, personId, walks))!;
  });
}

/**
 * The ceiling on the reads that start from the followed people. A member of Congress has thousands of
 * casts, and the first read of a day finds none of them in memory: that passed the 5 s default and the
 * reader got an error page (K-1065, decision 0929). The next read takes about 2 s.
 */
export const PEOPLE_READ_TIMEOUT = "10s";

/** Runs `read` under that ceiling, then puts the default back for the transaction's other reads. */
async function slowRead<T>(tx: WorkspaceTx, read: () => Promise<T>): Promise<T> {
  // Sent together: the client keeps their order, so the ceiling costs no round trip in a pipeline.
  const [, value] = await Promise.all([
    tx.client.query(`set local statement_timeout = '${PEOPLE_READ_TIMEOUT}'`),
    read(),
  ]);
  await tx.client.query(`set local statement_timeout = '${STATEMENT_TIMEOUT}'`);
  return value;
}

/**
 * `events`: the newest events a feed page walks before it reads from the people instead (K-1063).
 * `votes`: the newest roll calls read then, before every cast of theirs is (K-1066). Tests shorten both.
 */
const WALKS = { events: 5000, votes: 1000 };
/** The same for the exact count, which needs every roll call since the reader last looked. */
const COUNT_VOTES = 5000;
/** The same for the folder dot, which every workspace page reads. */
const DOT_WALK = 1000;

/**
 * One page of the feed. "votes" reads the newest roll calls and every sponsorship: its page is whole
 * when no roll call was left out, or when the page ends after the oldest one read. Otherwise null.
 */
async function feedPage(
  tx: WorkspaceTx,
  from: "events" | "votes" | "people",
  before: { at: string; eventId: string; personId: string } | null,
  limit: number,
  personId: string | null,
  walks: typeof WALKS,
): Promise<FeedItem[] | null> {
  const people = from !== "events";
  const votes = from === "votes";
  const upTo = "($4::bigint is null or e.detected_at <= timestamptz 'epoch' + $4::bigint * interval '1 microsecond')";
  const at = "(extract(epoch from e.detected_at) * 1000000)::bigint";
  const source = people
    ? `(select e.* from items e
         where $4::bigint is null or (${at}, e.event_id, e.person_id) < ($4::bigint, $5::bigint, $6::uuid)`
    : `(select e.event_id, e.detected_at, e.occurred_on, e.bill_id, m.*
          from (select * from core.bill_events e
                 where e.type in ${FEED_TYPES} and $3::uuid is null
                   and ($4::bigint is null or e.detected_at <= timestamptz 'epoch' + $4::bigint * interval '1 microsecond')
                 order by e.detected_at desc, e.event_id desc limit ${walks.events}) e
          cross join lateral ${eventItems("e")} m
         where $4::bigint is null or (${at}, e.event_id, m.person_id) < ($4::bigint, $5::bigint, $6::uuid)`;
  const { rows } = await tx.client.query<FeedItem & { cut?: boolean; whole?: boolean }>(
    `with ${FLOORS}${people ? `, ${votes ? personItems(upTo, walks.votes) : personItems("true")}` : ""}
     select i.event_id::text as "eventId", i.kind, i.person_id as "personId", p.full_name as "personName",
            i.detected_at as "detectedAt", i.occurred_on::text as "occurredOn", i.bill_id as "billId",
            b.identifier, coalesce(b.short_title, b.title) as title,
            '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number as path,
            i.detail, i.motion, i.result, i.vote_id as "voteId",
            (i.detected_at > (select f.floor from f where f.person_id = i.person_id)) as "isNew",
            ((extract(epoch from i.detected_at) * 1000000)::bigint)::text as cursor
            ${votes ? ", (select cut from walk) as cut, i.detected_at > (select oldest from walk) as whole" : ""}
       from ${source}
              order by e.detected_at desc, e.event_id desc, ${people ? "e" : "m"}.person_id desc
              limit $7) i
       join core.people p on p.id = i.person_id
       join core.bills b on b.id = i.bill_id
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
      order by i.detected_at desc, i.event_id desc, i.person_id desc`,
    [tx.ws.id, tx.ws.userId, personId, before?.at ?? null, before?.eventId ?? null, before?.personId ?? null, limit],
  );
  if (!votes) return rows;
  const last = rows[rows.length - 1];
  // No row carries no word on whether roll calls were left out, so the people answer that.
  if (!last || (last.cut && !(rows.length >= limit && last.whole))) return null;
  for (const row of rows) {
    delete row.cut;
    delete row.whole;
  }
  return rows;
}

/**
 * How many feed items are new for this user, exactly, read from the followed people (K-1063,
 * decision 0927). With `cap` 1 it says only whether any is, for the folder dot on every workspace
 * page: the newest events answer that when a followed person has been busy or the reader looked
 * lately, and only when they do not are the older ones read (anyOlderNews).
 */
export async function peopleNewCount(tx: WorkspaceTx, cap: 1 | null = null, voteWalk = COUNT_VOTES, dotWalk = DOT_WALK): Promise<number> {
  if (cap) {
    const { rows } = await tx.client.query<{ any: boolean; cut: boolean }>(
      `with ${FLOORS},
       walk as materialized (
         select e.* from core.bill_events e
          where e.type in ${FEED_TYPES} and e.detected_at > (select low from fp)
          order by e.detected_at desc limit ${dotWalk})
       select exists (select 1 from walk e cross join lateral ${eventItems("e")} m
                       where e.detected_at > (select f.floor from f where f.person_id = m.person_id)) as any,
              (select count(*) from walk) = ${dotWalk} as cut`,
      [tx.ws.id, tx.ws.userId],
    );
    if (rows[0]?.any) return 1;
    if (!rows[0]?.cut) return 0;
    return (await slowRead(tx, () => anyOlderNews(tx))) ? 1 : 0;
  }
  return slowRead(tx, async () => {
    const count = async (walk: number | null) => {
      const { rows } = await tx.client.query<{ n: number; cut: boolean }>(
        `with ${FLOORS}, ${personItems("e.detected_at > (select low from fp)", walk)}
         select count(*)::int as n, ${walk === null ? "false" : "(select cut from walk)"} as cut
           from items i join f on f.person_id = i.person_id and i.detected_at > f.floor`,
        [tx.ws.id, tx.ws.userId, null],
      );
      return rows[0];
    };
    const recent = await count(voteWalk);
    return (recent?.cut ? await count(null) : recent)?.n ?? 0;
  });
}

/**
 * Whether anything is new for this reader, for the dot when the newest events did not say (K-1235,
 * decision 1003). It reads the events since the reader's floor once and keeps the roll calls and the
 * events on a bill a followed person sponsors, so only those are checked by eventItems' rules. The
 * exact count did this before: it looked up the events of every bill they ever sponsored, 2.1 s on
 * production, and every workspace page waited for it.
 */
async function anyOlderNews(tx: WorkspaceTx): Promise<boolean> {
  const bills = (removed: string) =>
    `select sp.bill_id from core.bill_sponsors sp
      where sp.person_id = any((select ids from fp)::uuid[]) and sp.removed_on is ${removed}`;
  const { rows } = await tx.client.query<{ any: boolean }>(
    `with ${FLOORS},
     mine as materialized (${bills("null")} union ${bills("not null")}),
     walk as materialized (
       select e.* from core.bill_events e
        where e.type in ${FEED_TYPES} and e.detected_at > (select low from fp)
          and (e.type = 'vote.recorded' or e.bill_id in (select bill_id from mine)))
     select exists (select 1 from walk e cross join lateral ${eventItems("e")} m
                     where e.detected_at > (select f.floor from f where f.person_id = m.person_id)) as any`,
    [tx.ws.id, tx.ws.userId],
  );
  return rows[0]?.any ?? false;
}
