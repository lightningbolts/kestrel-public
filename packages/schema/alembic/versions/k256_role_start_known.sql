-- Alembic revision k256_role_start_known: a role start date the source did not give (K-256,
-- decision 0334). The people import sets a start date for a role the source lists without one
-- (the start of the current term, or the day before an ended role's end); start_known = false
-- marks that date as Kestrel's, so the web app does not show it as "since" and the name matcher
-- counts the member as seated before it.
alter table core.person_roles add column start_known boolean not null default true;
