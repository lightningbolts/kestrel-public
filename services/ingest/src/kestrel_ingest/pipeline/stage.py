"""The bill stage machine (spec section 5, "Stage"). The only one: every source's snapshot goes
through it in `commit` (decision 0008).

It reads the Open Civic Data classifications of each action together with the action's
chamber. A stage moves forward only, except for a veto override, a reconsideration action, or
an action that revives a dead bill (decision 0848).

* A bill reaches the second chamber, or passes it, only after it passed its origin chamber.
* A veto stands until the override passes both houses (one house in a one-house legislature),
  or until the source records that the bill became law.
* A simple resolution (`simple_resolution`) is final once its own chamber agrees: it never
  goes past passed_origin.
* In a one-house legislature (`unicameral`), passage there is final passage: passed_both.
* When the numbering session is over (`session_ended`), a bill short of final passage is dead.
  A year's adjournment is not the end of a two-year session: Washington's first-year bills
  carry over, so nothing here kills a bill because a year ended (AGENTS.md section 9).
* An action that says the bill died kills it (decision 0108). The source's `failure` class
  says so. Where the source gives the action no class that says otherwise, a description that
  starts with "Died" does too: Arkansas's "Died on House Calendar at Sine Die adjournment." and
  Mississippi's "Died In Committee" carry no class in Open States. `committee-failure` alone is
  not a death: Washington and others use it for a "do not pass" report, and the bill can still
  move.
* A later action can revive a dead bill (decision 0848). An executive receipt, signature, veto
  or becoming law always ends the death (a governor only receives a bill that passed). A passage
  ends it on the same day in source order or on a later date; its new stage is worked out from
  the stage just before the death, or from `introduced` when that gives none. A later
  introduction, referral or committee report ends it only on a date after the death. A bill
  that really died stays dead through housekeeping, and a session that ended still leaves a bill
  short of final passage dead (`bill_state`).
* `last_action_on` is the latest action that has happened by the jurisdiction's own date
  (`today`, rule 7). A hearing listed ahead as an action is not the last action until its day
  comes (decision 0108).

`walk` returns every transition and the index of the action that caused it, so the committer
can write one stage.changed event per transition that a new action caused. Feeding the actions
one day at a time and all at once gives the same transitions.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from kestrel_ingest.snapshot import ActionSnap, BillSnapshot, Stage

ORDER: dict[Stage, int] = {
    "introduced": 0,
    "in_committee": 1,
    "passed_committee": 2,
    "passed_origin": 3,
    "in_second_chamber": 4,
    "passed_both": 5,
    "to_executive": 6,
    "enacted": 7,
    "vetoed": 7,
    "dead": 7,
}
TERMINAL: set[Stage] = {"enacted", "vetoed", "dead"}
# Stages a simple resolution never reaches.
_PAST_ONE_CHAMBER: set[Stage] = {"in_second_chamber", "passed_both", "to_executive"}
_SECOND_CHAMBER_ARRIVAL = {
    "introduction",
    "reading-1",
    "receipt",
    "referral-committee",
    "committee-passage",
    "committee-passage-favorable",
    "committee-passage-unfavorable",
}


# A description that says the bill died. The word leads ("Amendment No. 1 died" and "Motion to
# reconsider died" are about something else); a "(H)" or "(S)" chamber mark may come first.
_DIED = re.compile(r"^\W*(?:\([HS]\)\s*)?died\b", re.IGNORECASE)
# K-952: a recorded failed motion is never a passage or a death (decision 0852). Each pattern is
# anchored to the clerk's wording: New Hampshire's upper-case MF after "Ought to Pass" or
# "Inexpedient to Legislate" (and not MA), and Virginia's "VOTE: [words] Passage ... (n-Y m-N)"
# with ayes not greater than nays. Other states' wording is left alone.
_NH_FAILED_OUGHT = re.compile(r"^Ought to Pass\b.*\bMF\b")
_NH_INEXPEDIENT_MF = re.compile(r"^Inexpedient to Legislate\b.*\bMF\b")
_NH_INEXPEDIENT_MA = re.compile(r"^Inexpedient to Legislate\b.*\bMA\b")
_VA_PASSAGE_VOTE = re.compile(
    r"^VOTE:\s+(?:[A-Za-z]+\s+)*Passage(?:\s+#\d+)?\s*\((\d+)-Y\s+(\d+)-N\b"
)
# A cited legislative day (MM/DD/YYYY) in an introduction or referral's own text.
_CITED_DATE = re.compile(r"\b(\d{2})/(\d{2})/(\d{4})\b")
# Classes that leave a "Died ..." description to say what happened: none, or ones that agree.
_DEATH_CLASSES = {"failure", "committee-failure", "withdrawal", "deferral"}
# A later action of these classes ends a death even on the same day or without a passage seen.
_REVIVE_NOW = {
    "executive-signature",
    "became-law",
    "executive-veto",
    "executive-receipt",
    "passage",
}
# Introduction, referral and committee report end a death only on a date after it.
_REVIVE_LATER = {
    "introduction",
    "referral-committee",
    "committee-passage",
    "committee-passage-favorable",
    "committee-passage-unfavorable",
}


def _failed_passage(action: ActionSnap) -> bool:
    """Whether the action's text records a failed passage motion (decision 0852): New
    Hampshire's "Ought to Pass: MF ..." or a Virginia "VOTE: ... Passage ... (n-Y m-N)" whose
    ayes are not more than its nays."""
    text = action.description
    if _NH_FAILED_OUGHT.match(text):
        return True
    m = _VA_PASSAGE_VOTE.match(text)
    return m is not None and int(m[1]) <= int(m[2])


def _inexpedient_not_death(action: ActionSnap) -> bool:
    """New Hampshire's "Inexpedient to Legislate: MF ..." is a failed motion to kill the bill,
    so it is not a death (decision 0852). MA (motion adopted) still kills it."""
    text = action.description
    return bool(_NH_INEXPEDIENT_MF.match(text)) and not _NH_INEXPEDIENT_MA.match(text)


def died(action: ActionSnap) -> bool:
    """The action says the bill died: the source's `failure` class, or (decision 0108) a
    description that starts with "Died" on an action with no class that says otherwise. A
    recorded failed passage or failed Inexpedient to Legislate motion is neither a death nor a
    passage (decision 0852)."""
    if _failed_passage(action) or _inexpedient_not_death(action):
        return False
    c = set(action.classification)
    if "failure" in c:
        return True
    return c <= _DEATH_CLASSES and bool(_DIED.match(action.description))


@dataclass(frozen=True)
class Transition:
    from_stage: Stage
    to_stage: Stage
    action_index: int


def _committee_passage(c: Iterable[str]) -> bool:
    return any(k.startswith("committee-passage") for k in c)


def _candidate(
    action: ActionSnap, origin: str | None, current: Stage, unicameral: bool
) -> Stage | None:
    c = set(action.classification)
    if "executive-veto" in c:
        return "vetoed"
    if "executive-signature" in c or "became-law" in c:
        return "enacted"
    if "executive-receipt" in c:
        return "to_executive"
    if died(action):
        return "dead"
    if _failed_passage(action) or _inexpedient_not_death(action):
        return None
    chamber = action.chamber_id
    in_origin = chamber is not None and (origin is None or chamber == origin)
    in_second = not unicameral and chamber is not None and origin is not None and chamber != origin
    past_origin = ORDER[current] >= ORDER["passed_origin"]
    if "passage" in c:
        if unicameral:
            return "passed_both"
        if in_second:
            return "passed_both" if past_origin else None
        if in_origin and not past_origin:
            return "passed_origin"
        return None
    if in_second and c & _SECOND_CHAMBER_ARRIVAL:
        return "in_second_chamber" if past_origin else None
    if in_origin and _committee_passage(c):
        return "passed_committee"
    if in_origin and "referral-committee" in c:
        return "in_committee"
    if "introduction" in c:
        return "introduced"
    return None


def _cites_date_before(action: ActionSnap, dead_on: date) -> bool:
    """An introduction or referral whose own text cites an MM/DD/YYYY day before the death
    (decision 0852)."""
    if not (set(action.classification) & {"introduction", "referral-committee"}):
        return False
    for m in _CITED_DATE.finditer(action.description):
        try:
            cited = date(int(m[3]), int(m[1]), int(m[2]))
        except ValueError:
            continue
        if cited < dead_on:
            return True
    return False


def _revives(action: ActionSnap, dead_on: date) -> bool:
    """Whether a later action ends a death (decisions 0848, 0852)."""
    if _failed_passage(action) or _inexpedient_not_death(action):
        return False
    c = set(action.classification)
    if c & _REVIVE_NOW:
        return True
    if action.acted_on <= dead_on or not (c & _REVIVE_LATER):
        return False
    return not _cites_date_before(action, dead_on)


def _revived_candidate(
    action: ActionSnap,
    origin: str | None,
    pre_death: Stage,
    unicameral: bool,
) -> Stage | None:
    """The stage a reviving action reaches: from the stage just before the death, else as if
    the bill had started again (`introduced`)."""
    candidate = _candidate(action, origin, pre_death, unicameral)
    if candidate is None:
        candidate = _candidate(action, origin, "introduced", unicameral)
    return candidate


def walk(
    origin_chamber_id: str | None,
    actions: Sequence[ActionSnap],
    *,
    unicameral: bool = False,
    simple_resolution: bool = False,
) -> list[Transition]:
    stage: Stage = "introduced"
    history: list[Transition] = []
    override_chambers: set[str] = set()
    dead_from: Stage = "introduced"
    dead_on: date | None = None
    for i, action in enumerate(actions):
        c = set(action.classification)
        if stage == "vetoed":
            if "veto-override-passage" in c and action.chamber_id is not None:
                override_chambers.add(action.chamber_id)
            if (
                "veto-override-passage" in c and (unicameral or len(override_chambers) >= 2)
            ) or "became-law" in c:
                history.append(Transition(stage, "enacted", i))
                stage = "enacted"
            continue
        if "reconsideration" in c:
            # Undo the most recent passage or failure: the vote no longer stands.
            for t in reversed(history):
                if t.to_stage in {"passed_origin", "passed_both", "dead"} and t.to_stage == stage:
                    history.append(Transition(stage, t.from_stage, i))
                    stage = t.from_stage
                    break
            continue
        if stage == "dead":
            if dead_on is None or not _revives(action, dead_on):
                continue
            candidate = _revived_candidate(action, origin_chamber_id, dead_from, unicameral)
            if candidate is None or candidate == "dead":
                continue
            if simple_resolution and candidate in _PAST_ONE_CHAMBER:
                continue
            history.append(Transition(stage, candidate, i))
            stage = candidate
            continue
        candidate = _candidate(action, origin_chamber_id, stage, unicameral)
        if candidate is None or stage in TERMINAL:
            continue
        if simple_resolution and candidate in _PAST_ONE_CHAMBER:
            continue
        if ORDER[candidate] > ORDER[stage]:
            history.append(Transition(stage, candidate, i))
            if candidate == "dead":
                dead_from, dead_on = stage, action.acted_on
            stage = candidate
    return history


def final_stage(
    origin_chamber_id: str | None,
    actions: Sequence[ActionSnap],
    *,
    unicameral: bool = False,
    simple_resolution: bool = False,
) -> Stage:
    transitions = walk(
        origin_chamber_id, actions, unicameral=unicameral, simple_resolution=simple_resolution
    )
    return transitions[-1].to_stage if transitions else "introduced"


@dataclass(frozen=True)
class BillState:
    """The bill fields the committer derives from the actions, never from the source."""

    stage: Stage
    transitions: list[Transition]
    executive_action: str | None
    enacted_on: date | None
    last_action_on: date | None


def last_action_on(actions: Iterable[ActionSnap], today: date | None) -> date | None:
    """The date of the latest action on or before `today`, the jurisdiction's own date (rule 7).
    With no `today`, every action counts."""
    return max((a.acted_on for a in actions if today is None or a.acted_on <= today), default=None)


def state_from_actions(
    origin_chamber_id: str | None,
    actions: Sequence[ActionSnap],
    *,
    unicameral: bool = False,
    simple_resolution: bool = False,
    session_ended: bool = False,
    today: date | None = None,
) -> BillState:
    """The bill fields the committer computes from a snapshot's actions and flags. Stored rows
    are restaged from the same fields (decision 0848)."""
    transitions = walk(
        origin_chamber_id,
        actions,
        unicameral=unicameral,
        simple_resolution=simple_resolution,
    )
    stage: Stage = transitions[-1].to_stage if transitions else "introduced"
    if session_ended and stage not in TERMINAL:
        final: Stage = "passed_origin" if simple_resolution else "passed_both"
        if ORDER[stage] < ORDER[final]:
            stage = "dead"
    classes = {c for a in actions for c in a.classification}
    vetoed_once = any(t.to_stage == "vetoed" for t in transitions)
    executive_action = None
    if stage == "enacted" and vetoed_once:
        executive_action = "veto_overridden"
    elif stage == "vetoed":
        executive_action = "vetoed"
    elif stage == "enacted" and "executive-veto-line-item" in classes:
        executive_action = "partial_veto"
    elif stage == "enacted" and "executive-signature" in classes:
        executive_action = "signed"
    elif stage == "enacted" and "became-law" in classes:
        executive_action = "without_signature"
    enacted = next((t for t in reversed(transitions) if t.to_stage == "enacted"), None)
    return BillState(
        stage=stage,
        transitions=transitions,
        executive_action=executive_action,
        enacted_on=actions[enacted.action_index].acted_on if enacted else None,
        last_action_on=last_action_on(actions, today),
    )


def bill_state(snap: BillSnapshot, today: date | None = None) -> BillState:
    """Stage, executive action, enactment date, and last action date for a snapshot whose
    actions are in date order (pipeline.normalize sorts them). `today` is the jurisdiction's
    own date; the committer always passes it."""
    return state_from_actions(
        snap.origin_chamber_id,
        snap.actions,
        unicameral=snap.unicameral,
        simple_resolution=snap.simple_resolution,
        session_ended=snap.session_ended,
        today=today,
    )
