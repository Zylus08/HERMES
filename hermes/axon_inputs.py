"""Bounded local intake formats and optional Windows OCR."""

import csv
import io
import json
import os
import subprocess
import tempfile
from pathlib import Path

from .candidate import MAX_DOCUMENT, extract_document


FIELDS = {
    "employer": "Employer", "company": "Employer", "role": "Role",
    "position": "Role", "title": "Role", "description": "Description",
    "location": "Location", "employment_type": "Employment type",
    "duration": "Duration", "salary": "Compensation", "compensation": "Compensation",
    "eligibility": "Eligibility", "graduation_year": "Graduation year",
    "skills": "Skills", "requirements": "Requirements", "email": "Contact",
    "recruiter": "Recruiter", "instructions": "Instructions", "deadline": "Deadline",
    "documents": "Required documents", "referral": "Referral",
    "application_url": "Apply", "apply_url": "Apply", "careers_url": "Careers",
    "source_url": "Source", "post_url": "Source", "url": "Link",
    "text": "", "post": "", "content": "",
}
IMAGE_SUFFIXES = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG"}
MAX_TEXT = 160_000


def _records(records: list) -> list[str]:
    if not 1 <= len(records) <= 250:
        raise ValueError("Import between 1 and 250 structured records")
    parts = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Each structured record must contain named fields")
        lines = []
        for key, value in record.items():
            label = FIELDS.get(str(key).casefold().strip().replace(" ", "_"))
            if label is None or value is None:
                continue
            if isinstance(value, list) and len(value) <= 50 and all(isinstance(item, str) for item in value):
                value = ", ".join(value)
            if isinstance(value, (str, int)):
                value = str(value).strip()
                if value:
                    lines.append(f"{label}: {value}" if label else value)
        if lines:
            parts.append("\n".join(lines))
    return parts


def _ocr(suffix: str, data: bytes, transcript: str) -> tuple[str, str, list[dict]]:
    from PIL import Image, __version__

    if int(__version__.split(".", 1)[0]) < 13:
        raise ValueError("Update HERMES dependencies to use the supported screenshot decoder")

    try:
        with Image.open(io.BytesIO(data), formats=[IMAGE_SUFFIXES[suffix]]) as image:
            if (getattr(image, "n_frames", 1) != 1
                    or min(image.size) < 10 or max(image.size) > 4096 or image.width * image.height > 12_000_000):
                raise ValueError("Use a single PNG or JPEG screenshot up to 4096 pixels per edge")
            image.load()
            if transcript.strip():
                return transcript, "owner-transcription", []
            if os.name != "nt":
                return "", "manual-transcription-needed", []
            with tempfile.TemporaryDirectory(prefix="hermes-ocr-") as directory:
                path = Path(directory) / "image.png"
                image.convert("RGB").save(path, format="PNG")
                engine = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
                command = [str(engine), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned", "-File",
                           str(Path(__file__).with_name("axon_winocr.ps1")), str(path)]
                try:
                    result = subprocess.run(command, capture_output=True, check=True, timeout=25,
                                            creationflags=subprocess.CREATE_NO_WINDOW)
                    parsed = json.loads(result.stdout.decode("utf-8-sig"))
                    return parsed["text"], "windows-ocr", parsed.get("regions", [])
                except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                    return "", "manual-transcription-needed", []
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Screenshot could not be decoded") from exc


def document(name: str, payload: bytes, transcript: str = "") -> tuple[list[str], str, list[dict]]:
    if not 0 < len(payload) <= MAX_DOCUMENT:
        raise ValueError("Use a document between 1 byte and 8 MiB")
    suffix = Path(name).suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        body, origin, regions = _ocr(suffix, payload, transcript)
        parts = [body]
    else:
        origin, regions = "document-text", []
        if suffix == ".csv":
            parts = _records(list(csv.DictReader(io.StringIO(payload.decode("utf-8-sig")))))
        elif suffix == ".json":
            raw = json.loads(payload.decode("utf-8-sig"))
            if isinstance(raw, dict):
                raw = raw.get("opportunities", raw.get("posts", raw.get("records", [raw])))
            if not isinstance(raw, list):
                raise ValueError("Use a JSON object or an array of recruitment records")
            parts = _records(raw)
        elif suffix in {".pdf", ".txt", ".md"}:
            try:
                parts = [extract_document(Path(name), payload)]
            except Exception as exc:
                raise ValueError("Document has no usable text or exceeds extraction limits") from exc
        else:
            raise ValueError("Use PDF, CSV, JSON, TXT, Markdown, PNG or JPEG")
    if sum(map(len, parts)) > MAX_TEXT or not parts:
        raise ValueError("Document exceeds the extraction text limit or has no recognized fields")
    return parts, origin, regions
