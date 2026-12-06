import json
import sqlite3
from datetime import timedelta
from zipfile import ZipFile

import pytest
from hypothesis import given, strategies as st
from pydantic import ValidationError

from hermes.adapters import ADAPTERS
from hermes.ingestion import normalize, read_urls
from hermes.mock_portal import ORIGIN, seed_profile, synthetic_pdf
from hermes.models import Availability, CandidateProfile, Fact, Mode, Platform, State, utcnow
from hermes.security import UnsafeURL, get_public_json, public_ip
from hermes.store import Conflict, Store


@pytest.mark.parametrize("url", [
    "http://jobs.lever.co/x/y", "https://localhost", "https://127.0.0.1/x", "https://[::1]/",
    "https://public.example@localhost/", "https://user:pass@jobs.lever.co/a/b", "https://jobs.lever.co:9443/a/b",
    "https://7f000001/", "https://127.000.000.001/", "https://service.corp.internal/", "https://jobs.lever.co/a/%2f",
    "https://jobs.lever.co/a/../", "https://jobs.lever.co/a/%252e", "https://jobs.lever.co\\@192.168.0.1/",
])
def test_unsafe_urls(url):
    with pytest.raises(UnsafeURL):
        normalize(url)


@given(st.integers(min_value=1, max_value=2**31 - 1), st.text(alphabet="abc123", min_size=1, max_size=60))
def test_greenhouse_aliases_have_one_fingerprint(job, tracking):
    _, first = normalize(f"https://boards.greenhouse.io/Company/jobs/{job}?tracking={tracking}")
    url, second = normalize(f"https://job-boards.greenhouse.io/company/jobs/{job}/#{tracking}")
    assert first == second
    assert "?" not in url and "#" not in url


def test_no_private_dns_or_outside_public_hosts(monkeypatch):
    monkeypatch.setattr("socket.getaddrinfo", lambda *args, **kwargs: [(0, 0, 0, "", ("10.1.2.3", 443))])
    with pytest.raises(UnsafeURL, match="disallowed"):
        public_ip("boards-api.greenhouse.io")
    with pytest.raises(UnsafeURL, match="official API"):
        get_public_json("https://unknown.example/api")


def test_public_redirect_is_revalidated_before_connecting(monkeypatch):
    connected = []

    class Stub:
        status = 302

        def __init__(self, host, **kwargs):
            connected.append(host)

        def request(self, method, path, **kwargs):
            assert method == "GET"

        def getresponse(self):
            return self

        def getheader(self, name):
            return "https://10.0.0.1/private"

        def close(self):
            pass

    monkeypatch.setattr("hermes.security.PinnedHTTPS", Stub)
    with pytest.raises(UnsafeURL):
        get_public_json("https://boards-api.greenhouse.io/read")
    assert connected == ["boards-api.greenhouse.io"]


def test_batch_size_duplicates_persistence_and_worker_lock(tmp_path):
    store = Store(tmp_path / "queue.sqlite3")
    urls = [f"https://job-boards.greenhouse.io/hermes/jobs/{number}" for number in range(100)]
    results = store.queue(urls + ["https://boards.greenhouse.io/HERMES/jobs/0?gh_src=private"], Mode.SUPERVISED)
    assert len({item["batch"] for item in results}) == 1
    assert [item["result"] for item in results].count("queued") == 100
    assert results[0]["id"] == results[-1]["id"]
    assert len(Store(store.path).runnable()) == 100
    assert all("private" not in str(row) for row in store.applications())
    with store.worker(), pytest.raises(Conflict, match="Another worker"):
        with Store(store.path).worker():
            pytest.fail("Both workers entered")
    with sqlite3.connect(store.path) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)


@pytest.mark.parametrize("suffix,contents", [
    ("txt", "https://example.com/job\nhttps://example.com/other"),
    ("json", '{"urls": ["https://example.com/job", "https://example.com/other"]}'),
    ("csv", "info,url\nA,https://example.com/job\nB,https://example.com/other"),
])
def test_import_files(tmp_path, suffix, contents):
    path = tmp_path / f"urls.{suffix}"
    path.write_text(contents)
    assert read_urls(path) == ["https://example.com/job", "https://example.com/other"]


@pytest.mark.parametrize("suffix", ["pdf", "docx", "md", "json", "txt"])
def test_staging_is_private_and_never_promotes_claims(tmp_path, suffix):
    store = Store(tmp_path / "profiles.sqlite3")
    path = tmp_path / f"candidate.{suffix}"
    token = "LocalSecretCandidate"
    if suffix == "pdf":
        path.write_bytes(synthetic_pdf(f"Name: {token}"))
    elif suffix == "docx":
        with ZipFile(path, "w") as archive:
            archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                             f"<w:body><w:p><w:r><w:t>Name: {token}</w:t></w:r></w:p></w:body></w:document>")
    else:
        path.write_text(json.dumps({"name": token}) if suffix == "json" else f"Name: {token}")
    stage = store.staged(store.stage(path))
    assert token in stage["text"] and token in str(stage["proposed_claims"])
    assert store.profile().facts == ()
    with store.connect() as db:
        assert token.encode() not in db.execute("SELECT data FROM staging").fetchone()[0]


def test_versioned_verified_profiles_and_resume_isolation(tmp_path):
    store = Store(tmp_path / "profiles.sqlite3")
    fixture = seed_profile(store)
    assert fixture.synthetic and store.profile().revision == 0
    fact = Fact(key="name", value="Private candidate", source="owner review", verified=True, verified_at=utcnow())
    profile = CandidateProfile(facts=(fact,))
    assert store.save_profile(profile).revision == 1
    with pytest.raises(Conflict, match="revision"):
        store.save_profile(profile)
    with pytest.raises(ValidationError, match="Conflicting"):
        CandidateProfile(facts=(fact, fact.model_copy(update={"id": Fact(key="name", value="x", source="y").id})))
    current = store.profile()
    with pytest.raises(Conflict, match="registered asset"):
        store.save_profile(current.model_copy(update={"resumes": fixture.resumes}))
    expired = Fact(key="phone", value="123", source="owner", verified=True, verified_at=utcnow(),
                   expires_at=utcnow() - timedelta(days=1))
    assert not expired.current()


def test_cancellation_and_state_validation(tmp_path):
    store = Store(tmp_path / "queue.sqlite3")
    app = store.queue([f"{ORIGIN}/greenhouse/standard"], Mode.SUPERVISED)[0]["id"]
    with pytest.raises(Conflict, match="Transition"):
        store.move(app, State.SUBMISSION_VERIFIED)
    store.move(app, State.CANCELLED)
    assert store.runnable() == []
    with pytest.raises(Conflict):
        store.resume(app)


def test_live_feed_parsers_require_content_and_preserve_unknown_availability():
    known_id = "89d31e0c-a582-40c9-833d-ebc92aee4d90"
    greenhouse_url = "https://job-boards.greenhouse.io/example/jobs/1"
    lever_url = f"https://jobs.lever.co/example/{known_id}"
    ashby_url = f"https://jobs.ashbyhq.com/example/{known_id}"
    gh, lever, ashby = (ADAPTERS[platform] for platform in Platform)
    assert gh.lookup(greenhouse_url, lambda _: (200, {})).availability == Availability.UNKNOWN
    job = gh.lookup(greenhouse_url, lambda _: (200, {"id": 1, "title": "Engineer", "content": "<p>Python</p><script>bad()</script>"}))
    assert job.availability == Availability.ACTIVE and job.description == "Python"
    job = lever.lookup(lever_url, lambda _: (200, {"id": known_id, "text": "Engineer", "applyUrl": f"{lever_url}/apply"}))
    assert job.availability == Availability.ACTIVE
    assert ashby.lookup(ashby_url, lambda _: (200, {"jobs": []})).availability == Availability.UNKNOWN
    record = {"title": "Engineer", "jobUrl": ashby_url, "applyUrl": f"{ashby_url}/application", "isListed": True}
    assert ashby.lookup(ashby_url, lambda _: (200, {"jobs": [record]})).availability == Availability.ACTIVE
    for status, expected in [(401, Availability.AUTHENTICATION), (403, Availability.INACCESSIBLE),
                             (404, Availability.INACCESSIBLE), (410, Availability.CLOSED), (429, Availability.TEMPORARY)]:
        assert lever.lookup(lever_url, lambda _: (status, None)).availability == expected
