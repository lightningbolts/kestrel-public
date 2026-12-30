"""The reader's side of decision 0144: DC's override votes and Missouri's substitutes.

The ids, motions, and counts are from the 2026-11 Open States dump.
"""

from __future__ import annotations

import pytest
from kestrel_ingest.identity import BillKey
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.source import Org, _bill, _Chambers, _vote

DC = JURISDICTIONS["dc"]
MO = JURISDICTIONS["mo"]
MAYOR = Org(
    "ocd-organization/86e53984-1898-47b4-b74b-b3de66455937",
    "Executive Office of the Mayor",
    "executive",
    None,
)


def _override(j):  # type: ignore[no-untyped-def]
    return _vote(
        j,
        _Chambers(j, {MAYOR.id: MAYOR}),
        "ocd-vote/d0fc5797-659f-4907-a973-bc2b79e5f858",
        "Override of Mayor's Veto",
        ["veto-override"],
        "2026-03-31T04:00:00+00:00",
        "pass",
        MAYOR.id,
        {"yes": 13, "no": 0, "absent": 0, "abstain": 0, "other": 0},
        [],
        {},
    )


def test_dc_override_filed_under_the_mayor_is_the_councils_vote() -> None:
    vote = _override(DC)
    assert vote.chamber_id == DC.chamber_id("legislature")
    assert vote.motion_kind == "override"


def test_an_executive_vote_in_a_two_house_state_still_has_no_chamber() -> None:
    with pytest.raises(ValueError, match="vote has no chamber"):
        _override(MO)


SB = "ocd-bill/44c2f06e-8cc6-4427-9ace-e93a29599fcc"
SS2 = "ocd-bill/f50c807b-908f-4c76-a288-8c8ecf8062c6"
HCS = "ocd-bill/21664403-40b5-437e-b942-c5056e2c866d"  # sorts first of the three


def test_missouri_substitutes_merge_into_their_bill() -> None:
    key = BillKey(
        jurisdiction_id=MO.id,
        session_identifier="2026",
        chamber_id="mo-upper",
        bill_type="SB",
        base_number=1233,
    )
    title = "Modifies provisions relating to the licensing of professions"
    rows = [
        (HCS, "HCS SS# 2 SB 1233", "SS#2/SB 1233 - This act modifies", ["bill"], [], None),
        (SB, "SB 1233", title, ["bill"], [], None),
        (SS2, "SS# 2 SB 1233", "SS#2/SB 1233 - This act modifies", ["bill"], [], None),
    ]
    snap = _bill(MO, _Chambers(MO, {}), key, "SB 1233", rows, {}, {}, {}, {}, {}, {HCS, SS2})
    # The bill's own row names it and keeps its source key; the substitutes are other keys.
    assert (snap.identifier, snap.title, snap.source_key) == ("SB 1233", title, SB)
    assert set(snap.other_source_keys) == {HCS, SS2}


def test_merged_copies_without_substitutes_keep_their_order() -> None:
    key = BillKey(
        jurisdiction_id=MO.id,
        session_identifier="2026",
        chamber_id="mo-upper",
        bill_type="SB",
        base_number=1233,
    )
    rows = [(SB, "SB 1233", "later", ["bill"], [], None), (HCS, "SB 1233", "first", [], [], None)]
    snap = _bill(MO, _Chambers(MO, {}), key, "SB 1233", rows, {}, {}, {}, {}, {})
    assert (snap.source_key, snap.other_source_keys, snap.title) == (HCS, (SB,), "later")
