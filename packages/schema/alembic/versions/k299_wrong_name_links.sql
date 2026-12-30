-- K-299, decision 0374: the initial rule of decision 0332 took a middle initial, a second family
-- name or a word of an office title as a member's first initial. These printed forms were linked
-- to the wrong person in production (audit of 2026-11-30). Each goes back to no person, only where
-- it is linked to that wrong person in that jurisdiction; the catch-up relink links the right one.
-- No event is written (rule 5).
with wrong(jurisdiction_id, name_raw, full_name) as (values
    ('ocd-jurisdiction/country:us/territory:pr/government', 'Ensol Rodríguez Torres', 'Ramón Torres'),
    ('ocd-jurisdiction/country:us/territory:pr/government', 'Angel L. Bulerín Ramos', 'Lourdes Ramos'),
    ('ocd-jurisdiction/country:us/territory:pr/government', 'Sergio E. Estévez Vélez', 'Elizabeth Rosa Vélez'),
    ('ocd-jurisdiction/country:us/state:ma/government', 'Middlesex District Attorney Marian Ryan', 'Danny Ryan'),
    ('ocd-jurisdiction/country:us/state:ma/government', 'Marian T. Ryan, Middlesex District Attorney', 'Danny Ryan'),
    ('ocd-jurisdiction/country:us/state:ma/government', 'Marian T. Ryan, Middlesex County District Attorney', 'Danny Ryan'),
    ('ocd-jurisdiction/country:us/state:ma/government', 'Middlesex District Attorney Marian T. Ryan', 'Danny Ryan'))
update core.bill_sponsors s set person_id = null
  from wrong w, core.bills b, core.people p
 where b.id = s.bill_id and b.jurisdiction_id = w.jurisdiction_id
   and s.name_raw = w.name_raw and p.id = s.person_id and p.full_name = w.full_name;

-- Michigan Senate roll calls that print several members' names run together as one cast. A run
-- of family names is no one member, so the party and district copied from the wrong one go too.
with wrong(name_raw, full_name) as (values
    ('Outman Runestad Victory', 'Roger Victory'),
    ('Moss Polehanki Shink Singh', 'Sam Singh'),
    ('Hoitenga Johnson Lindsey', 'Jonathan Lindsey'),
    ('Hoitenga Huizenga Johnson Lindsey', 'Jonathan Lindsey'))
update core.vote_casts c set person_id = null, party_at_vote = null, district_at_vote = null
  from wrong w, core.people p, core.votes v
 where p.full_name = w.full_name and c.person_id = p.id and c.name_raw = w.name_raw
   and v.id = c.vote_id and v.chamber_id like 'mi-%';
