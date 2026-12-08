"""Read-only dashboard views backed by the HERMES ledgers."""

import json
from collections import Counter, defaultdict
from datetime import datetime
from statistics import median

from . import gmail, knowledge, screening
from .axon_extract import Route
from .models import State, utcnow
from .provider_setup import config_for, public_config
from .security import sha256, unseal
from .sentinel import Lifecycle
from .store import ReadProjection


def rate(count, total):
    return {"count": count, "total": total, "percent": round(count / total * 100, 1) if total else None}


class Views:
    def __init__(self, services):
        self.services = services
        self.store = services.store
        self.application_projection = ReadProjection()

    @staticmethod
    def _application_card(checklist):
        saved = json.loads(unseal(checklist))
        job = saved.get("posting") or {}
        fit = saved.get("intelligence", {})
        return {"role": job.get("role", ""), "employer": job.get("employer", ""),
                "fixture": job.get("url", "").startswith("https://mock.hermes.invalid/"),
                "availability": job.get("availability", "unknown"), "eligibility": fit.get("eligibility"),
                "compatibility": fit.get("compatibility"), "handoff": saved.get("handoff_url") or None,
                "profile_revision": saved.get("profile_revision"), "fact_ids": tuple(fit.get("supporting_facts", ()))}

    def applications(self, *, query="", state="", offset=0, limit=None):
        sql = """SELECT j.id,j.batch,j.canonical,j.url,j.permission,j.level,j.state,j.reason,j.digest,j.checklist,
                        (SELECT occurred FROM applicant_events WHERE app=j.id ORDER BY occurred DESC LIMIT 1) updated
                 FROM applicant_jobs j"""
        state_filter = " WHERE j.state=?" if state else ""
        with self.store.connect() as db:
            records = db.execute(sql + state_filter + " ORDER BY j.rowid DESC", (state,) if state else ()).fetchall()
        profile = self.store.profile()
        current_facts = {str(item.id) for item in profile.facts if item.current()}
        needle = query.casefold()
        rows = []
        total = 0
        for row in records:
            card = self.application_projection.get(row["id"], (row["checklist"],), self._application_card)
            if card["fixture"] or needle not in f'{card["employer"]} {card["role"]} {row["state"]}'.casefold():
                continue
            if limit is None or offset <= total < offset + limit:
                item = {key: row[key] for key in row.keys() if key != "checklist"}
                item.update({key: value for key, value in card.items() if key not in {"fixture", "profile_revision", "fact_ids"}})
                if card["profile_revision"] != profile.revision or not current_facts.issuperset(card["fact_ids"]):
                    item.update(eligibility=None, compatibility=None)
                rows.append(item)
            total += 1
        return rows if limit is None else {"items": rows, "total": total}

    def deadlines(self, opportunities=None):
        service = self.services
        account = service.mail_account()
        results = list(service.sentinel.upcoming(account)) if account != "offline" else []
        seen = set()
        opportunities = service.axon.summaries() if opportunities is None else opportunities
        now = utcnow()
        for row in opportunities:
            if row["route"] in {Route.SUSPICIOUS, Route.CLOSED, Route.INELIGIBLE, Route.UNSUPPORTED}:
                continue
            for deadline in row["deadlines"]:
                when = deadline["due"] or deadline["date_only"]
                key = (row["application"] or row["id"], deadline["kind"], when)
                if key in seen:
                    continue
                seen.add(key)
                overdue = (datetime.fromisoformat(deadline["due"]) < now if deadline["due"]
                           else bool(deadline["date_only"] and deadline["date_only"] < now.date().isoformat()))
                results.append({**deadline, "opportunity": row["id"], "application": row["application"],
                                "title": row["role"] or row["proposal_role"], "source": row["source"],
                                "status": "review" if not when or deadline["uncertainty"] or not row["reviewed"] else "overdue" if overdue else "upcoming"})
        reviewed_dates = {row["id"]: row for row in self.store.private_settings("nexus:deadline:")}
        for item in results:
            raw_identity = (account if item.get("message") else "", item.get("message") or item.get("opportunity") or "",
                            item["kind"], item["evidence"], item["due"], item["date_only"])
            item["id"] = sha256(repr(raw_identity).encode())[:32]
            if review := reviewed_dates.get(item["id"]):
                item.update({key: review[key] for key in ("due", "date_only")})
                overdue = (datetime.fromisoformat(item["due"]) < utcnow() if item["due"]
                           else item["date_only"] < utcnow().date().isoformat())
                item.update({"status": "overdue" if overdue else "upcoming", "uncertainty": "",
                             "owner_date_evidence": review["evidence"]})
        return sorted(results, key=lambda item: item["due"] or item["date_only"] or "~")

    def interventions(self, applications=None, pending=None, deadlines=None, messages=None):
        applications = self.applications() if applications is None else applications
        pending = self.services.axon.summaries() if pending is None else pending
        deadlines = self.deadlines(pending) if deadlines is None else deadlines
        rows = [{"type": "screening", **item, "title": item["question"], "reason": item["context"]}
                for group in screening.inbox(self.store) for item in group["items"] if item["status"] == "pending"]
        rows.extend({"type": "application", "id": row["id"], "title": row["role"], "reason": row["reason"], "state": row["state"]} for row in applications
                    if row["state"] in {State.HUMAN_INPUT_REQUIRED, State.AUTHENTICATION_REQUIRED, State.APPROVAL_REQUIRED,
                                         State.SUBMISSION_AMBIGUOUS, State.SUBMITTED_UNVERIFIED, State.BLOCKED, State.FAILED_RETRYABLE})
        rows.extend({"type": "opportunity", "id": row["id"], "title": row["proposal_role"] or "Source review",
                     "reason": " · ".join(row["review_reasons"])} for row in pending
                    if not row["reviewed"] and row["review_reasons"])
        rows.extend({"type": "deadline", "id": item["id"], "title": "Deadline needs review",
                     "reason": item["uncertainty"] or item["evidence"]} for item in deadlines if item["status"] == "review")
        account = self.services.mail_account()
        if account != "offline":
            rows.extend({"type": "mail", "id": row["classification"]["message_id"],
                         "title": row["classification"].get("subject") or "Message association",
                         "reason": (row["association"] or {}).get("reason") or "Confirm the application association"}
                        for row in (self.services.sentinel.messages(account) if messages is None else messages)
                        if row["action"] not in {"confirm", "reject", "unrelated"} and (row["association"] or {}).get("review"))
            with self.store.connect() as db:
                uncertain = db.execute("""SELECT id,state FROM mail_outbox WHERE account=? AND record IS NOT NULL
                    AND state IN ('SEND_AMBIGUOUS','SENT_UNVERIFIED') ORDER BY rowid DESC""", (account,)).fetchall()
            rows.extend({"type": "mail-send", "id": row["id"], "title": "Email delivery needs reconciliation",
                         "reason": "Review the exact draft and available sent-copy evidence", "state": row["state"]}
                        for row in uncertain)
        hidden = {item["id"] for item in self.store.private_settings("nexus:defer:")
                  if datetime.fromisoformat(item["until"]) > utcnow()}
        return [row for row in rows if row.get("id") not in hidden]

    def _recent_drafts(self, account):
        with self.store.connect() as db:
            return [dict(row) for row in db.execute("""SELECT o.id,o.app,o.kind,o.state,o.digest,o.account,g.state AS gmail_draft
                FROM mail_outbox o LEFT JOIN gmail_drafts g ON g.outbox=o.id AND g.digest=o.digest
                WHERE o.account IN (?, 'offline') AND o.record IS NOT NULL ORDER BY o.rowid DESC LIMIT 250""", (account,))]

    def communications(self):
        mailbox = gmail.configured(self.store)
        account = mailbox.account if mailbox else "offline"
        return {"status": gmail.status(self.store), "drafts": self._recent_drafts(account),
                "association_scope": mailbox.review_scope if mailbox else None,
                "messages": self.services.sentinel.messages(account)[:250] if account != "offline" else [],
                "contacts": self.store.private_settings("m7:contact:"),
                "followups": self.services.liaison.followups() if self.store.profile().revision else []}

    def metrics(self):
        applications = self.applications()
        opportunities = self.services.axon.summaries()
        deadlines = self.deadlines(opportunities)
        account = self.services.mail_account()
        messages = self.services.sentinel.messages(account) if account != "offline" else []
        interventions = self.interventions(applications, opportunities, deadlines, messages)
        latest_events = Counter()
        employer_dates = []
        timelines = {}
        with self.store.connect() as db:
            event_rows = db.execute("SELECT app,event FROM recruitment_events ORDER BY seq").fetchall()
            admissions = dict(db.execute("SELECT app,admitted FROM browser_attempts"))
        from .axon import _decode

        event_by_application = defaultdict(list)
        for row in event_rows:
            event_by_application[row["app"]].append(_decode(row["event"]))
        for row in applications:
            events = event_by_application[row["id"]]
            timelines[row["id"]] = {e["new"] for e in events}
            if events:
                latest_events[events[-1]["new"]] += 1
            if row["state"] == State.SUBMISSION_VERIFIED:
                accepted = next((e for e in events if e["new"] == Lifecycle.EMPLOYER_ACKNOWLEDGED), None)
                attempt = admissions.get(row["id"])
                if accepted and attempt:
                    hours = (datetime.fromisoformat(accepted["timestamp"]) - datetime.fromisoformat(attempt)).total_seconds() / 3600
                    if hours >= 0:
                        employer_dates.append(hours)
        opportunities_by_source = Counter(row["kind"] for row in opportunities)
        direct_states = Counter(row["state"] for row in applications)
        route_counts = Counter(row["route"] for row in opportunities)
        verified = direct_states[State.SUBMISSION_VERIFIED]
        verified_ids = {row["id"] for row in applications if row["state"] == State.SUBMISSION_VERIFIED}
        intermediate = {
            "assessments": {Lifecycle.ASSESSMENT_PENDING, Lifecycle.ASSESSMENT_COMPLETED},
            "interviews": {Lifecycle.INTERVIEW_REQUESTED, Lifecycle.INTERVIEW_SCHEDULED, Lifecycle.INTERVIEW_COMPLETED},
            "rejections": {Lifecycle.REJECTED},
            "offers": {Lifecycle.OFFER_RECEIVED, Lifecycle.OFFER_ACCEPTED, Lifecycle.OFFER_DECLINED},
        }
        stages = {label: sum(bool(events & states) for events in timelines.values()) for label, states in intermediate.items()}
        handoffs = sum(row["level"] in {"L0", "L1"} and bool(row["handoff"]) and row["state"] not in {State.CANCELLED, State.CLOSED, State.INELIGIBLE} for row in applications)
        sent_ids = {row["app"] for row in self._recent_drafts(account) if row["state"] == "SENT_VERIFIED"}
        active = sum(row["availability"] == "active" for row in applications)
        unique = {row["application"] or row["id"] for row in opportunities}
        metrics = {"imported": len(opportunities), "unique": len(unique), "active": active,
                   "closed": route_counts[Route.CLOSED], "prepared": direct_states[State.APPLICATION_PREPARED],
                   "approval": direct_states[State.APPROVAL_REQUIRED], "handoff": handoffs, "verified": verified,
                   "ambiguous": direct_states[State.SUBMISSION_AMBIGUOUS], "communications": min(len(messages), 250),
                   "upcoming": sum(item["status"] == "upcoming" for item in deadlines), "interventions": len(interventions), **stages}
        analytics = {
            "sources": opportunities_by_source, "roles": Counter(row["role"] or "Unknown" for row in applications),
            "employers": Counter(row["employer"] or "Unknown" for row in applications),
            "execution": direct_states, "outcomes": latest_events,
            "eligibility": Counter(row["eligibility"] or "Unknown" for row in applications),
            "compatibility": Counter("Missing" if row["compatibility"] is None else f"{min(80, int(row['compatibility'] / 20) * 20)}–{min(100, int(row['compatibility'] / 20) * 20 + 19)}" for row in applications),
            "activity": Counter(row["updated"][:10] for row in applications if row["updated"]),
            "manual_handoff": rate(handoffs, len(applications)),
            "verified_submission": rate(verified, len(applications)),
            "communication_response": rate(sum(Lifecycle.RECRUITER_REPLIED in timelines.get(a, ()) for a in sent_ids), len(sent_ids)),
            "assessment_conversion": rate(sum(bool(timelines.get(a, set()) & intermediate["assessments"]) for a in verified_ids), verified),
            "interview_conversion": rate(sum(bool(timelines.get(a, set()) & intermediate["interviews"]) for a in verified_ids), verified),
            "acknowledgement_hours": {"median": round(median(employer_dates), 1) if employer_dates else None, "samples": len(employer_dates)},
        }
        return {"metrics": metrics, "analytics": analytics, "applications": applications[:8],
                "interventions": interventions[:6], "deadlines": [d for d in deadlines if d["status"] == "upcoming"][:6],
                "activity": self.services.tasks.history()[:7], "system": self.health()}

    def candidate(self):
        owner = self.store.profile()
        with self.store.connect() as db:
            versions = [row[0] for row in db.execute("SELECT revision FROM profiles WHERE synthetic=0 ORDER BY revision DESC")]
        return {"profile": owner.model_dump(mode="json"), "revisions": versions,
                "readiness": knowledge.readiness(self.store), "preferences": self.services.hunter.preferences().model_dump(mode="json")}

    def fit_current(self, checklist):
        profile = self.store.profile()
        if checklist.get("profile_revision") != profile.revision:
            return False
        facts = {str(item.id) for item in profile.facts if item.current()}
        return facts.issuperset((checklist.get("intelligence") or {}).get("supporting_facts", ()))

    def health(self):
        service = self.services
        browser = service.browser_settings()
        return {"provider": public_config(config_for(self.store)), "gmail": gmail.status(self.store),
                "browser": {**browser, "permissions": sum(p.current for p in service.applicant.permissions())},
                "stopped": self.store.stopped(), "profile_revision": self.store.profile().revision,
                "worker_running": bool(service.tasks.thread and service.tasks.thread.is_alive())}
