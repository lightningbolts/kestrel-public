# Wisconsin fixtures (docs.legis.wisconsin.gov, committeeschedule.legis.wisconsin.gov)

Recorded once on 2026-11-27 (UTC) from the archbox with

    python -m kestrel_ingest.adapters.wi_legis.record tests/fixtures/wi_legis 2025 2026-02-19 \
        assembly:assembly_calendar_26_02_19_2 ab604 ab670 ab759 ab905 ar15 sb439 sb628 sb929 \
        ab493 ab3 sb18

through `PoliteClient` (robots.txt, 1 request a second) with the fixture recording User-Agent.
Each file is stored gzipped, exactly as served:

- `votes-<house>`, `calendars-<house>`: each chamber's vote list and calendar list for the 2025
  biennium
- `list-<asm|sen>-<kind>`: the six regular-session proposal lists (2,749 proposals)
- `schedule-2026-02-19`: the committee schedule's print view for the week of February 16, 2026
- `calendar-assembly_calendar_26_02_19_2`: the Assembly's special order calendar of February 19
- `<code>`: eleven proposal pages, and `roll-<id>`: every roll call they link

The tests play February 18 and 19, 2026 from these files by cutting later items out
(`tests/fast/wi_fixtures.py`), and never call the sites (AGENTS.md rule 14).

## Committee records (K-353)

`rocp-<document id>`: the Record of Committee Proceedings of each committee the eleven proposal
pages link (18 records), recorded once on 2026-12-01 (UTC) from the archbox through `PoliteClient`
(robots.txt, 1 request a second) with the fixture recording User-Agent. `record.py` now saves
them with each proposal. robots.txt (checked the same day) does not disallow `/<year>/related/`.
A record lists people who appeared or registered at a hearing; the parser reads only the
executive sessions' motions, and no table stores those names (AGENTS.md rule 11). The records
are recorded as served, including sessions after February 19, 2026; the replay reads a motion
only when the page's history (cut to the day) reports it.
