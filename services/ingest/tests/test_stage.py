"""The stage machine moves forward only (spec section 5). The cases K-03 wrote for its own
machine, run against the one shared machine in pipeline.stage (decision 0008)."""

import gzip
import re
from datetime import date, datetime
from pathlib import Path

from kestrel_ingest.adapters.ar_arkleg.parse import _CELL, _ROW, _text
from kestrel_ingest.pipeline.stage import BillState, bill_state
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot

D = date(2025, 1, 1)


def state(
    *steps: tuple[str | None, tuple[str, ...]],
    origin: str = "wa-lower",
    unicameral: bool = False,
) -> BillState:
    snap = BillSnapshot(
        source="openstates",
        source_key="ocd-bill/1",
        jurisdiction_id=origin.split("-")[0],
        session_identifier="2025-2026",
        bill_type="HB",
        base_number=1000,
        identifier="HB 1000",
        title="T",
        origin_chamber_id=origin,
        unicameral=unicameral,
        actions=tuple(
            ActionSnap(
                acted_on=D,
                chamber_id=chamber,
                actor="chamber" if chamber else "executive",
                description=f"step {i}",
                classification=cls,  # type: ignore[arg-type]
            )
            for i, (chamber, cls) in enumerate(steps)
        ),
    )
    return bill_state(snap)


def test_path_to_law() -> None:
    result = state(
        ("wa-lower", ("introduction", "referral-committee")),
        ("wa-lower", ("committee-passage-favorable",)),
        ("wa-lower", ("passage",)),
        ("wa-upper", ("introduction", "referral-committee")),
        ("wa-upper", ("passage",)),
        (None, ("executive-signature",)),
    )
    assert (result.stage, result.executive_action, result.enacted_on) == ("enacted", "signed", D)


def test_stage_never_moves_back() -> None:
    result = state(("wa-lower", ("passage",)), ("wa-lower", ("referral-committee",)))
    assert result.stage == "passed_origin"


def test_second_chamber_committee_does_not_count_as_origin() -> None:
    assert state(("wa-upper", ("referral-committee",))).stage == "introduced"


def test_veto_stands_until_both_houses_override() -> None:
    vetoed = state(
        ("wa-lower", ("passage",)),
        (None, ("executive-veto",)),
        ("wa-lower", ("veto-override-passage",)),
    )
    assert (vetoed.stage, vetoed.executive_action) == ("vetoed", "vetoed")
    law = state(
        ("wa-lower", ("passage",)),
        (None, ("executive-veto",)),
        ("wa-lower", ("veto-override-passage",)),
        ("wa-upper", ("veto-override-passage",)),
    )
    assert (law.stage, law.executive_action) == ("enacted", "veto_overridden")


def test_one_house_override() -> None:
    result = state(
        ("ne-legislature", ("passage",)),
        (None, ("executive-veto",)),
        ("ne-legislature", ("veto-override-passage",)),
        origin="ne-legislature",
        unicameral=True,
    )
    assert (result.stage, result.executive_action) == ("enacted", "veto_overridden")


def test_failure_is_dead_but_not_after_law() -> None:
    assert state(("wa-lower", ("failure",))).stage == "dead"
    assert state((None, ("executive-signature",)), ("wa-lower", ("failure",))).stage == "enacted"


# --- decision 0108: the last action has happened, and a died action kills the bill ------------

FIXTURES = Path(__file__).parent / "fixtures"


def snapshot(actions: tuple[ActionSnap, ...], origin: str = "wa-lower") -> BillSnapshot:
    return BillSnapshot(
        source="openstates",
        source_key="ocd-bill/1",
        jurisdiction_id=origin.split("-")[0],
        session_identifier="2025-2026",
        bill_type="HB",
        base_number=1000,
        identifier="HB 1000",
        title="T",
        origin_chamber_id=origin,
        actions=actions,
    )


def act(on: date, description: str, *cls: str, chamber: str = "wa-lower") -> ActionSnap:
    return ActionSnap(
        acted_on=on,
        chamber_id=chamber,
        description=description,
        classification=cls,  # type: ignore[arg-type]
    )


def test_a_scheduled_hearing_is_not_the_last_action_until_its_day() -> None:
    # F-11: DC lists a hearing set for December 11, 2026 as an action.
    dc = "dc-council"
    snap = snapshot(
        (
            act(date(2026, 10, 7), "Introduced", "introduction", chamber=dc),
            act(
                date(2026, 10, 7),
                "Referred to Committee on Health",
                "referral-committee",
                chamber=dc,
            ),
            act(date(2026, 12, 11), "Public Hearing held", chamber=dc),
        ),
        origin=dc,
    )
    assert bill_state(snap, date(2026, 11, 25)).last_action_on == date(2026, 10, 7)
    assert bill_state(snap, date(2026, 12, 10)).last_action_on == date(2026, 10, 7)
    assert bill_state(snap, date(2026, 12, 11)).last_action_on == date(2026, 12, 11)
    # Only the last action date waits: the hearing is no stage either way.
    assert bill_state(snap, date(2026, 12, 11)).stage == "in_committee"


def ar_history(bill: str) -> tuple[ActionSnap, ...]:
    """The history rows of a recorded arkleg bill page, oldest first, with the classes the Open
    States dump carries for them (its Arkansas scraper reads the same page)."""
    page = gzip.decompress((FIXTURES / "ar_arkleg" / "2025" / f"{bill}.html.gz").read_bytes())
    classes = {
        "Filed": ("introduction",),
        "Read the first time": ("reading-1", "reading-2", "referral-committee"),
        "Returned by the Committee": ("committee-passage",),
        "Read the third time": ("reading-3",),
    }
    out = []
    for row in _ROW.finditer(page.decode()):
        cells = {int(i): _text(body) for i, body in _CELL.findall(row[1])}
        if cells.get(1) not in ("House", "Senate") or 3 not in cells:
            continue
        acted = datetime.strptime(cells[2], "%m/%d/%Y %I:%M:%S %p").date()
        cls = next((c for k, c in classes.items() if cells[3].startswith(k)), ())
        chamber = "ar-lower" if cells[1] == "House" else "ar-upper"
        out.append(act(acted, cells[3], *cls, chamber=chamber))
    return tuple(reversed(out))


def test_arkansas_died_at_sine_die_is_dead() -> None:
    # F-12: HB 1560 passed committee, failed on the floor (Open States gives that no failure
    # class), then died at sine die. The last action carries no classification.
    actions = ar_history("HB1560")
    assert actions[-1].description == "Died on House Calendar at Sine Die adjournment."
    assert actions[-1].classification == ()
    assert bill_state(snapshot(actions[:-1], origin="ar-lower")).stage == "passed_committee"
    assert bill_state(snapshot(actions, origin="ar-lower")).stage == "dead"
    # HB 1295's wording on the live site.
    passed = act(date(2025, 3, 3), "Returned by the Committee Do Pass", "committee-passage")
    sine_die = act(date(2025, 5, 5), "Died in House at Sine Die")
    assert bill_state(snapshot((passed, sine_die))).stage == "dead"


def ms_history() -> tuple[ActionSnap, ...]:
    """2025 HB 2's recorded history, as the Open States dump carries it: chamber mark stripped,
    and "Died In Committee" with no class."""
    xml = (FIXTURES / "ms_billstatus" / "2025" / "HB0002.xml").read_bytes()
    out = []
    for desc in re.findall(rb"<ACT_DESC>([^<]*)", xml):
        day, text = desc.decode().split(" ", 1)
        acted = datetime.strptime(f"{day}/2025", "%m/%d/%Y").date()
        cls = ("referral-committee",) if text.startswith("(H) Referred To") else ()
        out.append(act(acted, text.removeprefix("(H) "), *cls, chamber="ms-lower"))
    return tuple(out)


def test_mississippi_died_in_committee_is_dead() -> None:
    actions = ms_history()
    assert [a.description for a in actions] == ["Referred To Ways and Means", "Died In Committee"]
    assert bill_state(snapshot(actions[:1], origin="ms-lower")).stage == "in_committee"
    assert bill_state(snapshot(actions, origin="ms-lower")).stage == "dead"
    # The scraper's rule for "Died in Committee" adds committee-failure: still dead.
    lower = act(date(2025, 2, 26), "Died in Committee", "committee-failure", chamber="ms-lower")
    assert bill_state(snapshot((actions[0], lower), origin="ms-lower")).stage == "dead"
    # With the chamber mark left on.
    marked = act(date(2025, 2, 26), "(H) Died In Committee", chamber="ms-lower")
    assert bill_state(snapshot((actions[0], marked), origin="ms-lower")).stage == "dead"


def test_only_a_bill_death_kills() -> None:
    referred = act(date(2025, 1, 10), "Referred", "referral-committee")
    for description, cls in (
        ("Majority; do not pass.", ("committee-failure",)),  # a report, not a death
        ("Amendment No. 1 died", ()),
        ("Motion to reconsider died", ()),
        ("Died", ("amendment-failure",)),  # an amendment's death
    ):
        a = act(date(2025, 2, 1), description, *cls)
        assert bill_state(snapshot((referred, a))).stage == "in_committee", description


def test_a_carried_over_washington_bill_does_not_die() -> None:
    # 2025-26 HB 1634 (the recorded WSLWS history): referred in 2025, carried over, reintroduced
    # on January 12, 2026, and signed in March 2026.
    snap = BillSnapshot.model_validate_json(
        (FIXTURES / "wa_wslws" / "expected" / "1634.json").read_text()
    )
    first_year = tuple(a for a in snap.actions if a.acted_on.year == 2025)
    carried = tuple(a for a in snap.actions if a.acted_on <= date(2026, 1, 12))
    assert any("reintroduced and retained" in a.description for a in carried)
    assert snap.session_ended is False
    for actions in (first_year, carried):
        assert bill_state(snap.model_copy(update={"actions": actions})).stage == "passed_committee"
    assert bill_state(snap).stage == "enacted"


# --- K-948: a later action revives a dead bill --------------------------------------------

from kestrel_ingest.adapters.in_iga.parse import classify as in_classify  # noqa: E402
from kestrel_ingest.adapters.ny_nysenate.parse import classify as ny_classify  # noqa: E402
from kestrel_ingest.adapters.ut_legislature.parse import classify as ut_classify  # noqa: E402


def ny_act(on: date, text: str, chamber: str | None) -> ActionSnap:
    cls = ny_classify(text)
    exec_ = any(c in {"executive-signature", "executive-veto"} for c in cls)
    return ActionSnap(
        acted_on=on,
        chamber_id=None if exec_ else chamber,
        actor="executive" if exec_ else "chamber",
        description=text,
        classification=cls,
    )


def in_act(on: date, text: str, chamber: str | None) -> ActionSnap:
    cls = in_classify(text)
    exec_ = any(
        c in {"executive-signature", "executive-veto", "executive-receipt", "became-law"}
        for c in cls
    )
    return ActionSnap(
        acted_on=on,
        chamber_id=None if exec_ else chamber,
        actor="executive"
        if exec_
        else ("committee" if "committee-passage" in " ".join(cls) else "chamber"),
        description=text,
        classification=cls,
    )


def ut_act(on: date, text: str, owner: str, kind: str) -> ActionSnap:
    cls = ut_classify({"description": text, "owner": owner, "actionClass": kind})
    chamber = {"H": "ut-lower", "S": "ut-upper"}.get(kind)
    return ActionSnap(
        acted_on=on,
        chamber_id=chamber,
        actor="executive" if kind == "G" else "chamber",
        description=text,
        classification=cls,
    )


def test_new_york_signed_bill_is_never_dead() -> None:
    """S 5998 of 2025-2026 from its real Open Legislation action texts: passed the Senate,
    died in the Assembly in January (New York does this to every carried-over bill), passed the
    Senate again in June, then both houses, delivered, signed and approved."""
    passed_senate = ny_act(date(2025, 5, 14), "PASSED SENATE", "ny-upper")
    died = ny_act(date(2026, 1, 15), "DIED IN ASSEMBLY", "ny-lower")
    returned = ny_act(date(2026, 1, 16), "RETURNED TO SENATE", "ny-lower")
    dead_actions = (passed_senate, died, returned)
    assert bill_state(snapshot(dead_actions, origin="ny-upper")).stage == "dead"

    passed_senate_again = ny_act(date(2026, 6, 5), "PASSED SENATE", "ny-upper")
    assert (
        bill_state(snapshot((*dead_actions, passed_senate_again), origin="ny-upper")).stage
        == "passed_origin"
    )
    passed_both = (
        *dead_actions,
        passed_senate_again,
        ny_act(date(2026, 6, 5), "PASSED ASSEMBLY", "ny-lower"),
    )
    assert bill_state(snapshot(passed_both, origin="ny-upper")).stage == "passed_both"
    delivered = (*passed_both, ny_act(date(2026, 12, 8), "DELIVERED TO GOVERNOR", None))
    assert bill_state(snapshot(delivered, origin="ny-upper")).stage == "to_executive"
    signed = (*delivered, ny_act(date(2026, 12, 17), "SIGNED CHAP.480", None))
    assert bill_state(snapshot(signed, origin="ny-upper")).stage == "enacted"
    result = bill_state(
        snapshot((*signed, ny_act(date(2026, 12, 17), "APPROVAL MEMO.27", None)), origin="ny-upper")
    )
    assert (result.stage, result.executive_action, result.enacted_on) == (
        "enacted",
        "signed",
        date(2026, 12, 17),
    )


def test_utah_bill_failed_in_second_chamber_then_passed_is_passed_both() -> None:
    house = ut_act(date(2026, 2, 2), "House/ passed 3rd reading", "House", "H")
    committee = ut_act(date(2026, 2, 20), "Senate/ to standing committee", "Senate", "S")
    failed = ut_act(date(2026, 3, 3), "Senate/ failed 3rd reading", "Senate", "S")
    dead_actions = (house, committee, failed)
    dead = bill_state(snapshot(dead_actions, origin="ut-lower"))
    assert dead.stage == "dead"
    assert dead.transitions[-1].from_stage == "in_second_chamber"
    passed = ut_act(date(2026, 3, 5), "Senate/ passed 3rd reading", "Senate", "S")
    assert bill_state(snapshot((*dead_actions, passed), origin="ut-lower")).stage == "passed_both"
    # A reconsideration action still undoes the death, and the later passage then stands.
    reconsider = ActionSnap(
        acted_on=date(2026, 3, 4),
        chamber_id="ut-upper",
        actor="chamber",
        description="Senate/ motion to reconsider",
        classification=("reconsideration",),
    )
    result = bill_state(snapshot((*dead_actions, reconsider, passed), origin="ut-lower"))
    assert result.stage == "passed_both"


def test_indiana_dead_bill_signed_or_became_law_is_enacted() -> None:
    authored = in_act(date(2027, 1, 8), "Authored by Representative Example", "in-lower")
    referred = in_act(
        date(2027, 1, 12), "First reading: referred to Committee on Judiciary", "in-lower"
    )
    report = in_act(date(2027, 1, 20), "Committee report: do pass, adopted", "in-lower")
    failed = in_act(
        date(2027, 1, 27), "Third reading: failed; Roll Call 9: yeas 20, nays 29", "in-lower"
    )
    dead_actions = (authored, referred, report, failed)
    dead = bill_state(snapshot(dead_actions, origin="in-lower"))
    assert (dead.stage, dead.transitions[-1].from_stage) == ("dead", "passed_committee")
    signed = in_act(date(2027, 2, 10), "Signed by the Governor", None)
    result = bill_state(snapshot((*dead_actions, signed), origin="in-lower"))
    assert (result.stage, result.executive_action, result.enacted_on) == (
        "enacted",
        "signed",
        date(2027, 2, 10),
    )
    public_law = in_act(date(2027, 2, 10), "Public Law 12", None)
    result = bill_state(snapshot((*dead_actions, public_law), origin="in-lower"))
    assert (result.stage, result.executive_action, result.enacted_on) == (
        "enacted",
        "without_signature",
        date(2027, 2, 10),
    )


def test_each_later_executive_action_ends_dead() -> None:
    passed = act(date(2025, 2, 1), "Passed", "passage")
    died = act(date(2025, 2, 2), "DIED IN ASSEMBLY")
    for cls, stage, exec_action in (
        ("executive-receipt", "to_executive", None),
        ("executive-veto", "vetoed", "vetoed"),
        ("became-law", "enacted", "without_signature"),
        ("executive-signature", "enacted", "signed"),
    ):
        later = act(date(2025, 2, 3), "Governor acts", cls, chamber=None)
        # Receipt and signature/veto ignore the chamber on the action.
        result = bill_state(snapshot((passed, died, later)))
        assert (result.stage, result.executive_action) == (stage, exec_action), cls


def test_a_really_dead_bill_stays_dead_through_housekeeping_and_same_day_arrivals() -> None:
    passed = act(date(2025, 2, 1), "Passed", "passage")
    died = act(date(2025, 2, 2), "DIED IN ASSEMBLY")
    stayed = (
        passed,
        died,
        # Same-day introduction, referral and committee report do not revive: rule 3 wants a
        # date after the death (rule 2's passage may be later the same day).
        act(date(2025, 2, 2), "Introduced again", "introduction"),
        act(date(2025, 2, 2), "Referred again", "referral-committee"),
        act(date(2025, 2, 2), "Reported do pass", "committee-passage"),
        # Later housekeeping actions fit none of the revival rules.
        act(date(2025, 2, 3), "Tabled", "deferral"),
        act(date(2025, 2, 3), "SUBSTITUTED FOR A1", "substitution"),
        act(date(2025, 2, 3), "Amendment No. 1 died", "amendment-failure"),
        act(date(2025, 2, 3), "Read second time", "reading-2"),
        act(date(2025, 2, 3), "Notification sent to sponsor"),
    )
    assert bill_state(snapshot(stayed)).stage == "dead"
    # A referral on a later date does revive it (to in_committee from the introduced start).
    revived = (*stayed[:2], act(date(2025, 2, 4), "Referred again", "referral-committee"))
    assert bill_state(snapshot(revived)).stage == "in_committee"


def test_same_day_passage_after_death_revives_in_source_order() -> None:
    lower = act(date(2025, 2, 1), "Passed lower", "passage")
    died = act(date(2025, 2, 2), "Failed", "failure")
    # Same day, source order: passage after the death revives, on a later date too.
    upper = act(date(2025, 2, 2), "Passed upper", "passage", chamber="wa-upper")
    assert bill_state(snapshot((lower, died, upper))).stage == "passed_both"
    # A passage before the death on the same day is killed by it.
    assert bill_state(snapshot((lower, upper, died))).stage == "dead"


def test_a_veto_then_override_after_a_revival() -> None:
    lower_pass = act(date(2025, 2, 1), "Passed lower", "passage")
    died = act(date(2025, 2, 2), "Failed", "failure")
    upper_pass = act(date(2025, 2, 3), "Passed upper", "passage", chamber="wa-upper")
    veto = act(date(2025, 2, 4), "Vetoed", "executive-veto", chamber=None)
    revived = (lower_pass, died, upper_pass)
    assert bill_state(snapshot(revived)).stage == "passed_both"
    assert bill_state(snapshot((*revived, veto))).stage == "vetoed"
    one = act(date(2025, 2, 5), "Override lower", "veto-override-passage")
    assert bill_state(snapshot((*revived, veto, one))).stage == "vetoed"
    two = act(date(2025, 2, 6), "Override upper", "veto-override-passage", chamber="wa-upper")
    result = bill_state(snapshot((*revived, veto, one, two)))
    assert (result.stage, result.executive_action, result.enacted_on) == (
        "enacted",
        "veto_overridden",
        date(2025, 2, 6),
    )


def test_a_reconsideration_still_reverts_a_death() -> None:
    passed = act(date(2025, 2, 1), "Passed lower", "passage")
    failed = act(date(2025, 2, 2), "Failed", "failure")
    reconsider = act(date(2025, 2, 3), "Motion to reconsider", "reconsideration")
    result = bill_state(snapshot((passed, failed, reconsider)))
    assert result.stage == "passed_origin"


def test_an_ended_session_leaves_a_dead_bill_dead() -> None:
    passed = act(date(2025, 5, 14), "PASSED SENATE", "passage", chamber="ny-upper")
    died = act(date(2026, 1, 15), "DIED IN ASSEMBLY", chamber="ny-lower")
    again = act(date(2026, 6, 5), "PASSED SENATE", "passage", chamber="ny-upper")
    snap = snapshot((passed, died, again), origin="ny-upper")
    assert bill_state(snap).stage == "passed_origin"
    assert bill_state(snap.model_copy(update={"session_ended": True})).stage == "dead"
    # Enacted stays final even after the session has ended.
    signed = act(date(2026, 6, 10), "Signed", "executive-signature", chamber=None)
    enacted = snapshot((passed, died, again, signed), origin="ny-upper")
    assert bill_state(enacted.model_copy(update={"session_ended": True})).stage == "enacted"


# --- K-952: a recorded failed vote is never read as a passage or a death -----------------

NH_FAILED_PASSAGES = (
    "Ought to Pass: MF DV 178-195 01/03/2024 HJ 1 P. 87",
    "Ought to Pass: MF RC 191-192 04/11/2024 HJ 11 P. 24",
    "Ought to Pass: MF DV 180-183 Lacking Necessary Three-Fifths Vote 03/07/2024 HJ 7",
    "Ought to Pass: MF, VV; 03/07/2024; SJ 7",
    "Ought to Pass with Amendment : MF RC 184-191 03/28/2024 HJ 10 P. 118",
)


def test_nh_failed_ought_to_pass_is_not_a_passage_or_a_death() -> None:
    intro = act(date(2024, 1, 3), "Introduced 01/03/2024", "introduction", chamber="nh-lower")
    for text in NH_FAILED_PASSAGES:
        failed = act(
            date(2024, 1, 3),
            text,
            "committee-passage-favorable",
            "passage",
            chamber="nh-lower",
        )
        assert bill_state(snapshot((intro, failed), origin="nh-lower")).stage == "introduced"
        failure = act(date(2024, 1, 3), text, "failure", "passage", chamber="nh-lower")
        assert bill_state(snapshot((intro, failure), origin="nh-lower")).stage == "introduced"
    # After a real death, a later failed Ought to Pass does not revive it.
    death = act(
        date(2024, 1, 3),
        "Inexpedient to Legislate: MA VV 01/03/2024 HJ 1 P.",
        "failure",
        chamber="nh-lower",
    )
    for text in NH_FAILED_PASSAGES:
        for on in (date(2024, 1, 3), date(2024, 1, 4)):
            failed = act(on, text, "committee-passage-favorable", "passage", chamber="nh-lower")
            assert bill_state(snapshot((death, failed), origin="nh-lower")).stage == "dead"
    # Only the anchored wording is read: other text with MF or lower-case mf still passes.
    for text in (
        "Ought to Pass: mf DV 1-2",
        "Amendment to Ought to Pass: MF",
    ):
        other = act(date(2024, 1, 4), text, "passage", chamber="nh-lower")
        assert bill_state(snapshot((intro, other), origin="nh-lower")).stage == "passed_origin"


def test_nh_inexpedient_to_legislate_motion_failed_is_not_a_death() -> None:
    report = act(
        date(2024, 1, 3),
        "Committee Report: Ought to Pass",
        "committee-passage",
        "committee-passage-favorable",
        chamber="nh-lower",
    )
    failed_kill = act(
        date(2024, 4, 11),
        "Inexpedient to Legislate: MF RC 190-191 04/11/2024 HJ 11 P. 24",
        "failure",
        chamber="nh-lower",
    )
    assert (
        bill_state(snapshot((report, failed_kill), origin="nh-lower")).stage == "passed_committee"
    )
    adopted_kill = act(
        date(2024, 1, 3),
        "Inexpedient to Legislate: MA VV 01/03/2024 HJ 1 P.",
        "failure",
        chamber="nh-lower",
    )
    assert bill_state(snapshot((report, adopted_kill), origin="nh-lower")).stage == "dead"
    # A later failed Inexpedient motion does not revive a real death.
    later_failed = act(
        date(2024, 1, 4),
        "Inexpedient to Legislate: MF RC 10-20 01/03/2024",
        "committee-passage-unfavorable",
        chamber="nh-lower",
    )
    assert (
        bill_state(snapshot((report, adopted_kill, later_failed), origin="nh-lower")).stage
        == "dead"
    )


def test_nh_hb_1115_failed_kill_does_not_stop_real_passage_and_second_chamber() -> None:
    failed_kill = act(
        date(2024, 3, 21),
        "Inexpedient to Legislate: MF DV 182-191 03/21/2024",
        "failure",
        chamber="nh-lower",
    )
    passed = act(
        date(2024, 3, 21),
        "Ought to Pass: MA DV 194-180 03/21/2024 HJ 9 P. 84",
        "committee-passage-favorable",
        "passage",
        chamber="nh-lower",
    )
    senate = act(
        date(2024, 3, 26),
        "Introduced 03/21/2024 and Referred to Commerce; SJ 8",
        "introduction",
        "referral-committee",
        chamber="nh-upper",
    )
    snap = snapshot((failed_kill, passed), origin="nh-lower")
    assert bill_state(snap).stage == "passed_origin"
    assert (
        bill_state(snapshot((failed_kill, passed, senate), origin="nh-lower")).stage
        == "in_second_chamber"
    )


def test_virginia_failed_passage_vote_is_not_a_passage_or_a_death() -> None:
    intro = act(date(2024, 1, 10), "Introduced", "introduction", chamber="va-lower")
    for text in (
        "VOTE: Passage (49-Y 50-N)",
        "VOTE: Passage (49-Y 49-N)",
        "VOTE: Passage #2 (49-Y 50-N)",
        "VOTE: Block Vote Passage (12-Y 28-N)",
    ):
        vote = act(date(2024, 2, 13), text, "passage", chamber="va-lower")
        assert bill_state(snapshot((intro, vote), origin="va-lower")).stage == "introduced"
        vote_fail = act(date(2024, 2, 13), text, "failure", "passage", chamber="va-lower")
        assert bill_state(snapshot((intro, vote_fail), origin="va-lower")).stage == "introduced"
    passed = act(
        date(2024, 2, 13),
        "VOTE: Passage #2 (51-Y 47-N)",
        "passage",
        chamber="va-lower",
    )
    assert bill_state(snapshot((intro, passed), origin="va-lower")).stage == "passed_origin"
    passed_block = act(
        date(2024, 2, 13),
        "VOTE: Block Vote Passage (51-Y 47-N)",
        "passage",
        chamber="va-lower",
    )
    assert bill_state(snapshot((intro, passed_block), origin="va-lower")).stage == "passed_origin"
    defeat = act(
        date(2024, 2, 13),
        "Read third time and defeated by House (49-Y 50-N)",
        "reading-3",
        "failure",
        chamber="va-lower",
    )
    failed_vote = act(
        date(2024, 2, 13),
        "VOTE: Passage (49-Y 50-N)",
        "passage",
        chamber="va-lower",
    )
    assert bill_state(snapshot((defeat, failed_vote), origin="va-lower")).stage == "dead"
    # HB 1266: defeated, then passed and voted for passage the same day.
    tied = act(
        date(2024, 2, 13),
        "Read third time and defeated by House (49-Y 49-N)",
        "reading-3",
        "failure",
        chamber="va-lower",
    )
    passed_house = act(
        date(2024, 2, 13),
        "Passed House (51-Y 47-N)",
        "passage",
        chamber="va-lower",
    )
    vote2 = act(
        date(2024, 2, 13),
        "VOTE: Passage #2 (51-Y 47-N)",
        "passage",
        chamber="va-lower",
    )
    assert (
        bill_state(snapshot((tied, passed_house, vote2), origin="va-lower")).stage
        == "passed_origin"
    )
    # HB 1053: defeated one day, passed the next.
    defeated_1053 = act(
        date(2026, 2, 5),
        "Read third time and defeated by House (33-Y 64-N)",
        "reading-3",
        "failure",
        chamber="va-lower",
    )
    passed_1053 = act(
        date(2026, 2, 6),
        "Passed House (97-Y 1-N 0-A)",
        "passage",
        chamber="va-lower",
    )
    assert (
        bill_state(snapshot((defeated_1053, passed_1053), origin="va-lower")).stage
        == "passed_origin"
    )


def test_nh_introduction_citing_a_date_before_the_death_does_not_revive() -> None:
    death = act(
        date(2024, 2, 15),
        "Inexpedient to Legislate: MA RC 184-174 02/15/2024 HJ 5 P. 55",
        "failure",
        chamber="nh-lower",
    )
    old = act(
        date(2024, 4, 23),
        "Introduced 01/03/2024 and referred to Legislative Administration HJ 1 P. 3",
        "introduction",
        "referral-committee",
        chamber="nh-lower",
    )
    for _ in (1000, 1001):
        assert bill_state(snapshot((death, old), origin="nh-lower")).stage == "dead"
    # A later date does revive it, as before.
    new = act(
        date(2024, 4, 23),
        "Introduced 03/01/2024 and referred to Legislative Administration HJ 1 P. 3",
        "introduction",
        "referral-committee",
        chamber="nh-lower",
    )
    assert bill_state(snapshot((death, new), origin="nh-lower")).stage == "in_committee"


def test_alaska_rescind_action_failed_is_not_a_failed_passage() -> None:
    rescind = act(
        date(2025, 4, 10),
        "(H) RESCIND ACTION (FAILED) AM 5 PASSED Y21 N19",
        "passage",
        chamber="ak-lower",
    )
    assert bill_state(snapshot((rescind,), origin="ak-lower")).stage == "passed_origin"
    upper = act(date(2025, 4, 11), "Passed Senate", "passage", chamber="ak-upper")
    signed = act(date(2025, 5, 1), "Signed by Governor", "executive-signature", chamber=None)
    result = bill_state(snapshot((rescind, upper, signed), origin="ak-lower"))
    assert (result.stage, result.executive_action) == ("enacted", "signed")
