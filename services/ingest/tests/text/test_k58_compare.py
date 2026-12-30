"""K-58: the compare_bills job (decision 0069). Bills, versions, and stored summaries are made in
the test; the model is a fake, and nothing here calls a live API (rule 14)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from kestrel_ingest.jobs import PermanentJobError
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import compare
from kestrel_ingest.text.worker import run

from .conftest import FixtureFetcher
from .test_text_jobs import _rows

STATES = [
    ("ocd-jurisdiction/country:us/state:wa/government", "Washington", "wa"),
    ("ocd-jurisdiction/country:us/state:or/government", "Oregon", "or"),
    ("ocd-jurisdiction/country:us/state:id/government", "Idaho", "id"),
]
DETAIL = {
    "overview": "Requires landlords to give 90 days notice of a rent increase.",
    "changes": ["Notice goes from 60 to 90 days."],
    "affected": ["Landlords", "Tenants"],
    "money": ["A fine of $500 per violation."],
    "dates": ["Takes effect July 1."],
    "sections": [{"section": "Sec. 2", "cite": "RCW 59.18.140", "change": "Sets the notice."}],
}


class CompareModel:
    """Answers with the labels it was given, plus one it was not."""

    name = "fake-model"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def generate_json(self, prompt: str, schema: dict[str, Any]) -> Any:
        self.prompts.append(prompt)
        labels = [line[1:-1] for line in prompt.splitlines() if line.startswith("[")]
        return {
            "overview": "The bills differ on the notice period.",
            "common": ["All set a notice period for rent increases."],
            "differences": [
                {
                    "topic": "Notice period",
                    "bills": [{"bill": lab, "approach": f"{lab} sets one."} for lab in labels]
                    + [{"bill": "XX HB 9", "approach": "A bill that is not in the set."}],
                },
                # Only one known bill: dropped.
                {"topic": "Penalty", "bills": [{"bill": labels[0], "approach": "A fine."}]},
            ],
            "extra": "dropped",
        }


def _bills(conn: Any, plain_only: int | None = None, none_for: int | None = None) -> list[str]:
    """One bill in each of three states, each with a version and a stored summary: detailed,
    or plain for `plain_only`, or none for `none_for` (indexes into STATES)."""
    cur = conn.cursor()
    out = []
    for i, (jid, name, abbr) in enumerate(STATES):
        cur.execute(
            "insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)"
            " values (%s, 'state', %s, %s, 'America/Los_Angeles', 'Legislature')"
            " on conflict do nothing",
            (jid, name, abbr),
        )
        cur.execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
            " values (%s, 'k58', '2027 session', 'regular', true) returning id",
            (jid,),
        )
        session = str(cur.fetchone()[0])
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            " identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'HB', 100, 'HB 100', 'Rent notice', 'introduced', '\\x00', now())"
            " returning id",
            (jid, session),
        )
        bill = str(cur.fetchone()[0])
        cur.execute(
            "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal,"
            " url) values (%s, 'v1', 'Introduced', 1, 'https://example.test/v1.pdf') returning id",
            (bill,),
        )
        version = str(cur.fetchone()[0])
        if i == none_for:
            pass
        elif i == plain_only:
            cur.execute(
                "insert into core.summaries (version_id, style, prompt_version, model, body)"
                " values (%s, 'plain', 'k12-v1', 'fake-model', %s)",
                (version, f"{name} sets a notice rule."),
            )
        else:
            body = {**DETAIL, "overview": f"{name}: {DETAIL['overview']}"}
            cur.execute(
                "insert into core.detailed_summaries"
                " (version_id, prompt_version, model, body, input_chars, text_chars)"
                " values (%s, 'k54-v1', 'fake-model', %s::jsonb, 10, 10)",
                (version, json.dumps(body)),
            )
        out.append(bill)
    conn.commit()
    return out


def _comparisons(conn: Any) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select set_key, prompt_version, model, inputs, body from core.bill_comparisons",
    )


def test_a_requested_comparison_is_written_once_and_cached(conn: Any, store: LocalRawStore) -> None:
    bills = _bills(conn, plain_only=2)
    cur = conn.cursor()
    assert compare.queue_compare(cur, bills, "user-1") == 1
    assert compare.queue_compare(cur, list(reversed(bills)), "user-1") == 0  # one open job per set
    conn.commit()
    model = CompareModel()
    counts = run(conn, store, FixtureFetcher(), model)
    assert counts == {"done": 1}
    [(key, prompt_version, name, inputs, body)] = _comparisons(conn)
    assert key == compare.set_key(bills) and prompt_version == compare.COMPARE_PROMPT_VERSION
    assert name == "fake-model"
    inputs = inputs if isinstance(inputs, list) else json.loads(inputs)
    assert sorted(i["label"] for i in inputs) == ["ID HB 100", "OR HB 100", "WA HB 100"]
    assert {i["label"]: i["source"] for i in inputs}["ID HB 100"] == "plain"
    assert all(i["summary_at"] for i in inputs)  # which summary row was read, for the page
    # The model read the stored summaries, under their labels, and nothing else.
    [prompt] = model.prompts
    assert "[WA HB 100]\nWashington: Requires landlords" in prompt
    assert "Money: A fine of $500 per violation." in prompt
    assert "[ID HB 100]\nIdaho sets a notice rule." in prompt
    body = body if isinstance(body, dict) else json.loads(body)
    assert set(body) == {"overview", "common", "differences"}
    [diff] = body["differences"]  # the one-bill topic is dropped
    assert diff["topic"] == "Notice period"
    assert sorted(e["bill_id"] for e in diff["bills"]) == sorted(bills)  # unknown label dropped

    # Idempotency: the same request again asks the model nothing and writes nothing.
    assert compare.queue_compare(cur, bills, "user-2") == 1
    conn.commit()
    assert run(conn, store, FixtureFetcher(), model) == {"done": 1}
    assert len(model.prompts) == 1 and len(_comparisons(conn)) == 1

    # A newer summary of one bill makes a new row next to the old one.
    cur.execute(
        "update core.summaries set body = 'Idaho now sets a longer notice.' where style = 'plain'"
    )
    conn.commit()
    assert compare.compare_bills(conn, model, bills) is True
    assert len(_comparisons(conn)) == 2


def test_a_bill_with_no_summary_or_a_bad_set_is_a_permanent_failure(conn: Any) -> None:
    bills = _bills(conn, none_for=1)
    with pytest.raises(PermanentJobError, match="OR HB 100 has no stored summary"):
        compare.compare_bills(conn, CompareModel(), bills)
    with pytest.raises(PermanentJobError):
        compare.compare_bills(conn, CompareModel(), bills[:1])
    with pytest.raises(PermanentJobError):
        compare.compare_bills(
            conn, CompareModel(), bills + ["00000000-0000-7000-8000-000000000058"]
        )
    assert _comparisons(conn) == []


def test_compare_jobs_wait_without_a_model_and_respect_the_caps(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    bills = _bills(conn)
    cur = conn.cursor()
    pairs = [bills[:2], bills[1:], [bills[0], bills[2]]]
    for p in pairs:
        compare.queue_compare(cur, p, "user-1")
    conn.commit()
    run(conn, store, FixtureFetcher(), None)
    assert _comparisons(conn) == []  # no model: the jobs wait
    monkeypatch.setenv("COMPARE_RUN_LIMIT", "1")
    run(conn, store, FixtureFetcher(), CompareModel())
    assert len(_comparisons(conn)) == 1
    assert compare.allowance(conn, daily=2, per_run=25) == 1
    monkeypatch.setenv("COMPARE_RUN_LIMIT", "25")
    monkeypatch.setenv("COMPARE_DAILY_LIMIT", "2")
    run(conn, store, FixtureFetcher(), CompareModel())
    assert len(_comparisons(conn)) == 2  # the day's budget is spent; the third waits
    waiting = _rows(
        conn,
        "select count(*) from ingest.jobs where kind = %s and status = 'pending'",
        (compare.KIND,),
    )
    assert waiting == [(1,)]


def test_clean_needs_an_overview_and_keeps_known_labels() -> None:
    items = [
        compare.BillInput("a", "WA HB 1", "detail", "v1", "x"),
        compare.BillInput("b", "OR SB 2", "plain", "v2", "y"),
    ]
    with pytest.raises(ValueError):
        compare.clean(["no"], items)
    with pytest.raises(ValueError):
        compare.clean({"overview": " "}, items)
    out = compare.clean(
        {
            "overview": "Differ.",
            "common": ["Both", "", 3],
            "differences": [
                {
                    "topic": "Scope",
                    "bills": [
                        {"bill": "wa hb 1", "approach": "Wide."},
                        {"bill": "OR SB 2", "approach": "Narrow."},
                        {"bill": "OR SB 2", "approach": "Repeated."},
                    ],
                },
                "not an object",
            ],
        },
        items,
    )
    assert out == {
        "overview": "Differ.",
        "common": ["Both"],
        "differences": [
            {
                "topic": "Scope",
                "bills": [
                    {"bill_id": "a", "approach": "Wide."},
                    {"bill_id": "b", "approach": "Narrow."},
                ],
            }
        ],
    }
