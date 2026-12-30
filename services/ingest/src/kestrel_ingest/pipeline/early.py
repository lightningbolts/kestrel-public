"""Early floor results: hints from a faster source, settled by the official record (decision 0152).

A hint source (the Senate Periodical Press Gallery floor log, K-151; the House Clerk floor
summary, K-106) reports a floor vote before LIS or BILLSTATUS do. Vermont's Bills Passed lists
(K-156) report a chamber's passage before Open States does. Each result is one
`core.early_actions` row and, the first time, one `action.added` event whose payload says where it
came from and, for the gallery, that it is not yet the official record (the Clerk's summary is
the House's own record, decision 0153).

When the official action arrives, `settle` matches it to the hint by bill, chamber, day, and kind
of vote (`floor_kind`):

* Same outcome and, where both give one, the same tally: the hint is confirmed and the official
  action writes no `action.added` event, so nobody gets the same news twice.
* A different outcome or tally: the hint is corrected and the official action's event becomes one
  correction (`payload.corrects`), sent once whichever official row comes first.

A hint from an official source (the Senate's LIS floor activity file, decision 0244) also settles
a pending hint from an unofficial one (the press gallery) the same way, before BILLSTATUS comes:
`record_hint` confirms the gallery's row with no second alert, or sends one correction.

Stage changes still come only from the official record: a hint never moves a bill's stage.

`floor_kind` reads the kinds of vote from the official text, so both chambers settle alike.
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol, cast

from kestrel_ingest.backfill.seed import STATES, US, jurisdiction_id, state_chambers

SOURCE_LABELS = {
    "us-senate-press": "Senate Periodical Press Gallery",
    "us-house-floor": "House Clerk floor summary",
    # The Pennsylvania House Parliamentarian's report at adjournment (K-108, decision 0225). It
    # says it "is not an official record"; the Bill History XML settles it.
    "pa-house-session": "PA House Daily Session Update",
    "us-senate-floor": "Senate floor activity file",
    "vt-legislature-milestones": "Vermont General Assembly, Bills Passed",
    # State early floor feeds (K-873, decision 0779): official real-time RSS/HTML floor lists
    # settled by each state's primary bill-history adapter.
    "tx-tlo-passed": "Texas Legislature, Today's Passed Bills",
    "de-legis-passed": "Delaware General Assembly, Passed Legislation",
    "ky-lrc-passed": "Kentucky LRC, Passed Both Houses",
    "wv-wvlegis-floor": "West Virginia Legislature, Floor Activity",
    # Live chamber broadcast closed-caption hints (K-876, decision 0781): unofficial hints across
    # all jurisdictions, settled automatically when the official bill-history commit arrives.
    "live-floor-captions": "Live chamber floor broadcast",
}
# A hint source that is itself a chamber's own record (decision 0153): its alert names the source
# but does not say "not yet the official record". It is still settled by BILLSTATUS, because the
# bill's action list holds one source's rows and rule 8's hash cannot match the two.
OFFICIAL_SOURCES = frozenset(
    {
        "us-house-floor",
        "us-senate-floor",
        "vt-legislature-milestones",
        "tx-tlo-passed",
        "de-legis-passed",
        "ky-lrc-passed",
        "wv-wvlegis-floor",
    }
)
NOT_OFFICIAL = "Not yet the official record"
# Vermont (K-156, decision 0246) and state early floor feeds (K-873, decision 0779): passage and
# concurrence actions settle by normalized classification rather than chamber-specific wording.
VT_CHAMBERS = ("vt-lower", "vt-upper")
_WORDING_CHAMBERS = frozenset({"us-upper", "us-lower", "pa-upper", "pa-lower"})
PASSAGE_CHAMBERS = tuple(
    ch.id for st in STATES for ch in state_chambers(st) if ch.id not in _WORDING_CHAMBERS
)
FLOOR_CHAMBERS = ("us-upper", "us-lower", "pa-upper", "pa-lower", *PASSAGE_CHAMBERS)
# All US jurisdictions (Congress, 50 states, DC, PR) settle pending early hints on commit (K-876).
SETTLED_JURISDICTIONS = frozenset({US, *(jurisdiction_id(st) for st in STATES)})


class _Event(Protocol):  # pipeline.commit.Event, without the import cycle
    @property
    def type(self) -> str: ...
    @property
    def occurred_on(self) -> date | None: ...
    @property
    def payload(self) -> dict[str, Any]: ...


@dataclass(frozen=True)
class FloorKind:
    family: str  # 'final', 'cloture', 'cloture_proceed', 'proceed', 'concur', 'recommit'
    prevailed: bool
    yeas: int | None = None
    nays: int | None = None


# --- the official text ---------------------------------------------------------------------------

_LOC = re.compile(
    r"^(?:(?:passed/agreed to|failed of passage/not agreed to) in (?:senate|house)"
    r"|resolving differences -- house actions|conference report agreed to in house):\s*"
)
# The Senate: "Yea-Nay Vote. 62 - 33". The House: "by the Yeas and Nays: (2/3 required): 401 - 0",
# "by recorded vote: 220 - 205".
_TALLY = re.compile(
    r"(?:vote\.?|yeas and nays|recorded vote)\s*:?\s*(?:\(2/3 required\)\s*:?\s*)?(\d+)\s*-\s*(\d+)"
)
# The House Clerk's result words (BILLSTATUS copies its House floor rows from the Clerk). The
# group matches a failure.
_HOUSE_RESULT = r"(?:,? as amended)? (?:agreed to|passed|(failed|not agreed to))\b"
_MEASURE = r"(?:the )?(?:measure|bill|resolution|joint resolution|concurrent resolution)"
_KINDS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(rf"^cloture (?:motion )?on the motion to proceed to {_MEASURE} (not )?invoked"),
        "cloture_proceed",
    ),
    (re.compile(rf"^cloture (?:motion )?on {_MEASURE} (not )?invoked"), "cloture"),
    (
        re.compile(rf"^motion to proceed to (?:consideration of )?{_MEASURE} (not )?agreed to"),
        "proceed",
    ),
    (
        re.compile(r"^(failed of passage in |not )?passed senate|^(failed of passage) in senate"),
        "final",
    ),
    (
        re.compile(
            r"^(?:simple |concurrent |joint )?resolution (not )?(?:agreed to|passed) in senate"
        ),
        "final",
    ),
    # A Senate resolution offered and adopted at once (LIS and BILLSTATUS alike, decision 0244).
    (
        re.compile(r"^submitted in the senate, considered, and (not )?agreed to"),
        "final",
    ),
    # The House (K-106, decision 0153).
    (re.compile(rf"^on passage{_HOUSE_RESULT}"), "final"),
    (
        re.compile(
            rf"^on motion to suspend the rules and (?:pass the bill|agree to the"
            rf" (?:resolution|concurrent resolution|joint resolution)){_HOUSE_RESULT}"
        ),
        "final",
    ),
    (re.compile(rf"^on agreeing to the resolution{_HOUSE_RESULT}"), "final"),
    (re.compile(rf"^on motion to recommit(?: with instructions)?{_HOUSE_RESULT}"), "recommit"),
    (
        re.compile(
            rf"^on motion that the house (?:suspend the rules and )?(?:agree|concur) (?:to|in)"
            rf" the senate amendments?(?: to the house amendments?)?(?: with an amendment)?"
            rf"{_HOUSE_RESULT}"
        ),
        "concur",
    ),
    (re.compile(rf"^on agreeing to the conference report{_HOUSE_RESULT}"), "concur"),
)


# Pennsylvania's Bill History XML (K-108, decision 0225): "Third consideration and final passage,
# Oct. 21, 2026 (148-55)", "House concurred in Senate amendments, Oct. 21, 2026 (203-0)",
# "Adopted, Nov. 10, 2026 (202-0)". The group matches a failure.
_PA_TALLY = re.compile(r"\((\d+)-(\d+)\)\s*$")
_PA_KINDS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^third consideration and (defeated on )?final passage\b"), "final"),
    (re.compile(r"^(defeated on )?final passage,"), "final"),
    (re.compile(r"^(?:introduced and )?(not )?adopted,"), "final"),
    (re.compile(r"^(?:house|senate) (non-?)?concurred in (?:house|senate) amendments"), "concur"),
)


def _pa_floor_kind(text: str) -> FloorKind | None:
    tally = _PA_TALLY.search(text)
    yeas, nays = (int(tally[1]), int(tally[2])) if tally else (None, None)
    for pattern, family in _PA_KINDS:
        m = pattern.match(text)
        if m:
            return FloorKind(family, not any(m.groups()), yeas, nays)
    return None


def floor_kind(
    description: str,
    classification: tuple[str, ...] | list[str],
    chamber_id: str | None = None,
) -> FloorKind | None:
    """The kind of floor vote an official action records, or None for any other action. A
    Pennsylvania chamber's text is read with its own patterns."""
    if chamber_id is not None and chamber_id.startswith("pa-"):
        return _pa_floor_kind(" ".join(description.lower().split()))
    text = _LOC.sub("", " ".join(description.lower().split()))
    tally = _TALLY.search(text)
    yeas, nays = (int(tally[1]), int(tally[2])) if tally else (None, None)
    for pattern, family in _KINDS:
        m = pattern.match(text)
        if m:
            prevailed = not any(m.groups())  # a "not" or "failed of passage" group matched
            return FloorKind(family, prevailed, yeas, nays)
    return None


def official_kind(
    chamber_id: str | None, description: str, classification: tuple[str, ...] | list[str]
) -> FloorKind | None:
    """`floor_kind` for Congress and Pennsylvania; for state passage feeds, a passage, failure, or
    concurrence by its classification."""
    if chamber_id in PASSAGE_CHAMBERS:
        if "passage" in classification:
            return FloorKind("final", True)
        if "failure" in classification and "concurrence" not in classification:
            return FloorKind("final", False)
        lower = description.lower()
        if "concurrence" in classification or "concur" in lower:
            failed = (
                "failure" in classification
                or "not concur" in lower
                or "refused to concur" in lower
                or "nonconcur" in lower
                or "failed" in lower
            )
            return FloorKind("concur", not failed)
        return None
    return floor_kind(description, classification, chamber_id)


def differs(official: FloorKind, prevailed: bool, yeas: int | None, nays: int | None) -> bool:
    if official.prevailed != prevailed:
        return True
    if None in (official.yeas, official.nays, yeas, nays):
        return False
    return (official.yeas, official.nays) != (yeas, nays)


# --- hints ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class HintRow:
    bill_id: Any
    identifier: str
    source: str
    chamber_id: str
    acted_on: date
    family: str
    prevailed: bool
    yeas: int | None
    nays: int | None
    description: str
    source_ref: str


_CHAMBER_DEDUPE_SOURCES = frozenset(
    {
        "tx-tlo-passed",
        "de-legis-passed",
        "ky-lrc-passed",
        "wv-wvlegis-floor",
        "live-floor-captions",
    }
)


def hint_dedupe_key(row: HintRow) -> str:
    outcome = "yes" if row.prevailed else "no"
    if row.source in _CHAMBER_DEDUPE_SOURCES:
        return (
            f"early:{row.source}:{row.chamber_id}:{row.acted_on.isoformat()}:{row.family}:{outcome}"
        )
    return f"early:{row.source}:{row.acted_on.isoformat()}:{row.family}:{outcome}"


def hint_payload(row: HintRow, early_id: Any, raw_object_id: int | None = None) -> dict[str, Any]:
    label = SOURCE_LABELS.get(row.source, row.source)
    classification = ["passage" if row.prevailed else "failure"] if row.family == "final" else []
    official = row.source in OFFICIAL_SOURCES
    payload: dict[str, Any] = {
        "identifier": row.identifier,
        "source": row.source,
        "source_label": label,
        "official": official,
        "description": row.description,
        "chamber_id": row.chamber_id,
        "classification": classification,
        "family": row.family,
        "early_action_id": str(early_id),
    }
    if raw_object_id is not None:
        payload["raw_object_id"] = raw_object_id
    if not official:
        payload["note"] = NOT_OFFICIAL
    if row.yeas is not None:
        payload["counts"] = {"yea": row.yeas, "nay": row.nays}
    return payload


def _official_match(cur: Any, row: HintRow) -> tuple[Any, FloorKind] | None:
    cur.execute(
        "select id, description, classification from core.bill_actions"
        " where bill_id = %s and chamber_id = %s and acted_on = %s and removed_at is null"
        " order by ordinal",
        (row.bill_id, row.chamber_id, row.acted_on),
    )
    found = None
    for action_id, description, classification in cur.fetchall():
        kind = official_kind(row.chamber_id, description, tuple(classification or ()))
        if kind is not None and kind.family == row.family:
            if found is None or (found[1].yeas is None and kind.yeas is not None):
                found = (action_id, kind)
    return found


def record_hint(
    cur: Any, row: HintRow, raw_object_id: int | None, run_id: int, *, live: bool
) -> tuple[str, dict[str, Any]] | None:
    """Write or update the hint's row. Returns the (dedupe key, payload) of the event to record,
    or None when this hint is no news: the official record has it already, an edited post
    repeats a result already sent, or the run is a backfill (rule 5). A changed outcome on a
    pending hint is news (a new key). A returned event marks the row announced."""
    cur.execute(
        "select id, prevailed, status, announced from core.early_actions"
        " where bill_id = %s and chamber_id = %s and acted_on = %s and family = %s"
        " and source = %s for update",
        (row.bill_id, row.chamber_id, row.acted_on, row.family, row.source),
    )
    existing = cur.fetchone()
    if existing is None:
        official = _official_match(cur, row)
        status, action_id = "pending", None
        if official is not None:
            action_id = official[0]
            status = (
                "corrected"
                if differs(official[1], row.prevailed, row.yeas, row.nays)
                else "confirmed"
            )
        elif row.source not in OFFICIAL_SOURCES:
            # An official source's hint came first (decision 0244): this one is old news.
            earlier = _official_hint(cur, row)
            if earlier is not None:
                wrong = differs(earlier, row.prevailed, row.yeas, row.nays)
                status = "corrected" if wrong else "confirmed"
        cur.execute(
            "insert into core.early_actions (bill_id, source, chamber_id, acted_on, family,"
            " prevailed, yeas, nays, description, source_ref, status, official_action_id,"
            " raw_object_id, first_run_id, last_run_id, settled_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
            " case when %s = 'pending' then null else now() end) returning id",
            (
                row.bill_id,
                row.source,
                row.chamber_id,
                row.acted_on,
                row.family,
                row.prevailed,
                row.yeas,
                row.nays,
                row.description,
                row.source_ref,
                status,
                action_id,
                raw_object_id,
                run_id,
                run_id,
                status,
            ),
        )
        early_id = cur.fetchone()[0]
        if status != "pending":
            return None
        if row.source in OFFICIAL_SOURCES and live:
            # A backfill leaves the gallery's hints for BILLSTATUS to settle (rule 5).
            settled = _settle_unofficial(cur, row, early_id)
            if settled is not _NOT_SENT:
                return cast(tuple[str, dict[str, Any]] | None, settled)
        if not live:
            return None
        _announce(cur, early_id)
        return hint_dedupe_key(row), hint_payload(row, early_id, raw_object_id)

    early_id, old_prevailed, status, announced = existing
    if status != "pending":  # the official record settled it; the post's later text is moot
        cur.execute(
            "update core.early_actions set description = %s, raw_object_id = %s,"
            " last_run_id = %s where id = %s",
            (row.description, raw_object_id, run_id, early_id),
        )
        return None
    if announced and old_prevailed == row.prevailed:
        # An edit after the alert went out: a new tally or wording, the same result. No second
        # alert. The row keeps the tally and line subscribers were sent, so `settle` compares
        # the official record with what they saw and corrects it if that was wrong.
        cur.execute(
            "update core.early_actions set source_ref = %s, raw_object_id = %s,"
            " last_run_id = %s where id = %s",
            (row.source_ref, raw_object_id, run_id, early_id),
        )
        return None
    cur.execute(
        "update core.early_actions set prevailed = %s, yeas = %s, nays = %s, description = %s,"
        " source_ref = %s, raw_object_id = %s, last_run_id = %s where id = %s",
        (
            row.prevailed,
            row.yeas,
            row.nays,
            row.description,
            row.source_ref,
            raw_object_id,
            run_id,
            early_id,
        ),
    )
    if old_prevailed == row.prevailed or not live:
        # Not yet announced (a backfill wrote it): take the new text silently. Rule 5: no alert
        # on history.
        return None
    _announce(cur, early_id)
    return hint_dedupe_key(row), hint_payload(row, early_id)


def _announce(cur: Any, early_id: Any) -> None:
    cur.execute("update core.early_actions set announced = true where id = %s", (early_id,))


def _official_hint(cur: Any, row: HintRow) -> FloorKind | None:
    """The result an official source's hint (not yet in BILLSTATUS) gives for this vote."""
    cur.execute(
        "select prevailed, yeas, nays from core.early_actions"
        " where bill_id = %s and chamber_id = %s and acted_on = %s and family = %s"
        " and source = any(%s) order by detected_at limit 1",
        (row.bill_id, row.chamber_id, row.acted_on, row.family, sorted(OFFICIAL_SOURCES)),
    )
    found = cur.fetchone()
    return None if found is None else FloorKind(row.family, found[0], found[1], found[2])


_NOT_SENT: Any = object()


def _settle_unofficial(cur: Any, row: HintRow, early_id: Any) -> Any:
    """An official source's new hint settles the unofficial hints still pending for the same
    vote, as BILLSTATUS's `settle` would. Returns `_NOT_SENT` when none of them was announced
    (the official hint alerts as usual); otherwise None (a confirmation: no second alert) or the
    (dedupe key, payload) of one correction. Either way the official row counts as announced,
    because subscribers have its news, so BILLSTATUS later checks it the same way."""
    cur.execute(
        "select id, source, prevailed, yeas, nays, description, announced"
        " from core.early_actions"
        " where bill_id = %s and chamber_id = %s and acted_on = %s and family = %s"
        " and status = 'pending' and source <> all(%s) order by detected_at for update",
        (row.bill_id, row.chamber_id, row.acted_on, row.family, sorted(OFFICIAL_SOURCES)),
    )
    rows = cur.fetchall()
    official = FloorKind(row.family, row.prevailed, row.yeas, row.nays)
    correction = None
    for other_id, source, prevailed, yeas, nays, description, announced in rows:
        wrong = differs(official, prevailed, yeas, nays)
        cur.execute(
            "update core.early_actions set status = %s, settled_at = now() where id = %s",
            ("corrected" if wrong else "confirmed", other_id),
        )
        if wrong and announced and correction is None:
            payload = hint_payload(row, early_id)
            payload["corrects"] = {
                "early_action_id": str(other_id),
                "source": source,
                "source_label": SOURCE_LABELS.get(source, source),
                "description": description,
            }
            correction = (f"early-correction:{other_id}", payload)
    if not any(r[6] for r in rows):
        return _NOT_SENT
    _announce(cur, early_id)
    return correction


# --- settling ------------------------------------------------------------------------------------


def settle[E: _Event](cur: Any, bill_id: Any, events: list[E]) -> list[E]:
    """Match each official floor action.added against the bill's hints. Drops the events the
    hints already announced and turns a mismatch into one correction. Other events pass as
    they are."""
    out: list[E] = []
    for event in events:
        p = event.payload
        kind = None
        if (
            event.type == "action.added"
            and p.get("chamber_id") in FLOOR_CHAMBERS
            and event.occurred_on is not None
        ):
            kind = official_kind(
                p["chamber_id"], str(p.get("description") or ""), p.get("classification") or ()
            )
        if kind is None:
            out.append(event)
            continue
        cur.execute(
            "select id, source, prevailed, yeas, nays, description, status, announced"
            " from core.early_actions"
            " where bill_id = %s and chamber_id = %s and acted_on = %s and family = %s"
            " order by detected_at for update",
            (bill_id, p["chamber_id"], event.occurred_on, kind.family),
        )
        rows = cur.fetchall()
        if not rows:
            out.append(event)
            continue
        cur.execute(
            "select id from core.bill_actions where bill_id = %s and acted_on = %s"
            " and description = %s and removed_at is null order by ordinal limit 1",
            (bill_id, event.occurred_on, p.get("description")),
        )
        found = cur.fetchone()
        action_id = found[0] if found else None
        correction = None
        keep = not any(r[7] for r in rows)  # no alert went out for any hint: alert as usual
        for early_id, source, prevailed, yeas, nays, description, status, announced in rows:
            if status != "pending":
                continue  # settled by an earlier official row (the Senate and LOC rows)
            wrong = differs(kind, prevailed, yeas, nays)
            cur.execute(
                "update core.early_actions set status = %s, official_action_id = %s,"
                " settled_at = now() where id = %s",
                ("corrected" if wrong else "confirmed", action_id, early_id),
            )
            if wrong and announced and correction is None:
                correction = dataclasses.replace(
                    cast(Any, event),  # a dataclass: pipeline.commit.Event
                    dedupe_key=f"early-correction:{early_id}",
                    payload={
                        **p,
                        "corrects": {
                            "early_action_id": str(early_id),
                            "source": source,
                            "source_label": SOURCE_LABELS.get(source, source),
                            "description": description,
                        },
                    },
                )
        if keep:
            out.append(event)
        elif correction is not None:
            out.append(correction)
    return out
