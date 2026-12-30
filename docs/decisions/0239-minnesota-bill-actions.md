# 0239 Minnesota bill actions from the journals and the Revisor

- Date: 2026-11-26
- Task: K-130. Builds on decisions 0149 (section 1 checklist, MN row), 0150 and 0151 (the K-105
  fast adapter framework).

## Context

Open States reads Minnesota once a day, so Minnesota actions reach Kestrel up to a day late. The
vote reader in `adapters/mn_legislature` (`live.py`) already reads the Senate journal PDFs for
roll calls. Every action Kestrel needs is in the Revisor's Bill Status API
(`api.revisor.mn.gov/bills/v1/<legislature>/<year introduced>/<0 | special session>/<HF|SF>/<n>/`),
which is official, free, needs no key and returns one XML document for each bill. There is no list
of bills that changed. The House and Senate journals, posted on the day, name the bills that
moved.

On 2026-11-26 the owner approved the decision 0149 order and chose to build every fast adapter
in parallel rather than one after another.

## Decision

1. **The source is `mn-revisor`**, a fast adapter in `fast/registry.py` with a 1 hour target in
   session. It becomes Minnesota's primary source for bills, actions, versions and sponsors.
   Roll calls stay with `mn-legislature`, the vote reader, so its votes are never retired.
2. **The journals are the change list.** Every 15 minutes in session the run conditionally
   fetches the House journal index (`house.mn.gov/cco/journals/journl.asp`) and the Senate
   journal list. Each new or re-posted journal is stored raw, and the bills it names
   ("H. F. No. 3521", "S.F. Nos. 1, 2 and 3") are read from the API right away. The run reads
   them again every 30 minutes for 6 hours, because the Revisor posts some actions after the
   journal.
3. **A rotation is the backstop.** Each run also re-reads the next 40 bills in a fixed order
   through every known bill, so the full set of about 9,500 bills comes around in about 2.5 days
   in session. Out of session the run is daily and reads 600 bills. That catches actions no journal names: the House special
   session journals and the Secretary of State's table of filed acts, which is laid out with
   spaces rather than table cells and so is not parsed.
4. **Bill numbers are probed, not listed.** The backfill reads every bill core already holds
   from Open States. It then probes numbers above the highest held for each type until 15 in a
   row are missing (the API answers HTTP 500 with an HTML page). This avoids
   `revisor.mn.gov/bills/status_result.php` completely. The backfill writes no events and no
   deliveries (rule 5), and it marks every journal posted before its first day as read.
5. **Descriptions match Open States.** A description is the bill page's text: the action, then
   the committee, then the detail, with whitespace collapsed. Rows with no date that carry their
   date in the detail (for example "Governor's action Approval 06/14/25") take that date. Rows
   with no date at all ("Chapter number") are skipped, as the bill page skips them. Executive
   actions have no chamber. So the rule 8 hashes agree, and the adopted Open States actions are
   taken over rather than duplicated (the backfill test proves this on the recorded bills).
6. **A bill is re-parsed only when its XML changes.** The cursor keeps each bill's year of
   introduction and a hash of its body, so a fetch that finds no change writes nothing (rule 4).

## Open question for the owner

The task asks to confirm the `status_result.php` robots.txt line with the Revisor first.
`api.revisor.mn.gov/robots.txt` is a 404 (nothing disallowed), and `revisor.mn.gov/robots.txt`
disallows `/bills/status_results.php` (plural). Kestrel never requests either page, so the build
does not depend on the answer. Still, nobody has written to the Revisor yet. Whether to write
before the cron line goes live is the owner's call.

## Consequences

- The fixtures in `tests/fixtures/mn_revisor` were recorded once on 2026-11-26 at 1 request per
  second. The User-Agent was the rule 13 form with "contact omitted", as decision 0009 allows. They
  hold the House journal and Senate journal of May 14, 2026, both indexes, the 58 bills those
  journals name that the API serves (HF 5202 is named but not served), and the missing bill page.
- Limits:
  - Missing bill pages and unchanged bills are not stored raw. Only a body that is parsed is
    stored.
  - The executive classes (`executive-receipt`, `executive-signature`, `executive-veto` and
    `executive-veto-line-item`) may
    differ from Open States' classes. A description match still adopts the row; only its class
    changes.
  - A bill introduced in one year of the biennium is found by trying that year first, then the
    other year.
- The cron line in `infra/cron/crontab` stays commented out until the owner says so. The worker
  is offline, and Minnesota is out of session until January 2027. So the time from a journal
  being posted to its event, the 1 hour target, and the full backfill (about 9,500 bills, about
  3 hours at 1 request per second) can only be measured in a live run in session.
