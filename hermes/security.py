import hashlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
from urllib.parse import SplitResult, urljoin, urlsplit, urlunsplit


MOCK_HOST = "mock.hermes.invalid"
PUBLIC_APIS = frozenset({"boards-api.greenhouse.io", "api.lever.co", "api.eu.lever.co", "api.ashbyhq.com"})
LOCAL_SUFFIXES = (".local", ".localhost", ".internal", ".localdomain", ".test", ".invalid", ".onion")
MAX_RESPONSE = 8 * 1024 * 1024


class UnsafeURL(ValueError):
    pass


class RemoteUnavailable(RuntimeError):
    pass


def checked_url(source: str) -> SplitResult:
    if not source or len(source) > 4096 or any(char.isspace() or ord(char) < 33 for char in source):
        raise UnsafeURL("URL has invalid length or whitespace")
    if "\\" in source or re.search(r"%(?:0[0-9a-f]|1[0-9a-f]|2e|2f|5c|7f|25)", source, re.I):
        raise UnsafeURL("URL contains an unsafe escape")
    try:
        url = urlsplit(source)
        host = url.hostname or ""
        if url.scheme != "https" or url.username is not None or url.password is not None or url.port not in (None, 443):
            raise UnsafeURL("An HTTPS URL without credentials or a custom port is required")
    except ValueError as exc:
        raise UnsafeURL("Malformed or disallowed URL") from exc
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host) or "." not in host or ".." in host:
        raise UnsafeURL("A canonical public hostname is required")
    if host != MOCK_HOST and (host.endswith(LOCAL_SUFFIXES) or re.fullmatch(r"[\d.]+", host)):
        raise UnsafeURL("Private and reserved destinations are blocked")
    if any(part in {".", ".."} for part in url.path.split("/")):
        raise UnsafeURL("Path traversal is blocked")
    return url


def canonical_url(source: str) -> str:
    url = checked_url(source.strip())
    return urlunsplit(("https", url.hostname or "", url.path.rstrip("/") or "/", "", ""))


def public_ip(host: str) -> str:
    addresses = {entry[4][0] for entry in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    if not addresses or any(not ipaddress.ip_address(ip).is_global or ipaddress.ip_address(ip).is_multicast for ip in addresses):
        raise UnsafeURL("DNS returned a disallowed address")
    return sorted(addresses, key=lambda ip: (":" in ip, ip))[0]


class PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self) -> None:
        pinned = public_ip(self.host)
        raw = socket.create_connection((pinned, 443), timeout=self.timeout)
        try:
            self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def get_public_json(source: str) -> tuple[int, object]:
    initial = checked_url(source)
    for _ in range(4):
        parsed = checked_url(source)
        if parsed.hostname not in PUBLIC_APIS or parsed.hostname != initial.hostname:
            raise UnsafeURL("Public lookups are limited to the selected official API host")
        connection = PinnedHTTPS(parsed.hostname, timeout=8)
        try:
            target = urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
            connection.request("GET", target, headers={"Accept": "application/json", "User-Agent": "HERMES/0.1"})
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location")
                if location is None:
                    raise RemoteUnavailable("Redirect location missing")
                source = urljoin(source, location)
                continue
            if response.status != 200:
                return response.status, None
            if response.headers.get_content_type() != "application/json":
                raise RemoteUnavailable("Provider did not return JSON")
            data = response.read(MAX_RESPONSE + 1)
            if len(data) > MAX_RESPONSE:
                raise RemoteUnavailable("Provider response exceeded the size limit")
            return response.status, json.loads(data)
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise RemoteUnavailable("Official API lookup failed") from exc
        finally:
            connection.close()
    raise RemoteUnavailable("Official API redirect limit exceeded")


def seal(data: bytes) -> bytes:
    import win32crypt

    return win32crypt.CryptProtectData(data, "HERMES", None, None, None, 1)


def unseal(data: bytes) -> bytes:
    import win32crypt

    return win32crypt.CryptUnprotectData(data, None, None, None, 1)[1]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
