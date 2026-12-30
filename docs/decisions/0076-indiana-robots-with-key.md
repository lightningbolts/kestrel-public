# 0076: Read Indiana's robots.txt with its API key

## Context

Decision 0045 left Indiana unscheduled: without the key, `api.iga.in.gov/robots.txt` answers
HTTP 403 "Invalid API key", which the scraper wrapper reads as disallow-all, so every run would
stop at session discovery. It named two ways out: read robots.txt with the key, or treat an
authentication 403 as "no robots.txt". On 2026-11-23 Indiana issued the key, the owner stored it
as the `INDIANA_API_KEY` secret, and chose to read robots.txt with the key.

## Decision

- In an Indiana run, the wrapper (`infra/openstates/kestrel_os_update.py`) sends the key in the
  `x-api-key` header, as the pinned scraper does, on its robots.txt read of `api.iga.in.gov`
  only (`ROBOTS_KEYS`). The header goes only over verified TLS: a keyed run verifies TLS on
  every request (decision 0045), and a run that does not sends no key. That read never follows
  a redirect, since requests keeps custom headers across one, even to another host or to plain
  HTTP; a redirect stops the run with a message instead.
- Whatever that read answers is obeyed like any other host's robots.txt. Rules are followed; a
  401 or 403 still disallows everything, so if Indiana answers 403 even with the key, the run
  stops at session discovery and logs it. Other Indiana hosts (`iga.in.gov`) are read without
  the key.
- Indiana is scheduled with the `bills` scraper (its roll calls come with the bills), only when
  `INDIANA_API_KEY` is in the keys file, like New York and Virginia. `job.sh scrapers-status`
  lists whether the key is present, by name only.

## Consequence

Indiana's first live run is a silent baseline (decision 0043) and starts after K-03 finishes.
If the keyed robots.txt read still answers 403, the other option from decision 0045 needs an
owner decision.
