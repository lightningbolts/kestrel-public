-- The host of each text fetch job (decision 0093). urlsplit(url).hostname in SQL: lower case,
-- with no user, password, or port, and a retired host mapped to the one the fetcher calls
-- (beta.ilga.gov to www.ilga.gov, MOVED_HOSTS in text/fetch.py), so pacing rows match. Null for
-- any other kind, or a payload with no version.
alter table ingest.jobs add column host text;

create function ingest.url_host(url text) returns text
language sql immutable as $$
  select case h when 'beta.ilga.gov' then 'www.ilga.gov' else h end
  from lower(substring(url from '^[A-Za-z][A-Za-z0-9+.-]*://(?:[^/?#@]*@)?([^/?#:]+)')) as h
$$;

create function ingest.job_host() returns trigger
language plpgsql as $$
begin
  if new.host is null and new.payload ->> 'version_id'
      ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then
    select ingest.url_host(v.url) into new.host
      from core.bill_versions v where v.id = (new.payload ->> 'version_id')::uuid;
  end if;
  return new;
end
$$;

create trigger jobs_host before insert on ingest.jobs
  for each row when (new.kind = 'fetch_text') execute function ingest.job_host();

update ingest.jobs j set host = ingest.url_host(v.url)
  from core.bill_versions v
  where j.kind = 'fetch_text' and j.status in ('pending', 'running') and j.host is null
    and j.payload ->> 'version_id' ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
    and v.id = (j.payload ->> 'version_id')::uuid;

create index jobs_host_claim on ingest.jobs (host, priority, run_after, id)
  where status = 'pending' and host is not null;
create index jobs_hostless_claim on ingest.jobs (priority, run_after)
  where status = 'pending' and host is null;
