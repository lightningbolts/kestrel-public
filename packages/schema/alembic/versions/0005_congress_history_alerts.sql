-- Alembic revision 0005: no alerts for Congress history (decision 0051). Data only: no table,
-- column, or constraint changes, so packages/schema/schema.sql stays as it is.
--
-- Live BILLSTATUS runs that started before any K-04 bulk backfill had finished recorded the
-- whole history of every bill core did not hold yet (production runs 2 and 96). The pending
-- match_event jobs for those bills, the ones a run introduced, are closed as done with no
-- deliveries, which is what the matcher itself does
-- for a backfill event (rule 5). A change such a run found on a bill an earlier run had
-- already introduced is news, so its job stays pending. The events stay in core.bill_events. A fresh database has no
-- such rows, so this changes nothing there.
update ingest.jobs j
   set status = 'done',
       finished_at = now(),
       locked_by = null,
       locked_at = null,
       last_error = 'skipped: history from a live BILLSTATUS run before the K-04 backfill'
                    ' (decision 0051)'
  from core.bill_events e
  join ingest.runs r on r.id = e.run_id
 where j.kind = 'match_event'
   and j.status = 'pending'
   and j.payload ? 'event_id'
   and e.event_id = (j.payload->>'event_id')::bigint
   and r.adapter = 'govinfo-billstatus'
   and r.kind = 'live'
   and exists (
     select 1 from core.bill_events i
      where i.bill_id = e.bill_id
        and i.run_id = e.run_id
        and i.type = 'bill.introduced'
   )
   and not exists (
     select 1 from ingest.runs b
      where b.adapter = 'govinfo-billstatus'
        and b.jurisdiction_id is null
        and b.kind = 'backfill'
        and b.status in ('succeeded', 'partial')
        and b.finished_at <= r.started_at
   );
