"""Thirty-minute Windows recovery rehearsal with fictional locally scoped inputs."""

import argparse
import hashlib
import json
import sqlite3
import tempfile
import time
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import psutil
from fastapi.testclient import TestClient

from hermes.nexus import create_app
from m11_workload import ROOT, SITE, TOKEN, ResourceSampler, action, bytes_on_disk, make_service, measurements, source, unlock
from m111_profile import setup_auxiliary


def run(database, seconds, destination):
    scope = ["applicant_browser.py", "applicant_ledger.py", "axon.py", "axon_extract.py", "axon_inputs.py",
             "gmail.py", "job_intelligence.py", "nexus.py", "nexus_services.py", "nexus_tasks.py",
             "nexus_views.py", "store.py", "liaison.py"]
    if (ROOT / "hermes" / "task_diagnostics.py").is_file():
        scope.append("task_diagnostics.py")
    hashes = {file: hashlib.sha256((ROOT / "hermes" / file).read_bytes()).hexdigest() for file in scope}
    began = datetime.now(UTC)
    service = make_service(database)
    deadlines = time.monotonic()
    end = deadlines + seconds
    sample_at = deadlines
    operations = defaultdict(list)
    counts = Counter()
    failures, samples, restart_times = [], [], []
    cycle = 0
    with ResourceSampler() as resources:
        for phase in range(2):
            cutoff = deadlines + seconds / 2 if phase == 0 else end
            beginning = time.monotonic()
            service = make_service(database)
            discovery = setup_auxiliary(None, service, "discovery")
            with TestClient(create_app(service.store, TOKEN, services=service), base_url=SITE) as client:
                headers = unlock(client)
                if phase:
                    restart_times.append(round(time.monotonic() - beginning, 3))
                while time.monotonic() < cutoff:
                    if not database.is_file():
                        raise RuntimeError("The explicitly selected fictional soak database disappeared")
                    start = time.monotonic()
                    work = [
                        ("stage", lambda: action(client, headers, "intake-stage", source(cycle).model_dump(mode="json"))),
                        ("opportunities", lambda: client.get("/api/opportunities", params={"query":"engineer","limit":10}).raise_for_status()),
                        ("applications", lambda: client.get("/api/applications", params={"query":"engineer"}).raise_for_status()),
                    ]
                    if cycle % 16 == 0:
                        work.append(("communications", lambda: client.get("/api/communications").raise_for_status()))
                    if cycle % 32 == 0:
                        work.extend((("discovery", lambda: discovery(cycle)),
                                     ("overview", lambda: client.get("/api/overview").raise_for_status())))
                    for label, operation in work:
                        mark = time.monotonic()
                        try:
                            reply = operation()
                            operations[label].append(time.monotonic() - mark)
                            counts[label] += 1
                            if label == "stage" and cycle % 4 == 0:
                                ready = time.monotonic()
                                identity = reply["opportunities"][0]["proposal"]["id"]
                                action(client, headers, "intake-commit", [{"id": identity}])
                                operations["commit"].append(time.monotonic() - ready)
                                counts["commit"] += 1
                        except Exception as error:
                            failures.append({"cycle": cycle, "operation": label, "type": type(error).__name__})
                    cycle += 1
                    if start >= sample_at:
                        samples.append({"seconds": round(start - deadlines, 3), "cycles": cycle,
                                        "db_bytes": bytes_on_disk(database), "rss_bytes": psutil.Process().memory_info().rss,
                                        "failures": len(failures)})
                        destination.with_suffix(".progress.json").write_text(json.dumps(samples, indent=2) + "\n", encoding="utf-8")
                        sample_at += 60
                    time.sleep(max(0, 2 - (time.monotonic() - start)))
    with closing(sqlite3.connect(database)) as db:
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
    assert all(hashlib.sha256((ROOT / "hermes" / file).read_bytes()).hexdigest() == value for file, value in hashes.items()), (
        "Production sources changed during the soak")
    return {
        "started_at": began.isoformat(), "configured_seconds": seconds, "actual_seconds": time.monotonic() - deadlines, "cycles": cycle,
        "process_tree_peak_rss_bytes": resources.peak_rss, "parent_cpu_seconds": resources.cpu_seconds,
        "restart_seconds": restart_times, "failure_count": len(failures), "failures": failures, "samples": samples,
        "operations": {label: measurements(values) for label, values in operations.items()}, "operation_counts": dict(counts),
        "database_final_bytes": bytes_on_disk(database), "integrity_check": integrity,
        "sha256": hashes,
        "scope": "Production ASGI intake, opportunities, applications, cached communications, controlled discovery and planned restart; all fictional.",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, help="Existing directory for the disposable database")
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("Choose a positive runtime")
    with tempfile.TemporaryDirectory(prefix="m111-controlled-", dir=args.scratch) as directory:
        result = run(Path(directory) / "soak.sqlite3", args.seconds, args.output)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(result["actual_seconds"], "seconds", result["cycles"], "cycles", result["failure_count"], "failures")


if __name__ == "__main__":
    main()
