// Daily MCP call counts in Workers KV (decision 0157, point 7 and answer 3): one per user for the
// daily cap, and totals per tier, per tool, and for free calls served from cache, for the health
// page and the global free switch.
//
// KV has no atomic increment and takes about one write a second per key, so the counts are close,
// not exact: two calls at the same moment can both read 41 and write 42. A busy total is split
// over SHARDS keys, so no one key is written more than a few times a second, and the free total
// is summed at most once a minute per isolate. The caps are guards against bulk copying, and a few
// calls over a cap do no harm.
import { KV_BULK_GET_MAX, type KV } from "./kv";
import { ALL_TOOLS, FREE_DAILY_TOTAL, type Tier, type ToolName } from "./tiers";

const SHARDS = 8;
/**
 * A tool's total takes a share of its tier's calls, so it needs fewer shards; at 2 the health page's
 * totals (4 tiers x 8 + every tool x 2 + free_cached x 8) still fit one bulk KV read (K-325, K-730).
 */
const TOOL_SHARDS = 2;
const shardsOf = (name: string) => (name.startsWith("tool:") ? TOOL_SHARDS : SHARDS);
/** Counts are kept two days past their day, long enough for the health page's "today". */
const KEEP_SECONDS = 3 * 24 * 60 * 60;

/** The UTC day a call counts against, as YYYY-MM-DD. */
export function dayOf(at: number): string {
  return new Date(at).toISOString().slice(0, 10);
}

function toNumber(v: unknown): number {
  const n = Number(v ?? 0);
  return Number.isFinite(n) ? n : 0;
}

async function readNumber(kv: KV, key: string): Promise<number> {
  return toNumber(await kv.get(key));
}

async function bump(kv: KV, key: string, by = 1): Promise<number> {
  const n = (await readNumber(kv, key)) + by;
  await kv.put(key, String(n), { expirationTtl: KEEP_SECONDS });
  return n;
}

const userKey = (day: string, userId: string) => `mcp:user:${day}:${userId}`;
const totalPrefix = (day: string, name: string) => `mcp:total:${day}:${name}:`;

async function bumpTotal(kv: KV, day: string, name: string): Promise<void> {
  await bump(kv, `${totalPrefix(day, name)}${Math.floor(Math.random() * shardsOf(name))}`);
}

const shardKeys = (day: string, name: string) =>
  Array.from({ length: shardsOf(name) }, (_, shard) => `${totalPrefix(day, name)}${shard}`);

/**
 * Sum several totals' shards with bulk KV reads: one `get` per KV_BULK_GET_MAX keys, all at once,
 * instead of one read per shard in turn (K-325).
 */
async function readTotals(kv: KV, day: string, names: readonly string[]): Promise<Map<string, number>> {
  const keys = names.flatMap((name) => shardKeys(day, name));
  const chunks: string[][] = [];
  for (let i = 0; i < keys.length; i += KV_BULK_GET_MAX) chunks.push(keys.slice(i, i + KV_BULK_GET_MAX));
  const values = new Map<string, unknown>();
  for (const got of await Promise.all(chunks.map((c) => kv.get(c)))) for (const [k, v] of got) values.set(k, v);
  return new Map(names.map((name) => [name, shardKeys(day, name).reduce((sum, k) => sum + toNumber(values.get(k)), 0)]));
}

async function readTotal(kv: KV, day: string, name: string): Promise<number> {
  return (await readTotals(kv, day, [name])).get(name) ?? 0;
}

export type Usage = {
  /** This user's calls today, before this one. */
  userCalls(userId: string): Promise<number>;
  /** Free calls by everyone today, read at most once a minute per isolate. */
  freeTotal(): Promise<number>;
  /**
   * Count one call. `cached` is whether a free call was served from the shared cache. `tool` is null
   * for a prompt, which counts toward the same daily caps and tier totals but has no tool total.
   */
  record(call: { userId: string; tier: Tier; tool: ToolName | null; cached: boolean | null }): Promise<void>;
  /** Today's totals, for the health page. */
  today(): Promise<UsageReport>;
};

export type UsageReport = {
  day: string;
  byTier: Record<Tier, number>;
  byTool: Record<ToolName, number>;
  freeCalls: number;
  freeFromCache: number;
};

export function kvUsage(kv: KV, now: () => number = Date.now): Usage {
  let freeSeen: { at: number; day: string; n: number } | null = null;
  return {
    async userCalls(userId) {
      return readNumber(kv, userKey(dayOf(now()), userId));
    },
    async freeTotal() {
      const day = dayOf(now());
      if (freeSeen && freeSeen.day === day && now() - freeSeen.at < 60_000) return freeSeen.n;
      const n = await readTotal(kv, day, "tier:public");
      freeSeen = { at: now(), day, n };
      return n;
    },
    async record({ userId, tier, tool, cached }) {
      const day = dayOf(now());
      await bump(kv, userKey(day, userId));
      await bumpTotal(kv, day, `tier:${tier}`);
      if (tool) await bumpTotal(kv, day, `tool:${tool}`);
      if (tier === "public" && cached) await bumpTotal(kv, day, "free_cached");
      if (tier === "public" && freeSeen?.day === day) freeSeen.n += 1;
    },
    async today() {
      const day = dayOf(now());
      const tiers: Tier[] = ["public", "advocate", "team", "firm"];
      const totals = await readTotals(kv, day, [
        ...tiers.map((t) => `tier:${t}`),
        ...ALL_TOOLS.map((t) => `tool:${t}`),
        "free_cached",
      ]);
      const byTier = Object.fromEntries(tiers.map((t) => [t, totals.get(`tier:${t}`) ?? 0])) as Record<Tier, number>;
      const byTool = Object.fromEntries(ALL_TOOLS.map((t) => [t, totals.get(`tool:${t}`) ?? 0])) as Record<ToolName, number>;
      return { day, byTier, byTool, freeCalls: byTier.public, freeFromCache: totals.get("free_cached") ?? 0 };
    },
  };
}

/** True when free calls should be turned away: the day's free total is spent, or the database is busy. */
export async function freeSwitchTripped(usage: Usage, dbBusy: () => Promise<boolean>): Promise<boolean> {
  if ((await usage.freeTotal()) >= FREE_DAILY_TOTAL) return true;
  return dbBusy();
}

/** A round trip to the database slower than this counts as busy. */
export const BUSY_MS = 750;
const BUSY_KEY = "mcp:db-busy";

/**
 * The database health check for free calls (decision 0157, point 3): time one trivial query, at most
 * once a minute (the answer is kept in KV), and call the database busy when it is slow or fails.
 */
export function dbHealth(kv: KV, probe: () => Promise<void>, now: () => number = Date.now): () => Promise<boolean> {
  return async () => {
    const seen = await kv.get(BUSY_KEY);
    if (seen === "1") return true;
    if (seen === "0") return false;
    const start = now();
    let busy: boolean;
    try {
      await probe();
      busy = now() - start > BUSY_MS;
    } catch {
      busy = true;
    }
    await kv.put(BUSY_KEY, busy ? "1" : "0", { expirationTtl: 60 });
    return busy;
  };
}
