"""What one bill costs to read from NELIS (K-135), shared by the live runner and the recorder.

* `Overview` tab: summary, sponsors, hearings, final passage totals, text links, the full
  history. The rotation reads only this tab while a bill is unchanged.
* `Text` tab: each version's PDF link.
* `Votes` tab: one link per kind of vote (final passage, amendment, concurrence, veto
  override, ...), then that kind's roll calls, then each roll call's member list.

The parts are named for the parser: 'overview', 'text', 'votes', 'votes-<type id>', and
'members-<vote key>'.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from typing import Any

from kestrel_ingest.adapters.nv_nelis import endpoints
from kestrel_ingest.adapters.nv_nelis.parse import recorded_votes
from kestrel_ingest.fast.live import get_part
from kestrel_ingest.pipeline.adapter import RawPart

_VOTE_TYPE = re.compile(r'href="([^"]*/Bill/GetBillVotes\?billKey=\d+&(?:amp;)?voteTypeId=(\d+))"')
_MEMBERS = re.compile(
    r'href="([^"]*/Bill/GetBillVoteMembers\?voteKey=(\d+)&(?:amp;)?voteResultPanel=All)"'
)


def vote_type_links(body: bytes) -> list[tuple[str, str]]:
    """(type id, absolute URL) for each kind of vote the Votes tab lists, in page order."""
    out: dict[str, str] = {}
    for m in _VOTE_TYPE.finditer(body.decode("utf-8", "replace")):
        out.setdefault(m[2], endpoints.path_of(html.unescape(m[1])))
    return list((k, v) for k, v in out.items())


def member_links(body: bytes) -> list[tuple[str, str]]:
    """(vote key, absolute URL of its 'All' member list) for each roll call on a vote panel."""
    out: dict[str, str] = {}
    for m in _MEMBERS.finditer(body.decode("utf-8", "replace")):
        out.setdefault(m[2], endpoints.path_of(html.unescape(m[1])))
    return list(out.items())


def overview_part(client: Any, slug: str, bill_key: int) -> RawPart:
    return get_part(client, "overview", endpoints.tab(slug, bill_key, "Overview"))


Stored = Callable[[list[str]], dict[str, bytes]]


def detail_parts(
    client: Any,
    slug: str,
    bill_key: int,
    *,
    stored: Stored | None = None,
    reused: dict[str, bytes] | None = None,
) -> list[RawPart]:
    """Everything but the overview: the text tab, the votes tab, and the roll calls under it.

    With `stored` (the live runner, K-290): a roll call's member list does not change once
    the vote is taken, so one the raw store already holds is read back from it into `reused`
    (by part name) instead of fetched, and is not stored again (rule 3 held when it was first
    read). A placeholder roll call that nobody voted on is not read at all; the parser skips
    it. The recorder passes neither and reads everything."""
    parts = [
        get_part(client, "text", endpoints.tab(slug, bill_key, "Text")),
        get_part(client, "votes", endpoints.tab(slug, bill_key, "Votes")),
    ]
    for type_id, url in vote_type_links(parts[1].body):
        panel = get_part(client, f"votes-{type_id}", url)
        parts.append(panel)
        links = member_links(panel.body)
        if stored is not None:
            real = recorded_votes(panel.body)
            links = [(k, u) for k, u in links if k in real]
        held = stored([u for _, u in links]) if stored is not None and links else {}
        for vote_key, members in links:
            name = f"members-{vote_key}"
            if members in held and reused is not None:
                reused[name] = held[members]
                continue
            parts.append(get_part(client, name, members))
    return parts
