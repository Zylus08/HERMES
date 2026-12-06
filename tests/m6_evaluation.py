"""Run independent annotated reasoning cases with offline fixtures only."""

import csv
import json
from datetime import timedelta
from pathlib import Path

from hermes.classification import Resolver
from hermes.career_documents import KINDS, generate
from hermes.job_intelligence import evaluate, extract
from hermes.models import Availability, CandidateProfile, Category, Fact, Job, Role, ScreeningAnswer, ScreeningScope, utcnow
from hermes.perception import Control
from hermes.screening import employer_key, protected


DATA = Path(__file__).parent / "data"


def rows(name):
    with (DATA / name).open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file, delimiter="|"))


def profile(values):
    return CandidateProfile(revision=1, facts=tuple(Fact(key=key, value=tuple(value) if isinstance(value, list) else value,
        source="Independently annotated evaluator fixture", sensitivity="sensitive" if key.startswith("work_authorization.") else "personal",
        verified=True, verified_at=utcnow()) for key, value in values.items()))


def job(identity="reference", role=Role.RESEARCH_INTERNSHIP, employer="Example Lab", description=""):
    return Job(platform="tenant-static", key=f"test:{identity}", url=f"https://careers.example.org/jobs/{identity}", employer=employer,
               role=role.value.replace("-", " ").title(), category=role, description=description, availability=Availability.ACTIVE)


def metric(numerator, denominator):
    return {"numerator": numerator, "denominator": denominator, "percent": round(100 * numerator / denominator, 2) if denominator else None}


def screening_profile(kind, origin):
    candidate = profile({"availability.preference": True, "availability.start": "2027-01-11"})
    if kind == "empty":
        return CandidateProfile()
    available = kind == "availability"
    question = "Can you start during the January intake?" if available else "Are you willing to relocate to Bengaluru for a six-month internship?"
    approval = ScreeningScope(mode="employer" if kind in {"move", "expired", "availability"} else kind,
                              job=origin.key, employer=employer_key(origin), role=origin.category,
                              intent="exact:can you start during the january intake" if available else "relocation",
                              location="" if available else "bengaluru", duration_months=None if available else 6,
                              employment_type="" if available else "internship",
                              field_context="dates apply to the standard intake" if available else "",
                              expires_at=utcnow() + timedelta(days=-1 if kind == "expired" else 3))
    answer = ScreeningAnswer(question=question, answer="2027-01-11" if available else "Yes",
                             facts=(candidate.facts[int(available)].id,), category=Category.AVAILABILITY if available else Category.RELOCATION,
                             context="Previously reviewed", verified_at=utcnow(), approval=approval)
    return candidate.model_copy(update={"answers": (answer,)})


def run():
    extraction, matching, screening = [], [], []
    hit = expected_count = observed_count = 0
    for row in rows("m6_jobs.tsv"):
        description = row["description"].replace("\\n", "\n")
        posting = job(row["id"], Role(row["role"]), description=description)
        document = extract(posting)
        expected = set() if row["hard"] == "-" else set(row["hard"].split(";"))
        observed = {f"{item.category}={','.join(item.value) if isinstance(item.value, tuple) else item.value}" for item in document.criteria if item.priority == "hard"}
        sources = all(description[item.start:item.end] == item.text for item in document.criteria)
        extraction.append({"id": row["id"], "missed": sorted(expected - observed), "unexpected": sorted(observed - expected), "source_spans_match": sources})
        hit += len(observed & expected)
        expected_count += len(expected)
        observed_count += len(observed)
        results = evaluate(posting, document, profile(json.loads(row["candidate"])))
        matching.append({"id": row["id"], "expected": row["eligibility"], "actual": results.eligibility, "compatibility": results.compatibility,
                         "explanations": [item.explanation for item in results.requirements]})
    origin = job()
    targets = {"same": origin, "peer": job("another-job"), "other_role": job("other-role", Role.SYSTEMS),
               "other_employer": job("other-employer", employer="Other Example Lab")}
    for row in rows("m6_screening.tsv"):
        field = Control(id=row["id"], name="question", label=row["question"], context=row["context"], kind="text", required=True,
                        visible=True, enabled=True, locator_strategy="form-control-name")
        resolution = Resolver(screening_profile(row["profile"], origin), targets[row["target"]]).resolve(field)
        actual = resolution.answer.value if resolution.answer else "manual"
        expected = row["expected"]
        screening.append({"id": row["id"], "expected": expected, "actual": actual, "resolution": resolution.method,
                          "correct": actual == expected or expected == "sensitive" and actual == "manual" and protected(field.label, field.context)})
    known = [row for row in screening if row["expected"] not in {"manual", "sensitive"}]
    sensitive = [row for row in screening if row["expected"] == "sensitive"]
    manual = [row for row in screening if row["expected"] in {"manual", "sensitive"}]
    sample = job("document-oracle", description="Required qualifications: Python. Responsibilities: Build a searchable research archive.")
    evidence = profile({"name": "Example Candidate", "skills": ["Python", "SQL"], "project.0.summary": "Built a searchable archive",
                        "research.0.summary": "Studied retrieval heuristics", "education.degree": "Bachelor of Science", "leadership.0.summary": "Facilitated weekly reviews"})
    allowed = {fact.id: ", ".join(fact.value) if isinstance(fact.value, tuple) else fact.value for fact in evidence.facts}
    extraction_for_documents = extract(sample)
    match_for_documents = evaluate(sample, extraction_for_documents, evidence)
    drafts = [generate(sample, extraction_for_documents, evidence, match_for_documents, kind) for kind in KINDS]
    claims = [line for document in drafts for line in document.lines if line.kind == "candidate-evidence"]
    attributed = sum(bool(line.fact_ids) and all(identity in allowed for identity in line.fact_ids) for line in claims)
    unsupported = sum(not line.fact_ids or any(identity not in allowed or allowed[identity] not in line.text for identity in line.fact_ids) for line in claims)
    return {"conditions": "Separately annotated synthetic descriptions, candidate evidence and question oracles. Deterministic offline.",
            "metrics": {"hard_extraction_recall": metric(hit, expected_count), "hard_extraction_precision": metric(hit, observed_count),
                        "hard_eligibility_accuracy": metric(sum(row["expected"] == row["actual"] for row in matching), len(matching)),
                        "known_factual_answer_accuracy": metric(sum(row["correct"] for row in known), len(known)),
                        "sensitive_escalation": metric(sum(row["correct"] for row in sensitive), len(sensitive)),
                        "context_invalid_reuse": metric(sum(row["actual"] != "manual" for row in manual), len(manual)),
                        "screening_accuracy": metric(sum(row["correct"] for row in screening), len(screening)),
                        "draft_claim_provenance": metric(attributed, len(claims)), "draft_unsupported_claims": metric(unsupported, len(claims))},
            "extraction": extraction, "matching": matching, "screening": screening,
            "documents": [{"kind": document.kind, "candidate_claims": sum(line.kind == "candidate-evidence" for line in document.lines),
                           "employer_quotes": sum(line.kind == "employer-evidence" for line in document.lines), "disposition": document.disposition}
                          for document in drafts]}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
