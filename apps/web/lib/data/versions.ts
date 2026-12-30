// Bill versions, their stored diffs, and their summaries, for the bill page (spec sections 6 and 9).
// The worker computes diffs and summaries (kestrel_ingest.text), so these are plain reads of core
// tables (AGENTS.md rules 24 and 25). It stores each version against its neighbours when the text
// arrives; any other pair is queued with requestDiff when a reader asks, then kept (decision
// 0050). The caller has already checked that the reader may see the bill (billPage), and both
// versions of a diff must belong to that bill.
//
// Text and diffs are shown without the printer's line-end hyphens (K-455, decision 0513): cleaned
// on read by lib/text/reflow.ts, as the drafting page does; the stored rows never change.
import { SECTION_STATUTES_SQL, statutePaths, type SectionStatute, type StatuteLink } from "@/lib/data/statutes";
import type { WorkspaceTx } from "@/lib/db";
import type { Reader } from "@/lib/data/bills";
import { cleanSections, versionJoins } from "@/lib/data/reflowRead";
import { cleanHunks, hyphenWords } from "@/lib/text/reflowView";
import { shift } from "@/lib/text/reflow";

export type Version = {
  id: string;
  label: string;
  note: string | null;
  versionDate: string | null;
  url: string;
  pageCount: number | null;
  hasText: boolean;
  /** The text was read by OCR from a scan (decision 0103): no diff or "what changed" uses it. */
  fromScan: boolean;
  /**
   * When Kestrel last fetched the version's document from the official site (the newest stored
   * `bill-text` payload at its address), or null when no fetch is recorded (decision 0392).
   */
  readAt?: Date | string | null;
};

export type DiffOp = "=" | "-" | "+";

export type Hunk = {
  segments: [DiffOp, string][];
  // [page, line] where the change starts in each version.
  old_at: [number, number] | null;
  new_at: [number, number] | null;
};

export type VersionDiff = {
  fromId: string;
  toId: string;
  wordsAdded: number;
  wordsRemoved: number;
  hunks: Hunk[];
  createdAt: Date;
};

/**
 * One kept sentence of a cited summary (K-72, decision 0251) and the lines it comes from: the
 * printed page and line when the version has a line map (else null), the section heading that
 * holds them, and `at`, the clean-text offset of the paragraph that holds them, which is the
 * anchor the text page gives that paragraph (`at-<offset>`). Null `at` when no section holds them.
 */
export type CitedSentence = {
  body: string;
  pageStart: number | null;
  lineStart: number | null;
  pageEnd: number | null;
  lineEnd: number | null;
  heading: string | null;
  at: number | null;
};

export type Summary = {
  versionId: string;
  compareToId: string | null;
  style: "plain" | "professional" | "what_changed";
  model: string;
  promptVersion: string;
  body: string;
  createdAt: Date;
  /** The kept sentences of a cited summary, in order (possibly none); null for an uncited one. */
  sentences: CitedSentence[] | null;
  /** The same sentences in Spanish, with the same citations, when a Spanish version is stored. */
  spanish: CitedSentence[] | null;
};

/**
 * A bill's live versions, oldest first (orderVersions). A version with text carries the time
 * Kestrel fetched its document: the newest `bill-text` payload stored at its address (rule 3),
 * one read of the `raw_objects_url` index.
 */
export async function billVersions(tx: Reader, billId: string): Promise<Version[]> {
  const { rows } = await tx.client.query<Version & { ordinal: number }>(
    `select v.id, v.version_label as label, v.note, v.version_date as "versionDate", v.url,
            v.page_count as "pageCount", v.text_object_key is not null as "hasText",
            v.text_from_ocr as "fromScan", v.ordinal,
            case when v.text_object_key is not null then
              (select r.fetched_at from ingest.raw_objects r
                where r.url = v.url and r.source = 'bill-text' and r.http_status = 200
                order by r.fetched_at desc limit 1) end as "readAt"
       from core.bill_versions v
      where v.bill_id = $1 and v.removed_at is null
      order by v.ordinal, v.version_date nulls last`,
    [billId],
  );
  return orderVersions(rows);
}

/**
 * A version's stage, by its label (decision 0392): 0 introduced, 1 substitute or reported, 2
 * engrossed or passed a chamber, 3 enrolled, 4 chaptered or law. Null when the label names none.
 */
export function labelStage(label: string): number | null {
  const l = label.trim();
  if (/\b(public law|private law|session law|chapter(ed)?|became law|signed by (the )?governor)\b/i.test(l)) return 4;
  if (/\benroll|^enr\b/i.test(l)) return 3;
  // Washington's prefixes: E for engrossed (EHB, ESHB, E2SSB), S and 2S for substitutes (decision 0001).
  if (/\bengross|\b(received|passed) in (the )?(house|senate)\b|^E\d?S*[HS](B|JM|JR|CR|R)\b/i.test(l)) return 2;
  if (/\bsubstitute\b|\breported\b|\bcommittee\b|^\d?S[HS](B|JM|JR|CR|R)\b/i.test(l)) return 1;
  if (/\bintroduc|^original\b|\bas filed\b|\bprefiled\b/i.test(l)) return 0;
  return null;
}

/**
 * Versions oldest first, so the enrolled or enacted text is the newest (decision 0392): by stage,
 * then date, then the source's ordinal. A version with no date sorts as if it had the date of the
 * version before it in the source's order (the earliest of all when none comes before it), so an
 * undated version stays beside its neighbour instead of jumping past later ones. A chamber's
 * stages repeat (the Senate reports the House's engrossed bill), so before enrollment a version
 * keeps the furthest stage seen so far in the source's order, and an unnamed label (an amendment
 * filed as a version) keeps its neighbour's. Enrolled and enacted texts take their own stage, so
 * one the source lists out of order still sorts last.
 */
export function orderVersions<T extends { label: string; versionDate: string | Date | null; ordinal: number }>(
  versions: readonly T[],
): T[] {
  const bySource = [...versions].sort((a, b) => a.ordinal - b.ordinal);
  const day = (d: string | Date | null) => (d === null ? null : typeof d === "string" ? d.slice(0, 10) : d.toISOString().slice(0, 10));
  let reached = 0;
  let lastDay = "";
  const stage = new Map<T, number>();
  const sortDay = new Map<T, string>();
  for (const v of bySource) {
    lastDay = day(v.versionDate) ?? lastDay;
    sortDay.set(v, lastDay);
    const own = labelStage(v.label);
    if (own !== null && own >= 3) {
      stage.set(v, own);
      continue;
    }
    reached = Math.max(reached, own ?? reached);
    stage.set(v, reached);
  }
  return bySource.sort((a, b) => {
    const s = stage.get(a)! - stage.get(b)!;
    if (s !== 0) return s;
    const da = sortDay.get(a)!;
    const db = sortDay.get(b)!;
    if (da !== db) return da < db ? -1 : 1;
    return a.ordinal - b.ordinal;
  });
}

/**
 * The version Mark reviewed counts as newest: highest ordinal, then highest id, as `staleReviews`
 * picks it. The list's own order goes by stage first, so its last entry can be another one (K-932).
 */
export function newestVersionId(versions: readonly { id: string; ordinal?: number }[]): string | null {
  const [newest] = [...versions].sort((a, b) => (b.ordinal ?? 0) - (a.ordinal ?? 0) || (a.id < b.id ? 1 : -1));
  return newest?.id ?? null;
}

/** The stored diff between two versions of `billId`, or null when it is not computed yet. */
export async function versionDiff(
  tx: Reader,
  billId: string,
  fromId: string,
  toId: string,
): Promise<VersionDiff | null> {
  const { rows } = await tx.client.query<VersionDiff>(
    `select d.from_version_id as "fromId", d.to_version_id as "toId", d.words_added as "wordsAdded",
            d.words_removed as "wordsRemoved", d.hunks, d.created_at as "createdAt"
       from core.bill_version_diffs d
       join core.bill_versions f on f.id = d.from_version_id and f.bill_id = $1
       join core.bill_versions t on t.id = d.to_version_id and t.bill_id = $1
      where d.from_version_id = $2 and d.to_version_id = $3`,
    [billId, fromId, toId],
  );
  const diff = rows[0];
  return diff ? cleanDiff(tx, diff) : null;
}

/**
 * `diff` with each version's text cleaned of the printer's line-end hyphens (K-455): each side's
 * rewrites come from the sections of its version that hold a hyphenated word the changes show, so
 * a hyphen alone is never a change, and the word counts drop the words such a change counted.
 */
async function cleanDiff(tx: Reader, diff: VersionDiff): Promise<VersionDiff> {
  const side = (op: DiffOp) =>
    hyphenWords(diff.hunks.map((h) => h.segments.filter(([o]) => o === "=" || o === op).map(([, t]) => t).join("")).join("\n"));
  const oldWords = side("-");
  const newWords = side("+");
  if (oldWords.length === 0 && newWords.length === 0) return diff;
  const oldJoins = await versionJoins(tx.client, diff.fromId, oldWords);
  const newJoins = await versionJoins(tx.client, diff.toId, newWords);
  if (oldJoins.length === 0 && newJoins.length === 0) return diff;
  const c = cleanHunks(diff.hunks, oldJoins, newJoins);
  return {
    ...diff,
    hunks: c.hunks,
    wordsAdded: Math.max(0, diff.wordsAdded + c.added),
    wordsRemoved: Math.max(0, diff.wordsRemoved + c.removed),
  };
}

/** The word counts of one stored diff, without its changes, for the list of steps (K-84). */
export type StepCount = { fromId: string; toId: string; wordsAdded: number; wordsRemoved: number };

/** The word counts of every stored diff between two versions of `billId`. */
export async function stepCounts(tx: Reader, billId: string): Promise<StepCount[]> {
  const { rows } = await tx.client.query<StepCount>(
    `select d.from_version_id as "fromId", d.to_version_id as "toId", d.words_added as "wordsAdded",
            d.words_removed as "wordsRemoved"
       from core.bill_version_diffs d
       join core.bill_versions f on f.id = d.from_version_id and f.bill_id = $1
       join core.bill_versions t on t.id = d.to_version_id and t.bill_id = $1`,
    [billId],
  );
  return rows;
}

/**
 * The steps from each version with text to the next one with text, oldest first: the comparisons
 * the worker stores when the text arrives, and the only ones the public page offers (decision 0056).
 */
export function adjacentSteps(versions: Version[]): [Version, Version][] {
  // A step with a scan on either side stays in the list, marked as not compared (decision 0103).
  const withText = versions.filter((v) => v.hasText);
  return withText.slice(1).map((v, i) => [withText[i]!, v]);
}

/** Whether a step is never compared, because a side was read by OCR (decision 0103). */
export function scanStep(pair: [Version, Version]): boolean {
  return pair[0].fromScan || pair[1].fromScan;
}

/**
 * Ask the worker to compare two versions that have no stored diff (decision 0050). The job is
 * deduplicated while it waits, so reloading the page adds nothing. The page reads in a read-only
 * transaction, so the caller runs this in a transaction of its own.
 */
export async function requestDiff(tx: WorkspaceTx, fromId: string, toId: string): Promise<void> {
  await tx.client.query(
    `insert into ingest.jobs (kind, payload, dedupe_key, priority)
     values ('diff_versions', $1, $2, 3) on conflict do nothing`,
    [JSON.stringify({ from: fromId, to: toId }), `diff_versions:${fromId}:${toId}`],
  );
}

/**
 * The kept sentences of summary `<alias>.id` as a JSON array in order, each with the section and
 * paragraph that hold its first line. Sections are `text[char_start:char_end]` (K-17), so the
 * paragraph starts after the last newline before the sentence's first line.
 */
const sentencesOf = (alias: string) => `(
  select coalesce(json_agg(json_build_object(
           'body', t.body, 'pageStart', t.page_start, 'lineStart', t.line_start,
           'pageEnd', t.page_end, 'lineEnd', t.line_end, 'heading', sec.heading, 'at', sec.at)
           order by t.ordinal), '[]'::json)
    from core.summary_sentences t
    left join lateral (
      select x.heading,
             x.char_start + case when strpos(reverse(pre), chr(10)) > 0
                                 then length(pre) - strpos(reverse(pre), chr(10)) + 1 else 0 end as at
        from core.bill_version_sections x
       cross join lateral (select left(x.body, t.char_start - x.char_start) as pre) p
       where x.version_id = ${alias}.version_id and x.char_start <= t.char_start and t.char_start < x.char_end
       order by x.char_start desc limit 1) sec on true
   where t.summary_id = ${alias}.id)`;

/**
 * The newest English summary of each kind for each version of the bill, with a cited summary's
 * sentences and its Spanish version's (K-72). Spanish rows are never a summary of their own.
 */
export async function billSummaries(tx: Reader, billId: string): Promise<Summary[]> {
  const { rows } = await tx.client.query<Summary>(
    `select distinct on (s.version_id, s.style, s.compare_to_version_id)
            s.version_id as "versionId", s.compare_to_version_id as "compareToId", s.style, s.model,
            s.prompt_version as "promptVersion", s.body, s.created_at as "createdAt",
            case when s.cited then ${sentencesOf("s")} end as sentences,
            case when s.cited then (
              select ${sentencesOf("e")} from core.summaries e
               where e.version_id = s.version_id and e.compare_to_version_id is not distinct from s.compare_to_version_id
                 and e.style = s.style and e.prompt_version = s.prompt_version and e.language = 'es'
                 and e.body <> '') end as spanish
       from core.summaries s
       join core.bill_versions v on v.id = s.version_id
      where v.bill_id = $1 and s.language = 'en'
      order by s.version_id, s.style, s.compare_to_version_id, s.created_at desc`,
    [billId],
  );
  return rows;
}

/**
 * `href` with `set` in its query string, keeping the other choices in `keep`, so picking a text
 * version keeps the chosen comparison and the other way round. Empty values are left out.
 */
export function withChoice(
  href: string,
  set: Record<string, string>,
  keep: Record<string, string | null | undefined> = {},
): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries({ ...keep, ...set })) if (v) q.set(k, v);
  const s = q.toString();
  return s ? `${href}?${s}` : href;
}

/** The most text the public page prints of one version (decision 0056). Longer bills link out. */
export const TEXT_LIMIT = 200_000;

/**
 * `charStart` is the section's offset in the stored text, so a paragraph can carry its own. `body`
 * is cleaned of the printer's line-end hyphens (K-455), and `removed` holds the offsets in the
 * stored body of the characters taken out, so an offset in `body` maps back (storedOffset).
 */
export type TextSection = {
  ordinal: number;
  heading: string;
  body: string;
  charStart: number;
  removed?: number[];
  /** The stored statutes the section amends, repeals, recodifies, or adds to (K-168), linked from the text. */
  statutes?: SectionStatute[];
};

export type VersionText = { sections: TextSection[]; shownChars: number; totalChars: number };

/**
 * The sections of one version of `billId`, in order, up to `limit` characters of body. A section
 * that would pass the limit is cut at a paragraph break, so the page never shows half a line.
 * Null when the version is not this bill's or has no sections yet.
 */
export async function versionText(
  tx: Reader,
  billId: string,
  versionId: string,
  limit = TEXT_LIMIT,
): Promise<VersionText | null> {
  const { rows } = await tx.client.query<
    TextSection & { total: string; statutes: StatuteLink[] | null }
  >(
    `select s.ordinal, s.heading, s.body, s.char_start as "charStart", (select sum(length(a.body)) from core.bill_version_sections a where a.version_id = $2) as total,
            ${SECTION_STATUTES_SQL} as statutes
       from core.bill_version_sections s
       join core.bill_versions v on v.id = s.version_id and v.bill_id = $1
      where s.version_id = $2
        and s.char_start < $3
      order by s.ordinal`,
    [billId, versionId, limit],
  );
  if (rows.length === 0) return null;
  // The limit counts stored characters; each section is cleaned whole, so it cleans as it does on
  // the drafting page, and a cut at a stored paragraph break is the same break in the cleaned body.
  const clean = await cleanSections(tx.client, versionId, rows);
  const sections: TextSection[] = [];
  let shown = 0;
  for (const [i, r] of rows.entries()) {
    const c = clean[i]!;
    const own = (body: string): TextSection => ({
      ordinal: r.ordinal,
      heading: r.heading,
      body,
      charStart: r.charStart,
      ...(c.removed.length ? { removed: c.removed } : {}),
      ...(r.statutes?.length ? { statutes: statutePaths(r.statutes) } : {}),
    });
    if (shown + r.body.length <= limit) {
      sections.push(own(c.body));
      shown += r.body.length;
      continue;
    }
    const room = limit - shown;
    const cut = r.body.lastIndexOf("\n", room);
    // With no paragraph break in reach, a first section is cut at the limit so something shows.
    const end = cut > 0 ? cut : sections.length === 0 ? room : 0;
    if (end > 0) {
      sections.push(own(c.body.slice(0, shift(c.removed, end))));
      shown += end;
    }
    break;
  }
  return { sections, shownChars: shown, totalChars: Number(rows[0]!.total) };
}

/** The version to print: the one named in the address when it has text, else the newest with text. */
export function pickVersion(versions: Version[], id?: string | null): Version | null {
  const withText = versions.filter((v) => v.hasText);
  return withText.find((v) => v.id === id) ?? withText[withText.length - 1] ?? null;
}

/**
 * The version whose text the page asks the worker for (decision 0221): the one named in the address
 * when it is this bill's and has no text, else the newest version when it has none. Null when the
 * version the reader wants already has text.
 */
export function waitingVersion(versions: Version[], id?: string | null): Version | null {
  const named = versions.find((v) => v.id === id);
  if (named) return named.hasText ? null : named;
  const newest = versions[versions.length - 1];
  return newest && !newest.hasText ? newest : null;
}

/**
 * The pair of versions to compare: the `from` and `to` ids from the address when both are
 * versions of this bill with text, else the last two versions with text. Earlier comes first.
 */
export function pickPair(
  versions: Version[],
  from?: string | null,
  to?: string | null,
): [Version, Version] | null {
  const withText = versions.filter((v) => v.hasText);
  const a = withText.findIndex((v) => v.id === from);
  const b = withText.findIndex((v) => v.id === to);
  if (a >= 0 && b >= 0 && a !== b) {
    return a < b ? [withText[a]!, withText[b]!] : [withText[b]!, withText[a]!];
  }
  if (withText.length < 2) return null;
  return [withText[withText.length - 2]!, withText[withText.length - 1]!];
}
