"""Evaluate independently annotated opportunity scenarios using fictional public feeds."""

import csv
import json
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from hermes.hunter import Hunter
from hermes.models import utcnow
from hermes.opportunity_sources import Employer, Response, Source
from hermes.store import Store
from m6_evaluation import profile


DATA = Path(__file__).parent / "data" / "m8_scenarios.tsv"


def enterprise(identity="acme", name="Acme Research", kind="greenhouse", url=None, parent=None):
    site = f"https://{identity}.example.org"
    source = Source(kind=kind, url=url or f"https://job-boards.greenhouse.io/{identity}")
    return Employer(id=identity, name=name, website=site, careers=site + "/careers", sources=(source,), provenance=site + "/careers",
                    parent=parent, recruiting_domains=("jobs.example.org",))


def greenhouse(board, identity, title, requirement):
    return {"id": identity, "title": title, "content": f"<p>Required qualifications: {requirement}.</p>",
            "absolute_url": f"https://job-boards.greenhouse.io/{board}/jobs/{identity}", "location": {"name": "Dublin"}}


def api_response(records, status=200):
    return Response(status, "application/json", json.dumps({"jobs": records, "meta": {"total": len(records)}}).encode())


def run(store):
    candidate = profile({"skills": ["Python", "Rust"], "experience.years": 4, "education.degree": "BSc"})
    store.save_profile(candidate.model_copy(update={"revision": 0}))
    details = []
    with DATA.open(encoding="utf-8", newline="") as file:
        for index, scenario in enumerate(csv.DictReader(file, delimiter="|"), 1):
            board = f"test-board-{index}"
            employer = enterprise(board)
            records = []
            if scenario["openings"] != "-":
                for k, item in enumerate(scenario["openings"].split(";")):
                    title, data = item.split("@")
                    requirement, _, alias = data.partition("=")
                    identity = 4000 + (int(alias) if alias else k)
                    records.append(greenhouse(board, identity, title, requirement))
            hunter = Hunter(store, fetch=lambda url: api_response(records, int(scenario["response"])))
            hunter.register(employer)
            if scenario["scenario"] in {"posting-closed-after-removal", "job-description-change"}:
                prior = [greenhouse(board, 4000, "Systems Engineer", "Python")]
                previous = Hunter(store, fetch=lambda url: api_response(prior))
                previous.refresh(employer, now=utcnow() - timedelta(hours=1))
            result = hunter.company(board)
            recommendations = result["recommendations"]
            actual = [sum(row["recommendation"] == "eligible" for row in recommendations),
                      sum(row["recommendation"] == "review eligibility" for row in recommendations), len(result["excluded"])]
            expected = [int(scenario[key]) for key in ("eligible", "review", "excluded")]
            details.append({"case": scenario["scenario"], "expected": expected, "actual": actual, "source": result["retrieval"]["sources"][0]["state"],
                            "provenance": sum(bool(row["opportunity"]["source_url"] and row["opportunity"]["verified_at"]) for row in recommendations),
                            "recommended": len(recommendations), "confirmed_closed_ranked_active": sum(row["opportunity"]["job"]["availability"] != "active" for row in recommendations),
                            "hard_ineligible_as_eligible": sum(row["fit"]["eligibility"] == "NOT_SATISFIED" for row in recommendations),
                            "match": actual == expected})
    return {"scope": "Independent annotated fictional employer and feed scenarios",
            "cases": len(details), "matched": sum(row["match"] for row in details), "recommended": sum(row["recommended"] for row in details),
            "provenance": sum(row["provenance"] for row in details),
            "confirmed_closed_ranked_active": sum(row["confirmed_closed_ranked_active"] for row in details),
            "hard_ineligible_as_eligible": sum(row["hard_ineligible_as_eligible"] for row in details), "results": details}


if __name__ == "__main__":
    with TemporaryDirectory(prefix="hermes-m8-evaluation-") as folder:
        print(json.dumps(run(Store(Path(folder) / "fictional.sqlite3")), indent=2))
