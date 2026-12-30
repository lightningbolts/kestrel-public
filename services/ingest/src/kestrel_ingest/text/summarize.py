"""The summarize job: a plain summary of a version, and a note on what changed (spec section 9,
"Text summaries").

The plain summary is cited (K-72, spec section 18 B11, decision 0251): the model sees the text one
numbered line per row and answers each sentence with the lines it comes from; the checker in
`kestrel_ingest.text.cite` drops a sentence it cannot tie to those lines before anything is stored.
The kept sentences are then put into Spanish, each keeping its English sentence's citation. Both
are rows of `core.summaries` (language 'en' and 'es', cited) with their sentences in
`core.summary_sentences`. The "what changed" note describes a diff, not one version's lines, so it
stays uncited.

Summaries come from a language model and are cached in `core.summaries`, one row per version,
style, compared version, and prompt version. A cached row is never asked for again, so a model
outage only delays new summaries. Changing a prompt means a new PROMPT_VERSION, which makes new
rows next to the old ones.

The model runs only here, in a worker job, never in a web request. The provider is Gemini
(spec section 14), called over plain HTTPS with the key from SUMMARY_MODEL_API_KEY. Tests use a
fake model and never call the provider.
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any, Protocol

from kestrel_ingest.text import cite
from kestrel_ingest.text.diff import diff, hunks

# The "what changed" note's prompt.
PROMPT_VERSION = "k12-v1"
# The cited plain summary's prompts, English and Spanish (K-72). The checker's rules are part of
# what this names, so a change to either means a new value.
CITED_PROMPT_VERSION = "k72-v1"
# About 8,000 tokens of bill text (spec section 14's cost estimate).
MAX_INPUT_CHARS = 32_000

CITED_PROMPT = """You summarize Washington State bills for lobbyists and the public.
Write 3 to 5 plain sentences on what this version of the bill does: who it affects, what it
requires or allows, and when it takes effect if the text says. Use only the text below. Do not
guess at intent, politics, or odds of passage.

The text is given one line per row, each starting with its number in brackets. For each sentence,
give first_line and last_line: the numbers of the lines that say what the sentence says, at most
{span} lines apart. Use the text's own words and numbers. A sentence whose lines do not say what it
says is thrown away.

Bill: {identifier}, version: {label}

{text}"""

SPANISH_PROMPT = """Translate each sentence below from English into plain Spanish for readers in
Washington State. Answer one Spanish sentence for each English sentence, in the same order. Keep
every number, date, amount, and RCW cite exactly as written. Add nothing and leave nothing out.

{sentences}"""

CITED_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "sentences": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "first_line": {"type": "integer"},
                    "last_line": {"type": "integer"},
                },
                "required": ["text", "first_line", "last_line"],
            },
        }
    },
    "required": ["sentences"],
}

SPANISH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"sentences": {"type": "array", "items": {"type": "string"}}},
    "required": ["sentences"],
}

CHANGED_PROMPT = """You explain amendments to Washington State bills for lobbyists.
Below are the changes from the "{old_label}" version to the "{new_label}" version of {identifier}.
Removed text is marked [-like this-] and inserted text {{+like this+}}. Write 2 to 5 plain
sentences on what changed in substance. Skip changes that only renumber or reword. Use only the
text below. No headings, no lists, no preamble.

{changes}"""


class SummaryModel(Protocol):
    name: str

    def generate(self, prompt: str) -> str: ...

    def generate_json(self, prompt: str, schema: dict[str, Any]) -> Any: ...


class GeminiModel:
    """Gemini's generateContent endpoint over plain HTTPS (standard library only)."""

    endpoint = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, api_key: str, name: str) -> None:
        self.api_key = api_key
        self.name = name

    @classmethod
    def from_env(cls) -> GeminiModel | None:
        key = os.environ.get("SUMMARY_MODEL_API_KEY", "").strip()
        if not key:
            return None
        return cls(key, os.environ.get("SUMMARY_MODEL", "").strip() or "gemini-3.5-flash-lite")

    def generate(self, prompt: str) -> str:
        return self._call(prompt, {"temperature": 0.2, "maxOutputTokens": 600})

    def generate_json(self, prompt: str, schema: dict[str, Any]) -> Any:
        """The model's answer as JSON, constrained to `schema` (Gemini's structured output)."""
        config = {
            "temperature": 0.2,
            "maxOutputTokens": 2000,
            "responseMimeType": "application/json",
            "responseSchema": schema,
        }
        return json.loads(self._call(prompt, config))

    def _call(self, prompt: str, config: dict[str, Any]) -> str:
        body = json.dumps(
            {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": config,
            }
        ).encode()
        req = urllib.request.Request(
            self.endpoint.format(model=self.name),
            data=body,
            method="POST",
            headers={"content-type": "application/json", "x-goog-api-key": self.api_key},
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read())
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts).strip()
        if not text:
            raise RuntimeError("the model returned no text")
        return text


def changes_text(old: str, new: str, limit: int = MAX_INPUT_CHARS) -> str:
    """The changed passages with a little context, in [-removed-] {+inserted+} marks."""

    out: list[str] = []
    for h in hunks(diff(old, new)):
        piece = "".join(
            t if op == "=" else f"[-{t}-]" if op == "-" else f"{{+{t}+}}" for op, t in h["segments"]
        )
        out.append("... " + piece.strip() + " ...")
    return "\n\n".join(out)[:limit]


def _cached(
    cur: Any,
    version_id: str,
    compare_to: str | None,
    style: str,
    language: str = "en",
    prompt_version: str = PROMPT_VERSION,
) -> bool:
    cur.execute(
        "select 1 from core.summaries where version_id = %s"
        " and compare_to_version_id is not distinct from %s and style = %s"
        " and language = %s and prompt_version = %s",
        (version_id, compare_to, style, language, prompt_version),
    )
    return cur.fetchone() is not None


def _save(
    cur: Any, version_id: str, compare_to: str | None, style: str, model: str, body: str
) -> None:
    cur.execute(
        "insert into core.summaries (version_id, compare_to_version_id, style, prompt_version,"
        " model, body) values (%s, %s, %s, %s, %s, %s) on conflict do nothing",
        (version_id, compare_to, style, PROMPT_VERSION, model, body),
    )


def _save_cited(
    cur: Any, version_id: str, language: str, model: str, sentences: list[cite.Cited]
) -> None:
    """One cited summary and its kept sentences. With none kept the row is still stored, with an
    empty body, so the model is not asked again and the page says the summary is not available."""
    cur.execute(
        "insert into core.summaries (version_id, compare_to_version_id, style, language, cited,"
        " prompt_version, model, body) values (%s, null, 'plain', %s, true, %s, %s, %s)"
        " on conflict do nothing returning id",
        (version_id, language, CITED_PROMPT_VERSION, model, " ".join(s.body for s in sentences)),
    )
    row = cur.fetchone()
    if row is None:
        return
    for i, s in enumerate(sentences, start=1):
        cur.execute(
            "insert into core.summary_sentences (summary_id, ordinal, body, first_line, last_line,"
            " page_start, line_start, page_end, line_end, char_start, char_end)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                row[0],
                i,
                s.body,
                s.first_line,
                s.last_line,
                s.page_start,
                s.line_start,
                s.page_end,
                s.line_end,
                s.char_start,
                s.char_end,
            ),
        )


def _line_map(cur: Any, version_id: str) -> Any:
    cur.execute(
        "select pages, lines, char_starts, char_ends from core.bill_version_line_maps"
        " where version_id = %s",
        (version_id,),
    )
    return cur.fetchone()


def cited_summary(
    cur: Any, model: SummaryModel, version_id: str, identifier: str, label: str, text: str
) -> int:
    """Write the cited English summary of one version and its Spanish version, whichever are
    missing. Returns how many the model wrote."""
    lines = cite.text_lines(text, _line_map(cur, version_id))
    written = 0
    english: list[cite.Cited] | None = None
    if not _cached(cur, version_id, None, "plain", "en", CITED_PROMPT_VERSION):
        prompt = CITED_PROMPT.format(
            span=cite.MAX_SPAN_LINES,
            identifier=identifier,
            label=label,
            text=cite.numbered(text, lines, MAX_INPUT_CHARS),
        )
        english = cite.check_summary(model.generate_json(prompt, CITED_SCHEMA), text, lines)
        _save_cited(cur, version_id, "en", model.name, english)
        written += 1
    if not _cached(cur, version_id, None, "plain", "es", CITED_PROMPT_VERSION):
        if english is None:
            english = _stored_sentences(cur, version_id)
        spanish: list[cite.Cited] = []
        if english:
            prompt = SPANISH_PROMPT.format(
                sentences="\n".join(f"{i}. {s.body}" for i, s in enumerate(english, start=1))
            )
            spanish = cite.check_translation(english, model.generate_json(prompt, SPANISH_SCHEMA))
            written += 1
        _save_cited(cur, version_id, "es", model.name, spanish)
    return written


def _stored_sentences(cur: Any, version_id: str) -> list[cite.Cited]:
    cur.execute(
        "select t.body, t.first_line, t.last_line, t.page_start, t.line_start, t.page_end,"
        " t.line_end, t.char_start, t.char_end from core.summary_sentences t"
        " join core.summaries s on s.id = t.summary_id"
        " where s.version_id = %s and s.compare_to_version_id is null and s.style = 'plain'"
        " and s.language = 'en' and s.prompt_version = %s order by t.ordinal",
        (version_id, CITED_PROMPT_VERSION),
    )
    return [cite.Cited(*r) for r in cur.fetchall()]


class _Reader(Protocol):
    def get(self, key: str) -> bytes: ...


def summarize(conn: Any, store: _Reader, model: SummaryModel, version_id: str) -> int:
    """Write the missing summaries for one version: its plain summary, what changed from the
    version before it, and what changed in the version after it (when that one already has
    text). Returns how many the model wrote."""
    cur = conn.cursor()
    cur.execute(
        "select v.bill_id, v.version_label, v.text_object_key, v.ordinal, b.identifier"
        " from core.bill_versions v join core.bills b on b.id = v.bill_id where v.id = %s",
        (version_id,),
    )
    row = cur.fetchone()
    if row is None or row[2] is None:
        conn.commit()
        raise RuntimeError(f"version {version_id} has no text yet")
    bill_id, label, key, ordinal, identifier = row
    cur.execute(
        "select id, version_label, text_object_key, ordinal, text_from_ocr from core.bill_versions"
        " where bill_id = %s and text_object_key is not null and removed_at is null"
        " order by ordinal",
        (bill_id,),
    )
    rows = cur.fetchall()
    versions = [(str(r[0]), r[1], r[2], r[3]) for r in rows]
    # Versions read by OCR: no "what changed" is written from their misreads (decision 0103).
    from_ocr = {str(r[0]) for r in rows if r[4]}
    conn.commit()
    ids = [v[0] for v in versions]
    pos = ids.index(version_id) if version_id in ids else -1
    texts: dict[str, str] = {}

    def text_of(vid: str, k: str) -> str:
        if vid not in texts:
            texts[vid] = store.get(k).decode("utf-8")
        return texts[vid]

    written = cited_summary(cur, model, version_id, identifier, label, text_of(version_id, key))
    conn.commit()

    pairs = []
    if pos > 0:
        pairs.append((versions[pos - 1], versions[pos]))
    if 0 <= pos < len(versions) - 1:
        pairs.append((versions[pos], versions[pos + 1]))
    for (old_id, old_label, old_key, _), (new_id, new_label, new_key, _) in pairs:
        if old_id in from_ocr or new_id in from_ocr:
            continue
        if _cached(cur, new_id, old_id, "what_changed"):
            continue
        prompt = CHANGED_PROMPT.format(
            identifier=identifier,
            old_label=old_label,
            new_label=new_label,
            changes=changes_text(text_of(old_id, old_key), text_of(new_id, new_key)),
        )
        _save(cur, new_id, old_id, "what_changed", model.name, model.generate(prompt))
        conn.commit()
        written += 1
    conn.commit()
    return written
