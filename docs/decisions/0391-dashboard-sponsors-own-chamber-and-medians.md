# 0391 Dashboard sponsors under their own chamber, and median days that describe bills

- Date: 2026-11-30
- Task: K-318. Builds on decisions 0070 (dashboard metrics) and 0180 (normalized figures).

## Context

Production on 2026-11-30 (read-only) showed three wrong dashboard figures.

1. **Sponsors under the wrong chamber.** On the Oklahoma dashboard, "Sponsor success" listed
   Senators under the House and Representatives under the Senate. 18 of 36 `sponsor_success` rows
   under `ok-lower` and 2 of 4 under `ok-upper` named a member of the other chamber. "Most active
   sponsors" and "Bipartisan sponsorship" listed two members under both chambers. The three panels
   grouped a member's bills by each bill's origin chamber. Oklahoma names the second chamber's
   floor author as a primary sponsor after a bill passes its first chamber, so those authors were
   listed under the first chamber, with near 100% "success" on bills that had already passed it.
2. **Median days to pass a chamber.** The median was 0 for Ohio, South Carolina and the U.S.
   Senate, and missing for D.C.
3. **Puerto Rico** shows 1 enacted bill of 5,898.

What the code and fixtures show:

- **Ohio** (`oh-solar`), **South Carolina** (`sc-statehouse`) and **Congress** (govinfo
  BILLSTATUS) set `introduced_on` from the introduction or filing date, so an ordinary bill
  cannot get 0 days. The zeros come from simple and concurrent resolutions adopted on the day they
  are offered:
  - Ohio classifies "Introduced / Adopted" as both `introduction` and `passage`. The 136th General
    Assembly listing holds 580 House and 478 Senate simple resolutions, against 1,043 House and
    494 Senate bills.
    - In the South Carolina report fixtures, all 34 House simple resolutions read "Introduced and
      adopted". In the Senate, 11 simple resolutions read "Introduced and adopted" and 5
      concurrent resolutions read "Introduced, adopted, sent to House".
    - In the U.S. Senate, "Submitted in the Senate, considered, and agreed to" on the day it is
      submitted is the usual path for an S.Res.
  - These resolutions are most of the passed set, so the median is 0.
- **D.C.** comes only from Open States. Bills and actions carry `dc-council`. The upstream DC
  scraper classifies "Final Reading" as `reading-3`, and no DC action is ever `passage`. So no
  bill had a first-chamber passage date, and the panel wrote no row. The 1,202 enacted bills
  reach `enacted` through `became-law`, which needs no passage action.
- **Puerto Rico**: `pr-sutra` fetches only measures with an event in its 7-day window. Nearly
  every Puerto Rico bill comes from the Open States backfill, whose upstream Puerto Rico scraper
  (`scrapers/pr/bills.py`) misses the enactment texts:
  - It tests `re.match("Ley N", ...)`, which never matches the source's "Ley 1-2025".
  - It tests "Enviado al Gobernador", which misses "Enviado a la Gobernadora".
  - Kestrel keeps Open States' classes as they are (`openstates/source.py`, `KNOWN_CLASSES`).
  - Texts in the recorded `pr-sutra` fixtures, and the class Kestrel's own rules
    (`adapters/pr_sutra/actions.py`, `kind_of`) give each:
    - "Ley 1-2025": `executive-signature`, enacted. This is likely the one enacted bill in
      production.
    - "Enviado a la Gobernadora": `executive-receipt`.
    - "Notificado a la Gobernadora": none.
    - "Firmado por el Presidente de la Cámara" and "Firmado por el Presidente del Senado": none.
      These are presiding officers' signatures, correctly not enactment.
    - "Se dispone que sea enrolado", "Texto de Aprobación Final en Cámara/Senado" and "Aprobado
      sin enmiendas": none.
    - "Aprobado por Cámara/el Senado en Votación Final" and "Aprobada por Cámara por unanimidad":
      `passage`.
  - The fixtures hold no "Firmado por el Gobernador" text and no veto.

## Decision

1. **A member's sponsorships count under their own chamber.**
   - "Most active sponsors", "Sponsor success" and the member list of "Bipartisan sponsorship"
     credit a member with a bill (as prime sponsor) only when the bill began in the chamber the
     member sat in. The figure is grouped under that chamber.
   - The chamber a member sat in is their role in the bill's legislature on the day the bill was
     introduced, or their latest role there when no role covers that day
     (`metrics.SPONSOR_CHAMBER`).
   - Taking the role per bill, not per session, keeps a member who moved from the House to the
     Senate correct: each bill counts under the chamber they sat in when it was introduced. A
     member is never listed under a chamber they did not sit in.
   - The Oklahoma floor author is not credited with the first chamber's passage. The Senate
     author's own Senate bills still count.
   - Two cases keep the old grouping:
     - A bill whose origin chamber is unknown or a joint chamber counts under the member's
       chamber.
     - A member with no role in the legislature counts under the bill's origin chamber, since
       nothing says otherwise.
   - The per-chamber bipartisan share of bills (`grp = '*'`) is about bills, not members. It
     still counts every matched sponsor of a bill under the bill's origin chamber.
2. **Time to passage leaves out simple and concurrent resolutions.**
   - Bills whose `classification` includes `resolution` or `concurrent resolution` are left out
     (`NOT_IN_PASSAGE_TIME`).
   - A lobbyist asks how long a bill takes to clear a chamber. A resolution adopted on the day it
     is offered is not a bill moving through committees, and including resolutions turned the
     median into "0".
   - Joint resolutions stay in: they amend a constitution or have the force of law, and they move
     like bills.
   - The `passed` count beside the median, and the national map's time to passage mode, count the
     same bills.
3. **A one-chamber legislature's final reading is its passage.**
   - The passage date is still the first `passage` action in the origin chamber.
   - When there is none and the origin chamber is `unicameral`, the first `reading-3` (Final
     Reading) action in that chamber counts instead.
   - This fixes D.C. without changing a two-chamber legislature, where a third reading can come
     before the vote.
   - It is a fallback, so a one-chamber legislature whose source does classify `passage`
     (Nebraska) keeps it.
4. **Puerto Rico is a follow-up in `services/ingest`, not fixed here.** Classification lives in
   ingest, which this task does not edit. The fix for the Mac session:
   - Reclassify Open States Puerto Rico actions with `kestrel_ingest.adapters.pr_sutra.actions.kind_of`.
     Do this either in `openstates/source.py` `_bill()` for jurisdiction `pr`, or in a restage
     pass over the stored actions.
   - Alternatively, run a one-off `pr-sutra` backfill over every measure of the current session
     so its own rules apply.
   - Add a rule for a joint resolution's law number (for example "Resolución Conjunta N-YYYY")
     only after a recorded page shows that wording, as the adapter's rules require.
   - The stage pass then moves the bills with "Ley N-YYYY" to `enacted`.

## Consequence

- Everything stays precomputed (rule 25).
- The hourly job recounts each legislature at least once a day (`needs_count`: a scope counted
  for another day is recounted), so the corrected figures appear within a day of the deploy with
  no manual step. `python -m kestrel_ml.dashboards --all` recounts at once.
- The figure ids are derived from scope, panel, chamber, group and measure. A member who moves
  to their own chamber gets a new figure id. Figures for bills that do not move keep theirs.
- The member figures now read one `core.person_roles` lookup per prime sponsorship, through the
  `(person_id, chamber_id, start_date)` index.
- Puerto Rico's enacted count stays wrong until the ingest follow-up lands.
