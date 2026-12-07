"""Actual WinOCR stdin isolation and same-owner recovery checks."""

import base64
import io
import os
import sqlite3
import subprocess
from contextlib import closing
from datetime import timedelta

import pytest
from PIL import Image, ImageDraw, ImageFont

from hermes.axon import Axon, Review, SourceInput
from hermes.axon_extract import Kind
from hermes.store import Store
import hermes.axon_inputs as inputs
from hermes.applicant_browser import NativeOperator
from hermes.applicant_ledger import ApplicantLedger
from hermes.applicant_policy import BrowserBlocked, BrowserManifest
from hermes.applicant_workflow import intake
from hermes.models import State, utcnow
from hermes.security import sha256, unseal
from m47_portal import Portal
from test_m47 import DOCUMENT, approved, ledger


@pytest.mark.skipif(os.name != "nt", reason="Windows OCR is required")
def test_fileless_ocr_worker_interrupted_before_end_of_input(tmp_path, monkeypatch):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("TEMP", str(scratch))
    monkeypatch.setenv("TMP", str(scratch))
    image = Image.new("RGB", (520, 180), "white")
    font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", size=31)
    ImageDraw.Draw(image).multiline_text((12, 10), "Role: Canary Researcher\nEmployer: Fictional Fern", font=font, fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    payload = buffer.getvalue()
    actual_run = subprocess.run

    def interrupt(command, *, input, **options):
        assert len(command) == 7 and command[-1].endswith("axon_winocr.ps1")
        assert bytes(input).startswith(b"\x89PNG\r\n\x1a\n")
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            process.stdin.write(input[:len(input) // 2])
            process.stdin.flush()
            assert process.poll() is None
            assert not any(scratch.iterdir())
            process.kill()
            process.wait(timeout=10)
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate()
        assert not any(scratch.iterdir())
        raise subprocess.CalledProcessError(process.returncode, command)

    monkeypatch.setattr(inputs.subprocess, "run", interrupt)
    data = SourceInput(kind=Kind.SCREENSHOT, filename="canary.png", data=base64.b64encode(payload).decode())
    path = tmp_path / "fictional.sqlite3"
    before = Axon(Store(path)).stage(data)
    assert before["source"]["provenance"] == "manual-transcription-needed"
    monkeypatch.setattr(inputs.subprocess, "run", actual_run)
    restarted = Axon(Store(path)).stage(data)
    assert restarted["source"]["provenance"] == "windows-ocr"
    assert "Canary Researcher" in restarted["source"]["text"]
    assert not any(scratch.iterdir())


def test_wal_snapshot_preserves_expired_approval_audit_and_ambiguous_admission(ledger, tmp_path):
    store = ledger.store
    old = store.profile()
    updated = store.save_profile(old)
    assert updated.revision == old.revision + 1
    for scenario in ("standard", "ambiguous"):
        ledger.register(approved(scenario))
    standard, uncertain = [
        intake(ledger, [approved(scenario).posting_url])["applications"][0]["id"]
        for scenario in ("standard", "ambiguous")
    ]
    with Portal(DOCUMENT) as portal:
        browser = NativeOperator(ledger, transport=portal.transport, visible=False)
        for identity in (standard, uncertain):
            [row] = browser.work(app=identity)
            ledger.approve(identity, row["digest"], submit=True)
        with ledger.store.connect() as db:
            raw = db.execute("SELECT draft FROM applicant_jobs WHERE id=?", (uncertain,)).fetchone()[0]
        manifest = BrowserManifest.model_validate_json(unseal(raw))
        attempt = ledger.admit(uncertain, manifest)
        assert not portal.writes

    snapshot = tmp_path / "restored.sqlite3"
    assert ledger.authorization(standard)["submit"]
    with closing(sqlite3.connect(store.path)) as observer, closing(sqlite3.connect(snapshot)) as backup:
        assert observer.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        with store.connect(write=True) as db:
            db.execute("UPDATE applicant_grants SET expires=? WHERE app=?",
                       ((utcnow() - timedelta(minutes=1)).isoformat(), standard))
        observer.backup(backup)
        assert backup.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    restored_store = Store(snapshot)
    restored = ApplicantLedger(restored_store)
    restored.recover()
    assert restored_store.profile() == updated
    with restored_store.connect() as db:
        assert [row[0] for row in db.execute("SELECT revision FROM profiles WHERE synthetic=0 ORDER BY revision")] == [old.revision, updated.revision]
        assert db.execute("SELECT expires FROM applicant_grants WHERE app=?", (standard,)).fetchone()[0] < utcnow().isoformat()
    assert restored.report(uncertain)["attempt"]["id"] == attempt
    assert restored.get(uncertain)["state"] == State.SUBMISSION_AMBIGUOUS
    assert not restored.authorization(standard)["submit"]
    assert not restored.authorization(uncertain)["submit"]
    assert restored.report(uncertain)["events"][-1]["reason"] == "browser-interrupted-after-admission-no-retry"
    with pytest.raises(BrowserBlocked):
        restored.admit(uncertain, manifest)
    assert b"Avery Browser" not in snapshot.read_bytes()


def test_reviewed_source_association_drift_prevents_admission(ledger):
    permission = approved("standard")
    ledger.register(permission)
    axon = Axon(ledger.store)
    [source] = axon.stage(SourceInput(text=f"Role: Software Engineer\nApply: {permission.entry_url}"))["opportunities"]
    application = axon.commit([Review(id=source["proposal"]["id"])])["items"][0]["application"]
    with Portal(DOCUMENT) as portal:
        operator = NativeOperator(ledger, transport=portal.transport, visible=False)
        [review] = operator.work(app=application)
        with ledger.store.connect() as db:
            raw = db.execute("SELECT draft FROM applicant_jobs WHERE id=?", (application,)).fetchone()[0]
        manifest = BrowserManifest.model_validate_json(unseal(raw))
        assert manifest.association == ledger.source_association(application) and manifest.association
        ledger.approve(application, review["digest"], submit=True)
        assert ledger.authorization(application)["submit"]
        checklist = ledger.review(application)["checklist"]
        checklist["axon_association"] = sha256(b"Fictional corrected association")
        ledger.refresh_checklist(application, checklist, invalidate=False)
        assert not ledger.authorization(application)["submit"]
        with pytest.raises(BrowserBlocked, match="association changed"):
            ledger.admit(application, manifest)
        assert not portal.writes
