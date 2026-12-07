"""List projections preserve pagination, current evidence and encrypted storage."""

from hermes.axon import Axon, Review, SourceInput
from hermes.models import Fact, utcnow
from hermes.nexus_services import NexusServices
from hermes.store import Store
from test_m10 import fake_resolve, fixture_lookup


def test_cached_dashboard_projections_refresh_after_edits_and_hide_stale_fit(tmp_path):
    store = Store(tmp_path / "projection.sqlite3")
    skill = Fact(key="skills", value=("Python",), source="Fictional test fixture", verified=True, verified_at=utcnow())
    profile = store.save_profile(store.profile().model_copy(update={"facts": (skill,)}))
    axon = Axon(store, resolver=fake_resolve, lookup=fixture_lookup)
    views = NexusServices(store, axon=axon).views
    for index in range(4):
        url = f"https://job-boards.greenhouse.io/fictional/jobs/{900 + index}"
        opportunity = axon.stage(SourceInput(text=url))["opportunities"][0]["proposal"]
        axon.commit([Review(id=opportunity["id"])])
    first = views.applications(query="Engineer", offset=1, limit=2)
    assert first["total"] == 4 and len(first["items"]) == 2
    assert all(row["compatibility"] == 100 for row in first["items"])
    assert views.applications(query="not listed", offset=0, limit=2) == {"items": [], "total": 0}
    previous = axon.list(query="Engineer", limit=2)
    assert previous["total"] == 4 and all(row["compatibility"] == 100 for row in previous["items"])
    store.save_profile(profile.model_copy(update={"facts": ()}))
    assert all(entry["compatibility"] is None for entry in views.applications())
    assert all(row["compatibility"] is None and "fit" not in row["reviewed"] for row in axon.list(limit=4)["items"])
    identity = first["items"][0]["id"]
    review = axon.ledger.review(identity)["checklist"]
    review["profile_revision"] = store.profile().revision
    review["posting"]["role"] = "Fictional Search Replacement"
    axon.ledger.refresh_checklist(identity, review, invalidate=True)
    replacement = views.applications(query="search replacement", offset=0, limit=5)
    assert [item["id"] for item in replacement["items"]] == [identity]
    assert replacement["items"][0]["compatibility"] is None
    assert b"Fictional Search Replacement" not in store.path.read_bytes()
