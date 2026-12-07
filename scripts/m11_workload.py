"""Measure HERMES against disposable databases and locally controlled data."""

import argparse
import base64
import json
import math
import platform
import sqlite3
import statistics
import tempfile
import time
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import Event, Thread
from uuid import UUID

import psutil
from fastapi.testclient import TestClient

from hermes.axon import Axon, SourceInput
from hermes.axon_extract import Kind
from hermes.mail_intelligence import Message, classify
from hermes.models import Availability, Job
from hermes.nexus import create_app
from hermes.nexus_services import NexusServices
from hermes.resolver import Resolution, official
from hermes.security import seal
from hermes.store import Store

SITE = "http://127.0.0.1:8765"
TOKEN = "K" * 43
ROOT = Path(__file__).resolve().parents[1]


def measurements(values):
    ordered = sorted(values)
    if not ordered:
        return {"n": 0}
    return {"n": len(ordered), "median_ms": round(statistics.median(ordered) * 1000, 2),
            "p95_ms": round(ordered[math.ceil(len(ordered) * 0.95) - 1] * 1000, 2),
            "total_seconds": round(sum(ordered), 3)}


def source(index):
    url = f"https://jobs.lever.co/aegis/{UUID(int=index + 1)}"
    employer = ["Fictional Alder", "Fictional Rowan", "Fictional Fern", "Fictional Cedar"][index % 4]
    text = f"Employer: {employer}\nRole: Software Engineer {index}\nLocation: Dublin\nRequirements: Python.\nApply: {url}"
    mode = index % 5
    if mode == 0:
        return SourceInput(text=url)
    if mode == 1:
        return SourceInput(kind=Kind.LINKEDIN, text=text, source_url=f"https://www.linkedin.com/posts/aegis-{index}")
    if mode == 2:
        return SourceInput(kind=Kind.X, text=text, source_url=f"https://x.com/aegis/status/{index + 1}")
    if mode == 3:
        raw = base64.b64encode(f"employer,role,application_url\n{employer},Engineer,{url}".encode()).decode()
        return SourceInput(kind=Kind.DOCUMENT, filename="batch.csv", data=raw)
    return SourceInput(kind=Kind.EMAIL, text=text)


def resolve(url):
    target, key, platform_name, page = official(url)
    return Resolution(url=target, official_url=target, canonical_key=key, platform=platform_name,
                      page_type=page, state="RESOLVED", reason="independent workload stub")


def lookup(platform_name, url):
    return Job(platform=platform_name, key=official(url)[1], url=url, role="Software Engineer",
               employer="Fictional Workload Employer", description="Requirements: Python.",
               availability=Availability.ACTIVE)


class ResourceSampler:
    def __init__(self):
        self.process = psutil.Process()
        self.peak_rss = 0
        self.stop = Event()
        self.thread = Thread(target=self.run, daemon=True)

    def run(self):
        while not self.stop.is_set():
            try:
                processes = [self.process, *self.process.children(recursive=True)]
                rss = 0
                for proc in processes:
                    try:
                        rss += proc.memory_info().rss
                    except psutil.Error:
                        continue
                self.peak_rss = max(rss, self.peak_rss)
            except psutil.Error:
                pass
            self.stop.wait(0.25)

    def __enter__(self):
        self.cpu_start = sum(self.process.cpu_times()[:2])
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.cpu_seconds = round(sum(self.process.cpu_times()[:2]) - self.cpu_start, 3)
        self.stop.set()
        self.thread.join()


def unlock(client):
    headers = {"Origin": SITE}
    response = client.post("/api/bootstrap", json={"token": TOKEN}, headers=headers)
    response.raise_for_status()
    client.headers["Cookie"] = "hermes_nexus=" + next(iter(client.cookies.jar)).value
    return {**headers, "X-Hermes-CSRF": response.json()["csrf"]}


def action(client, headers, op, payload):
    response = client.post("/api/action/" + op, json=payload, headers=headers)
    response.raise_for_status()
    identity = response.json()["task"]["id"]
    end = time.monotonic() + 30
    while time.monotonic() < end:
        status = client.get("/api/task/" + identity).json()
        if status["status"] == "complete":
            return status["result"]
        if status["status"] not in {"queued", "running"}:
            raise RuntimeError(f"{op}: {status['status']}")
        time.sleep(0.05)
    raise RuntimeError(f"{op}: deadline exceeded")


def bytes_on_disk(path):
    return sum(file.stat().st_size for file in [path, Path(str(path) + "-wal"), Path(str(path) + "-shm")] if file.exists())


def make_service(database):
    store = Store(database)
    return NexusServices(store, axon=Axon(store, resolver=resolve, lookup=lookup))


def benchmark(database, progress):
    from hermes.axon import Review

    service = make_service(database)
    results = []
    for count in (100, 500, 1000):
        timings = defaultdict(list)
        start = time.monotonic()
        prior = bytes_on_disk(database)
        batch = []
        for index in range(count):
            stamp = time.monotonic()
            row = service.axon.stage(source(index + count * 2000))["opportunities"][0]["proposal"]
            timings["stage"].append(time.monotonic() - stamp)
            batch.append(Review(id=row["id"]))
            if len(batch) == 25 or index == count - 1:
                stamp = time.monotonic()
                service.axon.commit(batch)
                timings["review_and_match_batch"].append(time.monotonic() - stamp)
                batch.clear()
        with TestClient(create_app(service.store, TOKEN, services=service), base_url=SITE) as client:
            unlock(client)
            for index in range(12):
                stamp = time.monotonic()
                response = client.get("/api/opportunities", params={"query": "engineer", "offset": index * 10, "limit": 10})
                response.raise_for_status()
                timings["search"].append(time.monotonic() - stamp)
                stamp = time.monotonic()
                response = client.get("/api/applications", params={"query": "engineer", "offset": index * 10})
                response.raise_for_status()
                timings["applications"].append(time.monotonic() - stamp)
        wall = time.monotonic() - start
        results.append({"inputs": count, "throughput_inputs_s": round(count / wall, 2), "wall_seconds": round(wall, 3),
                        "opportunity_records": count + sum(item["inputs"] for item in results),
                        "bytes_delta": bytes_on_disk(database) - prior,
                        "operations": {name: measurements(values) for name, values in timings.items()}})
        progress.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    with service.store.connect(write=True) as db:
        for index in range(1000):
            message = Message(id=f"fictional-{index}", thread=f"synthetic-{index}", received=datetime(2026, 12, 7, tzinfo=UTC),
                              sender="recruitment@example.org", subject="Fictional interview invitation",
                              body="The controlled recruitment service invited you to discuss the position.", auth_aligned=True)
            classified = classify(message)
            db.execute("INSERT INTO mail_messages VALUES(?,?,?,?)", ("aegis-fixture", message.id, message.thread, seal(classified.model_dump_json().encode())))
    samples = []
    for _ in range(12):
        stamp = time.monotonic()
        assert len(service.sentinel.messages("aegis-fixture")) == 1000
        samples.append(time.monotonic() - stamp)
    return {"batches": results, "1000_cached_communication_reads": measurements(samples),
            "notes": "Sequential staged and batched reviewed AXON inputs, offline fit, and protected API reads. Communications were classified and encrypted by the local code. No outbound network, browser or Gmail."}


def soak(database, seconds, progress):
    service = make_service(database)
    timings = defaultdict(list)
    failures, snapshots = [], []
    start = time.monotonic()
    next_snapshot = start
    index = 0
    with TestClient(create_app(service.store, TOKEN, services=service), base_url=SITE) as client:
        headers = unlock(client)
        while time.monotonic() - start < seconds:
            cycle_start = time.monotonic()
            timings_in_cycle = (
                ("stage", lambda: action(client, headers, "intake-stage", source(index).model_dump(mode="json"))),
                ("search", lambda: client.get("/api/opportunities", params={"limit": 10, "query": "engineer"}).raise_for_status()),
            )
            for name, run in timings_in_cycle:
                stamp = time.monotonic()
                try:
                    response = run()
                    if name == "stage" and index % 4 == 0:
                        prepare_start = time.monotonic()
                        identity = response["opportunities"][0]["proposal"]["id"]
                        action(client, headers, "intake-commit", [{"id": identity}])
                        timings["review_and_match"].append(time.monotonic() - prepare_start)
                    timings[name].append(time.monotonic() - stamp)
                except Exception as error:
                    failures.append({"cycle": index, "operation": name, "error_type": type(error).__name__})
            index += 1
            if cycle_start >= next_snapshot:
                snapshots.append({"seconds": round(cycle_start - start, 2), "cycles": index,
                                  "database_bytes": bytes_on_disk(database), "rss_bytes": psutil.Process().memory_info().rss,
                                  "failures": len(failures)})
                progress.write_text(json.dumps(snapshots, indent=2) + "\n", encoding="utf-8")
                next_snapshot = cycle_start + 60
            time.sleep(max(0, 2 - (time.monotonic() - cycle_start)))
    before_restart = time.monotonic()
    with TestClient(create_app(service.store, TOKEN, services=make_service(database)), base_url=SITE) as client:
        unlock(client)
        client.get("/api/tasks").raise_for_status()
    return {"configured_seconds": seconds, "actual_seconds": round(time.monotonic() - start, 3),
            "cycles": index, "samples": snapshots, "failure_count": len(failures), "failures": failures,
            "restart_seconds": round(time.monotonic() - before_restart, 3),
            "operations": {name: measurements(values) for name, values in timings.items()},
            "database_final_bytes": bytes_on_disk(database),
            "notes": "Bounded in-process production paths with a controlled resolver, fake postings, and no external writes."}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("benchmark", "soak"))
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.seconds < 1:
        parser.error("Choose positive workload duration")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    relevant = ("axon.py", "axon_inputs.py", "job_intelligence.py", "store.py", "nexus_tasks.py", "nexus.py", "nexus_services.py", "nexus_views.py")
    identity = {name: sha256((ROOT / "hermes" / name).read_bytes()).hexdigest() for name in relevant}
    with tempfile.TemporaryDirectory(prefix="m11-workload-") as folder, ResourceSampler() as resources:
        database = Path(folder) / "controlled-benchmark.sqlite3"
        progress = args.output.with_suffix(".progress.json")
        result = benchmark(database, progress) if args.mode == "benchmark" else soak(database, args.seconds, progress)
        with closing(sqlite3.connect(database)) as db:
            result["database_check"] = db.execute("PRAGMA quick_check").fetchone()[0]
    output = {"platform": platform.platform(), "ram_bytes": psutil.virtual_memory().total, "logical_cores": psutil.cpu_count(),
              "scope_files_sha256": identity, "process_tree_peak_rss_bytes": resources.peak_rss,
              "parent_cpu_seconds": resources.cpu_seconds, **result}
    args.output.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    print(f"{args.mode}: {args.output}", flush=True)


if __name__ == "__main__":
    main()
