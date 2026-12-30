// Rate limits (AGENTS.md rule 17; docs/decisions/0006-k09-web-auth-and-workspaces.md).
// Production uses the Workers Rate Limiting bindings in wrangler.jsonc: 300 requests a minute
// per signed-in user, 120 a minute per IP on public routes, and a separate 600 a minute for
// prefetches (docs/decisions/0037-public-speed.md). `next dev` and tests have no
// bindings, so a fixed one-minute window in memory stands in.

export const LIMITS = {
  user: { binding: "USER_RATE_LIMITER", limit: 300 },
  public: { binding: "PUBLIC_RATE_LIMITER", limit: 120 },
  // Link and speculation prefetches, per user or IP. A list page prefetches every link in view,
  // so these would use up the page limits after one or two pages (decision 0037).
  prefetch: { binding: "PREFETCH_RATE_LIMITER", limit: 600 },
} as const;

export type Bucket = keyof typeof LIMITS;

export interface Limiter {
  /** True when the request may go ahead. */
  allow(bucket: Bucket, key: string): Promise<boolean>;
}

type Binding = { limit(options: { key: string }): Promise<{ success: boolean }> };

/** Fixed one-minute windows in this isolate's memory. */
export function memoryLimiter(now: () => number = Date.now): Limiter {
  const windows = new Map<string, { start: number; count: number }>();
  return {
    async allow(bucket, key) {
      const id = `${bucket}:${key}`;
      const t = now();
      const w = windows.get(id);
      if (!w || t - w.start >= 60_000) {
        if (windows.size > 10_000) windows.clear();
        windows.set(id, { start: t, count: 1 });
        return true;
      }
      w.count += 1;
      return w.count <= LIMITS[bucket].limit;
    },
  };
}

let fallback: Limiter | undefined;

/** The Workers rate limit bindings in `env`, or null when any is missing. */
export function bindingLimiter(env: Record<string, unknown> | undefined): Limiter | null {
  const user = env?.[LIMITS.user.binding] as Binding | undefined;
  const pub = env?.[LIMITS.public.binding] as Binding | undefined;
  const prefetch = env?.[LIMITS.prefetch.binding] as Binding | undefined;
  if (!user || !pub || !prefetch) return null;
  const bindings: Record<Bucket, Binding> = { user, public: pub, prefetch };
  return {
    async allow(bucket, key) {
      return (await bindings[bucket].limit({ key })).success;
    },
  };
}

/** The Workers bindings when they exist, otherwise the in-memory limiter. */
export async function defaultLimiter(): Promise<Limiter> {
  let env: Record<string, unknown> | undefined;
  try {
    const { getCloudflareContext } = await import("@opennextjs/cloudflare");
    env = (await getCloudflareContext({ async: true })).env as unknown as Record<string, unknown>;
  } catch {
    env = undefined;
  }
  const bound = bindingLimiter(env);
  if (bound) return bound;
  fallback ??= memoryLimiter();
  return fallback;
}
