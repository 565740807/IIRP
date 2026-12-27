"""SEC's ticker table read weekly: what is kept, asked again and told, and what it never changes."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from freezegun import freeze_time
from iirp.api.health import health
from iirp.db import session
from iirp.jobs import operations
from iirp.jobs.batches import defaults
from iirp.market import identity, predecessors
from iirp.messages import decode
from iirp.models import (
    CollectionStrategy,
    Filing,
    Issuer,
    LongPriceSeries,
    Security,
    SourcePoll,
)
from iirp.sec import contact, ticker_table
from iirp.sec.parse import TICKERS_URL
from sqlalchemy import update

from tests.insider.test_issuer_predecessors import NEW, OLD, issuers, linked, succession
from tests.sec.test_sec_facts import clean, isolated_database  # noqa: F401

AT = datetime(2026, 12, 23, 9, tzinfo=timezone.utc)


def table(*rows):
    return json.dumps({"fields": ["cik", "name", "ticker", "exchange"],
                       "data": [[int(cik), name, code, "NYSE"] for code, cik, name in rows]}).encode()


def tracked(s, code="XYZ", cik=OLD):
    security = linked(s, code, cik)
    s.add(LongPriceSeries(symbol=code, security_id=security.id, retain_from=AT.date()))
    s.flush()
    return security


class Source:
    """SEC answering with ``body``, or 304 to the validators it gave."""

    def __init__(self, monkeypatch, body):
        self.body, self.asked, self.error = body, [], None
        monkeypatch.setattr(ticker_table, "fetch_sec_changed", self)

    def __call__(self, url, etag=None, modified=None):
        assert url == TICKERS_URL
        self.asked.append(etag)
        if self.error:
            raise self.error
        return (None, etag, modified) if etag == "v1" else (self.body, "v1", None)


def read(at=AT):
    with freeze_time(at, ignore=["psycopg"]):
        ticker_table.run()
    with session() as s:
        return s.get(SourcePoll, ticker_table.KIND)


def told(at):
    with freeze_time(at, ignore=["psycopg"]):
        return [group for group in health()["groups"] if group["key"] == ticker_table.KIND]


def test_only_the_tracked_rows_are_kept_and_an_unchanged_table_is_not_sent_again(monkeypatch):
    with session() as s, s.begin():
        issuers(s)
        tracked(s)
    source = Source(monkeypatch, table(("XYZ", OLD, "Synthetic"), ("XYZ-P", OLD, "Synthetic"),
                                       ("ZZZ", "999", "Untracked")))
    row = read()
    assert row.last_result["rows"] == [["XYZ", OLD, "Synthetic"], ["XYZ-P", OLD, "Synthetic"]]
    assert row.last_success_at == AT and row.next_poll_at == AT + timedelta(days=7)
    later = read(AT + timedelta(days=7))
    assert source.asked == [None, "v1"] and later.last_result == row.last_result
    # A stock tracked since then needs the whole table again.
    with session() as s, s.begin():
        s.add(Issuer(id="0000000999", name="Untracked"))
        s.flush()
        tracked(s, "ZZZ", "0000000999")
    assert ["ZZZ", "0000000999", "Untracked"] in read(AT + timedelta(days=14)).last_result["rows"]
    assert source.asked[-1] is None


@pytest.mark.parametrize("registered", [False, True])
def test_a_code_moved_to_a_new_cik_is_joined_only_with_a_registration(monkeypatch, registered):
    with session() as s, s.begin():
        issuers(s, new_name="Synthetic Company 111 Holdings Corp")
        s.execute(update(Filing).where(Filing.issuer_id == OLD).values(
            accepted_at=datetime(2026, 7, 6, 18, tzinfo=timezone.utc)))
        if registered:
            succession(s)
        security = tracked(s).id
    Source(monkeypatch, table(("XYZ", NEW, "Synthetic Company 111 Holdings Corp")))
    read()
    with session() as s:
        assert s.get(Security, security).issuer_id == (NEW if registered else OLD)
        assert bool(predecessors.replaced(s, [NEW])) is registered
        assert s.get(Issuer, OLD).sec_tickers is None and s.get(Issuer, NEW).sec_tickers is None
        stocks = identity.linked_stocks(s)
        found = identity.sec_codes({"XYZ": set()}, stocks, ticker_table.rows(s), set())
    assert found == ([] if registered else [
        {"kind": "sec_code", "code": "XYZ", "to": f"Synthetic Company 111 Holdings Corp, {NEW}"}])


def test_a_company_listed_under_another_code_is_told_and_other_stocks_are_not():
    rows = [["NEWCODE", OLD, "Synthetic"], ["ABC", NEW, "Alpha"]]
    named = {"XYZ": {OLD}, "ABC": {NEW}, "GONE": set()}
    stocks = {"XYZ": OLD, "ABC": NEW, "GONE": "0000000999", "FORMER": OLD}
    assert identity.sec_codes(named, stocks, rows, set()) == [
        {"kind": "sec_code", "code": "XYZ", "to": "NEWCODE"}]
    assert identity.sec_codes(named, stocks, rows, {"XYZ"}) == []
    assert identity.sec_codes(named, stocks, [], set()) == []
    # The table still names the company this one replaced.
    late = [["XYZ", "0000000777", "Synthetic"]]
    assert identity.sec_codes(named, stocks, late, set(), {("0000000777", OLD)}) == []
    assert len(identity.sec_codes(named, stocks, late, set())) == 1


def test_a_failed_or_partial_read_keeps_the_last_table_and_is_told_after_two_weeks(monkeypatch):
    monkeypatch.setattr("iirp.jobs.providers.sec_configured", lambda: True)
    with session() as s, s.begin():
        issuers(s)
        tracked(s)
        defaults(s)
        s.get(CollectionStrategy, "sec").enabled = True
    source = Source(monkeypatch, table(*(("XYZ", OLD, "Synthetic"), ("AAA", "5", "A"))))
    kept = read().last_result["rows"]
    source.error = httpx.ConnectError("down")
    failed = read(AT + timedelta(days=7))
    assert (failed.failures, failed.last_success_at) == (1, AT) and failed.last_result["rows"] == kept
    assert failed.next_poll_at == AT + timedelta(days=8)
    assert told(AT + timedelta(days=13)) == []
    [group] = told(AT + timedelta(days=15))
    assert decode(group["message"])["code"] in ("health.sec_ticker_table_stale", "health.unresolved")
    # Half of the table is no answer.
    source.error, source.body = None, table(("XYZ", OLD, "Synthetic"))
    with session() as s, s.begin():
        s.add(Issuer(id="0000000005", name="A"))
        s.flush()
        tracked(s, "AAA", "0000000005")
    assert read(AT + timedelta(days=16)).failures == 2
    source.body = table(("XYZ", OLD, "Synthetic"), ("AAA", "5", "A"))
    assert read(AT + timedelta(days=17)).failures == 0 and told(AT + timedelta(days=17)) == []


def test_the_request_is_conditional_and_an_unchanged_answer_has_no_body(monkeypatch):
    asked = []

    def answer(request):
        asked.append(dict(request.headers))
        if request.headers.get("If-None-Match") == "v1":
            return httpx.Response(304)
        return httpx.Response(200, content=b"{}", headers={"ETag": "v1"})

    monkeypatch.setattr(contact, "configured", lambda: True)
    monkeypatch.setattr(contact, "user_agent", lambda: "Synthetic research")
    monkeypatch.setattr(operations, "sec_client",
                        lambda: httpx.Client(transport=httpx.MockTransport(answer)))
    assert operations.fetch_sec_changed(TICKERS_URL) == (b"{}", "v1", None)
    assert "if-none-match" not in asked[0]
    assert operations.fetch_sec_changed(TICKERS_URL, "v1") == (None, "v1", None)
    assert operations.fetch_sec(TICKERS_URL) == b"{}" and "if-none-match" not in asked[2]
