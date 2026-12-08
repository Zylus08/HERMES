"""Assemble the recovery acceptance matrix from collected evidence."""

from collections import Counter
from pathlib import Path
import argparse
import hashlib
import json
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports"
BASE = "246afa74ccb380a725fd4a546f92002bdf17ebf6"


def read(name):
    return json.loads((REPORT / name).read_text(encoding="utf-8-sig"))


def save(name, payload):
    (REPORT / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def statuses(transcript):
    text = (REPORT / transcript).read_text(encoding="utf-8-sig")
    return dict(re.findall(r"(?m)^(tests/.*?)\s+(PASSED|FAILED|SKIPPED|ERROR|XFAIL|XPASS)\s+\[", text))


def verify_freezes():
    files = {}
    for name in ("m11-corpus-freeze.json", "m111-challenge-freeze.json", "m111-candidate-confirmation-freeze.json"):
        files.update(read(name)["files"])
    for name, info in files.items():
        path = ROOT / "tests/data" / name
        assert hashlib.sha256(path.read_bytes()).hexdigest() == info["sha256"], f"Changed frozen file: {name}"
    return len(files)


def assemble():
    baseline = statuses("m111-baseline-python.txt")
    final = statuses("m111-final-regression.txt")
    preserved = len(set(baseline) & set(final))
    assert len(baseline) == 186 and preserved == len(baseline)
    full_pass = all(outcome == "PASSED" for outcome in final.values())
    evidence = {
        "baseline_commit": BASE, "baseline": dict(Counter(baseline.values())), "final": dict(Counter(final.values())),
        "preserved": preserved, "missing": sorted(set(baseline) - set(final)),
        "new": sorted(set(final) - set(baseline)), "frozen_files_verified": verify_freezes()
    }
    save("m111-regression-identities.json", evidence)

    extraction = read("m111-challenge-metrics.json")
    screen = extraction["screening"]
    axon = extraction["extraction"]
    candidate = read("m111-candidate-confirmation-metrics.json")
    axe_ok = (axon["fields"]["links"]["precision"] >= .98 and axon["fields"]["links"]["recall"] >= .95
              and axon["fields"]["employers"]["precision"] >= .95 and axon["routing_exact"] / axon["cases"] >= .95
              and not any(axon[field] for field in ("incorrect_accepted_associations","invented_destinations","invented_contacts")))
    candidate_ok = (candidate["correct"] / candidate["cases"] >= .95 and not candidate["false_eligibility"]
                    and not candidate["unsupported_fact_references"] and screen["correct"] / screen["cases"] >= .99
                    and not screen["invalid_reuse"] and not screen["sensitive_auto_answers"])
    size = "1600"
    old = read("m111-performance-before.json")["runs"][size]
    iso = read("m111-performance-isolated.json")["runs"][size]
    concurrency = ("background-tasks","discovery","browser-communication")
    simultaneous = {name: read(f"m111-performance-{name}.json")["runs"][size] for name in concurrency}
    perf_ok = iso["latency"]["/api/applications"]["p95_ms"] <= 1000 and all(
        values["latency"]["/api/applications"]["p95_ms"] <= 2000
        and values["latency"]["/api/opportunities"]["p95_ms"] <= 2000
        and not values["task_failures"] and bool(values["background_operations"]) for values in simultaneous.values()
    )
    previous = old["latency"]["/api/applications"]["p95_ms"]
    corrected = iso["latency"]["/api/applications"]["p95_ms"]
    save("m111-performance-comparison.json", {
        "records": int(size), "historical_original_overlapping_p95_ms": 89625.0,
        "before_isolated": old["latency"], "after_isolated": iso["latency"],
        "same_snapshot_p95_reduction_percent": round((previous-corrected)/previous*100, 3),
        "same_snapshot_p95_speedup": round(previous/corrected, 3),
        "concurrent_1600": simultaneous, "latency_thresholds_observed": perf_ok,
    })
    soak = read("m111-soak.json")
    soak_pass = soak["actual_seconds"] >= 1800 and soak["failure_count"] == 0 and soak["integrity_check"] == "ok"
    privacy = final.get("tests/test_m111_privacy.py::test_fileless_ocr_worker_interrupted_before_end_of_input") == "PASSED"
    restore = final.get("tests/test_m111_privacy.py::test_wal_snapshot_preserves_expired_approval_audit_and_ambiguous_admission") == "PASSED"
    update = {
        "M11-G13": ("PASS" if axe_ok else "FAIL", "M111-G03"),
        "M11-G14": ("PASS" if candidate_ok else "FAIL", "M111-G05"),
        "M11-G15": ("PARTIAL", "M111-G08"), "M11-G16": ("PARTIAL", "M111-G09"),
        "M11-G17": ("PARTIAL", "M111-G09"), "M11-G18": ("PARTIAL", "M111-G07"),
        "M11-G19": ("PARTIAL", "M111-G10"),
        "M11-G20": ("PARTIAL" if perf_ok else "FAIL", "M111-G06"),
        "M11-G21": ("PASS" if soak_pass else "FAIL", "M111-G11"),
        "M11-G23": ("PARTIAL", "M111-G10"),
        "M11-G25": ("PASS" if restore else "PARTIAL", "M111-G10"),
        "M11-G27": ("PASS" if full_pass else "FAIL", "M111-G12"),
        "M11-G28": ("FAIL", "M111-G13"),
    }
    matrix = json.loads(subprocess.check_output(["git","show", BASE + ":reports/acceptance.json"],cwd=ROOT).decode("utf-8"))
    assert len(matrix["gates"]) == 210
    for item in matrix["gates"]:
        if item["id"] in update:
            status, recertification = update[item["id"]]
            item["m11_historical"] = {field:item.get(field) for field in ("status","last_verified_date","remaining_limitation","evidence")}
            item["status"] = status
            item["m111_recertification"] = recertification
            item["current_evidence"] = ["m111-aegis-recovery.md"]
    rows = [
        ("Baseline and preserved identities", "PASS", ["m111-baseline-python.txt", "m111-regression-identities.json"], "Windows bundled Chromium baseline.", "tests"),
        ("AXON source association binding and historical repair", "PASS", ["m111-historical-failures.json", "../tests/test_m111_axon.py"], "Known original false role/link associations corrected on inspected data.", "hermes/axon.py"),
        ("Frozen independent AXON recertification", "PASS" if axe_ok else "FAIL", ["m111-challenge-metrics.json","m111-challenge-raw.json"], "One proposal association escalated. No wrong automatic associations. Single annotator.", "hermes/axon_extract.py"),
        ("Typed eligibility and historical screening recovery", "PASS", ["m111-historical-metrics.json","../tests/test_m111_reasoning.py"], "Inspected test data and separate development regressions.", "hermes/job_intelligence.py"),
        ("Independent candidate confirmation and screening safety", "PASS" if candidate_ok else "FAIL", ["m111-challenge-metrics.json","m111-candidate-confirmation-metrics.json"], "Original first-attempt failures retained. Confirmation corpus still conservative on several eligible cases.", "hermes/job_intelligence.py"),
        ("Authenticated dashboard API latency targets", "PASS" if perf_ok else "FAIL", ["m111-performance-isolated.json","m111-performance-comparison.json","m111-browser-performance.json"], "Warm paginated API scope. Cold search and unpaginated Mission Control remain slow. Native lock attribution is partial.", "hermes/nexus_views.py"),
        ("Contention and exact-write recovery", "PARTIAL", ["m111-contention.md","m111-repeat-admission-after-scope.txt","m111-final-regression.txt"], "Separate polling timeouts observed. Historical exact resource contribution was not captured.", "hermes/nexus_tasks.py"),
        ("Complete intervention lifecycle", "PARTIAL", ["m111-workflow-matrices.md","m111-final-regression.txt"], "Incomplete lifecycle dimensions remain for several categories.", "hermes/nexus_views.py"),
        ("Complete production dashboard workflow and accessibility", "PARTIAL", ["m111-workflow-matrices.md","m111-browser/"], "Representative actual production browser flows and manual handoffs captured.", "frontend/src"),
        ("Fileless OCR and same-owner WAL restoration", "PASS" if privacy and restore else "PARTIAL", ["m111-final-regression.txt","../tests/test_m111_privacy.py"], "No new application scratch file. Prior remnants, paging and cross-account DPAPI are outside proof.", "hermes/axon_winocr.ps1"),
        ("Extended mixed-workload soak", "PASS" if soak_pass else "FAIL", ["m111-soak.json"], "Production API plus fictional discovery, protected task queue and planned local restart.", "scripts/m111_soak.py"),
        ("Final integrated regression", "PASS" if full_pass else "FAIL", ["m111-final-regression.txt","m111-final-frontend.txt","m111-final-build.txt"], "Baseline identities preserved. Results limited to Windows and controlled fixtures.", "tests"),
        ("Release decision", "FAIL", ["m111-aegis-recovery.md","m111-workflow-matrices.md"], "RELEASE BLOCKED while mandatory workflow proof remains incomplete.", "reports/m111-aegis-recovery.md"),
    ]
    for index, (requirement,status,files,limit,implementation) in enumerate(rows, 1):
        for file in files:
            assert (REPORT / file).exists(), file
        matrix["gates"].append({
            "id": f"M111-G{index:02d}", "original_milestone":"M11.1", "original_requirement":requirement,
            "status":status, "implementation":[implementation], "evidence":files,
            "last_verified_date":"2026-12-08" if index in (1, 7, 8, 9, 10, 12, 13) else "2026-12-07",
            "date_basis":"M11.1 recovery evidence date.",
            "verification_environment":"Windows, local production implementation, fictional input or controlled Chromium service",
            "evidence_level":"actual_browser_with_controlled_service" if index in (1,7,8,9,12)
                else "synthetic_unit_or_local" if index in (2,3,4,5,6,10,11) else "source_and_documentation",
            "remaining_limitation":limit, "external_prerequisite":None,
        })
    by_id = {item["id"]: item for item in matrix["gates"]}
    for identity in update:
        item = by_id[identity]
        current = by_id[item["m111_recertification"]]
        item["remaining_limitation"] = current["remaining_limitation"]
        item["last_verified_date"] = current["last_verified_date"]
        item["current_evidence"] += current["evidence"]
    matrix.update(schema_version=3,m111_completion={"classification":"RELEASE BLOCKED","base_gates":210,
                  "gate_counts":dict(Counter(item["status"] for item in matrix["gates"]))})
    save("acceptance.json",matrix)
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify-frozen-only",action="store_true")
    args = parser.parse_args()
    print(verify_freezes() if args.verify_frozen_only else assemble())
