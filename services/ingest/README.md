# services/ingest

Adapters, normalizer, job runner, dispatcher, and report jobs. The only writer of `core` and `ingest`.

## Open States backfill (K-03)

- `scripts/openstates/restore-dump.sh` restores the dump into the staging database as `os`.
- `python -m kestrel_ingest.openstates.backfill --manifest <file>` loads `os` into core, one
  backfill run per state, with no events.
- `python -m kestrel_ingest.openstates.report --manifest <file> --out <file>` writes rows and
  disk size per state.
- `python -m kestrel_ingest.openstates.record_fixture` records real rows as a test fixture.

Decisions: `docs/decisions/0004-k03-openstates-backfill.md`.
