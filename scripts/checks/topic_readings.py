"""Checks each quoted reading of the law against its source again (K-1070, decision 0934).

Run by hand (`make check-topic-readings`) before a reading is changed or its date moved. It reads
the public law pages and the official state pages the readings name, one a second, so it is not part
of `make check`. It fails on any quote its source no longer holds.
"""

import html
import re
import sys
from pathlib import Path

from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient

ROOT = Path(__file__).resolve().parents[2]
READINGS = ROOT / "apps/web/lib/topics/readings"
SITE = "https://kestrel.joinclick.co"
FIELD = re.compile(r'(\w+): "((?:[^"\\]|\\.)*)"')


def law_path(abbr: str, cite: str) -> str:
    if abbr == "wa":
        return f"/law/wa/{cite.replace('RCW ', 'RCW-', 1)}"
    parts = []
    for b in cite.encode():
        c = chr(b)
        keep = b < 128 and (c.isalnum() or c in "-.")
        parts.append("_" if c == " " else c if keep else f"~{b:02X}")
    return f"/law/{abbr}/{abbr.upper()}-+{''.join(parts)}"


def flat(markup: str) -> str:
    text = re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", markup))
    return " ".join(html.unescape(text).split()).lower()


def main() -> int:
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    bad = seen = 0
    for path in sorted(READINGS.glob("*.ts")):
        for line in path.read_text().splitlines():
            r = dict(FIELD.findall(line))
            if "abbr" not in r or "quote" not in r:
                continue
            seen += 1
            url = r.get("url") or SITE + law_path(r["abbr"], r["cite"])
            answer = client.get(url)
            if answer.status != 200:
                bad += 1
                print(f"{path.name}: {r['abbr']} {r['cite']}: {url} answered {answer.status}")
            elif flat(r["quote"]) not in flat(answer.body.decode("utf-8", "replace")):
                bad += 1
                print(f"{path.name}: {r['abbr']} {r['cite']}: the quote is not at {url}")
    print(f"{seen} quotes read, {bad} not confirmed")
    return 1 if bad or not seen else 0


if __name__ == "__main__":
    sys.exit(main())
