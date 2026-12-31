"""K-319 (decision 0392): Oklahoma's robots.txt disallows every path, so its bill text is on the
list of hosts no fetch_text job reads, kept in step with the web app's list."""

import re
from pathlib import Path

import pytest
from kestrel_ingest.text.hosts import (
    BOT_CHALLENGE_HOSTS,
    ROBOTS_DISALLOWED_HOSTS,
    UNREACHABLE_HOSTS,
    no_text_job,
    robots_disallowed,
    unreachable,
)

OK_URL = "https://www.oklegislature.gov/cf_pdf/2025-26 INT/hB/HB1772 INT.PDF"
WEB_LIST = Path(__file__).resolve().parents[3] / "apps/web/lib/blockedSites.ts"


def test_oklahoma_text_is_never_fetched() -> None:
    assert unreachable(OK_URL)
    assert robots_disallowed(OK_URL)
    assert robots_disallowed("https://OKLEGISLATURE.gov/cf_pdf/x.pdf")
    # No job is queued for it (the normalizer and the backlog check no_text_job).
    assert no_text_job(OK_URL)
    # California stays a bot challenge, not a robots.txt refusal.
    assert unreachable("https://leginfo.legislature.ca.gov/x.pdf")
    assert not robots_disallowed("https://leginfo.legislature.ca.gov/x.pdf")
    assert not unreachable("https://www.okhouse.gov/x.pdf")
    assert UNREACHABLE_HOSTS == BOT_CHALLENGE_HOSTS | ROBOTS_DISALLOWED_HOSTS


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "apps/web/lib/blockedSites.ts").exists(),
    reason="open-core mode: requires blockedSites.ts",
)
def test_in_step_with_the_web_list() -> None:
    text = WEB_LIST.read_text()
    web = set()
    for hosts in re.findall(r"textHosts: \[([^\]]*)\]", text):
        web |= set(re.findall(r'"([^"]+)"', hosts))
    assert web == set(UNREACHABLE_HOSTS)
