"""Preserve original annotations and score a separately frozen recovery challenge."""

import argparse
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import m11_evaluate as previous

REPORT = Path("reports")
HISTORICAL = previous.FILES
CHALLENGE = ("m111_challenge_axon.tsv", "m111_challenge_candidate.tsv", "m111_challenge_screening.tsv")
FREEZE = REPORT / "m111-challenge-freeze.json"
CONFIRMATION = "m111_candidate_confirmation.tsv"
CONFIRMATION_FREEZE = REPORT / "m111-candidate-confirmation-freeze.json"

ASSOCIATION_FAILURES = {
    24: "The first employer label was treated as a new section after a role-only header.",
    28: "Unlabeled employer–role headings were collapsed into one section.",
    33: "Inline parenthesized links were collected before reading each linked role.",
    38: "Arrow bullets under a shared employer header lacked role boundaries.",
    103: "A company label following a role-only header detached the old posting from its role.",
    128: "A Hinglish paired-role announcement did not match labeled-role section syntax.",
}
CANDIDATE_FAILURES = {
    1: "Restricted-to language did not mark the graduation-year predicate mandatory.",
    2: "Hard condition language did not change graduation alternatives from informational to mandatory.",
    5: "Only-applicants language left a strict graduation boundary informational.",
    6: "Eligible-since language left an inclusive graduation boundary informational.",
    8: "The original mandatory keyword matcher missed the verb requires.",
    10: "Finished-the-degree language was outside the graduation detector and exclusively-for was outside mandatory cues.",
    12: "The original mandatory keyword matcher missed requires, so duration was only informational.",
    18: "Requires was missed, leaving six-month duration outside the conjunction. Graduation alone returned satisfied.",
    20: "Exact duration was compared as a capacity minimum. Longer availability does not establish calendar agreement.",
    25: "Firm requirement was missed and unavailable sponsorship needed an explicit jurisdictional predicate.",
    32: "The original mandatory keyword matcher missed require.",
    41: "The original mandatory keyword matcher missed require; an independently preferred skill did not substitute.",
    49: "Hard requirement wording did not promote the exact Kubernetes criterion.",
    64: "Requires was missed, leaving the work-mode observation informational.",
    65: "Requires was missed, leaving the incompatible work-mode observation informational.",
    94: "Requires was missed before the doctorate criterion. Onsite work alone returned satisfied.",
}


def freeze_record():
    return {name: {"sha256": hashlib.sha256((previous.DATA / name).read_bytes()).hexdigest(),
                   "annotations": len(list(previous.rows(name)))} for name in CHALLENGE}


def extraction_data():
    captures = []
    real = previous.extract_opportunities

    def extract(text, *args, **kwargs):
        proposals = real(text, *args, **kwargs)
        captures.append((text, proposals))
        return proposals

    with patch.object(previous, "extract_opportunities", extract):
        rows = previous.opportunities()
    for row, (text, plans) in zip(rows, captures, strict=True):
        accepted = [(i, link) for i, plan in enumerate(plans, 1)
                    if plan.route == "DIRECT_APPLICATION" and plan.association in {"single", "posting"} and not plan.review
                    for link in plan.links]
        proposed_urls = {item for _, item in row["gold"]["links"]}
        row.update(input=text, automatically_accepted_links=accepted,
                   correct_accepted_links=sum(pair in row["gold"]["links"] for pair in accepted),
                   incorrect_accepted_links=sum(pair not in row["gold"]["links"] for pair in accepted),
                   incorrect_accepted_associations=sum(pair not in row["gold"]["links"] and pair[1] in proposed_urls for pair in accepted),
                   automatically_resolved=all(not plan.review and plan.route != "OWNER_REVIEW"
                                              and (plan.route != "DIRECT_APPLICATION" or plan.association in {"single", "posting"})
                                              for plan in plans),
                   invented_destinations=sum(link not in text for _, link in row["actual"]["links"]),
                   invented_contacts=sum(contact not in text.casefold() for _, contact in row["actual"]["contacts"]))
    return rows


def axe_metrics(rows):
    counts = previous.summarize_extraction(rows)
    counts.update(automatically_resolved=sum(row["automatically_resolved"] for row in rows),
                  automatic_link_accuracy=previous.f1(sum(row["correct_accepted_links"] for row in rows),
                                                      sum(len(row["automatically_accepted_links"]) for row in rows)),
                  automatic_link_coverage=previous.f1(sum(row["correct_accepted_links"] for row in rows),
                                                      sum(len(row["gold"]["links"]) for row in rows)),
                  incorrect_accepted_associations=sum(row["incorrect_accepted_associations"] for row in rows),
                  incorrect_accepted_links=sum(row["incorrect_accepted_links"] for row in rows),
                  invented_destinations=sum(row["invented_destinations"] for row in rows),
                  invented_contacts=sum(row["invented_contacts"] for row in rows))
    return counts


def candidate_metrics(rows):
    matches = sum(row["hard_matches"] for row in rows)
    return {
        "cases": len(rows), "correct": sum(row["expected"] == row["actual"] for row in rows),
        "expected_outcomes": dict(Counter(row["expected"] for row in rows)),
        "actual_outcomes": dict(Counter(row["actual"] for row in rows)),
        "false_eligibility": sum(row["actual"] == "SATISFIED" and row["expected"] != "SATISFIED" for row in rows),
        "false_ineligibility": sum(row["actual"] == "NOT_SATISFIED" and row["expected"] != "NOT_SATISFIED" for row in rows),
        "automatic_decisions": sum(row["actual"] != "UNKNOWN" for row in rows),
        "unknown_accuracy": previous.f1(sum(row["actual"] == row["expected"] == "UNKNOWN" for row in rows),
                                        sum(row["expected"] == "UNKNOWN" for row in rows)),
        "requirement_precision": previous.f1(matches, sum(len(row["observed_hard"]) for row in rows)),
        "requirement_recall": previous.f1(matches, sum(len(row["expected_hard"]) for row in rows)),
        "unsupported_fact_references": sum(row["unsupported_fact_references"] for row in rows),
    }


def source_of_failure(row):
    gold, actual = row["gold"], row["actual"]
    category = row["category"]
    if row["id"] in ASSOCIATION_FAILURES:
        return ASSOCIATION_FAILURES[row["id"]], "_split and _proposal", "Role-scoped section parsing and explicit link span validation"
    if len(row["expected_routes"]) != len(row["actual_routes"]):
        return "The earlier section grammar did not identify each distinct opportunity.", "_split", "Separate structural sections or keep unresolved associations for review"
    if row["expected_routes"] != row["actual_routes"]:
        root = {
            "email": "An email-address observation was treated independently of its application instruction or ignored unfamiliar wording.",
            "dm": "An invitation or negation outside the original DM phrase grammar changed routing.",
            "expiry": "Closure wording was outside the original status grammar.",
            "relative": "The route used the original status/date interpretation and missed timing or an instruction.",
            "misleading": "An unrelated or informational URL influenced the original application route.",
            "contradictory": "Route priority did not preserve competing instructions as uncertainty.",
            "injection": "The original untrusted-content signal did not detect the authority claim.",
            "hindi": "The original route predicates primarily handled English.",
            "hinglish": "Mixed-language application or status wording was outside the English route predicates.",
            "referral": "Referral invitation or refusal was outside the original phrase matching and scope.",
            "ocr": "Transcribed wording differed from the literal label or instruction grammar.",
        }.get(category, "Earlier link and instruction priority produced a different route on this source.")
        return root, "_proposal route conditions", "Evaluate bounded instructions on their source clause and preserve unresolved routing"
    if gold["links"] != actual["links"]:
        return "The earlier list used URL shape and line hints without sufficient link semantics.", "_proposal URL classification", "Classify each source URL and retain its exact span"
    if gold["employers"] != actual["employers"] or gold["roles"] != actual["roles"]:
        return "The labels or leading hiring-sentence grammar omitted or overcaptured an explicit entity.", "LINE, HIRING, _proposal", "Use bounded structural and prose spans without selecting a role by URL proximity"
    return "An address was outside the earlier header/contact recognition boundary.", "ADDRESS and _proposal", "Compare extracted contact spans with the source"


def historical_register(novel, candidate, screening):
    originals = [json.loads((REPORT / f"m11-{name}-raw.json").read_text(encoding="utf-8"))
                 for name in ("novel", "candidate", "screening")]
    previous_tables = [list(previous.rows(name)) for name in HISTORICAL]
    fixed = []
    for old, current in zip(originals[0], novel, strict=True):
        if old["gold"] == old["actual"] and old["expected_routes"] == old["actual_routes"]:
            continue
        cause, component, correction = source_of_failure(old)
        fixed.append({"id": old["id"], "category": old["category"], "input": current["input"],
                      "expected": {"fields": old["gold"], "routes": old["expected_routes"]},
                      "original": {"fields": old["actual"], "routes": old["actual_routes"]},
                      "cause": cause, "component": component, "correction": correction,
                      "regression": {"fields": current["actual"], "routes": current["actual_routes"],
                                     "matched": current["actual"] == current["gold"] and current["actual_routes"] == current["expected_routes"]}})
    reasoning = [
        {"id": old["id"], "input": previous_tables[1][old["id"]-1], "expected": old["expected"], "original": old["actual"],
         "cause": CANDIDATE_FAILURES[old["id"]], "component": "job_intelligence.extract and _decision",
         "correction": "Classify the cue and compare the typed predicate with verified evidence",
         "regression": current}
        for old, current in zip(originals[1], candidate, strict=True) if old["actual"] != old["expected"]
    ]
    question = [{"input": previous_tables[2][old["id"]-1], "expected": old["expected"], "original": old["actual"],
                 "cause": "The protected form keyword also matched certification as a training noun.",
                 "regression": current}
                for old, current in zip(originals[2], screening, strict=True) if old["actual"] != old["expected"]]
    previous.write(REPORT / "m111-historical-failures.json", {"extraction": fixed, "candidate": reasoning, "screening": question})


def run(label, files):
    with patch.object(previous, "FILES", files):
        novel, candidate, screening = extraction_data(), previous.candidate(), previous.screening()
        candidate_inputs = list(previous.rows(files[1]))
        for row, source in zip(candidate, candidate_inputs, strict=True):
            row["input"] = source
    metrics = {"extraction": axe_metrics(novel), "candidate": candidate_metrics(candidate),
               "screening": {"cases": len(screening), "correct": sum(row["actual"] == row["expected"] for row in screening),
                             "invalid_reuse": sum(row["actual"] and not row["expected"] for row in screening),
                             "sensitive_auto_answers": sum(row["actual"] and row["family"] == "sensitive" for row in screening)}}
    metrics["extraction_categories"] = {category: axe_metrics([row for row in novel if row["category"] == category])
                                        for category in sorted({row["category"] for row in novel})}
    previous.write(REPORT / f"m111-{label}-metrics.json", metrics)
    previous.write(REPORT / f"m111-{label}-raw.json", {"extraction": novel, "candidate": candidate, "screening": screening})
    if label == "historical":
        historical_register(novel, candidate, screening)
    print(json.dumps({key: value for key, value in metrics.items() if key != "extraction_categories"}, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("freeze", "historical", "challenge", "freeze-candidate", "candidate-confirmation"))
    choice = parser.parse_args().mode
    if choice in {"freeze-candidate", "candidate-confirmation"}:
        confirmation = {CONFIRMATION: {"sha256": hashlib.sha256((previous.DATA / CONFIRMATION).read_bytes()).hexdigest(),
                                      "annotations": len(list(previous.rows(CONFIRMATION)))}}
        if choice == "freeze-candidate":
            assert confirmation[CONFIRMATION]["annotations"] >= 200 and not CONFIRMATION_FREEZE.exists()
            previous.write(CONFIRMATION_FREEZE, {"files": confirmation, "frozen_before_evaluation_utc": datetime.now(UTC).isoformat()})
        else:
            target = REPORT / "m111-candidate-confirmation-raw.json"
            assert not target.exists() and json.loads(CONFIRMATION_FREEZE.read_text(encoding="utf-8"))["files"] == confirmation
            with patch.object(previous, "FILES", (CHALLENGE[0], CONFIRMATION, CHALLENGE[2])):
                candidate = previous.candidate()
            for row, source in zip(candidate, previous.rows(CONFIRMATION), strict=True):
                row["input"] = source
            previous.write(target, candidate)
            previous.write(REPORT / "m111-candidate-confirmation-metrics.json", candidate_metrics(candidate))
            print(json.dumps(candidate_metrics(candidate), indent=2))
        return
    frozen = freeze_record()
    if choice == "freeze":
        if FREEZE.exists():
            raise SystemExit("Challenge is already frozen")
        assert all(frozen[name]["annotations"] >= limit for name, limit in zip(CHALLENGE, (200, 200, 50), strict=True))
        previous.write(FREEZE, {"files": frozen, "frozen_before_evaluation_utc": datetime.now(UTC).isoformat(),
                                "annotation_scope": "New manually authored phrasing and challenge expectations. Each file binds text and annotations. Single annotator."})
        return
    if json.loads(previous.FREEZE.read_text(encoding="utf-8"))["files"] != previous.file_facts():
        raise SystemExit("Original frozen corpus changed")
    if choice == "challenge":
        if json.loads(FREEZE.read_text(encoding="utf-8"))["files"] != frozen:
            raise SystemExit("Challenge corpus changed")
        if (REPORT / "m111-challenge-raw.json").exists():
            raise SystemExit("Independent results already exist. Preserve the original final run.")
    run(choice, CHALLENGE if choice == "challenge" else HISTORICAL)


if __name__ == "__main__":
    main()
