"""HTTP client for Tally, an attendance system that takes JadwAI's weekly timetable as a "planner".

Credentials come only from the environment (JADWAI_TALLY_BASE_URL, JADWAI_TALLY_PARTNER_ID,
JADWAI_TALLY_PARTNER_SECRET) and are never stored in the database or sent anywhere but the configured
Tally host. Partner calls use HTTP Basic; per-university calls use a 15-minute bearer token.
"""
import os
import time
from urllib.parse import urlparse

import httpx

# Tests (and the local fake Tally) replace this with an httpx transport.
transport: httpx.BaseTransport | None = None
_tokens: dict[str, tuple[str, float]] = {}
pause = time.sleep          # tests replace it
RETRY = (429, 500, 502, 503, 504)
WAITS = (1, 3)              # seconds before the 2nd and 3rd try


class TallyError(Exception):
    def __init__(self, status: int, code: str, message: str = "", body: dict | None = None):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message, self.body = status, code, message, body or {}


def settings():
    base = os.environ.get("JADWAI_TALLY_BASE_URL", "").rstrip("/")
    partner_id = os.environ.get("JADWAI_TALLY_PARTNER_ID", "")
    secret = os.environ.get("JADWAI_TALLY_PARTNER_SECRET", "")
    return (base, partner_id, secret) if base and partner_id and secret else None


def configured() -> bool:
    return settings() is not None


def same_host(url: str | None, base: str) -> bool:
    """Only send the secret or a token to the Tally host we were configured with."""
    if not url:
        return False
    a, b = urlparse(url), urlparse(base)
    return a.scheme == b.scheme and a.netloc == b.netloc and a.scheme in ("https", "http")


def _client():
    return httpx.Client(timeout=30, transport=transport)


def _send(method: str, url: str, **kwargs) -> httpx.Response:
    """One request, repeated after 429 or 5xx (Tally's go-live rule). Network failures become UNREACHABLE.
    Every call is safe to repeat: a draft opened twice is discarded after 24 h, row uploads are only
    retried when Tally answered with an error (so nothing was appended), and check and apply are idempotent."""
    for attempt in range(len(WAITS) + 1):
        try:
            with _client() as client:
                response = client.request(method, url, **kwargs)
        except httpx.HTTPError as error:
            if attempt == len(WAITS):
                raise TallyError(0, "UNREACHABLE", f"Tally could not be reached ({type(error).__name__}).") from None
            pause(WAITS[attempt])
            continue
        if response.status_code in RETRY and attempt < len(WAITS):
            pause(WAITS[attempt])
            continue
        return response
    raise AssertionError("unreachable")


def _json(response: httpx.Response):
    if not response.content:
        return None
    try:
        return response.json()
    except ValueError:
        raise TallyError(response.status_code, "BAD_RESPONSE", "Tally answered with something that is not JSON.") from None


def _error(response: httpx.Response) -> TallyError:
    try:
        body = response.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    code = body.get("code") or body.get("error") or f"HTTP_{response.status_code}"
    message = body.get("message") or body.get("error_description") or ""
    return TallyError(response.status_code, str(code), str(message), body)


class Tally:
    def __init__(self, token_url: str | None = None, api_base: str | None = None):
        config = settings()
        if not config:
            raise TallyError(0, "NOT_CONFIGURED", "Tally is not configured on this server.")
        self.base, self.partner_id, self.secret = config
        self.token_url = token_url if same_host(token_url, self.base) else f"{self.base}/integration/oauth/token"
        self.api_base = (api_base if same_host(api_base, self.base) else f"{self.base}/integration/v1").rstrip("/")

    # Partner calls (HTTP Basic).
    def partner(self, method: str, path: str, body: dict | None = None):
        response = _send(method, f"{self.base}{path}", json=body, auth=(self.partner_id, self.secret))
        if response.status_code >= 400:
            raise _error(response)
        return _json(response)

    # Per-university calls (bearer token from client credentials).
    def token(self, university: str, fresh: bool = False) -> str:
        cached = _tokens.get(university)
        if cached and not fresh and cached[1] > time.time() + 60:
            return cached[0]
        response = _send("POST", self.token_url, data={
            "grant_type": "client_credentials", "client_id": self.partner_id,
            "client_secret": self.secret, "university": university})
        if response.status_code >= 400:
            raise _error(response)
        body = _json(response)
        if not isinstance(body, dict) or not body.get("access_token"):
            raise TallyError(response.status_code, "BAD_RESPONSE", "Tally sent no access token.")
        _tokens[university] = (body["access_token"], time.time() + float(body.get("expires_in", 900)))
        return body["access_token"]

    def call(self, university: str, method: str, path: str, body: dict | None = None, ok=(200, 201, 202, 204)):
        """Returns (status, body). Retries once with a new token after a 401."""
        for attempt in (0, 1):
            headers = {"Authorization": f"Bearer {self.token(university, fresh=attempt == 1)}"}
            response = _send(method, f"{self.api_base}{path}", json=body, headers=headers)
            if response.status_code == 401 and attempt == 0:
                continue
            if response.status_code not in ok:
                raise _error(response)
            return response.status_code, _json(response)
        raise TallyError(401, "ERR_AUTH")


def forget_tokens(university: str):
    _tokens.pop(university, None)
