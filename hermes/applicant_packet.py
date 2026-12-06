"""Private copyable and portable applicant handoff packets."""

import json
from html import escape
from html.parser import HTMLParser
from pathlib import Path

from .applicant_ledger import ApplicantLedger
from .applicant_policy import BrowserBlocked


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.ignore = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.ignore += 1
        elif tag in {"br", "li", "p", "div", "h1", "h2", "h3"} and not self.ignore:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.ignore:
            self.ignore -= 1

    def handle_data(self, data):
        if not self.ignore:
            self.parts.append(data)


def public_text(source: str) -> str:
    if "<" not in source:
        return source
    parser = _Text()
    parser.feed(source)
    return "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())


def private_export(target: Path, ledger: ApplicantLedger) -> Path:
    resolved = target.resolve()
    for parent in resolved.parents:
        if (parent / ".git").exists():
            private = parent / ".hermes"
            if not resolved.is_relative_to(private) or not ledger.store.path.is_relative_to(private):
                raise BrowserBlocked("Export private applicant material outside source control or into the local .hermes workspace")
            break
    return resolved


def packet(ledger: ApplicantLedger, app: str, format: str, output: Path | None = None) -> dict | str:
    review = ledger.review(app)
    plan = review["checklist"]
    if plan.get("owner_private_data_deleted"):
        raise BrowserBlocked("This applicant packet was removed by owner data deletion")
    posting, manifest = plan["posting"], review["manifest"] or {}
    if plan["profile_revision"] != ledger.store.profile().revision:
        raise BrowserBlocked("Refresh local preparation before exporting a packet from an older candidate revision")
    answers = [field["answer"] for field in manifest.get("fields", ()) if field["answer"]]
    value = {"id": app, "employer": posting["employer"], "role": posting["role"], "application_url": plan["handoff_url"],
             "description": public_text(posting["description"]), "availability": posting["availability"],
             "eligibility": plan.get("intelligence", plan["match"]), "resume": plan["resume"],
             "factual_answers": [*plan["facts"], *answers, *plan["reviewed_job_answers"]],
             "open_ended_responses": plan.get("supporting_drafts") or ([plan["draft_for_review"]] if plan["draft_for_review"] else []),
             "missing_information": list(dict.fromkeys([*plan["unresolved"], *manifest.get("unresolved", ())])),
             "sensitive_review": [section["title"] for section in manifest.get("sections", ()) if section["sensitivity"] == "review"],
             "required_documents": plan.get("required_documents", ["Review the portal’s document requirements"]),
             "steps": ["Confirm the opening and destination", "Complete sign-in or verification in your browser if requested",
                       "Review prepared answers and required documents", "Complete unresolved and voluntary questions yourself",
                       "Review the application at the portal and retain the receipt"], "candidate_data_transmitted": False}
    if format == "json":
        content = json.dumps(value, ensure_ascii=False, indent=2)
    else:
        entries = [f"{value['role']} — {value['employer']}", value["application_url"], f"Availability: {value['availability']}",
                   "Job description\n" + (value["description"] or "Review the job description on the portal."),
                   "Eligibility\n" + json.dumps(value["eligibility"], ensure_ascii=False, indent=2),
                   "Résumé\n" + (value["resume"]["label"] if value["resume"] else "Choose a registered résumé."),
                   "Prepared answers\n" + "\n".join(f"{item.get('question', item.get('key'))}: {item.get('value', item.get('answer'))}" for item in value["factual_answers"]),
                   "Drafts for review\n" + "\n".join(item["text"] for item in value["open_ended_responses"]),
                   "Missing information\n" + "\n".join(value["missing_information"]),
                   "Sensitive questions for owner review\n" + "\n".join(value["sensitive_review"]),
                   "Required documents\n" + "\n".join(value["required_documents"]), "Application steps\n" + "\n".join(value["steps"])]
        content = "\n\n".join(entries)
        if format == "html":
            content = ('<!doctype html><html lang="en"><meta charset="utf-8"><title>Private applicant packet</title>'
                       '<style>body{font:1rem/1.55 system-ui;margin:3rem auto;max-width:70ch;padding:0 1.25rem}pre{font:inherit;white-space:pre-wrap;overflow-wrap:anywhere}</style>'
                       f'<main><pre>{escape(content)}</pre></main></html>')
    if output:
        path = private_export(output, ledger)
        with path.open("x", encoding="utf-8", newline="\n") as file:
            file.write(content + "\n")
        return {"exported": str(path), "format": format}
    return value if format == "json" else content
