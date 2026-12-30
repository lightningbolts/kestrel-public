-- Alembic revision 0003: Supabase installs pgcrypto in the extensions schema, which only the
-- postgres role has on its search path (docs/decisions/0030-extensions-search-path.md).
-- uuid_v7() takes its random bytes from the built-in gen_random_uuid(), so ids need no extension,
-- and each login role gets extensions on its search path for pgp_sym_encrypt and
-- pgp_sym_decrypt. A schema that does not exist (local Postgres keeps pgcrypto in public) is skipped.
create or replace function public.uuid_v7() returns uuid
language plpgsql volatile as $$
declare
  ts bigint := floor(extract(epoch from clock_timestamp()) * 1000);
  b bytea := uuid_send(gen_random_uuid());
begin
  b := set_byte(b, 0, ((ts >> 40) & 255)::int);
  b := set_byte(b, 1, ((ts >> 32) & 255)::int);
  b := set_byte(b, 2, ((ts >> 24) & 255)::int);
  b := set_byte(b, 3, ((ts >> 16) & 255)::int);
  b := set_byte(b, 4, ((ts >> 8) & 255)::int);
  b := set_byte(b, 5, (ts & 255)::int);
  b := set_byte(b, 6, (get_byte(b, 6) & 15) | 112);   -- version 7
  b := set_byte(b, 8, (get_byte(b, 8) & 63) | 128);   -- variant 10
  return encode(b, 'hex')::uuid;
end $$;

alter role kestrel_scraper    set search_path = "$user", public, extensions;
alter role kestrel_ingest     set search_path = "$user", public, extensions;
alter role kestrel_normalizer set search_path = "$user", public, extensions;
alter role kestrel_ml         set search_path = "$user", public, extensions;
alter role kestrel_web        set search_path = "$user", public, extensions;
alter role kestrel_billing    set search_path = "$user", public, extensions;
-- A role skips a schema on its path that it has no usage on, and Supabase grants extensions only
-- to its own roles.
do $$
begin
  if exists (select from pg_namespace where nspname = 'extensions') then
    grant usage on schema extensions to kestrel_scraper, kestrel_ingest, kestrel_normalizer,
      kestrel_ml, kestrel_web, kestrel_billing;
  end if;
end $$;
