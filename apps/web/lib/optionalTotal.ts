// A list's total is optional (K-647): `rangeSummary` (lib/paging.ts) writes "Bills 1 to 50."
// without "of N", so a total the database cannot answer in time leaves the count out instead of
// failing the page. The page's own rows are never read through here: their failure stands.
import { unstable_rethrow } from "next/navigation";
import { sharedRead, type PublicConnection } from "@/lib/cache";
import { runInBackground } from "@/lib/waitUntil";

/**
 * The total `read` resolves to, or null when it fails: a statement timeout under the web ceiling
 * (lib/db, decision 0500) or any other database error. The failure is logged once here and never
 * stored: inside sharedRead a thrown read leaves the cache as it was, so the next reader tries
 * again, and a stored total from an earlier read is still served (decision 0287). Next.js control
 * flow (notFound, redirect, dynamic usage) passes through.
 */
export async function optionalTotal<T>(label: string, read: () => Promise<T>): Promise<T | null> {
  try {
    return await read();
  } catch (error) {
    unstable_rethrow(error);
    const code = (error as { code?: unknown }).code;
    const message = error instanceof Error ? error.message : String(error);
    console.warn(`${label}: total left out (${typeof code === "string" ? `${code} ` : ""}${message})`);
    return null;
  }
}

/** How long finished rows wait for their total. */
export const TOTAL_GRACE_MS = 600;

/**
 * A list's rows, and its total if it is known within TOTAL_GRACE_MS of them. A slower total keeps
 * going after the page is sent, so it is stored for the next reader (K-1011, decision 0888). Rows
 * used to wait for the whole count, 5.5 s for one that then ran out of time and was left out.
 */
export async function rowsWithTotal<R, T>(rows: Promise<R>, total: Promise<T | null>): Promise<[R, T | null]> {
  void runInBackground(() => total);
  const got = await rows;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<null>((resolve) => (timer = setTimeout(() => resolve(null), TOTAL_GRACE_MS)));
  try {
    return [got, await Promise.race([total, late])];
  } finally {
    clearTimeout(timer);
  }
}

/** A total that ran out of time is not counted again in the same stretch of this many seconds. */
export const UNCOUNTED_TTL = 15 * 60;
/** Reads that ask the data cache only, and never open a database connection. */
const noDatabase: PublicConnection = {
  use: (read) => read(null as never),
  close: async () => undefined,
};

/**
 * `count`, unless it already ran out of time for this list in this stretch of UNCOUNTED_TTL
 * seconds; then null. Without this every reader of a list too large to count started the same 5 s
 * count again. The stretch is part of the mark's key, so a mark is never old and needs no renewal.
 */
export async function countUnlessTooLarge(
  key: readonly (string | number | boolean | null | undefined)[],
  count: () => Promise<number>,
): Promise<number | null> {
  const stretch = Math.floor(Date.now() / (UNCOUNTED_TTL * 1000));
  const mark = (value: true | null) =>
    sharedRead(["uncounted", stretch, ...key], async () => value, { on: noDatabase, ttl: UNCOUNTED_TTL, stale: UNCOUNTED_TTL });
  if (await mark(null)) return null;
  try {
    return await count();
  } catch (error) {
    // 57014 is any canceled statement; only the time limit means the list is too large.
    const { code, message } = error as { code?: unknown; message?: unknown };
    if (code === "57014" && String(message).includes("statement timeout")) await mark(true).catch(() => null);
    throw error;
  }
}
