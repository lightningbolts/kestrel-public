// Server reads shared by the public topic comparison page and its workspace version (K-951).
// Public data only: every read goes through sharedRead on a public connection, keyed by the
// interpreted query and never by a raw sentence or a reader.
import type { ClientBase } from "pg";
import {
  onOneConnection,
  publicConnection,
  sharedRead,
  type PublicConnection,
} from "@/lib/cache";
import { jurisdiction, latestRead, latestReadNational, withPublic } from "@/lib/data/public";
import {
  partCounts,
  topicCube,
  topicFulltext,
  topicHeadings,
  type TopicCube,
  type TopicHeadings,
  heldPeriods,
  newestBills,
  type HeldPeriod,
  type Proposal,
} from "@/lib/data/topicCompare";
import { matchedIds, topicOrgs, topicSponsors, topicTestimony, type MatchedBills, type TopicOrg, type TopicSponsors, type TopicTestimony } from "@/lib/data/topicPeople";
import { kept, type Kind, type KeptValues } from "@/lib/kept";
import { textWindows, WINDOWS, type TextHit } from "@/lib/data/textSearch";
import type { Topic, TopicPart } from "@/lib/topics/interpret";
import type { TopicFilters } from "@/lib/topics/address";

export const topicToday = () => new Date().toISOString().slice(0, 10);

/** Close a page connection once every read sharing it has settled; a failure is reported by its read. */
export function settleRest(on: PublicConnection, tasks: readonly Promise<unknown>[]): void {
  void onOneConnection(on, tasks).catch(() => undefined);
}

export type Timeout = { kind: "timeout" };
export type ReadResult<T> = { kind: "ok"; value: T } | Timeout;

export function isTimeout(error: unknown): boolean {
  const e = error as { code?: unknown; message?: unknown; cause?: unknown } | null;
  if (!e || typeof e !== "object") return false;
  if (e.code === "57014") return true;
  if (typeof e.message === "string" && /statement timeout/i.test(e.message)) return true;
  return e.cause ? isTimeout(e.cause) : false;
}

export function timed<T>(promise: Promise<T>): Promise<ReadResult<T>> {
  return promise.then(
    (value) => ({ kind: "ok" as const, value }),
    (error: unknown) => {
      if (isTimeout(error)) return { kind: "timeout" as const };
      throw error;
    },
  );
}

/** A topic on this many bills is slow to count, so what was read of it is kept (K-1093, decision 0947). */
export const BROAD_TOPIC = 2_000;
/** Kept answers are read again behind a visit after six hours, and never served past a day. */
const AGAIN_AFTER = 6 * 3600;
const KEPT_FOR = 24 * 3600;

type TopicKind = Extract<Kind, `topic-${string}`>;

/** A broad topic's answer, kept outside the build, so a deploy or a quiet day does not make its next reader wait. */
function keptTopic<K extends TopicKind>(kind: K, q: string, client: ClientBase, read: (client: ClientBase) => Promise<KeptValues[K]>, broad: (value: KeptValues[K]) => boolean): Promise<KeptValues[K]> {
  return kept<K>([kind, q], {
    version: "1",
    maxAge: KEPT_FOR,
    again: { after: AGAIN_AFTER, read: () => withPublic(read) },
    keep: broad,
    staleOnError: true,
    read: () => read(client),
  });
}

const billsIn = (cube: TopicCube) => cube.cells.reduce((n, cell) => n + cell.bills, 0);
const cubeFor = (q: string, on: PublicConnection) =>
  sharedRead(["topic-cube", q, topicToday()], (client) =>
    keptTopic("topic-cube", q, client, async (c) => ({ ...(await topicCube(c, q, topicToday())), readAt: new Date().toISOString() }), (cube) => billsIn(cube) >= BROAD_TOPIC), { on });

/** The sources, none said to be newer than the kept answer drawn from them. */
export async function sourcesAsOf(sources: Promise<SourceRead[]>, answer: Promise<ReadResult<{ readAt?: string }> | null>): Promise<SourceRead[]> {
  const [reads, from] = await Promise.all([sources, answer.catch(() => null)]);
  const readAt = from?.kind === "ok" ? from.value.readAt : undefined;
  if (!readAt) return reads;
  return reads.map((r) => (r.asOf && new Date(r.asOf).getTime() > Date.parse(readAt) ? { ...r, asOf: readAt } : r));
}

export function readCube(q: string, on: PublicConnection): Promise<ReadResult<TopicCube>> {
  return timed(
    cubeFor(q, on),
  );
}

export function readHeadings(hq: string, on: PublicConnection): Promise<ReadResult<TopicHeadings>> {
  return timed(
    sharedRead(["topic-headings", hq], (client) => topicHeadings(client, hq), { on }),
  );
}

/** One part of "Who is behind these bills": null when its read failed. */
export type PeoplePart<T> = Promise<ReadResult<T> | null>;
export type PeopleReads = { sponsors: PeoplePart<TopicSponsors>; orgs: PeoplePart<TopicOrg[]>; testimony: PeoplePart<TopicTestimony[]> };

/**
 * Who is behind the topic's bills (K-1072): read once `counts` has settled, so a broad topic's
 * people never share the database with the counts the reader is waiting for (K-1077), in three
 * parts with a cache entry and a time limit each (K-1074), so a slow part leaves out only itself. A
 * failed part is null: this section must never take the counts down with it.
 */
export function readPeople(q: string, on: PublicConnection, counts: Promise<unknown>): PeopleReads {
  const turn = counts.then(() => undefined, () => undefined);
  // The three parts share one search for the bills (K-1078). A search that ran out of time ends all
  // three at once instead of being tried again by each.
  let ids: Promise<MatchedBills> | null = null;
  const matched = (client: ClientBase) =>
    (ids ??= matchedIds(client, q).catch((error: unknown) => {
      if (!isTimeout(error)) ids = null;
      throw error;
    }));
  // Reading a kept answer again: one search for all three, on a connection of its own.
  let later: Promise<MatchedBills> | null = null;
  const part = <K extends Exclude<TopicKind, "topic-cube">>(kind: K, read: (client: ClientBase, bills: MatchedBills) => Promise<KeptValues[K]>, whole: (value: KeptValues[K]) => boolean): PeoplePart<KeptValues[K]> => {
    let bills = 0;
    const from = async (client: ClientBase): Promise<KeptValues[K]> => {
      const found = client === mine ? await matched(client) : await (later ??= matchedIds(client, q));
      bills = found.ids.length;
      return read(client, found);
    };
    let mine: ClientBase | null = null;
    return timed(turn.then(() => sharedRead([kind, q], (client) => {
      mine = client;
      return keptTopic(kind, q, client, from, () => bills >= BROAD_TOPIC);
    }, { on }))).then(
      (r) => (r.kind === "timeout" || whole(r.value) ? r : null),
      (error: unknown) => {
        console.warn(`topic page: ${kind} was skipped`, error);
        return null;
      },
    );
  };
  return {
    // Named anew with the counts of laws (K-1080), so an entry kept before them is not drawn.
    sponsors: part("topic-people-parties", async (client, bills) => ({ ...(await topicSponsors(client, bills)), readAt: new Date().toISOString() }), (v) => Array.isArray(v?.parties)),
    orgs: part("topic-people-orgs", topicOrgs, Array.isArray),
    testimony: part("topic-people-testimony", topicTestimony, Array.isArray),
  };
}

export type SourceRead = { adapter: string | null; asOf: Date | string | null };

export async function readNationalSources(client: ClientBase): Promise<SourceRead[]> {
  const out: SourceRead[] = [];
  const latest = await latestReadNational(client);
  if (latest) out.push(latest);
  const codes = await client.query<{ adapter: string; asOf: Date | null }>(
    `select source as adapter, max(loaded_at) as "asOf"
       from core.statute_codes
      group by source
      order by source`,
  );
  for (const row of codes.rows) if (row.asOf) out.push(row);
  return out;
}

export async function readStateSources(
  client: ClientBase,
  abbr: string,
): Promise<{ reads: SourceRead[]; timeZone: string | null }> {
  const jur = await jurisdiction(client, abbr);
  if (!jur) return { reads: [], timeZone: null };
  const reads: SourceRead[] = [];
  const latest = await latestRead(client, jur.id);
  if (latest) reads.push(latest);
  const codes = await client.query<{ adapter: string; asOf: Date | null }>(
    `select source as adapter, loaded_at as "asOf"
       from core.statute_codes
      where jurisdiction_id = $1`,
    [jur.id],
  );
  for (const row of codes.rows) if (row.asOf) reads.push(row);
  return { reads, timeZone: jur.timezone };
}

export function readSources(q: string, on: PublicConnection): Promise<SourceRead[]> {
  return sharedRead(["topic-sources", q], (client) => readNationalSources(client), { on })
    .then((rows) => (Array.isArray(rows) ? rows : []))
    .catch(() => []);
}

/**
 * Each part's count comes from the entry of the page its link opens (K-1052). One word of a topic,
 * such as "insurance", can be on 25,000 bills, each on a table page of its own, so its count was the
 * slowest read of the page. It was made again for each set of filters and again when the part was
 * opened.
 */
export function readPartCounts(
  parts: readonly TopicPart[],
  filters: TopicFilters,
  on: PublicConnection,
): Promise<{ key: string; bills: number }[] | null> {
  return partCounts((q) => cubeFor(q, on), parts, filters).catch(() => null);
}

/**
 * The full-text windows' dates, one entry for every topic: days old is still exact (textWindows).
 * Kept outside the build too (K-1052): finding them takes about 3 s cold, and each deploy made the
 * next new topic wait for that.
 */
function readTextWindows(on: PublicConnection): Promise<(string | null)[]> {
  return sharedRead(
    ["text-windows"],
    (client) => kept(["text-windows"], { version: "1", maxAge: 7 * 86_400, read: () => textWindows(client) }),
    { on, ttl: 86_400, stale: 30 * 86_400 },
  ).catch(
    // No dates means no windows: the search reads the whole index, with the same result.
    () => WINDOWS.map(() => null),
  );
}

export function readFulltext(
  topic: Topic,
  on: PublicConnection,
): Promise<ReadResult<{ hits: TextHit[] }>> {
  return timed(
    readTextWindows(on).then((since) =>
      sharedRead(
        ["topic-fulltext", topic.bills],
        (client) => topicFulltext(client, { q: topic.bills, mainQuery: topic.bills, since }),
        { on },
      ),
    ),
  );
}

export type Proposals = { cube: TopicCube; held: HeldPeriod[]; newest: Proposal[] };

/** The bills on one question: their counts, the periods held, and one bill of each legislature (K-1205). A failed read is shown as one that ran late: the law above it stands without them. */
export function readProposals(q: string): Promise<ReadResult<Proposals>> {
  const on = publicConnection();
  const read = timed(Promise.all([
    cubeFor(q, on),
    sharedRead(["bill-periods"], heldPeriods, { on }),
    sharedRead(["topic-newest", q, topicToday()], (client) => newestBills(client, q), { on }),
  ]).then(([cube, held, newest]) => ({ cube, held, newest }))).catch((error: unknown) => {
    console.error("topics: the bills on a question were not read", error);
    return { kind: "timeout" as const };
  });
  settleRest(on, [read]);
  return read;
}
