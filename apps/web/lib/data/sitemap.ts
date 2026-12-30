// The sitemap's files and the addresses in each (K-1141, decision 0954). Nothing here runs for each
// request: a list is read from the database at most once a day and kept in R2 (lib/kept.ts), and a
// file name that is not in the kept list of files is answered without a read.
import type { ClientBase } from "pg";
import { isBillRoute } from "@/lib/billRoute";
import { withPublic } from "@/lib/data/public";
import { kept } from "@/lib/kept";
import { SITEMAP_PATHS } from "@/lib/site";

/**
 * How much of the site the sitemap lists. Raise it by one, a week or more apart, after checking what
 * the last step cost (decision 0954 says what to look at). Lowering it takes the files away again.
 *   1: bills of Congress and Washington   2: every legislature's bills   3: people   4: committees
 */
export const SITEMAP_STEP: 0 | 1 | 2 | 3 | 4 = 1;
const FIRST_PLACES = ["us", "wa"];

/** Addresses in one file. The limit is 50,000; fewer keeps one read well inside the web role's 5 seconds. */
export const URLS_PER_FILE = 5000;

const DAY = 24 * 60 * 60;

/** An address without the site's own, and when it last changed, or null when no column says. */
export type SitemapEntry = [path: string, lastmod: string | null];

const pages = (count: number) => Array.from({ length: Math.ceil(count / URLS_PER_FILE) }, (_, i) => i + 1);

/** Each legislature's current session, chosen as `currentSession` does, and the sessions under it. */
const CURRENT = `current_sessions as (
  select t.abbr, s.id, s.identifier
    from (select distinct on (c.jurisdiction_id) c.id, j.abbr
            from core.sessions c join core.jurisdictions j on j.id = c.jurisdiction_id
           where c.kind in ('biennium', 'congress', 'regular') and c.parent_id is null
             and j.kind in ('state', 'district', 'territory', 'federal')
             and ($1::text[] is null or j.abbr = any($1::text[]))
           order by c.jurisdiction_id,
                    coalesce(c.start_date, case when c.identifier ~ '^[0-9]{4}' then make_date(left(c.identifier, 4)::int, 1, 1) end)
                      desc nulls last, c.identifier desc) t
    join core.sessions s on s.id = t.id or s.parent_id = t.id)`;

/** People in office today or elected to it. */
const PEOPLE = `select distinct person_id as id from core.person_roles where end_date is null or end_date > current_date`;
/** Committees that still sit and have members on file: a page with neither says almost nothing. */
const COMMITTEES = `select c.id from core.committees c
  where c.active and exists (select 1 from core.committee_members m where m.committee_id = c.id)`;

/** The names of the files a step lists, counted from indexes. */
export async function readFiles(client: ClientBase, step: number): Promise<string[]> {
  const names: string[] = [];
  if (step >= 1) {
    const { rows } = await client.query<{ abbr: string; bills: number }>(
      `with ${CURRENT}
       select c.abbr, sum((select count(*) from core.bills b where b.session_id = c.id and b.removed_at is null))::int as bills
         from current_sessions c group by c.abbr order by c.abbr`,
      [step >= 2 ? null : FIRST_PLACES],
    );
    for (const { abbr, bills } of rows) names.push(...pages(bills).map((n) => `bills-${abbr}-${n}.xml`));
  }
  for (const [from, kind, ids] of [[3, "people", PEOPLE], [4, "committees", COMMITTEES]] as const) {
    if (step < from) continue;
    const { rows } = await client.query<{ n: number }>(`select count(*)::int as n from (${ids}) x`);
    names.push(...pages(rows[0]!.n).map((n) => `${kind}-${n}.xml`));
  }
  return names;
}

const NAME = /^(?:bills-([a-z]{2})|(people|committees))-([1-9]\d{0,3})\.xml$/;

/** The addresses in one file, or null for a name no file has. */
export async function readFile(client: ClientBase, name: string): Promise<SitemapEntry[] | null> {
  const m = NAME.exec(name);
  if (!m) return null;
  const offset = (Number(m[3]) - 1) * URLS_PER_FILE;
  if (m[1]) {
    // The page is picked from the index alone, so skipping to it reads no bill; then its own bills are read.
    const { rows } = await client.query<{ session: string; slug: string; changedAt: Date }>(
      `with ${CURRENT}, page as materialized (
         select b.id, c.identifier from current_sessions c join core.bills b on b.session_id = c.id and b.removed_at is null
          order by c.identifier, b.bill_type, b.base_number, b.id offset $2 limit $3)
       select p.identifier as session, lower(b.bill_type) || '-' || b.base_number as slug, b.changed_at as "changedAt"
         from page p join core.bills b on b.id = p.id
        order by p.identifier, b.bill_type, b.base_number, b.id`,
      [[m[1]], offset, URLS_PER_FILE],
    );
    // An address the bill page would refuse is left out.
    return rows
      .filter((r) => isBillRoute(m[1]!, r.session, r.slug))
      .map((r) => [`/bills/${m[1]}/${encodeURIComponent(r.session)}/${r.slug}`, `${r.changedAt.toISOString().slice(0, 19)}Z`]);
  }
  const people = m[2] === "people";
  const { rows } = await client.query<{ id: string }>(
    `select id from (${people ? PEOPLE : COMMITTEES}) x order by id offset $1 limit $2`,
    [offset, URLS_PER_FILE],
  );
  // Neither table says when its content changed (`people.updated_at` is the import's own), so no date is claimed.
  return rows.map((r) => [`/${m[2]}/${r.id}`, null]);
}

/** The day's list of files. One that failed or came back empty is not kept; yesterday's is served. */
export async function sitemapFiles(step: number = SITEMAP_STEP): Promise<string[]> {
  if (step === 0) return [];
  return kept(["sitemap-files", step], {
    version: "1",
    maxAge: DAY,
    staleOnError: true,
    keep: (names) => names.length > 0,
    read: () => withPublic((client) => readFiles(client, step)),
  });
}

/** The day's addresses in one file, or null for a name that is not listed. */
export async function sitemapFile(name: string, step: number = SITEMAP_STEP): Promise<SitemapEntry[] | null> {
  if (name === "pages.xml") return SITEMAP_PATHS.map((path) => [path, null]);
  if (!NAME.test(name) || !(await sitemapFiles(step)).includes(name)) return null;
  return kept(["sitemap-file", name], {
    version: "1",
    maxAge: DAY,
    staleOnError: true,
    keep: (entries) => entries.length > 0,
    read: () => withPublic((client) => readFile(client, name)),
  });
}
