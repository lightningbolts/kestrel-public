// A Worker for the K-1052 tests: a bucket and a data cache that each hold text, a clock, and a count
// of what the database sent. A test file mocks "@opennextjs/cloudflare" and "next/cache" with
// `cloudflare` and `nextCache`, opens a page, and asks what the second opening read.
import { Client } from "pg";
import { vi } from "vitest";

export const worker = {
  /** Null outside a Worker request: nothing is kept, and every read goes to the database. */
  ctx: {} as object | null,
  /** The R2 bucket: it outlives a deploy, and charges for each write. */
  bucket: new Map<string, string>(),
  /** The Next.js data cache. A deploy starts with none. */
  data: new Map<string, { at: number; text: string }>(),
  /** Each read and write of the two, in order: "read kept/law-base-1", "write data/law-head-1". */
  asked: [] as string[],
  /** Milliseconds added to the clock. */
  ahead: 0,
};

/** An entry's name without its inputs. */
const kindOf = (key: string) => key.split("/").slice(0, 2).join("/");
const partOf = (key: string) => `data/${/^\["shared","([^"]+)"/.exec(key)?.[1] ?? key}`;

export const cloudflare = () => ({
  getCloudflareContext: () => {
    if (!worker.ctx) throw new Error("no Worker request");
    return {
      ctx: worker.ctx,
      env: {
        NEXT_INC_CACHE_R2_BUCKET: {
          get: async (key: string) => {
            worker.asked.push(`read ${kindOf(key)}`);
            return worker.bucket.has(key) ? { text: async () => worker.bucket.get(key)! } : null;
          },
          put: async (key: string, text: string) => {
            worker.asked.push(`write ${kindOf(key)}`);
            worker.bucket.set(key, text);
          },
        },
      },
    };
  },
});

export const nextCache = () => ({
  unstable_cache: (fill: () => Promise<string>, parts: string[], { revalidate }: { revalidate: number }) => async () => {
    const key = parts.join(",");
    const held = worker.data.get(key);
    worker.asked.push(`read ${partOf(key)}`);
    // A stale entry is served while it refreshes; here the refresh is finished before the answer.
    if (!held || Date.now() - held.at > revalidate * 1000) {
      const text = await fill();
      worker.data.set(key, { at: Date.now(), text });
      worker.asked.push(`write ${partOf(key)}`);
      return held?.text ?? text;
    }
    return held.text;
  },
});

/** Cloudflare's own cache: each entry lasts as long as its max-age, and outlives a deploy. */
export const edge = new Map<string, { until: number; text: string }>();
const note = (what: string, url: string) => {
  const key = url.split("http://kept.local/")[1];
  if (key) worker.asked.push(`${what} ${kindOf(key)}`);
};
vi.stubGlobal("caches", {
  open: async (name: string) => ({
    match: async (url: string) => {
      if (name === "kestrel-kept") note("read", url);
      const held = edge.get(name + url);
      return held && held.until > Date.now() ? new Response(held.text) : undefined;
    },
    put: async (url: string, res: Response) => {
      if (name === "kestrel-kept") note("write", url);
      const age = Number(/max-age=(\d+)/.exec(res.headers.get("cache-control") ?? "")?.[1] ?? 0);
      edge.set(name + url, { until: Date.now() + age * 1000, text: await res.text() });
    },
    delete: async (url: string) => edge.delete(name + url),
  }),
});

const realNow = Date.now;
vi.spyOn(Date, "now").mockImplementation(() => realNow() + worker.ahead);

/** A new build: its data cache is empty and no isolate remembers anything. The bucket stays. */
export function deploy(): void {
  worker.data.clear();
  later(20);
}

export function later(seconds: number): void {
  worker.ahead += seconds * 1000;
}

export type Sent = { statements: string[]; rows: number; bytes: number };
let sent: Sent = { statements: [], rows: 0, bytes: 0 };

const query = Client.prototype.query;
Client.prototype.query = function (this: Client, ...args: unknown[]) {
  const text = typeof args[0] === "string" ? args[0] : ((args[0] as { text?: string })?.text ?? "");
  const own = !/^(begin|commit|rollback|set local|savepoint|release)/i.test(text);
  if (own) sent.statements.push(text.replace(/\s+/g, " ").trim());
  const answer = (query as (...a: unknown[]) => unknown).apply(this, args);
  if (own && answer instanceof Promise) {
    return answer.then((result: { rows?: unknown[] }) => {
      sent.rows += result.rows?.length ?? 0;
      return result;
    });
  }
  return answer;
} as typeof query;

const end = Client.prototype.end;
Client.prototype.end = function (this: Client, ...args: unknown[]) {
  // What crossed the wire to this client: the bytes Supabase counts.
  sent.bytes += (this as unknown as { connection: { stream: { bytesRead?: number } } }).connection.stream.bytesRead ?? 0;
  return (end as (...a: unknown[]) => unknown).apply(this, args);
} as typeof end;

/** Run `work` and say what the database sent for it. */
export async function counting<T>(work: () => Promise<T>): Promise<Sent & { value: T }> {
  sent = { statements: [], rows: 0, bytes: 0 };
  const value = await work();
  return { ...sent, value };
}
