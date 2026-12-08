"""Measure cold overview and cold search independently on disposable snapshots."""

import argparse
import cProfile
import json
import pstats
import sqlite3
import tempfile
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from hermes.nexus import create_app
from m11_workload import SITE, TOKEN, make_service, unlock
from m111_profile import instrument


def capture(directory, snapshot, path, expected):
    replica = directory / "probe.sqlite3"
    with closing(sqlite3.connect(snapshot)) as source, closing(sqlite3.connect(replica)) as target:
        source.backup(target)
    service = make_service(replica)
    app = create_app(service.store, TOKEN, services=service)
    profile = cProfile.Profile()
    restore = instrument(app, path, profile)
    original = sqlite3.connect
    operations = Counter()

    def trace_connect(*args, **kwargs):
        operations["connections"] += 1
        db = original(*args, **kwargs)
        db.set_trace_callback(lambda sql: operations.update([sql.split(None, 1)[0].upper()]))
        return db

    try:
        with TestClient(app, base_url=SITE) as client:
            unlock(client)
            with patch("sqlite3.connect", side_effect=trace_connect):
                start = time.perf_counter()
                response = client.get(path, params={"query": "engineer"} if path == "/api/opportunities" else {})
                elapsed = time.perf_counter() - start
            response.raise_for_status()
    finally:
        restore()
    body = response.json()
    count = body["metrics"]["imported"] if path == "/api/overview" else body["total"]
    assert count == expected, (path, count)
    stats = pstats.Stats(profile)
    functions = sorted([
        [Path(file).name, name, calls, round(1000 * own, 3), round(1000 * total, 3)]
        for (file, _, name), (_, calls, own, total, _) in stats.stats.items()
        if "hermes" in file.lower() or name in {"loads", "<method 'execute' of 'sqlite3.Connection' objects>"}
    ], key=lambda row: -row[-1])
    return {"wall_ms": round(1000 * elapsed, 3), "exact_count": count, "wire_bytes": len(response.content),
            "counts": dict(operations), "columns": ["file", "function", "calls", "exclusive_ms", "inclusive_ms"],
            "functions": functions[:35]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sizes", type=int, nargs="+", default=[1600, 5000])
    args = parser.parse_args()
    results = {}
    for size in args.sizes:
        results[str(size)] = {}
        for path in ("/api/overview", "/api/opportunities"):
            with tempfile.TemporaryDirectory(prefix="m112-cold-") as folder:
                item = capture(Path(folder), args.directory / f"workload-{size}.sqlite3", path, size)
            results[str(size)][path] = item
            args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
            print(size, path, item["wall_ms"], flush=True)


if __name__ == "__main__":
    main()
