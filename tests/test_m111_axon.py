"""Development cases for role-scoped and source-bound opportunity decisions."""

from datetime import UTC, datetime

import pytest

from hermes.axon import Axon, Review, SourceInput
from hermes.axon_extract import Route, extract_opportunities
from hermes.store import Conflict, Store


FIRST = "https://job-boards.greenhouse.io/fictional/jobs/401338"
SECOND = "https://jobs.lever.co/fictional/da122fda-28ad-4ea1-bccb-00b6672ed387"
WHEN = datetime(2026, 12, 7, tzinfo=UTC)


@pytest.mark.parametrize(("source", "expected"), [
    (f"Position: Electrical Engineer\nCompany: Winter Workshop\nOpening form\nApply: {FIRST}",
     [("Winter Workshop", "Electrical Engineer", Route.DIRECT, (FIRST,))]),
    (f"Saturn Controls — Safety Engineer @ {FIRST}\nRiver Games — Graphics Engineer @ {SECOND}",
     [("Saturn Controls", "Safety Engineer", Route.DIRECT, (FIRST,)), ("River Games", "Graphics Engineer", Route.DIRECT, (SECOND,))]),
    (f"Cloud Thread has three roles: Hardware Engineer ({FIRST}) and Controls Engineer ({SECOND}).",
     [("Cloud Thread", "Hardware Engineer", Route.DIRECT, (FIRST,)), ("Cloud Thread", "Controls Engineer", Route.DIRECT, (SECOND,))]),
    (f"Employer: Moon Instruments\nRole: Power Engineer\nReference only: {SECOND}. Apply via {FIRST}.",
     [("Moon Instruments", "Power Engineer", Route.DIRECT, (FIRST,))]),
    (f"Role: FPGA Engineer\nEmployer: Bridge House\nMore reading: https://example.com/about. Careers: https://example.com/careers",
     [("Bridge House", "FPGA Engineer", Route.DISCOVERY, ())]),
])
def test_sections_bind_roles_without_url_proximity(source, expected):
    plans = extract_opportunities(source, WHEN)
    assert [(plan.employer, plan.role, plan.route, plan.links) for plan in plans] == expected
    assert all(source[entry.start:entry.end] == entry.quote for plan in plans for entry in plan.evidence)


def test_unresolved_source_cannot_prepare_by_default(tmp_path):
    def unwanted(_):
        pytest.fail("A conflicted source must not cause public resolution or application admission")

    axon = Axon(Store(tmp_path / "fictional.sqlite3"), resolver=unwanted)
    [row] = axon.stage(SourceInput(text=f"Company: Bridge House\nRole: Circuit Engineer and Layout Engineer\nApply: {FIRST}"))["opportunities"]
    assert row["proposal"]["association"] == "unbound"
    result = axon.commit([Review(id=row["proposal"]["id"])])["items"][0]
    assert result["reviewed"]["route"] == Route.REVIEW and result["application"] is None
    assert not axon.ledger.rows()

    [missing] = axon.stage(SourceInput(text=f"The link is unconfirmed. Apply: {SECOND}"))["opportunities"]
    with pytest.raises(Conflict, match="intended role"):
        axon.commit([Review(id=missing["proposal"]["id"], link=SECOND)])
