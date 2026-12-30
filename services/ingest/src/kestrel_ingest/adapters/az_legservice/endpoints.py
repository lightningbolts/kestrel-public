"""The Arizona Legislature's web service, `https://www.azleg.gov/xml/legservice.asmx` (K-488,
decision 0540).

An ASP.NET SOAP 1.1 service (`?WSDL`, namespace `http://azleg.gov/webservices/`). Every call
takes a `SOAPLegServiceHeader` with a `UserName` and `Password` the Legislature's webmaster
issued to Kestrel on 2026-12-04. The credentials live only in the GitHub `production` secrets
`ARIZONA_API_USER` and `ARIZONA_API_PASSWORD`; the deploy writes them to the worker's key file
(`infra/worker/openstates-keys.sh`, base64 so any character survives the file), and the runner
reads the environment first and that file second. Either one missing skips Arizona (decision
0045).

robots.txt on www.azleg.gov disallows `/xml/` for every agent with a 120-second Crawl-delay
(decision 0149's survey). The Legislature granted this service to Kestrel in writing, which
overrides that block for this one path and no other (decision 0540): `AzLegHttp.allowed` lets
the service URL through and sends every other www.azleg.gov URL through robots.txt as before.
Calls are paced at one a second or slower (rule 12), with the Kestrel User-Agent (rule 13).

The calls keep their own pacing slot, `PACING_KEY` (K-495, decision 0545), not the host's. The
text worker reads Arizona bill PDFs from www.azleg.gov at robots.txt's 120-second Crawl-delay and
reserves the host's slot in `ingest.host_pacing` 120 seconds at a time; a service call that
reserved the same slot waited behind each PDF, so the first backfill made one call every two
minutes. Under its own key the service goes at one call a second while the PDFs keep their 120
seconds, so the host sees at most one call a second plus one PDF every two minutes.

The credentials travel only in the POST body, to this one URL, over verified TLS. A redirect is
never followed (the body would go with it), and the stored URL of a call is the service URL
with the operation and its parameters as a query string (`...asmx?op=BillInfo&SessionID=131&
BillNum=HB2001`), so no raw object row, error or log line holds a credential.
"""

from __future__ import annotations

import base64
import binascii
import os
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit
from xml.sax.saxutils import escape

from kestrel_ingest.http import PoliteClient, Response, RobotsDisallowed

HOST = "www.azleg.gov"
SERVICE_PATH = "/xml/legservice.asmx"
SERVICE = f"https://{HOST}{SERVICE_PATH}"
PACING_KEY = f"{HOST}{SERVICE_PATH}"  # the service's own pacing slot (decision 0545)
NAMESPACE = "http://azleg.gov/webservices/"
USER_VAR = "ARIZONA_API_USER"
PASSWORD_VAR = "ARIZONA_API_PASSWORD"
KEYS_FILE_VAR = "OPENSTATES_KEYS_FILE"
KEYS_FILE = "/var/lib/kestrel/openstates-keys.env"
B64 = "_B64"  # the key file holds each credential base64-encoded, under NAME_B64
MIN_INTERVAL = 1.0  # seconds between calls, at least (rule 12; the Legislature set no rate yet)

# The operations the adapter reads (decision 0540 maps the rest of the WSDL).
SESSIONS = "Sessions"
BILLS_BY_SESSION = "BillsBySessionID"  # SessionID
BILLS_UPDATED = "BillsUpdated"  # SessionID, UpdatedDate: bills updated since a date
BILL_INFO = "BillInfo"  # SessionID, BillNum
STANDING = "StandingByBillNum"  # SessionID, BillNum: standing committee actions
FLOOR = "FloorActionsByBill"  # SessionID, BillNum: floor (COW, third read) actions
DOCUMENTS = "DocumentsByBillNum"  # SessionID, BillNum: versions, amendments, fiscal notes
FLOOR_VOTES = "FloorVotesByBill"  # SessionID, BillNum (recorded, not yet written: decision)
STANDING_VOTES = "StandingVoteForBillNum"  # SessionID, BillNum (recorded, not yet written)
AGENDAS_FROM = "AgendaBySessionIDFromDate"  # SessionID, StartDate (recorded for the hints)
CALENDARS_FROM = "CalendarsFromDate"  # SessionID, StartDate (recorded for the hints)
# Testimony (K-497): the Request to Speak system's sign-ins. Public, and they name the people who
# signed in: stored raw only, organizations and counts in the tables (rule 11, decision 0522).
REQUEST_TO_SPEAK = "RequestToSpeakBySessionIDBillNum"  # SessionID, BillNum
REQUEST_TO_SPEAK_FROM = "RequestToSpeakBySessionIDFromDate"  # SessionID, StartDate
POSITIONS_FROM = "ForAgainstNeutralBySessionIDFromDate"  # SessionID, StartDate

PER_BILL = (BILL_INFO, STANDING, FLOOR)


def call_url(op: str, params: Mapping[str, Any]) -> str:
    """The key-free URL a call is stored and logged under."""
    return f"{SERVICE}?{urlencode({'op': op, **{k: str(v) for k, v in params.items()}})}"


def envelope(op: str, params: Mapping[str, Any], user: str, password: str) -> bytes:
    """The SOAP 1.1 request: the credentials header and the operation's parameters, in the
    WSDL's order (the caller passes them in that order)."""
    args = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in params.items())
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
        "<soap:Header>"
        f'<SOAPLegServiceHeader xmlns="{NAMESPACE}">'
        f"<UserName>{escape(user)}</UserName><Password>{escape(password)}</Password>"
        "</SOAPLegServiceHeader>"
        "</soap:Header>"
        f'<soap:Body><{op} xmlns="{NAMESPACE}">{args}</{op}></soap:Body>'
        "</soap:Envelope>"
    ).encode()


# --- the credentials ------------------------------------------------------------------------------


def _from_file(env: Mapping[str, str]) -> dict[str, str]:
    path = Path(env.get(KEYS_FILE_VAR, KEYS_FILE))
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return {}
    out: dict[str, str] = {}
    for line in lines:
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not sep or not value or not name.endswith(B64):
            continue
        try:
            out[name[: -len(B64)]] = base64.b64decode(value, validate=True).decode()
        except (binascii.Error, UnicodeDecodeError):
            continue
    return out


def credentials(env: Mapping[str, str] | None = None) -> tuple[str, str] | None:
    """(user, password) from ARIZONA_API_USER and ARIZONA_API_PASSWORD, else from the key file
    (read as text, never sourced). None when either is missing: Arizona is skipped."""
    env = os.environ if env is None else env
    user = env.get(USER_VAR, "").strip()
    password = env.get(PASSWORD_VAR, "")
    if not (user and password):
        held = _from_file(env)
        user = user or held.get(USER_VAR, "").strip()
        password = password or held.get(PASSWORD_VAR, "")
    if not user or not password:
        return None
    return user, password


def redact(text: str, *secrets: str) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "<secret>")
    return text


class CredentialsRejected(Exception):
    """The service refused the user ID or password."""


class RedirectRefused(Exception):
    """The service answered a redirect. The request, which carries the credentials, is not
    followed."""


class SoapFault(Exception):
    """The service answered a SOAP fault other than a refused login."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str):  # type: ignore[no-untyped-def]
        raise RedirectRefused(f"{SERVICE}: HTTP {code} to {urlsplit(newurl).netloc}")


Opener = Callable[[urllib.request.Request, float], Any]


def _default_opener() -> Opener:
    opener = urllib.request.build_opener(
        _NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )
    return lambda request, timeout: opener.open(request, timeout=timeout)


# The service answers a bad login with "Invalid creditials provided." (sic), HTTP 500
# (tests/fixtures/az_legservice/fault-login.xml, recorded 2026-12-04 with a made-up login).
_LOGIN_WORDS = (
    "creditial",
    "password",
    "username",
    "user name",
    "credential",
    "authenticat",
    "login",
)


def fault_text(body: bytes) -> str | None:
    """The faultstring of a SOAP fault, or None when the body is not a fault."""
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None
    for el in root.iter():
        if el.tag.rsplit("}", 1)[-1] == "Fault":
            for child in el.iter():
                if child.tag.rsplit("}", 1)[-1] == "faultstring":
                    return " ".join((child.text or "").split())
            return ""
    return None


class AzLegHttp(PoliteClient):
    """PoliteClient plus `call(op, params)` for the legservice SOAP service. The service URL is
    allowed by the Legislature's written grant (decision 0540); every other URL keeps
    PoliteClient's robots.txt rules. Calls are paced under `PACING_KEY`, at one a second or
    slower, apart from the robots.txt Crawl-delay the host's other pages keep (decision 0545)."""

    def __init__(
        self,
        user_agent: str,
        user: str,
        password: str,
        min_interval: float = MIN_INTERVAL,
        timeout: float = 120.0,
        opener: Opener | None = None,
    ) -> None:
        super().__init__(user_agent, max(min_interval, MIN_INTERVAL), timeout)
        self._user = user
        self._password = password
        self._open = opener or _default_opener()

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        if parts.scheme == "https" and parts.hostname == HOST and parts.path == SERVICE_PATH:
            return True  # the written grant (decision 0540), for this path only
        return super().allowed(url)

    def call(self, op: str, params: Mapping[str, Any] | None = None) -> Response:
        """One SOAP call. The answer's body is the whole envelope, exactly as received (rule
        3). HTTP 200 or a SOAP fault come back as a Response; a fault that refuses the login
        raises CredentialsRejected, and any other fault SoapFault."""
        params = dict(params or {})
        url = call_url(op, params)
        if not self.allowed(SERVICE):
            raise RobotsDisallowed(SERVICE)
        self._wait(PACING_KEY)
        request = urllib.request.Request(
            SERVICE,
            data=envelope(op, params, self._user, self._password),
            headers={
                "User-Agent": self.user_agent,
                "Content-Type": "text/xml; charset=utf-8",
                "SOAPAction": f'"{NAMESPACE}{op}"',
            },
            method="POST",
        )
        try:
            with self._open(request, self.timeout) as resp:
                result = Response(url, resp.status, resp.headers.get_content_type(), resp.read())
        except urllib.error.HTTPError as err:
            result = Response(url, err.code, err.headers.get_content_type(), err.read())
        except RedirectRefused:
            raise
        except Exception as e:  # the message never holds the body, but be sure
            raise OSError(
                f"{type(e).__name__}: {redact(str(e), self._user, self._password)}"
            ) from None
        fault = fault_text(result.body) if result.status != 200 else None
        if result.status in (401, 403):
            raise CredentialsRejected(f"{url}: HTTP {result.status}")
        if fault is not None:
            text = redact(fault, self._user, self._password)
            if any(w in text.lower() for w in _LOGIN_WORDS):
                raise CredentialsRejected(f"{url}: {text}")
            raise SoapFault(f"{url}: {text or f'HTTP {result.status}'}")
        return result
