# 0502 Run New Hampshire from the archbox, not the worker server

- Date: 2026-12-03
- Task: K-443. Builds on decisions 0189 (the NH adapter) and 0388 (one host runs the jobs).

## Context

The worker crontab moved back to Kestrel-1 at 22:10 UTC on 2026-12-03. From then on every
`nh-gencourt` run there failed with "Remote end closed connection without response" (42 in two
hours), after 89 straight successes from the archbox. One request to `https://gc.nh.gov/` from
Kestrel-1 got an empty reply (curl exit 52); the same request from the archbox got 200. The site
refuses the Azure address; our code and pacing are unchanged.

## Decision

1. The New Hampshire line is commented out of `infra/cron/crontab`, so Kestrel-1 stops sending
   requests the site refuses.
2. The archbox runs the same command on the same schedule as the systemd timer
   `kc-nh-gencourt` (owner, 2026-12-03: "Yes, run NH on archbox"), from its `~/kestrel-cron`
   checkout, which `kc-update` keeps on the newest deployable main. Its first run, 49625,
   succeeded.
3. `test_k315_crontab.py` lists the job in a new `OFF` set and checks that it has no active line.

## Consequence

New Hampshire depends on the archbox being up. If NH later accepts the worker server's address
(or a request to the General Court's webmaster gets it allowed), put the line back, drop it from
`OFF`, and turn the archbox timer off.
