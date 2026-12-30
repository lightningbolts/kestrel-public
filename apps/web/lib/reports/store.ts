// Where the web app reads rendered report files (K-16, docs/decisions/0021). The report worker
// writes them (services/ingest reports/store.py); the web app only reads.
//
// Production: the R2 binding REPORTS in wrangler.jsonc (bucket kestrel-reports). Local development
// and tests: REPORTS_LOCAL_DIR, the same directory the worker writes with its local store.
import path from "node:path";

export type StoredFile = { body: ReadableStream | Uint8Array; size: number | null };

export interface ReportStore {
  get(key: string): Promise<StoredFile | null>;
}

type R2Object = { body: ReadableStream; size: number };
type R2Bucket = { get(key: string): Promise<R2Object | null> };

const KEY = /^reports\/[0-9a-f-]{36}\/[0-9a-f-]{36}\.(pdf|docx|csv)$/;

/** Only keys the worker writes: reports/<workspace>/<run>.<ext>. Nothing else is ever read. */
export function validKey(key: string): boolean {
  return KEY.test(key);
}

export function localStore(dir: string): ReportStore {
  const root = path.resolve(dir);
  return {
    async get(key) {
      if (!validKey(key)) return null;
      const file = path.resolve(root, key);
      if (!file.startsWith(root + path.sep)) return null;
      const { readFile } = await import("node:fs/promises");
      try {
        const data = new Uint8Array(await readFile(file));
        return { body: data, size: data.byteLength };
      } catch {
        return null;
      }
    },
  };
}

export function r2Store(bucket: R2Bucket): ReportStore {
  return {
    async get(key) {
      if (!validKey(key)) return null;
      const obj = await bucket.get(key);
      return obj ? { body: obj.body, size: obj.size } : null;
    },
  };
}

let override: ReportStore | undefined;

/** Tests set a store here. */
export function setReportStore(store: ReportStore | undefined): void {
  override = store;
}

/** The R2 binding when it exists, otherwise REPORTS_LOCAL_DIR, otherwise null. */
export async function reportStore(): Promise<ReportStore | null> {
  if (override) return override;
  try {
    const { getCloudflareContext } = await import("@opennextjs/cloudflare");
    const env = (await getCloudflareContext({ async: true })).env as unknown as Record<string, unknown>;
    const bucket = env?.REPORTS as R2Bucket | undefined;
    if (bucket) return r2Store(bucket);
  } catch {
    // Not on Workers.
  }
  const dir = process.env.REPORTS_LOCAL_DIR;
  return dir ? localStore(dir) : null;
}
