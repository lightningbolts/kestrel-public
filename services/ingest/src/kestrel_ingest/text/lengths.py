"""Summary lengths of one bill version (K-61, decision 0072): one sentence, 100 words, and a
legal detail.

The summarize_detail job (kestrel_ingest.text.detail) writes these from the same model call as the
detailed summary when both are missing, so the bill text is sent to the model once. When only the
lengths are missing (versions summarized before K-61), the job asks for them alone with
LENGTHS_PROMPT. Each row is cached in `core.summary_lengths` by version and prompt version, so a
rerun asks the model nothing. Tests use a fake model.
"""

from __future__ import annotations

import json
from typing import Any

LENGTHS_PROMPT_VERSION = "k61-v1"
ONE_SENTENCE_CHARS = 280
HUNDRED_WORDS_MAX = 130  # the model is asked for about 100; a little over is kept, more is cut
MAX_LEGAL_ITEMS = 30
MAX_LEGAL_CHARS = 400

_STR = {"type": "STRING"}


def _items(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "ARRAY",
        "items": {"type": "OBJECT", "properties": props, "required": required},
    }


LEGAL_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "sections": _items({"section": _STR, "effect": _STR}, ["section", "effect"]),
        "statutes": _items({"cite": _STR, "action": _STR}, ["cite", "action"]),
        "definitions": _items({"term": _STR, "meaning": _STR}, ["term", "meaning"]),
        "effective_dates": {"type": "ARRAY", "items": _STR},
        "penalties": {"type": "ARRAY", "items": _STR},
    },
    "required": ["sections", "statutes", "definitions", "effective_dates", "penalties"],
}

# The response schema's extra properties, added to the detailed summary's schema or used alone.
PROPERTIES: dict[str, Any] = {
    "one_sentence": _STR,
    "hundred_words": _STR,
    "legal": LEGAL_SCHEMA,
}
REQUIRED = ["one_sentence", "hundred_words", "legal"]
SCHEMA: dict[str, Any] = {"type": "OBJECT", "properties": PROPERTIES, "required": REQUIRED}

# The instructions for the three lengths, shared by the combined prompt and LENGTHS_PROMPT.
INSTRUCTIONS = """- one_sentence: one plain sentence, under 250 characters, on what this version
  does, for sharing and for a list of bills. No bill number, no preamble.
- hundred_words: about 100 words of plain prose on what this version does, who it affects, and
  when it takes effect, for a client report or an email. No headings, no lists.
- legal: for a lobbyist reading closely:
  - sections: each section of the bill in order, with its heading (for example "Sec. 3") and
    what it does in law, one sentence each.
  - statutes: each statute the text amends, adds, repeals, or creates, with its citation exactly
    as the text gives it (for example "RCW 49.46.020" or "42 U.S.C. 1983") and the action
    (amends, adds a section to, repeals, creates a new chapter in, recodifies).
  - definitions: each term the bill defines, with its meaning in brief.
  - effective_dates: every effective date, expiration, or sunset, with what it applies to.
  - penalties: every penalty, fine, crime, or civil remedy the bill creates or changes."""

LENGTHS_PROMPT = """You summarize state and federal bills for lobbyists, advocates, and campaigns.
Read this version of {identifier} ({jurisdiction}, version: {label}) and answer in JSON:
{instructions}
Use only the text below. Leave a list empty when the text has nothing for it. Do not guess at
intent, politics, or odds of passage.{cut}

{text}"""


def _clip(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _clip_words(text: str, limit: int) -> str:
    """Cut at a word boundary so the result, with its ellipsis, is at most `limit` characters."""
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:") + "…"


def one_sentence(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return _clip_words(text, ONE_SENTENCE_CHARS) if text else None


def hundred_words(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    words = value.split()
    if not words:
        return None
    if len(words) <= HUNDRED_WORDS_MAX:
        return " ".join(words)
    return " ".join(words[:HUNDRED_WORDS_MAX]).rstrip(" ,;:") + "…"


def _pairs(value: Any, a: str, b: str) -> list[dict[str, str]]:
    out = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        left, right = _clip(item.get(a), 160), _clip(item.get(b), MAX_LEGAL_CHARS)
        if left and right:
            out.append({a: left, b: right})
    return out[:MAX_LEGAL_ITEMS]


def _strings(value: Any) -> list[str]:
    items = value if isinstance(value, list) else []
    return [c for c in (_clip(i, MAX_LEGAL_CHARS) for i in items) if c][:MAX_LEGAL_ITEMS]


def legal(value: Any) -> dict[str, Any] | None:
    """The legal detail with only its known parts, capped; None when every part is empty."""
    if not isinstance(value, dict):
        return None
    out = {
        "sections": _pairs(value.get("sections"), "section", "effect"),
        "statutes": _pairs(value.get("statutes"), "cite", "action"),
        "definitions": _pairs(value.get("definitions"), "term", "meaning"),
        "effective_dates": _strings(value.get("effective_dates")),
        "penalties": _strings(value.get("penalties")),
    }
    return out if any(out.values()) else None


def clean(answer: Any) -> dict[str, Any]:
    """The three lengths from the model's answer, each None when missing or empty. Raises
    ValueError when the answer is not an object or has none of them, so the attempt retries."""
    if isinstance(answer, str):
        answer = json.loads(answer)
    if not isinstance(answer, dict):
        raise ValueError("the model's answer is not a JSON object")
    out = {
        "one_sentence": one_sentence(answer.get("one_sentence")),
        "hundred_words": hundred_words(answer.get("hundred_words")),
        "legal": legal(answer.get("legal")),
    }
    if not any(v is not None for v in out.values()):
        raise ValueError("the model's answer has no summary lengths")
    return out


def cached(cur: Any, version_id: str) -> bool:
    cur.execute(
        "select 1 from core.summary_lengths where version_id = %s and prompt_version = %s",
        (version_id, LENGTHS_PROMPT_VERSION),
    )
    return cur.fetchone() is not None


def save(
    cur: Any,
    version_id: str,
    model: str,
    lengths: dict[str, Any],
    input_chars: int,
    text_chars: int,
) -> None:
    cur.execute(
        "insert into core.summary_lengths (version_id, prompt_version, model, one_sentence,"
        " hundred_words, legal, input_chars, text_chars)"
        " values (%s, %s, %s, %s, %s, %s::jsonb, %s, %s) on conflict do nothing",
        (
            version_id,
            LENGTHS_PROMPT_VERSION,
            model,
            lengths["one_sentence"],
            lengths["hundred_words"],
            json.dumps(lengths["legal"]) if lengths["legal"] is not None else None,
            input_chars,
            text_chars,
        ),
    )
