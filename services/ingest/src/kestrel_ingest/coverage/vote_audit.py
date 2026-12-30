"""Read-only, all sessions. Keep zero rows for writers with no remaining mistakes."""

from kestrel_ingest.pipeline.vote_committees import COMMITTEE_VOTE, FLOOR_LINKED, UNRESOLVED

AUDIT = f"""
select j.id as jurisdiction, coalesce(r.adapter, 'unknown') as writer,
       count(*) filter (where v.committee_id is null and ({COMMITTEE_VOTE})) as committee_on_floor,
       count(*) filter (where {FLOOR_LINKED}) as floor_in_committee,
       count(*) filter (where starts_with(body.source_key, '{UNRESOLVED}')) as unresolved
  from core.jurisdictions j
  left join (core.chambers c join core.votes v on v.chamber_id = c.id
             and v.record_kind = 'roll_call' and v.removed_at is null)
    on c.jurisdiction_id = j.id
  left join core.committees body on body.id = v.committee_id
  left join ingest.runs r on r.id = v.last_run_id
 group by j.id, coalesce(r.adapter, 'unknown')
 order by 1, 2
"""
