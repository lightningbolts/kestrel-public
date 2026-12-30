-- Test data for K-318: a one-chamber legislature shaped like the D.C. Council, whose Open States
-- actions say "Final Reading" (reading-3) and never "passage". Synthetic names; tests only.
-- docs/decisions/0391-dashboard-sponsors-own-chamber-and-medians.md
--
-- Council Period 26: B 1-5, Lu Hale prime sponsor. B n had its final reading 14n days after
-- introduction (B 1-4; median 35). PR 1, a resolution, was adopted the day it was introduced.

insert into core.jurisdictions (id, kind, name, abbr, fips, timezone, legislature_name) values
  ('ocd-jurisdiction/country:us/district:dc/government', 'district', 'District of Columbia', 'dc', '11', 'America/New_York', 'Council of the District of Columbia');

insert into ingest.runs (id, adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
overriding system value values
  (3182, 'openstates', 'ocd-jurisdiction/country:us/district:dc/government', 'live', 'succeeded',
   '2026-11-20 05:00Z', '2026-11-20 05:20Z', 'test');

insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
  ('dc-council', 'ocd-jurisdiction/country:us/district:dc/government', 'unicameral', 'Council', 'Councilmember', 13);

insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date) values
  ('00000000-0000-7000-8000-000000318026', 'ocd-jurisdiction/country:us/district:dc/government', '26', 'Council Period 26', 'regular', true, '2025-01-02', null);

insert into core.people (id, full_name, sort_name, last_run_id) values
  ('00000000-0000-7000-8000-000000318011', 'Lu Hale', 'Hale, Lu', 3182);
insert into core.person_roles (person_id, chamber_id, party, start_date) values
  ('00000000-0000-7000-8000-000000318011', 'dc-council', 'Democratic', '2025-01-02');

insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        classification, stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'ocd-jurisdiction/country:us/district:dc/government', '00000000-0000-7000-8000-000000318026', 'dc-council',
       t, n, t || ' ' || n, 'Street safety amendment act ' || t || n,
       case t when 'PR' then '{resolution}'::text[] else '{bill}' end,
       case when t = 'B' and n = 5 then 'in_committee' else 'enacted' end,
       '2025-02-03'::date + n, '2025-09-01'::date + n, '\x00', now(), 3182
  from (values ('B', 5), ('PR', 1)) as k(t, m), generate_series(1, m) as n;

insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, classification,
                               action_hash, last_run_id)
select b.id, 1, b.introduced_on + case b.bill_type when 'B' then 14 * b.base_number else 0 end,
       'dc-council', 'chamber', 'Final Reading', '{reading-3}',
       sha256(convert_to(b.id::text || 'final', 'UTF8')), 3182
  from core.bills b
 where b.session_id = '00000000-0000-7000-8000-000000318026' and b.stage = 'enacted';

insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
select b.id, '00000000-0000-7000-8000-000000318011', 'Hale', 'primary', 1
  from core.bills b where b.session_id = '00000000-0000-7000-8000-000000318026' and b.bill_type = 'B';
