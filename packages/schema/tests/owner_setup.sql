-- Simulate a non-superuser owner for the tables and functions the RLS helpers touch.
do $$ begin if not exists (select from pg_roles where rolname='kestrel_owner') then create role kestrel_owner nologin; end if; end $$;
grant usage on schema app, public to kestrel_owner;
alter table app.memberships owner to kestrel_owner;
alter table app.invitations owner to kestrel_owner;
alter table app.users owner to kestrel_owner;
alter function app.role_in(uuid) owner to kestrel_owner;
alter function app.guest_client(uuid) owner to kestrel_owner;
alter function app.accept_invitation(bytea) owner to kestrel_owner;
alter function app.user_for(text) owner to kestrel_owner;
-- app.version_has_drafts reads both draft tables as the owner for the normalizer (decision 0280).
alter table app.amendment_drafts owner to kestrel_owner;
alter table app.draft_revisions owner to kestrel_owner;
alter function app.version_has_drafts(uuid, uuid[]) owner to kestrel_owner;
-- The bot's sender lookup reads channel_identities as its owner (K-78), and the workspaces as
-- the matched member.
alter table app.channel_identities owner to kestrel_owner;
grant select on app.workspaces to kestrel_owner;
alter function app.bot_senders(text, text) owner to kestrel_owner;
-- app.ai_served bumps the served count of app.ai_outputs as its owner, for a signed-out reader (K-700).
alter table app.ai_outputs owner to kestrel_owner;
alter function app.ai_served(uuid[]) owner to kestrel_owner;
-- K-940: app.calendar_feed_owner() looks up the feed as its owner, then reads the workspaces as
-- the matched member (workspaces force row-level security on their owner).
alter table app.calendar_feeds owner to kestrel_owner;
alter function app.calendar_feed_owner(text) owner to kestrel_owner;
