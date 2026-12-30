-- Alembic revision k364_floor_sponsor_kind (K-364, decision 0434).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- A floor sponsor carries a bill in one chamber: not the prime sponsor, not a cosponsor.
alter table core.bill_sponsors drop constraint bill_sponsors_kind_check;
alter table core.bill_sponsors add constraint bill_sponsors_kind_check
  check (kind in ('primary', 'cosponsor', 'requester', 'floor'));

-- Utah's floor sponsors, stored as cosponsors before K-364. Utah has no cosponsors: le.utah.gov
-- names a prime sponsor and a floor sponsor, and nothing else. Only bills the Utah adapter has
-- written (a 'ut-legislature' source id) are re-kinded, because the adapter now writes 'floor'
-- for the same member; left as 'cosponsor', its next read would record a removed cosponsor and an
-- added floor sponsor. A bill only Open States has written keeps its rows, as its next read
-- writes them. No event is written (rule 5), and no row can collide: no 'floor' row exists yet.
update core.bill_sponsors s
   set kind = 'floor'
  from core.bills b
 where b.id = s.bill_id
   and b.jurisdiction_id = 'ocd-jurisdiction/country:us/state:ut/government'
   and s.kind = 'cosponsor'
   and exists (select 1 from core.bill_source_ids k
                where k.bill_id = b.id and k.source = 'ut-legislature');
