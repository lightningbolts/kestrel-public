"""K-238 and K-239 (decision 0315): the workspace dashboard's needs-attention, cutoff, and
this-week-by-day panels, and the district map's figures, precomputed by the insights job and
read under row-level security."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from k16_seed import WA, Seed, connect, one, scratch, seed  # noqa: F401  (scratch is a fixture)
from kestrel_ingest.insights import cutoffs as rules
from kestrel_ingest.insights.compute import compute_all

# Noon in Washington on Tuesday, February 3, 2026.
NOW = datetime(2026, 2, 3, 20, 0, tzinfo=UTC)


@pytest.fixture
def data(scratch: str) -> Iterator[Seed]:  # noqa: F811
    s = seed(scratch)
    try:
        yield s
    finally:
        s.conn.close()


@pytest.fixture
def worker(scratch: str) -> Iterator[Any]:  # noqa: F811
    c = connect(scratch, "kestrel_ingest")
    try:
        yield c
    finally:
        c.close()


def panel(conn: Any, workspace: str, client: str | None, name: str) -> Any:
    cur = conn.cursor()
    cur.execute(
        "select rows from app.ws_panels where workspace_id = %s"
        " and client_id is not distinct from %s and panel = %s",
        (workspace, client, name),
    )
    (rows,) = cur.fetchone()
    return json.loads(rows) if isinstance(rows, str) else rows


def acme(data: Seed) -> set[str]:
    """The seed puts the even bills on Acme Timber's items, the odd ones on Basin Growers'."""
    return {b for i, b in enumerate(data.bills) if i % 2 == 0}


# -- the cutoff rules --------------------------------------------------------------------------


def test_which_cutoffs_bind_a_bill() -> None:
    house = "wa-lower"
    fresh = rules.Facts(stage="in_committee", origin=house)
    assert rules.bound("policy_committee_origin", house, fresh)
    assert rules.bound("policy_committee_origin", None, fresh)
    # An origin cutoff of the other chamber, or an opposite cutoff of the bill's own, does not.
    assert not rules.bound("policy_committee_origin", "wa-upper", fresh)
    assert not rules.bound("policy_committee_opposite", house, fresh)
    assert rules.bound("policy_committee_opposite", "wa-upper", fresh)

    # A policy committee passed it: the policy cutoff is cleared, whatever the stage says.
    passed = rules.Facts(stage="in_committee", origin=house, passed={(house, "policy")})
    assert not rules.bound("policy_committee_origin", house, passed)
    # A bill never sent to a fiscal committee is not bound by the fiscal cutoff.
    assert not rules.bound("fiscal_committee_origin", house, passed)
    sent = rules.Facts(
        stage="passed_committee", origin=house, passed={(house, "policy")},
        referred={(house, "policy"), (house, "fiscal")},
    )  # fmt: skip
    assert rules.bound("fiscal_committee_origin", house, sent)
    sent.passed.add((house, "fiscal"))
    assert not rules.bound("fiscal_committee_origin", house, sent)
    assert rules.bound("floor_origin", house, sent)

    # Stages clear outright, and a closed bill or an `other` cutoff binds nothing.
    assert not rules.bound("floor_origin", house, rules.Facts("passed_origin", house))
    assert rules.bound("floor_opposite", "wa-upper", rules.Facts("in_second_chamber", house))
    assert not rules.bound("sine_die", None, rules.Facts("passed_both", house))
    assert not rules.bound("floor_origin", house, rules.Facts("dead", house))
    assert not rules.bound("other", None, fresh)

    # Washington's policy cutoff exempts the fiscal committees: a bill referred straight to one
    # (House Appropriations, Senate Ways & Means, Senate Transportation) is not bound by it, only
    # by the fiscal cutoff.
    fiscal_only = rules.Facts(stage="in_committee", origin=house, referred={(house, "fiscal")})
    assert not rules.bound("policy_committee_origin", house, fiscal_only)
    assert not rules.bound("policy_committee_origin", None, fiscal_only)
    assert rules.bound("fiscal_committee_origin", house, fiscal_only)
    # A fiscal referral in the other chamber exempts nothing here.
    elsewhere = rules.Facts(stage="in_committee", origin=house, referred={("wa-upper", "fiscal")})
    assert rules.bound("policy_committee_origin", house, elsewhere)


# -- needs attention, cutoffs, and this week -----------------------------------------------------


def test_attention_cutoffs_and_this_week(data: Seed, worker: Any) -> None:
    cur = data.conn.cursor()
    support = data.bills[0]  # Acme, support, introduced
    oppose = data.bills[1]  # Basin, oppose, in committee
    # The House of Origin cutoff in two days (Thursday) and a policy committee cutoff last
    # Friday that the House's bills still in committee missed.
    cur.execute(
        "insert into core.session_cutoffs (session_id, kind, chamber_id, cutoff_on, label,"
        " exempt_note, source_url) values"
        " (%s, 'floor_origin', null, '2026-02-05', 'House of origin cutoff', null, 'https://leg.wa.gov/c'),"
        " (%s, 'policy_committee_origin', 'wa-lower', '2026-01-30', 'Policy committee cutoff',"
        "  'Budget bills are exempt.', 'https://leg.wa.gov/c')",
        (data.session_id, data.session_id),
    )  # fmt: skip
    # A House committee passed the support bill before that cutoff, so only Thursday's binds it.
    cur.execute(
        "insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, description,"
        " classification, action_hash) values (%s, 1, '2026-01-28', 'wa-lower',"
        " 'Do pass', '{committee-passage}', %s)",
        (support, uuid.uuid4().bytes),
    )

    # A hearing at 11:30 PM Pacific on Wednesday, February 4: 7:30 AM Thursday in UTC.
    hearing = one(
        data.conn,
        "insert into core.hearings (jurisdiction_id, session_id, chamber_id, starts_at, location,"
        " agenda_url, source_key, content_hash) values (%s, %s, 'wa-lower',"
        " '2026-02-05T07:30:00Z', 'House Hearing Rm A', 'https://app.leg.wa.gov/a', 'k238-h1',"
        " '\\x00') returning id",
        (WA, data.session_id),
    )
    item = one(
        data.conn,
        "insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind)"
        " values (%s, 1, %s, 'public_hearing') returning id",
        (hearing, support),
    )
    # CSI sign-ins: organizations by name, people as counts only (rule 11).
    for name, position in (("Timber Workers Union", "pro"), ("Forest Owners", "pro"),
                           ("Rivers Council", "con")):  # fmt: skip
        org = one(
            data.conn,
            "insert into core.orgs (name, normalized_name) values (%s, %s) returning id",
            (name, f"{name.lower()}-{uuid.uuid4().hex[:6]}"),
        )
        cur.execute(
            "insert into core.testimony (hearing_item_id, bill_id, org_id, position, mode,"
            " source_key) values (%s, %s, %s, %s, 'testify', %s)",
            (item, support, org, position, f"k238-t-{uuid.uuid4().hex}"),
        )
    for position, mode, n in (("pro", "testify", 41), ("pro", "position_only", 3),
                              ("con", "position_only", 12)):  # fmt: skip
        cur.execute(
            "insert into core.testimony_counts (hearing_item_id, position, mode, individual_count)"
            " values (%s, %s, %s, %s)",
            (item, position, mode, n),
        )

    # A roll call yesterday on the support bill; one three weeks ago on another doesn't count.
    for bill, on in ((support, "2026-02-02"), (data.bills[4], "2026-01-13")):
        cur.execute(
            "insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion,"
            " motion_kind, direction, threshold, record_kind, source_key) values (%s, 'wa-lower',"
            " %s, %s, 'Final passage', 'passage', 1, 'majority_elected', 'roll_call', %s)",
            (data.session_id, bill, on, f"k238-v-{uuid.uuid4().hex}"),
        )
    # A position set on the first version of a bill that now has a second: due for review.
    reviewed = data.bills[4]
    versions = [
        one(
            data.conn,
            "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal,"
            " url) values (%s, %s, %s, %s, 'https://lawfilesext.leg.wa.gov/x') returning id",
            (reviewed, f"v{n}", label, n),
        )
        for n, label in ((1, "Original"), (2, "SHB"))
    ]
    cur.execute(
        "update app.positions set bill_version_id = %s where bill_id = %s",
        (versions[0], reviewed),
    )
    # A bill on a list with no client: the workspace's own holder, with no position yet.
    own = one(
        data.conn,
        "insert into app.watchlists (workspace_id, name, created_by) values (%s, 'Own', %s)"
        " returning id",
        (data.workspace, data.owner),
    )
    cur.execute(
        "insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, priority, added_by)"
        " values (%s, %s, %s, 1, %s)",
        (data.workspace, own, data.bills[6], data.owner),
    )

    compute_all(worker, NOW)

    # Needs attention: one count per key, each with its bills.
    attention = {r["key"]: r["bill_ids"] for r in panel(data.conn, data.workspace, data.client,
                                                        "attention")}  # fmt: skip
    assert list(attention) == ["cutoff_risk", "hearings", "votes", "review", "no_position"]
    assert support in attention["cutoff_risk"]
    assert attention["hearings"] == [support]
    assert attention["votes"] == [support]
    assert attention["review"] == [reviewed]
    assert attention["no_position"] == []
    mine = {r["key"]: r["bill_ids"] for r in panel(data.conn, data.workspace, None, "attention")}
    assert mine["no_position"] == [data.bills[6]]

    # Cutoffs: the support bill two days before the House of Origin cutoff would die there.
    cut = panel(data.conn, data.workspace, data.client, "cutoffs")
    upcoming = [r for r in cut if r["kind"] == "upcoming"]
    assert [(r["on"], r["days_left"], r["cutoff_kind"]) for r in upcoming] == [
        ("2026-02-05", 2, "floor_origin")
    ]
    assert support in upcoming[0]["risk_bill_ids"]
    # The oppose bill still in committee missed last Friday's cutoff: likely dead, with the note.
    basin = panel(data.conn, data.workspace, data.other_client, "cutoffs")
    dead = next(r for r in basin if r["kind"] == "missed" and r["bill_id"] == oppose)
    assert (dead["position"], dead["on"], dead["exempt_note"]) == (
        "oppose", "2026-01-30", "Budget bills are exempt."
    )  # fmt: skip
    # It is listed once, as likely dead, and not again under Thursday's floor cutoff.
    assert all(oppose not in r["threat_bill_ids"] for r in basin if r["kind"] == "upcoming")
    basin_risk = panel(data.conn, data.workspace, data.other_client, "attention")
    assert oppose not in next(r for r in basin_risk if r["key"] == "cutoff_risk")["bill_ids"]

    # This week: the 11:30 PM hearing sits under Wednesday in Washington, with its sign-ins.
    week = panel(data.conn, data.workspace, data.client, "this_week")
    assert len(week) == 1
    row = week[0]
    assert (row["day"], row["tz"], row["abbr"]) == ("2026-02-04", "America/Los_Angeles", "wa")
    assert row["agenda_url"] == "https://app.leg.wa.gov/a"
    assert row["testimony"] == {
        "orgs": {"pro": 2, "con": 1, "other": 0},
        "org_names": {
            "pro": ["Forest Owners", "Timber Workers Union"],
            "con": ["Rivers Council"],
            "other": [],
        },  # fmt: skip
        "people": {"pro": 44, "con": 12, "other": 0},
    }

    # A client's rows hold only that client's bills.
    for name in ("attention", "cutoffs", "this_week"):
        for r in panel(data.conn, data.workspace, data.client, name):
            ids = {r.get("bill_id")} - {None}
            for key, value in r.items():
                if key.endswith("bill_ids"):
                    ids |= set(value)
            assert ids <= acme(data), name


# -- the district map --------------------------------------------------------------------------


def district(cur: Any, code: str, lon: float, lat: float) -> str:
    cur.execute(
        "insert into core.districts (chamber_id, plan_year, valid_from, code, name, seats, geom,"
        " centroid) values ('wa-lower', 2022, '2022-01-01', %s, %s, 2,"
        " ST_Multi(ST_Buffer(ST_MakePoint(%s, %s)::geography, 500)::geometry)::geography,"
        " ST_MakePoint(%s, %s)::geography) returning id",
        (code, f"Legislative District {code}", lon, lat, lon, lat),
    )
    return str(cur.fetchone()[0])


def member(cur: Any, name: str, district_id: str) -> str:
    cur.execute(
        "insert into core.people (full_name, sort_name) values (%s, %s) returning id", (name, name)
    )
    person = str(cur.fetchone()[0])
    cur.execute(
        "insert into core.person_roles (person_id, chamber_id, district_id, party, start_date)"
        " values (%s, 'wa-lower', %s, 'Democratic', '2025-01-13')",
        (person, district_id),
    )
    return person


def vote(cur: Any, data: Seed, bill: str, on: str, casts: list[tuple[str | None, str]],
         direction: int = 1) -> None:  # fmt: skip
    cur.execute(
        "insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind,"
        " direction, threshold, record_kind, source_key) values (%s, 'wa-lower', %s, %s,"
        " 'Third reading, final passage', 'passage', %s, 'majority_elected', 'roll_call', %s)"
        " returning id",
        (data.session_id, bill, on, direction, f"k239-v-{uuid.uuid4().hex}"),
    )
    vote_id = cur.fetchone()[0]
    for person, position in casts:
        cur.execute(
            "insert into core.vote_casts (vote_id, person_id, name_raw, position)"
            " values (%s, %s, 'Member', %s)",
            (vote_id, person, position),
        )


def test_district_figures(scratch: str, data: Seed, worker: Any) -> None:  # noqa: F811
    cur = data.conn.cursor()
    d1, d2, d3 = (district(cur, c, -122.3 + i, 47.6) for i, c in enumerate(("1", "2", "3")))
    chair, seat, sponsor, quiet = (
        member(cur, "Rep. Chair", d1),
        member(cur, "Rep. Member", d2),
        member(cur, "Rep. Sponsor", d3),
        member(cur, "Rep. Quiet", d1),
    )
    cur.execute(
        "insert into ml.district_maps (map_key, jurisdiction_id, chamber_id, name, computed_at,"
        " bbox) values ('wa-lower', %s, 'wa-lower', 'Washington, House of Representatives',"
        " now(), '{-124.8, 45.5, -116.9, 49.0}')",
        (WA,),
    )
    committee = one(
        data.conn,
        "insert into core.committees (jurisdiction_id, chamber_id, name, kind)"
        " values (%s, 'wa-lower', 'Appropriations', 'fiscal') returning id",
        (WA,),
    )
    for person, role in ((chair, "chair"), (seat, "member")):
        cur.execute(
            "insert into core.committee_members (committee_id, person_id, session_id, role)"
            " values (%s, %s, %s, %s)",
            (committee, person, data.session_id, role),
        )
    # Last biennium's chair: the roster wrote the seat with no end date, and the committee kept
    # its id. Only the committee's newest session counts, so this is no gatekeeper now.
    last = one(
        data.conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2023-2024', '2023-2024 Regular Session',"
        " 'biennium', true, '2023-01-09', '2024-12-31') returning id",
        (WA,),
    )
    cur.execute(
        "insert into core.committee_members (committee_id, person_id, session_id, role)"
        " values (%s, %s, %s, 'chair')",
        (committee, quiet, last),
    )
    # A former state legislator now in the U.S. House, still a cosponsor of a Washington bill:
    # the House map covers Congress's bills only, so the state bill is not plotted there.
    cur.execute(
        "insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)"
        " values ('ocd-jurisdiction/country:us/government', 'federal', 'United States', 'us',"
        " 'America/New_York', 'Congress') on conflict do nothing"
    )
    cur.execute(
        "insert into core.chambers (id, jurisdiction_id, kind, name, member_title)"
        " values ('us-lower', 'ocd-jurisdiction/country:us/government', 'lower',"
        " 'House of Representatives', 'Representative') on conflict do nothing"
    )
    cur.execute(
        "insert into core.districts (chamber_id, plan_year, valid_from, code, name, seats, geom,"
        " centroid) values ('us-lower', 2022, '2022-01-01', 'WA-9', 'Congressional District 9',"
        " 1, ST_Multi(ST_Buffer(ST_MakePoint(-122.2, 47.5)::geography, 500)::geometry)::geography,"
        " ST_MakePoint(-122.2, 47.5)::geography) returning id"
    )
    house_district = str(cur.fetchone()[0])
    cur.execute(
        "insert into core.people (full_name, sort_name) values ('Rep. Federal', 'Federal')"
        " returning id"
    )
    federal = str(cur.fetchone()[0])
    cur.execute(
        "insert into core.person_roles (person_id, chamber_id, district_id, party, start_date)"
        " values (%s, 'us-lower', %s, 'Democratic', '2025-01-03')",
        (federal, house_district),
    )
    held, reported = data.bills[0], data.bills[2]  # Acme: support (introduced), monitor
    basin = data.bills[1]  # Basin: oppose
    actions = [(held, ["referral-committee"], 2), (reported, ["referral-committee"], 2),
               (reported, ["committee-passage-favorable"], 3)]  # fmt: skip
    for bill, classes, n in actions:
        cur.execute(
            "insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, committee_id,"
            " description, classification, action_hash) values (%s, %s, '2026-01-20', 'wa-lower',"
            " %s, 'Committee action', %s, %s)",
            (bill, n, committee, classes, uuid.uuid4().bytes),
        )
    for bill, person, kind, n in ((held, sponsor, "primary", 1), (held, chair, "cosponsor", 2),
                                  (basin, chair, "cosponsor", 1),
                                  (held, federal, "cosponsor", 3)):  # fmt: skip
        cur.execute(
            "insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)"
            " values (%s, %s, 'Member', %s, %s)",
            (bill, person, kind, n),
        )
    # The support bill: the chair votes Aye, the member Nay then Aye (the latest counts), the
    # sponsor Nay, and one cast matched no person. A motion where an Aye sets the bill back
    # does not count.
    vote(cur, data, held, "2026-01-27", [(chair, "aye"), (seat, "nay"), (sponsor, "nay"),
                                         (None, "aye")])  # fmt: skip
    vote(cur, data, held, "2026-01-29", [(seat, "aye")])
    vote(cur, data, held, "2026-01-30", [(sponsor, "aye")], direction=-1)
    # The oppose bill: the chair's Aye is against Basin's position, the member's Nay with it.
    vote(cur, data, basin, "2026-01-29", [(chair, "aye"), (seat, "nay")])

    totals = compute_all(worker, NOW)
    assert totals["district_rows"] == 5

    def figures(client: str) -> dict[tuple[str, str], dict[str, list[str]]]:
        cur.execute(
            "select district_id, person_id, layer, abbr, sponsored, prime, gatekeeper, chair,"
            " with_us, against_us from app.ws_district_figures where client_id = %s",
            (client,),
        )
        out = {}
        for r in cur.fetchall():
            assert (r[2], r[3]) == ("lower", "wa")
            keys = ("sponsored", "prime", "gatekeeper", "chair", "with_us", "against_us")
            out[(str(r[0]), str(r[1]))] = {
                k: sorted(map(str, v)) for k, v in zip(keys, r[4:], strict=True)
            }
        return out

    measures = ("sponsored", "prime", "gatekeeper", "chair", "with_us", "against_us")
    empty: dict[str, list[str]] = {k: [] for k in measures}
    assert figures(data.client) == {
        (d1, chair): {
            **empty,
            "sponsored": [held],
            "gatekeeper": [held],
            "chair": [held],
            "with_us": [held],
        },  # fmt: skip
        (d2, seat): {**empty, "gatekeeper": [held], "with_us": [held]},
        (d3, sponsor): {**empty, "sponsored": [held], "prime": [held], "against_us": [held]},
    }
    assert figures(data.other_client) == {
        (d1, chair): {**empty, "sponsored": [basin], "against_us": [basin]},
        (d2, seat): {**empty, "with_us": [basin]},
    }
    assert quiet not in {p for _, p in figures(data.client)}
    assert federal not in {p for _, p in figures(data.client)}
    cur.execute("select count(*) from app.ws_district_figures where layer = 'congress'")
    assert cur.fetchone()[0] == 0

    index = panel(data.conn, data.workspace, data.client, "districts")
    assert index == [
        {
            "layer": "lower",
            "abbr": "wa",
            "bill_ids": sorted(acme(data)),
            "members": 3,
            "bbox": [-124.8, 45.5, -116.9, 49.0],
            "unlinked_casts": 1,
            "unlinked_by_bill": {held: 1},
        }  # fmt: skip
    ]

    # A client guest reads only their client's figures; an outsider reads none.
    guest, outsider = data.user("Client Guest"), data.user("Someone Else")
    data.member(guest, "guest", data.client)
    web = connect(scratch, "kestrel_web")
    try:
        wcur = web.cursor()

        def clients(user: str) -> set[str | None]:
            wcur.execute("select set_config('app.user_id', %s, true)", (user,))
            wcur.execute("select distinct client_id from app.ws_district_figures")
            seen = {str(c) if c else None for (c,) in wcur.fetchall()}
            web.rollback()
            return seen

        assert clients(data.owner) == {data.client, data.other_client}
        assert clients(guest) == {data.client}
        assert clients(outsider) == set()
        wcur.execute("select set_config('app.user_id', %s, true)", (data.owner,))
        with pytest.raises(Exception, match="permission denied"):
            wcur.execute("delete from app.ws_district_figures")
        web.rollback()
    finally:
        web.close()


def test_no_figures_without_seats(data: Seed, worker: Any) -> None:
    """With no legislator seated on a map, the panel is written and empty: the page says so."""
    totals = compute_all(worker, NOW)
    assert totals["district_rows"] == 0
    assert panel(data.conn, data.workspace, data.client, "districts") == []
