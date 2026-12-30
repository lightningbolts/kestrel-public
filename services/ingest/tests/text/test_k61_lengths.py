"""K-61: summary lengths (one sentence, 100 words, legal detail) of each bill version, over the
recorded HB 1128 (2025-26) text (decision 0072). The model is a fake; nothing here calls a live
API (rule 14)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import detail, lengths
from kestrel_ingest.text.worker import run

from .conftest import FakeModel, FixtureFetcher
from .test_k54_jobs import _details, _fetched
from .test_text_jobs import _rows


def _lengths(conn: Any) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select version_id::text, prompt_version, model, one_sentence, hundred_words, legal,"
        " input_chars, text_chars, created_at from core.summary_lengths order by version_id",
    )


def _requeue(conn: Any, versions: dict[str, str]) -> None:
    cur = conn.cursor()
    for vid in versions.values():
        assert detail.queue_detail(cur, vid) == 1
    conn.commit()


def test_one_call_writes_the_detail_and_every_length(conn: Any, store: LocalRawStore) -> None:
    model = FakeModel()
    versions = _fetched(conn, store, model)
    rows = _lengths(conn)
    assert {r[0] for r in rows} == set(versions.values())
    # One model call per version answers both the detailed summary and the lengths.
    assert len(model.json_prompts) == len(versions)
    assert {r[0] for r in _details(conn)} == set(versions.values())
    for _vid, prompt_version, name, sentence, words, legal, input_chars, text_chars, _ in rows:
        assert prompt_version == lengths.LENGTHS_PROMPT_VERSION and name == "fake-model"
        assert sentence.startswith("One sentence ") and len(sentence) <= 280
        assert words.startswith("About one hundred words ")
        legal = legal if isinstance(legal, dict) else json.loads(legal)
        assert legal == {
            "sections": [{"section": "Sec. 1", "effect": "Requires notice."}],
            "statutes": [{"cite": "RCW 59.12.040", "action": "amends"}],
            "definitions": [],
            "effective_dates": ["July 1, 2025: the notice rule."],
            "penalties": [],
        }
        assert 0 < input_chars <= text_chars
    assert all("one_sentence:" in p and "sections:" in p for p in model.json_prompts)

    # A rerun on unchanged text asks the model nothing and writes nothing.
    before = (_lengths(conn), _details(conn))
    _requeue(conn, versions)
    assert run(conn, store, FixtureFetcher(), model) == {"done": len(versions)}
    assert len(model.json_prompts) == len(versions)
    assert (_lengths(conn), _details(conn)) == before


def test_versions_with_a_detail_get_only_the_lengths(conn: Any, store: LocalRawStore) -> None:
    """Versions summarized before K-61: the job asks for the lengths alone."""
    model = FakeModel()
    versions = _fetched(conn, store, model)
    details = _details(conn)
    cur = conn.cursor()
    cur.execute("delete from core.summary_lengths")
    conn.commit()
    _requeue(conn, versions)
    model.json_prompts.clear()
    run(conn, store, FixtureFetcher(), model)
    assert len(model.json_prompts) == len(versions)
    assert all("overview:" not in p and "one_sentence:" in p for p in model.json_prompts)
    assert {r[0] for r in _lengths(conn)} == set(versions.values())
    assert _details(conn) == details  # the detailed summaries are untouched

    # And a detail missing with the lengths cached asks for the detail alone.
    cur.execute("delete from core.detailed_summaries")
    conn.commit()
    _requeue(conn, versions)
    model.json_prompts.clear()
    before = _lengths(conn)
    run(conn, store, FixtureFetcher(), model)
    assert len(model.json_prompts) == len(versions)
    assert all("one_sentence:" not in p and "overview:" in p for p in model.json_prompts)
    assert _lengths(conn) == before
    assert len(_details(conn)) == len(versions)


def test_one_call_counts_once_against_the_daily_limit(conn: Any, store: LocalRawStore) -> None:
    versions = _fetched(conn, store, FakeModel())
    assert detail.allowance(conn, daily=len(versions) + 1, per_run=25) == 1


def test_backfill_queues_versions_missing_lengths(conn: Any, store: LocalRawStore) -> None:
    from kestrel_ingest.text.backfill import due_extras

    _fetched(conn, store, FakeModel())
    assert due_extras(conn, "detail", None, None) == []
    cur = conn.cursor()
    cur.execute("delete from core.summary_lengths")
    conn.commit()
    [(newest,)] = _rows(
        conn,
        "select v.id::text from core.bill_versions v join core.bills b on b.id = v.bill_id"
        " where b.base_number = 1128 and v.text_object_key is not null"
        " order by v.ordinal desc limit 1",
    )
    assert due_extras(conn, "detail", None, None) == [newest]


def test_clean_keeps_lengths_in_bounds() -> None:
    with pytest.raises(ValueError):
        lengths.clean(["not", "an", "object"])
    with pytest.raises(ValueError):
        lengths.clean({"one_sentence": " ", "hundred_words": "", "legal": {"sections": []}})
    out = lengths.clean(
        {
            "one_sentence": "word " * 100,
            "hundred_words": "w " * 300,
            "legal": {
                "sections": [
                    {"section": "Sec. 2", "effect": "Repeals it."},
                    "bad",
                    {"section": ""},
                ],
                "statutes": [{"cite": "RCW 1.2.3", "action": "repeals"}] * 40,
                "penalties": ["", 5, "A class C felony."],
            },
        }
    )
    assert len(out["one_sentence"]) <= lengths.ONE_SENTENCE_CHARS
    assert out["one_sentence"].endswith("…") and "  " not in out["one_sentence"]
    assert len(out["hundred_words"].split()) == lengths.HUNDRED_WORDS_MAX
    assert out["legal"]["sections"] == [{"section": "Sec. 2", "effect": "Repeals it."}]
    assert len(out["legal"]["statutes"]) == lengths.MAX_LEGAL_ITEMS
    assert out["legal"]["penalties"] == ["A class C felony."]
    assert out["legal"]["definitions"] == [] and out["legal"]["effective_dates"] == []
    # A missing length is None; the others are kept.
    only = lengths.clean({"one_sentence": "Does a thing.", "legal": {}})
    assert only == {"one_sentence": "Does a thing.", "hundred_words": None, "legal": None}
