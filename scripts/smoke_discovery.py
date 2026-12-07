"""Verify genuine, credentialless public listing reads without a profile or database."""

import json

from hermes.models import Availability, utcnow
from hermes.opportunity_sources import Employer, Source, list_openings


BOARDS = (
    ("greenhouse", "Greenhouse Software", "https://www.greenhouse.com", "https://www.greenhouse.com/careers/opportunities", "https://job-boards.greenhouse.io/greenhouse"),
    ("lever", "Safe Software", "https://www.safe.com", "https://www.safe.com/careers/", "https://jobs.lever.co/safe"),
    ("ashby", "Ashby", "https://www.ashbyhq.com", "https://www.ashbyhq.com/careers", "https://jobs.ashbyhq.com/ashby"),
    ("smartrecruiters", "SmartRecruiters", "https://www.smartrecruiters.com", "https://careers.smartrecruiters.com/SmartRecruiters", "https://careers.smartrecruiters.com/SmartRecruiters"),
)


def main() -> None:
    results = []
    for kind, name, website, careers, url in BOARDS:
        source = Source(kind=kind, url=url)
        employer = Employer(id=kind, name=name, website=website, careers=careers, provenance=careers, sources=(source,))
        result = list_openings(employer, source)
        active = [opening for opening in result.openings if opening.job.availability == Availability.ACTIVE]
        results.append({"connector": kind, "reviewed_board": url, "observed": result.status, "published": len(active), "complete": result.complete,
                        "sample": [{"posting": row.job.url, "source": row.source_url} for row in active[:1]]})
    print(json.dumps({"scope": "genuine public read only", "observed_at": utcnow().isoformat(), "candidate_data_used": False, "boards": results}, indent=2))


if __name__ == "__main__":
    main()
