// Current state law (K-168, decision 0599): the Revised Code of Washington, read weekly from the
// Code Reviser into core.statute_nodes (the title, chapter, and section tree) and core.statutes
// (each section's text, one row per as-of date), and core.statute_bill_links (the bill sections
// that change each statute). The normalizer writes all three; the web app only reads them, on a
// public read-only connection.
import type { ClientBase } from "pg";
import { billAfter } from "@/lib/paging";

// The bill's public address, as lib/data/public.ts's BILL_PATH_SQL builds it; kept here so the
// bill text page's import of this module pulls in nothing else.
const BILL_PATH_SQL = `'/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number`;

const SMALL_WORDS = new Set([
  "a",
  "an",
  "and",
  "as",
  "at",
  "by",
  "for",
  "in",
  "of",
  "on",
  "or",
  "the",
  "to",
  "with",
]);
// A well-formed Roman numeral only, so a word made of the same letters ("CIVIL", "LIVID") is still
// a word (K-616). A trailing comma, colon, or semicolon does not stop a numeral being one.
const ROMAN =
  /^(?=[IVXLCDM])M{0,4}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})[,;:]?$/;

/**
 * A stored code heading as a page shows it: an all-caps heading becomes title case, while a
 * mixed-case one stays exactly as stored (audit 2026-12-06, finding 25). "RCW" and roman
 * numerals keep their capitals; a token with a figure or a full stop ("49.46", "U.S.C.") is left
 * alone.
 */
export function displayHeading(heading: string | null): string | null {
  if (!heading) return heading;
  const text = heading.replace(/\.$/, "");
  // A heading whose leading title is ALL-CAPS followed by a mixed-case parenthetical note
  // (e.g. "CORPORATIONS AND ASSOCIATIONS (PROFIT) (Business Corporation Act: See Title 23B RCW)")
  // converts the leading all-caps title while leaving the mixed-case note intact.
  const split = /^(.+?)(\s*\([^)]*[a-z][^)]*\)\s*)$/.exec(text);
  const head = split ? split[1]! : text;
  const tail = split ? split[2]! : "";
  if (head !== head.toUpperCase() || !/[A-Z]/.test(head)) return heading;
  const formatted = head
    .split(/(\s+)/)
    .map((word, i) => {
      if (!/\S/.test(word)) return word;
      if (
        /^(RCW|US|USA|LLC|LLP|PLLC|UCC|USC|IRS|EPA|ADA)$/.test(word.replace(/[^A-Z]/g, "")) ||
        ROMAN.test(word) ||
        /\d/.test(word) ||
        word.includes(".")
      )
        return word;
      const lower = word.toLowerCase();
      if (i > 0 && SMALL_WORDS.has(lower)) return lower;
      return lower.replace(/[a-z]/, (letter) => letter.toUpperCase());
    })
    .join("");
  return formatted + tail;
}

// A session law as the Code Reviser writes it in a section's history: "2025 c 417 s 1311",
// "1971 ex.s. c 288 s 20", "2019 c 236 s 2". One section's history joins every version's list
// with a newline, so the same law can appear twice (audit 2026-12-06, finding 26).
const SESSION_LAW =
  /(?:19|20)\d{2}(?:\s+\d+(?:st|nd|rd|th))?(?:\s+ex\.?\s*s\.?)?\s+c\s+\d+\s+s\s+[0-9A-Za-z.-]+/g;

/**
 * The distinct session laws in a stored history, in the source's order. Two versions of one
 * section repeat earlier laws; the field prints each once, separated by a semicolon.
 */
export function historyRefs(history: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of history.split(/[;\n]+/)) {
    const segment = raw.trim().replace(/^[.,\s]+|[.,\s]+$/g, "");
    if (!segment) continue;
    const refs = segment.match(SESSION_LAW) ?? [];
    // A segment that is only years with no semicolon between them ("… c 288 s 20 2026 c 260
    // s 111") carries more than one law: split it at each year.
    const parts =
      refs.length > 1 && /^(?:19|20)\d{2}/.test(segment) ? refs : [segment];
    for (const part of parts) {
      const key = part.toLowerCase().replace(/\s+/g, " ");
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(part);
    }
  }
  return out;
}

/** A stored history with each session law once, on one line. */
export function dedupeHistory(history: string): string {
  return historyRefs(history).join("; ");
}

/** An "RCW nn.nn.nnn" cite inside a section's text, as the page writes it. */
const RCW_IN_TEXT = /RCW\s+\d{1,3}[A-Z]?(?:\.\d{1,3}[A-Z]?){1,2}/g;

/** The RCW cites a section's text names, in the order they appear, each once. */
export function citesInText(body: string): string[] {
  return [
    ...new Set(
      (body.match(RCW_IN_TEXT) ?? []).map((cite) => cite.replace(/\s+/g, " ")),
    ),
  ];
}

/** One code as the web serves it: the loader's registry entry, read from core.statute_codes. */
export type Code = {
  abbr: string;
  name: string;
  short: string;
  prefix: string;
  jurisdictionId: string;
  source: string;
  timeZone: string;
  /** The official reading site, for an empty state. */
  homeUrl: string;
  /** The first segment of a page's cite slug: "RCW-49.46.020", "WV-1-1-1". */
  slugPrefix: string;
};

/**
 * The two codes whose pages are built in and always present. Every other code comes from
 * core.statute_codes, which the normalizer writes when a state's load finishes (K-652), so a
 * newly loaded state needs no web change.
 */
export const BUILTIN_CODES: Readonly<Record<string, Code>> = {
  wa: {
    abbr: "wa",
    name: "Revised Code of Washington",
    short: "RCW",
    prefix: "RCW",
    jurisdictionId: "ocd-jurisdiction/country:us/state:wa/government",
    source: "wa-rcw",
    timeZone: "America/Los_Angeles",
    homeUrl: "https://app.leg.wa.gov/rcw/",
    slugPrefix: "RCW",
  },
  us: {
    abbr: "us",
    name: "United States Code",
    short: "U.S. Code",
    prefix: "U.S.C.",
    jurisdictionId: "ocd-jurisdiction/country:us/government",
    source: "us-code",
    timeZone: "America/New_York",
    homeUrl: "https://uscode.house.gov/",
    slugPrefix: "US",
  },
};

/** Every code this worker knows: the built-ins plus the loaded rows. */
export const CODES: Record<string, Code> = { ...BUILTIN_CODES };

export function codeFor(abbr: string): Code | null {
  return Object.hasOwn(CODES, abbr) ? CODES[abbr]! : null;
}

/** The page segment after a code's slug prefix: a cite's last space-separated term. */
export function citeTail(cite: string): string {
  const at = cite.lastIndexOf(" ");
  return at < 0 ? cite : cite.slice(at + 1);
}

// The state address (K-751, decision 0717): a reversible encoding of the whole cite, so every
// stored cite has its own address. The cite is escaped into a path segment made of letters,
// figures, ".", "-", and "_" for a space. Every other byte becomes "~" and two hex digits, so the
// segment holds no "%" and needs no URL decoding: Next.js decodes a route parameter once, and a
// segment with no "%" is unchanged by that and by `decodeURIComponent`, which is why a cite with
// "%" or "_" still round-trips exactly.
//
// The segment starts with "+", so an old tail address (a plain last word) never looks new. The
// code's own prefix stays in the cite on purpose: `statutePath` must give the same address on a
// law page (which reads core.statute_codes) and on a bill's text page (which does not), so the
// address may not depend on a code row. Keeping the whole cite does that, and it is still readable
// because the cite itself names the code.
const MARK_NEW = "+";
const ESCAPE = "~";

function hexByte(byte: number): string {
  return byte.toString(16).toUpperCase().padStart(2, "0");
}

/** A cite's text as a path-safe segment made only of [A-Za-z0-9._~], with "_" for a space. */
function encodeCiteText(text: string): string {
  let out = "";
  for (const byte of new TextEncoder().encode(text)) {
    if (byte === 0x20) out += "_";
    else if (
      (byte >= 0x30 && byte <= 0x39) || // 0-9
      (byte >= 0x41 && byte <= 0x5a) || // A-Z
      (byte >= 0x61 && byte <= 0x7a) || // a-z
      byte === 0x2d || // -
      byte === 0x2e // .
    )
      out += String.fromCharCode(byte);
    else out += ESCAPE + hexByte(byte);
  }
  return out;
}

/** The cite `text` encodes, or null for a malformed escape. */
function decodeCiteText(text: string): string | null {
  const bytes: number[] = [];
  for (let i = 0; i < text.length; i++) {
    const char = text[i]!;
    if (char === "_") {
      bytes.push(0x20);
      continue;
    }
    if (char === ESCAPE) {
      const hex = text.slice(i + 1, i + 3);
      if (!/^[0-9A-Fa-f]{2}$/.test(hex)) return null;
      bytes.push(Number.parseInt(hex, 16));
      i += 2;
      continue;
    }
    const code = char.codePointAt(0)!;
    if (code < 0x80) bytes.push(code);
    else bytes.push(...new TextEncoder().encode(char));
  }
  return new TextDecoder().decode(Uint8Array.from(bytes));
}

/**
 * The path segment for a state's cite, after its slug prefix (K-751): "+" and the whole cite,
 * escaped. "Cal. Bus. & Prof. Code § 1" becomes "+Cal._Bus._~26_Prof._Code_~C2~A7_1". Washington
 * and the U.S. Code do not use this.
 */
function citeSegment(cite: string): string {
  return MARK_NEW + encodeCiteText(cite);
}

/**
 * The cite a state's new-style address carries whole (K-1052), read without the database, or null
 * for an old address, whose cite must be looked up (`resolveCite`).
 */
export function citeInAddress(code: Code, slug: string): string | null {
  if (!isNewCiteSegment(code.abbr, slug)) return null;
  const segment = decodeURIComponent(slug).slice(code.slugPrefix.length + 1);
  return citeFromSegment(segment);
}

/** The cite a state's new-style segment names, or null when it holds no new-style marker. */
function citeFromSegment(segment: string): string | null {
  if (segment[0] !== MARK_NEW) return null;
  return decodeCiteText(segment.slice(1));
}

const PART = String.raw`\d{1,3}[A-Z]?`;
const SLUG = new RegExp(
  String.raw`^RCW-(${PART}(?:\.${PART}(?:\.\d{1,5}[0-9A-Z]{0,3})?)?)$`,
);
// A U.S. Code cite as the store writes it: "42 U.S.C.", "42 U.S.C. 1983", "42 U.S.C. ch. 21",
// "1 U.S.C. subtitle I" (the store's PREFIX map writes "subtitle" without a dot).
const US_CITE =
  /^(\d{1,3}[A-Z]? U\.S\.C\.(?: (?:(?:subtitle|(?:subch|subpt|subdiv|ch|pt|div|art)\.) )?[0-9A-Za-z][0-9A-Za-z.\u2013\u2014-]*)?)$/;

/** "RCW-49.46.020" (any case) to the stored cite "RCW 49.46.020", or null for anything else. */
export function citeParam(slug: string): string | null {
  return citeParamFor("wa", slug);
}

/**
 * The stored cite in a Washington or U.S. Code path segment, or null. Their addresses predate
 * the generic state path and stay byte for byte what they were.
 */
export function citeParamFor(abbr: string, slug: string): string | null {
  let decoded: string;
  try {
    decoded = decodeURIComponent(slug);
  } catch {
    return null;
  }
  if (abbr === "us") {
    const m = US_CITE.exec(decoded);
    return m ? m[1]! : null;
  }
  if (abbr !== "wa") return null;
  const m = SLUG.exec(decoded.toUpperCase());
  return m ? `RCW ${m[1]}` : null;
}

/**
 * The stored cite a state's path segment names, from the database (K-652, K-751).
 *
 * A new-style segment (decision 0717) encodes the whole cite after `<SLUG_PREFIX>-`, so its "+"
 * marker says how to rebuild it and one exact `(jurisdiction_id, cite)` lookup on
 * `statute_nodes_jurisdiction_id_cite_key` returns the node. No scan of the state's nodes.
 *
 * An old segment (`<SLUG_PREFIX>-<cite tail>`) has no marker. It keeps the tail lookup of K-713,
 * decision 0693: the loader wrote the cite's last word, so the lookup reads index
 * `statute_nodes_cite_tail`, on (jurisdiction_id, `split_part(cite, ' ', -1)`), for live nodes.
 * Matching the right-hand end of the cite (`right(...)`) uses no index, so the tail condition on
 * the index's expression narrows the rows before it. A new-style segment that finds no cite also
 * falls back to this, so an old address still resolves and its page can redirect to the new one.
 */
export async function resolveCite(
  client: ClientBase,
  code: Code,
  slug: string,
): Promise<string | null> {
  if (code.abbr === "wa" || code.abbr === "us")
    return citeParamFor(code.abbr, slug);
  let decoded: string;
  try {
    decoded = decodeURIComponent(slug);
  } catch {
    return null;
  }
  if (decoded.length > 200) return null;
  const prefix = `${code.slugPrefix}-`;
  if (decoded.slice(0, prefix.length).toLowerCase() !== prefix.toLowerCase())
    return null;
  const tail = decoded.slice(prefix.length);
  if (!tail) return null;
  const named = citeFromSegment(tail);
  if (named !== null) {
    // One exact probe of the unique (jurisdiction_id, cite) index. A removed node still resolves:
    // its page explains that the source no longer lists it.
    const { rows } = await client.query<{ cite: string }>(
      `select cite from core.statute_nodes
        where jurisdiction_id = $1 and cite = $2`,
      [code.jurisdictionId, named],
    );
    if (rows[0]) return rows[0].cite;
  }
  const { rows } = await client.query<{ cite: string }>(
    `select cite from core.statute_nodes
      where jurisdiction_id = $1 and removed_at is null
        and split_part(cite, ' ', -1) = split_part($2, ' ', -1)
        and (cite = $2 or right(cite, length($2) + 1) = ' ' || $2)
      order by (cite = $2) desc, length(cite), cite
      limit 1`,
    [code.jurisdictionId, tail],
  );
  return rows[0]?.cite ?? null;
}

/**
 * Whether a state's path segment already carries the whole cite (K-751, decision 0717), so a page
 * opened at it is the part's own address and must not redirect. Washington and the U.S. Code are
 * always their own address. A malformed segment or a different slug prefix is not.
 */
export function isNewCiteSegment(abbr: string, slug: string): boolean {
  if (abbr === "wa" || abbr === "us") return true;
  let decoded: string;
  try {
    decoded = decodeURIComponent(slug);
  } catch {
    return false;
  }
  const prefix = `${codeFor(abbr)?.slugPrefix ?? abbr.toUpperCase()}-`;
  if (decoded.slice(0, prefix.length).toLowerCase() !== prefix.toLowerCase())
    return false;
  return decoded.slice(prefix.length).startsWith(MARK_NEW);
}

/**
 * The page of a stored cite: "RCW 49.46.020" to "/law/wa/RCW-49.46.020". Washington and the
 * U.S. Code keep their addresses byte for byte. A state's cite is encoded in full (K-751,
 * decision 0717), so two cites that share a last word no longer share an address.
 */
export function statutePath(abbr: string, cite: string, slugPrefix?: string): string {
  if (abbr === "us") return `/law/us/${encodeURIComponent(cite)}`;
  if (abbr === "wa") return `/law/wa/${cite.replace(/^RCW /, "RCW-")}`;
  const prefix = slugPrefix ?? codeFor(abbr)?.slugPrefix ?? abbr.toUpperCase();
  return `/law/${abbr}/${prefix}-${citeSegment(cite)}`;
}

export type Level =
  | "title"
  | "subtitle"
  | "division"
  | "part"
  | "subpart"
  | "chapter"
  | "subchapter"
  | "article"
  | "subdivision"
  | "section";

export type StatuteNode = {
  cite: string;
  level: Level;
  parentCite: string | null;
  heading: string | null;
  officialUrl: string;
  removed: boolean;
  /** Distance from the title, 0 for a title (K-561). */
  depth: number;
  /** Sections beneath a structural node; 0 on a section (K-561). */
  sectionCount: number;
  /**
   * Set by `statuteNode` on the node asked for, not on its parents nor on listed rows: true when
   * the source lists no live node under it. It is read with the node, not taken from
   * `child_count`, which is 0 on every node of a code not yet filled (K-713, decision 0693).
   */
  leaf?: boolean | null;
};

export type ChildNode = StatuteNode & {
  /** The direct children the source lists today. */
  children: number;
  /** Bills in the chosen session that change the node itself or any section under it. */
  bills: number;
  /** When the bill activity was computed, or null when no activity row exists. */
  activityAt: Date | null;
};

export type StatuteText = {
  title: string | null;
  body: string;
  history: string | null;
  notes: string | null;
  asOf: string;
  url: string;
  firstSeenAt: Date;
};

export type StatuteBill = {
  billId: string;
  identifier: string;
  title: string;
  session: string;
  path: string;
  /** What the bill's sections do to the statute, in a fixed order. */
  kinds: string[];
  /** The stored statute cites this bill's sections change. */
  cites: string[];
  /** The newest version that changes it, and its first such section there. */
  versionId: string;
  versionLabel: string;
  sectionOrdinal: number;
  heading: string;
  lastActionOn: string | null;
  stage: string;
};

export type Read = { adapter: string; asOf: Date | null };

/** When the code was last read in full or in part: the newest finished run of its source. */
export async function codeRead(client: ClientBase, code: Code): Promise<Read> {
  const { rows } = await client.query<{ asOf: Date | null }>(
    `select max(finished_at) as "asOf" from ingest.runs
      where adapter = $1 and jurisdiction_id = $2 and status in ('succeeded', 'partial')`,
    [code.source, code.jurisdictionId],
  );
  return { adapter: code.source, asOf: rows[0]?.asOf ?? null };
}

export type StatuteSessionRow = {
  id: string;
  identifier: string;
  name: string;
  startDate: string | null;
  /** The code has rows in core.statute_activity for this session. */
  activity: boolean;
  /** The jurisdiction's newest session, even when it has no activity yet. */
  newest: boolean;
};

/**
 * The sessions a code's pages offer: every session with a `core.statute_activity` row for this
 * code, plus the jurisdiction's newest session. Newest first. The newest session in December is
 * the next biennium with only prefiled bills, so it has no activity rows yet.
 */
export async function statuteSessions(
  client: ClientBase,
  code: Code,
): Promise<StatuteSessionRow[]> {
  const { rows } = await client.query<StatuteSessionRow>(
    `with newest as (
       select id from core.sessions
        where jurisdiction_id = $1 and kind in ('biennium', 'congress', 'regular') and parent_id is null
        order by coalesce(start_date, case when identifier ~ '^[0-9]{4}' then make_date(left(identifier, 4)::int, 1, 1) end)
                 desc nulls last, identifier desc
        limit 1),
     activity as (
       select distinct session_id from core.statute_activity where jurisdiction_id = $1)
     select s.id, s.identifier, s.name, s.start_date as "startDate",
            a.session_id is not null as activity,
            s.id = (select id from newest) as newest
       from core.sessions s
       left join activity a on a.session_id = s.id
      where s.jurisdiction_id = $1 and s.kind in ('biennium', 'congress', 'regular') and s.parent_id is null
        and (a.session_id is not null or s.id = (select id from newest))
      order by coalesce(s.start_date, case when s.identifier ~ '^[0-9]{4}' then make_date(left(s.identifier, 4)::int, 1, 1) end)
               desc nulls last, s.identifier desc`,
    [code.jurisdictionId],
  );
  return rows;
}

const NODE = `n.cite, n.level, n.parent_cite as "parentCite", n.heading, n.official_url as "officialUrl",
  n.removed_at is not null as removed, n.depth, n.section_count as "sectionCount"`;

/** The node and its parents, title first, or null when the code does not list it. */
export async function statuteNode(
  client: ClientBase,
  code: Code,
  cite: string,
): Promise<StatuteNode[] | null> {
  const { rows } = await client.query<StatuteNode>(
    `with recursive up as (
       select n.*, 0 as hops from core.statute_nodes n where n.jurisdiction_id = $1 and n.cite = $2
       union all
       select p.*, up.hops + 1 from core.statute_nodes p
         join up on p.jurisdiction_id = up.jurisdiction_id and p.cite = up.parent_cite
        where up.hops < 10)
     select ${NODE},
            -- One probe of statute_nodes_children for the asked-for node only (K-713).
            case when n.hops = 0 then not exists (
              select from core.statute_nodes c
               where c.jurisdiction_id = n.jurisdiction_id and c.parent_cite = n.cite
                 and c.removed_at is null)
            end as leaf
       from up n order by hops desc`,
    [code.jurisdictionId, cite],
  );
  return rows.length ? rows : null;
}

/**
 * The listed nodes (`kids`, a select of core.statute_nodes rows aliased `n`, with `$1` the
 * jurisdiction) and each one's number of live children, as CTEs `kids` and `live` and the column
 * expression `CHILDREN` (K-709, decision 0690).
 *
 * The loader stores each node's count in `child_count` at every load's finish, so a page reads it
 * and counts nothing (rule 25). A code loaded before that has every count at 0 until
 * `statutes child-counts` fills it; for such a code the counts are made here as before, so the page
 * stays right. Which way to go is decided once per query, not per row: `filled` asks whether any
 * of the code's roots has a stored count, an index probe on its few roots (a filled code's whole
 * tree is counted in one statement, so one root with a count means every node has its count).
 * When filled, `live` is never run (its one-time filter is false); when not, it counts the listed
 * nodes' children in one index scan of `statute_nodes_children` (`parent_cite = any(array)`),
 * grouped, never one subquery per row and never a scan of the code's every node.
 */
function withChildCounts(kids: string): string {
  return `with kids as (${kids}),
     filled as (
       select exists (
         select from core.statute_nodes r
          where r.jurisdiction_id = $1 and r.parent_cite is null and r.child_count > 0) as yes),
     live as (
       select c.parent_cite as cite, count(*)::int as n
         from core.statute_nodes c
        where c.jurisdiction_id = $1 and c.removed_at is null
          and c.parent_cite = any (array(select cite from kids))
          and not (select yes from filled)
        group by c.parent_cite)`;
}

/**
 * The filter for a node's direct children, as `n`. `parent_cite is not distinct from $2` cannot use
 * statute_nodes_children, so the roots of a large code (California, Texas) read every node and ran
 * past the 2 s statement timeout. `$2` stays in the roots' filter so the query keeps one shape.
 */
function parentIs(parent: StatuteNode | null): string {
  return parent === null
    ? `n.parent_cite is null and $2::text is null`
    : `n.parent_cite = $2`;
}

const CHILDREN = `(case when (select yes from filled) then n.child_count else coalesce(lc.n, 0) end)::int as children`;
const CHILDREN_JOIN = `left join live lc on lc.cite = n.cite`;

/**
 * The direct children of one node (`parent` null for the roots), in code order, with the number
 * of children and how many bills change each. With a session id the count comes from
 * core.statute_activity (rule 25: no aggregation of the links on a page open); without one, the
 * older all-session count from the links is kept for callers that ask for it. Removed nodes are
 * left out.
 */
export async function statuteChildren(
  client: ClientBase,
  code: Code,
  parent: StatuteNode | null,
  sessionId: string | null = null,
): Promise<ChildNode[]> {
  const kids = `select n.* from core.statute_nodes n
                 where n.jurisdiction_id = $1 and ${parentIs(parent)} and n.removed_at is null`;
  if (sessionId) {
    const { rows } = await client.query<ChildNode>(
      `${withChildCounts(kids)}
       select ${NODE}, ${CHILDREN},
              coalesce(a.bills, 0) as bills,
              a.computed_at as "activityAt"
         from kids n
         ${CHILDREN_JOIN}
         left join core.statute_activity a
           on a.jurisdiction_id = n.jurisdiction_id and a.cite = n.cite and a.session_id = $3
        order by n.sort_key`,
      [code.jurisdictionId, parent?.cite ?? null, sessionId],
    );
    return rows;
  }
  // The older path: the cite part a link rolls up to at the child's level, one pass over the links
  // under the parent. Kept for callers that want every session; the law pages pass a session. It
  // counts only the RCW's dotted cites; another code reads its counts from the activity table.
  const parts = parent === null ? 1 : parent.level === "title" ? 2 : 3;
  const { rows } = await client.query<ChildNode>(
    `${withChildCounts(kids)},
     counts as (
       select array_to_string((string_to_array(substr(l.cite, 5), '.'))[1:$3], '.') as key,
              count(distinct l.bill_id)::int as bills
         from core.statute_bill_links l
        where l.jurisdiction_id = $1 and ($2::text is null or l.cite like $2 || '.%')
        group by 1)
     select ${NODE}, ${CHILDREN},
            coalesce(k.bills, 0) as bills, null::timestamptz as "activityAt"
       from kids n
       ${CHILDREN_JOIN}
       left join counts k on 'RCW ' || k.key = n.cite
      order by n.sort_key`,
    [code.jurisdictionId, parent?.cite ?? null, parts],
  );
  return rows;
}

/** Direct children of up to 150 parent cites in one query, for instant Expand all (K-633). */
export async function statuteChildrenBatch(
  client: ClientBase,
  code: Code,
  parentCites: readonly string[],
  sessionId: string | null = null,
): Promise<ChildNode[]> {
  if (parentCites.length === 0) return [];
  const { rows } = await client.query<ChildNode>(
    `${withChildCounts(`select n.* from core.statute_nodes n
                          where n.jurisdiction_id = $1 and n.parent_cite = any($2::text[]) and n.removed_at is null`)}
     select ${NODE}, ${CHILDREN},
            coalesce(a.bills, 0) as bills,
            a.computed_at as "activityAt"
       from kids n
       ${CHILDREN_JOIN}
       left join core.statute_activity a
         on a.jurisdiction_id = n.jurisdiction_id and a.cite = n.cite and a.session_id = $3
      order by n.sort_key`,
    [code.jurisdictionId, [...parentCites], sessionId],
  );
  return rows;
}

export type SubTreeNode = StatuteNode & {
  /** Distance below the current node: 0 for its direct children. */
  distance: number;
  /** Bills in the chosen session that change the node or any section under it. */
  bills: number;
  activityAt: Date | null;
};

/**
 * The subtree below `parent`, `levels` deep and at most `limit` nodes, in code order, for the
 * icicle, outline, and web views. It reads core.statute_nodes and core.statute_activity only.
 *
 * A code can list 47,000 sections right under its chapters, and the page draws the first 700. So
 * the last level is read only up to `cut`, the last of the first `limit` rows found walking the
 * parents in order (K-988, decision 0879). No row past it can be among the first `limit`, whatever
 * order the parents' and children's keys are in.
 */
export async function statuteSubtree(
  client: ClientBase,
  code: Code,
  parent: StatuteNode | null,
  levels: number,
  sessionId: string | null,
  limit: number,
): Promise<{ rows: SubTreeNode[]; capped: boolean }> {
  const { rows } = await client.query<SubTreeNode>(
    `with recursive upper as (
       select n.id, n.cite, n.sort_key, 0 as distance
         from core.statute_nodes n
        where n.jurisdiction_id = $1 and ${parentIs(parent)} and n.removed_at is null
       union all
       select c.id, c.cite, c.sort_key, s.distance + 1
         from upper s
         join core.statute_nodes c on c.jurisdiction_id = $1 and c.parent_cite = s.cite
        where s.distance < $4 - 2 and c.removed_at is null),
     last_parents as materialized (
       select u.cite, u.sort_key from upper u where $4 > 1 and u.distance = $4 - 2 order by u.sort_key),
     cut as materialized (
       select max(f.sort_key) as sort_key
         from (select k.sort_key
                 from last_parents p
                cross join lateral (
                  select c.sort_key from core.statute_nodes c
                   where c.jurisdiction_id = $1 and c.parent_cite = p.cite and c.removed_at is null
                   order by c.sort_key limit $5) k
                limit $5) f),
     picked as materialized (
       select a.id, a.distance
         from (select u.id, u.cite, u.sort_key, u.distance from upper u
               union all
               select k.id, k.cite, k.sort_key, $4 - 1
                 from last_parents p
                cross join lateral (
                  select c.id, c.cite, c.sort_key from core.statute_nodes c
                   where c.jurisdiction_id = $1 and c.parent_cite = p.cite and c.removed_at is null
                     and c.sort_key <= (select cut.sort_key from cut)
                   order by c.sort_key, c.cite limit $5) k) a
        order by a.sort_key, a.cite
        limit $5)
     select n.cite, n.level, n.parent_cite as "parentCite", n.heading, n.official_url as "officialUrl",
            n.removed_at is not null as removed, n.depth, n.section_count as "sectionCount",
            p.distance, coalesce(a.bills, 0) as bills, a.computed_at as "activityAt"
       from picked p
       join core.statute_nodes n on n.id = p.id
       left join core.statute_activity a
         on a.jurisdiction_id = n.jurisdiction_id and a.cite = n.cite and a.session_id = $3
      order by n.sort_key, n.cite`,
    [
      code.jurisdictionId,
      parent?.cite ?? null,
      sessionId,
      Math.max(1, levels),
      Math.max(1, limit) + 1,
    ],
  );
  const capped = rows.length > limit;
  return { rows: capped ? rows.slice(0, limit) : rows, capped };
}

export type StatuteBillsQuery = { rows: StatuteBill[]; total: number };

const KIND_ORDER = ["amends", "repeals", "recodifies", "adds"];

/**
 * The links of a node with no subtree to walk (`l`, with `$2` its cite): its own, and any whose
 * cite extends it after a full stop or a space, as the walking form's LIKE rules match them.
 *
 * `like $2 || '.%'` cannot use an index under a generic plan, so it read every link of the state.
 * When the cite has no LIKE metacharacter (`%`, `_`, `\`), "starts with X." is exactly the byte
 * range [X., X/), and "starts with X " is [X , X!), which `~>=~` and `~<~` read from index
 * `statute_bill_links_cite_prefix` (text_pattern_ops, byte order whatever the collation; K-180).
 * A cite with a metacharacter keeps the LIKE form, whose wildcards a range would not match.
 */
function leafLinks(cite: string): string {
  if (/[%_\\]/.test(cite))
    return `(l.cite = $2 or l.cite like $2 || '.%' or l.cite like $2 || ' %')`;
  return `(l.cite = $2
           or (l.cite ~>=~ ($2 || '.') and l.cite ~<~ ($2 || '/'))
           or (l.cite ~>=~ ($2 || ' ') and l.cite ~<~ ($2 || '!')))`;
}

/**
 * Whether `cite` is the only live root of its code and the code's bill list
 * (`core.statute_code_bills`, K-694) has been built (K-758, decision 0721). A code with one root
 * has the same bills under that root as the whole code, but the root's links are every link of
 * the code: California's "Cal. Code" names 255,852 of them, and counting them through the
 * ancestors GIN index took 3.9 s in production. One probe decides it: `statute_nodes_children`
 * (`(jurisdiction_id, parent_cite, sort_key)`, so `parent_cite is null` reads the roots alone) and
 * the code-bills primary key, never the code's nodes. Until the bill list is built the root keeps
 * the walk, as a code whose child counts or ancestors are not filled does (decisions 0690, 0720).
 */
async function isOnlyLiveRoot(
  client: ClientBase,
  code: Code,
  cite: string,
): Promise<boolean> {
  const { rows } = await client.query<{ only: boolean }>(
    `select not exists (
       select from core.statute_nodes r
        where r.jurisdiction_id = $1 and r.parent_cite is null and r.removed_at is null
          and r.cite <> $2)
      and exists (
       select from core.statute_code_bills c where c.jurisdiction_id = $1) as only`,
    [code.jurisdictionId, cite],
  );
  return rows[0]?.only ?? false;
}

/**
 * The bills whose sections change `node`, newest action first, one row per bill. For a section:
 * the bills that amend, repeal, or recodify it. For a structural node: the bills that change any
 * section under it or add one to one of its children. A null node means the whole code. `total`
 * counts every such bill; `rows` holds at most `limit`.
 */
export async function statuteBills(
  client: ClientBase,
  code: Code,
  node: StatuteNode | null,
  limit = 200,
  sessionId: string | null = null,
  after: string | null = null,
  excludeSessionId: string | null = null,
): Promise<StatuteBillsQuery> {
  // A code's only live root holds the whole code's bills once the code's bill list is built, so it
  // reads them as the whole code does (K-758, decision 0721). The walking path would name every
  // link of the code at that root, and for California that count alone passed the 2 s statement
  // timeout. A removed node, a node under a parent, a code with several roots, and a code whose
  // bill list is not built yet keep the walking path.
  const onlyRoot =
    node !== null &&
    node.parentCite === null &&
    !node.removed &&
    (await isOnlyLiveRoot(client, code, node.cite));
  // `scope` is the node the walking path reads; null is the whole code, which a single-root code's
  // root is.
  const scope = onlyRoot ? null : node;
  const params = [
    code.jurisdictionId,
    scope?.cite ?? null,
    sessionId,
    excludeSessionId,
    after,
  ];
  // The count names the cursor's slot ($5) nowhere, so it is sent its own four values.
  const countParams = params.slice(0, 4);
  // A chapter's or title's bills change the sections beneath it. The RCW's dotted cites say so
  // in their text ("RCW 49.46" prefixes "RCW 49.46.020"); most codes' do not ("Cal. Code" is no
  // prefix of "Cal. Penal Code § 1", nor "5 U.S.C. ch. 6" of "5 U.S.C. 603"), so the tree names
  // the descendants.
  //
  // The walk starts only from a live node and follows only live children, so for a node with no
  // live child its subtree is the node itself, which `l.cite = $2` already matches, and for a
  // removed node it is empty. Such a node skips the walk (K-713, decision 0693). `leaf` is read
  // by `statuteNode` in the same request, a statement earlier; a node without it walks as before.
  //
  // Walking a big part read every node under it on each request: California's root holds 161,750
  // nodes and the page passed the 2 s statement timeout. The loader now stores each link's
  // ancestor cites, and a filled code's part reads its links with `ancestors @> array[$2]` on the
  // GIN index (K-756, decision 0720). Until the first rebuild after deploy every link's ancestors
  // is '{}', so the code is not filled and the walk still runs; one link with ancestors means the
  // fill ran, exactly as decision 0690 reads a code's child counts. The cite's own text prefix is
  // still read, by the indexed byte range of `leafLinks`, because a link to an unstored cite
  // ("RCW 49.99.999" under "RCW 49") has no node to name an ancestor and only the prefix finds it.
  //
  // The walking form is a union of three selects, one per arm, not one `where` that ORs them: next
  // to the hashed subplan Postgres cannot use the GIN index inside such an OR and filters every
  // link of the jurisdiction (California has 275,000). Each select reads its own index — the
  // ancestors GIN index, the cite byte range on `statute_bill_links_cite_prefix`, and the cite
  // btree `statute_bill_links_cite` for the walked subtree, which is empty once the code is filled.
  // `union`, not `union all`, matches a link named by more than one arm once, as the OR did.
  const walk = !(scope && (scope.removed || scope.leaf === true));
  let subtree = "";
  let matched: string;
  if (scope === null) {
    matched = `select l.* from core.statute_bill_links l
                where l.jurisdiction_id = $1`;
  } else if (walk) {
    // `filled` is a scalar subquery with its own order and limit, not `exists`: Postgres drops the
    // order and limit inside `exists` and read it as a sequential scan of every link until one of
    // the state's had ancestors, 1,380,000 rows and 2 s for California, so every unstored part's
    // page passed the statement timeout. In `statute_bill_links_cite` order it stops at the
    // state's first filled link: 0.2 ms for California (K-833, decision 0754). The answer is the
    // same; a code with no filled link reads its own links, not the table's.
    subtree = `with recursive subtree as (
      select n.cite from core.statute_nodes n
       where not coalesce((
               select true from core.statute_bill_links f
                where f.jurisdiction_id = $1 and f.ancestors <> '{}'
                order by f.jurisdiction_id, f.cite limit 1), false)
         and n.jurisdiction_id = $1 and n.cite = $2 and n.removed_at is null
      union all
      select c.cite from core.statute_nodes c
        join subtree on c.parent_cite = subtree.cite
       where c.jurisdiction_id = $1 and c.removed_at is null)`;
    // The ancestors arm compares `jurisdiction_id || ''`, so the planner filters the GIN index's
    // few rows by state instead of ANDing them with every link of the state from
    // `statute_bill_links_cite` (275,000 entries for California, 400 ms cold; decision 0754). A
    // cite names one state's node, so the filter rarely removes a row.
    matched = `(select l.* from core.statute_bill_links l
                where l.jurisdiction_id = $1 and ${leafLinks(scope.cite)}
               union
              select l.* from core.statute_bill_links l
               where (l.jurisdiction_id || '') = $1 and l.ancestors @> array[$2]
               union
              select l.* from core.statute_bill_links l
               where l.jurisdiction_id = $1 and l.cite in (select cite from subtree))`;
  } else {
    matched = `select l.* from core.statute_bill_links l
                where l.jurisdiction_id = $1 and ${leafLinks(scope.cite)}`;
  }
  const limitSql = Math.max(1, Math.min(limit, 500));
  // A large part's bills are stored in core.statute_part_bills, one row per bill, by the links
  // rebuild (K-780, decision 0736): Cal. Gov. Code counted 108,696 links for 5,119 bills in 1.24 s
  // and one cold load in eleven passed the 2 s statement timeout. The rows hold exactly the bills
  // of the links `matched` reads for a filled code (its ancestors and its cite's text prefix),
  // removed bills included, so the page joins core.bills and applies the same filters and order.
  // A part with rows reads them; a part with none (every part before the first rebuild after
  // deploy, and every part under the loader's threshold) reads its links as before. Like the
  // `filled` check of decisions 0690 and 0720, `stored` is decided once per statement by an
  // `exists` on the primary key, and each form sits behind a one-time filter, so only one runs.
  const stored = `stored as (
      select exists (select from core.statute_part_bills s
                      where s.jurisdiction_id = $1 and s.cite = $2) as yes)`;
  const partPrefix = scope ? leafLinks(scope.cite) : "false";
  const sessionFilter = `($3::uuid is null or b.session_id = $3)
            and ($4::uuid is null or b.session_id <> $4)`;
  // The whole code reads its bills from core.statute_code_bills, which the loader rebuilds with
  // the links: counting every link of a large code at request time passed the 2 s statement
  // timeout (Minnesota, 362,000 links; K-694, rule 25). `$2` is null on this path.
  const wholeCode = scope === null;
  const countSql = wholeCode
    ? `select count(*)::int as n
         from core.statute_code_bills c
         join core.bills b on b.id = c.bill_id and b.removed_at is null
        where c.jurisdiction_id = $1 and $2::text is null
          and ($3::uuid is null or b.session_id = $3)
          and ($4::uuid is null or b.session_id <> $4)`
    : walk
      ? `${subtree},
         ${stored}
         select case when (select yes from stored)
                     then (select count(*)
                             from core.statute_part_bills c
                             join core.bills b on b.id = c.bill_id and b.removed_at is null
                            where c.jurisdiction_id = $1 and c.cite = $2
                              and ${sessionFilter})
                     else (select count(distinct m.bill_id)
                             from (${matched}) m
                             join core.bills b on b.id = m.bill_id and b.removed_at is null
                            where ${sessionFilter})
                end::int as n`
      : `select count(distinct m.bill_id)::int as n
           from (${matched}) m
           join core.bills b on b.id = m.bill_id and b.removed_at is null
          where ($3::uuid is null or b.session_id = $3)
            and ($4::uuid is null or b.session_id <> $4)`;
  // The whole code's page walks the bills newest first, through bills_list_latest_session for one
  // session or bills_list_latest_jur for all of them, and keeps each bill on the code's list until
  // it has the page. Starting from the list instead read every listed bill to sort them (10,065 for
  // Texas, 30,755 for New York) and passed the 2 s statement timeout under load (K-714, decision
  // 0694). `coalesce(…, '-infinity') desc` is the index's form of `desc nulls last`.
  const billScope = sessionId
    ? "b.session_id = $3::uuid"
    : "b.jurisdiction_id = $1 and $3::uuid is null";
  const pickedSql = wholeCode
    ? `with picked as (
         select b.id from core.bills b
          where ${billScope} and b.removed_at is null and $2::text is null
            and ($4::uuid is null or b.session_id <> $4)
            and ($5::uuid is null or ${billAfter("b", 5, "latest")})
            and exists (select from core.statute_code_bills c
                         where c.jurisdiction_id = $1 and c.bill_id = b.id)
            -- A code with no listed bills (DC, Indiana) stops here instead of walking every bill.
            and exists (select from core.statute_code_bills c0 where c0.jurisdiction_id = $1)
          order by coalesce(b.last_action_on, '-infinity'::date) desc, b.identifier, b.id
          limit ${limitSql}),
       m as (select l.* from core.statute_bill_links l
               join picked p on p.id = l.bill_id
              where l.jurisdiction_id = $1)`
    : walk
      ? // A stored part picks its page from its rows, then reads only those bills' links under
        // the part: the same links `matched` names, through the bills index. An unstored part
        // picks from `matched` as before. Each pick and each set of links is behind its own
        // one-time filter, so the other form reads nothing.
        `${subtree},
       ${stored},
       live as (
         select l.* from (${matched}) l where not (select yes from stored)),
       stored_pick as (
         select b.id from core.statute_part_bills c
           join core.bills b on b.id = c.bill_id
          where (select yes from stored)
            and c.jurisdiction_id = $1 and c.cite = $2 and b.removed_at is null
            and ${sessionFilter}
            and ($5::uuid is null or ${billAfter("b", 5, "latest")})
          order by b.last_action_on desc nulls last, b.identifier, b.id
          limit ${limitSql}),
       live_pick as (
         select b.id from core.bills b
          where not (select yes from stored)
            and b.removed_at is null and ${sessionFilter}
            and exists (select from live where live.bill_id = b.id)
            and ($5::uuid is null or ${billAfter("b", 5, "latest")})
          order by b.last_action_on desc nulls last, b.identifier, b.id
          limit ${limitSql}),
       picked as (select id from stored_pick union all select id from live_pick),
       m as (
         select * from live
         union all
         select l.* from core.statute_bill_links l
           join stored_pick p on p.id = l.bill_id
          where l.jurisdiction_id = $1
            and (l.ancestors @> array[$2] or ${partPrefix}))`
      : `with
       m as (${matched}),
       picked as (
         select b.id from core.bills b
          where b.removed_at is null and ($3::uuid is null or b.session_id = $3)
            and ($4::uuid is null or b.session_id <> $4)
            and exists (select from m where m.bill_id = b.id)
            and ($5::uuid is null or ${billAfter("b", 5, "latest")})
          order by b.last_action_on desc nulls last, b.identifier, b.id
          limit ${limitSql})`;
  const [counted, listed] = await Promise.all([
    client.query<{ n: number }>(countSql, countParams),
    // Pick the page of bills first, then read sections for those bills alone: aggregating every
    // link's version and section before the limit took 1.5 s for the whole U.S. Code and failed the
    // 2 s statement timeout on a cold cache (K-593).
    client.query<
      StatuteBill & { kinds: string[] | null; cites: string[] | null }
    >(
      `${pickedSql}
       ${listedBillsSql()}
        order by b.last_action_on desc nulls last, b.identifier, b.id`,
      params,
    ),
  ]);
  const rows = listed.rows.map(shownBill);
  return { rows, total: counted.rows[0]?.n ?? 0 };
}

/** The rows of a list of bills that change the law, from the page's bills (`picked`) and their links (`m`). */
const listedBillsSql = (more = "") => `select b.id as "billId", b.identifier, b.title, s.identifier as session, ${BILL_PATH_SQL} as path,
         array_agg(distinct m.kind) as kinds,
         array_agg(distinct m.cite) as cites,
         (array_agg(v.version_label order by v.ordinal desc, x.ordinal))[1] as "versionLabel",
         (array_agg(x.heading order by v.ordinal desc, x.ordinal))[1] as heading,
         (array_agg(v.id::text order by v.ordinal desc, x.ordinal))[1] as "versionId",
         (array_agg(x.ordinal order by v.ordinal desc, x.ordinal))[1] as "sectionOrdinal",
         to_char(b.last_action_on, 'YYYY-MM-DD') as "lastActionOn", b.stage${more}
    from picked p
    join m on m.bill_id = p.id
    join core.bills b on b.id = p.id
    join core.sessions s on s.id = b.session_id
    join core.jurisdictions j on j.id = b.jurisdiction_id
    join core.bill_versions v on v.id = m.version_id
    join core.bill_version_sections x on x.id = m.section_id
   group by b.id, s.identifier, j.abbr`;

function shownBill(r: StatuteBill & { kinds: string[] | null; cites: string[] | null }): StatuteBill {
  return {
    ...r,
    kinds: [...(r.kinds ?? [])].sort((a, b) => KIND_ORDER.indexOf(a) - KIND_ORDER.indexOf(b)),
    cites: r.cites ?? [],
  };
}

/**
 * The newest bills that change any code (K-1232), newest action first. It walks every legislature's
 * bills from the newest through bills_list_latest and keeps those on their own code's list, so it
 * stops after the few bills the page needs: 229 bills read for a page of 50 on production.
 */
export async function newestCodeBills(client: ClientBase, limit: number, after: string | null = null): Promise<(StatuteBill & { abbr: string })[]> {
  const { rows } = await client.query<StatuteBill & { abbr: string; kinds: string[] | null; cites: string[] | null }>(
    `with picked as (
       select b.id, b.jurisdiction_id from core.bills b
        where b.removed_at is null
          and ($1::uuid is null or ${billAfter("b", 1, "latest")})
          and exists (select from core.statute_code_bills c
                       where c.jurisdiction_id = b.jurisdiction_id and c.bill_id = b.id)
        order by coalesce(b.last_action_on, '-infinity'::date) desc, b.identifier, b.id
        limit ${Math.max(1, Math.min(limit, 500))}),
     m as (select l.* from core.statute_bill_links l
             join picked p on p.id = l.bill_id and p.jurisdiction_id = l.jurisdiction_id)
     ${listedBillsSql(", j.abbr")}
     order by b.last_action_on desc nulls last, b.identifier, b.id`,
    [after],
  );
  return rows.map((r) => ({ ...shownBill(r), abbr: r.abbr }));
}

/** What `statuteBills` prints or orders by of a bill `b` and its session `s`. */
const BILL_SHOWN = `b.id, b.identifier, b.title, b.bill_type, b.base_number, b.stage, b.last_action_on, s.id, s.identifier`;

/**
 * One line that changes when anything `statuteBills` shows for a part with nothing under it does,
 * in any session (K-1052). It reads the part's own links, whether or not their bills stand, so it
 * sees a bill come back as well as go, and a link made again after its bill's text was replaced.
 * It walks the few rows of one cite's range on `statute_bill_links_cite_prefix`.
 */
export async function ownLinksStamp(client: ClientBase, code: Code, cite: string): Promise<string> {
  const { rows } = await client.query<{ stamp: string }>(
    `select count(*)::text || ' ' || coalesce(sum(hashtextextended(
              row(l.id, l.cite, l.kind, ${BILL_SHOWN}, b.removed_at is null, v.id, v.version_label, v.ordinal, x.heading, x.ordinal)::text, 0)), 0)::text as stamp
       from core.statute_bill_links l
       join core.bills b on b.id = l.bill_id
       join core.sessions s on s.id = b.session_id
       join core.bill_versions v on v.id = l.version_id
       join core.bill_version_sections x on x.id = l.section_id
      where l.jurisdiction_id = $1 and ${leafLinks(cite)}`,
    [code.jurisdictionId, cite],
  );
  return rows[0]!.stamp;
}

/**
 * The same for the bills listed on a larger part or on the code's page, by their ids. A bill that
 * is not listed is not seen here: `codeBillsStamp` tells of one that came back. For a list `cut` at
 * its limit it adds the legislature's newest change, because a bill left out could move into it.
 */
export async function listedBillsStamp(client: ClientBase, code: Code, ids: readonly string[], cut: boolean): Promise<string> {
  const { rows } = await client.query<{ stamp: string }>(
    `select count(*)::text || ' ' || coalesce(sum(hashtextextended(row(${BILL_SHOWN}, b.changed_at)::text, 0)), 0)::text || ' ' ||
            coalesce(case when $2 then (select max(j.changed_at)::text from core.bills j where j.jurisdiction_id = $3) end, '') as stamp
       from core.bills b join core.sessions s on s.id = b.session_id
      where b.id = any($1::uuid[]) and b.removed_at is null`,
    [ids, cut, code.jurisdictionId],
  );
  return rows[0]!.stamp;
}

/**
 * One line for the whole legislature that changes when a bill is removed or comes back, or when the
 * daily restage moves a last action or a stage, which leaves `changed_at` alone (decision 0273).
 * It reads the few removed bills through `bills_removed`, and the restage's newest run that moved one.
 */
export async function codeBillsStamp(client: ClientBase, code: Code): Promise<string> {
  const { rows } = await client.query<{ stamp: string }>(
    `select (select count(*)::text || ' ' || coalesce(sum(hashtextextended(b.id::text, 0)), 0)::text
               from core.bills b where b.removed_at is not null and b.jurisdiction_id = $1)
            || ' ' || coalesce((select max(r.finished_at)::text from ingest.runs r
                                 where r.adapter = 'restage' and r.jurisdiction_id = $1), '') as stamp`,
    [code.jurisdictionId],
  );
  return rows[0]!.stamp;
}

/** The section's text as Kestrel last read it, and the as-of dates of earlier texts. */
export async function statuteText(
  client: ClientBase,
  code: Code,
  cite: string,
): Promise<{ current: StatuteText | null; earlier: string[] }> {
  const { rows } = await client.query<StatuteText>(
    `select title, body, history, notes, to_char(as_of, 'YYYY-MM-DD') as "asOf", url, first_seen_at as "firstSeenAt"
       from core.statutes where jurisdiction_id = $1 and cite = $2 order by as_of desc limit 20`,
    [code.jurisdictionId, cite],
  );
  return {
    current: rows[0] ?? null,
    earlier: rows.slice(1).map((r) => r.asOf),
  };
}

export const KIND_LABELS: Record<string, string> = {
  amends: "Amends",
  repeals: "Repeals",
  recodifies: "Recodifies",
  adds: "Adds a section",
};

/** When the bill activity for a session was last computed, or null when it has not been. */
export async function statuteActivityAsOf(
  client: ClientBase,
  code: Code,
  sessionId: string | null,
): Promise<Date | null> {
  if (!sessionId) return null;
  const { rows } = await client.query<{ computedAt: Date | null }>(
    `select max(computed_at) as "computedAt" from core.statute_activity
      where jurisdiction_id = $1 and session_id = $2`,
    [code.jurisdictionId, sessionId],
  );
  return rows[0]?.computedAt ?? null;
}

export type ReferenceEdge = { from: string; to: string; count: number };

/**
 * Cross-references between the direct children of `parent`, rolled up to the child's level
 * (references to a section under a chapter count once for that chapter). Reads
 * core.statute_references only, and never more than `limit` edges.
 */
export async function statuteReferenceEdges(
  client: ClientBase,
  code: Code,
  parent: StatuteNode | null,
  limit = 500,
  // K-1052: a caller that keeps the answer must know a failure from "no references".
  { strict = false }: { strict?: boolean } = {},
): Promise<ReferenceEdge[]> {
  const cap = Math.max(1, Math.min(limit, 2000));
  try {
    if (parent === null) {
      // Hash-join on extracted root title key instead of a 3-way Nested Loop LIKE cross-join,
      // which timed out at 2s on the U.S. Code (54 titles x hundreds of thousands of refs).
      const { rows } = await client.query<ReferenceEdge>(
        `with roots as (
           select cite from core.statute_nodes
            where jurisdiction_id = $1 and parent_cite is null and removed_at is null
         ),
         keyed as (
           select
             case
               when r.from_cite like 'RCW %' then split_part(r.from_cite, '.', 1)
               when r.from_cite ~ '^[0-9A-Za-z]+ U\\.S\\.C\\.' then substring(r.from_cite from '^[0-9A-Za-z]+ U\\.S\\.C\\.')
               else split_part(r.from_cite, ' ', 1)
             end as fk,
             case
               when r.to_cite like 'RCW %' then split_part(r.to_cite, '.', 1)
               when r.to_cite ~ '^[0-9A-Za-z]+ U\\.S\\.C\\.' then substring(r.to_cite from '^[0-9A-Za-z]+ U\\.S\\.C\\.')
               else split_part(r.to_cite, ' ', 1)
             end as tk
             from core.statute_references r
            where r.jurisdiction_id = $1
         )
         select cf.cite as "from", ct.cite as "to", count(*)::int as count
           from keyed k
           join roots cf on cf.cite = k.fk
           join roots ct on ct.cite = k.tk
          where cf.cite <> ct.cite
          group by cf.cite, ct.cite
          order by count desc, cf.cite, ct.cite
          limit $2`,
        [code.jurisdictionId, cap],
      );
      return rows;
    }
    // A reference rolls up to the child whose cite is its cite, or a prefix of it ending just
    // before a full stop or a space. Joining every reference to every child with LIKE was
    // references x children x children: California's Government Code (21,699 children, 31,574
    // references) ran past 15 s, and these pages hit the 2 s statement timeout about 20 times an
    // hour. Instead each distinct cite lists its own such prefixes, only at lengths a child's cite
    // has, and looks each up in the children's cites gathered once as jsonb keys. A join to the
    // children would leave the plan to the children's row estimate, which is 1 for any parent:
    // Minnesota's ch. 609 (379 children) then rescanned every prefix per child, 29 s. With the key
    // set: 0.2 s for that chapter and 1.3 s cold for the Government Code, with the same edges
    // (K-833, decision 0754).
    const { rows } = await client.query<ReferenceEdge>(
      `with kids as (
         select jsonb_object_agg(cite, true) as s, min(length(cite)) as lo, max(length(cite)) as hi
           from core.statute_nodes
          where jurisdiction_id = $1 and parent_cite = $2 and removed_at is null),
       refs as materialized (
         select from_cite, to_cite from core.statute_references where jurisdiction_id = $1),
       cites as (select from_cite as c from refs union select to_cite from refs),
       owner as materialized (
         select x.c, p.p as kid
           from cites x
          cross join kids k
          cross join lateral (
            select x.c as p
             union all
            select left(x.c, i - 1)
              from generate_series(k.lo + 1, least(length(x.c), k.hi + 1)) i
             where substr(x.c, i, 1) in ('.', ' ')) p
          where length(x.c) >= k.lo and k.s ? p.p)
       select f.kid as "from", t.kid as "to", count(*)::int as count
         from refs r
         join owner f on f.c = r.from_cite
         join owner t on t.c = r.to_cite
        where f.kid <> t.kid
        group by f.kid, t.kid
        order by count desc, f.kid, t.kid
        limit $3`,
      [code.jurisdictionId, parent.cite, cap],
    );
    return rows;
  } catch (err) {
    if (strict) throw err;
    console.warn("statuteReferenceEdges skipped after error", err);
    return [];
  }
}

export type StoredCite = { cite: string; level: Level; heading: string | null };

/**
 * The stored statutes a section names ("Cites"), in cite order, from core.statute_references (the
 * loader wrote them with the code adapter's own cite parser). The RCW's reference table can lag
 * its text, so its body is read as well: every "RCW nn.nn.nnn" it names and Kestrel stores is a
 * cite here, and every one it does not store is left out (audit 2026-12-06, finding 26).
 */
export async function statuteCites(
  client: ClientBase,
  code: Code,
  cite: string,
  body: string | null = null,
): Promise<StoredCite[]> {
  const { rows } = await client.query<StoredCite>(
    `select n.cite, n.level, n.heading
       from core.statute_references r
       join core.statute_nodes n
         on n.jurisdiction_id = r.to_jurisdiction_id and n.cite = r.to_cite and n.removed_at is null
      where r.jurisdiction_id = $1 and r.from_cite = $2
      order by n.cite`,
    [code.jurisdictionId, cite],
  );
  // The reference table can lag the text for the RCW (audit 2026-12-06, finding 26), so its body
  // is still scanned. Every state reads the references the loader extracted with its adapter's
  // own cite parser, so the web holds no per-state regex.
  if (!body || code.abbr !== "wa") return rows;
  const known = new Set(rows.map((row) => row.cite));
  const wanted = citesInText(body).filter((row) => !known.has(row));
  if (wanted.length === 0) return rows;
  const { rows: found } = await client.query<StoredCite>(
    `select cite, level, heading from core.statute_nodes
      where jurisdiction_id = $1 and cite = any($2::text[]) and removed_at is null
      order by cite`,
    [code.jurisdictionId, wanted],
  );
  return [...rows, ...found].sort((a, b) => a.cite.localeCompare(b.cite));
}

/** The stored statutes that name this section ("Cited by"), with how many there are. */
export async function statuteCitedBy(
  client: ClientBase,
  code: Code,
  cite: string,
  limit = 100,
): Promise<{ rows: StoredCite[]; total: number }> {
  const { rows } = await client.query<StoredCite & { total: number }>(
    `select n.cite, n.level, n.heading, count(*) over()::int as total
       from core.statute_references r
       join core.statute_nodes n
         on n.jurisdiction_id = r.jurisdiction_id and n.cite = r.from_cite and n.removed_at is null
      where r.to_jurisdiction_id = $1 and r.to_cite = $2
      order by n.cite
      limit ${Math.max(1, Math.min(limit, 500))}`,
    [code.jurisdictionId, cite],
  );
  return {
    rows: rows.map((r) => ({
      cite: r.cite,
      level: r.level,
      heading: r.heading,
    })),
    total: rows[0]?.total ?? 0,
  };
}

export type StatuteLink = { cite: string; kind: string; abbr: string; short?: string | null };
export type SectionStatute = { cite: string; kind: string; path: string; short?: string | null };

/**
 * The page address of each stored-code link, built by the one `statutePath` both codes use: the
 * RCW's "RCW 49.46.020" becomes "/law/wa/RCW-49.46.020", the U.S. Code's "42 U.S.C. 1983"
 * becomes "/law/us/42%20U.S.C.%201983". The SQL returns the cite and the code's abbreviation,
 * never a path it made by replacing an RCW prefix (K-574).
 */
export function statutePaths(links: StatuteLink[]): SectionStatute[] {
  return links.map((link) => ({
    cite: link.cite,
    kind: link.kind,
    path: statutePath(link.abbr, link.cite),
    ...(link.short ? { short: link.short } : {}),
  }));
}

/**
 * SQL for the stored statutes one bill section (alias `s`) changes, as a JSON array of cite,
 * kind, and code abbreviation, or null: the bill text page's links to the law (K-168, K-574). A
 * link to a statute Kestrel has not stored is left out, so no link leads to a missing page.
 */
export const SECTION_STATUTES_SQL = `(
  select json_agg(json_build_object(
           'cite', l.cite, 'kind', l.kind, 'abbr', j.abbr)
           order by l.cite, l.kind)
    from core.statute_bill_links l
    join core.jurisdictions j on j.id = l.jurisdiction_id
   where l.section_id = s.id
     and exists (select from core.statute_nodes n where n.jurisdiction_id = l.jurisdiction_id and n.cite = l.cite))`;

/**
 * The stored code sections a bill's latest version changes (K-574, K-593), linked through
 * `statutePaths`. When that version has no parsed sections (an enrolled PDF still waiting for its
 * text), the newest version that does is read instead. Only stored sections are listed, so the
 * bill page never links to a missing law page.
 */
export async function billStatutes(
  client: ClientBase,
  billId: string,
  versionId: string,
): Promise<SectionStatute[]> {
  const { rows } = await client.query<StatuteLink>(
    `select distinct l.cite, l.kind, j.abbr, sc.short
       from core.statute_bill_links l
       join core.jurisdictions j on j.id = l.jurisdiction_id
       left join core.statute_codes sc on sc.abbr = j.abbr
      where l.bill_id = $1
        and l.version_id = coalesce(
              (select x.version_id from core.statute_bill_links x
                where x.bill_id = $1 and x.version_id = $2 limit 1),
              (select x.version_id from core.statute_bill_links x
                 join core.bill_versions v on v.id = x.version_id and v.removed_at is null
                where x.bill_id = $1
                order by v.ordinal desc, v.version_date desc nulls last limit 1))
        and exists (select from core.statute_nodes n
                     where n.jurisdiction_id = l.jurisdiction_id and n.cite = l.cite)
      order by l.cite, l.kind`,
    [billId, versionId],
  );
  return statutePaths(rows);
}
