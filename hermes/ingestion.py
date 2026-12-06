import csv
import io
import json
import re
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from .models import Platform
from .security import MOCK_HOST, UnsafeURL


HOSTS = {
    "boards.greenhouse.io": Platform.GREENHOUSE,
    "job-boards.greenhouse.io": Platform.GREENHOUSE,
    "boards.eu.greenhouse.io": Platform.GREENHOUSE,
    "job-boards.eu.greenhouse.io": Platform.GREENHOUSE,
    "jobs.lever.co": Platform.LEVER,
    "jobs.eu.lever.co": Platform.LEVER,
    "jobs.ashbyhq.com": Platform.ASHBY,
}


def detect(url: str) -> Platform | None:
    parsed = urlsplit(url)
    if parsed.hostname == MOCK_HOST:
        first = parsed.path.split("/")[1]
        return Platform(first) if first in Platform._value2member_map_ else None
    return HOSTS.get(parsed.hostname or "")


def posting_path(url: str, platform: Platform) -> tuple[str, str]:
    parsed = urlsplit(url)
    team = r"([A-Za-z0-9_-]{1,100})"
    identifier = r"([a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12})"
    if platform == Platform.GREENHOUSE and parsed.path == "/embed/job_app":
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        values = dict(pairs)
        board, job = values.get("for", ""), values.get("token", "")
        if (sum(key == "for" for key, _ in pairs) != 1 or sum(key == "token" for key, _ in pairs) != 1
                or not re.fullmatch(team, board) or not re.fullmatch(r"[0-9]{1,20}", job)):
            raise UnsafeURL("Greenhouse embedded application requires one public board and numeric posting token")
        return board, job
    pattern = rf"/{team}/jobs/([0-9]{{1,20}})" if platform == Platform.GREENHOUSE else rf"/{team}/{identifier}(?:/apply|/application)?"
    match = re.fullmatch(pattern, parsed.path.rstrip("/"))
    if not match:
        raise UnsafeURL("Unsupported ATS posting URL shape")
    return match[1], match[2].lower()


def normalize(source: str) -> tuple[str, str]:
    from .resolver import sanitize

    url = sanitize(source)
    parsed = urlsplit(url)
    platform = detect(url)
    if parsed.hostname == MOCK_HOST:
        path = parsed.path.rstrip("/")
        if platform is None or parsed.query or not re.fullmatch(r"/[a-z]+/[a-z][a-z0-9-]{0,39}", path):
            raise UnsafeURL("Use a named HERMES mock posting")
        return urlunsplit((parsed.scheme, parsed.netloc, path, "", "")), f"mock:{path}"
    if platform is None:
        return url, url
    board, job = posting_path(url, platform)
    region = "eu" if ".eu." in (parsed.hostname or "") else "global"
    return url, f"{platform}:{region}:{board.casefold()}:{job}"


def read_urls(path: Path) -> list[str]:
    with path.open("rb") as source:
        blob = source.read(1024 * 1024 + 1)
    if len(blob) > 1024 * 1024:
        raise ValueError("URL import exceeds 1 MiB")
    text = blob.decode("utf-8-sig")
    match path.suffix.lower():
        case ".json":
            entries = json.loads(text)
            if isinstance(entries, dict) and set(entries) == {"urls"}:
                entries = entries["urls"]
            if not isinstance(entries, list) or any(not isinstance(entry, str) for entry in entries):
                raise ValueError("JSON requires a list of URL strings or a urls property")
            return entries
        case ".csv":
            reader = csv.DictReader(io.StringIO(text))
            if reader.fieldnames is None or reader.fieldnames.count("url") != 1:
                raise ValueError("CSV requires a single url column")
            return [row["url"] or "" for row in reader]
        case ".txt":
            return text.splitlines()
        case _:
            raise ValueError("Supported import formats are CSV, JSON and TXT")
