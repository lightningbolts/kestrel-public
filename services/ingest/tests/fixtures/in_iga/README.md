# Indiana fixtures (K-127, decision 0163)

- `shape/*.json`: **hand-written, not recorded.** Every IGA API call, robots.txt included,
  needs the legislature-issued key `INDIANA_API_KEY` (decisions 0045 and 0076). The key exists
  only as a GitHub `production` secret, so the K-127 session could not record from the API, and
  the API's documentation site (`docs.api.iga.in.gov`) answers 403 to robots.txt, so it was not
  read either. The files follow the field names the pinned Open States Indiana scraper reads in
  production (`OPENSTATES_SCRAPERS_SHA` 7760a72f): the bill listing (`items`, `billName`,
  `link`, `nextLink`), the bill (`originChamber`, `authors`, `versions`, `latestVersion`,
  `actions.link`) and its actions (`description`, `date`, `chamber.name`). The meeting
  listing and agenda shapes (`meetings-2027.json`, `meeting-2027-01-14.json`) are guesses: the
  scraper names the endpoint but never reads it. Every bill, name and action is made up for
  the tests. They test the runner's logic, not the source.

To replace `shape/` with recorded payloads (one run, with the key in the environment, during a
session so the day has meetings):

    INDIANA_API_KEY=... uv run python -m kestrel_ingest.adapters.in_iga.record \
      services/ingest/tests/fixtures/in_iga/recorded 2027 HB1001 SB0001 HC0001 --day 2027-01-14

Then check the shapes against `parse.py` (and the hint reader in `todays_items`), point the
tests at the recorded files, and pick a before-and-after pair from two days. The key is never
written to a file.
