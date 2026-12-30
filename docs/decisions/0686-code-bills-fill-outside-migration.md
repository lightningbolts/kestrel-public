# 0686 Fill the code bill list outside its migration

- Date: 2026-12-09
- Task: K-695
- Builds on: K-694 (`core.statute_code_bills`), rule 23

## Context

Migration `k694_code_bills` created `core.statute_code_bills` and filled it with one insert over
every stored statute link. In production (2.2 million links) the insert passed the statement
timeout after 22 minutes, the migration's transaction rolled back, and `alembic_version` stayed at
`k652_statute_codes`. The revision has never applied in production; CI builds fresh databases.

## Decision

- Edit the unapplied `k694_code_bills` revision to create the table and grants only. Rule 23 forbids
  editing a merged migration because a database that already ran it would differ from the file;
  no persistent database ran this one, so the edit changes nothing anywhere it applied.
- New command `python -m kestrel_ingest.statutes code-bills` fills the table one jurisdiction and
  one commit at a time. Run it once after the deploy; statute loads and the daily `statutes links`
  step keep it current through `refresh_activity`.

## Consequence

Between the deploy and the end of the fill, a code's front page lists no bills. Large fills belong
in a command with per-unit commits, not in a migration statement.

**Amended 2026-12-09 (K-697):** the second deploy, with no fill, also timed out: creating the
table's foreign keys needs a lock on `core.jurisdictions`, `core.sessions` and `core.bills` that
waits for every open transaction that wrote them, and statute fetch processes held transactions
open for hours. The unapplied revision now creates the table with no foreign keys. The table is
derived and rebuilt from the links, and the page joins `core.bills`, so a row for a removed bill
shows nothing and leaves at the next rebuild.

**Amended 2026-12-09 (K-712):** the K-697 edit came too late for production: deploy a0443c23 had
already applied the first version, so production's `core.statute_code_bills` has
`statute_code_bills_bill_id_fkey`, `statute_code_bills_jurisdiction_id_fkey` and
`statute_code_bills_session_id_fkey`, which a fresh database and `schema.sql` lack. Editing a
revision is safe only when no persistent database ran it, and that has to be checked against
production's `alembic_version`, not assumed. The new revision `k712_code_bills_fks` drops each key
`if exists` (a no-op on a fresh database), so every database converges on `schema.sql`. Each drop
takes a brief ACCESS EXCLUSIVE lock on the referenced table, which every page reads. A DO block
cannot COMMIT inside Alembic's per-migration transaction, so dropping one key per attempt would
hold each dropped key's locks through the later keys' waits and sleeps. Instead each attempt drops
all three keys in one `alter table` statement with a 3 s `lock_timeout`; a failed attempt rolls
back its subtransaction, releasing every lock it took, and sleeps 10 s before the next (up to 30).
The drops are ordered jurisdiction, session, bill, so `core.bills` is locked last and a wait on
either other table never holds it. Context for the
priority: on 2026-12-09 kestrel.joinclick.co was down about 9 hours when the Supabase Small
compute ran out of disk read budget, and the same repeated job reads used 247 of the plan's 250 GB
monthly egress, so lock waits that queue page reads are now treated as outages in the making.
