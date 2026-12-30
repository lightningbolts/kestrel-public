"use server";
// The bill the hands-on demo on /for-organizations uses (K-940, decision 0841): the one with the
// newest action in Kestrel's own records, read live from `core` and cached for a few minutes. Public
// and read-only: it touches only public tables, takes no input, and writes nothing (rule 10: no mock
// data; with nothing loaded it answers null and the page says so).
import { sharedRead } from "@/lib/cache";
import { BILL_PATH_SQL } from "@/lib/data/public";
import { stageLabel, type Stage } from "@/lib/stages";
import { formatDate } from "@/lib/format";
import type { DemoBill } from "@/lib/forOrgDemo";

export async function demoBillAction(): Promise<DemoBill | null> {
  try {
    return await sharedRead(["for-organizations", "demo-bill"], async (client) => {
      const { rows } = await client.query<{
        identifier: string;
        title: string;
        place: string;
        abbr: string;
        stage: Stage;
        path: string;
        lastAction: string;
        lastActionOn: string;
        changedAt: Date;
      }>(
        // Start from the newest 200 live actions no later than the server's day (the partial index on
        // acted_on serves the descending scan), then join the bill, jurisdiction, and session and
        // keep only actions no later than today in the bill's own time zone. A future-dated action
        // (an effective date) or a removed action never wins; if none of the 200 qualifies, null.
        `with recent as materialized (
           select a.id, a.bill_id, a.ordinal, a.acted_on, a.description
             from core.bill_actions a
            where a.removed_at is null and a.acted_on <= current_date
            order by a.acted_on desc, a.ordinal desc, a.id desc
            limit 200)
         select b.identifier, coalesce(b.short_title, b.title) as title, j.name as place, j.abbr, b.stage,
                ${BILL_PATH_SQL} as path, a.description as "lastAction", a.acted_on::text as "lastActionOn", b.changed_at as "changedAt"
           from recent a
           join core.bills b on b.id = a.bill_id
           join core.jurisdictions j on j.id = b.jurisdiction_id
           join core.sessions s on s.id = b.session_id
          where b.removed_at is null and coalesce(b.short_title, b.title) is not null and j.kind in ('state', 'federal')
            and a.acted_on <= (now() at time zone j.timezone)::date
          order by a.acted_on desc, a.ordinal desc, b.changed_at desc, b.id
          limit 1`,
      );
      const r = rows[0];
      if (!r) return null;
      return {
        identifier: r.identifier,
        title: r.title,
        place: r.place,
        status: stageLabel(r.stage, r.abbr),
        lastAction: r.lastAction,
        lastActionOn: formatDate(r.lastActionOn),
        asOf: formatDate(r.changedAt.toISOString()),
        href: r.path,
      };
    });
  } catch {
    return null;
  }
}
