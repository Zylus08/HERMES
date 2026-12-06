"""Read-only live pilot diagnostics and a manual browser handoff."""

from .adapters import ADAPTERS
from .candidate import match_job, select_resume
from .ingestion import detect, normalize
from .models import Availability, Role, Weights
from .security import MOCK_HOST
from .store import Store
from .resolver import resolve
from urllib.parse import urlsplit


def readiness(store: Store, raw_url: str, role: Role | None = None) -> dict:
    resolved = resolve(raw_url)
    if not resolved.official_url:
        return {"job": None, "resolution": resolved.model_dump(mode="json"),
                "handoff_url": resolved.url if resolved.state == "UNSUPPORTED" else None,
                "compatibility_review_required": True, "form_preparation": "BLOCKED", "automated_submission": "BLOCKED",
                "blocker": "Use an exact official applicant link or a registered, permissioned tenant capability"}
    url, key = normalize(resolved.official_url)
    platform = detect(url)
    host = urlsplit(url).hostname
    if host == MOCK_HOST or platform is None:
        raise ValueError("Pilot readiness requires a supported genuine public posting URL")
    job = ADAPTERS[platform].lookup(url)
    profile = store.profile()
    facts = profile.general_facts()
    resume = select_resume(profile, role) if role else None
    expected = {"name", "email"}
    handoff = job.apply_url or job.url if job.availability == Availability.ACTIVE else None
    if handoff is not None and normalize(handoff)[1] != key:
        handoff = None
    return {"job": job.model_dump(mode="json"), "resolution": resolved.model_dump(mode="json"), "candidate_readiness": {"profile_revision": profile.revision,
             "missing_basics": sorted(expected - facts.keys()), "requested_role": role, "resume_available": resume is not None},
            "compatibility": match_job(job, profile, Weights()).model_dump(mode="json"), "compatibility_review_required": True,
            "handoff_url": handoff, "form_preparation": "BLOCKED", "automated_submission": "BLOCKED",
            "blocker": "This public ATS path is read-only. Use manual handoff or a separately registered tenant capability."}
