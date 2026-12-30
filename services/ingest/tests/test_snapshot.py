"""Action identity and the content hash (AGENTS.md rules 4 and 8), on the shared snapshot and
normalizer that every source uses (decision 0008)."""

from datetime import date

from kestrel_ingest.pipeline.normalize import action_hash, content_hash, normalize
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot


def test_action_hash_ignores_case_and_spacing() -> None:
    d = date(2025, 1, 13)
    assert action_hash(d, "wa-lower", "First  reading,\nreferred") == action_hash(
        d, "wa-lower", "first reading, referred"
    )
    assert action_hash(d, "wa-lower", "x") != action_hash(d, "wa-upper", "x")
    assert action_hash(d, None, "x") != action_hash(date(2025, 1, 14), None, "x")


def snap(**kw: object) -> BillSnapshot:
    base: dict[str, object] = dict(
        source="openstates",
        source_key="ocd-bill/1",
        jurisdiction_id="wa",
        session_identifier="2025-2026",
        bill_type="HB",
        base_number=1000,
        identifier="HB 1000",
        title="T",
        origin_chamber_id="wa-lower",
    )
    base.update(kw)
    return BillSnapshot(**base)  # type: ignore[arg-type]


def h(s: BillSnapshot) -> bytes:
    return content_hash(normalize(s))


def test_content_hash_is_stable_and_moves_on_change() -> None:
    a = ActionSnap(
        acted_on=date(2025, 1, 13),
        chamber_id="wa-lower",
        actor="chamber",
        description="First reading",
    )
    assert h(snap(actions=(a,))) == h(snap(actions=(a,)))
    assert h(snap(actions=(a,))) != h(snap())


def test_extra_source_keys_do_not_depend_on_order() -> None:
    # Open States lists one Washington bill once per yearly session; those copies are one
    # bill (rule 6), and the order they arrive in does not move the hash.
    assert h(snap(other_source_keys=("ocd-bill/2", "ocd-bill/3"))) == h(
        snap(other_source_keys=("ocd-bill/3", "ocd-bill/2", "ocd-bill/1"))
    )
