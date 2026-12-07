"""Scan versioned and pending text without emitting matching secret values."""

import json
from pathlib import Path
import re
import subprocess


PATTERNS = {
    "aws-access-key": rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    "github-token": rb"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{50,255})\b",
    "google-api-key": rb"\bAIza[A-Za-z0-9_-]{35}\b",
    "google-oauth-token": rb"\bya29\.[A-Za-z0-9_-]{25,}\b",
    "provider-api-key": rb"\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{32,}|gsk_[A-Za-z0-9]{32,})\b",
    "private-key-header": rb"(?m)^-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----",
}


def main():
    paths = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    ).decode("utf-8").split("\0")
    findings = []
    scanned = skipped = 0
    for name in sorted(set(paths) - {""}):
        path = Path(name)
        if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            skipped += 1
            continue
        raw = path.read_bytes()
        if b"\0" in raw:
            try:
                if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                    raw = raw.decode("utf-16").encode()
                else:
                    skipped += 1
                    continue
            except UnicodeError:
                skipped += 1
                continue
        scanned += 1
        for rule, pattern in PATTERNS.items():
            if count := len(re.findall(pattern, raw)):
                findings.append({"path": name, "rule": rule, "matches": count})
    print(json.dumps({"files_scanned": scanned, "files_skipped": skipped, "findings": findings}, indent=2))
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
