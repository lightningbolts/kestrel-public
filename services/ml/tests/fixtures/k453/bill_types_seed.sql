-- Test data for K-453 (services/ml/tests/test_k453_bill_type_figures.py), loaded after the K-11,
-- K-51 and K-318 seeds. Synthetic names; tests only (AGENTS.md rule 10).
-- docs/decisions/0509-dashboard-bill-type-filter.md
--
-- Oklahoma gains HJR 1 (a joint resolution), SM 1 (a memorial) and SN 1 (a nomination, in no
-- group but "All"), all in committee. With K-318's 27 bills, 5 simple resolutions and 1
-- concurrent resolution, the session has 36 measures: 27 bills and 8 resolutions.
--
-- The D.C. Council gets one ward drawn on its district map, Ward 1, held by Lu Hale, who is
-- also prime sponsor of PR 1. Ward 1's bills are then every measure of the session: B 1-4 had
-- their final reading 14n days after introduction and PR 1 was adopted the day it was offered.

insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        classification, stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
values
  ('ocd-jurisdiction/country:us/state:ok/government', '00000000-0000-7000-8000-000000318025', 'ok-lower',
   'HJR', 1, 'HJR 1', 'A joint resolution relating to roads', '{joint resolution}', 'in_committee',
   '2025-02-10', '2025-05-02', '\x00', now(), 3181),
  ('ocd-jurisdiction/country:us/state:ok/government', '00000000-0000-7000-8000-000000318025', 'ok-upper',
   'SM', 1, 'SM 1', 'A memorial relating to roads', '{memorial}', 'in_committee',
   '2025-02-11', '2025-05-03', '\x00', now(), 3181),
  ('ocd-jurisdiction/country:us/state:ok/government', '00000000-0000-7000-8000-000000318025', 'ok-upper',
   'SN', 1, 'SN 1', 'A nomination to the roads board', '{nomination}', 'in_committee',
   '2025-02-12', '2025-05-04', '\x00', now(), 3181);

insert into core.districts (id, chamber_id, plan_year, valid_from, valid_to, code, name, seats, geom, centroid)
values ('00000000-0000-7000-8000-000000453001', 'dc-council', 2022, '2022-01-01', null, '1', 'Ward 1', 1,
        ST_GeogFromText('MULTIPOLYGON(((-77.05 38.9,-77.0 38.9,-77.0 38.95,-77.05 38.95,-77.05 38.9)))'),
        ST_GeogFromText('POINT(-77.025 38.925)'));

update core.person_roles set district_id = '00000000-0000-7000-8000-000000453001'
 where person_id = '00000000-0000-7000-8000-000000318011' and chamber_id = 'dc-council';

insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
select b.id, '00000000-0000-7000-8000-000000318011', 'Hale', 'primary', 1
  from core.bills b where b.session_id = '00000000-0000-7000-8000-000000318026' and b.bill_type = 'PR';
