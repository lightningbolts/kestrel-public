-- Alembic revision k233_person_roles_district: a district's roles by index (K-233, decision 0311).
-- The vote map looks up the roles of each district no cast is placed on, to say whether it was
-- vacant on the vote date or held by a delegate.
create index person_roles_district on core.person_roles (district_id);
