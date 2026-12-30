"""K-250: an action date whose year the source misread is taken from the action's own words.

Every case is a real stored row (production, read on 2026-11-29). West Virginia's HB 5348 of the
2024 session came from the Open States November 2026 dump with 'Approved by Governor 3/27/24'
dated 2028-03-27: the WV scraper reads the history table's date column with a two-digit year.
The other rows show what must not change: there the description is the one in error, or both
years are inside the session and nothing proves which is right.
"""

from __future__ import annotations

from datetime import date

import pytest
from kestrel_ingest.dates import year_from_description
from kestrel_ingest.identity import BillKey
from kestrel_ingest.openstates import source
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS


def test_west_virginia_hb_5348_takes_the_year_its_description_writes() -> None:
    fixed = year_from_description(date(2028, 3, 27), "Approved by Governor 3/27/24", {2024})
    assert fixed == date(2024, 3, 27)


@pytest.mark.parametrize(
    ("acted_on", "description", "years"),
    [
        # The description is wrong (WV 2024): the stored date is inside the session.
        (date(2024, 2, 8), "Approved by Governor 2/8/2028 - House Journal", {2024}),
        # A typo in the journal reference (NH 2025-2026).
        (
            date(2025, 3, 6),
            "FLAM # 2025-0633h (Rep. M. Pearson): AF DV 119-225 03/06/2035 HJ 7 P. 72",
            {2025, 2026},
        ),
        # Both years inside the session (AK 34th Legislature): nothing proves which is right.
        (date(2026, 4, 21), "(H) RULES TO CALENDAR 4/29/2025", {2025, 2026}),
        (date(2026, 4, 21), "RULES TO CALENDAR 4/21/2025", {2025, 2026}),
        # A future date the description does not contradict (an effective date) is kept.
        (date(2027, 7, 1), "Effective date 7/1/2027", {2026}),
        # No session years known: never guess.
        (date(2028, 3, 27), "Approved by Governor 3/27/24", set()),
        # Another month and day: not the same date misread.
        (date(2028, 3, 27), "Approved by Governor 3/28/24", {2024}),
    ],
)
def test_a_date_is_kept_unless_the_description_proves_it_wrong(
    acted_on: date, description: str, years: set[int]
) -> None:
    assert year_from_description(acted_on, description, years) == acted_on


def test_two_written_dates_that_both_fit_keep_the_source_date() -> None:
    text = "Approved by Governor 3/27/24; see also 3/27/2024 journal"
    # Both name the same date: one candidate, so it is used.
    assert year_from_description(date(2028, 3, 27), text, {2024}) == date(2024, 3, 27)
    # Two different years that both fit: ambiguous, kept.
    both = "Approved 3/27/24 and 3/27/25"
    assert year_from_description(date(2028, 3, 27), both, {2024, 2025}) == date(2028, 3, 27)


def test_the_open_states_snapshot_stores_the_corrected_date() -> None:
    wv = JURISDICTIONS["wv"]
    chambers = source._Chambers(wv, {})
    key = BillKey(wv.id, "2024", "wv-lower", "HB", 5348)
    os_id = "ocd-bill/wv-2024-hb-5348"
    rows = [(os_id, 0, "Relating to the Teachers' Retirement System", ["bill"], [], None)]
    actions = {
        os_id: [
            (os_id, 35, "2024-03-21", "To Governor 3/21/2024", ["executive-receipt"], None),
            (
                os_id,
                37,
                "2028-03-27",
                "Approved by Governor 3/27/24",
                ["executive-signature"],
                None,
            ),
        ]
    }
    snap = source._bill(
        wv, chambers, key, "HB 5348", rows, actions, {}, {}, {}, years=({2024}, set())
    )
    assert [a.acted_on for a in snap.actions] == [date(2024, 3, 21), date(2024, 3, 27)]
