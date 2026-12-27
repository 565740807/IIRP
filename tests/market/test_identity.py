"""The daily check that each tracked stock belongs to one company with a count that fits."""
from datetime import date, timedelta

import pytest
from iirp.api.health import health
from iirp.db import session
from iirp.market import company_size, identity
from iirp.messages import decode
from iirp.models import (
    IndexConstituent,
    IndexMembership,
    Issuer,
    IssuerPredecessor,
    Job,
    SecXbrlConcept,
    SecXbrlFact,
    SecXbrlFiling,
    WatchlistItem,
)
from sqlalchemy import delete, update

from tests.insider.test_entity_filters import save_company
from tests.market.test_company_size import IDLE, LAST, shares, stock
from tests.market.test_market_lifecycle import (  # noqa: F401
    clean_market,
    market_database,
)

CIK, NEW = "0000000111", "0000000222"


@pytest.fixture(autouse=True)
def facts_cleared(clean_market):  # noqa: F811
    yield
    with session() as s, s.begin():
        for model in (SecXbrlFact, SecXbrlFiling, SecXbrlConcept):
            s.execute(delete(model))


def member(s, code="XYZ", cik=CIK, *, count=1_000, as_of=date(2026, 10, 20), splits=(), listed=None):
    """A member of the S&P 500 with prices and a share count."""
    stock(s, code, cik, [100] * 20, splits=splits)
    s.add(IndexConstituent(index_name="sp500", ticker=code, cik=listed or cik, name=code,
                           updated_at=IDLE))
    s.add(IndexMembership(index_name="sp500", ticker=code, cik=cik, joined_on=date(2016, 1, 4),
                          source="observed"))
    if count:
        shares(s, cik, count, as_of)
    s.flush()


def report(s, value, end, *, cik=CIK, form="10-Q"):
    concept = SecXbrlConcept(taxonomy="dei", name="EntityCommonStockSharesOutstanding", unit="shares")
    filing = SecXbrlFiling(cik=cik, accession="0000000000-26-000001", form=form, filed=end)
    s.add_all([concept, filing])
    s.flush()
    s.add(SecXbrlFact(cik=cik, concept_id=concept.id, period_end=end, days=0, filing_id=filing.id,
                      value=value))
    s.flush()


def found(s):
    result = identity.check(s, company_size.price_facts(s, IDLE), IDLE)
    return [{name: value for name, value in item.items() if name != "matters"}
            for item in result["found"]]


def test_a_stock_that_fits_is_not_told():
    with session() as s, s.begin():
        member(s)
        report(s, 1_100, date(2026, 10, 28))
        assert found(s) == []


def test_a_list_with_another_company_is_told():
    with session() as s, s.begin():
        member(s, listed=NEW)
        assert found(s) == [{"kind": "company", "code": "XYZ", "ciks": [CIK, NEW]}]


def test_a_company_that_files_under_a_new_cik_is_told_until_it_is_joined():
    with session() as s, s.begin():
        member(s)
        save_company(s, 111, ticker="XYZ", day="2026-05-04", accepted="2026-05-05T18:00:00-04:00")
        save_company(s, 222, ticker="XYZ", day="2026-08-28", accepted="2026-08-28T18:00:00-04:00")
        s.get(Issuer, CIK).name, s.get(Issuer, NEW).name = "SYNTHETIC CORP", "Synthetic Holdings Corp"
        s.flush()
        assert found(s) == [{"kind": "new_cik", "code": "XYZ", "name": "Synthetic Holdings Corp",
                             "cik": NEW, "since": "2026-08-28"}]
        # Another company with the code, and the pair once recorded, are not.
        s.get(Issuer, NEW).name = "Unrelated Trust"
        s.flush()
        assert found(s) == []
        s.get(Issuer, NEW).name = "Synthetic Holdings Corp"
        s.add(IssuerPredecessor(predecessor_id=CIK, successor_id=NEW, source="name",
                                effective_date=date(2026, 8, 28), evidence={}))
        s.flush()
        assert found(s) == []


def test_a_count_that_is_missing_off_or_old_is_told():
    with session() as s, s.begin():
        member(s, count=None)
        assert found(s) == [{"kind": "no_cap", "code": "XYZ"}]
        shares(s, CIK, 1_000, date(2026, 3, 30))
        # Old for a company that files quarterly; a foreign issuer counts once a year.
        report(s, 1_500, date(2026, 10, 28))
        assert found(s) == [{"kind": "old_count", "code": "XYZ", "on": "2026-03-30"},
                            {"kind": "count", "code": "XYZ", "off": -0.333, "on": "2026-10-28"}]
        s.execute(update(SecXbrlFiling).values(form="20-F"))
        s.execute(update(SecXbrlFact).values(value=1_100))
        assert found(s) == []


def test_a_split_no_newer_count_has_confirmed_is_told(monkeypatch):
    early, late = LAST - timedelta(days=120), LAST - timedelta(days=21)
    with session() as s, s.begin():
        member(s, as_of=date(2026, 6, 1), splits=((late, 2),))
        assert found(s) == []  # The next report is not due yet.
    row = {"symbol": "XYZ", "shares_as_of": date(2026, 6, 1)}
    split = {"kind": "split", "code": "XYZ", "on": str(early), "ratio": "0.5"}
    assert identity._unconfirmed({"splits": [(str(early), "0.500000")]}, row, LAST) == split
    # A consolidation on a spin-off's day does not tell what became of the shares.
    assert identity._unconfirmed({"splits": [(str(late), "0.9535")]}, row, LAST)["ratio"] == "0.9535"
    settings = company_size.config()
    monkeypatch.setattr(company_size, "config",
                        lambda: {**settings, "listing_changes": {"XYZ": [str(early)]}})
    assert identity._unconfirmed({"splits": [(str(early), "0.5")]}, row, LAST) is None


def run(result, *, finished_at=IDLE):
    with session() as s, s.begin():
        s.add(Job(kind=company_size.KIND, title="t", target={}, idempotency_key="size",
                  status="SUCCEEDED", trigger="automatic", finished_at=finished_at, result=result))


def groups():
    return {group["key"]: group for group in health()["groups"] if group["key"].startswith("identity")}


def test_the_health_check_lists_the_newest_runs_findings():
    with session() as s, s.begin():
        member(s, listed=NEW)
        s.add(WatchlistItem(ticker="XYZ"))
        s.flush()
        target = company_size.prepared(s, IDLE)
    assert target["identity"]["checked"] == 1 and target["identity"]["found"][0]["matters"]
    assert company_size.fetch(target, None)["identity"] == target["identity"]
    assert groups() == {}
    run({"identity": target["identity"]})
    [(name, group)] = groups().items()
    assert (name, group["severity"], group["count"]) == ("identity|company", "warning", 1)
    assert decode(group["message"]) == {"code": "health.identity_company", "params": {
        "count": 1, "stocks": [f"XYZ ({CIK} / {NEW})"]}}


def test_a_run_without_a_check_keeps_the_previous_findings():
    run({"identity": {"found": [{"kind": "no_cap", "code": "XYZ"}]}})
    run({}, finished_at=IDLE + timedelta(hours=1))
    assert list(groups()) == ["identity|no_cap"]


def test_a_successful_check_clears_the_previous_failure():
    run({"identity": {"failed": "OperationalError"}})
    run({"identity": {"checked": 1, "found": []}}, finished_at=IDLE + timedelta(hours=1))
    assert groups() == {}


def test_a_check_that_fails_is_told_and_leaves_the_run_going(monkeypatch):
    monkeypatch.setattr(identity, "check", lambda *_args: 1 / 0)
    with session() as s, s.begin():
        member(s)
        target = company_size.prepared(s, IDLE)
    assert target["prices"] and target["identity"] == {"failed": "ZeroDivisionError"}
    run({"identity": {"checked": 1, "found": []}}, finished_at=IDLE - timedelta(hours=1))
    run({"identity": target["identity"]})
    assert list(groups()) == ["identity_failed"]
    run({}, finished_at=IDLE + timedelta(hours=1))
    assert list(groups()) == ["identity_failed"]
