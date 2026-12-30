# 0339 Write the legislature-issued keys on the archbox too

## Context

The deploy workflow's worker job writes the legislature-issued API keys (decision 0045) to
`/var/lib/kestrel/openstates-keys.env` on the worker server, Kestrel-1. Kestrel-1 has been down
since 2026-11-26, and the archbox runs the worker's jobs in its place. The archbox never got the
keys, so the Indiana (`in-iga`) and New York (`ny-nysenate`) adapters skipped every run with "no
key", although `INDIANA_API_KEY` and `NEW_YORK_API_KEY` were set in GitHub.

## Decision

A new deploy job, `archbox-keys`, runs on the archbox runner after `plan` and pipes the same four
optional secrets into `infra/worker/openstates-keys.sh` with
`OPENSTATES_KEYS_FILE=$HOME/.config/kestrel/openstates-keys.env`. The script is unchanged: values
travel on stdin, the file is mode 600, and only names are printed. The archbox's job units set
`OPENSTATES_KEYS_FILE` to that path. The job does not depend on `migrate` or `worker`, so the keys
reach the archbox even when the worker job fails.

## Consequence

Indiana and New York run on the archbox from the next deploy on. The keys now sit on two hosts.
The archbox already holds the production database URLs, so this adds no new kind of secret
there. When the archbox stops standing in for Kestrel-1, remove the job.
