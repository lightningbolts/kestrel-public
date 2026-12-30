// Reads for the public bill text without the printer's line-end hyphens (K-455, decision 0513).
// lib/text/reflow.ts needs to know which printed lines end in a hyphen. A version's line map is one
// row of arrays (core.bill_version_line_maps), so the database unnests it and returns only the lines
// that end just after a hyphen the page holds, with the start of the line after each: a few rows
// where reading the whole map is thousands. Nothing here writes (AGENTS.md rule 3).
import type { ClientBase } from "pg";
import { rejoinWithMap, sectionJoins, type Join, type LineSpan } from "@/lib/text/reflow";
import { hyphenEnds, mergeJoins } from "@/lib/text/reflowView";

/**
 * The printed lines of `versionId` that end at one of `ends`, each as the span from the next line's
 * start back to its own end: all sectionJoins reads of a line is whether a line ends at a hyphen
 * and whether the next starts right after it (or after one space).
 */
export async function breakLines(client: ClientBase, versionId: string, ends: readonly number[]): Promise<LineSpan[]> {
  if (ends.length === 0) return [];
  const { rows } = await client.query<LineSpan>(
    `select x.e as "charEnd", x.ns as "charStart"
       from (select u.e, lead(u.s) over (order by u.o) as ns
               from core.bill_version_line_maps m
              cross join lateral unnest(m.char_starts, m.char_ends) with ordinality as u(s, e, o)
              where m.version_id = $1) x
       join (select distinct h from unnest($2::int[]) as h) h on h.h = x.e
      where x.ns is not null`,
    [versionId, [...ends]],
  );
  return rows;
}

export type CleanSection<S> = S & {
  /** Offsets in the stored body of the characters cleaning removed, in order. */
  removed: number[];
  joins: Join[];
};

/** `sections` of `versionId` with their bodies cleaned (the same rewrites as the drafting page). */
export async function cleanSections<S extends { body: string; charStart: number }>(
  client: ClientBase,
  versionId: string,
  sections: readonly S[],
): Promise<CleanSection<S>[]> {
  const lines = (await breakLines(client, versionId, hyphenEnds(sections))).sort((a, b) => a.charEnd - b.charEnd);
  // Each section is given only the lines that end inside it, so a long version costs one pass.
  const firstEnd = (at: number) => {
    let lo = 0;
    let hi = lines.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (lines[mid]!.charEnd < at) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  };
  return sections.map((s) => {
    const own = lines.slice(firstEnd(s.charStart), firstEnd(s.charStart + s.body.length + 1));
    const joins = own.length ? sectionJoins(s.body, s.charStart, own) : [];
    const r = rejoinWithMap(s.body, joins);
    return { ...s, body: r.text, removed: r.removed, joins };
  });
}

/** Past this many words to look for, every section of the version is read instead of a pattern. */
const MAX_WORDS = 200;

/**
 * The rewrites `versionId` makes of `words` (stored forms such as "assist-ance", from text not tied
 * to one section): read from the sections that hold one of them (within `[from, to)` when given),
 * and kept only where those sections agree (mergeJoins).
 */
export async function versionJoins(
  client: ClientBase,
  versionId: string,
  words: readonly string[],
  range?: { from: number; to: number },
): Promise<Join[]> {
  if (words.length === 0) return [];
  // The words are letters, hyphens and spaces; escaped all the same.
  const pattern =
    words.length > MAX_WORDS ? null : words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
  const { rows } = await client.query<{ body: string; charStart: number }>(
    `select s.body, s.char_start as "charStart"
       from core.bill_version_sections s
      where s.version_id = $1
        and ($2::text is null or s.body ~ $2)
        and ($3::int is null or (s.char_end > $3 and s.char_start < $4))
      order by s.ordinal`,
    [versionId, pattern, range?.from ?? null, range?.to ?? null],
  );
  if (rows.length === 0) return [];
  return mergeJoins(await cleanSections(client, versionId, rows));
}
