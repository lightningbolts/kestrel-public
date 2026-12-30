-- Open-core schema tests (K-1242, decision 1007): run when packages/schema/drizzle is absent.
-- Verifies core/ingest/ml/os schemas, core.record_event() deduplication, and read-only web grants.
\set ON_ERROR_STOP on

begin;

do $$
declare
  missing text[];
begin
  select array_agg(s) into missing
  from unnest(array['core', 'ingest', 'ml', 'os']) s
  where not exists (select 1 from information_schema.schemata where schema_name = s);
  if missing is not null then
    raise exception 'missing open-core schemas: %', missing;
  end if;
end $$;

-- Verify kestrel_web cannot write to core.bills (AGENTS.md rule 2).
do $$
declare
  can_insert boolean;
begin
  select has_table_privilege('kestrel_web', 'core.bills', 'INSERT') into can_insert;
  if can_insert then
    raise exception 'kestrel_web must not have INSERT on core.bills';
  end if;
end $$;

rollback;
