"""Shared fixtures for the bill text tests (K-12). The database fixtures are the Washington
adapter's: a scratch copy of the migrated database, as kestrel_normalizer."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from kestrel_ingest.http import Response
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

TEXT_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "wa_text" / "2025-26" / "1128"


def pdf(name: str) -> bytes:
    return (TEXT_FIXTURES / f"{name}.pdf").read_bytes()


class FixtureFetcher:
    """Serves the recorded PDFs by URL. Never touches the network: an unrecorded URL is a 404."""

    def __init__(self, root: Path = TEXT_FIXTURES) -> None:
        manifest = json.loads((root / "manifest.json").read_text())
        self.by_url = {m["url"]: root / name for name, m in manifest.items()}
        self.requests: list[str] = []

    def get(self, url: str) -> Response:
        self.requests.append(url)
        path = self.by_url.get(unquote(url))
        if path is None:
            return Response(url, 404, "text/html", b"not recorded")
        return Response(url, 200, "application/pdf", path.read_bytes())


# A sentence no bill line says, which the citation checker must drop (K-72).
UNTIED = "The bill repeals the state income tax and refunds every taxpayer $9,999,999."


class FakeModel:
    """A stand-in for the summary model: records each prompt and answers from it. Plain prompts
    go to `prompts`, cited-summary and Spanish prompts (K-72) to `cited_prompts`, and
    detailed-summary (JSON) prompts to `json_prompts`.

    A cited summary answers two sentences taken word for word from the numbered lines, each
    citing its own line, and one made-up sentence the checker must drop (UNTIED). The Spanish
    answer puts "En español:" before each English sentence, which keeps its numbers."""

    name = "fake-model"

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.cited_prompts: list[str] = []
        self.direction_prompts: list[str] = []
        self.json_prompts: list[str] = []

    def generate_json(self, prompt: str, schema: dict[str, Any]) -> Any:
        if "direction" in schema["properties"]:
            self.direction_prompts.append(prompt)
            return {
                "topic": "tenant notice",
                "object": "notice requirements",
                "direction": "expands",
                "confidence": "high",
                "basis": 'The summary says "Requires notice by certified mail."',
                "ignored": True,
            }
        sentences = schema.get("properties", {}).get("sentences")
        if sentences is not None:
            self.cited_prompts.append(prompt)
            if sentences["items"]["type"] == "string":
                english = re.findall(r"^\d+\. (.+)$", prompt, flags=re.M)
                return {"sentences": [f"En español: {e}" for e in english]}
            rows = re.findall(r"^\[(\d+)\] (.{40,})$", prompt, flags=re.M)
            picked = [rows[0], rows[len(rows) // 2]] if len(rows) > 1 else rows
            return {
                "sentences": [
                    {"text": body, "first_line": int(n), "last_line": int(n)} for n, body in picked
                ]
                + [{"text": UNTIED, "first_line": 1, "last_line": 1}]
            }
        self.json_prompts.append(prompt)
        n = len(self.json_prompts)
        return {
            "overview": f"Detailed summary {n}.",
            "changes": ["Requires notice by certified mail."],
            "affected": ["Landlords", "Tenants"],
            "money": [],
            "dates": ["Takes effect July 1."],
            "sections": [{"section": "Sec. 1", "cite": "RCW 59.12.040", "change": "Adds notice."}],
            # The summary lengths (K-61), answered only when the schema asks for them.
            **(
                {
                    "one_sentence": f"One sentence {n}.",
                    "hundred_words": f"About one hundred words {n}.",
                    "legal": {
                        "sections": [{"section": "Sec. 1", "effect": "Requires notice."}],
                        "statutes": [{"cite": "RCW 59.12.040", "action": "amends"}],
                        "definitions": [],
                        "effective_dates": ["July 1, 2025: the notice rule."],
                        "penalties": [],
                    },
                }
                if "one_sentence" in schema.get("properties", {})
                else {}
            ),
            "ignored": "an unknown key the job drops",
        }

    def generate(self, prompt: str) -> str:
        self.prompts.append(prompt)
        first = prompt.splitlines()[0]
        return f"Summary {len(self.prompts)} for: {first}"
