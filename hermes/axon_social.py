"""Optional official, app-only X lookup for one explicitly selected public post."""

import http.client
import json
import os
import re
from urllib.parse import urlsplit

from .axon import Axon, SourceInput
from .axon_extract import Kind
from .resolver import sanitize
from .security import PinnedHTTPS, RemoteUnavailable


def _post_id(source: str) -> str:
    part = urlsplit(sanitize(source))
    match = re.fullmatch(r"/(?:[A-Za-z0-9_]{1,30}|i/web)/status/([0-9]{1,24})/?", part.path)
    if part.hostname not in {"x.com", "www.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"} or not match:
        raise ValueError("Use a public X post URL containing its status ID")
    return match[1]


def _get(post: str, token: str) -> dict:
    conn = PinnedHTTPS("api.x.com", timeout=8)
    try:
        conn.request("GET", f"/2/tweets/{post}?tweet.fields=entities",
                     headers={"Authorization": f"Bearer {token}", "Accept": "application/json",
                              "Accept-Encoding": "identity", "User-Agent": "HERMES/0.1"})
        response = conn.getresponse()
        if response.status != 200:
            raise RemoteUnavailable(f"Official X read unavailable (HTTP {response.status}). Capture the post manually.")
        if response.headers.get_content_type() != "application/json":
            raise RemoteUnavailable("Official X read did not return JSON")
        content = response.read(256_001)
        if len(content) > 256_000:
            raise RemoteUnavailable("Official X response exceeds the inspection limit")
        return json.loads(content)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise RemoteUnavailable("Official X post read failed. Capture the post manually.") from exc
    finally:
        conn.close()


def read_post(axon: Axon, source: str, *, fetch=_get) -> dict:
    post = _post_id(source)
    token = os.environ.get("HERMES_X_BEARER_TOKEN", "")
    if not token or len(token) > 4096 or any(ord(char) < 33 or ord(char) > 126 for char in token):
        raise ValueError("Configure an entitled X app-only token or capture the post manually")
    record = fetch(post, token)
    entry = record.get("data") if isinstance(record, dict) else None
    if not isinstance(entry, dict) or entry.get("id") != post or not isinstance(entry.get("text"), str):
        raise RemoteUnavailable("Official X response has no matching public post")
    text = entry["text"]
    for entity in (entry.get("entities") or {}).get("urls", [])[:40]:
        if isinstance(entity, dict) and isinstance(entity.get("url"), str) and isinstance(entity.get("expanded_url"), str):
            text = text.replace(entity["url"], entity["expanded_url"])
    return axon.stage(SourceInput(kind=Kind.X, text=text, source_url=source), origin="official-x-public-post")
