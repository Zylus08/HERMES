"""Installed-app OAuth and a bounded official Gmail client."""

import base64
import http.client
import json
import re
import secrets
import webbrowser
from collections.abc import Callable
from datetime import timedelta
from hashlib import sha256 as digest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from time import monotonic
from typing import Literal
from urllib.parse import parse_qs, urlencode, urlsplit

from pydantic import AwareDatetime, Field

from .candidate import read_bounded
from .models import Model, utcnow
from .security import PinnedHTTPS, RemoteUnavailable, sha256
from .store import Conflict, Store


CAPABILITIES = {"read": "gmail.readonly", "draft": "gmail.compose", "send": "gmail.send"}
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
OAUTH_KEY = "m7:gmail-connection"
MAIL_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\Z")
Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, dict[str, str], bytes]]


def email_address(value: str) -> str:
    if not isinstance(value, str) or len(value) > 254 or not ADDRESS.fullmatch(value):
        raise ValueError("Enter one exact mailbox address without display names or whitespace")
    local, host = value.rsplit("@", 1)
    if local.startswith(".") or local.endswith(".") or ".." in local or any(p.startswith("-") or p.endswith("-") for p in host.split(".")):
        raise ValueError("Enter a valid mailbox address")
    return f"{local}@{host.lower()}"


def google_id(value: object) -> str:
    if not isinstance(value, str) or not MAIL_ID.fullmatch(value):
        raise RemoteUnavailable("Gmail returned an invalid resource identifier")
    return value


class GmailError(RemoteUnavailable):
    def __init__(self, status: int, retry_after: int = 0, *, rate_limited: bool = False):
        super().__init__(f"Google API returned HTTP {status}")
        self.status, self.retry_after = status, retry_after
        self.retryable = rate_limited or status in {408, 429, 500, 502, 503, 504}


class DesktopClient(Model):
    client_id: str = Field(pattern=r"^[A-Za-z0-9.-]{6,250}\.apps\.googleusercontent\.com$")
    client_secret: str = Field(min_length=1, max_length=300, repr=False)

    @classmethod
    def load(cls, path: Path) -> "DesktopClient":
        data = json.loads(read_bounded(path))
        installed = data.get("installed") if isinstance(data, dict) else None
        if not isinstance(installed, dict):
            raise ValueError("Select an OAuth client JSON downloaded for a Google Desktop app")
        return cls.model_validate({name: installed.get(name) for name in ("client_id", "client_secret")})


class Connection(Model):
    subject: str = Field(min_length=1, max_length=200)
    email: str
    client: DesktopClient
    capabilities: tuple[Literal["read", "draft", "send"], ...]
    access_token: str = Field(repr=False, min_length=1, max_length=8192)
    refresh_token: str = Field(repr=False, min_length=1, max_length=8192)
    expires_at: AwareDatetime
    generation: str

    @property
    def account(self) -> str:
        return sha256(self.subject.encode())

    @property
    def review_scope(self) -> str:
        return sha256(f"{self.account}:{self.generation}".encode())


def configured(store: Store) -> Connection | None:
    data = store.private_setting(OAUTH_KEY)
    return Connection.model_validate(data) if data else None


def _live(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, dict[str, str], bytes]:
    part = urlsplit(url)
    if url not in {TOKEN, REVOKE, USERINFO} and not url.startswith(API + "/"):
        raise RemoteUnavailable("Google request destination is outside the connector contract")
    if not part.hostname or part.scheme != "https" or part.username or part.port or part.fragment or method not in {"GET", "POST"}:
        raise RemoteUnavailable("Invalid Google API request")
    conn = PinnedHTTPS(part.hostname, timeout=10)
    try:
        conn.request(method, part.path + ("?" + part.query if part.query else ""), body, headers)
        reply = conn.getresponse()
        raw = reply.read(16 * 1024 * 1024 + 1)
        if len(raw) > 16 * 1024 * 1024:
            raise RemoteUnavailable("Google API response exceeded the size limit")
        return reply.status, {name.casefold(): val for name, val in reply.getheaders()}, raw
    except (OSError, http.client.HTTPException) as exc:
        raise RemoteUnavailable("Google API request did not produce a response") from exc
    finally:
        conn.close()


def _request(transport: Transport, method: str, url: str, *, token: str = "", form: dict | None = None, value: dict | None = None) -> dict:
    headers = {"Accept": "application/json", "User-Agent": "HERMES/0.1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = None
    if form is not None:
        body = urlencode(form).encode("ascii")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if value is not None:
        body = json.dumps(value, separators=(",", ":")).encode()
        headers["Content-Type"] = "application/json"
    status, response_headers, data = transport(method, url, headers, body)
    try:
        response = json.loads(data) if data else {}
    except (ValueError, RecursionError):
        response = None
    if not 200 <= status < 300:
        retry = response_headers.get("retry-after", "")
        reason = response.get("error", {}) if isinstance(response, dict) else {}
        rates = {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"}
        details = reason.get("errors", []) if isinstance(reason, dict) else []
        limited = isinstance(details, list) and any(isinstance(row, dict) and row.get("reason") in rates for row in details)
        raise GmailError(status, min(3600, int(retry)) if re.fullmatch(r"\d{1,8}", retry) else 0, rate_limited=limited)
    if not isinstance(response, dict):
        raise RemoteUnavailable("Google API returned an unsupported response")
    return response


def _token_values(reply: dict, capabilities: tuple, refresh: str = "") -> dict:
    scopes = set(str(reply.get("scope", "")).split())
    expected = {"https://www.googleapis.com/auth/" + CAPABILITIES[cap] for cap in capabilities}
    if (not scopes and not refresh or scopes and (not expected <= scopes or any(scope.startswith("https://mail.google.com") or
            scope.startswith("https://www.googleapis.com/auth/gmail.") and scope not in expected for scope in scopes))):
        raise Conflict("Google did not grant exactly the selected Gmail capabilities")
    lifetime = reply.get("expires_in")
    if str(reply.get("token_type", "")).casefold() != "bearer" or type(lifetime) is not int or not 1 <= lifetime <= 86400:
        raise RemoteUnavailable("Google did not return a usable access token")
    refresh_value = reply.get("refresh_token") or refresh
    access = reply.get("access_token")
    if not isinstance(access, str) or not isinstance(refresh_value, str) or not access or not refresh_value or not access.isascii() or not refresh_value.isascii() or any(c.isspace() for c in access + refresh_value):
        raise Conflict("Google did not return usable offline credentials. Review access in your Google account and connect again")
    return {"access_token": access, "refresh_token": refresh_value, "expires_at": utcnow() + timedelta(seconds=lifetime)}


def _loopback(state: str, authorize: Callable[[str], str], open_browser: Callable[[str], bool]) -> tuple[str, str]:
    received: dict[str, str] = {}

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self):
            parts = urlsplit(self.path)
            try:
                query = parse_qs(parts.query, max_num_fields=20)
            except ValueError:
                self.send_error(400, "Invalid OAuth callback")
                return
            state_value = query.get("state", [])
            if (self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}" or parts.path != "/oauth/callback"
                    or len(state_value) != 1 or not secrets.compare_digest(state, state_value[0])):
                self.send_error(400, "Invalid OAuth callback")
                return
            codes = query.get("code", [])
            if len(codes) == 1 and "error" not in query and 1 <= len(codes[0]) <= 5000:
                received["code"] = codes[0]
            else:
                received["error"] = "consent-declined"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(b"Return to HERMES to finish connecting.")

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        redirect = f"http://127.0.0.1:{server.server_port}/oauth/callback"
        server.timeout = 1
        if not open_browser(authorize(redirect)):
            raise Conflict("Open the OAuth consent flow from an interactive desktop session")
        deadline = monotonic() + 120
        while not received and monotonic() < deadline:
            server.handle_request()
    if not received.get("code"):
        raise Conflict("Google consent did not complete")
    return redirect, received["code"]


def connect(store: Store, client: DesktopClient, expected_email: str, capabilities: list[str], *, transport: Transport = _live,
            callback=_loopback, open_browser=webbrowser.open) -> dict:
    expected_email = email_address(expected_email)
    wanted = tuple(sorted(set(capabilities)))
    if not wanted or not set(wanted) <= CAPABILITIES.keys():
        raise ValueError("Select one or more Gmail capabilities")
    with store.worker():
        if configured(store):
            raise Conflict("Disconnect the current Gmail account before connecting or changing scopes")
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(digest(verifier.encode()).digest()).decode().rstrip("=")
        scopes = ["openid", "email", *("https://www.googleapis.com/auth/" + CAPABILITIES[cap] for cap in wanted)]

        def authorize(redirect: str) -> str:
            return AUTH + "?" + urlencode({"client_id": client.client_id, "redirect_uri": redirect, "response_type": "code",
                "scope": " ".join(scopes), "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
                "access_type": "offline", "prompt": "consent select_account", "login_hint": expected_email})

        redirect, code = callback(state, authorize, open_browser)
        result = _request(transport, "POST", TOKEN, form={"client_id": client.client_id, "client_secret": client.client_secret,
            "code_verifier": verifier, "code": code, "redirect_uri": redirect, "grant_type": "authorization_code"})
        tokens = _token_values(result, wanted)
        user = _request(transport, "GET", USERINFO, token=tokens["access_token"])
        if user.get("email_verified") is not True or str(user.get("email", "")).casefold() != expected_email.casefold():
            raise Conflict("The Google identity does not match the requested verified email address")
        connection = Connection.model_validate({"subject": user.get("sub"), "email": expected_email, "client": client,
            "capabilities": wanted, "generation": secrets.token_hex(16), **tokens})
        api = Gmail(store, connection, transport=transport, pending=True)
        if "read" in wanted:
            api.profile()
        store.set_private_setting(OAUTH_KEY, connection.model_dump(mode="json"))
    return status(store)


def disconnect(store: Store, *, transport: Transport = _live, revoke: bool = True) -> dict:
    with store.worker():
        prior = configured(store)
        if prior and revoke:
            _request(transport, "POST", REVOKE, form={"token": prior.refresh_token})
        with store.connect(write=True) as db:
            db.execute("DELETE FROM settings WHERE id=?", (OAUTH_KEY,))
            if prior and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_grants'").fetchone():
                db.execute("UPDATE mail_grants SET revoked=1 WHERE account=?", (prior.account,))
    return {"connected": False, "google_revocation_confirmed": bool(prior and revoke)}


def status(store: Store) -> dict:
    connection = configured(store)
    if not connection:
        return {"connected": False}
    return {"connected": True, "email": connection.email, "capabilities": connection.capabilities,
            "access_expires": connection.expires_at, "refresh_available": True}


class Gmail:
    def __init__(self, store: Store, connection: Connection | None = None, *, transport: Transport = _live, pending: bool = False):
        self.store, self.transport, self.pending = store, transport, pending
        current = connection or configured(store)
        if not current:
            raise Conflict("Connect a Google account with the required Gmail capability")
        self.connection: Connection = current

    def _access(self) -> str:
        current = self.connection
        if not self.pending:
            saved = configured(self.store)
            if not saved or saved.generation != current.generation or saved.account != current.account:
                raise Conflict("Gmail connection changed. Start a new operation")
            current = saved
        if current.expires_at <= utcnow() + timedelta(seconds=15):
            fields = {"grant_type": "refresh_token", "refresh_token": current.refresh_token, "client_id": current.client.client_id,
                      "client_secret": current.client.client_secret}
            reply = _request(self.transport, "POST", TOKEN, form=fields)
            current = current.model_copy(update=_token_values(reply, current.capabilities, current.refresh_token))
            self.store.set_private_setting(OAUTH_KEY, current.model_dump(mode="json"))
        self.connection = current
        return current.access_token

    def require(self, action: str) -> None:
        if action not in self.connection.capabilities:
            raise Conflict(f"Gmail connection does not allow {action}")

    def verify_identity(self) -> None:
        user = _request(self.transport, "GET", USERINFO, token=self._access())
        if (user.get("sub") != self.connection.subject or user.get("email_verified") is not True
                or str(user.get("email", "")).casefold() != self.connection.email.casefold()):
            raise Conflict("Google returned a different account identity")

    def _api(self, action: str, path: str, params: dict | None = None, payload: dict | None = None) -> dict:
        self.require(action)
        url = API + path + ("?" + urlencode(params, doseq=True) if params else "")
        return _request(self.transport, "POST" if payload is not None else "GET", url, token=self._access(), value=payload)

    def profile(self) -> dict:
        response = self._api("read", "/profile")
        if str(response.get("emailAddress", "")).casefold() != self.connection.email.casefold():
            raise Conflict("Gmail profile does not match the connected account")
        return response

    def messages(self, **params) -> dict:
        return self._api("read", "/messages", params)

    def message(self, identity: str, *, format: str = "full") -> dict:
        headers = ("From", "Reply-To", "To", "Subject", "Message-ID", "Authentication-Results")
        params: dict = {"format": format}
        if format == "metadata":
            params["metadataHeaders"] = headers
        return self._api("read", "/messages/" + google_id(identity), params)

    def thread(self, identity: str) -> dict:
        return self._api("read", "/threads/" + google_id(identity), {"format": "metadata"})

    def history(self, checkpoint: str, page: str = "") -> dict:
        params: dict = {"startHistoryId": google_id(checkpoint), "historyTypes": "messageAdded", "labelId": "INBOX", "maxResults": 100}
        if page:
            params["pageToken"] = page
        return self._api("read", "/history", params)

    def draft(self, raw: bytes) -> dict:
        return self._api("draft", "/drafts", payload={"message": {"raw": base64.urlsafe_b64encode(raw).decode()}})

    def send(self, raw: bytes) -> dict:
        return self._api("send", "/messages/send", payload={"raw": base64.urlsafe_b64encode(raw).decode()})
