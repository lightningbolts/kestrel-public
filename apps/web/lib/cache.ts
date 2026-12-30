// Shared reads of public data (decisions 0035 and 0062). A result here is the same for every reader,
// so it is kept in the Next.js data cache, which lib/pageCache.ts holds on Workers. It is fresh for
// SHARED_TTL seconds; after that it is still served, while Next.js reads it again in the
// background, until it is older than its stale limit. Never pass a reader that depends on a user,
// a workspace, or a cookie: those go through asUser and must not be cached (decision 0031).
import { unstable_cache } from "next/cache";
import type { Client, ClientBase } from "pg";
import { asUser, endClient, openClient } from "@/lib/db";
import { withPublic } from "@/lib/data/public";
import { requestContext } from "@/lib/requestCache";
import { together } from "@/lib/together";

/** How long a shared read is fresh. An older entry is refreshed in the background. */
export const SHARED_TTL = 300;

/**
 * The oldest entry served while it refreshes (decision 0062). A tagged read (a bill, a vote, a
 * person) is purged when an event changes its record (decision 0036), so it may wait longer than
 * an untagged one (a list, the home page, the hearings week). An older entry is read directly.
 */
export const STALE_TAGGED = 24 * 60 * 60;
export const STALE_UNTAGGED = 60 * 60;

const DATE = "\u0000date";

/** JSON with Dates kept as Dates. Anything JSON would change silently is an error instead. */
export function encode(value: unknown): string {
  return JSON.stringify(value, function (this: Record<string, unknown>, key: string, v: unknown) {
    const raw = this[key];
    if (raw instanceof Date) return { [DATE]: Number.isNaN(raw.getTime()) ? null : raw.toISOString() };
    if (raw instanceof Map || raw instanceof Set || typeof raw === "bigint" || typeof raw === "function") {
      throw new TypeError(`A shared read returned a value JSON cannot keep (${key || "root"}).`);
    }
    return v;
  });
}

export function decode<T>(text: string): T {
  // A reviver runs once for every value, about 6.5 times the cost of a plain parse on a 125 KB entry
  // (3.2 ms against 0.5 ms, K-930). Only text that carries the Date marker needs it; encode writes
  // the marker's key as the six characters \u0000date.
  if (!text.includes("\\u0000date")) return JSON.parse(text) as T;
  return JSON.parse(text, (_key, v: unknown) => {
    if (v && typeof v === "object" && !Array.isArray(v) && DATE in v && Object.keys(v).length === 1) {
      const iso = (v as Record<string, string | null>)[DATE];
      return new Date(iso ?? Number.NaN);
    }
    return v;
  }) as T;
}

type KeyPart = string | number | boolean | null | undefined;

// Tags a cache purge can name (decision 0036). The dispatcher reports new events, and
// app/api/cache/purge turns each event's bill into these tags.
export const billTag = (billId: string) => `bill:${billId}`;
export const voteTag = (voteId: string) => `vote:${voteId}`;
export const personTag = (personId: string) => `person:${personId}`;
export const committeeTag = (committeeId: string) => `committee:${committeeId}`;
export const dashboardTag = (scope: string) => `dashboard:${scope}`;

type Stamped = { at: number; value: unknown };

/**
 * What this isolate just got from the data cache, kept briefly (K-930, decision 0831). A stale
 * entry makes every request that meets it ask Next.js to refresh it, and each refresh writes the
 * same R2 key; R2 refuses more than about one write a second to a key (code 10058). A burst of
 * requests on a hot key (the /law hub, a statute page) reached R2 that way. Only on a Worker
 * request, only public text already in the data cache, and never a miss. Ten seconds is far
 * inside the regional cache's minute and the five-minute TTL, so a purge is no later than it was.
 *
 * One request at a time owns a key's lookup, by a short lease taken before anything is awaited.
 * Others never share the owner's promise (a Worker cancels a request's I/O with the request, and
 * would cancel the others' with it). While the lease is held they use the text remembered for the
 * key, up to LEASE_MS past its ten seconds; with none, each polls this memory on its own timer for
 * at most WAIT_MS and then reads for itself. A cancelled owner never settles, and costs only its
 * lease, which runs out by itself.
 *
 * No private data gets in here. The memory is module-private, and `recently` has one caller,
 * sharedRead, whose only reader is given a public, read-only, no-user connection (withPublic) and
 * whose key names its inputs, never a user or a cookie (decision 0031). Per-user reads use asUser
 * and never reach sharedRead. test/k930-shared-writes.test.ts checks the connection has no user.
 */
const RECENT_MS = 10_000;
export const RECENT_MAX_ENTRIES = 40;
const RECENT_MAX_BYTES = 4_000_000;
const RECENT_ENTRY_BYTES = 1_000_000;
const LEASE_MS = 3_000;
const WAIT_STEP_MS = 20;
const WAIT_STEPS = 15; // 300 ms
const LEASES_MAX = 200;
const recent = new Map<string, { text: string; until: number; at: number }>();
const leases = new Map<string, { until: number }>();
let recentBytes = 0;

const leased = (key: string, at: number) => (leases.get(key)?.until ?? 0) > at;

/** Wait on this request's own timer for the owner's text; null when it ends without one. */
async function waitForOwner(key: string, now: () => number): Promise<string | null> {
  for (let step = 0; step < WAIT_STEPS; step++) {
    await new Promise((resolve) => setTimeout(resolve, WAIT_STEP_MS));
    const hit = recent.get(key);
    if (hit && hit.until > now()) return hit.text;
    if (!leased(key, now())) return null;
  }
  return null;
}

/** When the text was read: the `at` its entry carries (encode writes it first), else `fallback`. */
function readAt(text: string, fallback: number): number {
  const at = /^\{"at":(\d+)[,}]/.exec(text);
  return at ? Number(at[1]) : fallback;
}

/**
 * Keep `text` for ten seconds, unless the memory already holds an entry read later, even one
 * whose ten seconds are over: older text must not start a fresh ten. An owner
 * whose lease ran out, or a waiter that read for itself, can finish after a newer read did; its
 * older text must not replace the newer one. `startedAt` stands in for entries with no stamp.
 */
function remember(key: string, text: string, now: () => number, startedAt: number) {
  const at = readAt(text, startedAt);
  const old = recent.get(key);
  if (old && old.at > at) return;
  if (old) {
    recentBytes -= old.text.length;
    recent.delete(key);
  }
  if (text.length <= RECENT_ENTRY_BYTES) {
    recent.set(key, { text, until: now() + RECENT_MS, at });
    recentBytes += text.length;
  }
  while (recent.size > RECENT_MAX_ENTRIES || recentBytes > RECENT_MAX_BYTES) {
    const [oldest, entry] = recent.entries().next().value!;
    recent.delete(oldest);
    recentBytes -= entry.text.length;
  }
}

async function recently(key: string, now: () => number, read: () => Promise<string>): Promise<string> {
  if (requestContext() === null) return read();
  const at = now();
  const hit = recent.get(key);
  if (hit && hit.until > at) return hit.text;
  if (leased(key, at)) {
    // Someone is already asking the data cache for this key.
    if (hit && hit.until + LEASE_MS > at) return hit.text;
    const text = await waitForOwner(key, now);
    if (text !== null) return text;
    const startedAt = now();
    const own = await read();
    remember(key, own, now, startedAt);
    return own;
  }
  // Take the lease before awaiting anything, so a burst has exactly one owner.
  if (leases.size >= LEASES_MAX) for (const [k, l] of leases) if (l.until <= at) leases.delete(k);
  const lease = { until: at + LEASE_MS };
  leases.set(key, lease);
  try {
    const text = await read();
    remember(key, text, now, at);
    return text;
  } finally {
    if (leases.get(key) === lease) leases.delete(key);
  }
}


/** Thrown inside the cache for a miss, or a value `keep` refuses, so the cache stores nothing;
 * sharedRead returns the value. */
class MissRead extends Error {
  constructor(readonly value: unknown) {
    super("shared read missed");
  }
}

/** The cache key for one shared read. Next.js joins key parts with commas, so the parts are
 * JSON-encoded into one string first: ["a,b", "c"] and ["a", "b,c"] must never share an entry. */
export function sharedKey(key: readonly KeyPart[]): string {
  // KESTREL_CACHE_SCOPE is set only by the browser tests (test/k433-next.ts): their servers share one
  // cache folder but read different databases, so each keeps its own entries.
  const scope = process.env.KESTREL_CACHE_SCOPE;
  return JSON.stringify(["shared", ...(scope ? [`scope:${scope}`] : []), ...key.map((k) => String(k ?? ""))]);
}

/**
 * One public connection that several shared reads of a page use one after another (K-930, decisions
 * 0831 and 0833: the web pool holds 30). It opens on the first read that misses its cache entry, so
 * a page whose entries all hit opens none, and it never waits on another connection while holding
 * this one. After `close()` (the page is done) a read still waiting its turn, such as a background
 * refresh of a stale entry, takes a connection of its own; the one in use ends when its read ends.
 */
export type PublicConnection = {
  use<T>(read: (client: ClientBase) => Promise<T>): Promise<T>;
  close(): Promise<void>;
};

/**
 * Await a group of reads that share one connection, then end it. A failed read is reported only
 * once its siblings have settled: ending the connection under them would send each still waiting
 * for its turn to a connection of its own, just when something is already wrong.
 */
export async function onOneConnection<const T extends readonly unknown[]>(on: PublicConnection, reads: T) {
  const settled = together(reads);
  await settled.catch(() => undefined);
  await on.close();
  return settled;
}

/** End a client without waiting on a dead socket: a broken connection may never answer `end`. */
async function closeQuietly(client: Client): Promise<void> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  await Promise.race([
    endClient(client).catch(() => undefined),
    new Promise<void>((resolve) => (timer = setTimeout(resolve, 1_000))),
  ]);
  clearTimeout(timer);
}

/** withPublic, on a connection that sends queries issued together in one round trip (decision 0824). */
const pipelined = <T>(read: (client: ClientBase) => Promise<T>, snapshot = false): Promise<T> =>
  asUser(null, (_db, client) => read(client), { readOnly: true, pipeline: true, snapshot });

/** `pipeline`: queries a read issues together share round trips (decision 0824). `snapshot`: all the
 * statements of one read see one moment of the database (K-1052). */
export function publicConnection({
  pipeline = false,
  snapshot = false,
}: { pipeline?: boolean; snapshot?: boolean } = {}): PublicConnection {
  let client: Client | null = null;
  let closed = false;
  let busy = false;
  let turn: Promise<unknown> = Promise.resolve();
  const release = async () => {
    const held = client;
    if (!closed || busy || !held) return;
    client = null;
    await closeQuietly(held);
  };
  return {
    use<T>(read: (client: ClientBase) => Promise<T>): Promise<T> {
      const run = turn.then(async () => {
        if (closed) return pipeline ? pipelined(read, snapshot) : withPublic(read);
        busy = true;
        try {
          client ??= await openClient(pipeline);
          return await asUser(null, (_db, c) => read(c), { readOnly: true, client, snapshot });
        } catch (error) {
          // A failed read leaves this client in doubt: the connection may have broken, or the
          // rollback after a SQL error may not have run. Drop it, so the next read opens a new
          // one instead of failing on a dead socket. A plain SQL error replaces it too: one more
          // connection on a rare failure, in return for never reusing a client in an unknown state.
          const broken = client;
          client = null;
          if (broken) await closeQuietly(broken);
          throw error;
        } finally {
          busy = false;
          await release();
        }
      });
      turn = run.catch(() => undefined);
      return run;
    },
    close() {
      closed = true;
      return release();
    },
  };
}

/** What this request already holds, by cache key: see shareInRequest. */
const held = new WeakMap<object, Map<string, unknown>>();

/**
 * Hand this request the results of shared reads it already has, so each later sharedRead of one of
 * these keys returns it with no lookup (K-935, decision 0836). For a page that keeps its reads
 * together in one entry. A key names every input of its read, so the value is the one the read
 * would give. Held for this Worker request only; outside one it does nothing.
 */
export function shareInRequest(entries: readonly (readonly [key: readonly KeyPart[], value: unknown])[]): void {
  const ctx = requestContext();
  if (!ctx) return;
  const mine = held.get(ctx) ?? new Map<string, unknown>();
  held.set(ctx, mine);
  for (const [key, value] of entries) mine.set(sharedKey(key), value);
}

/**
 * Run `read` on a public connection, or return its cached result for the same `key`. The key names
 * the reader and every input it uses, such as `["vote", id]`. `tags` name the records it shows, so
 * a purge for one of them drops this entry before its time is up.
 *
 * Stale while revalidate (decision 0062): an entry younger than `ttl` is fresh. An older one is
 * served as it is while Next.js reads it again in the background (unstable_cache hands that read
 * to the Worker's waitUntil), so the next reader gets the new value. Each entry carries the time it
 * was read, and one older than `stale` seconds is read again directly: no reader sees data older
 * than `stale` while the database answers. When that direct read fails, the older entry is served
 * instead of an error (decision 0287).
 *
 * A miss (null or undefined, a 404) is never stored (K-413, decision 0471): each junk address would
 * otherwise make an entry of its own, and a record published after its address was first opened
 * shows at once. The read throws a MissRead inside the cache, which stores nothing, and the miss
 * is returned here. Pages check every address value first, so a miss is a rare, honest one.
 *
 * `keep` says whether an answer may be stored. One that will be out of date within minutes, such as
 * "no totals yet" during a place's first load, is shown but not kept (K-1005).
 *
 * `on` is a page's shared connection (publicConnection): a miss reads on it, in turn with the
 * page's other misses, instead of opening a connection of its own.
 */
export async function sharedRead<T>(
  key: readonly KeyPart[],
  read: (client: ClientBase) => Promise<T>,
  {
    tags = [],
    ttl = SHARED_TTL,
    stale = tags.length > 0 ? STALE_TAGGED : STALE_UNTAGGED,
    now = Date.now,
    on,
    pipeline = false,
    snapshot = false,
    keep = () => true,
  }: {
    tags?: readonly string[];
    ttl?: number;
    stale?: number;
    now?: () => number;
    on?: PublicConnection;
    /** With no `on`: the read issues queries together, so its own connection sends them so. */
    pipeline?: boolean;
    /** With `pipeline`: all its statements read one moment of the database (K-978). */
    snapshot?: boolean;
    /** False for an answer to show without storing it. */
    keep?: (value: NonNullable<T>) => boolean;
  } = {},
): Promise<T> {
  const cacheKey = sharedKey(key);
  const ctx = requestContext();
  const mine = ctx ? held.get(ctx) : undefined;
  if (mine?.has(cacheKey)) return mine.get(cacheKey) as T;
  const fill = async () => {
    const value = await (on ? on.use(read) : pipeline ? pipelined(read, snapshot) : withPublic(read));
    if (value === null || value === undefined || !keep(value)) throw new MissRead(value);
    return encode({ at: now(), value } satisfies Stamped);
  };
  // The direct read outside the cache: the same encoding, so tests check every value survives it.
  const direct = async (): Promise<T> => {
    try {
      return decode<Stamped>(await fill()).value as T;
    } catch (error) {
      if (error instanceof MissRead) return error.value as T;
      throw error;
    }
  };
  const cached = unstable_cache(fill, [cacheKey], {
    revalidate: ttl,
    tags: ["shared", ...tags],
  });
  let text: string;
  try {
    text = await recently(cacheKey, now, cached);
  } catch (error) {
    if (error instanceof MissRead) return error.value as T;
    // Outside a Next.js request (tests, scripts) there is no data cache: read directly.
    if (error instanceof Error && error.message.startsWith("Invariant: incrementalCache missing")) return direct();
    throw error;
  }
  const entry = decode<Partial<Stamped>>(text);
  const age = typeof entry.at === "number" ? now() - entry.at : Number.POSITIVE_INFINITY;
  // A miss stored before K-413 is read again at once.
  const missed = entry.value === null || entry.value === undefined;
  if (missed || age > Math.max(stale, ttl) * 1000) {
    // Too old to serve while it refreshes, an old stored miss, or written before entries were stamped.
    try {
      return await direct();
    } catch (error) {
      // The database could not answer (decision 0287). A stored result is shown, with the as-of
      // time it carries, instead of an error page. A miss or an unstamped entry has nothing to
      // show, so the error stands.
      if (missed || typeof entry.at !== "number") throw error;
      console.warn(`shared read ${sharedKey(key)} failed; serving the entry read ${new Date(entry.at).toISOString()}`);
      return entry.value as T;
    }
  }
  return entry.value as T;
}
