alter table ingest.health_incidents
  drop constraint health_incidents_reason_check,
  add constraint health_incidents_reason_check check (reason in ('stale', 'failing', 'outage'));
