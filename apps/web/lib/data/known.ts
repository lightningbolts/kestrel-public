// The legislatures Kestrel covers, as core.jurisdictions holds them (K-413, decision 0471): the list
// a legislature value in an address is checked against before it reaches SQL or names a shared
// cache entry. One shared entry for every page, read once per request.
import { perRequest } from "@/lib/requestCache";
import { sharedRead } from "@/lib/cache";
import { legislatureParam } from "@/lib/params";

type Raw = string | string[] | undefined | null;

/** Every legislature's code ("us", "wa"), in order. */
export const knownLegislatures = perRequest(() =>
  sharedRead(["legislature-codes"], async (client) => {
    const { rows } = await client.query<{ abbr: string }>(
      `select abbr from core.jurisdictions where kind in ('state', 'district', 'territory', 'federal') order by abbr`,
    );
    return rows.map((r) => r.abbr);
  }),
);

/** The value as a legislature Kestrel covers, in lower case, or null (dropped, or a 404). */
export async function knownLegislature(v: Raw): Promise<string | null> {
  const s = legislatureParam(v);
  if (!s) return null;
  return (await knownLegislatures()).includes(s) ? s : null;
}
