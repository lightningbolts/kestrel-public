-- Alembic revision k1050_link_reads (K-1050; see the .py file and decision 0917).

set local statement_timeout = '15min';

-- The versions each code's links were last built from, with what they were built from: the bill,
-- the stored text's hash, the sections revision, and the code's cite finder version, or a mark
-- that the version is still to be read. A live version whose row is missing or differs is read
-- again; nothing else is (store.refresh_links). No foreign keys: rows of versions that are no
-- longer live are deleted by the links pass (decision 0686).
create table ingest.statute_link_versions (
  jurisdiction_id text not null,
  version_id uuid not null,
  bill_id uuid not null,
  text_sha256 bytea,
  sections_rev integer not null,
  finder text not null,
  read_at timestamptz not null default now(),
  primary key (jurisdiction_id, version_id)
);
grant delete on ingest.statute_link_versions to kestrel_ingest, kestrel_normalizer;

-- One update per statement, not per row: a version's split is replaced by one delete and one insert
-- (decision 0313), so a rewrite moves the revision twice and writes each version row twice.
create function core.bump_sections_rev() returns trigger
language plpgsql as $$
begin
  update core.bill_versions v set sections_rev = v.sections_rev + 1
   where v.id in (select distinct c.version_id from changed c);
  return null;
end $$;

-- A version's sections revision (core.bill_versions.sections_rev), moved by three triggers whenever
-- a statement inserts, updates or deletes any of its sections, so a reader can tell that they
-- changed without reading them. Adding a column with a constant default is a catalog change in
-- Postgres 17 (no rewrite, no scan), but it needs a brief ACCESS EXCLUSIVE lock, and while it waits
-- for that lock every read of the table queues behind it. So all the locks are taken in one
-- block, the sections first (only their writers wait) and core.bill_versions, which every bill page
-- reads, last. Each lock is waited for at most 2 s. A failed attempt rolls back its
-- subtransaction, which releases every lock it took, then steps aside for 10 s with none held and
-- tries again, up to 60 times (decision 0063). A writer that holds the two tables the other way
-- round can deadlock with an attempt; that is one more failed attempt. This block is the file's
-- last statement, so the locks it does get are held only until the commit that follows.
set local lock_timeout = '2s';

do $$
begin
  for attempt in 1..60 loop
    begin
      lock table core.bill_version_sections in share row exclusive mode;
      create trigger bill_version_sections_rev_insert after insert on core.bill_version_sections
        referencing new table as changed
        for each statement execute function core.bump_sections_rev();
      create trigger bill_version_sections_rev_update after update on core.bill_version_sections
        referencing new table as changed
        for each statement execute function core.bump_sections_rev();
      create trigger bill_version_sections_rev_delete after delete on core.bill_version_sections
        referencing old table as changed
        for each statement execute function core.bump_sections_rev();
      alter table core.bill_versions add column sections_rev integer not null default 0;
      return;
    exception when lock_not_available or deadlock_detected then
      raise notice 'core.bill_versions or its sections are busy (attempt %); retrying in 10 s',
        attempt;
    end;
    perform pg_sleep(10);
  end loop;
  raise exception 'core.bill_versions or its sections stayed locked; run the deploy again';
end
$$;
