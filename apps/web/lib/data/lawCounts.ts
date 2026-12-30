// Each legislature's executive orders, hearings, and stored code for the dashboards maps and
// tables (K-594, decision 0622). One read of ml.law_counts, which the hourly dashboards job writes
// (kestrel_ml.dashboards.law), so no page counts those tables while a reader waits (rule 25).
import type { ClientBase } from "pg";
import { lawFigures, type LawCountRow, type MapLaw } from "@/lib/map/law";

/** Every legislature's law figures by abbreviation ("wa", "us"). Empty until the job has run. */
export async function lawCounts(client: ClientBase): Promise<Record<string, MapLaw>> {
  const { rows } = await client.query<LawCountRow>(
    `select l.abbr, to_char(l.local_today, 'YYYY-MM-DD') as local_today,
            to_char(l.session_start, 'YYYY-MM-DD') as session_start,
            l.orders_total, l.orders_30d, l.orders_year, to_char(l.newest_order_on, 'YYYY-MM-DD') as newest_order_on,
            l.orders_source, l.hearings_upcoming, l.hearings_held, l.signins, l.hearings_source,
            l.code_sections, l.code_changed, l.code_bills, l.code_source,
            to_char(l.counted_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') as counted_at,
            j.timezone as time_zone,
            exists (select from core.statute_codes c where c.abbr = l.abbr) as has_code
       from ml.law_counts l join core.jurisdictions j on j.abbr = l.abbr`,
  );
  const out: Record<string, MapLaw> = {};
  for (const r of rows) out[r.abbr] = lawFigures(r, r.has_code ?? false);
  return out;
}
