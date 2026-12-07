"""Report field-level and route metrics over the frozen annotated extraction corpus."""

import json
from pathlib import Path

from test_m9 import evaluate_patterns


def measure(rows):
    fields = {}
    for field in ("employers", "roles", "links", "contacts"):
        retrieved = annotated = correct = cases = 0
        for row in rows:
            def identities(value):
                if field == "links":
                    return {(position, link) for position, links in enumerate(value) for link in links}
                return {(position, text) for position, text in enumerate(value) if text}

            gold = identities(row["expected"].get(field, []))
            actual = identities(row["actual"][field])
            retrieved += len(actual)
            annotated += len(gold)
            correct += len(actual & gold)
            cases += actual == gold
        fields[field] = {"matched": correct, "retrieved": retrieved, "annotated": annotated,
                         "precision": correct / retrieved if retrieved else None, "recall": correct / annotated if annotated else None,
                         "case_accuracy": cases / len(rows), "unsupported_observations": retrieved - correct}
    multiple = [row for row in rows if len(row["expected"]["route"]) > 1]
    return {"cases": len(rows), "fields": fields,
            "routing": {"exact": sum(row["actual"]["route"] == row["expected"]["route"] for row in rows), "total": len(rows)},
            "decomposition": {"exact_role_counts": sum(len(row["actual"]["route"]) == len(row["expected"]["route"]) for row in multiple),
                              "total": len(multiple)},
            "evidence": {"matching_offsets": sum(row["evidence_matches"] for row in rows), "total": len(rows)},
            "reviews": {"cases_escalated": sum(row["escalated"] for row in rows), "total": len(rows)}}


def main():
    results = evaluate_patterns()
    output = Path(__file__).resolve().parents[1] / "reports"
    summary = {"all": measure(results), "holdout": measure([row for row in results if row["holdout"]]),
               "development": measure([row for row in results if not row["holdout"]])}
    for name, payload in (("m9-extraction-results.json", results), ("m9-extraction-metrics.json", summary)):
        (output / name).write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
