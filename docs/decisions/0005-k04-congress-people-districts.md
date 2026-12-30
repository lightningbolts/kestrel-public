# 0005 Congress, legislators, and districts backfill

- Date: 2026-11-19
- Task: K-04

## Context
K-04 loads four sources into `core` as backfill runs:

- govinfo BILLSTATUS bulk XML
- congress-legislators YAML
- openstates/people YAML
- Census TIGER/Line shapes (CD, SLDU, SLDL)

The spec names these sources (section 8) but leaves several choices open:

- how to write reference rows
- the district code format and which plan a district belongs to
- what a senator's "district" is
- how to turn terms into `core.person_roles`
- how BILLSTATUS actions map to Open Civic Data classifications
- when a federal bill counts as dead
- where raw payloads live before R2 exists

The owner answered the senator and action-code questions in the K-04 session.

## Decision

1. **Reference rows are upserted by the importers.**
   - `backfill/seed.py` holds the jurisdictions, chambers, and Congress sessions, and the importers insert them with `on conflict do nothing`. An existing row is never changed.
   - There is a table for every state plus DC and Puerto Rico.
   - Chamber ids:
     - `xx-upper` / `xx-lower`
     - `ne-legislature` for Nebraska
     - `dc-council` for DC
     - `us-lower` (435 seats, 2-year terms) and `us-upper` (100 seats, 6-year terms)
   - Washington has 49 senate seats (4-year terms) and 98 house seats (2-year terms).
   - A Congress session runs from January 3 to January 3, two years later.

2. **District codes and plans.**
   - **Congressional codes** are `WA-7`. A TIGER code of `00` (at large) or `98` (delegate or resident commissioner) becomes `AK-AL`, `DC-AL`, and so on.
   - **State legislative codes** are the TIGER `SLDUST`/`SLDLST` value. A numeric code loses its leading zeros (`034` → `34`); any other code is kept as is (`O-2` in Vermont).
   - **Congressional plans:** each Congress's CD file is its own plan, with `plan_year` the year the Congress starts and `valid_from` its January 3.
   - **State legislative plans:** `plan_year` is the TIGER `LSY` field, with `valid_from` January 1 of that year.
   - **Chaining:** after every load, each plan for a chamber and state ends (`valid_to`) where the next one starts, and the newest stays open. The order of loading does not matter.
   - **Geometry:** shapes are read in NAD83 (the importer checks the `.prj`), transformed to WGS 84, repaired with `ST_MakeValid`, and stored as `geography(MultiPolygon)`.
   - **Centroid:** `centroid` is the TIGER internal point, which always lies inside the district.
   - **Seats:** `seats` is 1, except for `wa-lower`, which is 2. Other multi-member chambers are left at 1 until their state is in scope.
   - **Downloads:** the backfill loaded TIGER2025 CD119, TIGER2026 CD120, and TIGER2026 SLDU and SLDL for every state.

3. **A senator has no district.**
   - `district_id` stays null for senators, and `seat_label` holds the state and class, for example `WA, Class 1`.
   - Delegates and the resident commissioner are `us-lower` members with an `XX-AL` district.

4. **Roles.**
   - **Splitting:** each congress-legislators term becomes one role. A term with `party_affiliations` is split at each change, and the earlier part ends with `party_change`.
   - **Merging:** back-to-back terms in the same seat and party merge into one stretch, with a gap of up to 7 days allowed, because older records start on the day a Congress convened. Unbroken service in a new seat of the same chamber ends the old role with `redistricting`.
   - **Current roles:** a role is current when its end is still ahead. Its `end_date` is null, so the scheduled end of the term is not stored; a term's length comes from `core.chambers.term_years`.
   - **Openstates/people:** stretches are kept as the source lists them. They are only clipped where two overlap in one chamber, to satisfy the exclusion constraint. A role is split at each party start date that falls inside it, and the earlier part ends with `party_change`.
   - **Departed state legislators:** when an import reads every file in a state's listing with no errors, an open role in that state's chambers whose person is not in the listing ends on the import day with `end_reason = 'other'`. A partial or failed import skips this check and counts `departed_check_skipped`.
   - **Skipped records:** a role with no start date or no party is left out and counted in the run. The earliest congress-legislators records have no party; those terms are left out, and a person with no party at all is skipped.
   - **District links:** only current roles link to a district (the one in effect today). Past roles keep `district_id` null, because the maps they served under are not loaded.
   - **Party names:** `Democrat` is stored as `Democratic`. Other names are stored as the source writes them.
   - **Titles:** a leadership title (congress-legislators `leadership_roles`, openstates `extras.title`) goes on the current role.

5. **BILLSTATUS actions.**
   - **Duplicates:** BILLSTATUS records most steps twice, once from the chamber's own system and once as a Library of Congress summary code. `congress/actions.py` maps the Library of Congress codes to Open Civic Data classifications and chambers, with this table:

     | Codes | Classification |
     | --- | --- |
     | `Intro-H`, `1000`, ... | `introduction` |
     | `5000`, `14000` | `committee-passage` |
     | `8000`, `17000` | `passage` |
     | `9000`, `18000` | `failure` |
     | `28000` | `executive-receipt` |
     | `31000` | `executive-veto` |
     | `32000`–`35000` | veto override passage or failure |
     | `36000`, `41000` | `became-law`, or `executive-signature` when the text is "Signed by President." |

     Chamber actions with no code are classified by their opening words, which covers receipt and referral.
   - **Merging:** two actions with the same date, chamber, and normalized text merge into one, and their classifications combine, when they come from different systems or carry different codes. A repeat from the same system with the same code is a second `occurrence`.
   - **Hash:** `action_hash` follows rule 8, with the fields joined by a newline, the same as in K-03 and K-05.
   - **Committees** come from BILLSTATUS, keyed `govinfo/<systemCode>`, with subcommittees linked to their parent. `kind` is `fiscal` for appropriations, budget, Ways and Means, and finance committees, `rules` for Rules, and `policy` otherwise.
   - **Sponsors** match `core.people` by bioguide id. A cosponsor who withdrew and joined again keeps only the later entry.
   - **Not loaded yet:** text versions (K-12) and roll call votes (K-07).

6. **Federal stage.**
   - The shared stage machine reads the classifications. A simple resolution (H.Res., S.Res.) is final once its chamber agrees, so it stops at `passed_origin`.
   - Once a Congress has ended, a measure still below `passed_both` becomes `dead` (below `passed_origin` for a simple resolution).
   - After a veto, a `became-law` action moves the bill to `enacted`, with `executive_action = 'veto_overridden'`.
   - `session_law_cite` is `Public Law 119-50` or `Private Law ...`.

7. **One write per change.** The BILLSTATUS importer hashes each snapshot (SHA-256 of canonical JSON) and skips a bill whose `content_hash` is unchanged (the hash includes each sponsor's matched person id, so a sponsor matched after a later legislators import rewrites the bill), so `changed_at` moves only on a real change. The other importers use `is distinct from` upserts, and replace a person's roles only when they differ. Backfill writes no events. The BILLSTATUS importer refuses to run as anything but a backfill until K-08 adds events.

8. **Raw payloads and fetching.**
   - **Raw store:** payloads go to a filesystem store (`data/raw/sha256/<2>/<sha256>`, ignored by git) before parsing, with one `ingest.raw_objects` row each. The R2 store uses the same keys, so moving to R2 is a configuration change. `--offline` re-imports from stored payloads without a fetch.
   - **User-Agent:** `Kestrel/<version> (+https://<KESTREL_BOT_DOMAIN>/bot; <SCRAPER_CONTACT_EMAIL>)`, the same variables as K-05. A fetch without both is refused. The fetcher reads robots.txt and waits at least 1 second per host.
   - **Run adapter ids:** `govinfo-billstatus` (the id K-09's bill page maps), `congress-legislators`, `openstates-people`, and `census-tiger`.

9. **Shared code.** K-04 keeps its helpers in `kestrel_ingest/backfill/` and its BILLSTATUS commit path in `congress/store.py`. When K-05's `pipeline/` and `snapshot.py` merge, these move onto the shared run log, raw store, HTTP client, and `commit_snapshot`, so that `core` has one writer path. Done in decision 0008: `congress/store.py` now hands each BILLSTATUS `BillSnapshot` to `pipeline.commit.write_snapshot`.

## Consequence
- Every current member of Congress and every Washington legislator has a party, a term start, and a current district or Senate seat. `python -m kestrel_ingest.backfill verify` checks this, along with the three-district Seattle lookup.
- Past roles carry no district link, so a "who represented this district in 2015" query is not possible until older plans are loaded.
- The district finder (K-10) can rely on `valid_from`/`valid_to` to choose the map in effect on a date. On January 3, 2027, the 120th Congress map takes over without a code change.
- The federal stage of a bill from an ended Congress is final. A live runner (K-07) that sees a later action on such a bill would be wrong, and none can happen.
