// The Next.js data cache, in Cloudflare's own cache instead of R2 (K-1086, decision 0944).
//
// R2 charges for every write, and most entries were written once and never read again: crawlers open
// pages nobody returns to within minutes. The Cache API costs nothing. Each data center has its own,
// but the Worker is placed beside the database (wrangler.jsonc, "placement"), so few are in use.
//
// Only OpenNext's config uses this file, and its bundler does not know the "@/" paths, so it imports
// nothing from the app. A purge still works everywhere at once: the tag cache in D1 holds the purge
// times, and Next.js compares them with `lastModified`.
import { createHash } from "node:crypto";

/** The longest any entry is of use: STALE_TAGGED in lib/cache.ts, which a test holds to this. */
export const PAGE_CACHE_SECONDS = 24 * 60 * 60;

type Kind = "cache" | "fetch" | "composable";

const open = () => caches.open("kestrel-page-cache");

/** The build is part of the address, as it was in R2: new code never reads what old code stored. */
function address(key: string, kind: Kind = "cache"): string {
  const build = process.env.OPEN_NEXT_BUILD_ID ?? "no-build-id";
  return `http://cache.local/${encodeURIComponent(build)}/${createHash("sha256").update(key).digest("hex")}.${kind}`;
}

/** A cache that fails is a miss: the page reads the database, as it does for a new entry. */
async function quietly<T>(what: string, work: () => Promise<T>): Promise<T | null> {
  try {
    return await work();
  } catch (error) {
    console.warn(`page cache: ${what} failed`, error);
    return null;
  }
}

const pageCache = {
  name: "kestrel-page-cache",
  // OpenNext types what `get` returns by the kind asked for, which only its caller knows.
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  async get(key: string, kind?: Kind): Promise<any> {
    return quietly("get", async () => {
      const hit = await (await open()).match(address(key, kind));
      return hit ? await hit.json() : null;
    });
  },
  async set(key: string, value: unknown, kind?: Kind): Promise<void> {
    await quietly("set", async () => {
      const body = JSON.stringify({ value, lastModified: Date.now() });
      await (await open()).put(address(key, kind), new Response(body, { headers: { "cache-control": `max-age=${PAGE_CACHE_SECONDS}` } }));
    });
  },
  async delete(key: string): Promise<void> {
    await quietly("delete", async () => (await open()).delete(address(key)));
  },
};

export default pageCache;
