-- K-908, decision 0809. Fail fast on a busy writer.
set local lock_timeout = '10s';
set local statement_timeout = '10min';

alter table ml.member_vote_refreshes add column history_at timestamptz;
create table ml.vote_history_retries (
  jurisdiction_id text primary key,
  attempts integer not null default 1,
  retry_at timestamptz not null
);

create table ml.map_retries (
  scope text primary key,
  attempts integer not null default 1,
  retry_at timestamptz not null
);
grant select, insert, update, delete on ml.map_retries to kestrel_ml;
grant select on ml.map_retries to kestrel_web;
grant select, insert, update, delete on ml.vote_history_retries to kestrel_ml;
grant select on ml.vote_history_retries to kestrel_web;
