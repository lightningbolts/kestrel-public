-- Production runs migrations with an 8 s statement and lock timeout, and the ingest jobs keep
-- short write transactions open on these tables nearly all the time, so the first deploy of this
-- revision timed out waiting for a lock and rolled back. Take every lock up front, in one order,
-- and allow a minute for writers to finish (decision 0050). Writers wait meanwhile; readers wait
-- only for the access exclusive locks below, which follow writers that already hold the version
-- lock. The work itself takes about a second. The text tables are locked in the order the web
-- reads them in one transaction (diffs on the bill page, then sections, then a draft's lines), so
-- a page that already read one never waits on a lock the migration took before it.
set local lock_timeout = '60s';
set local statement_timeout = '5min';
lock table core.bill_versions in share row exclusive mode;
lock table core.bill_version_diffs in access exclusive mode;
lock table core.bill_version_sections in access exclusive mode;
lock table core.bill_version_lines in access exclusive mode;

-- One printed-line map per version (decision 0050). Element i of each array is one printed line:
-- its page, its line number, and its character range in the clean text, in text order.
create table core.bill_version_line_maps (
  version_id uuid primary key references core.bill_versions on delete cascade,
  pages smallint[] not null,
  lines smallint[] not null,
  char_starts integer[] not null,
  char_ends integer[] not null,
  check (cardinality(pages) = cardinality(lines)
     and cardinality(lines) = cardinality(char_starts)
     and cardinality(char_starts) = cardinality(char_ends))
);
alter table core.bill_version_line_maps alter column pages set compression lz4;
alter table core.bill_version_line_maps alter column lines set compression lz4;
alter table core.bill_version_line_maps alter column char_starts set compression lz4;
alter table core.bill_version_line_maps alter column char_ends set compression lz4;

insert into core.bill_version_line_maps (version_id, pages, lines, char_starts, char_ends)
select version_id,
       array_agg(page order by char_start, page, line),
       array_agg(line order by char_start, page, line),
       array_agg(char_start order by char_start, page, line),
       array_agg(char_end order by char_start, page, line)
  from core.bill_version_lines
 group by version_id;

drop table core.bill_version_lines;

-- The old table's columns, one row per printed line, for readers and amendment drafts.
create view core.bill_version_lines as
select m.version_id, u.page, u.line, u.char_start, u.char_end
  from core.bill_version_line_maps m
 cross join lateral unnest(m.pages, m.lines, m.char_starts, m.char_ends)
       as u(page, line, char_start, char_end);

-- New rows compress with lz4, which is faster than pglz and about as small on bill text.
-- Rows already stored keep pglz until they are rewritten.
alter table core.bill_version_sections alter column body set compression lz4;
alter table core.bill_version_diffs alter column hunks set compression lz4;

-- Default privileges already grant these; granting again in schema.sql's order keeps the
-- privilege lists identical, so the drift check compares equal.
revoke all on core.bill_version_line_maps, core.bill_version_lines
  from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.bill_version_line_maps, core.bill_version_lines
  to kestrel_normalizer;
grant select on core.bill_version_line_maps, core.bill_version_lines
  to kestrel_ingest, kestrel_ml, kestrel_web;
