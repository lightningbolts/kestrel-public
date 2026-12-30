// The slice of a Workers KV namespace the MCP server uses (decision 0157, answers 1 and 3): the
// OAuth grants (OAUTH_KV, read by @cloudflare/workers-oauth-provider) and the daily call counts
// (MCP_USAGE). `next dev` and tests have no bindings, so an in-memory namespace stands in.

export type KVPutOptions = { expirationTtl?: number; expiration?: number; metadata?: unknown };
export type KVListResult = {
  keys: { name: string; expiration?: number; metadata?: unknown }[];
  list_complete: boolean;
  cursor?: string;
};

type KVGetOptions = "text" | "json" | { type?: "text" | "json"; cacheTtl?: number };

/** Workers KV reads at most this many keys in one bulk `get`. */
export const KV_BULK_GET_MAX = 100;

export interface KV {
  get(key: string, options?: KVGetOptions): Promise<unknown>;
  /** Bulk read: up to KV_BULK_GET_MAX keys in one call, a missing key maps to null. */
  get(keys: string[], options?: KVGetOptions): Promise<Map<string, unknown>>;
  put(key: string, value: string, options?: KVPutOptions): Promise<void>;
  delete(key: string): Promise<void>;
  list(options?: { prefix?: string; limit?: number; cursor?: string | null }): Promise<KVListResult>;
}

type Entry = { value: string; expires: number | null; metadata?: unknown };

/** A KV namespace in this isolate's memory, with expirations, for `next dev` and tests. */
export function memoryKV(now: () => number = Date.now): KV & { size(): number } {
  const store = new Map<string, Entry>();
  const live = (key: string): Entry | null => {
    const e = store.get(key);
    if (!e) return null;
    if (e.expires !== null && e.expires <= now()) {
      store.delete(key);
      return null;
    }
    return e;
  };
  const one = (key: string, options?: KVGetOptions): unknown => {
    const e = live(key);
    if (!e) return null;
    const type = typeof options === "string" ? options : options?.type;
    return type === "json" ? JSON.parse(e.value) : e.value;
  };
  function get(key: string, options?: KVGetOptions): Promise<unknown>;
  function get(keys: string[], options?: KVGetOptions): Promise<Map<string, unknown>>;
  async function get(key: string | string[], options?: KVGetOptions): Promise<unknown> {
    if (!Array.isArray(key)) return one(key, options);
    if (key.length > KV_BULK_GET_MAX) throw new Error(`KV bulk get takes at most ${KV_BULK_GET_MAX} keys`);
    return new Map(key.map((k) => [k, one(k, options)]));
  }
  return {
    get,
    async put(key, value, options = {}) {
      const expires = options.expiration
        ? options.expiration * 1000
        : options.expirationTtl
          ? now() + options.expirationTtl * 1000
          : null;
      store.set(key, { value: String(value), expires, metadata: options.metadata });
    },
    async delete(key) {
      store.delete(key);
    },
    async list(options = {}) {
      const prefix = options.prefix ?? "";
      const names = [...store.keys()].filter((k) => k.startsWith(prefix) && live(k)).sort();
      const start = options.cursor ? Number(options.cursor) : 0;
      const limit = options.limit ?? 1000;
      const page = names.slice(start, start + limit);
      const done = start + limit >= names.length;
      return {
        keys: page.map((name) => {
          const e = store.get(name)!;
          return { name, metadata: e.metadata, ...(e.expires ? { expiration: Math.floor(e.expires / 1000) } : {}) };
        }),
        list_complete: done,
        ...(done ? {} : { cursor: String(start + limit) }),
      };
    },
    size: () => store.size,
  };
}
