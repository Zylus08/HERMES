import io
import json
import re
import zipfile
from pathlib import Path

from .models import CandidateProfile, Fact, Job, Match, Requirement, Resume, Role, Weights


MAX_DOCUMENT = 8 * 1024 * 1024


def read_bounded(path: Path) -> bytes:
    with path.open("rb") as file:
        data = file.read(MAX_DOCUMENT + 1)
    if not data or len(data) > MAX_DOCUMENT:
        raise ValueError("Document must be between 1 byte and 8 MiB")
    return data


def extract_document(path: Path, data: bytes) -> str:
    match path.suffix.lower():
        case ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted or len(reader.pages) > 40:
                raise ValueError("Use an unencrypted PDF with at most 40 pages")
            parts = []
            for page in reader.pages:
                content = page.get_contents()
                if content and len(content.get_data()) > MAX_DOCUMENT:
                    raise ValueError("PDF page stream exceeds the size limit")
                parts.append(page.extract_text() or "")
            text = "\n".join(parts)
        case ".docx":
            from xml.etree import ElementTree as ET

            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                members = archive.infolist()
                if len(members) > 200 or sum(item.file_size for item in members) > MAX_DOCUMENT:
                    raise ValueError("DOCX archive exceeds extraction limits")
                xml = archive.read("word/document.xml")
                if re.search(rb"<!\s*(DOCTYPE|ENTITY)", xml, re.I) or b"\x00" in xml:
                    raise ValueError("Unsupported DOCX XML encoding or declarations")
                root = ET.fromstring(xml)
                ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                text = "\n".join("".join(node.text or "" for node in part.findall(".//w:t", ns)) for part in root.findall(".//w:p", ns))
        case ".json":
            text = json.dumps(json.loads(data.decode("utf-8-sig")), ensure_ascii=False, indent=2)
        case ".md" | ".txt":
            text = data.decode("utf-8-sig")
        case _:
            raise ValueError("Supported document formats are PDF, DOCX, Markdown, JSON and plain text")
    if not text.strip() or len(text) > 250_000:
        raise ValueError("Extracted text is empty or exceeds the staging limit")
    return text


def staged_claims(text: str) -> dict[str, str]:
    claims: dict[str, str] = {}
    for part in text.splitlines():
        key, separator, value = part.strip().strip('"{},').partition(":")
        alias = {"name": "name", "full name": "name", "email": "email", "phone": "phone", "skills": "skills"}.get(key.strip('" ').lower())
        if alias and separator and value.strip('" ,'):
            claims[f"{alias}:{len(claims) + 1}"] = value.strip('" ,')[:1000]
    return claims


def compare(fact: Fact, requirement: Requirement) -> bool | None:
    actual, expected = fact.value, requirement.expected
    if requirement.operation == "includes":
        if not isinstance(actual, tuple) or not isinstance(expected, str):
            return None
        return expected.casefold() in {item.casefold() for item in actual}
    if requirement.operation == "at-least":
        if type(actual) not in {int, float} or type(expected) not in {int, float}:
            return None
        return float(actual) >= float(expected)  # type: ignore[arg-type]
    if isinstance(actual, str) and isinstance(expected, str):
        return actual.casefold() == expected.casefold()
    return actual == expected if type(actual) is type(expected) else None


def match_job(job: Job, candidate: CandidateProfile, weights: Weights) -> Match:
    grouped: dict[str, list[bool]] = {}
    matched, missing, uncertain, hard_failures, hard_unknown, refs = [], [], [], [], [], []
    facts = candidate.general_facts()
    for requirement in job.requirements:
        fact = facts.get(requirement.key)
        met = compare(fact, requirement) if fact else None
        detail = f"{requirement.key}: {requirement.operation} {requirement.expected}"
        grouped.setdefault(requirement.group, []).append(met is True)
        if fact:
            refs.append(fact.id)
        if met is True:
            matched.append(detail)
        elif met is False:
            missing.append(detail)
            if requirement.required:
                hard_failures.append(detail)
        else:
            uncertain.append(detail)
            if requirement.required:
                hard_unknown.append(detail)
    configured = weights.model_dump()
    denominator = sum(configured[group] for group in grouped)
    score = sum(configured[group] * sum(scores) / len(scores) for group, scores in grouped.items())
    if not grouped:
        uncertain.append("No structured requirements available")
    return Match(score=round(100 * score / denominator, 2) if denominator else 0,
                 matched=tuple(matched), missing=tuple(missing), uncertain=tuple(uncertain),
                 hard_failures=tuple(hard_failures), hard_unknown=tuple(hard_unknown), fact_ids=tuple(dict.fromkeys(refs)))


def select_resume(candidate: CandidateProfile, role: Role) -> Resume | None:
    return next((resume for resume in candidate.resumes if role in resume.roles), None)


def normalized_question(question: str) -> str:
    # Keep words, digits and semantic punctuation. Only ignore case, layout and terminal question marks.
    return " ".join(question.casefold().split()).rstrip("?").rstrip()
