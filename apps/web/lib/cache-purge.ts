// Purge on events (technical spec section 17, Caching; decision 0036). The dispatcher on the worker
// server posts the ids of new events to POST /api/cache/purge, signed with CACHE_PURGE_SECRET:
//   Kestrel-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, PREFIX + t + "." + body)>
// The body is {"events": [<event id>, ...]}, with an optional {"tags": [<tag>, ...]} naming the
// extra shared reads to drop (K-730). This module checks the signature and turns each event's
// bill into the tags of the shared reads that show it: the bill, its roll calls, and the people
// who sponsored it or voted on it. The event signer is services/ingest/.../alerts/purge.py. A
// signed body may also name committee and dashboard tags, but nothing sends them yet (K-730).
import type { ClientBase } from "pg";
import { billTag, personTag, voteTag } from "@/lib/cache";

const PREFIX = "kestrel-cache-purge:v1:";
/** A signature older or newer than this is refused, so a captured request cannot be replayed later. */
export const MAX_SKEW_SECONDS = 300;
/** The most events one request may name. */
export const MAX_EVENTS = 1000;

/** The tag kinds a signed purge may name besides an event's own tags (K-730). */
const PURGE_TAG = /^(?:committee:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|dashboard:[a-z0-9_-]{1,40})$/;

/**
 * The extra tags a correctly signed request names, for records a busted shared read that no event
 * names. Only the two tag kinds the dispatcher may purge, deduped, and at most MAX_EVENTS.
 */
export function purgeTags(body: string): string[] {
  let parsed: unknown;
  try {
    parsed = JSON.parse(body);
  } catch {
    return [];
  }
  const tags = (parsed as { tags?: unknown })?.tags;
  if (!Array.isArray(tags)) return [];
  const out: string[] = [];
  for (const tag of tags) {
    if (typeof tag === "string" && PURGE_TAG.test(tag) && !out.includes(tag)) out.push(tag);
    if (out.length >= MAX_EVENTS) break;
  }
  return out;
}

export function purgeSecret(): string | null {
  const value = process.env.CACHE_PURGE_SECRET ?? "";
  return value.length >= 32 ? value : null;
}

function hexBytes(text: string): Uint8Array<ArrayBuffer> | null {
  if (!/^(?:[0-9a-f]{2})+$/i.test(text)) return null;
  return Uint8Array.from(text.match(/../g) ?? [], (h) => Number.parseInt(h, 16));
}

/** The event ids of a correctly signed, current request, or null. */
export async function readPurgeRequest(
  header: string | null,
  body: string,
  secret: string | null = purgeSecret(),
  nowSeconds: number = Math.floor(Date.now() / 1000),
): Promise<number[] | null> {
  if (!secret || !header || body.length > 64_000) return null;
  const parts = new Map(
    header.split(",").map((p) => {
      const [k, ...v] = p.trim().split("=");
      return [k, v.join("=")] as const;
    }),
  );
  const t = parts.get("t") ?? "";
  const sig = hexBytes(parts.get("v1") ?? "");
  if (!/^\d{1,12}$/.test(t) || !sig || Math.abs(nowSeconds - Number(t)) > MAX_SKEW_SECONDS) return null;
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, [
    "verify",
  ]);
  // subtle.verify compares in constant time.
  if (!(await crypto.subtle.verify("HMAC", key, sig, enc.encode(`${PREFIX}${t}.${body}`)))) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(body);
  } catch {
    return null;
  }
  const events = (parsed as { events?: unknown })?.events;
  if (!Array.isArray(events) || events.length > MAX_EVENTS) return null;
  if (!events.every((e) => Number.isSafeInteger(e) && (e as number) > 0)) return null;
  return [...new Set(events as number[])];
}

/** The tags to purge for these events: each event's bill, its roll calls, and its people. */
export async function tagsForEvents(client: ClientBase, events: number[]): Promise<string[]> {
  if (events.length === 0) return [];
  const { rows } = await client.query<{ kind: "bill" | "vote" | "person"; id: string }>(
    `with b as (select distinct bill_id from core.event_keys where id = any($1::bigint[]))
     select 'bill' as kind, bill_id::text as id from b
     union select 'vote', v.id::text from core.votes v join b using (bill_id)
     union select 'person', s.person_id::text from core.bill_sponsors s join b using (bill_id)
       where s.person_id is not null
     union select 'person', c.person_id::text from core.vote_casts c
       join core.votes v on v.id = c.vote_id join b on b.bill_id = v.bill_id
       where c.person_id is not null`,
    [events],
  );
  const tag = { bill: billTag, vote: voteTag, person: personTag };
  return rows.map((r) => tag[r.kind](r.id)).sort();
}
