"""Per-source noise in fetched hearing pages, and a digest of the body with only that noise
removed (K-1200, decision 0975). Storage only.

Some pages differ on every fetch in a value that says nothing about the legislature: a form token,
a stylesheet's cache-busting number, a server name. Their SHA-256 never repeats, so a cursor that
compares SHA-256 stores them again on every run. Each source here declares the exact patterns of its
noise; `digest(source, body)` is the SHA-256 of the body with only the noise values cut out. A page
whose digest equals that of the last stored copy is not stored again. Nothing else changes: the
adapter fetches, parses and commits as before, and a stored body is always the original bytes.

Every pattern matches the markup the source was seen to send, and its one group is the value that
changes. Only that group is cut; the tag around it stays in the digest, so a change to anything
else, even right beside the value, changes the digest. Markup that moves so a pattern misses keeps
its noise and only makes the page look changed. A body with none of its source's noise has the
plain SHA-256 as its digest, so a cursor that held `sha256.hex()` still matches.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Noise:
    """One volatile value: `pattern`'s first group is cut out before hashing."""

    name: str
    pattern: re.Pattern[bytes]

    def strip(self, body: bytes) -> bytes:
        def cut(m: re.Match[bytes]) -> bytes:
            start, end = m.start(1) - m.start(0), m.end(1) - m.start(0)
            whole = m.group(0)
            return whole[:start] + whole[end:]

        return self.pattern.sub(cut, body)


def _noise(name: str, pattern: bytes) -> Noise:
    compiled = re.compile(pattern)
    if compiled.groups != 1:
        raise ValueError(f"{name}: a noise pattern has exactly one group")
    return Noise(name, compiled)


# Idaho's WordPress pages version their theme assets with the request's Unix time
# (`style.css?ver=1796509073`); plugin assets carry a release number (`?ver=5.9.40`), left in.
IDAHO_STYLE_VERSION = _noise(
    "idaho stylesheet ?ver=<unix time>",
    rb"<link rel='stylesheet' id='[\w-]+' href='[^'<>\s]+\?ver=(\d{10})' media='all' />",
)
IDAHO_SCRIPT_VERSION = _noise(
    "idaho script ?ver=<unix time>",
    rb'<script id="[\w-]+" src="[^"<>\s]+\?ver=(\d{10})"',
)
# The same pages: two font links that carry the time after an escaped `&`, the driver.js import map,
# and the page's own clock.
IDAHO_FONT_VERSION = _noise(
    "idaho font link &ver=<unix time>",
    rb"<link rel='stylesheet' id='[\w-]+' href='https://fonts\.googleapis\.com/[^'<>\s]+"
    rb"&#038;ver=(\d{10})' media='all' />",
)
IDAHO_IMPORT_VERSION = _noise(
    "idaho driver.js import ?ver=<unix time>",
    rb'\{"imports":\{"driver-js":"[^"<>\s]+\?ver=(\d{10})"\}\}',
)
IDAHO_CLOCK = _noise(
    "idaho virtualTime now",
    rb'"virtualTime":\{"enabled":false,"sim_start":0,"real_start":0,"now":"'
    rb'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00)"\}',
)
# ASP.NET Web Forms state (the Florida House): a new value on every answer.
ASPNET_FORM_STATE = _noise(
    "asp.net __VIEWSTATE and related hidden fields",
    rb'<input type="hidden" name="(?:__VIEWSTATE|__VIEWSTATEGENERATOR|__EVENTVALIDATION'
    rb'|__VIEWSTATEENCRYPTED)" id="(?:__VIEWSTATE|__VIEWSTATEGENERATOR|__EVENTVALIDATION'
    rb'|__VIEWSTATEENCRYPTED)" value="([A-Za-z0-9+/=]*)" />',
)
# ASP.NET MVC's anti-forgery token (the Florida Senate, Arkansas).
REQUEST_VERIFICATION_TOKEN = _noise(
    "asp.net __RequestVerificationToken",
    rb'<input name="__RequestVerificationToken" type="hidden" value="([A-Za-z0-9_\-]+)" />',
)
# Cloudflare's script on the Florida Senate's pages: the request's id and time.
CLOUDFLARE_RAY = _noise(
    "cloudflare challenge script r", rb"window\.__CF\$cv\$params=\{r:'([0-9a-f]{16})',t:'"
)
CLOUDFLARE_TIME = _noise(
    "cloudflare challenge script t",
    rb"window\.__CF\$cv\$params=\{r:'[0-9a-f]*',t:'([A-Za-z0-9+/=]+)'\}",
)
CLOUDFLARE_SCRIPT = _noise(
    "cloudflare challenge script ray",
    rb"'/cdn-cgi/challenge-platform/scripts/jsd/main\.js\?ray=([0-9a-f]{16})'",
)
# Rails' CSRF token (Colorado).
RAILS_CSRF_TOKEN = _noise(
    "rails csrf-token meta",
    rb'<meta name="csrf-token" content="([A-Za-z0-9_\-+/=]+)" />',
)
# Arkansas: the answer's own expiry time.
META_EXPIRES = _noise(
    "meta http-equiv expires",
    rb'<meta http-equiv="expires" content="'
    rb'([A-Z][a-z]{2}, \d{2} [A-Z][a-z]{2} \d{4} \d{2}:\d{2}:\d{2} GMT)" />',
)
# The New York Assembly: a random number on each stylesheet link.
NY_ASSEMBLY_STYLE_VERSION = _noise(
    "ny assembly stylesheet ?v=<random>",
    rb'<link rel="stylesheet" href="[^"<>\s]+\.css\?v=(\d+)">',
)
NY_ASSEMBLY_SCRIPT_VERSION = _noise(
    "ny assembly script ?v=<random>",
    rb'<script src="[^"<>\s]+\.js\?v=(\d+)"',
)
# Wisconsin's committee schedule names the web server that answered.
META_SERVER = _noise(
    "meta name=server",
    rb'<meta name="server" content="([A-Za-z0-9-]+)">',
)
# and prints the time of the request above the table.
WISCONSIN_PRINTED_AT = _noise(
    "wisconsin print view As of",
    rb'<p id="prtVwTimeStamp">\s*As of: (\d{1,2}/\d{1,2}/\d{4} \d{1,2}:\d{2} [AP]M)\s*</p>',
)

# Source (the RawRef source the page is stored under) -> its noise, confirmed by fetching each
# page twice (decision 0975).
NOISE: dict[str, tuple[Noise, ...]] = {
    "id-legislature-hearings": (
        IDAHO_STYLE_VERSION,
        IDAHO_SCRIPT_VERSION,
        IDAHO_FONT_VERSION,
        IDAHO_IMPORT_VERSION,
        IDAHO_CLOCK,
    ),
    "fl-flhouse-hearings": (
        ASPNET_FORM_STATE,
        REQUEST_VERIFICATION_TOKEN,
        CLOUDFLARE_RAY,
        CLOUDFLARE_TIME,
        CLOUDFLARE_SCRIPT,
    ),
    "co-leg-hearings": (RAILS_CSRF_TOKEN,),
    "ar-arkleg-hearings": (META_EXPIRES, REQUEST_VERIFICATION_TOKEN),
    "wi-legis-hearings": (META_SERVER, WISCONSIN_PRINTED_AT),
    "ny-nysenate-hearings": (NY_ASSEMBLY_STYLE_VERSION, NY_ASSEMBLY_SCRIPT_VERSION),
}


def strip(source: str, body: bytes) -> bytes:
    """The body with its source's noise values cut out (never stored: only hashed)."""
    for noise in NOISE.get(source, ()):
        body = noise.strip(body)
    return body


def digest(source: str, body: bytes) -> str:
    """SHA-256 (hex) of the body without its source's noise; the plain SHA-256 when it has none."""
    return hashlib.sha256(strip(source, body)).hexdigest()


def unchanged(source: str, body: bytes, held: str | None) -> bool:
    """Whether a body is the copy last stored: its digest, or (a cursor written before decision
    0975) its plain SHA-256, equals `held`."""
    if not held:
        return False
    return held == digest(source, body) or held == hashlib.sha256(body).hexdigest()


def changed(held: dict[str, str], key: str, source: str, body: bytes) -> bool:
    """Whether the body must be stored: it differs from the copy `held[key]` names by more than
    its noise. When it does, `held[key]` becomes its digest and the caller stores the original
    bytes."""
    if unchanged(source, body, held.get(key)):
        return False
    held[key] = digest(source, body)
    return True
