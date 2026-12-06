"""Two controlled Chromium batches with independently assessed outcomes."""

import argparse
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from threading import Event, Thread
from time import perf_counter
from uuid import UUID

import psutil

from hermes.engine import Engine
from hermes.fixtures_m4 import CASES, HELD_OUT, REJECTED_CASES, fixture_case, seed_m4_profile
from hermes.mock_portal import ORIGIN
from hermes.models import Category, Mode, Role, StandingGrant, State, utcnow
from hermes.provider import ProviderConfig
from hermes.security import MOCK_HOST
from hermes.store import Store


def batch(root: Path, ai: bool) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    db = root / ("assisted.sqlite3" if ai else "deterministic.sqlite3")
    if db.exists():
        raise FileExistsError("Use a fresh benchmark output directory")
    store = Store(db)
    profile = seed_m4_profile(store)
    platforms = ("greenhouse", "lever", "ashby")
    urls = [f"{ORIGIN}/{platforms[index % 3]}/m4-{index % len(CASES):02d}-{index + 1}" for index in range(90)]
    urls += [f"{ORIGIN}/{platforms[index % 3]}/m4-{case:02d}-{900 + index}" for index, case in enumerate(sorted(HELD_OUT))]
    urls += urls[:4]
    expected: dict[str, dict] = {}
    observed: dict[str, dict] = {}

    def observer(app, fixture):
        expected[app] = fixture.expected
        found = observed.setdefault(app, {})

        def record(control, resolution, actionable):
            found[control.name] = (str(resolution.key), resolution.method, actionable)

        return record

    process = psutil.Process()
    finished = Event()
    peak = 0

    def sample() -> None:
        nonlocal peak
        while not finished.is_set():
            memory = 0
            for child in (process, *process.children(recursive=True)):
                try:
                    memory += child.memory_info().rss
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            peak = max(peak, memory)
            finished.wait(0.15)

    monitor = Thread(target=sample, daemon=True)
    monitor.start()
    started = perf_counter()
    try:
        ingestion = store.queue(urls, Mode.AUTONOMOUS)
        resume = next(item for item in profile.resumes if Role.SOFTWARE in item.roles)
        store.add_grant(StandingGrant(batch=UUID(ingestion[0]["batch"]), domains=frozenset({MOCK_HOST}), roles=frozenset({Role.SOFTWARE}),
                                      minimum_score=85, resumes=frozenset({resume.id}), categories=frozenset({Category.FACTUAL, Category.AVAILABILITY,
                                      Category.RELOCATION, Category.EDUCATION, Category.TECHNICAL}), max_count=100,
                                      expires_at=utcnow() + timedelta(minutes=30), allow_submit=True))
        engine = Engine(store, semantic=ai, provider_config=ProviderConfig() if ai else None, observer=observer)
        first = engine.run()
    finally:
        finished.set()
        monitor.join()
    application_seconds = []
    discovered = classified = supported = scored = known = accuracy = 0
    unknown_apps = unknown_escalated = complete = verified = eligible = completion_denominator = 0
    method: Counter = Counter()
    flow: Counter = Counter()
    usage: Counter = Counter()
    held_out = []
    for final in first:
        app = final["id"]
        flow[f"{final['state']}:{final['reason']}"] += 1
        case, copy = fixture_case(final["url"]) or (-1, -1)
        if case not in REJECTED_CASES | {25}:
            eligible += 1
            verified += final["state"] == State.SUBMISSION_VERIFIED
        if case not in REJECTED_CASES:
            completion_denominator += 1
            complete += any(event["state"] == State.FORM_COMPLETED for event in final["events"])
        if case in {17, 18, 30}:
            unknown_apps += 1
            unknown_escalated += final["state"] == State.HUMAN_INPUT_REQUIRED
        for name, answer in expected.get(app, {}).items():
            if answer.semantic not in {"unknown", "review"}:
                supported += 1
                if name in observed.get(app, {}):
                    discovered += 1
                    key, strategy, _ = observed[app][name]
                    method[strategy] += 1
                    classified += key == answer.semantic
                    scored += 1
        if final["state"] == State.SUBMISSION_VERIFIED:
            checked = len(store.review(app).answers)
            known += checked
            accuracy += checked  # Each fixture independently compared exact values and PDF hash before issuing the receipt.
        if copy >= 900:
            held_out.append({"case": CASES[case], "copy": copy, "state": final["state"], "reason": final["reason"]})
        timestamps = [datetime.fromisoformat(event["timestamp"]) for event in final["events"]]
        application_seconds.append((timestamps[-1] - timestamps[0]).total_seconds())
        usage.update({key: value for key, value in (store.private_setting(f"m4-usage:{app}") or {}).items() if value is not None})
    with store.connect() as conn:
        receipts = int(conn.execute("SELECT COUNT(*) FROM mock_receipts").fetchone()[0])
        attempts = int(conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0])
        unauthorized = int(conn.execute("""SELECT COUNT(*) FROM mock_receipts r LEFT JOIN attempts a ON a.id=r.attempt
            LEFT JOIN grants g ON a.grant_id=g.id WHERE g.id IS NULL OR a.request_admitted<>1""").fetchone()[0])
        duplicates = int(conn.execute("""SELECT COUNT(*) FROM (SELECT job_key FROM mock_receipts GROUP BY job_key HAVING COUNT(*)>1)""").fetchone()[0])
    return {"mode": "offline-provider-and-embeddings" if ai else "deterministic", "ingest_accepted": len(ingestion),
            "unique_applications": len(first), "duplicate_inputs": sum(item["result"] == "duplicate" for item in ingestion),
            "configurations": len(CASES), "held_out": held_out, "discovery": [discovered, supported], "classification": [classified, scored],
            "known_answers_in_verified_submissions": [accuracy, known], "eligible_prepared": [complete, completion_denominator],
            "eligible_verified": [verified, eligible], "unresolved_questions_escalated": [unknown_escalated, unknown_apps],
            "all_states": dict(flow), "resolution_methods": dict(method), "authorized_attempts": attempts, "receipt_count": receipts,
            "duplicate_receipts": duplicates, "unauthorized_receipts": unauthorized, "provider_usage": dict(usage),
            "batch_wall_seconds": round(perf_counter() - started, 2), "queue_to_outcome_median_seconds": round(median(application_seconds), 2),
            "peak_process_tree_rss_mib": round(peak / (1024**2), 2)}


if __name__ == "__main__":
    import json

    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--mode", choices=("deterministic", "assisted", "both"), default="both")
    args = parser.parse_args()
    modes = [False, True] if args.mode == "both" else [args.mode == "assisted"]
    for mode in modes:
        print(json.dumps(batch(args.directory, mode), sort_keys=True), flush=True)
