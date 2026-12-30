// Bill mentions from a bot command to stored bills (K-78; AGENTS.md rule 6; decision 0252).
//
// The key is jurisdiction, two-year session, chamber, and base number, so Washington's version
// prefixes do not count: "ESSB 5001" and "SB 5001" are one bill. A message that names no state
// or no session may fit several bills. The rules, in order:
// 1. A state or session the message names narrows the candidates.
// 2. Bills this workspace tracks come first: when exactly one candidate is tracked, it is the one.
// 3. Otherwise each legislature offers its newest session's bill. One legislature: that bill.
// 4. Otherwise the sender is asked to choose, with the choices listed. Nothing is written.
import { congressName } from "@/lib/congress";
import type { WorkspaceTx } from "@/lib/db";
import { parseIdentifier } from "@/lib/identifiers";
import { OPEN_ITEMS } from "@/lib/data/openItems";
import type { BillMention } from "@/lib/bot/command-parser";

export type BillChoice = {
  id: string;
  identifier: string;
  title: string;
  abbr: string;
  jurisdictionName: string;
  session: string;
  sessionName: string;
  tracked: boolean;
};

export type Resolution =
  | { kind: "one"; mention: BillMention; bill: BillChoice }
  | { kind: "choose"; mention: BillMention; choices: BillChoice[] }
  | { kind: "none"; mention: BillMention };

/** At most this many choices are listed in a reply. */
export const MAX_CHOICES = 8;

type Row = BillChoice & { rank: number };

/** One mention to a bill, a choice to make, or none. Reads core and the workspace's own items. */
export async function resolveMention(tx: WorkspaceTx, mention: BillMention): Promise<Resolution> {
  const compact = mention.identifier.toUpperCase().replace(/[\s.]/g, "");
  const wa = parseIdentifier(compact, "wa");
  const other = parseIdentifier(compact, "");
  const number = wa?.baseNumber ?? other?.baseNumber;
  if (!number) return { kind: "none", mention };
  const { rows } = await tx.client.query<Row>(
    `select b.id, b.identifier, b.title, j.abbr, j.name as "jurisdictionName",
            s.identifier as session, s.name as "sessionName",
            exists (select 1 from ${OPEN_ITEMS} where wi.workspace_id = $1 and wi.bill_id = b.id) as tracked,
            row_number() over (partition by b.jurisdiction_id
                               order by s.start_date desc nulls last, s.identifier desc)::int as rank
       from core.bills b
       join core.sessions s on s.id = b.session_id
       join core.jurisdictions j on j.id = b.jurisdiction_id
      where b.base_number = $2 and b.removed_at is null
        and ((j.abbr = 'wa' and b.bill_type = $3) or (j.abbr <> 'wa' and b.bill_type = $4)
             or upper(replace(b.identifier, ' ', '')) = $5)
        and ($6::text is null or j.abbr = $6)
        and ($7::text is null or s.identifier = $7 or case
              when $7 ~ '^\\d{4}$' and s.identifier ~ '^\\d{4}' then
                $7::int between left(s.identifier, 4)::int
                            and coalesce(substring(s.identifier from '^\\d{4}-(\\d{4})')::int, left(s.identifier, 4)::int)
              else false end)
      order by s.start_date desc nulls last, j.name
      limit 500`,
    [tx.ws.id, number, wa?.billType ?? null, other?.billType ?? null, compact, mention.state, mention.session],
  );
  if (rows.length === 0) return { kind: "none", mention };
  const strip = (r: Row): BillChoice => {
    const bill: Partial<Row> = { ...r };
    delete bill.rank;
    return bill as BillChoice;
  };
  const tracked = rows.filter((r) => r.tracked);
  if (tracked.length === 1) return { kind: "one", mention, bill: strip(tracked[0]!) };
  const pool = tracked.length > 1 ? tracked : rows.filter((r) => r.rank === 1);
  if (pool.length === 1) return { kind: "one", mention, bill: strip(pool[0]!) };
  return { kind: "choose", mention, choices: pool.slice(0, MAX_CHOICES).map(strip) };
}

/** "HB 1000 (Washington, 2025-26 session): Concerning tenant protections", one choice's line. */
export function choiceLine(c: BillChoice): string {
  return `${c.identifier} (${c.jurisdictionName}, ${c.sessionName}): ${c.title}`;
}

/** How to name one choice in a new message: "WA HB 1000 2025". */
export function choiceCommand(c: BillChoice): string {
  const year = /^\d{4}/.exec(c.session)?.[0];
  if (year) return `${c.abbr.toUpperCase()} ${c.identifier} ${year}`;
  if (/^\d{3}$/.test(c.session)) return `${c.identifier}, ${congressName(c.session)}`;
  return `${c.abbr.toUpperCase()} ${c.identifier}`;
}
