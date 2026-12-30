// Full-text search of bill text (K-385, decision 0448). Public data only: callers pass a public
// transaction (readPublic, or a Reader from the shared helper in lib/db), so row-level security
// hides every app row.
//
// core.bill_text_search holds one tsvector per chunk of each live version's text (the text itself
// stays in R2), written by kestrel_ingest.text.search_index. A query is read with
// websearch_to_tsquery: words must all appear, a quoted phrase must appear in order, "or" and a
// leading "-" work as on a web search engine.
//
// One query stays fast on the Small database however common the words are (decisions 0448, 0482
// and 0487): the GIN index finds the matching chunks, the newest CANDIDATES of them, read from a
// window of the newest chunks, are ranked (ts_rank_cd, which rewards words close together), each
// bill keeps its best chunk, and the page is cut from those.
// The total is the bills among the candidates; `more` says the cap was reached, so the page can
// say "more than" rather than a count it did not make. Passages are cut afterwards, for the bills
// on the page only (textPassages).
import type { Reader } from "@/lib/data/bills";
import { BILL_PATH_SQL } from "@/lib/data/public";
import type { Stage } from "@/lib/stages";
import { versionJoins } from "@/lib/data/reflowRead";
import { cleanMarked, hyphenWords } from "@/lib/text/reflowView";

/**
 * The most matching chunks one search ranks: the newest by version date. Ranking reads each
 * candidate's stored tsvector (about four random pages cold), so this cap sets most of a cold
 * search's time: 100 keeps every measured search under 850 ms cold at production's read rate, where
 * 150 did not (decision 0487, owner's call of 2026-12-03). At least MAX_PAGE_SIZE, so a common word
 * fills a page.
 */
export const CANDIDATES = 100;
/**
 * The most chunks holding a phrase's words that one search checks for the phrase itself; each check
 * reads the stored tsvector, as ranking does. 150 passed 850 ms cold only some of the time (decision
 * 0487).
 */
export const PHRASE_CANDIDATES = 100;
/** Rows a page may hold. */
export const MAX_PAGE_SIZE = 25;
/** Longest query read, in characters; websearch_to_tsquery parses the rest of nothing. */
export const MAX_TEXT_QUERY = 200;

export type TextSearchOptions = {
  /** The reader's words, as typed: `child care`, `"metric tons"`, `fuel -aviation`. */
  q: string;
  /** A legislature's abbreviation ("wa", "us"); null for all. */
  abbr?: string | null;
  /** A session identifier of that legislature ("2025-2026"); ignored without `abbr`. */
  session?: string | null;
  /** Only bills at these stages; null or empty for all. */
  stages?: readonly Stage[] | null;
  /** "latest": each bill's newest version with text only. "all": every live version. */
  versions?: "latest" | "all";
  /** 1-based. */
  page?: number;
  pageSize?: number;
  /** The windows' first dates, read before (textWindows), for a search of every legislature. */
  since?: readonly (string | null)[];
};

export type TextHit = {
  billId: string;
  identifier: string;
  title: string;
  stage: Stage;
  abbr: string;
  stateName: string;
  session: string;
  path: string;
  /** The bill's best-matching version, and the chunk of its text that matched best. */
  versionId: string;
  versionLabel: string;
  versionDate: string | null;
  latest: boolean;
  charStart: number;
  charEnd: number;
  rank: number;
};

export type TextSearchResult = {
  hits: TextHit[];
  /** Bills found among the candidates. With `more`, there are more than this. */
  total: number;
  /** True when the search reached CANDIDATES matching chunks and stopped counting. */
  more: boolean;
  page: number;
  pageSize: number;
};

/** The query as the database will read it, or "" when nothing searchable is left. */
export function textQuery(q: string | null | undefined): string {
  if (!q) return "";
  // Control characters out, spaces collapsed, length capped; websearch_to_tsquery never raises a
  // syntax error, so no other cleaning is needed.
  return q
    .normalize("NFKC")
    .replace(/[\u0000-\u001f\u007f​-‍﻿]/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, MAX_TEXT_QUERY);
}

/**
 * The newest chunks (by version date) a search reads first, then twice as many, and so on; the whole
 * index last (decision 0482). A step is used when it holds the cap of matching chunks, and then it
 * holds exactly the newest matches the whole index would give, so the results are the same, but the
 * heap rows read are the matches inside the window, not every match.
 *
 * The first window is twice CANDIDATES, so the first or second answers a word in most chunks (even
 * with "latest only", about half of them), and the steps double up to 1,024 times CANDIDATES
 * (decision 0487). For a very common word the planner tests each window row's tsvector, so a window
 * much larger than the cap reads pages for nothing; with a stage filter, which no index serves, each
 * window row costs a heap page, so the steps grow by two rather than four.
 */
export const WINDOWS: readonly number[] = Array.from({ length: 10 }, (_, k) => 2 * CANDIDATES * 2 ** k);

/** The two caps; the bench (k424-bench.test.ts) passes others to measure them (decision 0487). */
export type Caps = { candidates: number; phrase: number };
const CAPS: Caps = { candidates: CANDIDATES, phrase: PHRASE_CANDIDATES };

// Every filter reads the index row alone (the bill's stage and session are copied there), so the
// newest matches are found before any other table is read. $1 is the query with each phrase
// loosened to its words (the GIN index answers it with no recheck); $2 is the query itself,
// checked only when it holds a phrase, on at most PHRASE_CANDIDATES rows. The rows are ranked
// against the query itself. $3 is the legislature's sessions (null for all), $4 "latest only",
// $5 the stages, $6 and $7 the page's offset and size.
//
// The newest `cap` matches come from the first window that holds `cap` of them (decision 0482).
// $8 holds each window's first date (PARSE_SQL reads them from an index: the date of the k-th
// newest chunk of the legislature, or of all, null when there are fewer). As constants in the
// plan, the dates and sessions let the planner join the GIN index's bitmap to the date index's (a
// BitmapAnd), so only the matches inside the window reach the heap. A window that holds `cap`
// matches holds the newest `cap` of all of them (every chunk outside it is older, and a chunk
// with no date sorts last), so the answer is the one the whole index gives. A step runs only when
// the one before falls short (a CASE reads its branches in order, and a materialized CTE runs
// when first read).
export function searchSql(phrase: boolean, windows: number = WINDOWS.length, caps: Caps = CAPS): string {
  const cap = phrase ? caps.phrase : caps.candidates;
  const step = (i: number | null) => `
       select t.version_id, t.chunk, t.bill_id, t.version_date
         from core.bill_text_search t
        where t.doc @@ $1::tsquery${i === null ? "" : `\n          and t.version_date >= ($8::date[])[${i + 1}]`}
          and ($3::uuid[] is null or t.session_id = any($3::uuid[]))
          and (not $4::boolean or t.latest)
          and (cardinality($5::text[]) = 0 or t.stage = any($5::text[]))
        order by t.version_date desc nulls last, t.version_id desc, t.chunk
        limit ${cap}`;
  const ks = [...Array.from({ length: windows }, (_, i) => i), null];
  const steps = ks.map((k, i) => `s${i} as materialized (${step(k)})`).join(",\n     ");
  const last = ks.length - 1;
  const pick =
    last === 0
      ? "pick as (select 0 as n)"
      : `pick as (select case ${ks
          .slice(0, last)
          .map((_, i) => `when (select count(*) from s${i}) >= ${cap} then ${i}`)
          .join(" ")} else ${last} end as n)`;
  const newest = ks.map((_, i) => `select * from s${i} where (select n from pick) = ${i}`).join("\n        union all ");
  // The phrase check reads each loose candidate's stored tsvector, so it runs on those rows only:
  // a lateral read of one row by its key, fenced by "offset 0" so the planner cannot turn it into
  // a join that checks every chunk (through the GIN index, or a scan with the check as a filter).
  const cand = phrase
    ? `loose as (${newest}),
     cand as (
       select l.* from loose l
        cross join lateral (
          select t.doc @@ $2::tsquery as hit from core.bill_text_search t
           where t.version_id = l.version_id and t.chunk = l.chunk offset 0) m
        where m.hit
        order by l.version_date desc nulls last, l.version_id desc, l.chunk
        limit ${caps.candidates})`
    : `cand as (${newest})`;
  return `
with ${steps},
     ${pick},
     ${cand},
     ranked as (
       select c.*, ts_rank_cd(t.doc, $2::tsquery, 1) as rank
         from cand c
         join core.bill_text_search t on t.version_id = c.version_id and t.chunk = c.chunk),
     best as (
       select distinct on (bill_id) bill_id, version_id, chunk, rank
         from ranked order by bill_id, rank desc, version_date desc nulls last, version_id desc, chunk),
     page as (select * from best order by rank desc, bill_id offset $6 limit $7)
select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title, b.stage,
       j.abbr, j.name as "stateName", s.identifier as session, ${BILL_PATH_SQL} as path,
       p.version_id as "versionId", v.version_label as "versionLabel", v.version_date::text as "versionDate",
       t.latest, t.char_start as "charStart", t.char_end as "charEnd", p.rank::float8 as rank,
       (select count(*) from best)::int as total,
       (select count(*) from cand) >= ${caps.candidates} as more
  from page p
  join core.bills b on b.id = p.bill_id
  join core.jurisdictions j on j.id = b.jurisdiction_id
  join core.sessions s on s.id = b.session_id
  join core.bill_versions v on v.id = p.version_id
  join core.bill_text_search t on t.version_id = p.version_id and t.chunk = p.chunk
 order by p.rank desc, p.bill_id`;
}

/**
 * The query parsed once: empty when it holds only stop words; `phrase` when it orders words.
 * `sessions` is the sessions of legislature $3 (and session $4), null with no $3. `since` is the
 * first date of each window of $2 chunks (decision 0482): the date of the k-th newest dated chunk
 * of those sessions, or of all, read backward from bill_text_search_session_date or
 * bill_text_search_date, or null when there are fewer.
 */
export const PARSE_SQL = `
with x as (select websearch_to_tsquery('english', $1) as q),
     ses as (select array(select s.id from core.sessions s join core.jurisdictions j on j.id = s.jurisdiction_id
                           where j.abbr = $3 and ($4::text is null or s.identifier = $4)) as ids),
     d as (select array(select w.version_date from core.bill_text_search w
                         where w.version_date is not null
                           and ($3::text is null or w.session_id = any((select ids from ses)::uuid[]))
                         order by w.version_date desc
                         limit (select max(k) from unnest($2::int[]) k)) as dates)
select x.q::text as q, numnode(x.q) as nodes, x.q::text ~ '<(-|[0-9]+)>' as phrase,
       regexp_replace(x.q::text, '<(-|[0-9]+)>', '&', 'g') as loose,
       case when $3::text is not null then (select ids from ses)::text[] end as sessions,
       array(select ((select dates from d))[w.k]::text
               from unnest($2::int[]) with ordinality w(k, o) order by w.o) as since
  from x`;

type Row = TextHit & { total: number; more: boolean };

/**
 * The first date of each window over every legislature. Finding them walks up to 102,400 index
 * entries (3 s cold in production, K-951), and they do not depend on the words, so a caller may keep
 * them. Old dates still give exact results: a window is used only when it holds the cap of matches,
 * and then it holds the newest of them, wherever its first date falls.
 */
export async function textWindows(client: Reader["client"]): Promise<(string | null)[]> {
  await client.query("set local statement_timeout = '8s'");
  const { rows } = await client.query<{ since: (string | null)[] }>(PARSE_SQL, ["bill", [...WINDOWS], null, null]);
  return rows[0]!.since;
}

/**
 * Bills whose text matches `q`, one row per bill (its best-matching version), best first, then by
 * bill id so a page never moves between requests. Words no bill text can hold (only stop words
 * such as "the") find nothing.
 */
export async function searchBillText(tx: Reader, options: TextSearchOptions): Promise<TextSearchResult> {
  const pageSize = Math.min(Math.max(1, Math.floor(options.pageSize ?? 20)), MAX_PAGE_SIZE);
  const page = Math.max(1, Math.floor(options.page ?? 1));
  const empty: TextSearchResult = { hits: [], total: 0, more: false, page, pageSize };
  const q = textQuery(options.q);
  if (!q) return empty;
  // A slow plan must not hold a Worker or a pooled connection (as searchAll). A sequential scan
  // would parse every stored tsvector to test a common word (500 ms on the sample, rising with the
  // table), where the GIN index reads only the matching rows' narrow columns, so the planner gets
  // no sequential scan of these reads. Testing a row's tsvector as a filter reads it from TOAST,
  // which the planner does not cost, so with a row at its default 0.01 it would read a large
  // window's rows and test each one rather than join the GIN index to the window (decision 0482,
  // measured); a fetched row costs 1 here, so the plans that fetch fewest rows win. A window's
  // heap pages are read with 64 requests in flight (effective_io_concurrency), not one at a time:
  // a third off a cold phrase search on the sample. The settings are local to the transaction
  // (rule 15), and all but the timeout are restored for the caller's later reads.
  await tx.client.query("set local statement_timeout = '5s'");
  await tx.client.query(
    "set local enable_seqscan = off; set local cpu_tuple_cost = 1; set local effective_io_concurrency = 64",
  );
  const restore = () =>
    tx.client.query(
      "set local enable_seqscan = on; set local cpu_tuple_cost to default; set local effective_io_concurrency to default",
    );
  // A failed read aborts the transaction, so the settings are restored only after a good one.
  const abbr = options.abbr ? options.abbr.toLowerCase() : null;
  const latest = (options.versions ?? "latest") === "latest";
  // Windows are read per legislature, so dates read for all of them serve only a national search.
  const since = !abbr && options.since?.length === WINDOWS.length ? options.since : null;
  const { rows: parsed } = await tx.client.query<{
    q: string;
    nodes: number;
    phrase: boolean;
    loose: string;
    sessions: string[] | null;
    since: (string | null)[];
  }>(PARSE_SQL, [q, since ? [1] : [...WINDOWS], abbr, abbr ? (options.session ?? null) : null]);
  const p = parsed[0];
  if (!p || p.nodes === 0) {
    await restore();
    return empty;
  }
  const { rows } = await tx.client.query<Row>(searchSql(p.phrase), [
    p.loose,
    p.q,
    p.sessions,
    latest,
    [...(options.stages ?? [])],
    (page - 1) * pageSize,
    pageSize,
    since ? [...since] : p.since,
  ]);
  await restore();
  if (rows.length === 0) {
    // A page past the end still reports the total.
    if (page === 1) return empty;
    const first = await searchBillText(tx, { ...options, page: 1, pageSize: 1 });
    return { ...empty, total: first.total, more: first.more };
  }
  const { total, more } = rows[0]!;
  return {
    hits: rows.map((r) => {
      const hit: Partial<Row> = { ...r };
      delete hit.total;
      delete hit.more;
      return hit as TextHit;
    }),
    total,
    more,
    page,
    pageSize,
  };
}

// --- Passages -------------------------------------------------------------------------------------

/**
 * The most characters of a version's text read to cut one passage: a whole chunk (4,000 words, about
 * 26,000 characters) in nearly every case. ts_headline parses about 15 MB a second on the local
 * database, so a page of MAX_PASSAGES costs at most about 70 ms of database time.
 */
export const PASSAGE_SCAN_CHARS = 40_000;
/** The longest passage returned, in UTF-8 bytes, marks included. */
export const PASSAGE_BYTES = 400;
/** Bills one request may cut passages for. */
export const MAX_PASSAGES = MAX_PAGE_SIZE;

/**
 * A passage: the words around the match, each matched word between START and STOP (control
 * characters no bill text holds, so the page can mark them safely). `clipped` when it was cut to
 * PASSAGE_BYTES and ends in "...".
 */
export type Passage = { text: string; clipped: boolean };
export const START = "\u0002";
export const STOP = "\u0003";
const MARKS = /[\u0002\u0003]/g;

const PASSAGE_SQL = `
with want as (
  select x.v as version_id, x.a as char_start, x.e as char_end
    from unnest($1::uuid[], $2::int[], $3::int[]) x(v, a, e)),
win as (
  select w.version_id,
         string_agg(substr(s.body, greatest(1, w.char_start - s.char_start + 1),
                           least(s.char_end, w.char_end) - greatest(s.char_start, w.char_start)),
                    E'\\n' order by s.ordinal) as body
    from want w
    join core.bill_version_sections s
      on s.version_id = w.version_id and s.char_end > w.char_start and s.char_start < w.char_end
   group by w.version_id)
select win.version_id as "versionId",
       ts_headline('english', left(win.body, ${PASSAGE_SCAN_CHARS}), websearch_to_tsquery('english', $4),
                   'StartSel=' || chr(2) || ', StopSel=' || chr(3) || ', MaxWords=30, MinWords=12, ' ||
                   'MaxFragments=1, FragmentDelimiter=" ... ", HighlightAll=false') as headline
  from win`;

/** Cut to at most `bytes` UTF-8 bytes at a word boundary, never inside a mark pair. */
export function clipBytes(text: string, bytes: number): { text: string; clipped: boolean } {
  const enc = new TextEncoder();
  if (enc.encode(text).length <= bytes) return { text, clipped: false };
  let out = "";
  let used = 0;
  for (const ch of text) {
    const n = enc.encode(ch).length;
    if (used + n > bytes - 3) break; // room for "..."
    out += ch;
    used += n;
  }
  const space = out.lastIndexOf(" ");
  if (space > out.length / 2) out = out.slice(0, space);
  // A START with no STOP after it would mark the rest: close it.
  if (out.lastIndexOf(START) > out.lastIndexOf(STOP)) out += STOP;
  while (enc.encode(out).length > bytes - 3) out = out.slice(0, -2) + (out.endsWith(STOP) ? STOP : "");
  return { text: out, clipped: true };
}

/**
 * The matched words in context for each hit on the page, from the stored text the bill text page
 * prints (core.bill_version_sections, the clean text by character range). Each hit's window is its
 * best chunk, at most PASSAGE_SCAN_CHARS characters, so one request reads and parses at most
 * MAX_PASSAGES windows. A passage is at most PASSAGE_BYTES bytes. A version whose window holds no
 * match (or has no stored sections) gets null: the page shows no passage rather than a wrong one.
 */
export async function textPassages(
  tx: Reader,
  q: string,
  hits: readonly Pick<TextHit, "versionId" | "charStart" | "charEnd">[],
): Promise<Map<string, Passage | null>> {
  const out = new Map<string, Passage | null>();
  const query = textQuery(q);
  const chosen = hits.slice(0, MAX_PASSAGES);
  for (const h of chosen) out.set(h.versionId, null);
  if (!query || chosen.length === 0) return out;
  const { rows } = await tx.client.query<{ versionId: string; headline: string }>(PASSAGE_SQL, [
    chosen.map((h) => h.versionId),
    chosen.map((h) => h.charStart),
    chosen.map((h) => Math.min(h.charEnd, h.charStart + PASSAGE_SCAN_CHARS)),
    query,
  ]);
  const windows = new Map(chosen.map((h) => [h.versionId, h]));
  for (const r of rows) {
    // With no match, ts_headline returns the window's first words unmarked: no passage.
    if (!r.headline.includes(START)) continue;
    // Without the printer's line-end hyphens, as the text page prints it (K-455, decision 0513).
    // The marks stay on the characters they marked; only a passage holding a hyphenated word reads
    // the sections of its window that hold it.
    const words = hyphenWords(r.headline.replace(MARKS, ""));
    const w = windows.get(r.versionId);
    const joins =
      words.length > 0 && w
        ? await versionJoins(tx.client, r.versionId, words, {
            from: w.charStart,
            to: Math.min(w.charEnd, w.charStart + PASSAGE_SCAN_CHARS),
          })
        : [];
    const flat = cleanMarked(r.headline, joins, START + STOP).replace(/\s+/g, " ").trim();
    const { text, clipped } = clipBytes(flat, PASSAGE_BYTES);
    out.set(r.versionId, { text: clipped ? `${text}...` : text, clipped });
  }
  return out;
}
