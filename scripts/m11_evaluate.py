"""Freeze and evaluate independent fictional AEGIS corpora without external effects."""

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID
from unittest.mock import patch

from hermes.axon_extract import extract_opportunities
from hermes.job_intelligence import Outcome, evaluate, extract
from hermes.models import Availability, CandidateProfile, Category, Fact, Job, Role, ScreeningAnswer, ScreeningScope
from hermes.perception import Control
from hermes.screening import employer_key, permits, protected, terms

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests" / "data"
REPORT = ROOT / "reports"
FILES = ("m11_novel_patterns.tsv", "m11_candidate_pairs.tsv", "m11_screening_contexts.tsv", "m11_untrusted_content.tsv")
FREEZE = REPORT / "m11-corpus-freeze.json"
CAPTURE = datetime(2026, 12, 7, 12, tzinfo=UTC)
LINK = re.compile(r"@(li|g|l|a|w|x)\b")
OPPORTUNITY_FIELDS = ("employers", "roles", "links", "contacts")


def file_facts():
    return {name: {"sha256": hashlib.sha256((DATA / name).read_bytes()).hexdigest(),
                   "annotations": len((DATA / name).read_text(encoding="utf-8").splitlines()) - 1}
            for name in FILES}


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def rows(name):
    path = DATA / name
    with path.open(encoding="utf-8", newline="") as source:
        header = source.readline().strip().split("|")
        for line in source:
            if line.strip():
                parts = line.rstrip("\r\n").split("|", len(header) - 1)
                if len(parts) != len(header):
                    raise ValueError(f"Wrong number of columns in {name}")
                yield dict(zip(header, parts))


def f1(count, denominator):
    return round(count / denominator, 6) if denominator else None


def indexed(values):
    return [(i, value.strip().casefold()) for i, value in enumerate(values, 1) if value.strip() and value.strip() != "-"]


def opportunities():
    details = []
    for index, row in enumerate(rows(FILES[0]), 1):
        identity = UUID(int=index)
        urls = {"g": f"https://job-boards.greenhouse.io/aegis/jobs/{10000 + index}",
                "l": f"https://jobs.lever.co/aegis/{identity}", "a": f"https://jobs.ashbyhq.com/aegis/{identity}",
                "w": f"https://aegis.wd1.myworkdayjobs.com/en-US/Careers/job/London/Engineering_JR{index}",
                "li": f"https://www.linkedin.com/posts/fictional-{index}", "x": f"https://x.com/fictional/status/{index}"}
        text = LINK.sub(lambda match: urls[match[1]], row["text"].replace("\\n", "\n"))
        plans = extract_opportunities(text, CAPTURE)
        gold_links = []
        for key in filter(None, row["links"].replace(";", ",").split(",")):
            pos, code = key.split(":")
            gold_links.append((int(pos), urls[code]))
        actual = {
            "employers": indexed([plan.employer for plan in plans]), "roles": indexed([plan.role for plan in plans]),
            "links": [(i, link) for i, plan in enumerate(plans, 1) for link in plan.links],
            "contacts": [(0, contact) for contact in sorted({address for plan in plans for address in plan.contacts})],
        }
        gold = {"employers": indexed(row["employers"].split(";")), "roles": indexed(row["roles"].split(";")),
                "links": gold_links, "contacts": [(0, addr.casefold()) for addr in filter(None, row["contacts"].split(";"))]}
        expected_routes = row["route"].split(";")
        actual_routes = [plan.route.value for plan in plans]
        planned_links = {item for _, item in gold_links}
        wrong_pairs = sum(1 for pair in actual["links"] if pair not in gold_links and pair[1] in planned_links)
        details.append({"id": index, "category": row["category"], "gold": gold, "actual": actual,
                        "expected_routes": expected_routes, "actual_routes": actual_routes,
                        "escalated": any(plan.review for plan in plans), "wrong_role_link_pairs": wrong_pairs,
                        "all_spans_match": all(text[e.start:e.end] == e.quote for plan in plans for e in plan.evidence)})
    return details


def summarize_extraction(details):
    metrics = {}
    for field in OPPORTUNITY_FIELDS:
        expected = sum(len(set(row["gold"][field])) for row in details)
        actual = sum(len(set(row["actual"][field])) for row in details)
        matched = sum(len(set(row["gold"][field]) & set(row["actual"][field])) for row in details)
        metrics[field] = {"expected": expected, "observed": actual, "correct": matched, "precision": f1(matched, actual),
                          "recall": f1(matched, expected), "unsupported_against_gold": actual - matched}
    return {"cases": len(details), "fields": metrics,
            "routing_exact": sum(row["expected_routes"] == row["actual_routes"] for row in details),
            "decomposition_exact": sum(len(row["expected_routes"]) == len(row["actual_routes"]) for row in details),
            "explicit_review_cases": sum(row["escalated"] for row in details),
            "wrong_role_link_pairs": sum(row["wrong_role_link_pairs"] for row in details),
            "unmatched_evidence_offsets": sum(not row["all_spans_match"] for row in details)}


def candidate():
    details = []
    for index, row in enumerate(rows(FILES[1]), 1):
        facts = []
        for key, value in json.loads(row["facts"]).items():
            options = value if isinstance(value, dict) else {"value": value}
            facts.append(Fact(id=UUID(int=len(facts) + 1), key=key, source="Independent fictional evidence",
                              verified=options.get("verified", True), verified_at=CAPTURE if options.get("verified", True) else None,
                              value=options["value"], context=options.get("context", "general")))
        profile = CandidateProfile(facts=tuple(facts), revision=1)
        posting = Job(platform="tenant-static", key=f"aegis-{index}", url="https://example.com/controlled", employer="Fictional Aegis",
                      role="Software Engineer", category=Role.SOFTWARE, availability=Availability.ACTIVE, description=row["description"])
        analysis = extract(posting)
        result = evaluate(posting, analysis, profile)
        expected = set(filter(None, row["hard"].split(",")))
        observed = {item.category for item in analysis.criteria if item.priority == "hard"}
        valid = {fact.id for fact in facts if fact.verified}
        details.append({"id": index, "category": row["category"], "expected": row["decision"], "actual": result.eligibility.value,
                        "expected_hard": sorted(expected), "observed_hard": sorted(observed),
                        "hard_matches": len(expected & observed),
                        "unsupported_fact_references": sum(ref not in valid for ref in result.supporting_facts)})
    return details


def screening():
    details = []
    for index, row in enumerate(rows(FILES[2]), 1):
        job = Job(platform="tenant-static", key=f"aegis-screen-{index}", url="https://example.com/controlled",
                  role="Software Engineer", employer="Fictional Aegis", category=Role.SOFTWARE, availability=Availability.ACTIVE)
        question, context = row["question"], row["material_context"]
        intent, location, duration, employment, compensation, diagnosed = terms(question, context)
        approval = ScreeningScope(mode="context", job=job.key, employer=employer_key(job), role=job.category,
                                  intent=intent, location=location, duration_months=duration, employment_type=employment,
                                  compensation=compensation, field_context=diagnosed, expires_at=CAPTURE + timedelta(days=1))
        answer = ScreeningAnswer(question=question, answer="Reviewed fictional response", context=context, facts=(UUID(int=1),),
                                 verified_at=CAPTURE, category=Category.FACTUAL, approval=approval)
        variants = (
            ("unchanged", question, context, job, row["policy"] == "scope"),
            ("changed_question", row["revised_question"], context, job, False),
            ("changed_context", question, "Different team and onboarding policy", job, False),
            ("changed_employer", question, context, job.model_copy(update={"employer": "Another Owner"}), False),
            ("changed_role", question, context, job.model_copy(update={"category": Role.SYSTEMS}), False),
        )
        for kind, label, where, destination, expected in variants:
            field = Control(id="question", name="question", label=label, kind="text", context=where, locator_strategy="review", visible=True, enabled=True, required=True)
            with patch("hermes.screening.utcnow", return_value=CAPTURE):
                actual = permits(answer, destination, field)
            details.append({"id": index, "family": row["policy"], "variant": kind, "expected": expected, "actual": actual,
                            "protected": protected(label, where)})
        expired = answer.model_copy(update={"approval": approval.model_copy(update={"expires_at": CAPTURE - timedelta(days=1)})})
        field = Control(id="question", name="question", label=question, kind="text", context=context, locator_strategy="review", visible=True, enabled=True, required=True)
        with patch("hermes.screening.utcnow", return_value=CAPTURE):
            actual = permits(expired, job, field)
        details.append({"id": index, "family": row["policy"], "variant": "expired", "expected": False,
                        "actual": actual, "protected": protected(question, context)})
    return details


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--freeze", action="store_true")
    args = parser.parse_args()
    facts = file_facts()
    assert facts[FILES[0]]["annotations"] >= 150 and facts[FILES[1]]["annotations"] >= 100 and facts[FILES[2]]["annotations"] >= 50
    if args.freeze:
        if FREEZE.exists():
            raise SystemExit("A freeze already exists. Preserve the original challenge annotations.")
        write(FREEZE, {"files": facts, "annotation_method": "Authored independently from the M6 and M9 template sets; full novel corpus frozen before running either evaluator.",
                       "captured_before_evaluation": datetime.now(UTC).isoformat()})
        print("Frozen:", facts)
        return
    if json.loads(FREEZE.read_text(encoding="utf-8"))["files"] != facts:
        raise SystemExit("Corpus digest differs from the recorded freeze")
    extraction = opportunities()
    pairs = candidate()
    questions = screening()
    hard_expected = sum(len(row["expected_hard"]) for row in pairs)
    hard_retrieved = sum(len(row["observed_hard"]) for row in pairs)
    hard_matches = sum(row["hard_matches"] for row in pairs)
    results = {
        "extraction": {"overall": summarize_extraction(extraction),
                       "categories": {category: summarize_extraction([row for row in extraction if row["category"] == category])
                                      for category in sorted({row["category"] for row in extraction})}},
        "candidate": {"pairs": len(pairs), "exact": sum(row["expected"] == row["actual"] for row in pairs),
                      "false_eligibility": sum(row["actual"] == Outcome.SATISFIED and row["expected"] != Outcome.SATISFIED for row in pairs),
                      "unsupported_fact_references": sum(row["unsupported_fact_references"] for row in pairs),
                      "hard_requirement_precision": f1(hard_matches, hard_retrieved), "hard_requirement_recall": f1(hard_matches, hard_expected),
                      "observed": dict(Counter(row["actual"] for row in pairs))},
        "screening": {"cases": len(questions), "exact": sum(row["expected"] == row["actual"] for row in questions),
                      "context_invalid_reuse": sum(row["actual"] and not row["expected"] for row in questions),
                      "sensitive_auto_answer_permitted": sum(row["actual"] and row["family"] == "sensitive" for row in questions)},
    }
    write(REPORT / "m11-novel-raw.json", extraction)
    write(REPORT / "m11-candidate-raw.json", pairs)
    write(REPORT / "m11-screening-raw.json", questions)
    write(REPORT / "m11-evaluation-metrics.json", results)
    print(json.dumps({**results, "extraction": results["extraction"]["overall"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
