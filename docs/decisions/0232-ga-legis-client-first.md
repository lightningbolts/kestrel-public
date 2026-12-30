# 0232 Georgia fast adapter: the API client first, the parser after the fixtures

- Date: 2026-11-26
- Task: K-115
- Builds on: decisions 0045 (Georgia's site token), 0149 (GA row, section 1), 0150 (the fast
  adapter framework), 0151 (no change to GA)

## Context

The owner approved the decision 0149 build order on 2026-11-26 and chose to build every fast
adapter in parallel, one session per task. K-115 is Georgia's.

The Georgia General Assembly's site is an Angular app that reads its own JSON API at
`www.legis.ga.gov/api`. A read of its public `main.<hash>.js` on 2026-11-26 gave:

- The token call: `GET api/authentication/token?key=<k>&ms=<ms>`, where `k` is the hex SHA-512
  of `"QFpCwKfd7f" + environment.obscureKey + "letvarconst" + ms`. It answers a JSON string. Every
  other call sends it as `Authorization: Bearer <token>`. On a 401 the site derives a new token
  and repeats the call.
- The endpoints K-115 names: `Vote/list/<chamber>[/<sessionId>]`, `Vote/detail/<id>`,
  `Legislation/Search/<pageSize>/<pageIndex>` (POST, a filter body such as `{"sessionId": n}`,
  page index from 0, 204 for an empty page) and `Legislation/detail/<id>`, plus `sessions`.
- `/robots.txt` returns the app's HTML page, so nothing is disallowed (0149: "No robots.txt").
- A call without the token answers 401.

The key is computed from constants the site publishes to every visitor. No one issues it and
nothing is stored, so rule 1 allows it (decision 0045).

This session could not record fixtures. Its tool sandbox refused to run the token derivation
against the live site. The site answers 401 without the token, so no real payload could be
recorded. Rule 14 needs real fixtures before any parser test. A parser written against guessed
field names would break the "do not invent a rule" line in AGENTS.md section 2.

## Decision

1. K-115 lands in two steps. This PR adds only the parts that do not depend on the payloads'
   shape:
   - `adapters/ga_legis/api.py`: the constants, the token key, every endpoint URL, and
     `GeorgiaClient`. The client wraps `PoliteClient`, so it keeps robots.txt, 1 request per
     second and the rule 13 User-Agent. It derives the token on first use and again once on a
     401, and raises `TokenFailed` when the token call stops answering a token. `ShapeChanged`
     is the error the parser will raise when a response loses a field it reads.
   - `adapters/ga_legis/record.py`: the one-time fixture recorder (sessions, both chambers'
     `Vote/list`, a few `Vote/detail`, every `Legislation/Search` page and a few
     `Legislation/detail`). It never writes the token.
   - `PoliteClient.get` and `post` take optional `headers`, which can never replace the
     User-Agent.
2. The second step comes after the fixtures are recorded. It adds the parser, the live runner
   (`Vote/list` each chamber every 2 minutes, the search sweep every 10 minutes, a detail call
   for each change), the registry entry, the `ingest.freshness_targets` migration and
   `schema.sql` row, the spec section 5 line, and the commented cron line.
3. The registry entry waits for step 2. Adding it would make `ga-legis` Georgia's primary
   source in `pipeline/precedence.py` before any runner writes Georgia bills. Open States would
   then only fill empty fields, and Georgia's stages would stop moving.

## Consequences

- K-115 stays open in `docs/TASKS.md`.
- The owner, or a session allowed to call the API, runs
  `python -m kestrel_ingest.adapters.ga_legis.record <dir>` once, then again with a session id,
  and commits the gzipped files under `services/ingest/tests/fixtures/ga_legis/`.
- The change-detection pair needs two recordings on different days with a change between
  them. Georgia's 2027 session opens on 2027-01-11, so the pair can come from the first
  session week. Until then, a pair out of session may show no change.
- If the site rotates its JavaScript constants, the token call fails and the run stops with an
  error that names `api.py`. The fix is a new read of `main.<hash>.js`.
