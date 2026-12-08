"""Repeat frozen M11.1 reasoning without overwriting historical evidence."""

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import m111_assess as previous


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    reports = previous.REPORT
    freeze = json.loads(previous.FREEZE.read_text(encoding="utf-8"))["files"]
    original = json.loads(previous.previous.FREEZE.read_text(encoding="utf-8"))["files"]
    confirmation = json.loads(previous.CONFIRMATION_FREEZE.read_text(encoding="utf-8"))["files"]
    assert freeze == previous.freeze_record()
    assert original == previous.previous.file_facts()
    candidate = previous.previous.DATA / previous.CONFIRMATION
    assert hashlib.sha256(candidate.read_bytes()).hexdigest() == confirmation[previous.CONFIRMATION]["sha256"]
    with tempfile.TemporaryDirectory(prefix="m112-test-corpora-") as directory:
        destination = Path(directory)
        with patch.object(previous, "REPORT", destination):
            previous.run("challenge", previous.CHALLENGE)
            with patch.object(sys, "argv", [sys.argv[0], "candidate-confirmation"]):
                previous.main()
        comparisons = {}
        for label in ("challenge", "candidate-confirmation"):
            for kind in ("raw", "metrics"):
                name = f"m111-{label}-{kind}.json"
                current = json.loads((destination / name).read_text(encoding="utf-8"))
                expected = json.loads((reports / name).read_text(encoding="utf-8"))
                if label == "challenge":
                    # The candidate part of this file predates the M11.1 reasoning fix.
                    # Keep its original result and compare final candidate behavior on the confirmation set.
                    current.pop("candidate")
                    expected.pop("candidate")
                assert current == expected, f"Frozen regression differed: {name}"
                comparisons[name] = {"identical_results": True, "canonical_sha256": hashlib.sha256(
                    json.dumps(current, sort_keys=True, ensure_ascii=False).encode()).hexdigest()}
                if kind == "metrics":
                    comparisons[name]["metrics"] = current
    args.output.write_text(json.dumps({"frozen_inputs": {**original, **freeze, **confirmation},
                                      "candidate_reference": "M11.1 candidate confirmation. The original challenge includes the preserved pre-fix failure.",
                                      "comparisons": comparisons}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
