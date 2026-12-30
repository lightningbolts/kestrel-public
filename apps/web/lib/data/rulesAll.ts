// /rules with "All legislatures" chosen (K-1049, decision 0918): every administrative code Kestrel has
// loaded, with its size and read times, and the newest rule filings of all of them, filtered as one
// legislature's are. Two statements, and up to three more for a search. Each legislature's newest filings come
// off the end of rule_filings_filed_order, so only the rows shown are read; no count is given, since
// counting reads them all.
import type { ClientBase } from "pg";
import { CODE_COLS, FILING_COLS, REGISTER_SOURCES, addFilingFilters, readTimesSql, ruleReads, type ReadTimesRow, type RuleCode, type RuleFilingRow, type RuleRead } from "@/lib/data/rules";
import type { RulesFilters } from "@/lib/data/rulesKinds";
import { prefixTsQuery } from "@/lib/search";

export type AllRuleCode = RuleCode & { codeRead: RuleRead; filingsRead: RuleRead };
export type AllRules = {
  codes: AllRuleCode[];
  filings: RuleFilingRow[];
  /** More filings match than are shown. */
  more: boolean;
};

export const ALL_FILINGS_SHOWN = 50;
/** The most filings a search reads directly. */
const SEARCH_FEW = 5000;
/** The newest filings of each register a search for a common word passes, at most. */
const WALK = 5000;

const NEWEST_FIRST = "filed_on desc nulls last, published_on desc nulls last, document_number desc";

async function loadCodes(client: ClientBase): Promise<AllRuleCode[]> {
  const { rows } = await client.query<RuleCode & ReadTimesRow>(
    `select ${CODE_COLS}, times.*
       from core.rule_codes rc
       join core.jurisdictions j on j.id = rc.jurisdiction_id
       ${readTimesSql({ jid: "rc.jurisdiction_id", abbr: "j.abbr", codeSource: "rc.source", known: "$1" })}
      order by j.name, rc.code`,
    [JSON.stringify(REGISTER_SOURCES)],
  );
  return rows.map(({ register, codeAt, filingsAt, storedAt, ...code }) => {
    const reads = ruleReads(code.source, { register, codeAt, filingsAt, storedAt });
    return { ...code, codeRead: reads.code, filingsRead: reads.filings };
  });
}

/**
 * The filings a search finds, when there are few enough to read directly, else null. Walking the
 * newest filings for a word that is hardly there would pass every one of them; a word that many have
 * is mostly found soon by the walk (as decision 0914 does for floor votes).
 */
async function fewFilings(client: ClientBase, words: string, few: number): Promise<string[] | null> {
  const { rows } = await client.query<{ ids: string[] | null }>(
    `select array(select f.id from core.rule_filings f where f.search @@ to_tsquery('english', $1) limit ${few + 1}) as ids`,
    [words],
  );
  const ids = rows[0]?.ids ?? [];
  return ids.length <= few ? ids : null;
}

/** `searchFew` and `walk`: tests lower them. */
export async function loadAllRules(client: ClientBase, f: RulesFilters, opts: { searchFew?: number; walk?: number } = {}): Promise<AllRules> {
  const codes = await loadCodes(client);
  if (codes.length === 0) return { codes, filings: [], more: false };
  const words = prefixTsQuery(f.title);
  const few = words ? await fewFilings(client, words, opts.searchFew ?? SEARCH_FEW) : null;
  const ids = [...new Set(codes.map((c) => c.jurisdictionId))];
  const limit = ALL_FILINGS_SHOWN + 1;
  const far = opts.walk ?? WALK;

  const newest = async (from: string, params: unknown[]): Promise<RuleFilingRow[]> => {
    const { rows } = await client.query<RuleFilingRow>(
      `with pick as (select y.id from (${from}) y order by ${NEWEST_FIRST} limit ${limit})
       select ${FILING_COLS}
         from pick
         join core.rule_filings f on f.id = pick.id
         left join core.agencies a on a.id = f.agency_id
         left join core.rulemakings rm on rm.id = f.rulemaking_id
        order by f.filed_on desc nulls last, f.published_on desc nulls last, f.document_number desc`,
      params,
    );
    return rows;
  };

  /** Every filing that passes `test`, read from that test's index and then sorted. */
  const direct = (test: string, value: unknown): Promise<RuleFilingRow[]> => {
    const params: unknown[] = [value, ids];
    const tests = [test, "f.jurisdiction_id = any($2::text[])"];
    addFilingFilters(tests, params, { ...f, title: "" });
    return newest(`select f.id, f.filed_on, f.published_on, f.document_number from core.rule_filings f where ${tests.join(" and ")} offset 0`, params);
  };

  // Each register's filings newest first, merged as they are read. The words are tested on the merged
  // rows, never inside one register's: a register without the word would be read to its end before the
  // first row came out. The limit keeps each read on rule_filings_filed_order, not a sort of the table.
  const eachRegister = (cols: string, rows: string, since?: string) => {
    const params: unknown[] = [];
    const tests: string[] = [];
    addFilingFilters(tests, params, { ...f, title: "" });
    if (since) {
      params.push(since);
      tests.push(`f.filed_on >= $${params.length}::date`);
    }
    const parts = ids.map((id) => {
      params.push(id);
      return `(select ${cols} from core.rule_filings f where ${[`f.jurisdiction_id = $${params.length}`, ...tests].join(" and ")} order by ${NEWEST_FIRST} ${rows})`;
    });
    return { from: parts.join(" union all "), params };
  };
  const walk = (): Promise<RuleFilingRow[]> => {
    const { from: each, params } = eachRegister("f.id, f.filed_on, f.published_on, f.document_number, f.search", `limit ${words ? far : limit}`);
    let from = `select * from (select * from (${each}) a order by ${NEWEST_FIRST} offset 0) w`;
    if (words) {
      params.push(words);
      from += ` where w.search @@ to_tsquery('english', $${params.length})`;
    }
    return newest(from, params);
  };

  /**
   * Whether a register's walk stopped before it reached `day`: it has at least as many filings from
   * then on as the walk reads. Only filings the walk has already passed are counted.
   */
  const stoppedBefore = async (day: string | null): Promise<boolean> => {
    if (!day) return true;
    const { from, params } = eachRegister("1 as one", `offset ${far - 1} limit 1`, day);
    return ((await client.query(`select 1 from (${from}) s limit 1`, params)).rowCount ?? 0) > 0;
  };

  let filings = few ? await direct("f.id = any($1::uuid[])", few) : await walk();
  // Many filings have the word. When too few of the newest do, or the list reaches back past the day a
  // busy register's walk stopped (its next match may belong above a quieter register's), read every match.
  if (words && !few && (filings.length < limit || (await stoppedBefore(filings[limit - 1]!.filedOn)))) {
    filings = await direct("f.search @@ to_tsquery('english', $1)", words);
  }
  return { codes, filings: filings.slice(0, ALL_FILINGS_SHOWN), more: filings.length > ALL_FILINGS_SHOWN };
}
