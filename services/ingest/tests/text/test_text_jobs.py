"""The text jobs end to end on HB 1128 (2025-26), from the recorded WSLWS payloads and the
recorded printed PDFs (K-12 Done when).

The bill has three versions of its text as it moved (Original, Substitute, Second Substitute),
then the passed and session-law prints. The normalizer queues a text fetch for each version;
the worker fetches each PDF, stores it raw first, writes the line map, diffs each version
against its neighbours, and writes summaries with a fake model. The test checks the neighbour
diffs, one pair asked for on demand, and the stored line map against the 21 sampled printed
lines.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from kestrel_ingest.adapters.wa_wslws.parse import TZ
from kestrel_ingest.adapters.wa_wslws.replay import FixtureClient, ReplayAdapter
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runner import run_refs
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.text.diff import DIFF_VERSION
from kestrel_ingest.text.summarize import CITED_PROMPT_VERSION, PROMPT_VERSION
from kestrel_ingest.text.worker import run
from wa_wslws.conftest import FIXTURES

from .conftest import TEXT_FIXTURES, FakeModel, FixtureFetcher
from .test_pdf_lines import SAMPLES

THREE = ["1128", "1128-S", "1128-S2"]


def _rows(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


def _load_bill(conn: Any, store: LocalRawStore) -> None:
    ensure_wa(conn, "2025-2026")
    adapter = ReplayAdapter(FixtureClient(FIXTURES))
    run_id = start_run(conn, adapter.name, WA, "replay")
    result = run_refs(conn, adapter, store, run_id, "replay", [adapter.ref(1128)], timezone=TZ)
    finish_run(conn, run_id, "succeeded", dict(result.counts), result.errors)
    assert result.errors == []


def _versions(conn: Any) -> dict[str, str]:
    """source_version_key -> version id."""
    return {
        k: str(i)
        for k, i in _rows(
            conn,
            "select v.source_version_key, v.id from core.bill_versions v"
            " join core.bills b on b.id = v.bill_id where b.base_number = 1128",
        )
    }


def test_three_versions_get_lines_diffs_and_summaries(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    versions = _versions(conn)
    assert set(THREE) <= set(versions)
    queued = _rows(conn, "select kind, status from ingest.jobs where kind = 'fetch_text'")
    assert len(queued) == len(versions) and {s for _, s in queued} == {"pending"}

    fetcher = FixtureFetcher()
    model = FakeModel()
    counts = run(conn, store, fetcher, model)
    # One fetch, one summary, and one detailed summary per version, and one related-bills job for
    # the bill (K-54): the live fetches all run before it, so its dedupe key holds it to one.
    # The session law (1128-S2.SL) adds one parse_enactment job (K-68).
    # One policy direction for the bill (K-856).
    assert counts == {"done": 3 * len(versions) + 1 + 1 + 1}
    assert len(fetcher.requests) == len(versions)

    # Rule 3: each PDF is stored raw, with its hash, under the bill-text source.
    manifest = json.loads((TEXT_FIXTURES / "manifest.json").read_text())
    raw = {
        bytes(sha).hex(): key
        for sha, key in _rows(
            conn, "select sha256, object_key from ingest.raw_objects where source = 'bill-text'"
        )
    }
    for name in [f"{v}.pdf" for v in THREE]:
        sha = manifest[name]["sha256"]
        assert sha in raw
        assert hashlib.sha256(store.get(raw[sha])).hexdigest() == sha

    # The line table matches the printed PDF for the sampled lines.
    for version, page, line, expected in SAMPLES:
        [(start, end, key)] = _rows(
            conn,
            "select l.char_start, l.char_end, v.text_object_key from core.bill_version_lines l"
            " join core.bill_versions v on v.id = l.version_id"
            " where l.version_id = %s and l.page = %s and l.line = %s",
            (versions[version], page, line),
        )
        assert store.get(key).decode()[start:end] == expected, (version, page, line)
    pages = dict(
        _rows(
            conn,
            "select source_version_key, page_count from core.bill_versions"
            " where id = any(%s::uuid[])",
            ([versions[v] for v in THREE],),
        )
    )
    assert pages == {"1128": 12, "1128-S": 13, "1128-S2": 6}

    # K-17: each version's sections, the base text of amendment drafts, are slices of its text.
    for version in THREE:
        sections = _rows(
            conn,
            "select s.ordinal, s.heading, s.body, s.char_start, s.char_end, v.text_object_key"
            " from core.bill_version_sections s join core.bill_versions v on v.id = s.version_id"
            " where s.version_id = %s order by s.ordinal",
            (versions[version],),
        )
        text = store.get(sections[0][5]).decode()
        assert [s[1] for s in sections][:2] == ["Title", "NEW SECTION. Sec. 1."]
        assert all(text[a:b] == body for _o, _h, body, a, b, _k in sections)
    section_ids = _rows(conn, "select id from core.bill_version_sections order by id")

    # Each version has a stored diff against its neighbours, earlier to later, and no other pair
    # (decision 0050).
    n = len(versions)
    diffs = {
        (str(f), str(t)): (added, removed, hunks)
        for f, t, added, removed, hunks, dv in _rows(
            conn,
            "select from_version_id, to_version_id, words_added, words_removed, hunks,"
            " diff_version from core.bill_version_diffs",
        )
        if dv == DIFF_VERSION
    }
    assert len(diffs) == n - 1
    first, second = (
        (versions["1128"], versions["1128-S"]),
        (versions["1128-S"], versions["1128-S2"]),
    )
    assert first in diffs and second in diffs
    assert (versions["1128"], versions["1128-S2"]) not in diffs

    # Original to Substitute: the board vote moved from five to six members, at page 4 line 17
    # of the original and page 4 line 24 of the substitute.
    added, removed, hunks = diffs[first]
    hunks = hunks if isinstance(hunks, list) else json.loads(hunks)
    vote = [h for h in hunks if ["-", "five"] in h["segments"] and ["+", "six"] in h["segments"]]
    assert len(vote) == 1
    assert vote[0]["old_at"] == [4, 17] and vote[0]["new_at"] == [4, 24]
    assert added > 0 and removed > 0

    # Substitute to Second Substitute: the second substitute is half as long, so far more text
    # is removed than added, and its title now ends "and creating a new section".
    added, removed, hunks = diffs[second]
    hunks = hunks if isinstance(hunks, list) else json.loads(hunks)
    assert removed > 5 * added
    title = hunks[0]
    assert title["old_at"] == [1, 2] and title["new_at"] == [1, 2]
    assert ["+", "; and creating a new section"] in title["segments"]

    # Summaries: a cited plain summary per version in English and Spanish (K-72), and a "what
    # changed" note for each step.
    summaries = _rows(
        conn,
        "select version_id, compare_to_version_id, style, prompt_version, model, language"
        " from core.summaries",
    )
    assert sorted((str(v), s, lang) for v, c, s, p, m, lang in summaries if s == "plain") == sorted(
        (v, "plain", lang) for v in versions.values() for lang in ("en", "es")
    )
    changed = {(str(c), str(v)) for v, c, s, p, m, _ in summaries if s == "what_changed"}
    assert first in changed and second in changed
    assert len(changed) == n - 1
    assert {p for v, c, s, p, m, _ in summaries if s == "what_changed"} == {PROMPT_VERSION}
    assert {p for v, c, s, p, m, _ in summaries if s == "plain"} == {CITED_PROMPT_VERSION}
    assert {m for v, c, s, p, m, _ in summaries} == {"fake-model"}
    assert len(model.prompts) == len(changed)
    assert len(model.cited_prompts) == 2 * len(versions)

    # Running again fetches nothing and asks the model nothing: summaries are cached.
    for v in versions.values():
        _rows(
            conn,
            "insert into ingest.jobs (kind, payload) values ('fetch_text', %s::jsonb),"
            " ('summarize', %s::jsonb) returning id",
            (json.dumps({"version_id": v}), json.dumps({"version_id": v})),
        )
    before = (len(model.prompts), len(model.cited_prompts))
    run(conn, store, fetcher, model)
    assert len(fetcher.requests) == len(versions)
    assert (len(model.prompts), len(model.cited_prompts)) == before
    assert _rows(conn, "select count(*) from core.bill_version_diffs")[0][0] == len(diffs)

    # A reader asks for Original to Second Substitute: the bill page queues a diff_versions job,
    # the worker stores that diff, and a second request finds it stored.
    skip = {"from": versions["1128"], "to": versions["1128-S2"]}
    for _ in range(2):
        _rows(
            conn,
            "insert into ingest.jobs (kind, payload) values ('diff_versions', %s::jsonb)"
            " returning id",
            (json.dumps(skip),),
        )
        run(conn, store, fetcher, model)
    asked = _rows(
        conn,
        "select words_added, words_removed from core.bill_version_diffs"
        " where from_version_id = %s and to_version_id = %s",
        (skip["from"], skip["to"]),
    )
    assert len(asked) == 1 and asked[0][1] > asked[0][0]
    assert len(fetcher.requests) == len(versions)  # from stored text, nothing fetched
    _rows(
        conn,
        "delete from core.bill_version_diffs where from_version_id = %s and to_version_id = %s"
        " returning 1",
        (skip["from"], skip["to"]),
    )
    # Section ids stay put, because drafts key their edited text by them.
    assert _rows(conn, "select id from core.bill_version_sections order by id") == section_ids

    # A version whose text came before K-17 gets its sections from the stored text, unfetched.
    _rows(
        conn,
        "delete from core.bill_version_sections where version_id = %s returning 1",
        (versions["1128-S2"],),
    )
    _rows(
        conn,
        "insert into ingest.jobs (kind, payload) values ('fetch_text', %s::jsonb) returning id",
        (json.dumps({"version_id": versions["1128-S2"]}),),
    )
    run(conn, store, fetcher, model)
    assert len(fetcher.requests) == len(versions)
    assert _rows(
        conn,
        "select count(*) from core.bill_version_sections where version_id = %s",
        (versions["1128-S2"],),
    ) == [(8,)]


def test_failed_fetch_backs_off_and_bad_payload_is_dead(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    versions = _versions(conn)

    class Partial(FixtureFetcher):
        """The original's PDF is missing (404); the substitute's URL answers with HTML."""

        def get(self, url: str) -> Any:
            resp = super().get(url)
            if url.endswith("1128.pdf"):
                return resp.__class__(url, 404, "text/html", b"gone")
            if url.endswith("1128-S.pdf"):
                return resp.__class__(url, 200, "text/html", b"<html>moved</html>")
            return resp

    counts = run(conn, store, Partial(), None)  # no model: summarize jobs wait
    # The related-bills job (K-54) needs no model, so it runs once for the bill.
    # And one parse_enactment job for the session law (K-68).
    assert counts == {"done": len(versions) - 2 + 1 + 1, "pending": 1, "dead": 1}
    jobs = {
        p["version_id"] if isinstance(p, dict) else json.loads(p)["version_id"]: (s, a, later)
        for p, s, a, later in _rows(
            conn,
            "select payload, status, attempts, run_after > now() from ingest.jobs"
            " where kind = 'fetch_text'",
        )
    }
    assert jobs[versions["1128"]] == ("pending", 1, True)
    assert jobs[versions["1128-S"]][0] == "dead"
    # The HTML answer and the 404 were both stored raw before they were rejected (rule 3).
    assert sorted(
        _rows(
            conn,
            "select http_status, bytes from ingest.raw_objects where source = 'bill-text'"
            " and media_type = 'text/html'",
        )
    ) == [(200, len(b"<html>moved</html>")), (404, len(b"gone"))]
    # A run with a retry waiting or a dead job is partial, not succeeded.
    assert _rows(
        conn, "select status from ingest.runs where adapter = 'bill-text' order by id desc limit 1"
    ) == [("partial",)]
    pending = _rows(conn, "select count(*) from ingest.jobs where kind = 'summarize'")
    assert pending == [(len(versions) - 2,)]


def test_a_url_changed_during_the_fetch_fails_the_attempt(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    """Decision 0057: the committer gives a version a new document while a text job fetches the
    old one. The new job is deduplicated against the running one, so the old job must not store
    the old text: it fails this attempt, and its retry reads the new URL."""
    import pytest
    from kestrel_ingest.text.fetch import fetch_text
    from wa_wslws.conftest import connect

    _load_bill(conn, store)
    vid = _versions(conn)["1128"]
    other = connect(scratch_db)

    class Swapping(FixtureFetcher):
        def get(self, url: str) -> Any:
            cur = other.cursor()
            cur.execute(
                "update core.bill_versions set url = 'https://example.test/new.pdf',"
                " text_sha256 = null where id = %s",
                (vid,),
            )
            other.commit()
            return super().get(url)

    run_id = start_run(conn, "bill-text", WA, "live")
    try:
        with pytest.raises(RuntimeError, match="URL changed"):
            fetch_text(conn, store, Swapping(), run_id, vid)
    finally:
        other.close()
    assert _rows(conn, "select text_sha256 from core.bill_versions where id = %s", (vid,)) == [
        (None,)
    ]


def test_a_fetch_only_worker_leaves_the_model_jobs(conn: Any, store: LocalRawStore) -> None:
    # Decision 0075: the extra cron workers run only fetches and diffs; the summaries, detailed
    # summaries, and related bills wait for the main worker, which counts their daily limits.
    _load_bill(conn, store)
    versions = _versions(conn)
    fetcher, model = FixtureFetcher(), FakeModel()
    counts = run(conn, store, fetcher, model, fetch_only=True)
    assert counts == {"done": len(versions)}
    assert model.prompts == []
    waiting = _rows(
        conn,
        "select kind, count(*) from ingest.jobs where status = 'pending' group by kind",
    )
    assert {k for k, _ in waiting} >= {"summarize", "related_bills"}
    counts = run(conn, store, fetcher, model)
    assert counts.get("done", 0) > 0 and "pending" not in counts
    assert len(fetcher.requests) == len(versions)


def test_a_worker_with_a_limit_stops_after_that_many_jobs(conn: Any, store: LocalRawStore) -> None:
    # Decision 0079: the archbox workers run in short batches so a stop takes effect soon.
    _load_bill(conn, store)
    fetcher = FixtureFetcher()
    assert run(conn, store, fetcher, None, fetch_only=True, limit=1) == {"done": 1}
    assert len(fetcher.requests) == 1
