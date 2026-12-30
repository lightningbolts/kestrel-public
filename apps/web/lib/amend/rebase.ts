// Rebase a draft onto a new version of the bill (spec section 16): the draft's changes are diffed
// against the old base and replayed onto the new one, and any change that no longer applies is
// listed for a person to resolve.
//
// A change applies when the text it struck, with some of the text around it, appears exactly
// once in the new section. The context shrinks from 40 to 10 characters on each side before the
// change counts as unresolved, so a change next to an unrelated edit still finds its place.
import { changes, type Change } from "./diff";

export type Unresolved = { deleted: string; inserted: string; context: string };

export type RebaseResult = { text: string; applied: number; unresolved: Unresolved[] };

const CONTEXTS = [40, 20, 10];

function uniqueIndex(haystack: string, needle: string): number {
  const first = haystack.indexOf(needle);
  return first >= 0 && haystack.indexOf(needle, first + 1) < 0 ? first : -1;
}

/** Splice `inserted` in place of [start, end), with single spaces at the joins. */
export function splice(text: string, start: number, end: number, inserted: string): string {
  const left = text.slice(0, start).replace(/[ \t]+$/, "");
  const right = text.slice(end).replace(/^[ \t]+/, "");
  const parts = [left, inserted, right].filter((p) => p !== "");
  let out = parts[0] ?? "";
  for (const p of parts.slice(1)) out += out.endsWith("\n") || p.startsWith("\n") ? p : ` ${p}`;
  return out;
}

/** Apply changes (offsets into `text`) from last to first. */
export function applyChanges(text: string, list: Pick<Change, "start" | "end" | "inserted">[]): string {
  let out = text;
  for (const c of [...list].sort((a, b) => b.start - a.start)) out = splice(out, c.start, c.end, c.inserted);
  return out;
}

export function rebaseSection(oldBase: string, edited: string, newBase: string): RebaseResult {
  const placed: Pick<Change, "start" | "end" | "inserted">[] = [];
  const unresolved: Unresolved[] = [];
  for (const c of changes(oldBase, edited)) {
    let at = -1;
    for (const ctx of CONTEXTS) {
      const before = oldBase.slice(Math.max(0, c.start - ctx), c.start);
      const after = oldBase.slice(c.end, c.end + ctx);
      const i = uniqueIndex(newBase, before + oldBase.slice(c.start, c.end) + after);
      if (i >= 0) {
        at = i + before.length;
        break;
      }
    }
    const span = c.end - c.start;
    const overlaps = placed.some((p) => at < p.end && p.start < at + span);
    if (at < 0 || overlaps) {
      unresolved.push({
        deleted: c.deleted,
        inserted: c.inserted,
        context: oldBase.slice(Math.max(0, c.start - 40), Math.min(oldBase.length, c.end + 40)),
      });
      continue;
    }
    placed.push({ start: at, end: at + span, inserted: c.inserted });
  }
  return { text: applyChanges(newBase, placed), applied: placed.length, unresolved };
}
