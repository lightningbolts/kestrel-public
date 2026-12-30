-- Alembic revision 0002: the daily partition maintenance job, on hosts that preload pg_cron.
-- core.bill_events gets monthly partitions with three made ahead; maintenance keeps them coming.
-- Without pg_cron (local Docker, CI) this does nothing, and the worker's cron runs the call.
do $$
begin
  if current_setting('shared_preload_libraries') ~ '(^|[ ,])pg_cron($|[ ,])' then
    create extension if not exists pg_cron;
    perform cron.schedule('kestrel-partman-maintenance', '17 3 * * *', 'call partman.run_maintenance_proc()');
  end if;
end $$;
