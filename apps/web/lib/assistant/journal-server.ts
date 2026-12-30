import type { KV } from "@/lib/mcp/kv";
import { Journal, type JournalEntry } from "./journal";
export const CHECKPOINT_TTL = 7 * 24 * 60 * 60;
/** Each operation has an immutable key: fast tools never overwrite the same KV key. */
export async function serverJournal(kv: KV, prefix: string, onSave?: (entry: JournalEntry, index: number) => void) {
  const keys: string[] = [];
  let cursor: string | undefined;
  do {
    const page = await kv.list({ prefix, cursor, limit: 1000 });
    keys.push(...page.keys.map((key) => key.name));
    cursor = page.list_complete ? undefined : page.cursor;
  } while (cursor);
  keys.sort();
  const entries: JournalEntry[] = [];
  for (let offset = 0; offset < keys.length; offset += 100) {
    const values = await kv.get(keys.slice(offset, offset + 100), "json");
    for (const key of keys.slice(offset, offset + 100)) entries.push(values.get(key) as JournalEntry);
  }
  return new Journal(entries, async (entry, index) => {
    await kv.put(prefix + String(index).padStart(5, "0"), JSON.stringify(entry), { expirationTtl: CHECKPOINT_TTL });
    onSave?.(entry, index);
  });
}
