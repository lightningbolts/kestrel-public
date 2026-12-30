// Results kept for as long as the data they were read from stands (K-1052, decision 0920).
//
// Supabase bills every byte the database sends. The data cache (lib/cache.ts) forgets an entry
// after minutes, and every deploy starts it empty, because OpenNext puts the build's id in each
// key. A crawler that returns to a law section next week therefore read its whole text again.
//
// An entry here lives outside any build, in R2 or in Cloudflare's own cache (HOMES says which, by
// what its writes would cost: K-1092, decision 0946), and says which version of the data it
// holds: when its code was last loaded, when its panel was last counted, or a one-row stamp of a
// roll call. A reader who names the same version is served the entry; any other version reads the
// data again and writes over it, so old versions never pile up. Only public data may be kept:
// a key names its inputs, never a user, a workspace, or a cookie (decision 0031).
import { createHash } from "node:crypto";
import { getCloudflareContext } from "@opennextjs/cloudflare";
import { decode, encode, sharedKey } from "@/lib/cache";
import type { StoredPanels, ShapeRow } from "@/lib/data/dashboards";
import type { Edges, LawBase, LawTree, Linked, RootBills } from "@/lib/data/lawPages";
import type { TopicCube } from "@/lib/data/topicCompare";
import type { TopicOrg, TopicSponsors, TopicTestimony } from "@/lib/data/topicPeople";
import type { SitemapEntry } from "@/lib/data/sitemap";
import type { Plan, Roster, VoteCore } from "@/lib/data/votePage";
import { runInBackground } from "@/lib/waitUntil";

/** Every kind of entry, and what one holds. A read that is not named here cannot be kept. */
export type KeptValues = {
  "law-base": LawBase | null;
  "law-tree": LawTree;
  "law-edges": Edges;
  "law-linked": Linked;
  "law-root-bills": RootBills;
  "vote-core": VoteCore;
  "chamber-roster": Roster;
  "chamber-tiles": Plan[];
  panels: StoredPanels;
  "district-rows": ShapeRow[];
  "text-windows": (string | null)[];
  "topic-cube": TopicCube;
  "topic-people-parties": TopicSponsors;
  "topic-people-orgs": TopicOrg[];
  "topic-people-testimony": TopicTestimony[];
  "sitemap-files": string[];
  "sitemap-file": SitemapEntry[] | null;
};
export type Kind = keyof KeptValues;

/**
 * Each kind's shape number, part of its place in the bucket. Entries outlive a release, so new code
 * would be handed what old code kept. Raise a kind's number in the change that alters what its entry
 * holds: a field added, removed or renamed, or the same field read or counted another way. The new
 * release then starts that kind empty, and the old release, still running during a deploy, keeps to
 * its own. test/k1052-kept-shapes.test.ts fails when a type above changes and its number does not;
 * a changed meaning under the same type is for the author to see.
 */
export const SHAPES: { readonly [K in Kind]: number } = {
  "law-base": 1,
  "law-tree": 1,
  "law-edges": 1,
  "law-linked": 1,
  "law-root-bills": 1,
  "vote-core": 1,
  "chamber-roster": 1,
  "chamber-tiles": 1,
  panels: 1,
  "district-rows": 1,
  "text-windows": 1,
  "topic-cube": 1,
  "topic-people-parties": 1,
  "topic-people-orgs": 1,
  "topic-people-testimony": 1,
  "sitemap-files": 1,
  "sitemap-file": 1,
};

/**
 * Where each kind lives. R2 has one copy for every data center and drops nothing, but charges for each
 * write: use it for a kind with few entries, or whose read is heavy. Cloudflare's own cache charges for
 * nothing, but each data center has its own and may drop an entry early. The law pages are there: a
 * code has many sections, crawlers open most of them once, and one write to R2 costs what about fifteen
 * readings of a section from Supabase do (K-1092, decision 0946).
 */
export const HOMES: { readonly [K in Kind]: "r2" | "edge" } = {
  "law-base": "edge",
  "law-tree": "edge",
  "law-edges": "edge",
  "law-linked": "edge",
  "law-root-bills": "edge",
  "vote-core": "r2",
  "chamber-roster": "r2",
  "chamber-tiles": "r2",
  panels: "r2",
  "district-rows": "r2",
  "text-windows": "r2",
  // Only topics on thousands of bills are kept, at most a few times a day each (K-1093, decision 0947).
  "topic-cube": "r2",
  "topic-people-parties": "r2",
  "topic-people-orgs": "r2",
  "topic-people-testimony": "r2",
  // At most one write a day for each file, fewer than a hundred files (K-1141, decision 0954).
  "sitemap-files": "r2",
  "sitemap-file": "r2",
};

type Store = {
  get(key: string): Promise<{ text(): Promise<string> } | null>;
  put(key: string, value: string): Promise<unknown>;
};

/** What one object holds: the version it answers, when it was read and last checked, and the value. */
type Entry<T> = { v: string; at: number; seen: number; value: T };

const DAY = 24 * 60 * 60;
/** The oldest entry served, in seconds, however well its version matches. */
export const KEPT_MAX_AGE = 30 * DAY;

/** Seconds before a data center starts another reading of one entry ahead of its age. */
const AGAIN_WAIT = 600;

/** The bucket, or null outside a Worker request (tests, `next dev`, `next start`). */
function bucket(): Store | null {
  try {
    const env = getCloudflareContext().env as unknown as Record<string, unknown> | undefined;
    return (env?.NEXT_INC_CACHE_R2_BUCKET as Store | undefined) ?? null;
  } catch {
    return null;
  }
}

/** Cloudflare's own cache, as a store. The address is only a name: nothing is fetched from it. */
const edge: Store = {
  get: async (key) => (await (await caches.open("kestrel-kept")).match(`http://kept.local/${key}`)) ?? null,
  put: async (key, value) =>
    (await caches.open("kestrel-kept")).put(
      `http://kept.local/${key}`,
      new Response(value, { headers: { "cache-control": `max-age=${KEPT_MAX_AGE}` } }),
    ),
};

/** The store a kind lives in, or null where nothing can be kept. */
function storeOf(kind: Kind): Store | null {
  const r2 = bucket();
  return r2 && HOMES[kind] === "edge" ? edge : r2;
}

/**
 * When an entry last passed its recheck. Held in Cloudflare's own cache, which charges nothing: it
 * was written into the entry, so R2 billed a whole new object for each check (K-1086, decision
 * 0944). A data center that has not heard of a check makes one of its own, one short statement.
 */
const checks = {
  address: (key: string, at: number) => `http://kept.local/${key}/${at}`,
  async last(key: string, at: number): Promise<number> {
    try {
      const hit = await (await caches.open("kestrel-kept-checks")).match(checks.address(key, at));
      return hit ? Number(await hit.text()) || 0 : 0;
    } catch {
      return 0;
    }
  },
  async passed(key: string, at: number, when: number, seconds: number): Promise<void> {
    const note = new Response(String(when), { headers: { "cache-control": `max-age=${seconds}` } });
    await (await caches.open("kestrel-kept-checks")).put(checks.address(key, at), note);
  },
};

/** Whether anything can be kept here. */
export const canKeep = (): boolean => bucket() !== null;

export type Key<K extends Kind = Kind> = readonly [kind: K, ...inputs: (string | number | null)[]];

/** `kept/<kind>-<shape>/<hash>`: no build id, and a prefix that lets one kind be deleted by hand. */
export function keptKey(key: Key): string {
  return `kept/${key[0]}-${SHAPES[key[0]]}/${createHash("sha256").update(sharedKey(key)).digest("hex")}`;
}

/** An entry being looked up, so a page can ask for several at once: see `lookUp`. */
export type Found<K extends Kind = Kind> = { key: Key<K>; entry: Promise<Entry<unknown> | null> };

/** Start one lookup. It never fails: an unreadable object is a miss. */
export function lookUp<K extends Kind>(key: Key<K>): Found<K> {
  const store = storeOf(key[0]);
  const entry = store
    ? store
        .get(keptKey(key))
        .then(async (object) => (object ? decode<Entry<unknown>>(await object.text()) : null))
        .catch((error: unknown) => {
          console.warn(`kept: ${key[0]} lookup failed`, error);
          return null;
        })
    : Promise.resolve(null);
  return { key, entry };
}

export type KeptOptions<T> = {
  /** The version of the data the reader wants. One that costs a statement is a function: it is asked
   * for beside the lookup, before the read, and only where something can be kept. */
  version: string | Promise<string> | (() => Promise<string>);
  read: () => Promise<T>;
  /** Seconds after which the entry is read again whatever its version. */
  maxAge?: number;
  /**
   * For a value the version does not fully cover: `was` gives the stamp the value was read with, and
   * every `after` seconds `is` asks the database for it now. There is no "no stamp": an empty answer
   * can go stale like any other.
   */
  recheck?: { after: number; was: (value: T) => string; is: (value: T) => Promise<string> };
  /**
   * An entry older than `after` seconds is served, and read again once the answer has gone out
   * (K-1093). `read` opens its own connection: the page's may be closed by then. One data center
   * starts it at most once in ten minutes.
   */
  again?: { after: number; read: () => Promise<T> };
  /** False for an answer to show without keeping it, such as one with a part that timed out. */
  keep?: (value: NonNullable<T>) => boolean;
  /** Serve the last entry, whatever its version, when the read fails (decision 0287). */
  staleOnError?: boolean;
  now?: () => number;
};

/** The kept value for this version, or `read`'s, which is then kept. A miss (null) never is. */
export async function kept<K extends Kind>(where: Key<K> | Found<K>, options: KeptOptions<KeptValues[K]>): Promise<KeptValues[K]> {
  type T = KeptValues[K];
  const { read, maxAge = KEPT_MAX_AGE, recheck, again, staleOnError = false, now = Date.now } = options;
  const store = storeOf("entry" in where ? where.key[0] : where[0]);
  if (!store) return read();
  const found = "entry" in where ? where : lookUp(where);
  const asked = Promise.resolve(typeof options.version === "function" ? options.version() : options.version);
  asked.catch(() => undefined); // reported where it is awaited, below
  const entry = (await found.entry) as Entry<T> | null;
  // Written after the answer has gone out. R2 takes about one write a second to a key and refuses
  // the rest; a refused write costs the next reader one read (K-930).
  const put = (next: Entry<T>) => {
    const text = encode(next);
    return runInBackground(() => store.put(keptKey(found.key), text));
  };
  try {
    const version = entry ? await asked : null;
    if (entry && entry.v === version && now() - entry.at < maxAge * 1000) {
      if (again && now() - entry.at > again.after * 1000) {
        const name = `${keptKey(found.key)}/again`;
        const due = now();
        if (due - (await checks.last(name, entry.at)) > AGAIN_WAIT * 1000) {
          await runInBackground(async () => {
            await checks.passed(name, entry.at, due, AGAIN_WAIT);
            const value = await again.read();
            if (value !== null && value !== undefined && (options.keep?.(value) ?? true)) await store.put(keptKey(found.key), encode({ v: version, at: due, seen: due, value }));
          });
        }
      }
      if (!recheck) return entry.value;
      const wait = recheck.after * 1000;
      if (now() - entry.seen < wait) return entry.value;
      const name = keptKey(found.key);
      if (now() - (await checks.last(name, entry.at)) < wait) return entry.value;
      const asking = now();
      if ((await recheck.is(entry.value)) === recheck.was(entry.value)) {
        await runInBackground(() => checks.passed(name, entry.at, asking, recheck.after));
        return entry.value;
      }
    }
    // Stamped before the read, so an entry never claims to be newer than its data.
    const at = now();
    // With no entry the read does not wait for the version. The version's statement was sent first,
    // so what is read is that version or a newer one, and a newer one is read again next time.
    const [v, value] = await Promise.all([asked, read()]);
    if (value === null || value === undefined) return value;
    if (options.keep?.(value) ?? true) await put({ v, at, seen: at, value });
    // The caller gets what a later reader will: the value as it comes back from the store.
    return decode<T>(encode(value));
  } catch (error) {
    if (!staleOnError || !entry) throw error;
    console.warn(`kept: ${found.key[0]} read failed; serving the entry read ${new Date(entry.at).toISOString()}`, error);
    return entry.value;
  }
}
