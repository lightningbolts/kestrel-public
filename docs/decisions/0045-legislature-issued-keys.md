# 0045 Legislature-issued API keys for DC, Indiana, New York, and Virginia

- Date: 2026-11-21
- Task: K-37

## Context

Decision 0043 left four jurisdictions out of the hourly Open States runs because their pinned
scrapers (`OPENSTATES_SCRAPERS_SHA` 7760a72f in `infra/openstates/Dockerfile`) need an API
key, and AGENTS.md rule 1 said Kestrel "never depends on a keyed third-party API at run time".
Their history still comes from the K-03 dump, but nothing keeps it current.

Each of these keys is issued by the legislature itself, free, to anyone who asks. The owner
approved an amendment to rule 1 for exactly that kind of key, and has put three of them in the
GitHub `production` environment as `DC_API_KEY`, `NEW_YORK_API_KEY`, and `VIRGINIA_API_KEY`.
`INDIANA_API_KEY` follows once Indiana replies.

What the pinned scrapers read (found by reading the source at that commit; nothing of it is
imported or copied into a Kestrel package, rule 22):

| State | Variable | How the key is sent | Scrapers we run |
| --- | --- | --- | --- |
| DC | `DC_API_KEY` | `Authorization` header to `lims.dccouncil.gov/api/v2`, in `get_session_list` and the bills scraper. The bills scraper reads it when the module loads, so without it the dc module does not import at all | `bills` (votes come with the bills) |
| Indiana | `INDIANA_API_KEY` | `x-api-key` header to `api.iga.in.gov`, in `get_session_list` and every API call | `bills` (roll calls come with the bills) |
| New York | `NEW_YORK_API_KEY` | `key` query parameter to `legislation.nysenate.gov/api/3`, in `get_session_list` and every API call. The scraper redacts it from scrapelib's log and from request errors | `bills` (Senate and Assembly votes come with the bills) |
| Virginia | `VA_API_KEY` (our secret `VIRGINIA_API_KEY`) | `WebAPIKey` header to `lis.virginia.gov`, in the `bills` scraper only | `bills` (votes come with the bills) |

Virginia's `get_session_list` also sends a `WebAPIKey` header, but that one is a constant
written into the scraper source (the same constant the events scraper uses), not read from the
environment. It is the LIS site's own public web key, issued to no one, like Georgia's. Decision
0043 counted it as a keyed dependency; it is not one under rule 1, as amended or before. So
the `csv_bills` scraper would run without any key. We still run `bills`, which reads the
issued key, as the owner asked.

Georgia's bills scraper sends a bearer token it gets from `legis.ga.gov`, with a key computed
from constants in the site's own public JavaScript. It reads nothing from the environment, no
key is issued or stored, and it stays scheduled as decision 0043 said.

From December 1, 2026, the NY Senate limits each Open Legislation key to 10 requests per second
and 4 at once, with no daily quota, and asks clients to handle HTTP 429. It will reject
`full=true` on bill, hearing, and transcript listings and search, `full=true` on calendar
listings and agenda search, `detail=true` on calendar search, and `fullBill=true` on bill update
feeds; clients should take the default listing and fetch each item. The pinned New York scraper
sets `full=True` on the bill listing in two places: `get_session_list` (one listing per
biennium with `limit=1`, to see which sessions have bills) and the bills scraper's listing of a
whole session. It uses none of the other options: its update-window branch, which we do not
use, already reads the update feed with `detail=false` and no `fullBill`, then fetches each
bill. It does not list hearings, transcripts, or calendars from the bills scraper.

## Decision

1. **Rule 1, amended.** A free API key that a legislature issues itself, to anyone who asks,
   with no payment, is allowed. Each such key is stored only as a GitHub Actions secret in the
   `production` environment, never in the repo, and a state whose key is missing is skipped,
   not failed. Every other keyed or paid source is still out, and a new source still needs the
   owner's yes. AGENTS.md rule 1 says so and points here.
2. **One env file, for the scraper container only.** The deploy workflow's worker job gets a
   new step, "Write the Open States keys". It pipes one `NAME=value` line per secret over ssh's
   stdin to `infra/worker/openstates-keys.sh` on the worker, so no value is ever on a command
   line `ps` can see, and Actions masks the secrets in the log. The script:
   - maps each secret to the variable its scraper reads (`VIRGINIA_API_KEY` becomes
     `VA_API_KEY`; the other three keep their names);
   - rewrites `/var/lib/kestrel/openstates-keys.env` (`OPENSTATES_KEYS_FILE`) in full, mode 600,
     owned by the deploy user, with only the keys that have a value. A removed secret takes its
     key out at the next deploy;
   - takes only plain key characters (`A-Z a-z 0-9 . _ ~ + / = -`), because Docker reads the
     file without quotes and expands `$`; a value with anything else is not written, and the
     message names the secret, never the value;
   - prints only names. The file lives in `/var/lib/kestrel`, which the deploy user owns
     (`infra/worker/bootstrap.sh`), not in root's `/etc/kestrel`, so no server needs a manual
     root step. It exits 3 only when it cannot write the file, and the step then warns instead
     of failing the deploy.

   Only the `openstates-scraper` service in `infra/docker-compose.worker.yml` reads the file
   (`env_file`, `required: false`, Compose 2.24 or newer). `run.sh` and cron load
   `worker.env` only, so no Kestrel service ever sees a key.
3. **Scheduled only when keyed, and only where robots.txt allows.**
   `infra/openstates/scheduled-all.sh` lists `ny` and `va` with `bills`, in name order with the
   other states. At each pass it checks, with `grep`
   on the file as text (it never sources it or prints a value), that the state's variable has a
   non-empty value. If not, it logs `openstates <abbr>: skipped: no key (<VAR> in <file>)` to
   `openstates-all.log` and goes on, without taking a slot. `job.sh scrapers-status` lists for
   New York and Virginia whether the key is present, by name only, and says DC and Indiana are
   not scheduled.

   DC and Indiana are not scheduled (review of PR 56). The deploy workflow and the keys script
   still store their keys, so either can start with a one-line change once it is allowed:
   - `lims.dccouncil.gov/robots.txt` is `User-agent: *` / `Disallow: /`. Rule 12 forbids the
     scraper's calls there, and the wrapper would refuse them anyway.
   - `api.iga.in.gov/robots.txt` answers HTTP 403 with "Invalid API key" to a request without
     the key. The wrapper follows the standard library and reads 401 or 403 as disallow-all, so
     every run would stop at session discovery. Whether to read robots.txt with the key, or to
     treat an authentication 403 as "no robots.txt", is an owner decision once Indiana issues
     the key.
4. **A silent first run.** Nothing new is needed: decision 0043's baseline rule (no live cursor
   plus a finished Open States backfill run means `run_kind="backfill"`) is per jurisdiction and
   covers these four, whose history K-03 loads from the dump like every other state. A
   parametrized test checks it for each.
5. **New York's December 2026 change and 2027 session: two patches, inside the GPL
   boundary.** Kestrel code may not change Open States code, but `infra/openstates/` already
   holds the GPL scrapers.
   `infra/openstates/patches/ny-listings-without-full.patch` changes the pinned New York scraper
   only:
   - `get_session_list` asks the same one-item listing without `full=True`; it only checks that
     a listing has items.
   - The bills scraper lists a session with `full=False`, then fetches each listed bill on its
     own (`bills/{year}/{basePrintNo}`, as the update-window branch does), so it gets the same
     full bill record as before.

   `infra/openstates/patches/ny-2027-session.patch` adds the 2027-2028 biennium (scraped name
   `2027`). New York's `get_session_list` lists 2027 as soon as the Senate has a 2027 bill, and
   Open States 7.0.0 rejects a whole run that discovers a session missing from the metadata, so
   without it every New York run would fail from then on. Each run decides at start-up which
   sessions are active: 2025-2026 until 2027-02-01 (late actions on 2026 bills), 2027-2028 from
   2027-01-01. The 2027 entry has no `assembly_speaker` until the Assembly elects one in
   January 2027; until then the scraper warns and Assembly roll calls keep the title.

   The image copies `patches/` and applies every patch with `patch -p1 --forward --fuzz=0`
   before `uv sync`; a patch that does not apply exactly fails the build. Bumping
   `OPENSTATES_SCRAPERS_SHA` means checking whether upstream has made the same change and
   dropping or redoing the patch.
6. **TLS is verified for the keyed states.** The pinned DC, New York, and Virginia scrapers pass
   `verify=False`, and the DC and Virginia requests carry the key. In a run for `dc`, `in`,
   `ny`, or `va`, the wrapper (`kestrel_os_update.py`) sets `verify=True` on every request, its
   own robots.txt read included. Their hosts (`lis.virginia.gov`, `lims.dccouncil.gov`,
   `legislation.nysenate.gov`, `nyassembly.gov`) served complete certificate chains on
   2026-11-22. Other states keep the scraper's own setting: hosts for Alaska, Connecticut,
   Illinois, Ohio, and Oklahoma served incomplete chains that day, and those runs send no key.
7. **Pacing stays at 1 request per second per host** (rule 12). The image's wrapper
   (`kestrel_os_update.py`) paces every request through `requests`, whatever the scraper's own
   `SCRAPELIB_RPM` says, and the scrapers are single-threaded, so New York sees at most one
   request per second and one at a time, far under 10 per second and 4 at once. A 429 is
   therefore unlikely. Whether scrapelib retries a 429 was not checked; if a run fails on one,
   it shows in the New York log and the next due pass runs again.

## Consequence

- Once this merges and deploys, New York and Virginia start at the next hourly pass after
  `k03-done`, each with a silent baseline run first. DC and Indiana wait (decision item 3).
- **Owner step:** on the existing worker, create `/var/lib/kestrel/openstates-keys.env` once as
  root (the command above), then rerun the deploy workflow. Until then the deploy step warns and
  the four states stay skipped.
- **Owner decision:** the technical spec, section 1 ("The no-API rule") and section 2, still
  says no source may need a key. It ranks above AGENTS.md, so it needs the same amendment.
  This pull request does not edit the spec.
- **New York scrape length.** A whole biennium is about 20,000 to 30,000 bills. Before the patch
  the scraper already fetched one Assembly vote page per bill from `nyassembly.gov`; now it also
  fetches each bill from `legislation.nysenate.gov`. The two hosts are paced separately, so a
  full scrape stays at roughly one second per bill, some 6 to 9 hours, longer than the 6-hour
  cadence. Its state lock keeps it to one run at a time, but New York holds one of the two
  dispatcher slots most of the time while in session. If that starves other states, raise
  `OPENSTATES_MAX_PARALLEL` or move New York to the update-window scraper in a later task.
- **Unverified until the first runs:** whether New York's and Virginia's API hosts'
  `robots.txt` let our User-Agent in (the wrapper refuses a disallowed URL; read the state logs
  after the first day), whether the patched listing items carry `basePrintNo` as the API documentation shows
  (a `KeyError` in the New York log would mean they do not), and whether the patched image
  builds (the patch applies to the pinned commit with no fuzz; the image itself was not built
  for this change).
- **Known risk: TLS checks off for other states.** Scrapers for about 30 other states pass
  `verify=False` somewhere. They send no key, and every scrape is stored as a raw payload first
  (rule 3), but someone on the network path could change their data. Turning verification on
  for them means checking each host's chain first, since five failed on 2026-11-22.
- **New York after December 1, 2026** depends on the patch above. If the Senate also rejects
  something the patch does not cover, New York's runs fail in its log from that date and the
  other states are unaffected.
