// The folder Timeline view (design spec section 7): per tracked bill, the committee, floor, and
// second-chamber phases of the session, each hearing, each recorded vote, and the session cutoffs.
// Phases come from the bill's own actions and their Open Data classifications, not from stage
// events, because a backfill writes no events (AGENTS.md rule 5) and history would show as blank
// (docs/decisions/0127). Reads core only, for bills the caller already loaded inside inWorkspace.
import type { Reader } from "@/lib/data/bills";

/** A phase: its first and last day, or an open end while it is still under way. */
export type Phase = { from: string; to: string | null };

/** One hearing or recorded vote, by its own id, so two on one day stay two marks. */
export type Mark = { id: string; on: string };

export type TimelineBill = {
  billId: string;
  committee: Phase | null;
  floor: Phase | null;
  second: Phase | null;
  hearings: Mark[];
  votes: Mark[];
};

export type Cutoff = {
  on: string;
  label: string;
  chamberName: string | null;
  /** The legislature whose session this cutoff governs, so it draws only on that bill's rows (W4). */
  legislature: string;
  legislatureName: string;
};

export type TimelineData = {
  bills: Map<string, TimelineBill>;
  cutoffs: Cutoff[];
  /** Today in the legislature's own zone (rule 7), for the Today line. */
  today: string;
};

type Row = {
  billId: string;
  committeeFrom: string | null;
  committeeTo: string | null;
  originPassed: string | null;
  secondFrom: string | null;
  secondPassed: string | null;
  hearings: Mark[];
  votes: Mark[];
  today: string;
};

/** A phase that started; its end is the next phase's start when the source shows no end action. */
function phase(from: string | null, to: string | null): Phase | null {
  if (!from) return null;
  return { from, to: to && to >= from ? to : null };
}

export async function timeline(tx: Reader, billIds: string[]): Promise<TimelineData> {
  if (billIds.length === 0) return { bills: new Map(), cutoffs: [], today: new Date().toISOString().slice(0, 10) };
  const { rows } = await tx.client.query<Row>(
    `select b.id as "billId",
            p.committee_from::text as "committeeFrom", p.committee_to::text as "committeeTo",
            p.origin_passed::text as "originPassed",
            s.second_from::text as "secondFrom", s.second_passed::text as "secondPassed",
            -- One mark per hearing (a hearing may list the bill more than once) and per vote.
            coalesce((select jsonb_agg(jsonb_build_object('id', x.id, 'on', x."on") order by x."on", x.id)
                        from (select distinct h.id::text as id, (h.starts_at at time zone j.timezone)::date::text as "on"
                                from core.hearing_items hi join core.hearings h on h.id = hi.hearing_id
                               where hi.bill_id = b.id and h.status <> 'cancelled' and h.removed_at is null) x),
                     '[]') as hearings,
            coalesce((select jsonb_agg(jsonb_build_object('id', v.id::text, 'on', v.voted_on::text) order by v.voted_on, v.voted_at nulls last, v.day_seq nulls last, v.id)
                        from core.votes v
                       where v.bill_id = b.id and v.removed_at is null and v.record_kind <> 'unrecorded'), '[]') as votes,
            (now() at time zone j.timezone)::date::text as today
       from core.bills b
       join core.jurisdictions j on j.id = b.jurisdiction_id
       cross join lateral (
         select min(a.acted_on) filter (where 'referral-committee' = any(a.classification)) as committee_from,
                min(a.acted_on) filter (where exists (select 1 from unnest(a.classification) c
                                                       where c like 'committee-passage%')) as committee_to,
                min(a.acted_on) filter (where 'passage' = any(a.classification)) as origin_passed
           from core.bill_actions a
          where a.bill_id = b.id and a.removed_at is null
            and (a.chamber_id is null or a.chamber_id = b.origin_chamber_id)) p
       cross join lateral (
         select min(a.acted_on) as second_from,
                min(a.acted_on) filter (where 'passage' = any(a.classification)) as second_passed
           from core.bill_actions a join core.chambers ch on ch.id = a.chamber_id
          where a.bill_id = b.id and a.removed_at is null and p.origin_passed is not null
            and a.chamber_id <> b.origin_chamber_id and ch.kind <> 'joint'
            and a.acted_on >= p.origin_passed) s
      where b.id = any($1::uuid[])`,
    [billIds],
  );
  const bills = new Map<string, TimelineBill>();
  for (const r of rows) {
    bills.set(r.billId, {
      billId: r.billId,
      committee: phase(r.committeeFrom, r.committeeTo ?? r.originPassed),
      floor: phase(r.committeeTo, r.originPassed),
      second: phase(r.secondFrom, r.secondPassed),
      hearings: r.hearings,
      votes: r.votes,
    });
  }
  const cutoffs = (
    await tx.client.query<Cutoff>(
      `select distinct sc.cutoff_on::text as "on", sc.label, ch.name as "chamberName",
              j.abbr as "legislature", j.name as "legislatureName"
         from core.session_cutoffs sc
         join core.sessions s on s.id = sc.session_id
         join core.jurisdictions j on j.id = s.jurisdiction_id
         left join core.chambers ch on ch.id = sc.chamber_id
        where sc.session_id in (select s.id from core.sessions s
                                 where s.id in (select b.session_id from core.bills b where b.id = any($1::uuid[]))
                                    or s.parent_id in (select b.session_id from core.bills b where b.id = any($1::uuid[])))
        order by 1, 2, 4`,
      [billIds],
    )
  ).rows;
  const today = rows[0]?.today ?? new Date().toISOString().slice(0, 10);
  return { bills, cutoffs, today };
}
