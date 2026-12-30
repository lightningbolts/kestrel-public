# 0712 Open the parts that help the public most and help competitors least

## Context

On 2026-12-10 the owner asked which parts of Kestrel to open-source. The goal is to give the public the
most help while giving competitors the least new advantage. Kestrel reads only free public data, so a
competitor can already get the inputs. What a competitor cannot get cheaply is the work built on top of
them: fetch scheduling and pacing, change detection, the normalizer, alerts, the web app, and the
fiscal-note and testimony coverage that no free tool has.

An inventory of `services/ingest` on 2026-12-10 found:

- 54 adapters have a `parse.py` that turns an official payload into snapshot records. Apart from each
  other, these modules import only `snapshot`, `identity`, `version_labels`, `dates`,
  `congress.votes` (vote mapping), and small helpers (`backfill.seed.BY_ABBR`,
  `jurisdiction_id`, `ordinal`, `SEATS`, and `pipeline.normalize.clean`).
- Fetching, scheduling, pacing, run logs, and commits live in `live.py`, `hearings.py`, `record.py`,
  `fast/`, and `pipeline/`. Those modules are kept apart from the parsers.
- `statutes/` holds readers for 45 state codes plus the US Code.
- The recorded fixtures take 95 MB.

Open States already publishes GPL scrapers for every state. A competitor that wants bill status can
start from those today, so opening our bill-status parsers gives them little they lack.

## Decision

Three parts become public, in this order. Everything else stays closed.

| Part | Why open it | License |
| --- | --- | --- |
| Rules: bill identity, Washington version labels, legislative dates, vote mapping (yea, yes, Y to aye), action hash | Lets researchers and journalists match bills across sources the same way we do. Competitors gain little: the rules are short, and anyone who studies the sources finds them. | Apache-2.0 |
| State code and US Code readers (`statutes/`) | Many state codes are hard to get in bulk. Readers that turn them into structured sections help legal-aid groups, researchers, and journalists. Law navigation is not what customers pay Kestrel for. | AGPL-3.0 |
| Bill-status parsers (each adapter's `parse.py`, the snapshot model, the helpers above) with their fixtures | Lets anyone parse official feeds, and outside fixes arrive when a legislature changes its format. Open States already covers this ground, so competitors gain little. | AGPL-3.0 |

These stay closed: every `live.py`, `hearings.py`, `record.py`, and `api.py`; `fast/`, `pipeline/`,
`backfill/` (other than the helpers that move with the parsers), `alerts/`, `notify/`, `insights/`,
`reports/`, `fiscal/`, `testimony/`, `lobbying/`, `people/`, `orgs.py`, and the whole web app. Fiscal
notes, testimony, and hearings are what set Kestrel apart, so their readers stay closed until the owner
decides otherwise. We do not publish a bulk data export, because it would hand over the freshness work
as well.

AGPL-3.0 for the parsers and code readers lets nonprofits, newsrooms, and researchers use them freely.
A company that builds a closed hosted product on them must publish its own source, and many companies
ban AGPL code outright. Click Platforms holds the copyright, so Kestrel's own use is not bound by the
license. Outside contributions to the AGPL parts need a contributor license agreement that grants Click
Platforms the right to relicense. Without it, accepted patches would bind Kestrel too. The rules package
is small enough that Apache-2.0 costs nothing and gets the widest use.

The code moves into `packages/civic-rules`, `packages/civic-statutes`, and `packages/civic-parsers` in
this repo, and `kestrel_ingest` imports from those packages. This keeps one copy. A CI job mirrors each
folder to its own public repository with a fresh history (`git subtree split`), so the history of this
repo is never published. Making a public repository and turning on the mirror publish code, so the
owner does both by hand.

Fixes to Open States scrapers that we find while running them go upstream as pull requests. This helps
the public and gives no competitor anything that is not already public.

## Consequence

- The license scan (`scripts/checks/licenses.py`) would fail on our own AGPL packages. Each one is named
  in `scripts/checks/license-allowlist.txt` with this decision as the reason. Rule 22 still holds: none of
  them imports Open States code.
- A package folder may hold no hostnames of our servers, no contact addresses, no key names, and no
  notes about which sites block us. A check scans the three folders for these before every mirror push.
- A fixture is published only when the source's terms allow it to be shared. A fixture that may not be
  published stays in the closed repo, and its test runs there.
- Tasks K-745, K-746, and K-747 carry out the three parts.
