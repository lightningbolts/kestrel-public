/**
 * The code list from core.statute_codes, for server pages only. It lives apart from
 * `statutes.ts` because client components import that file, and this one reaches the database.
 */
import { sharedRead } from "@/lib/cache";
import { BUILTIN_CODES, CODES, type Code } from "@/lib/data/statutes";

type CodeRow = {
  abbr: string;
  name: string;
  short: string;
  prefix: string;
  jurisdictionId: string;
  source: string;
  timeZone: string;
  homeUrl: string;
  slugPrefix: string;
};

/**
 * Read the code list from core.statute_codes (one indexed query, shared-cached) and merge it into
 * CODES. The pages call this before `codeFor`: a code the loader wrote appears without a deploy,
 * and an abbreviation with no row is still a 404.
 */
export async function loadCodes(): Promise<Record<string, Code>> {
  let rows: CodeRow[] = [];
  try {
    rows = await sharedRead(["law-codes-v1"], async (client) => {
      const { rows } = await client.query<CodeRow>(
        `select abbr, name, short, prefix, jurisdiction_id as "jurisdictionId", source,
                time_zone as "timeZone", home_url as "homeUrl", slug_prefix as "slugPrefix"
           from core.statute_codes order by abbr`,
      );
      return rows;
    });
  } catch (error) {
    // The built-in codes (Washington and the U.S. Code) still serve when the list can't be read;
    // a state code then answers 404 until the next read succeeds.
    console.error("statute code list read failed", error);
  }
  const next: Record<string, Code> = { ...BUILTIN_CODES };
  for (const row of rows) next[row.abbr] = { ...row };
  for (const abbr of Object.keys(CODES)) delete CODES[abbr];
  Object.assign(CODES, next);
  return CODES;
}
