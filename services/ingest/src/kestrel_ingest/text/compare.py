"""The compare_bills job: a short machine-written synthesis of how 2 to 6 bills differ (K-58,
decision 0069).

A signed-in reader asks for it on the public comparison page, which inserts one job into
`ingest.jobs` under a per-user daily limit (AGENTS.md rule 18). This job, in the text worker
(rule 24), reads each bill's stored summaries, never the full text: the newest detailed summary
(K-54) when there is one, else the newest plain summary (K-12). It asks the same model as the
summaries (decision 0010) for JSON against a schema and stores the answer in
`core.bill_comparisons`, keyed by the set of bills, the prompt version, and a hash of what the
model read, so a rerun with the same summaries asks the model nothing.

The worker runs these jobs in a pass of their own under a daily limit and a per-run cap, like the
detailed summaries. Tests use a fake model.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any

from kestrel_ingest.jobs import PermanentJobError
from kestrel_ingest.text.detail import DetailModel, _clip

COMPARE_PROMPT_VERSION = "k58-v1"
KIND = "compare_bills"
# A reader is waiting on it, so it runs before live text (5).
PRIORITY = 4
MIN_BILLS = 2
MAX_BILLS = 6
MAX_POINTS = 8
MAX_ITEMS = 8
MAX_ITEM_CHARS = 500
MAX_OVERVIEW_CHARS = 1_200
# The summaries of one bill the model reads, at most (about 1,500 tokens).
MAX_BILL_CHARS = 6_000
DAILY_LIMIT = 100
RUN_LIMIT = 10

_STR = {"type": "STRING"}
SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "overview": _STR,
        "common": {"type": "ARRAY", "items": _STR},
        "differences": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "topic": _STR,
                    "bills": {
                        "type": "ARRAY",
                        "items": {
                            "type": "OBJECT",
                            "properties": {"bill": _STR, "approach": _STR},
                            "required": ["bill", "approach"],
                        },
                    },
                },
                "required": ["topic", "bills"],
            },
        },
    },
    "required": ["overview", "common", "differences"],
}

PROMPT = """You compare bills from different legislatures for lobbyists.
Below are machine-written summaries of {count} bills, each under its label. Answer in JSON:
- overview: 2 to 4 plain sentences on how the bills differ in approach and scope.
- common: what all of them do, one short sentence each.
- differences: up to {points} topics where they differ (for example "Who must comply",
  "Penalties", "Effective date"). For each, list the bills by their label exactly as written below
  and how each one handles the topic in one short sentence.
Use only the summaries below. Name bills only by their labels. Do not guess at intent, politics,
or odds of passage, and do not say which approach is better.

{bills}"""


@dataclass
class BillInput:
    bill_id: str
    label: str
    source: str  # 'detail' or 'plain'
    version_id: str
    text: str
    # When the summary row read was written: with source and version_id, how the page tells
    # whether a stored synthesis still matches the newest summaries.
    summary_at: str = ""


def set_key(bill_ids: list[str]) -> str:
    """The bill ids in sorted order, joined by commas (the web app builds the same key)."""
    return ",".join(sorted(b.lower() for b in bill_ids))


def queue_compare(
    cur: Any, bill_ids: list[str], requested_by: str, priority: int = PRIORITY
) -> int:
    """Queue one compare_bills job (deduplicated while it waits). The web app does the same
    insert; this is for tests and the shell."""
    key = set_key(bill_ids)
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " values (%s, jsonb_build_object('bill_ids', %s::text[], 'requested_by', %s::text), %s, %s)"
        " on conflict do nothing",
        (KIND, key.split(","), requested_by, f"{KIND}:{key}", priority),
    )
    return int(cur.rowcount)


def _detail_text(body: Any) -> str:
    if isinstance(body, str):
        body = json.loads(body)
    parts = [str(body.get("overview", ""))]
    for key, title in (
        ("changes", "Changes"),
        ("affected", "Affects"),
        ("money", "Money"),
        ("dates", "Dates"),
    ):
        items = [str(i) for i in body.get(key) or [] if i]
        if items:
            parts.append(f"{title}: " + "; ".join(items))
    for s in body.get("sections") or []:
        if isinstance(s, dict) and s.get("change"):
            cite = f" ({s['cite']})" if s.get("cite") else ""
            parts.append(f"{s.get('section', '')}{cite}: {s['change']}")
    return "\n".join(p for p in parts if p.strip())


def _at(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def inputs(cur: Any, bill_ids: list[str]) -> list[BillInput]:
    """What the model reads for each bill, in the order given. Raises PermanentJobError for a
    missing bill or one with no stored summary."""
    cur.execute(
        "select b.id::text, upper(j.abbr) || ' ' || b.identifier, s.name"
        " from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id"
        " join core.sessions s on s.id = b.session_id"
        " where b.id = any(%s::uuid[]) and b.removed_at is null",
        (bill_ids,),
    )
    found = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
    missing = [b for b in bill_ids if b not in found]
    if missing:
        raise PermanentJobError(f"no bill {missing[0]}")
    labels = [found[b][0] for b in bill_ids]
    out: list[BillInput] = []
    for b in bill_ids:
        label, session = found[b]
        if labels.count(label) > 1:
            label = f"{label} ({session})"
        cur.execute(
            "select d.version_id::text, d.body, d.created_at from core.detailed_summaries d"
            " join core.bill_versions v on v.id = d.version_id"
            " where v.bill_id = %s and v.removed_at is null"
            " order by v.ordinal desc, d.created_at desc limit 1",
            (b,),
        )
        row = cur.fetchone()
        if row is not None:
            text = _detail_text(row[1])[:MAX_BILL_CHARS]
            out.append(BillInput(b, label, "detail", row[0], text, _at(row[2])))
            continue
        cur.execute(
            "select s.version_id::text, s.body, s.created_at from core.summaries s"
            " join core.bill_versions v on v.id = s.version_id"
            " where v.bill_id = %s and v.removed_at is null and s.style = 'plain'"
            # The English summary, and not a cited one whose every sentence was dropped (K-72).
            " and s.language = 'en' and s.body <> ''"
            " order by v.ordinal desc, s.created_at desc limit 1",
            (b,),
        )
        row = cur.fetchone()
        if row is None:
            raise PermanentJobError(f"{label} has no stored summary to compare")
        text = str(row[1])[:MAX_BILL_CHARS]
        out.append(BillInput(b, label, "plain", row[0], text, _at(row[2])))
    return out


def inputs_key(items: list[BillInput]) -> str:
    """The hash of what the model reads and which summary rows it came from, so a cached row's
    `inputs` always name the newest summaries it was written from."""
    listed = [[i.bill_id, i.source, i.version_id, i.summary_at, i.text] for i in items]
    return hashlib.sha256(json.dumps(listed, sort_keys=True).encode()).hexdigest()


def clean(answer: Any, items: list[BillInput]) -> dict[str, Any]:
    """Keep only the known parts of the answer, with bill labels turned back into bill ids.
    Unknown labels are dropped, and a topic left with fewer than two bills is dropped. Raises
    ValueError when the answer is not an object or has no overview, so the attempt retries."""
    if isinstance(answer, str):
        answer = json.loads(answer)
    if not isinstance(answer, dict):
        raise ValueError("the model's answer is not a JSON object")
    overview = _clip(answer.get("overview"), MAX_OVERVIEW_CHARS)
    if not overview:
        raise ValueError("the model's answer has no overview")
    by_label = {i.label.lower(): i.bill_id for i in items}
    common_raw = answer.get("common")
    common = [c for c in (_clip(x, MAX_ITEM_CHARS) for x in (common_raw or [])) if c]
    diffs: list[dict[str, Any]] = []
    raw = answer.get("differences")
    for d in raw if isinstance(raw, list) else []:
        if not isinstance(d, dict):
            continue
        topic = _clip(d.get("topic"), 120)
        seen: set[str] = set()
        entries = []
        listed = d.get("bills")
        for e in listed if isinstance(listed, list) else []:
            if not isinstance(e, dict):
                continue
            bill_id = by_label.get(_clip(e.get("bill"), 120).lower())
            approach = _clip(e.get("approach"), MAX_ITEM_CHARS)
            if bill_id and approach and bill_id not in seen:
                seen.add(bill_id)
                entries.append({"bill_id": bill_id, "approach": approach})
        if topic and len(entries) >= 2:
            diffs.append({"topic": topic, "bills": entries})
    return {"overview": overview, "common": common[:MAX_ITEMS], "differences": diffs[:MAX_POINTS]}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


def allowance(conn: Any, daily: int | None = None, per_run: int | None = None) -> int:
    """How many compare jobs this worker run may take: the per-run cap, or less when the rows
    written in the last 24 hours are near the daily limit (the whole site's budget)."""
    daily = _env_int("COMPARE_DAILY_LIMIT", DAILY_LIMIT) if daily is None else daily
    per_run = _env_int("COMPARE_RUN_LIMIT", RUN_LIMIT) if per_run is None else per_run
    cur = conn.cursor()
    cur.execute(
        "select count(*) from core.bill_comparisons where created_at > now() - interval '1 day'"
    )
    used = int(cur.fetchone()[0])
    conn.commit()
    return max(0, min(per_run, daily - used))


def compare_bills(conn: Any, model: DetailModel, bill_ids: list[str]) -> bool:
    """Write the synthesis for this set of bills unless it is cached. Returns whether the model
    was asked."""
    ids = sorted({str(b).lower() for b in bill_ids})
    if not MIN_BILLS <= len(ids) <= MAX_BILLS:
        raise PermanentJobError(f"a comparison takes {MIN_BILLS} to {MAX_BILLS} bills")
    cur = conn.cursor()
    try:
        items = inputs(cur, ids)
    finally:
        conn.commit()
    key = set_key(ids)
    ikey = inputs_key(items)
    cur.execute(
        "select 1 from core.bill_comparisons"
        " where set_key = %s and prompt_version = %s and inputs_key = %s",
        (key, COMPARE_PROMPT_VERSION, ikey),
    )
    cached = cur.fetchone() is not None
    conn.commit()
    if cached:
        return False
    listed = "\n\n".join(f"[{i.label}]\n{i.text}" for i in items)
    prompt = PROMPT.format(count=len(items), points=MAX_POINTS, bills=listed)
    body = clean(model.generate_json(prompt, SCHEMA), items)
    stored = [
        {
            "bill_id": i.bill_id,
            "label": i.label,
            "source": i.source,
            "version_id": i.version_id,
            "summary_at": i.summary_at,
        }
        for i in items
    ]
    cur.execute(
        "insert into core.bill_comparisons"
        " (set_key, bill_ids, inputs, inputs_key, prompt_version, model, body)"
        " values (%s, %s::uuid[], %s::jsonb, %s, %s, %s, %s::jsonb) on conflict do nothing",
        (key, ids, json.dumps(stored), ikey, COMPARE_PROMPT_VERSION, model.name, json.dumps(body)),
    )
    conn.commit()
    return True
