"""Cited summaries end to end on HB 1128 (2025-26) (K-72 Done when, spec section 18 B11,
decision 0251).

The text worker summarizes each recorded version with a fake model that answers two sentences
from the text and one made-up sentence. The test checks that every stored sentence has a line
range that opens the text at those lines, that the made-up sentence is dropped, that the Spanish
summary keeps the English citations, and that the cache key includes the language.
"""

from __future__ import annotations

from typing import Any

import pg8000
import pytest
from kestrel_ingest.text import cite
from kestrel_ingest.text.summarize import CITED_PROMPT_VERSION
from kestrel_ingest.text.worker import run

from .conftest import UNTIED, FakeModel, FixtureFetcher
from .test_text_jobs import _load_bill, _rows, _versions


def _sentences(conn: Any, language: str) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select s.version_id::text, t.ordinal, t.body, t.first_line, t.last_line, t.page_start,"
        " t.line_start, t.page_end, t.line_end, t.char_start, t.char_end, v.text_object_key"
        " from core.summary_sentences t join core.summaries s on s.id = t.summary_id"
        " join core.bill_versions v on v.id = s.version_id"
        " where s.language = %s and s.cited order by 1, 2",
        (language,),
    )


def test_every_stored_sentence_opens_the_text_at_its_lines(conn: Any, store: Any) -> None:
    _load_bill(conn, store)
    versions = _versions(conn)
    model = FakeModel()
    run(conn, store, FixtureFetcher(), model)

    english = _sentences(conn, "en")
    # Two tied sentences per version; the made-up one is dropped everywhere.
    assert len(english) == 2 * len(versions)
    assert all(r[2] != UNTIED for r in english)
    bodies = _rows(conn, "select body from core.summaries where style = 'plain'")
    assert all("9,999,999" not in b for (b,) in bodies)

    for vid, _o, body, first, last, p0, l0, p1, l1, c0, c1, key in english:
        text = store.get(key).decode("utf-8")
        printed = _rows(
            conn,
            "select page, line, char_start, char_end from core.bill_version_lines"
            " where version_id = %s order by char_start",
            (vid,),
        )
        # The cited lines are printed lines of this version: page and line open the text there,
        # and the character range is exactly those lines.
        assert printed, "HB 1128's PDFs all have a printed line map"
        a, b = printed[first - 1], printed[last - 1]
        assert (p0, l0, p1, l1) == (a[0], a[1], b[0], b[1])
        assert (c0, c1) == (a[2], b[3])
        assert " ".join(body.split()) in " ".join(text[c0:c1].split())
        # The checker would keep it again from the stored text.
        lines = [cite.Line(p, n, s, e) for p, n, s, e in printed]
        assert cite.tie(body, first, last, text, lines) is not None

    # Spanish: the same sentences, in Spanish, with the same citations.
    spanish = _sentences(conn, "es")
    assert [r[:2] + r[3:11] for r in spanish] == [r[:2] + r[3:11] for r in english]
    assert all(es[2] == f"En español: {en[2]}" for es, en in zip(spanish, english, strict=True))


def test_the_cache_key_includes_the_language(conn: Any, store: Any) -> None:
    _load_bill(conn, store)
    model = FakeModel()
    run(conn, store, FixtureFetcher(), model)
    [(vid, model_name)] = _rows(
        conn,
        "select version_id::text, model from core.summaries where style = 'plain'"
        " and language = 'en' limit 1",
    )
    # A second English row for the same version, style, and prompt version is refused; the
    # Spanish one already sits beside it under the same key but for the language.
    cur = conn.cursor()
    with pytest.raises(pg8000.dbapi.DatabaseError, match="summaries_cache_key"):
        cur.execute(
            "insert into core.summaries (version_id, style, language, cited, prompt_version,"
            " model, body) values (%s, 'plain', 'en', true, %s, %s, 'x')",
            (vid, CITED_PROMPT_VERSION, model_name),
        )
    conn.rollback()
    assert _rows(
        conn,
        "select array_agg(language order by language) from core.summaries"
        " where version_id = %s and style = 'plain' and prompt_version = %s",
        (vid, CITED_PROMPT_VERSION),
    ) == [(["en", "es"],)]
    # A Spanish summary is always cited.
    with pytest.raises(pg8000.dbapi.DatabaseError, match="summaries_spanish_cited"):
        cur.execute(
            "insert into core.summaries (version_id, style, language, cited, prompt_version,"
            " model, body) values (%s, 'plain', 'es', false, 'other', %s, 'x')",
            (vid, model_name),
        )
    conn.rollback()


def test_a_summary_with_every_sentence_dropped_is_cached_empty(conn: Any, store: Any) -> None:
    class Liar(FakeModel):
        def generate_json(self, prompt: str, schema: dict[str, Any]) -> Any:
            if "sentences" in schema.get("properties", {}):
                self.cited_prompts.append(prompt)
                return {"sentences": [{"text": UNTIED, "first_line": 1, "last_line": 1}]}
            return super().generate_json(prompt, schema)

    _load_bill(conn, store)
    versions = _versions(conn)
    model = Liar()
    run(conn, store, FixtureFetcher(), model)
    rows = _rows(
        conn,
        "select language, body, (select count(*) from core.summary_sentences t"
        " where t.summary_id = s.id) from core.summaries s where style = 'plain'",
    )
    assert sorted(rows) == sorted([("en", "", 0), ("es", "", 0)] * len(versions))
    # No Spanish prompt is sent for an empty summary, and nothing is asked again.
    assert len(model.cited_prompts) == len(versions)
