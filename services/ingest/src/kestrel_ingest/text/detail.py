"""The summarize_detail job: a structured summary of one bill version (K-54, decision 0065).

The answer has fixed parts: an overview, what the version changes, who it affects, money, dates,
and the sections it changes. It comes from the same model setup as the plain summaries
(kestrel_ingest.text.summarize, decision 0010), asked for JSON against a schema, and is cached in
`core.detailed_summaries` by version and prompt version, so a rerun asks the model nothing.

The worker runs these jobs in a pass of their own under a daily limit and a per-run cap
(`allowance`), so a long backfill queue spends at most the day's budget. Tests use a fake model.

The same job writes the summary lengths of K-61 (kestrel_ingest.text.lengths, decision 0072):
when both are missing, one model call answers both, so the text is sent once.
"""

from __future__ import annotations

import json
import os
from typing import Any, Protocol

from kestrel_ingest.jobs import PermanentJobError
from kestrel_ingest.text import direction, lengths

DETAIL_PROMPT_VERSION = "k54-v1"
KIND = "summarize_detail"
# Live text jobs run at 5; detail jobs wait behind them and behind related bills (6).
PRIORITY = 7
# About 12,000 tokens of bill text.
MAX_INPUT_CHARS = 48_000
MAX_ITEMS = 12
MAX_ITEM_CHARS = 600
MAX_OVERVIEW_CHARS = 1_200
DAILY_LIMIT = 400
RUN_LIMIT = 25

LISTS = ("changes", "affected", "money", "dates")

_STR = {"type": "STRING"}
SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "overview": _STR,
        "changes": {"type": "ARRAY", "items": _STR},
        "affected": {"type": "ARRAY", "items": _STR},
        "money": {"type": "ARRAY", "items": _STR},
        "dates": {"type": "ARRAY", "items": _STR},
        "sections": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {"section": _STR, "cite": _STR, "change": _STR},
                "required": ["section", "change"],
            },
        },
    },
    "required": ["overview", "changes", "affected", "money", "dates", "sections"],
}

PROMPT = """You write detailed summaries of state and federal bills for lobbyists.
Read this version of {identifier} ({jurisdiction}, version: {label}) and answer in JSON:
- overview: 2 to 4 plain sentences on what this version does.
- changes: each change it makes to current law or practice, one short sentence each.
- affected: who it affects (agencies, businesses, people, local governments), one item each.
- money: every dollar amount, fee, tax, appropriation, fine, or penalty, with what it is for.
- dates: every effective date, deadline, expiration, or reporting date, with what happens then.
- sections: each section that changes something, with its heading (for example "Sec. 3"), the
  statute it amends when the text names one (for example "RCW 49.46.020"), and what it does.{more}
Use only the text below. Leave a list empty when the text has nothing for it. Do not guess at
intent, politics, or odds of passage.{cut}

{text}"""

CUT_NOTE = "\nThe text below is only the first part of the version; summarize what it covers."

# The detailed summary and the summary lengths in one answer (decision 0072). The detail part of
# the prompt is unchanged, so its rows keep DETAIL_PROMPT_VERSION.
COMBINED_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {**SCHEMA["properties"], **lengths.PROPERTIES},
    "required": [*SCHEMA["required"], *lengths.REQUIRED],
}


class DetailModel(Protocol):
    name: str

    def generate_json(self, prompt: str, schema: dict[str, Any]) -> Any: ...


class _Reader(Protocol):
    def get(self, key: str) -> bytes: ...


def _clip(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def clean(answer: Any) -> dict[str, Any]:
    """Keep only the known parts of the model's answer, with lists and items capped. Raises
    ValueError when the answer is not an object or has no overview, so the attempt retries."""
    if isinstance(answer, str):
        answer = json.loads(answer)
    if not isinstance(answer, dict):
        raise ValueError("the model's answer is not a JSON object")
    overview = _clip(answer.get("overview"), MAX_OVERVIEW_CHARS)
    if not overview:
        raise ValueError("the model's answer has no overview")
    out: dict[str, Any] = {"overview": overview}

    def listed(key: str) -> list[Any]:
        value = answer.get(key)
        return value if isinstance(value, list) else []

    for key in LISTS:
        items = listed(key)
        kept = [c for c in (_clip(i, MAX_ITEM_CHARS) for i in items) if c]
        out[key] = kept[:MAX_ITEMS]
    sections = []
    for s in listed("sections"):
        if not isinstance(s, dict):
            continue
        heading = _clip(s.get("section"), 120)
        change = _clip(s.get("change"), MAX_ITEM_CHARS)
        if not heading or not change:
            continue
        cite = _clip(s.get("cite"), 120)
        sections.append({"section": heading, "cite": cite or None, "change": change})
    out["sections"] = sections[:MAX_ITEMS]
    return out


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


def allowance(conn: Any, daily: int | None = None, per_run: int | None = None) -> int:
    """How many detail jobs this worker run may take: the per-run cap, or less when the versions
    the model wrote for in the last 24 hours (a detailed summary, summary lengths, or both from
    one call) are near the daily limit."""
    daily = _env_int("DETAIL_SUMMARY_DAILY_LIMIT", DAILY_LIMIT) if daily is None else daily
    per_run = _env_int("DETAIL_SUMMARY_RUN_LIMIT", RUN_LIMIT) if per_run is None else per_run
    cur = conn.cursor()
    cur.execute(
        "select count(distinct version_id) from ("
        " select version_id from core.detailed_summaries"
        " where created_at > now() - interval '1 day'"
        " union all"
        " select version_id from core.summary_lengths"
        " where created_at > now() - interval '1 day'"
        ") recent"
    )
    used = int(cur.fetchone()[0])
    conn.commit()
    return max(0, min(per_run, daily - used))


def queue_detail(cur: Any, version_id: str, priority: int = PRIORITY) -> int:
    """Queue one summarize_detail job for a version (deduplicated while it waits)."""
    return queue_details(cur, [version_id], priority)


def queue_details(cur: Any, version_ids: list[str], priority: int = PRIORITY) -> int:
    """`queue_detail` for many versions in one statement (decision 0313)."""
    if not version_ids:
        return 0
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " select %s, jsonb_build_object('version_id', v), %s || v, %s"
        " from unnest(%s::text[]) with ordinality x(v, i) order by i on conflict do nothing",
        (KIND, f"{KIND}:", priority, [str(v) for v in version_ids]),
    )
    return int(cur.rowcount)


def summarize_detail(conn: Any, store: _Reader, model: DetailModel, version_id: str) -> bool:
    """Write the detailed summary and the summary lengths of one version, whichever are not
    cached, in one model call. Returns whether the model was asked."""
    cur = conn.cursor()
    cur.execute(
        "select v.version_label, v.text_object_key, b.identifier, j.name"
        " from core.bill_versions v join core.bills b on b.id = v.bill_id"
        " join core.jurisdictions j on j.id = b.jurisdiction_id where v.id = %s",
        (version_id,),
    )
    row = cur.fetchone()
    if row is None:
        conn.commit()
        raise PermanentJobError(f"no core.bill_versions row {version_id}")
    label, key, identifier, jurisdiction = row
    if key is None:
        conn.commit()
        raise PermanentJobError(f"version {version_id} has no text")
    cur.execute(
        "select 1 from core.detailed_summaries where version_id = %s and prompt_version = %s",
        (version_id, DETAIL_PROMPT_VERSION),
    )
    need_detail = cur.fetchone() is None
    need_lengths = not lengths.cached(cur, version_id)
    conn.commit()
    if not need_detail and not need_lengths:
        return False
    text = store.get(key).decode("utf-8")
    shown = text[:MAX_INPUT_CHARS]
    fields = dict(
        identifier=identifier,
        jurisdiction=jurisdiction,
        label=label,
        cut=CUT_NOTE if len(shown) < len(text) else "",
        text=shown,
    )
    if need_detail:
        more = "\n" + lengths.INSTRUCTIONS if need_lengths else ""
        schema = COMBINED_SCHEMA if need_lengths else SCHEMA
        answer = model.generate_json(PROMPT.format(more=more, **fields), schema)
    else:
        answer = model.generate_json(
            lengths.LENGTHS_PROMPT.format(instructions=lengths.INSTRUCTIONS, **fields),
            lengths.SCHEMA,
        )
    # Check the whole answer before writing any of it, so a bad answer retries both parts.
    body = clean(answer) if need_detail else None
    kept = lengths.clean(answer) if need_lengths else None
    if body is not None:
        cur.execute(
            "insert into core.detailed_summaries"
            " (version_id, prompt_version, model, body, input_chars, text_chars)"
            " values (%s, %s, %s, %s::jsonb, %s, %s) on conflict do nothing",
            (
                version_id,
                DETAIL_PROMPT_VERSION,
                model.name,
                json.dumps(body),
                len(shown),
                len(text),
            ),
        )
        if cur.rowcount:
            direction.queue_newest(cur, version_id)
    if kept is not None:
        lengths.save(cur, version_id, model.name, kept, len(shown), len(text))
    conn.commit()
    return True
