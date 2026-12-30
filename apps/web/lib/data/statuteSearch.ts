import { formatDateTime } from "@/lib/format";
import type { ClientBase } from "pg";
import { BUILTIN_CODES, displayHeading, statutePath } from "./statutes";
import { likePattern, prefixTsQuery, type SearchItem } from "@/lib/search";

type Code = { abbr: string; name: string; short: string; prefix: string; jurisdictionId: string; slugPrefix: string; loadedAt?: Date; timeZone: string };

export async function statuteItems(client: ClientBase, q: string, state?: string, limit = 6): Promise<SearchItem[]> {
  const { rows } = await client.query<Code>(
    `select abbr, name, short, prefix, jurisdiction_id as "jurisdictionId", slug_prefix as "slugPrefix",
            loaded_at as "loadedAt", time_zone as "timeZone"
       from core.statute_codes order by abbr limit 100`,
  );
  const codes = new Map<string, Code>(Object.entries(BUILTIN_CODES));
  for (const code of rows) codes.set(code.abbr, code);
  const scope = [...codes.values()].filter(c => !state || c.abbr === state);
  const key = q.toLowerCase();
  const source = (code: Code, label: string) => code.loadedAt
    ? `${label}, loaded ${formatDateTime(code.loadedAt, code.timeZone)}` : label;
  const items: SearchItem[] = scope.filter(c =>
    [c.name, c.short, c.prefix].some(s => s.toLowerCase().includes(key))
  ).slice(0, Math.ceil(limit / 2)).map(c => ({
    kind: "statutes", id: c.abbr, href: `/law/${c.abbr}`, title: c.name, context: source(c, c.short),
  }));

  const numeric = /^\d\S*$/.test(key);
  const cite = numeric ? "lower(split_part(cite, ' ', -1))" : "lower(cite)";
  // Short words (e.g. US) match whole tokens so a two-letter prefix cannot
  // expand across a large part of the heading index.
  const words = prefixTsQuery(q)?.replace(/(^| )([\p{L}\p{N}]{1,2}):\*/gu, "$1$2");
  const heading = words && /\p{L}/u.test(q) && !/\d[.]/.test(q);
  // K-1226 (decision 0994): the heading matches are a materialized CTE with no limit inside, so the
  // planner costs reading every match and takes statute_search_heading. With the limit in the same
  // select it expected a rare word's few matches to turn up early, read all 1.8 M sections in order,
  // and hit the 3 s limit, which lost the whole group. A CTE is read only as far as the outer limit
  // asks, so a common word still stops at its first rows.
  // Limit each index probe before combining candidates. Exact citations sort first.
  const { rows: hits } = await client.query<{ id: string; jurisdiction_id: string; cite: string; heading: string | null }>(
    `with ${heading ? `heads as materialized (
       select id, jurisdiction_id, cite, heading from core.statute_nodes
        where removed_at is null and jurisdiction_id = any($1::text[])
          and to_tsvector('simple', heading) @@ to_tsquery('simple', $4)
     ),
     ` : ""}hits as (
       (select id, jurisdiction_id, cite, heading from core.statute_nodes
         where removed_at is null and jurisdiction_id = any($1::text[]) and ${cite} like $2
         order by ${cite} using ~<~ limit $3)
       ${heading ? `union all
       (select id, jurisdiction_id, cite, heading from heads limit $3)` : ""}
     ) select * from hits`,
    [scope.map(c => c.jurisdictionId), likePattern(key).slice(1), limit, ...(heading ? [words] : [])],
  );
  const byId = new Map(scope.map(c => [c.jurisdictionId, c]));
  for (const hit of new Map(hits.map(h => [h.id, h])).values()) {
    const code = byId.get(hit.jurisdiction_id)!;
    items.push({
      kind: "statutes", id: hit.id, href: statutePath(code.abbr, hit.cite, code.slugPrefix),
      number: hit.cite, title: displayHeading(hit.heading) || code.short, context: source(code, code.name),
      follow: { kind: "law", target: `${hit.jurisdiction_id}|${hit.cite}` },
    });
  }
  return items.slice(0, limit);
}
