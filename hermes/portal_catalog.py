"""Recognize public portal layouts without granting browser permissions."""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit


@dataclass(frozen=True)
class Portal:
    family: str
    identity: str | None
    page: str


_PATTERNS = (
    ("workday", ("myworkdayjobs.com", "myworkdaysite.com"), r"/job/(?:[^/]+/)+[^/]*_([A-Za-z0-9-]+)(?:/apply)?/?$"),
    ("greenhouse", ("greenhouse.io",), r"/([^/]+/jobs/\d+)(?:/apply)?/?$"),
    ("lever", ("lever.co",), r"/([^/]+/[a-f0-9-]{36})(?:/apply)?/?$"),
    ("ashby", ("ashbyhq.com",), r"/([^/]+/[a-f0-9-]{36})(?:/application)?/?$"),
    ("smartrecruiters", ("smartrecruiters.com",), r"/([^/]+/\d+)(?:-[^/]+)?(?:/apply)?/?$"),
    ("workable", ("workable.com",), r"/j/([A-Za-z0-9]+)(?:/apply)?/?$"),
    ("icims", ("icims.com",), r"/jobs/(\d+)(?:/[^/]+)?(?:/(?:job|apply))?/?$"),
    ("successfactors", ("successfactors.com", "successfactors.eu", "sapsf.com", "sapsf.eu"), r"/job/(?:[^/]+/)*(\d+)/?$"),
    ("oracle-recruiting", ("oraclecloud.com",), r"/CandidateExperience/(?:[^/]+/)*job/(\d+)(?:/apply)?/?$"),
    ("taleo", ("taleo.net",), r"(?!)"),
    ("eightfold", ("eightfold.ai",), r"/(?:job|jobs|position|positions)/(\d+)(?:/[^/]+)?/?$"),
)


def recognize(url: str) -> Portal:
    part = urlsplit(url)
    host = part.hostname or ""
    path = part.path.rstrip("/")
    page = "application" if path.endswith(("/apply", "/application", "/job_app")) else "posting"
    if host == "docs.google.com" and path.startswith("/forms/"):
        match = re.fullmatch(r"/forms/(?:u/\d+/)?d/(?:e/)?([A-Za-z0-9_-]{6,200})/(?:viewform|formResponse)", path)
        return Portal("google-forms", f"google-forms:{match[1]}" if match else None, "application" if match else "landing")
    if host == "forms.gle":
        return Portal("google-forms", None, "redirect")
    for family, domains, pattern in _PATTERNS:
        if not any(host == domain or host.endswith("." + domain) for domain in domains):
            continue
        if family == "oracle-recruiting" and "/candidateexperience/" not in path.casefold():
            continue
        match = re.search(pattern, path, re.I)
        identity = match[1] if match else None
        if identity is None and family in {"taleo", "successfactors", "eightfold"}:
            parameter = {"taleo": "job", "successfactors": "jobId", "eightfold": "pid"}[family]
            values = parse_qs(part.query).get(parameter, [])
            if len(values) == 1 and re.fullmatch(r"[A-Za-z0-9_-]{1,60}", values[0]):
                identity = values[0]
        tenant = host
        if family == "workday":
            site = re.search(r"/([^/]+)/job/", path, re.I)
            tenant = f"{host}/{site[1]}" if site else host
        if family == "oracle-recruiting":
            site = re.search(r"/sites/([^/]+)/", path, re.I)
            tenant = f"{host}/{site[1]}" if site else host
        return Portal(family, f"{family}:{tenant}:{identity}" if identity else None, page if identity else "landing")
    return Portal("generic", None, "landing")
