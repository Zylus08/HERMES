"""Evaluate separate annotated recruitment, association and deadline fixtures."""

import csv
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from hermes.mail_intelligence import Classification, Kind, Message, classify, deadlines
from hermes.sentinel import Target, associate
from m6_evaluation import job


DATA = Path(__file__).parent / "data"
RECEIVED = datetime(2026, 12, 6, 12, tzinfo=UTC)


def rows(name):
    with (DATA / name).open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source, delimiter="|"))


def ratio(count, total):
    return {"numerator": count, "denominator": total, "rate": round(count / total, 4) if total else None}


def run():
    prediction = []
    for index, row in enumerate(rows("m7_messages.tsv"), 1):
        assessed = classify(Message(id=f"case-{index}", thread=f"thread-{index}", received=RECEIVED, subject=row["subject"],
                                   body=row["body"].replace("\\n", "\n")))
        prediction.append({"case": index, "expected": row["expected"], "actual": assessed.category, "review": assessed.review})
    per_kind = {}
    for kind in Kind:
        correct = sum(row["expected"] == row["actual"] == kind for row in prediction)
        actual = sum(row["actual"] == kind for row in prediction)
        expected = sum(row["expected"] == kind for row in prediction)
        per_kind[kind] = {"f1": round(2 * correct / (actual + expected), 4) if actual + expected else 0, "actual": actual, "expected": expected, "correct": correct}
    associations = []
    targets = []
    for name, title, domain, identifier in (("one", "Software Engineer", "jobs.example.org", "APP-123"),
        ("two", "Senior Software Engineer", "jobs.example.org", "APP-456"), ("three", "Software Engineer", "other.example.org", "REF-934")):
        posting = job(name).model_copy(update={"role": title, "employer": "Other Employer" if name == "three" else "Example Employer"})
        targets.append(Target(id=name, job=posting, domains=(domain,), identifiers=(identifier,), submitted=RECEIVED - timedelta(days=2)))
    kinds = {"confirmation": Kind.CONFIRMATION, "interview": Kind.INTERVIEW, "reply": Kind.REPLY, "assessment": Kind.ASSESSMENT,
             "unknown": Kind.UNKNOWN, "suspicious": Kind.SUSPICIOUS, "other": Kind.OTHER}
    for index, row in enumerate(rows("m7_associations.tsv"), 1):
        mail = Classification(message_id=f"case-{index}", thread="test", received=RECEIVED - timedelta(days=5 if row["old"] == "1" else 0),
            subject=row["message"], sender=row["sender"], category=kinds[row["kind"]], role=None if row["role"] == "-" else row["role"], confidence=0.99,
            supporting_text="Independent association case", identifiers=() if row["reference"] == "-" else tuple(row["reference"].split(",")),
            auth_aligned=row["aligned"] == "1", forwarded=row["forwarded"] == "1")
        terms = set() if row["thread"] == "-" else {row["thread"]}
        result = associate(mail, targets, terms)
        associations.append({"case": index, "expected": row["expected"], "actual": result.app or "review", "reason": result.reason})
    timing = []
    for index, row in enumerate(rows("m7_deadlines.tsv"), 1):
        values = deadlines(row["description"], RECEIVED)
        actual, start = "none", "-"
        if values:
            [item] = values
            actual = "review" if item.uncertainty else item.due.isoformat().replace("+00:00", "Z") if item.due else str(item.date_only)
            start = str(item.starts_on) if item.starts_on else "-"
        explicit = row["expected"] not in {"review", "none"} and not any(word in row["description"] for word in ("within", "due in", "is in"))
        timing.append({"case": index, "expected": row["expected"], "actual": actual, "expected_start": row["start"], "actual_start": start,
                       "explicit": explicit, "match": actual == row["expected"] and start == row["start"]})
    confident = [row for row in associations if row["actual"] != "review"]
    positives = [row for row in associations if row["expected"] != "review"]
    explicit_cases = [row for row in timing if row["explicit"]]
    return {"scope": "Independent annotated fictional message, association and deadline cases, deterministic offline",
            "metrics": {"macro_f1": round(sum(row["f1"] for row in per_kind.values()) / len(per_kind), 4),
                "classified": ratio(sum(row["actual"] != Kind.UNKNOWN for row in prediction), len(prediction)),
                "classification_accuracy": ratio(sum(row["expected"] == row["actual"] for row in prediction), len(prediction)),
                "classification_escalation": ratio(sum(row["review"] for row in prediction), len(prediction)),
                "association_precision": ratio(sum(row["expected"] == row["actual"] for row in confident), len(confident)),
                "association_recall": ratio(sum(row["expected"] == row["actual"] for row in positives), len(positives)),
                "association_coverage": ratio(len(confident), len(associations)),
                "explicit_deadline_accuracy": ratio(sum(row["match"] for row in explicit_cases), len(explicit_cases)),
                "deadline_overall_accuracy": ratio(sum(row["match"] for row in timing), len(timing))},
            "per_category": per_kind, "classification": prediction, "association": associations, "deadlines": timing}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
