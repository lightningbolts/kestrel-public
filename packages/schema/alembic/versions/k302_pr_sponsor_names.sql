-- Alembic revision k302_pr_sponsor_names (K-302, decision 0377).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- The other full names the people source gives for a person: each openstates/people
-- other_names entry with a first name of two or more letters, and the name a profile URL on
-- Ballotpedia or the legislature's own site spells ("Rafael Santos Ortiz" for Rafy Santos).
-- The people import replaces a person's rows on each run, as it does the roles; the sponsor and
-- cast matcher reads their first names.
create table core.person_other_names (
  person_id uuid not null references core.people on delete cascade,
  name text not null,
  source text not null check (source in ('other_names', 'profile_url')),
  primary key (person_id, name)
);

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.person_other_names from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.person_other_names to kestrel_normalizer;
grant select on core.person_other_names to kestrel_ingest, kestrel_ml, kestrel_web;

-- Puerto Rico sponsor rows that name no sponsor: a status or an event the scraper put in the
-- sponsor list. The reader drops them now (legislators.sponsor_name), so the stored copies go;
-- left in place, the next read of the bill would record each as a removed sponsor. Nothing
-- references core.bill_sponsors. No event is written (rule 5).
delete from core.bill_sponsors s
 using core.bills b
 where b.id = s.bill_id
   and b.jurisdiction_id = 'ocd-jurisdiction/country:us/territory:pr/government'
   and (s.name_raw in ('Retirada por su Autor', 'Retirado por su Autor', 'Nominado')
        or s.name_raw like 'Inspección Ocular:%');

-- SUTRA's page title after a name: "Rafael Hernández Montañez - Sistema Único de Trámite
-- Legislativo". A bill that also stores the plain name, of the same kind, keeps that row alone.
delete from core.bill_sponsors s
 using core.bills b
 where b.id = s.bill_id
   and b.jurisdiction_id = 'ocd-jurisdiction/country:us/territory:pr/government'
   and s.name_raw like '% - Sistema Único de Trámite Legislativo'
   and exists (
     select 1 from core.bill_sponsors o
      where o.bill_id = s.bill_id and o.kind = s.kind and o.id <> s.id
        and o.name_raw = left(s.name_raw, length(s.name_raw) - length(' - Sistema Único de Trámite Legislativo')));
update core.bill_sponsors s
   set name_raw = left(s.name_raw, length(s.name_raw) - length(' - Sistema Único de Trámite Legislativo'))
  from core.bills b
 where b.id = s.bill_id
   and b.jurisdiction_id = 'ocd-jurisdiction/country:us/territory:pr/government'
   and s.name_raw like '% - Sistema Único de Trámite Legislativo';

-- A party delegation as a sponsor ("Miembros PNP", "Miembros PPD", "Miembros MVC") is a body,
-- not a missing person: classed as a committee, as a caucus is (legislators.body_kind).
update core.bill_sponsors s set entity = 'committee'
  from core.bills b
 where b.id = s.bill_id
   and b.jurisdiction_id = 'ocd-jurisdiction/country:us/territory:pr/government'
   and s.name_raw ~ '^Miembros [A-Z]{2,4}$'
   and s.person_id is null and s.committee_id is null and s.entity = 'person';
