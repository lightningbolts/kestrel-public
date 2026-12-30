// The Statutes page (K-1232, decision 1000): every code Kestrel has loaded, and the newest bills that
// change the law, across every legislature or in one. Nothing is counted across legislatures: that
// reads every listed bill (rule 25).
import type { ClientBase } from "pg";
import { newestCodeBills, statuteBills, statuteSessions, type Code, type StatuteBill, type StatuteSessionRow } from "@/lib/data/statutes";
import type { StatutesFilters } from "@/lib/statutes/feed";
import { PAGE_SIZE, keysetPage } from "@/lib/paging";
import { INCOMPLETE_CODES } from "@/lib/data/lawHub";

export type FeedCode = Code & {
  place: string;
  sections: number;
  read: { adapter: string; asOf: Date | null };
};
export type FeedBill = StatuteBill & { abbr?: string };

export type StatutesFeed = {
  codes: FeedCode[];
  /** The chosen legislature's code; null for all of them, and for one with no code loaded. */
  code: FeedCode | null;
  /** A chosen legislature with no code here. */
  missing: { name: string; official: string | null } | null;
  sessions: StatuteSessionRow[];
  session: StatuteSessionRow | null;
  bills: FeedBill[];
  more: boolean;
  /** Bills in the list, known for one legislature only. */
  total: number | null;
};

export async function loadStatutesFeed(client: ClientBase, f: Pick<StatutesFilters, "state" | "session" | "after">): Promise<StatutesFeed> {
  const { rows } = await client.query<Code & { place: string; sections: number; loadedAt: Date | null }>(
    `select c.abbr, c.name, c.short, c.prefix, c.jurisdiction_id as "jurisdictionId", c.source,
            c.time_zone as "timeZone", c.home_url as "homeUrl", c.slug_prefix as "slugPrefix",
            j.name as place, c.section_count::int as sections, c.loaded_at as "loadedAt"
       from core.statute_codes c
       join core.jurisdictions j on j.id = c.jurisdiction_id
      where c.section_count > 0
      order by (j.kind = 'federal') desc, j.name`,
  );
  const codes = rows.map(({ loadedAt, ...c }) => ({ ...c, read: { adapter: c.source, asOf: loadedAt } }));
  const none = { codes, code: null, missing: null, sessions: [], session: null, bills: [], more: false, total: null };
  if (!f.state) {
    const page = keysetPage(await newestCodeBills(client, PAGE_SIZE + 1, f.after), PAGE_SIZE);
    return { ...none, bills: page.rows, more: page.more };
  }
  const code = codes.find((c) => c.abbr === f.state) ?? null;
  if (!code) {
    const { rows: named } = await client.query<{ name: string }>(
      "select name from core.jurisdictions where abbr = $1 and kind in ('federal', 'state', 'territory', 'district') limit 1",
      [f.state],
    );
    const official = INCOMPLETE_CODES.find((c) => c.abbr === f.state)?.official ?? null;
    return { ...none, missing: { name: named[0]?.name ?? "That legislature", official } };
  }
  const sessions = await statuteSessions(client, code);
  const session = sessions.find((s) => s.identifier === f.session) ?? null;
  const listed = await statuteBills(client, code, null, PAGE_SIZE + 1, session?.id ?? null, f.after);
  const page = keysetPage(listed.rows, PAGE_SIZE);
  return { ...none, code, sessions, session, bills: page.rows, more: page.more, total: listed.total };
}
