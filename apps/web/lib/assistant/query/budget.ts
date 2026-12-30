// The query tool's daily budget (K-742, decision 0713): 50 queries a day on the Public plan and
// 200 on every paid plan, per user, in Workers KV. It uses the same UTC day key as lib/mcp/usage.ts
// and the key prefix `assistant:query:`. KV has no atomic increment, so a couple of calls at the
// same moment can both read the same count; the cap is a guard against bulk research, not a bill.

import type { KV } from "@/lib/mcp/kv";
import { PLAN_NAMES, pricingUrl, type Tier } from "@/lib/mcp/tiers";
import { dayOf } from "@/lib/mcp/usage";

export const QUERY_DAILY_CAP: Record<Tier, number> = {
  public: 50,
  advocate: 200,
  team: 200,
  firm: 200,
};

export const QUERY_KEY_PREFIX = "assistant:query:";
/** Counts are kept two days past their day, like the MCP counts. */
const KEEP_SECONDS = 3 * 24 * 60 * 60;

export function queryKey(day: string, userId: string): string {
  return `${QUERY_KEY_PREFIX}${day}:${userId}`;
}

function toNumber(value: unknown): number {
  const n = Number(value ?? 0);
  return Number.isFinite(n) ? n : 0;
}

export type QueryUsage = {
  /** Today's queries by this user, before this one. */
  used(userId: string): Promise<number>;
  /** Count one query, starting from the count `used` returned, and return the new total. */
  record(userId: string, used: number): Promise<number>;
};

export function kvQueryUsage(kv: KV, now: () => number = Date.now): QueryUsage {
  return {
    async used(userId) {
      return toNumber(await kv.get(queryKey(dayOf(now()), userId)));
    },
    async record(userId, used) {
      const key = queryKey(dayOf(now()), userId);
      const n = toNumber(used) + 1;
      await kv.put(key, String(n), { expirationTtl: KEEP_SECONDS });
      return n;
    },
  };
}

// COPY: Neon
export function queryBudgetError(tier: Tier, origin: string): string {
  return `You have used today's ${QUERY_DAILY_CAP[tier].toLocaleString("en-US")} assistant queries on the ${PLAN_NAMES[tier]} plan. The count starts again at midnight UTC. Plans: ${pricingUrl(origin)}`;
}
