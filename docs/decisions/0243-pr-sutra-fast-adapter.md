# 0243 Puerto Rico SUTRA fast adapter

Date: 2026-11-27

Task: K-150.

## Context

On 2026-11-26 the owner approved the order in decision 0149 and chose to build every fast adapter in parallel. Decision 0149 lists Puerto Rico as SUTRA (`sutra.oslpr.org`, the Oficina de Servicios Legislativos), with new measures found by sequential id and actions found only by re-crawling. Decision 0151 found that the measure search filters by event date (`/medidas?fecha_evento_desde=…&fecha_evento_hasta=…`), which makes the search a change list. It set a target of 5 to 15 minutes for actions.

The site was checked again on 2026-11-27, when the fixtures were recorded:

- **Access.** SUTRA is official and free, and needs no key (rule 1). robots.txt allows every agent except on `/SutraFiles/*`, `/SutraFilesGen/*`, `/admin`, and `/login`. Every document link (the filed texts, reports, and vote records) is under the first two paths.
- **Validators.** None. Every page is `Cache-Control: no-store`, with no ETag and no Last-Modified, so there is no conditional GET.
- **The list page.** It names 50 measures and links the next page. With events dated 2026-11-17 it held 165 measures on 4 pages. A day with no events lists none. Each list page is about 1.4 MB. The `show_details=1` view adds each measure's events, but at about 87 KB a measure it costs as much as the measure pages.
- **A measure page** (`/medidas/{id}`) gives:
  - the measure's kind and number (`Proyecto de la Cámara (PC0164)`), the cuatrienio, the filing date, and the title;
  - each event with its date, its time for a meeting, its committee, its tally (a favor, en contra, abstenidos, ausentes), and its document links;
  - its authors, in the page's embedded data.
- **An unused id** answers HTTP 200 with "Medida no encontrada".

## Decision

1. **Change list.** Cron starts `python -m kestrel_ingest.adapters.pr_sutra.live` every 5 minutes. Each run reads these, at 1 request a second with the Kestrel User-Agent:
   - **Today's list:** every page of the measures with an event dated today, in Puerto Rico's own date. A measure new to that list is fetched at once. One already fetched is fetched again once its last fetch is 10 minutes old, because a second event on the same day does not change the list. So an event posted with that day's date is stored within 15 minutes, which is the freshness target (spec section 5, `ingest.freshness_targets`).
   - **The lookback list, once an hour:** the measures with an event dated in the 7 days before today. SUTRA posts some events days after their date, and today's list never shows such an event. A measure new to this list is fetched at once; one already fetched is fetched again once a day. A late-posted event therefore arrives within an hour on a measure the window did not hold, and within a day otherwise.
   - **The probe:** the ids after the highest one seen, one at a time, until SUTRA answers "Medida no encontrada". This finds a filing whose "Radicado" event is not posted yet.
   - **Budget:** a run fetches at most 120 measure pages, probes included. Measures never fetched go first, then the oldest; the rest wait for the next run.
2. **Raw first, and a first run that writes no events.**
   - Every list page and measure page is stored raw before it is parsed (rule 3).
   - A measure whose snapshot is unchanged writes nothing (rule 4).
   - The first run (no cursor) is a backfill (rule 5).
3. **A measure seen for the first time after the backfill is history first.** Some measures in a live run were never written by this adapter: a bill the Open States backfill holds, or an old measure first listed for a late event. Each one is committed twice in the run. The first commit is a backfill of everything dated before today. The second is a live commit of the whole page, so only today's events alert. A measure filed in the lookback window that core does not hold yet is a new filing. It is committed live in full and alerts as a new bill.
   - The cost: an event SUTRA posts late, dated before today, on such a measure is stored without an alert, once.
   - Without this rule, every Open States action whose chamber differs from ours (point 6) would alert again.
4. **Spanish text as published.**
   - Descriptions, titles, committee names, and author names are stored as SUTRA prints them, never translated.
   - Dates are `date` in `America/Puerto_Rico` (rule 7). Meeting times are localized there (UTC−4, no daylight time).
5. **The action table** (`adapters/pr_sutra/actions.py`) maps SUTRA's Spanish event names to Open Civic Data classes. Every pattern in it was seen in the recorded fixtures. Some examples:

   | Spanish event | Class |
   | --- | --- |
   | Radicado | filing, introduction |
   | Referido a Comisión(es) | referral-committee |
   | Informe … rendido | committee-passage-favorable |
   | Aprobado por … en Votación Final, Confirmado por … | passage |
   | Cuerpo de Origen concurre con enmiendas | concurrence |
   | Enviado a la Gobernadora | executive-receipt |
   | Ley N-YYYY | executive-signature, with the law number as the session law citation |

   - Meetings (Vista Pública, Reunión Ejecutiva, Inspección Ocular) are stored as actions, and also as hearings when they have a time.
   - An event that matches no pattern is still stored as an action, with no class.
   - **Vetoes are not mapped.** No fixture holds a veto, so no wording is guessed (AGENTS.md section 2). A veto stays unclassed until a recorded one shows its wording.
6. **Chambers.**
   - An event that names one chamber ("Aparece en Primera Lectura del Senado", "Aprobado por Cámara") belongs to that chamber.
   - "… enviado al Senado / a la Cámara" belongs to the sending chamber and moves the measure.
   - "Cuerpo de Origen" belongs to the origin chamber.
   - Any other event belongs to the chamber the measure is in.
   - The measure types are:

     | Codes | Type | Origin chamber |
     | --- | --- | --- |
     | PC, PS | bills | House or Senate, by the C or S |
     | RC, RS | simple resolutions | their own chamber; the stage stops at passage there |
     | RCC, RCS | joint resolutions | by the C or S |
     | RKC, RKS | concurrent resolutions | by the C or S |
     | NM | nominations | the Senate |

   - Open States assigns most actions to the bill's own chamber, so second-chamber actions hash differently in the two sources (rule 8). As the primary source, SUTRA takes over Open States rows whose hash matches. An Open States row whose hash does not match stays as that source's live row, a duplicate of ours. Point 3 keeps those duplicates from alerting. Removing them is left to a follow-up, or to the owner's call on whether Open States should keep loading Puerto Rico.
7. **Votes are tallies only.** SUTRA gives no member names. Each event with a tally is a roll call with its reported counts and no casts, so `counts_match` is null. The labels map as follows: a favor → aye, en contra → nay, abstenidos → abstain, ausentes → absent (rule 9).
8. **Versions are listed, never fetched.**
   - These events' documents are stored as versions, with their URLs: Radicado, Entirillado, Texto de Aprobación Final, the enrolled text, and the Ley. Reports and vote records are not versions.
   - Every such URL is disallowed by robots.txt, so `text.fetch.fetch_text` now fails a SUTRA document for good without a request. That includes the SUTRA links Open States lists.
   - The shared polite client cannot be relied on here. Python's `robotparser` takes the first matching line and reads `*` literally, so SUTRA's `Allow: /` ahead of its `Disallow` lines lets every path through, `/admin` included.
   - Because of that, two Word files recorded from `/SutraFilesGen/` for the text tests (#112) were fetched against the site's rules. They stay as fixtures for the Word readers. The test that fetched them through a job now checks that a job refuses them.
9. **Sessions.** The cuatrienio is the session: `2025-2028`, from 2025-01-13 to 2028-12-31, the same identifier Open States uses, so the two sources' copies are one bill (rule 6). `PC0164` keys as type PC, number 164.
10. **Cron stays commented out.** The line is in `infra/cron/crontab`, not deployed until the owner says so (decision 0149, section 1).

## Consequence

- Puerto Rico has a fast adapter with a 15-minute target in session. The parser, idempotency, change-detection, backfill-silence, probe, budget, and first-sight tests run on fixtures recorded once (`services/ingest/tests/fixtures/pr_sutra`).
- These still need a live run:
  - a 15-minute end-to-end check in session;
  - SUTRA's real posting lag;
  - the wording of a veto;
  - the duplicate actions against Open States;
  - the owner's word to turn on the cron line.
- The robots.txt misreading in `kestrel_ingest/http.py` affects every host whose robots.txt uses `*` or puts `Allow: /` first. It is outside this task. Fixing it needs the owner's call, because a correct reading may block paths other adapters fetch today.
