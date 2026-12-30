-- Alembic revision k252_schema_revision: the database's migration revision, for the worker
-- schema guard (K-252, docs/decisions/0328-schema-guard-for-worker-jobs.md).

-- The Alembic revisions this database records. public.alembic_version belongs to the migration
-- owner and the worker roles cannot read it, so this runs as the owner. It reads the table only
-- when it exists (a database built from schema.sql alone has none). Every role may call it: a
-- revision id is not a secret.
create function ingest.schema_revision() returns text[]
language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
declare
  found text[];
begin
  if to_regclass('public.alembic_version') is null then
    return '{}'::text[];
  end if;
  execute 'select coalesce(array_agg(version_num::text), ''{}'') from public.alembic_version'
    into found;
  return found;
end
$$;
