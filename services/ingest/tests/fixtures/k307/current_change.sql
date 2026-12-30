-- K-307 (decision 0380): a scheduled scrape of the current session finds a new action on
-- HB 4001 of 2025-2026, news a live run must still announce.
insert into os.opencivicdata_billaction (id, description, date, classification, "order",
  bill_id, organization_id) values
  ('a3000000-0000-4000-8000-000000000001', 'Reported with recommendation with substitute H-1',
   '2025-03-05', '{committee-passage}', 2, 'ocd-bill/8e4d2b21-3c5f-4a6b-8d7e-2025000000b1',
   'ocd-organization/2b6bf3c5-4c1d-5e2f-9a7b-8c9d0e1f2a31');
update os.opencivicdata_bill set updated_at = now()
  where id = 'ocd-bill/8e4d2b21-3c5f-4a6b-8d7e-2025000000b1';
