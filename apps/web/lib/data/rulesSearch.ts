// Search reads for agency rules and agencies (K-941, decision 0842): filings and code nodes as
// kind "rules", agencies as kind "agencies". Public data only, called with a public connection.
import type { ClientBase } from "pg";
import { likePattern, searchTsQuery, type SearchItem } from "@/lib/search";
import { formatDate } from "@/lib/format";
import { kindLabel, naturalAgencyName, ruleAgencyPath, ruleCiteSlug, ruleFilingPath, rulePath } from "@/lib/data/rulesKinds";

function agencyWords(q: string): string[] {
  return q
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean)
    .slice(0, 8);
}

type FilingHit = {
  /** The rulemaking's follow target. */
  follow: string;
  id: string;
  documentNumber: string;
  kind: string;
  title: string | null;
  action: string | null;
  sourceKind: string;
  filedOn: string | null;
  publishedOn: string | null;
  abbr: string;
  stateName: string;
  exact: boolean;
};

type NodeHit = { id: string; code: string; cite: string; level: string; heading: string | null; abbr: string; codeName: string; exact: boolean };

/** Escapes LIKE's wildcards in a prefix. */
const likePrefix = (s: string) => `${s.replace(/[\\%_]/g, "\\$&")}%`;

/**
 * The code citations a query names (K-1026, decision 0897), as lower-case cites as stored in
 * core.rule_nodes, in three ranks the node probes keep apart: `exact` (the cite itself), `children`
 * (its own descendants: "wac 296-128-" for a WAC chapter; "40 cfr part 6 " and the sections
 * "40 cfr 6." for a CFR part), and `broad`, the typed text as a plain prefix, which ranks last so
 * "40 CFR 6" never puts part 60 or 61 ahead of part 6's own sections. A bare WAC number
 * ("296-128-010") reads as "WAC 296-128-010". "CFR 13.5" with no title is not read: no index
 * serves a cite by its end.
 */
export function ruleCites(q: string): { exact: string[]; children: string[]; broad: string[] } {
  const t = q.trim().replace(/\s+/g, " ").toLowerCase();
  const wac = /^(?:wac ?)?(\d{1,3}[a-z]?(?:-\d{1,4}[a-z]?){0,2})$/.exec(t);
  if (wac && (t.startsWith("wac") || wac[1]!.includes("-"))) {
    const cite = `wac ${wac[1]}`;
    return { exact: [cite], children: [`${cite}-`], broad: [cite] };
  }
  const title = /^(\d{1,2}) ?c\.?f\.?r\.?$/.exec(t);
  if (title) return { exact: [`${title[1]} cfr`], children: [`${title[1]} cfr `], broad: [] };
  const cfr = /^(\d{1,2}) ?c\.?f\.?r\.? ?(part |pt\.? ?)?(\d{1,5}[a-z]?)(\.[\w.-]+)?$/.exec(t);
  if (cfr) {
    const [, n, partWord, part, rest] = cfr;
    if (rest) return { exact: [`${n} cfr ${part}${rest}`], children: [], broad: [`${n} cfr ${part}${rest}`] };
    return {
      exact: [`${n} cfr part ${part}`],
      children: [`${n} cfr part ${part} `, `${n} cfr ${part}.`],
      broad: partWord ? [] : [`${n} cfr ${part}`],
    };
  }
  return { exact: [], children: [], broad: [] };
}

/**
 * A register filing number the query names (K-1026): "WSR 26-24-076", "WSR 26-24", a bare
 * "26-24-076", or a Federal Register document number "2026-25505". Postgres reads "26-24-076" as
 * the tokens 26, -24 and -076, so the text query names those tokens in the document number's own
 * weight (A), the last as a prefix. Null when the query is not a number.
 */
export function filingNumber(q: string): { number: string; tsquery: string } | null {
  const t = q.trim().replace(/\s+/g, " ").toLowerCase().replace(/^(?:wsr|fr|fed\. ?reg\.) ?/, "");
  if (!/^\d{2,4}-\d{1,5}(?:-\d{1,4})?$/.test(t)) return null;
  const [first, ...rest] = t.split("-");
  const tokens = [first!, ...rest.map((r) => `-${r}`)];
  return { number: t, tsquery: tokens.map((x, i) => `'${x}':${i === tokens.length - 1 ? "*" : ""}A`).join(" & ") };
}

/** How many of `limit` rows go to code sections when filings also match: both kinds show. */
export function splitRuleRows(filings: number, nodes: number, limit: number): { filings: number; nodes: number } {
  const n = Math.min(nodes, Math.max(limit - filings, Math.ceil(limit / 2)));
  return { filings: Math.min(filings, limit - n), nodes: n };
}

/** At most this many candidates each probe gives before the rows are ranked (K-1026 review). */
const PROBE = 60;
/** Each jurisdiction's newest filings a word search reads first, in index order (K-1026 review). */
const RECENT = 2000;

/**
 * Filings and code nodes for the site search, with the address of the rules list that holds the
 * same filings (`more`), or null when no list can reproduce the match.
 *
 * Every read is a bounded index probe, and each kind of match has its own (K-1026 review):
 * - filings: an exact register number through rule_filings_search; then whole-title and word
 *   matches among each jurisdiction's newest RECENT filings, read in rule_filings_published's
 *   order; older matches (rule_filings_title_trgm, rule_filings_search) only when those hold too
 *   few, which means the word is rare and the index gives few rows. Candidates are the newest
 *   matches by publication date, never the table's physical order. A number reads only the
 *   number's own tokens; a word of one or two letters is a whole word, never a prefix.
 * - code nodes: the exact cite, its own children and the typed prefix each walk rule_nodes_cite in
 *   cite order and stop at PROBE rows; headings come from rule_nodes_heading in code order.
 * Only the few candidates are ranked: exact, then children, then the broad prefix, then headings.
 */
export async function ruleSearch(client: ClientBase, q: string, limit = 6): Promise<{ items: SearchItem[]; more: string | null }> {
  if (limit <= 0) return { items: [], more: null };
  const number = filingNumber(q);
  const words = searchTsQuery(q);
  const tsq = number?.tsquery ?? words;
  const phrase = q.trim().replace(/\s+/g, " ");
  let filings: FilingHit[] = [];
  if (tsq) {
    // Every parameter is named by some probe: Postgres cannot type one that nothing uses.
    const params: unknown[] = [tsq, PROBE, limit, RECENT];
    const probes: string[] = [];
    if (number) {
      params.push(number.number);
      probes.push(`(select id, 0 as rank from core.rule_filings where search @@ to_tsquery('english', $1) and document_number = $${params.length} limit 1)`);
    }
    let phraseParam = 0;
    if (!number && phrase.length >= 3) {
      params.push(likePattern(phrase));
      phraseParam = params.length;
      probes.push(
        `(select id, 1 as rank from recent where title ilike $${phraseParam} order by published_on desc nulls last, document_number desc limit $3)`,
        // Older whole-title matches only when the newest filings hold too few.
        `(select id, 1 as rank from core.rule_filings
           where title ilike $${phraseParam} and (select count(*) from recent where title ilike $${phraseParam}) < $3
           order by published_on desc nulls last, document_number desc limit $3)`,
      );
    }
    probes.push(
      `(select id, 2 as rank from recent where search @@ to_tsquery('english', $1) order by published_on desc nulls last, document_number desc limit $2)`,
      // Older matches only when the newest filings hold too few: the word is then rare, so the
      // text index gives few rows to sort.
      `(select id, 2 as rank from core.rule_filings
         where search @@ to_tsquery('english', $1) and (select count(*) from recent where search @@ to_tsquery('english', $1)) < $2
         order by published_on desc nulls last, document_number desc limit $2)`,
    );
    const { rows } = await client.query<FilingHit>(
      // Each jurisdiction's newest RECENT filings, read in rule_filings_published's own order.
      `with recent as materialized (
         select r.id, r.title, r.search, r.published_on, r.document_number
           from core.jurisdictions j
          cross join lateral (select f.id, f.title, f.search, f.published_on, f.document_number
                                from core.rule_filings f where f.jurisdiction_id = j.id
                               order by f.published_on desc, f.document_number limit $4) r),
            c as (${probes.join(" union all ")}),
            best as (select id, min(rank) as rank from c group by id)
       select f.id, f.document_number as "documentNumber",
              f.jurisdiction_id || '|' || coalesce((select rm.key from core.rulemakings rm where rm.id = f.rulemaking_id), f.document_number) as follow, f.kind, f.title, f.action,
              f.source_kind as "sourceKind", f.filed_on::text as "filedOn",
              f.published_on::text as "publishedOn", j.abbr, j.name as "stateName",
              best.rank = 0 as exact
         from best
         join core.rule_filings f on f.id = best.id
         join core.jurisdictions j on j.id = f.jurisdiction_id
        order by best.rank, f.published_on desc nulls last, f.document_number desc
        limit $3`,
      params,
    );
    filings = rows;
  }

  const cites = ruleCites(q);
  const typed = phrase.toLowerCase();
  const nodeParams: unknown[] = [cites.exact, PROBE];
  const probes = [`(select n.id, 0 as rank from core.rule_nodes n where n.removed_at is null and lower(n.cite) = any($1::text[]))`];
  const walk = (pattern: string, rank: number) => {
    nodeParams.push(likePrefix(pattern));
    probes.push(
      `(select n.id, ${rank} as rank from core.rule_nodes n where n.removed_at is null and lower(n.cite) like $${nodeParams.length}
         order by lower(n.cite) using ~<~ limit $2)`,
    );
  };
  for (const c of cites.children) walk(c, 1);
  for (const b of new Set([...cites.broad, ...(cites.exact.length ? [] : [typed])])) walk(b, 2);
  if (words && !number) {
    nodeParams.push(words);
    probes.push(
      // Ordered, so the planner costs every match: a LIMIT with no order let it choose a sequential
      // scan that expects to stop early and, for a rare word, read every row (K-1026 review).
      `(select n.id, 3 as rank from core.rule_nodes n where n.removed_at is null
          and to_tsvector('simple', coalesce(n.heading, '')) @@ to_tsquery('simple', $${nodeParams.length})
        order by n.sort_key, n.id limit $2)`,
    );
  }
  nodeParams.push(limit);
  const nodes = await client.query<NodeHit>(
    `with c as (${probes.join(" union all ")}),
          best as (select id, min(rank) as rank from c group by id)
     select n.id, n.cite, n.level, n.heading, n.code, j.abbr, rc.name as "codeName", best.rank = 0 as exact
       from best
       join core.rule_nodes n on n.id = best.id
       join core.rule_codes rc on rc.code = n.code
       join core.jurisdictions j on j.id = rc.jurisdiction_id
      order by best.rank, case n.level when 'section' then 0 when 'chapter' then 1 else 2 end, n.sort_key
      limit $${nodeParams.length}`,
    nodeParams,
  );

  const share = splitRuleRows(filings.length, nodes.rows.length, limit);
  const fromFilings = filings.slice(0, share.filings).map((r) => {
    const date = r.filedOn ?? r.publishedOn;
    return {
      exact: r.exact,
      item: {
        kind: "rules",
        id: r.id,
        href: ruleFilingPath(r.id),
        number: r.documentNumber,
        title: r.title ?? r.sourceKind,
        context: [r.stateName, kindLabel(r.kind, r.abbr, r.action), date ? `filed ${formatDate(date)}` : null]
          .filter(Boolean)
          .join(", "),
        follow: { kind: "rulemaking", target: r.follow },
      } satisfies SearchItem,
    };
  });
  const fromNodes = nodes.rows.slice(0, share.nodes).map((n) => ({
    exact: n.exact,
    item: {
      kind: "rules",
      id: n.id,
      href: rulePath(n.abbr, n.cite),
      number: n.cite,
      title: n.heading ?? n.cite,
      context: `${n.codeName}, ${n.level}`,
      ...(n.level === "chapter" ? { follow: { kind: "chapter" as const, target: `${n.code}|${n.cite}` } } : {}),
    } satisfies SearchItem,
  }));
  // A cite the query names leads; otherwise filings, then code sections.
  const all = cites.exact.length ? [...fromNodes, ...fromFilings] : [...fromFilings, ...fromNodes];
  // The rules list filters filings by the same words (its title filter) in one jurisdiction; it
  // cannot find a register number or a code section, so only a word match gets the link.
  const first = number ? undefined : filings[0];
  const more = first ? `/rules?state=${first.abbr}&title=${encodeURIComponent(phrase)}` : null;
  return { items: all.sort((a, b) => Number(b.exact) - Number(a.exact)).map((x) => x.item as SearchItem), more };
}

/** The rows of ruleSearch alone. */
export async function ruleItems(client: ClientBase, q: string, limit = 6): Promise<SearchItem[]> {
  return (await ruleSearch(client, q, limit)).items;
}

type AgencyHit = {
  id: string;
  name: string;
  abbr: string;
  stateName: string;
};

const agencyItem = (r: AgencyHit): SearchItem => ({
    kind: "agencies",
    id: r.id,
    href: ruleAgencyPath(r.id),
    title: naturalAgencyName(r.name),
    context: `${r.stateName}, agency`,
    follow: { kind: "agency", target: r.id },
  });

export async function agencyItems(client: ClientBase, q: string, limit = 5): Promise<SearchItem[]> {
  if (limit <= 0) return [];
  const params: unknown[] = [likePattern(q)];
  // Two letters have no trigram for agencies_name_trgm: they match the start of the name through
  // agencies_name_prefix instead (decision 0844, item 15; K-1026 review).
  if (q.trim().length < 3) {
    params[0] = likePrefix(q.trim().toLowerCase());
    params.push(limit);
    const { rows } = await client.query<AgencyHit>(
      `select a.id, a.name, j.abbr, j.name as "stateName"
         from core.agencies a
         join core.jurisdictions j on j.id = a.jurisdiction_id
        where lower(a.name) like $1
        order by lower(a.name) using ~<~
        limit $2`,
      params,
    );
    return rows.map(agencyItem);
  }
  const conds = ["(a.name ilike $1 or a.normalized_name ilike $1)"];
  for (const w of agencyWords(q)) {
    params.push(likePattern(w));
    const n = `$${params.length}`;
    conds.push(`(a.name ilike ${n} or a.normalized_name ilike ${n})`);
  }
  params.push(limit);
  const { rows } = await client.query<AgencyHit>(
    `select a.id, a.name, j.abbr, j.name as "stateName"
       from core.agencies a
       join core.jurisdictions j on j.id = a.jurisdiction_id
      where ${conds.join(" and ")}
      order by (a.name ilike $1) desc, a.name
      limit $${params.length}`,
    params,
  );
  return rows.map(agencyItem);
}

/** Exported so callers that link a rule cite without a code row use the same slug. */
export function ruleSearchHref(abbr: string, cite: string): string {
  return rulePath(abbr, cite);
}

export { ruleCiteSlug };
