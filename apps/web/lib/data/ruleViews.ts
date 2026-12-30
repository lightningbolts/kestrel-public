// A rule code's tree for the Treemap, Icicle, Outline, and Web views (K-1233, decision 1001). It
// reads core.rule_nodes, and the filing counts the rules jobs keep in core.rule_activity (rule 25).
import type { ClientBase } from "pg";
import { displayHeading, type ChildNode, type SubTreeNode } from "@/lib/data/statutes";
import { naturalAgencyName, ruleFilingPath } from "@/lib/data/rulesKinds";
import { WEB_BILL_CAP, type PartNote, type StatuteView } from "@/lib/statutes/views";
import type { WebBill } from "@/components/StatuteWeb";

/** The rows the icicle, outline, and web read below the page's part, as for a code of statutes. */
const SUBTREE_LIMIT = 700;

type Row = ChildNode & { status: string; disposition: string | null };

const PART = `n.cite, n.level, n.parent_cite as "parentCite", n.heading, n.official_url as "officialUrl",
  false as removed, n.depth, n.section_count as "sectionCount", n.child_count as children,
  n.status, n.disposition, coalesce(a.filings, 0) as bills, a.computed_at as "activityAt"`;
const COUNTS = "left join core.rule_activity a on a.code = n.code and a.cite = n.cite";
/** `n` is a direct child of $2, or one of the code's titles when $2 is null. */
const UNDER = "(($2::text is null and n.depth = 0 and n.level = 'title') or n.parent_cite = $2)";

function part<T extends Row>({ status, disposition, ...n }: T): Omit<T, "status" | "disposition"> & PartNote {
  return {
    ...n,
    heading: naturalAgencyName(displayHeading(n.heading) ?? n.cite),
    ...(status === "repealed" ? { note: `repealed: ${disposition ?? "see source"}` } : {}),
  };
}

export async function ruleChildren(client: ClientBase, code: string, parent: string | null): Promise<ChildNode[]> {
  const { rows } = await client.query<Row>(
    `select ${PART} from core.rule_nodes n ${COUNTS}
      where n.code = $1 and ${UNDER} and n.removed_at is null order by n.sort_key, n.cite`,
    [code, parent],
  );
  return rows.map(part);
}

/** Direct children of many parents at once, for Expand all in the web. */
export async function ruleChildrenBatch(client: ClientBase, code: string, parents: readonly string[]): Promise<ChildNode[]> {
  if (parents.length === 0) return [];
  const { rows } = await client.query<Row>(
    `select ${PART} from core.rule_nodes n ${COUNTS}
      where n.code = $1 and n.parent_cite = any($2::text[]) and n.removed_at is null order by n.sort_key, n.cite`,
    [code, [...parents]],
  );
  return rows.map(part);
}

/**
 * The parts one step below the page's own children, in code order: at most `limit` rows, read from
 * each child in turn, so a title with thousands of sections reads only what the page draws.
 */
export async function ruleSubtree(client: ClientBase, code: string, parent: string | null, limit = SUBTREE_LIMIT): Promise<{ rows: SubTreeNode[]; capped: boolean }> {
  const { rows } = await client.query<Row & { distance: number }>(
    `with top as materialized (
       select n.cite, n.sort_key from core.rule_nodes n
        where n.code = $1 and ${UNDER} and n.removed_at is null order by n.sort_key, n.cite),
     picked as materialized (
       select k.id, t.sort_key as at from top t
        cross join lateral (
          select c.id, c.sort_key from core.rule_nodes c
           where c.code = $1 and c.parent_cite = t.cite and c.removed_at is null
           order by c.sort_key limit $3) k
        limit $3)
     select ${PART}, 1 as distance
       from picked p join core.rule_nodes n on n.id = p.id ${COUNTS}
      order by p.at, n.sort_key, n.cite`,
    [code, parent, limit + 1],
  );
  const capped = rows.length > limit;
  return { rows: (capped ? rows.slice(0, limit) : rows).map(part), capped };
}

/** The filings that change a part (null: the whole code), and whether the jobs have counted this code. */
async function counted(client: ClientBase, code: string, cite: string | null): Promise<{ total: number; ready: boolean }> {
  const { rows } = await client.query<{ total: number; ready: boolean }>(
    `select coalesce((select filings from core.rule_activity where code = $1 and cite = $2), 0) as total,
            exists (select from core.rule_activity where code = $1) as ready`,
    [code, cite ?? ""],
  );
  return rows[0]!;
}

/**
 * The newest filings under a part, each with the parts it changes and every part above them. Only
 * parts with a count can hold a filing, so the walk down skips the rest: 40 CFR has 29,000 parts.
 */
async function webFilings(client: ClientBase, code: string, cite: string | null): Promise<WebBill[]> {
  const { rows } = await client.query<{ id: string; identifier: string; title: string; cites: string[] }>(
    `with recursive under as (
       select n.cite from core.rule_nodes n where $2::text is not null and n.code = $1 and n.cite = $2
       union
       select c.cite from under u
         join core.rule_nodes c on c.code = $1 and c.parent_cite = u.cite and c.removed_at is null
         join core.rule_activity a on a.code = c.code and a.cite = c.cite),
     picked as materialized (
       select f.id, f.document_number, f.title, f.source_kind, f.filed_on from core.rule_filings f
        where f.jurisdiction_id = (select jurisdiction_id from core.rule_codes where code = $1)
          and exists (select from core.rule_filing_sections s
                       where s.filing_id = f.id and s.code = $1 and s.action <> 'mentions'
                         and ($2::text is null or s.cite in (select cite from under)))
        order by f.filed_on desc nulls last, f.document_number desc limit $3),
     up as (
       select s.filing_id, n.cite, n.parent_cite
         from picked p
         join core.rule_filing_sections s on s.filing_id = p.id and s.code = $1 and s.action <> 'mentions'
         join core.rule_nodes n on n.code = $1 and n.cite = s.cite
       union
       select u.filing_id, n.cite, n.parent_cite from up u join core.rule_nodes n on n.code = $1 and n.cite = u.parent_cite)
     select p.id, p.document_number as identifier, coalesce(p.title, p.source_kind) as title,
            array(select distinct u.cite from up u where u.filing_id = p.id) as cites
       from picked p order by p.filed_on desc nulls last, p.document_number desc`,
    [code, cite, WEB_BILL_CAP],
  );
  return rows.map((r) => ({ ...r, path: ruleFilingPath(r.id) }));
}

export type RuleViewsData = {
  children: ChildNode[];
  subtree: { rows: SubTreeNode[]; capped: boolean };
  /** Filings that add, amend, or repeal any part shown, each counted once. */
  total: number;
  /** False until the rules jobs have counted this code's filings once. */
  ready: boolean;
  filings: WebBill[];
};

export async function loadRuleViews(client: ClientBase, code: string, cite: string | null, view: StatuteView): Promise<RuleViewsData> {
  const [children, subtree, count, filings] = await Promise.all([
    ruleChildren(client, code, cite),
    view === "treemap" ? { rows: [], capped: false } : ruleSubtree(client, code, cite),
    counted(client, code, cite),
    view === "web" ? webFilings(client, code, cite) : [],
  ]);
  return { children, subtree, ...count, filings };
}

/** The rule code a legislature's pages show, or null. */
export async function ruleCodeOf(client: ClientBase, abbr: string): Promise<string | null> {
  const { rows } = await client.query<{ code: string }>(
    `select rc.code from core.rule_codes rc join core.jurisdictions j on j.id = rc.jurisdiction_id
      where j.abbr = $1 order by rc.code limit 1`,
    [abbr],
  );
  return rows[0]?.code ?? null;
}
